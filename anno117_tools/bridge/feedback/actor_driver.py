"""Drive the feedback actors: NLA clips, frame handler, preview range, debounced re-sim.

Per frame the handler is O(actors): a binary search into the actor's cached start array, one location / rotation /
scale write and the visibility. No ``bpy.ops``. The state lives in ``SessionState``,
keyed by the asset root's uid.
"""

from __future__ import annotations

import logging
import math
import random
from bisect import bisect_right
from collections.abc import Callable, Iterable
from typing import Any

import bpy
from bpy.app.handlers import persistent

from ...core.feedback.sim_result import SimResult
from ...core.game_data.condition_catalog import ConditionCatalog
from ...core.game_data.sequence_catalog import closest_sequence
from ...core.sequences.playback_plan import PlaybackPlan
from .. import kinds
from ..animation import preview_driver
from ..animation.animation_loader import DURATION, clip_action, load_clip, scene_fps
from ..animation.preview_driver import FIRST_FRAME, plan_of
from ..animation.sequence_rows import asset_sequences, model_clips
from ..error_log import report_error
from ..handlers.dispatcher import Buckets, subscribe, unsubscribe
from ..mapping.condition_state import unsigned
from ..session_state import get_session
from ..timer_registry import add_timer, cancel_timers
from . import actor_builder, unit_materials
from .feedback_model import read_configs
from .feedback_nodes import find_feedback_group
from .feedback_services import cached_result, clear_cache, simulate
from .object_uid import ensure_uid, find_by_uid, get_uid

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 62
TRACK = "anno_feedback"
DEBOUNCE = 0.15
_MARK = "_anno_feedback_handler"
_POSE_KEY = "anno_feedback_pose"  # the clip and frame a frozen armature was posed with
_KINDS = frozenset({kinds.DUMMY, kinds.DUMMY_GROUP, kinds.FEEDBACK_GROUP, kinds.FEEDBACK_SPLINE})


def _states() -> dict[str, dict[str, Any]]:
    return get_session().feedback_states


def _state(uid: str) -> dict[str, Any]:
    return _states().setdefault(uid, {"entries": [], "shown": False, "pending": False, "result": None})


def state_of(root: Any) -> dict[str, Any]:
    """The driver state of an asset root (assigns the root its uid; not for draw callbacks)."""
    return _state(ensure_uid(root))


def _root(uid: str) -> Any:
    root = find_by_uid(uid)
    return root if root is not None and str(root.anno.kind) == kinds.ASSET else None


# --------------------------------------------------------------------------------------------- preview range
def _window_seconds(root: Any, result: SimResult) -> float:
    seconds = result.window
    if str(root.anno.asset.active_sequence_uid):
        plan = plan_of(root)
        if plan is not None:
            seconds = max(seconds, plan.cycle)
    return seconds


def _sync_range(root: Any, scene: Any, seconds: float) -> None:
    props = root.anno_feedback_preview
    if not props.range_saved:
        props.range_use = bool(scene.use_preview_range)
        props.range_start = int(scene.frame_preview_start)
        props.range_end = int(scene.frame_preview_end)
        props.range_saved = True
        props.range_synced = True
        props.range_last_start = props.range_last_end = 0
    if props.range_last_end and (
        not scene.use_preview_range
        or scene.frame_preview_start != props.range_last_start
        or scene.frame_preview_end != props.range_last_end
    ):
        props.range_synced = False  # the user took the range over; "Fit range" gives it back
    if not props.range_synced:
        return
    start, end = FIRST_FRAME, FIRST_FRAME + max(round(seconds * scene_fps(scene)), 1)
    scene.use_preview_range = True
    scene.frame_preview_start = start
    scene.frame_preview_end = end
    props.range_last_start, props.range_last_end = start, end


def _restore_range(root: Any, scene: Any) -> None:
    props = root.anno_feedback_preview
    if not props.range_saved:
        return
    scene.use_preview_range = True  # the start / end only read back (and stick) while the range is in use
    scene.frame_preview_end = int(props.range_end)
    scene.frame_preview_start = int(props.range_start)
    scene.use_preview_range = bool(props.range_use)
    props.range_saved = False
    props.range_last_start = props.range_last_end = 0


