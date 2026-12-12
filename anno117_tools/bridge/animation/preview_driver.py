"""Sequence and clip preview: NLA strips on the armatures, frame range, markers, bits over time.

The sequence's bits are a second layer of the condition state (``sequence_conditions``); a frame handler updates
it from the cached plan and runs the light ``apply_state(root, playback=True)`` only when the mask changes.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import bpy

from ...core.game_data.condition_catalog import ConditionCatalog
from ...core.sequences.playback_plan import PlaybackPlan
from .. import kinds
from ..feedback.object_uid import ensure_uid, get_uid
from ..mapping.condition_state import REALIZED_KEY, apply_state, show_hidden, signed, unsigned
from ..particles.particle_preview import restart
from ..session_state import get_session
from .animation_loader import DURATION, clip_action, load_clip, scene_fps
from .sequence_rows import asset_sequences, model_clips, sequence_by_uid
from .sway import apply_sway, clear_sway, sway_parts

log = logging.getLogger(__name__)

TRACK = "anno_preview"
MARKER = "anno:"
FIRST_FRAME = 1
_SWAY_LAST = "anno117_sway_last"  # scene properties while playing: the last timeline time and the time looped away
_SWAY_LOOPED = "anno117_sway_looped"


def _plans() -> dict[tuple[str, str], PlaybackPlan]:
    return get_session().sequence_plans


def _objects_of(root: Any) -> Iterator[Any]:
    stack = list(root.children)
    while stack:
        obj = stack.pop()
        yield obj
        stack.extend(obj.children)


def asset_roots(scene: Any) -> list[Any]:
    """Every asset root of ``scene``. The frame handlers ask on every frame; scanning all objects then cost ~8 ms
    with a feedback preview (thousands of actor objects), so the root names are cached until the object count
    changes or a cached root is renamed, removed or no longer an asset."""
    cache = get_session().asset_roots
    key = scene.as_pointer()
    count = len(scene.objects)
    cached = cache.get(key)
    if cached is not None and cached[0] == count:
        objects = scene.objects
        found = [objects.get(name) for name in cached[1]]
        if all(o is not None and str(o.anno.kind) == kinds.ASSET for o in found):
            return found
    found = [o for o in scene.objects if str(o.anno.kind) == kinds.ASSET]
    cache[key] = (count, [o.name for o in found])
    return found


def preview_roots(scene: Any) -> list[Any]:
    return [o for o in asset_roots(scene) if o.anno.asset.active_sequence_uid]


def has_preview(armature: Any) -> bool:
    data = armature.animation_data
    return data is not None and any(t.name.startswith(TRACK) for t in data.nla_tracks)


def _clear_tracks(armature: Any) -> None:
    data = armature.animation_data
    if data is None:
        return
    for track in [t for t in data.nla_tracks if t.name.startswith(TRACK)]:
        data.nla_tracks.remove(track)
    armature.pose.bones.foreach_set("location", [0.0] * 3 * len(armature.pose.bones))
    armature.pose.bones.foreach_set("rotation_quaternion", [1.0, 0.0, 0.0, 0.0] * len(armature.pose.bones))


def add_strip(
    armature: Any, action: Any, start: float, playback: float, repeats: float, fps: float, track_name: str = TRACK
) -> None:
    """Put ``action`` on a track named ``track_name*`` of ``armature`` at ``start`` seconds (a new track on overlap)."""
    data = armature.animation_data or armature.animation_data_create()
    frame = FIRST_FRAME + start * fps
    for track in [t for t in data.nla_tracks if t.name.startswith(track_name)]:
        try:
            strip = track.strips.new(action.name, round(frame), action)
            break
        except RuntimeError:  # overlaps a strip of that track
            continue
    else:
        track = data.nla_tracks.new()
        track.name = track_name
        strip = track.strips.new(action.name, round(frame), action)
    if len(action.slots):
        strip.action_slot = action.slots[0]
    strip.scale = max(playback, 1e-3)
    strip.repeat = max(repeats, 1.0)
    strip.extrapolation = "HOLD_FORWARD" if strip == track.strips[0] else "NOTHING"


_add_strip = add_strip


def _set_markers(scene: Any, plan: PlaybackPlan | None, fps: float) -> None:
    for marker in [m for m in scene.timeline_markers if m.name.startswith(MARKER)]:
        scene.timeline_markers.remove(marker)
    if plan is None:
        return
    for seconds, label in plan.markers:
        scene.timeline_markers.new(f"{MARKER}{label}", frame=FIRST_FRAME + round(seconds * fps))


def _frame_range(scene: Any, seconds: float, fps: float) -> None:
    scene.frame_start = FIRST_FRAME
    scene.frame_end = FIRST_FRAME + max(round(seconds * fps) - 1, 1)


def _clip_info(fs: Any, fps: float, missing: list[str]) -> Any:
    def info(target: str, position: int) -> tuple[float, float, int] | None:
        model = bpy.data.objects.get(target)
        if model is None or model.type != "ARMATURE":
            return None
        clips = model_clips(model)
        if not 0 <= position < len(clips):
            missing.append(f"{target}: no animation {position}")
            return None
        action = clip_action(model, position, fps)
        if action is None and fs is not None:
            try:
                action = load_clip(model, position, fs, fps)
            except Exception as exc:
                log.warning("clip %d of %s: %s", position, target, exc)
                missing.append(f"{target}: {exc}")
                return None
        if action is None:
            return None
        return float(action.get(DURATION, 0.0)), clips[position][1], clips[position][2]

    return info


def build_plan(root: Any, fs: Any, missing: list[str] | None = None, persist: bool = True) -> PlaybackPlan | None:
    """Plan the root's active sequence, loading clips through ``fs`` (None: only clips already loaded)."""
    asset = root.anno.asset
    sequence = sequence_by_uid(root, str(asset.active_sequence_uid))
    if sequence is None:
        return None
    names = ConditionCatalog.fallback()
    plan = PlaybackPlan.build(sequence, _clip_info(fs, scene_fps(bpy.context.scene), missing or []), names.name)
    uid = ensure_uid(root) if persist else get_uid(root)  # persist=False: no ID-property write (frame handler)
    if uid:
        _plans()[(uid, sequence.uid)] = plan
    return plan