# ------------------------------------------------------------------------------------------------ NLA clips
class _StripCache:
    """Lookups shared by every actor of one ``apply``: actors of the same unit share its sequences, plans, clip lists
    and Actions (the actor objects are copies of the unit's objects, so their clip configs are the same). Without it
    each actor re-parsed the unit's sequences from the element properties (seconds per building)."""

    __slots__ = ("actions", "clips", "fallback", "fps", "fs", "plans", "sequences")

    def __init__(self, fs: Any, fps: float, fallback: bool = True) -> None:
        self.fs = fs
        self.fps = fps
        self.fallback = fallback
        self.sequences: dict[str, dict[int, Any]] = {}
        self.plans: dict[tuple[str, int], PlaybackPlan | None] = {}
        self.clips: dict[tuple[str, str], list[tuple[str, float, int]]] = {}
        self.actions: dict[tuple[str, str, int], Any] = {}

    def model_clips(self, cfg: str, model: Any) -> list[tuple[str, float, int]]:
        key = (cfg, str(model.get(actor_builder.SOURCE_KEY, model.name)))
        found = self.clips.get(key)
        if found is None:
            found = self.clips[key] = model_clips(model)
        return found

    def action(self, cfg: str, model: Any, position: int, load: bool) -> Any:
        """The Action of clip ``position`` of ``model`` (loaded from the game files when ``load``)."""
        key = (cfg, str(model.get(actor_builder.SOURCE_KEY, model.name)), position)
        if key in self.actions:
            return self.actions[key]
        action = clip_action(model, position, self.fps)
        if action is None and load and self.fs is not None:
            try:
                action = load_clip(model, position, self.fs, self.fps)
            except Exception as exc:
                log.warning("clip %d of %s: %s", position, model.name, exc)
        self.actions[key] = action
        return action


def _clip_info(
    cache: _StripCache, cfg: str, objects: dict[str, Any]
) -> Callable[[str, int], tuple[float, float, int] | None]:
    def info(target: str, position: int) -> tuple[float, float, int] | None:
        model = objects.get(target)
        if model is None or model.type != "ARMATURE":
            return None
        clips = cache.model_clips(cfg, model)
        if not 0 <= position < len(clips):
            return None
        action = cache.action(cfg, model, position, True)
        if action is None:
            return None
        return float(action.get(DURATION, 0.0)), clips[position][1], clips[position][2]

    return info


def _clear_strips(made: dict[str, Any]) -> None:
    for obj in made["parts"]:
        data = obj.animation_data
        if data is not None:
            for track in [t for t in data.nla_tracks if t.name.startswith(TRACK)]:
                data.nla_tracks.remove(track)


def _file_system(context: Any) -> Any:
    try:
        from ..services.project_service import ProjectService

        return ProjectService(context).file_system()
    except Exception:
        log.warning("no game folder: feedback actors are not animated", exc_info=True)
        return None


def _unit_sequences(context: Any, cache: _StripCache, cfg: str) -> dict[int, Any]:
    """The sequences of the unit library entry of ``cfg`` by sequence id (first wins), cached per apply."""
    found = cache.sequences.get(cfg)
    if found is not None:
        return found
    found = {}
    unit = actor_builder.unit_collection(context, cfg)
    unit_root = None if unit is None else next((o for o in unit.all_objects if str(o.anno.kind) == kinds.ASSET), None)
    if unit_root is not None:
        for sequence in asset_sequences(unit_root):
            found.setdefault(sequence.sequence_id, sequence)
    cache.sequences[cfg] = found
    return found


def _sequence(sequences: dict[int, Any], sequence_id: int, fallback: bool = True) -> Any:
    """The unit's sequence for ``sequence_id``; with ``fallback`` the closest one (``closest_sequence``)."""
    if not fallback:
        return sequences.get(sequence_id)
    found = closest_sequence(sequence_id, sequences)
    return None if found is None else sequences[found]


def _build_strips(context: Any, timeline: Any, made: dict[str, Any], cache: _StripCache) -> None:
    _clear_strips(made)
    if not made["src"]:
        return
    cfg = timeline.unit_cfg
    info = _clip_info(cache, cfg, made["src"])
    names = ConditionCatalog.fallback()
    fps = cache.fps
    for segment in timeline.segments:
        sid = segment.sequence_id
        if sid < 0:
            continue
        if (cfg, sid) not in cache.plans:
            sequence = _sequence(_unit_sequences(context, cache, cfg), sid, cache.fallback)
            cache.plans[cfg, sid] = PlaybackPlan.build(sequence, info, names.name) if sequence is not None else None
        plan = cache.plans[cfg, sid]
        if plan is None:
            continue
        for target, position, start, _end, length, playback, repeats in plan.clips:
            model = made["src"].get(target)
            action = cache.action(cfg, model, position, False) if model is not None else None
            if action is None:
                continue
            begin = segment.start + start
            end = segment.end if plan.looped else min(segment.end, begin + length * playback * repeats)
            _add_clip(model, action, begin, end, playback, fps)


def _freeze(made: dict[str, Any]) -> None:
    """Statue mode: pose each armature once with the first frame of its first clip and drop its strips. A posed
    armature without animation is evaluated once, not every frame; the actor still walks its path."""
    for obj in made["parts"]:
        data = obj.animation_data
        if obj.type != "ARMATURE" or data is None:
            continue
        track = next((t for t in data.nla_tracks if t.name == TRACK), None)
        strip = min(track.strips, key=lambda st: st.frame_start, default=None) if track is not None else None
        if strip is not None and strip.action is not None:
            data.action = strip.action
            obj[_POSE_KEY] = f"{strip.action.name}@{strip.action_frame_start:.3f}"
            if strip.action_slot is not None:
                data.action_slot = strip.action_slot
            obj.pose.apply_pose_from_action(strip.action, evaluation_time=strip.action_frame_start)
            data.action = None
    _clear_strips(made)


def _bake_frozen(context: Any, actors: list[dict[str, Any]]) -> None:
    """Bake the posed skinned meshes of frozen actors into plain meshes and drop their Armature modifiers.

    Moving the holder moves the armature object, and an Armature modifier depends on that transform: every walking
    actor was re-skinned every frame although its pose never changes. A baked mesh only moves. Actors in the same
    pose share one baked mesh. Holders and state-toggled parts get scale 1 for the bake (a zero scale makes the
    deform matrices singular); the next ``_place`` writes them again.
    """
    skinned = []
    for made in actors:
        made["holder"].scale = (1.0, 1.0, 1.0)
        for part in made["parts"]:
            if actor_builder.SCALE_KEY in part:
                part.scale = tuple(part[actor_builder.SCALE_KEY])
            mods = [m for m in getattr(part, "modifiers", ()) if m.type == "ARMATURE" and m.object is not None]
            if part.type == "MESH" and mods:
                skinned.append((part, mods))
    if not skinned:
        return
    depsgraph = context.evaluated_depsgraph_get()
    shared: dict[tuple[Any, ...], Any] = {}
    for part, mods in skinned:
        armature = mods[0].object
        action = armature.get(_POSE_KEY, "")
        key = (part.data.as_pointer(), armature.data.as_pointer(), action)
        mesh = shared.get(key)
        if mesh is None:
            mesh = bpy.data.meshes.new_from_object(
                part.evaluated_get(depsgraph), preserve_all_data_layers=True, depsgraph=depsgraph
            )
            mesh[actor_builder.BAKED_KEY] = True
            shared[key] = mesh
        for mod in mods:
            part.modifiers.remove(mod)
        actor_builder.use_mesh(part, mesh)


def _add_clip(armature: Any, action: Any, begin: float, end: float, playback: float, fps: float) -> None:
    """Play ``action`` from ``begin`` to ``end`` seconds on the actor's single feedback track.

    Unlike the sequence preview's ``add_strip`` a strip may end mid-clip, so strips never overlap and never stack into
    a second track (whose held last frame would freeze everything below it). Every strip holds its last frame until
    the next one starts: a Wait keeps the last clip.
    """
    data = armature.animation_data or armature.animation_data_create()
    track = next((t for t in data.nla_tracks if t.name == TRACK), None)
    if track is None:
        track = data.nla_tracks.new()
        track.name = TRACK
    previous_end = max((st.frame_end for st in track.strips), default=0.0)
    first = max(round(FIRST_FRAME + begin * fps), math.ceil(previous_end))  # strips come in time order
    last = round(FIRST_FRAME + end * fps)
    if last <= first:
        return
    strip = track.strips.new(action.name, first, action)
    if len(action.slots):
        strip.action_slot = action.slots[0]
    span = max(action.frame_range[1] - action.frame_range[0], 1.0)
    strip.scale = max(playback, 1e-3)
    strip.repeat = max((last - first) / (span * strip.scale), 1e-3)
    strip.extrapolation = "HOLD_FORWARD"