def plan_of(root: Any) -> PlaybackPlan | None:
    uid = str(root.anno.asset.active_sequence_uid)
    if not uid:
        return None
    plan = _plans().get((get_uid(root), uid))
    return plan if plan is not None else build_plan(root, None, persist=False)


def _armatures(root: Any) -> list[Any]:
    return [o for o in _objects_of(root) if o.type == "ARMATURE"]


def _clear_effects(root: Any) -> None:
    for obj in _objects_of(root):
        if obj.anno.sequence_hidden:
            obj.anno.sequence_hidden = False
            show_hidden(obj)
        restart(obj, 0.0, sequence=False)


def _update_effects(root: Any, plan: PlaybackPlan, seconds: float, scene_seconds: float) -> None:
    """Show each effect during its track spans; a particle effect plays from the start of the span it is in."""
    for target in {name for name, _s, _e in plan.effects}:
        obj = bpy.data.objects.get(target)
        on = plan.effect_on(target, seconds)
        if obj is None or on is None:
            continue
        elapsed = plan.effect_elapsed(target, seconds)
        if elapsed is not None:
            restart(obj, scene_seconds - elapsed, sequence=True)
        if bool(obj.anno.sequence_hidden) == (not on):
            continue
        obj.anno.sequence_hidden = not on
        show_hidden(obj)


def _feedback_on(root: Any) -> bool:
    props = getattr(root, "anno_feedback_preview", None)
    return bool(props is not None and props.show)


def _plan_seconds(root: Any, plan: PlaybackPlan, seconds: float) -> float:
    """While the feedback preview runs, the sequence repeats inside its (longer) preview range."""
    if plan.cycle > 0.0 and _feedback_on(root):
        return seconds % plan.cycle
    return seconds