# ------------------------------------------------------------------------------------------- per frame work


def _segment_masks(context: Any, cache: _StripCache, timeline: Any) -> list[int]:
    """Per segment, the condition bits the State tracks of its unit sequence set (0 without a sequence)."""
    sequences = _unit_sequences(context, cache, timeline.unit_cfg) if timeline.unit_cfg else {}
    masks = []
    for segment in timeline.segments:
        sequence = _sequence(sequences, segment.sequence_id, cache.fallback) if segment.sequence_id >= 0 else None
        masks.append(unsigned(sequence.state_mask()) if sequence is not None else 0)
    return masks


def _toggles(parts: list[Any]) -> list[tuple[Any, list[int], tuple[float, ...]]]:
    """(object, its VISIBILITY conditions, its own scale) of the parts a unit state shows (tools in a hand)."""
    found = []
    for part in parts:
        conditions = part.get(actor_builder.VIS_KEY)
        if conditions:
            found.append(
                (part, [int(c) for c in conditions], tuple(part.get(actor_builder.SCALE_KEY, (1.0, 1.0, 1.0))))
            )
    return found


def _entry(
    key: tuple[int, int],
    timeline: Any,
    made: dict[str, Any],
    hidden: bool,
    masks: list[int] | None = None,
) -> dict[str, Any]:
    segments = timeline.segments
    return {
        "toggles": _toggles(made["parts"]),
        "masks": masks if masks is not None else [0] * len(segments),
        "mask": None,
        "key": key,
        "config": key[0],
        "holder": made["holder"],
        "parts": made["parts"],
        "segments": segments,
        "starts": [s.start for s in segments],
        "hidden": hidden,
        "visible": None,
    }


def _place(entry: dict[str, Any], seconds: float) -> None:
    segments = entry["segments"]
    if not segments:
        return
    i = bisect_right(entry["starts"], seconds) - 1
    i = 0 if i < 0 else min(i, len(segments) - 1)
    seg = segments[i]
    span = seg.end - seg.start
    t = (seconds - seg.start) / span if span > 1e-9 else 1.0
    t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
    path = seg.path
    if len(path) > 1:
        f = t * (len(path) - 1)
        j = min(int(f), len(path) - 2)
        a, b, u = path[j], path[j + 1], f - j
    else:
        a, b, u = seg.origin, seg.target, t
    x = a[0] + (b[0] - a[0]) * u
    y = a[1] + (b[1] - a[1]) * u
    z = a[2] + (b[2] - a[2]) * u
    yaw = seg.yaw_from + (seg.yaw_to - seg.yaw_from) * t
    holder = entry["holder"]
    # A segment where the actor is gone (inside a building) shrinks its holder to zero: toggling hide_viewport makes
    # Blender rebuild the whole depsgraph (~100 ms with a forum full of actors, every time any actor comes or goes).
    shown = bool(seg.visible)
    scale = seg.scale if shown else 0.0
    # file (x, y up, z) -> Blender (x, z, y), see core.geometry.coordinate_system. A shrunk actor is placed once per
    # segment (where it is when the segment is reached): moving it along its hidden path re-evaluated and re-skinned
    # its unit every frame for nothing, and most of a forum's actors are inside at any time
    # Its clips are never muted: Blender drops a muted track's action from the depsgraph relations and unmuting does
    # not bring it back, so units that came out of a building slid along in one pose (muting saved almost nothing)
    pose = (x, z, y, yaw, scale) if shown else (i,)
    if pose != entry.get("pose"):  # an idle actor writes nothing: every write re-evaluates its unit
        entry["pose"] = pose
        holder.location = (x, z, y)
        # yaw is RotationY, which the dummy mapper also uses as the Blender Z rotation
        holder.rotation_euler = (0.0, 0.0, yaw)
        holder.scale = (scale, scale, scale)
    toggles = entry["toggles"]
    if toggles:
        mask = entry["masks"][i]
        if mask != entry["mask"]:
            entry["mask"] = mask
            for part, conditions, own in toggles:
                part.scale = own if actor_builder.shown_in(conditions, mask) else (0.0, 0.0, 0.0)
    visible = not entry["hidden"]  # only the user's per-config switch hides the objects (rare)
    if visible != entry["visible"]:
        entry["visible"] = visible
        for part in entry["parts"]:
            part.hide_viewport = not visible
            part.hide_render = not visible


def update(scene: Any) -> None:
    """Frame handler body: place every actor of every shown asset at the current time."""
    seconds = (scene.frame_current + scene.frame_subframe - FIRST_FRAME) / scene_fps(scene)
    states = _states()
    for uid, state in list(states.items()):
        if not state["shown"]:
            continue
        root = _root(uid)
        if root is None:  # the asset is gone: forget it, or every frame would rescan all objects for its uid
            del states[uid]
            continue
        try:
            for entry in state["entries"]:
                _place(entry, seconds)
        except ReferenceError:  # objects gone (undo): rebuild
            state["entries"] = []
            schedule_resim(root)
        except Exception:
            log.exception("feedback actors of %s failed at %.2f s", root.name, seconds)


# ------------------------------------------------------------------------------------------------ apply
def _reapply(uid: str) -> None:
    root = _root(uid)
    result = _state(uid)["result"]
    if root is not None and result is not None and bool(root.anno_feedback_preview.show):
        try:
            apply(root, result)
        except Exception:
            report_error(f"feedback actors of {root.name} could not be rebuilt after the unit build", logger=log)


def _units_ready(uid: str) -> None:
    """The unit library finished building: re-apply so the arrows become units.

    Actors built inside the build's completion callback (right after the new library blends were linked) stood
    still: their NLA strips only played after a later apply. So apply now for the units, and once more from a timer,
    which reuses the actors and only re-adds their strips.
    """
    _reapply(uid)
    st = _state(uid)
    if st.get("units_pending"):
        return
    st["units_pending"] = True

    def later() -> None:
        _state(uid)["units_pending"] = False
        # Reusing the actors and only re-adding their strips was not enough: they still slid along in one pose until
        # "Animate" was toggled (which builds fresh actors). Drop the signature so this pass rebuilds them too.
        root = _root(uid)
        collection = actor_builder.collection_of(root) if root is not None else None
        if collection is not None and collection.get(actor_builder.SIGNATURE_KEY) is not None:
            del collection[actor_builder.SIGNATURE_KEY]
        _reapply(uid)

    add_timer(__name__, later, DEBOUNCE)


def apply(root: Any, result: SimResult) -> None:
    """Rebuild the actors (when the actor set changed), their NLA strips and the range; place them now."""
    context = bpy.context
    scene = context.scene
    state = state_of(root)
    props = root.anno_feedback_preview
    lod = str(props.unit_lod)
    uid = ensure_uid(root)
    cache = _StripCache(_file_system(context), scene_fps(scene), bool(props.sequence_fallback))
    masks: dict[tuple[int, int], list[int]] = {}
    for timeline in result.timelines:
        key = (timeline.config_key, timeline.actor)
        try:
            masks[key] = _segment_masks(context, cache, timeline)
        except Exception:
            report_error(f"states of feedback actor {key} failed", logger=log)
    used = {key: frozenset(found) for key, found in masks.items()}
    with_props = bool(props.show_props)
    frozen = not props.animate
    actors = actor_builder.find(root, result, lod, with_props, used, frozen) or actor_builder.build(
        context, root, result, lambda: _units_ready(uid), lod=lod, props=with_props, masks=used, frozen=frozen
    )
    hidden = {int(h.config_key) for h in props.hidden if h.hidden}
    entries = []
    for timeline in result.timelines:
        key = (timeline.config_key, timeline.actor)
        made = actors[key]
        try:
            _build_strips(context, timeline, made, cache)
            if frozen:
                _freeze(made)
        except Exception:
            report_error(f"clips of feedback actor {key} failed", logger=log)
        entries.append(_entry(key, timeline, made, timeline.config_key in hidden, masks.get(key)))
    if frozen:
        try:
            _bake_frozen(context, list(actors.values()))
        except Exception:
            report_error("frozen feedback actors could not be baked", logger=log)
    _apply_materials(root, entries)
    state["entries"] = entries
    state["result"] = result
    state["shown"] = True
    props.window_used = float(result.window)
    actor_builder.set_excluded(root, False)
    _sync_range(root, scene, _window_seconds(root, result))
    update(scene)


def _loop_choice(props: Any, group: Any) -> dict[int, int] | None:
    """The forced loop per config (clamped to the config's loops); None when the loop is left to the sim."""
    if not int(props.loop) or group is None:
        return None
    return {c.key: min(int(props.loop), max(len(c.loops) - 1, 0)) for c in read_configs(group)}