def _extra_cycles(root: Any, plan: PlaybackPlan) -> int:
    if plan.cycle <= 0.0 or not _feedback_on(root):
        return 0
    return min(int(root.anno_feedback_preview.window_used // plan.cycle) + 1, 200)


def scene_seconds(scene: Any) -> float:
    """The time the Scene Time node reports (frame 0 = 0 s), which the particle playback runs on."""
    return (scene.frame_current + scene.frame_subframe) / scene_fps(scene)


def current_seconds(scene: Any) -> float:
    return (scene.frame_current + scene.frame_subframe - FIRST_FRAME) / scene_fps(scene)


def _realized_subs(root: Any) -> list[Any]:
    """The sub-assets made real directly below ``root`` (not those inside them)."""
    found = []
    stack = list(root.children)
    while stack:
        obj = stack.pop()
        if obj.get(REALIZED_KEY) and str(obj.anno.kind) == kinds.ASSET:
            found.append(obj)
            continue
        stack.extend(obj.children)
    return found


def _inherited(root: Any) -> int:
    """The sequence bits of the asset a realized sub-asset sits in; 0 for a top-level asset."""
    if not root.get(REALIZED_KEY):
        return 0
    outer = _asset_root(root.parent)
    return unsigned(outer.anno.asset.sequence_conditions) if outer is not None else 0


def _start(root: Any, uid: str, fs: Any, problems: list[str]) -> PlaybackPlan | None:
    """Set up ``root``'s clips and bits for ``uid``, then its realized sub-assets for the same SequenceID."""
    scene = bpy.context.scene
    for armature in _armatures(root):
        _clear_tracks(armature)
    _clear_effects(root)
    root.anno.asset.active_sequence_uid = uid
    plan = build_plan(root, fs, problems) if uid else None
    seconds = current_seconds(scene)
    if plan is None:
        root.anno.asset.active_sequence_uid = ""
        root.anno.asset.sequence_conditions = signed(_inherited(root))
    else:
        fps = scene_fps(scene)
        for target, position, start, _end, _length, playback, repeats in plan.clips:
            model = bpy.data.objects.get(target)
            action = clip_action(model, position, fps) if model is not None else None
            if action is not None:
                _add_strip(model, action, start, playback, repeats, fps)
                for k in range(1, _extra_cycles(root, plan)):  # the sequence repeats in the feedback window
                    _add_strip(model, action, start + k * plan.cycle, playback, repeats, fps)
        root.anno.asset.sequence_conditions = signed(plan.mask_at(seconds) | _inherited(root))
        _update_effects(root, plan, seconds, scene_seconds(scene))
    sequence = sequence_by_uid(root, uid)
    for sub in _realized_subs(root):  # a sub-file plays its own sequence of the same id, or stays static
        match = (
            next((s for s in asset_sequences(sub) if s.sequence_id == sequence.sequence_id), None)
            if sequence is not None
            else None
        )
        _start(sub, match.uid if match is not None else "", fs, problems)
    return plan


def start_sequence(root: Any, uid: str, fs: Any) -> list[str]:
    """Preview sequence ``uid`` on ``root`` (replacing any preview); returns problems worth telling the user."""
    scene = bpy.context.scene
    problems: list[str] = []
    session = get_session()
    session.preview_applying = True
    try:
        plan = _start(root, uid, fs, problems)
        if plan is None:
            apply_state(root)
            return ["Sequence not found"]
        fps = scene_fps(scene)
        longest = max([plan.cycle, *(p.cycle for r in preview_roots(scene) if (p := plan_of(r)) is not None)])
        _frame_range(scene, longest, fps)
        _set_markers(scene, plan, fps)
        apply_state(root)
    finally:
        session.preview_applying = False
    return problems


def _stop(root: Any) -> None:
    for armature in _armatures(root):
        _clear_tracks(armature)
    _clear_effects(root)
    asset = root.anno.asset
    _plans().pop((get_uid(root), str(asset.active_sequence_uid)), None)
    asset.active_sequence_uid = ""
    asset.sequence_conditions = 0
    for sub in _realized_subs(root):
        _stop(sub)


def stop_sequence(root: Any) -> None:
    """End the preview of ``root`` and its sub-assets: clips off, sequence bits off; the user's own bits stay."""
    session = get_session()
    session.preview_applying = True
    try:
        _stop(root)
        if not preview_roots(bpy.context.scene):
            _set_markers(bpy.context.scene, None, 1.0)
        apply_state(root)
    finally:
        session.preview_applying = False


def play_clip(model: Any, position: int, fs: Any) -> Any:
    """Play one clip of ``model`` without a sequence (loops over the scene range). Returns the Action."""
    scene = bpy.context.scene
    fps = scene_fps(scene)
    root = _asset_root(model)
    if root is not None and root.anno.asset.active_sequence_uid:
        stop_sequence(root)
    action = load_clip(model, position, fs, fps)
    _clear_tracks(model)
    length = max(float(action.get(DURATION, 0.0)), 1.0 / fps)
    scale = model_clips(model)[position][1]
    _add_strip(model, action, 0.0, scale, 1.0, fps)
    _frame_range(scene, length * max(scale, 1e-3), fps)
    return action


def stop_clip(model: Any) -> None:
    _clear_tracks(model)


def _asset_root(obj: Any) -> Any:
    while obj is not None:
        if str(obj.anno.kind) == kinds.ASSET:
            return obj
        obj = obj.parent
    return None


def _depth(obj: Any) -> int:
    depth = 0
    while obj.parent is not None and depth < 256:
        obj = obj.parent
        depth += 1
    return depth


def _playing() -> bool:
    screen = getattr(bpy.context, "screen", None)
    return bool(screen is not None and screen.is_animation_playing)


def sway_roots(scene: Any) -> list[Any]:
    """Every asset root of the scene (sub-assets made real sway too)."""
    return asset_roots(scene)


_sway_time: dict[int, tuple[float | None, float]] = {}  # scene pointer -> (last timeline time, time looped away)
# root pointer -> names of its parts that can sway, found once per playback: walking every part's transformers each
# frame cost the forum ~50 ms a frame although none of its parts sways
_sway_cache: dict[int, list[str]] = {}


def _cached_sway_parts(root: Any) -> list[Any]:
    key = root.as_pointer()
    names = _sway_cache.get(key)
    if names is None:
        names = _sway_cache[key] = [o.name for o in sway_parts(root)]
    found = [bpy.data.objects.get(n) for n in names]
    return [o for o in found if o is not None]


def on_playback_stop(scene: Any) -> None:
    """Playback stopped: take the procedural sway off the parts again."""
    _sway_time.pop(scene.as_pointer(), None)
    _sway_cache.clear()
    for key in (_SWAY_LAST, _SWAY_LOOPED):  # properties left by older versions
        if key in scene:
            del scene[key]
    for root in sway_roots(scene):
        clear_sway(root)


def sway_seconds(scene: Any, seconds: float) -> float:
    """``seconds`` continued across playback loops, so a swing longer than the loop does not restart with it."""
    start, end = (
        (scene.frame_preview_start, scene.frame_preview_end)
        if scene.use_preview_range
        else (scene.frame_start, scene.frame_end)
    )
    loop = (end - start + 1) / scene_fps(scene)
    key = scene.as_pointer()
    last, looped = _sway_time.get(key, (None, 0.0))
    if last is not None and last - seconds > loop / 2.0:  # jumped back to the start of the loop
        looped += loop
    _sway_time[key] = (seconds, looped)
    return looped + seconds


def on_frame(scene: Any) -> None:
    """Frame change: update each previewed asset's sequence bits and effect visibility; sway while playing."""
    seconds = current_seconds(scene)
    if _playing():
        swaying = sway_seconds(scene, seconds)
        for root in sway_roots(scene):
            try:
                apply_sway(root, swaying, _cached_sway_parts(root))
            except Exception:
                log.exception("sway of %s failed at %.2f s", root.name, swaying)
    for root in sorted(preview_roots(scene), key=_depth):  # outer assets first: sub-assets inherit their bits
        try:
            plan = plan_of(root)
            if plan is None:
                continue
            local = _plan_seconds(root, plan, seconds)
            mask = plan.mask_at(local) | _inherited(root)
            _update_effects(root, plan, local, scene_seconds(scene))
            if mask != unsigned(root.anno.asset.sequence_conditions):
                root.anno.asset.sequence_conditions = signed(mask)
                apply_state(root, playback=True)
        except Exception:
            log.exception("sequence preview of %s failed at %.2f s", root.name, seconds)


def on_load(_scene: Any) -> None:
    """After a .blend load: re-attach the plans, or drop a preview whose plan cannot be built."""
    _plans().clear()
    _sway_time.clear()
    _sway_cache.clear()
    for scene in bpy.data.scenes:
        _restore_plans(scene)


def _restore_plans(scene: Any) -> None:
    for root in preview_roots(scene):
        try:
            if build_plan(root, None) is None:
                root.anno.asset.active_sequence_uid = ""
                root.anno.asset.sequence_conditions = 0
                apply_state(root)
        except Exception:
            log.exception("sequence preview of %s could not be restored", root.name)