def resimulate_now(context: Any, root: Any) -> None:
    state = state_of(root)
    state["pending"] = False
    props = root.anno_feedback_preview
    window = None if props.window_auto else float(props.window_seconds)
    group = find_feedback_group(root)
    result = simulate(
        context,
        root,
        int(props.seed),
        _loop_choice(props, group),
        window,
        bool(props.roll_create_chance),
        bool(props.sequence_fallback),
    )
    if result is None:
        log.warning("feedback simulation of %s gave no result", root.name)
        return
    apply(root, result)


def _refresh_sequence(context: Any, root: Any) -> None:
    """A running building sequence preview repeats over the new window: rebuild its strips."""
    uid = str(root.anno.asset.active_sequence_uid)
    if uid:
        preview_driver.start_sequence(root, uid, _file_system(context))
        result = state_of(root)["result"]
        if result is not None:
            _sync_range(root, context.scene, _window_seconds(root, result))


def show(context: Any, root: Any, on: bool) -> None:
    """Switch the feedback preview of ``root`` on or off (idempotent)."""
    props = root.anno_feedback_preview
    if bool(props.show) != on:
        props.show = on
    state = state_of(root)
    if on:
        if not state["shown"]:
            resimulate_now(context, root)
            _refresh_sequence(context, root)
        return
    state["shown"] = False
    actor_builder.set_excluded(root, True)
    _restore_range(root, context.scene)


def reroll(context: Any, root: Any) -> None:
    root.anno_feedback_preview.seed = random.randrange(1, 2**31 - 1)
    resimulate_now(context, root)


def extend(context: Any, root: Any) -> None:
    """Add another round to the window (switches to a custom window)."""
    props = root.anno_feedback_preview
    result = state_of(root)["result"] or cached_result(root)
    rounds = [t.round_ends[0] for t in (result.timelines if result else ()) if t.round_ends]
    base = result.window if result else float(props.window_seconds)
    props.window_auto = False
    props.window_seconds = base + (max(rounds) if rounds else 10.0)
    resimulate_now(context, root)


def fit_range(context: Any, root: Any) -> None:
    props = root.anno_feedback_preview
    result = state_of(root)["result"]
    props.range_synced = True
    props.range_last_start = props.range_last_end = 0
    if result is not None and props.show:
        _sync_range(root, context.scene, _window_seconds(root, result))


def clear(context: Any, root: Any) -> None:
    """Remove every actor, strip and cache of ``root`` and restore the range."""
    state = state_of(root)
    state["shown"] = False
    state["entries"] = []
    state["result"] = None
    actor_builder.clear(root)
    _restore_range(root, context.scene)
    clear_cache(root)
    if root.anno_feedback_preview.show:
        root.anno_feedback_preview.show = False


# --------------------------------------------------------------------------------------------- scheduling
def schedule_resim(root: Any) -> None:
    """Debounce a re-sim of ``root`` (only when its preview is on)."""
    if root is None or not root.anno_feedback_preview.show:
        return
    state = state_of(root)
    if state["pending"]:
        return
    state["pending"] = True
    uid = ensure_uid(root)

    def run() -> None:
        target = _root(uid)
        st = _state(uid)
        if target is None or not st["pending"]:
            st["pending"] = False
            return
        try:
            if target.anno_feedback_preview.show:
                resimulate_now(bpy.context, target)
        except Exception:
            log.exception("feedback re-sim of %s failed", target.name)
        finally:
            st["pending"] = False

    add_timer(__name__, run, DEBOUNCE)


def schedule_show(root: Any) -> None:
    """The ``show`` property changed: bring the preview in line with it from a timer."""
    uid = ensure_uid(root)

    def run() -> None:
        target = _root(uid)
        if target is None:
            return
        try:
            show(bpy.context, target, bool(target.anno_feedback_preview.show))
        except Exception:
            log.exception("feedback preview toggle of %s failed", target.name)

    add_timer(__name__, run)


def _apply_materials(root: Any, entries: list[dict[str, Any]]) -> None:
    """Simple or full unit materials, per the root's setting (``unit_materials``)."""
    try:
        parts = (part for entry in entries for part in entry["parts"])
        unit_materials.apply(parts, bool(root.anno_feedback_preview.simple_materials))
    except Exception:
        report_error(f"unit materials of the feedback preview of {root.name} failed", logger=log)


def schedule_materials(root: Any) -> None:
    """The simple-materials switch changed: rebuild the actors, which get their materials in ``apply``."""
    collection = actor_builder.collection_of(root)
    if collection is not None and collection.get(actor_builder.SIGNATURE_KEY) is not None:
        del collection[actor_builder.SIGNATURE_KEY]
    schedule_resim(root)


def schedule_visibility(root: Any) -> None:
    """A config's eye changed: refresh the hidden flags and the frame from a timer."""
    uid = ensure_uid(root)

    def run() -> None:
        target = _root(uid)
        if target is None:
            return
        hidden = {int(h.config_key) for h in target.anno_feedback_preview.hidden if h.hidden}
        for entry in _state(uid)["entries"]:
            entry["hidden"] = entry["config"] in hidden
            entry["visible"] = None
            entry["pose"] = None
            entry["mask"] = None
        scenes = target.users_scene
        update(scenes[0] if scenes else bpy.context.scene)

    add_timer(__name__, run)


# ---------------------------------------------------------------------------------------------- handlers
def _owner_of(obj: Any) -> Any:
    seen = 0
    while obj is not None and seen < 256:
        if str(obj.anno.kind) == kinds.ASSET:
            return obj
        obj = obj.parent
        seen += 1
    return None


def on_updates(object_updates: Iterable[Any], curve_updates: Iterable[Any]) -> None:
    """Only edits of this asset's dummies / spline curves / feedback groups schedule a re-sim."""
    shown = {uid for uid, s in _states().items() if s["shown"]}
    if not shown:
        return
    roots: set[str] = set()
    curves = {change.id.original for change in curve_updates}
    owners = [c.id.original for c in object_updates if str(c.id.original.anno.kind) in _KINDS]
    if curves:  # one scan for all changed curves instead of one per curve
        owners += [o for o in bpy.data.objects if o.data in curves and str(o.anno.kind) == kinds.FEEDBACK_SPLINE]
    for owner in owners:
        root = _owner_of(owner)
        if root is not None and get_uid(root) in shown:
            roots.add(get_uid(root))
    for uid in roots:
        schedule_resim(_root(uid))


def on_load(*_args: Any) -> None:
    """After a .blend load: drop the caches and rebuild the shown previews (actors are rebuilt from the data)."""
    _states().clear()
    for root in bpy.data.objects:
        if str(root.anno.kind) == kinds.ASSET and root.anno_feedback_preview.show:
            schedule_resim(root)


def on_undo_redo(*_args: Any) -> None:
    """Undo/redo may free the NLA tracks the cached entries point to: drop them and re-sim."""
    for uid, state in list(_states().items()):
        state["entries"] = []
        if state["shown"]:
            schedule_resim(_root(uid))


def _make(target: Callable[..., None], name: str) -> Callable[..., None]:
    @persistent  # type: ignore[untyped-decorator]
    def handler(*args: Any) -> None:
        try:
            target(*args)
        except Exception:
            log.exception("feedback %s handler failed", name)

    setattr(handler, _MARK, True)
    return handler


def _on_frame(scene: Any, *_args: Any) -> None:
    update(scene)


def _dispatched(buckets: Buckets) -> None:
    on_updates(buckets.get(bpy.types.Object, ()), buckets.get(bpy.types.Curve, ()))


def register_extra() -> None:
    unregister_extra()
    # pre, not post: actors moved after the frame's evaluation made Blender evaluate every moved unit a second time
    bpy.app.handlers.frame_change_pre.append(_make(_on_frame, "frame"))
    bpy.app.handlers.load_post.append(_make(on_load, "load"))
    bpy.app.handlers.undo_post.append(_make(on_undo_redo, "undo"))
    bpy.app.handlers.redo_post.append(_make(on_undo_redo, "redo"))
    subscribe(__name__, (bpy.types.Object, bpy.types.Curve), _dispatched)


def unregister_extra() -> None:
    unsubscribe(__name__)
    cancel_timers(__name__)
    for handlers in (
        bpy.app.handlers.frame_change_post,
        bpy.app.handlers.frame_change_pre,
        bpy.app.handlers.load_post,
        bpy.app.handlers.undo_post,
        bpy.app.handlers.redo_post,
    ):
        for handler in [h for h in handlers if getattr(h, _MARK, False)]:
            handlers.remove(handler)
