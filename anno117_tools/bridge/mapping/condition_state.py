"""The active condition state of an asset: which transformers apply, where objects stand, what shows.

Rules : an ORIENTATION_TRANSFORM applies when all its condition bits are on, the last one that
applies drives the object, Conditions 0 always applies. A VISIBILITY_TRANSFORM shows its part when one of its bits
is on (0: always), as the toolbox viewer does. Other transformers with Conditions match like an ORIENTATION.

Everything here works on the Blender-side property data, so a move is written into the bound ORIENTATION at once.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Any

import bpy
import numpy as np
from mathutils import Matrix

from ...core.domain.transform import Transform
from ...core.domain.uid import new_uid
from ...core.geometry.coordinate_system import blender_matrix_to_transform, transform_to_blender_matrix
from ...core.schema.field_spec import FieldKind
from .. import kinds
from ..animation.sequence_rows import asset_sequences
from ..particles.particle_preview import sync_color, sync_visibility
from ..properties.field_access import find_field, get_scalar, get_vector, set_scalar, set_vector
from ..session_state import get_session
from .bone_link import bone_name_for_hash, joint_parented, set_joint_local
from .transform_binding import SWAY_KEY, orientation_matches, sway_free_basis, sway_free_world

log = logging.getLogger(__name__)

UNSIGNED = 0xFFFFFFFF
TRANSFORMER_LIST = "Transformer"
ORIENTATION = "ORIENTATION_TRANSFORM"
VISIBILITY = "VISIBILITY_TRANSFORM"
BONELINK = "BONELINK_TRANSFORM"
COLOR = "COLOR_TRANSFORM"
ANIMATION = "ANIMATION_TRANSFORM"
REALIZED_KEY = "anno117_realized"  # custom property of the ASSET root of a sub-file made real under a FILE
_DEFAULTS = Transform()
_WATCHED_FIELDS = frozenset({"Conditions", "Position", "Rotation", "Scale", "NonUniformScale", "BoneHash", "ModelID"})


def unsigned(value: int) -> int:
    return int(value) & UNSIGNED


def signed(value: int) -> int:
    """``value`` as stored by a signed 32 bit IntProperty."""
    value = unsigned(value)
    return value - (1 << 32) if value >= 1 << 31 else value


def conditions_of(sub: Any) -> int:
    value = get_scalar(sub.fields, "Conditions", 0)
    return unsigned(value) if isinstance(value, int) else 0


def matches(spec: str, conditions: int, active: int) -> bool:
    """Whether a transformer of ``spec`` with ``conditions`` applies under ``active``."""
    if spec == VISIBILITY:
        return conditions == 0 or bool(conditions & unsigned(active))
    return orientation_matches(conditions, active)


def transformer_subs(data: Any) -> list[Any]:
    """The top-level Transformer sub-elements of ``data``, in list order."""
    return [s for s in data.sub_elements if s.list_key == TRANSFORMER_LIST and int(s.parent) == -1]


def bound_position(data: Any, active: int) -> int:
    """Position in the Transformer list of the ORIENTATION driving the object under ``active`` (-1: none)."""
    found = -1
    for position, sub in enumerate(transformer_subs(data)):
        if sub.spec == ORIENTATION and orientation_matches(conditions_of(sub), active):
            found = position
    return found


def winners(data: Any, active: int, subs: list[Any] | None = None) -> dict[str, int]:
    """Per transformer type, the position of the last entry matching ``active``: each type applies on its own, so
    an ORIENTATION, an animation and a colour transformer can all be active at once. VISIBILITY entries are left
    out, as every one of them counts (``visible``). ``subs``: ``transformer_subs(data)`` when already at hand."""
    found: dict[str, int] = {}
    for position, sub in enumerate(transformer_subs(data) if subs is None else subs):
        if sub.spec != VISIBILITY and matches(str(sub.spec), conditions_of(sub), active):
            found[str(sub.spec)] = position
    return found


def visible(data: Any, active: int) -> bool:
    return all(matches(VISIBILITY, conditions_of(s), active) for s in transformer_subs(data) if s.spec == VISIBILITY)


def asset_root(obj: Any) -> Any:
    seen = 0
    while obj is not None and seen < 256:
        if str(obj.anno.kind) == kinds.ASSET:
            return obj
        obj = obj.parent
        seen += 1
    return None


def effective_conditions(root: Any) -> int:
    """The state the viewport shows: the user's bits | the previewed sequence's bits at this frame."""
    asset = root.anno.asset
    return unsigned(asset.active_conditions) | unsigned(asset.sequence_conditions)


def active_of(obj: Any) -> int:
    root = asset_root(obj)
    return effective_conditions(root) if root is not None else 0


def _transform_of(sub: Any) -> Transform:
    def comps(key: str, fallback: tuple[float, ...]) -> tuple[float, ...]:
        values = get_vector(sub.fields, key) or ()
        return (
            tuple(float(v) if v is not None else f for v, f in zip(values, fallback, strict=False))
            + fallback[len(values) :]
        )

    scale = get_scalar(sub.fields, "Scale", _DEFAULTS.scale)
    p = comps("Position", _DEFAULTS.position)
    r = comps("Rotation", _DEFAULTS.rotation)
    n = comps("NonUniformScale", _DEFAULTS.non_uniform_scale)
    return Transform(
        position=(p[0], p[1], p[2]),
        rotation=(r[0], r[1], r[2], r[3]),
        scale=float(scale) if isinstance(scale, (int, float)) else _DEFAULTS.scale,
        non_uniform_scale=(n[0], n[1], n[2]),
    )


def _write_transform(sub: Any, old: Transform, new: Transform) -> None:
    """Write the parts of ``new`` that differ from ``old``; absent fields stay absent while they keep the default."""
    pairs = (
        ("Position", old.position, new.position, _DEFAULTS.position),
        ("Rotation", old.rotation, new.rotation, _DEFAULTS.rotation),
        ("NonUniformScale", old.non_uniform_scale, new.non_uniform_scale, _DEFAULTS.non_uniform_scale),
    )
    for key, before, after, default in pairs:
        if np.allclose(before, after, atol=1e-6):
            continue
        if sub.fields.get(key) is None and np.allclose(after, default, atol=1e-6):
            continue
        set_vector(sub.fields, key, after)
    if abs(old.scale - new.scale) > 1e-6 and not (sub.fields.get("Scale") is None and abs(new.scale - 1.0) <= 1e-6):
        set_scalar(sub.fields, "Scale", FieldKind.FLOAT, new.scale)


def _local(obj: Any, root: Any) -> Any:
    """The object's transform in its ORIENTATION's frame: the asset, or the joint of a bone-linked part."""
    if joint_parented(obj):
        return np.array(sway_free_basis(obj), dtype=np.float64)
    return np.array(root.matrix_world.inverted() @ sway_free_world(obj), dtype=np.float64)


class FieldEditGuard:
    """While open, field writes do not re-apply the condition state (re-entry, bulk stores); nests."""

    def __enter__(self) -> None:
        get_session().condition_guard += 1

    def __exit__(self, *_exc: object) -> None:
        session = get_session()
        session.condition_guard = max(session.condition_guard - 1, 0)


def guarded() -> bool:
    return get_session().condition_guard > 0


def preview_applying() -> bool:
    """True while the sequence preview changes the scene."""
    return get_session().preview_applying


def animation_driven(obj: Any) -> bool:
    """Whether ``obj`` hangs below a bone that may be posed.

    Its world matrix then is no edit by the user, so it must never be written into an ORIENTATION.
    While the preview applies, every bone-linked object counts (the pose of a cleared clip is not evaluated yet).
    """
    if obj.get(SWAY_KEY):
        return True
    seen = 0
    while obj is not None and obj.parent is not None and seen < 256:
        if obj.parent_type == "BONE":
            data = obj.parent.animation_data
            if preview_applying() or (data is not None and (data.action is not None or len(data.nla_tracks))):
                return True
        obj = obj.parent
        seen += 1
    return False


def _bound(obj: Any) -> Any:
    subs = transformer_subs(obj.anno.element)
    index = int(obj.anno.transform_index)
    return subs[index] if 0 <= index < len(subs) else None


def _decal_extents(obj: Any) -> tuple[float, float, float] | None:
    """A decal's Extents in Blender axis order (they are part of its object scale), None for other kinds."""
    if str(obj.anno.kind) != kinds.DECAL:
        return None
    values = get_vector(obj.anno.element.fields, "Extents") or ()
    c = [1.0 if v is None else float(v) for v in values[:3]] + [1.0] * (3 - len(values[:3]))
    return (c[0], c[2], c[1])


def _pose(obj: Any, root: Any, old: Transform) -> tuple[Any, Any]:
    """(asset-space matrix without a decal's Extents, the decal's Blender-order Extents or None)."""
    local = _local(obj, root)
    if str(obj.anno.kind) != kinds.DECAL:
        return local, None
    norms = np.linalg.norm(transform_to_blender_matrix(old)[:3, :3], axis=0)
    eb = np.linalg.norm(local[:3, :3], axis=0) / np.where(norms > 1e-12, norms, 1.0)
    eb = np.where(eb > 1e-12, eb, 1.0)
    return local @ np.diag((1 / eb[0], 1 / eb[1], 1 / eb[2], 1.0)), eb


def sync_from_object(obj: Any, root: Any | None = None) -> bool:
    """Write the object's current transform into its bound ORIENTATION (a decal's scale: Extents). True if changed."""
    root = root if root is not None else asset_root(obj)
    sub = _bound(obj)
    if root is None or sub is None or animation_driven(obj):
        return False
    old = _transform_of(sub)
    local, eb = _pose(obj, root, old)
    new = blender_matrix_to_transform(local, old)
    changed = False
    with FieldEditGuard():
        if new is not old:
            _write_transform(sub, old, new)
            changed = True
        current = _decal_extents(obj)
        if eb is not None and current is not None and not np.allclose(eb, current, rtol=1e-5, atol=1e-5):
            set_vector(obj.anno.element.fields, "Extents", (float(eb[0]), float(eb[2]), float(eb[1])))
            changed = True
    return changed


def moved_off_binding(obj: Any) -> bool:
    """Whether the object's transform differs from its bound ORIENTATION (none bound: from identity)."""
    root = asset_root(obj)
    if root is None:
        return False
    sub = _bound(obj)
    if sub is None:
        local, _eb = _pose(obj, root, _DEFAULTS)
        return bool(np.max(np.abs(local - np.eye(4))) > 1e-6)
    old = _transform_of(sub)
    local, eb = _pose(obj, root, old)
    current = _decal_extents(obj)
    if eb is not None and current is not None and not np.allclose(eb, current, rtol=1e-5, atol=1e-5):
        return True
    return blender_matrix_to_transform(local, old) is not old


def link_goal(obj: Any, active: int) -> tuple[Any, str] | None:
    """(armature, bone name) of the BONELINK winning under ``active``, None without a usable link."""
    data = obj.anno.element
    position = winners(data, active).get(BONELINK)
    if position is None:
        return None
    sub = transformer_subs(data)[position]
    bone_hash = get_scalar(sub.fields, "BoneHash")
    item = find_field(sub.fields, "ModelID")
    target = item.ref_object if item is not None else None
    if not isinstance(bone_hash, int) or target is None or target.type != "ARMATURE":
        return None
    name = bone_name_for_hash(target, bone_hash)
    return (target, name) if name is not None else None


def link_stale(obj: Any, active: int) -> bool:
    """Whether the BONELINK winning under ``active`` names another joint than the one ``obj`` hangs on."""
    goal = link_goal(obj, active)
    if goal is None:
        return False
    target, name = goal
    return not (obj.parent is target and obj.parent_type == "BONE" and obj.parent_bone == name)


def switch_link(obj: Any, active: int) -> bool:
    """Hang ``obj`` on the joint of the winning BONELINK. True when the parent changed (its local pose is reset)."""
    if not link_stale(obj, active):
        return False
    target, name = link_goal(obj, active)  # type: ignore[misc]
    with FieldEditGuard():
        obj.parent = target
        obj.parent_type = "BONE"
        obj.parent_bone = name
        set_joint_local(obj, Matrix.Identity(4))
    return True


TINT_KEY = "anno117_tinted"  # custom property of an object whose viewport colour a COLOR_TRANSFORM set
_WHITE = (1.0, 1.0, 1.0, 1.0)


def color_state(obj: Any, active: int) -> tuple[float, float, float, float] | None:
    """The viewport colour of the COLOR_TRANSFORM winning under ``active``: its last State whose Condition applies."""
    data = obj.anno.element
    position = winners(data, active).get(COLOR)
    if position is None:
        return None
    owner = transformer_subs(data)[position]
    index = next((i for i, s in enumerate(data.sub_elements) if s == owner), -1)
    found = None
    for sub in data.sub_elements:
        if (
            int(sub.parent) == index
            and str(sub.list_key) == "State"
            and orientation_matches(conditions_of_state(sub), active)
        ):
            found = sub
    if found is None:
        return None
    values = get_vector(found.fields, "Color") or ()
    c = [1.0 if v is None else min(max(float(v), 0.0), 1.0) for v in values[:4]]
    return (*c, *_WHITE[len(c) :])  # type: ignore[return-value]


def conditions_of_state(sub: Any) -> int:
    value = get_scalar(sub.fields, "Condition", 0)
    return unsigned(value) if isinstance(value, int) else 0


def apply_color(obj: Any, active: int) -> None:
    """Tint the viewport object from the winning COLOR_TRANSFORM (viewport only, never exported)."""
    color = color_state(obj, active)
    if color is None:
        if obj.get(TINT_KEY):
            obj.color = _WHITE
            del obj[TINT_KEY]
            sync_color(obj)
        return
    obj.color = color
    obj[TINT_KEY] = True
    sync_color(obj)


def place_object(obj: Any, root: Any, active: int) -> None:
    """Bind ``obj`` to the ORIENTATION applying under ``active`` and move it there (no ORIENTATION: unchanged).

    A part with several BONELINKs first hangs on the joint of the one that wins under ``active``; its ORIENTATION
    is relative to that joint, so the parent switch is the place where the ORIENTATION is re-applied.
    """
    switch_link(obj, active)
    index = bound_position(obj.anno.element, active)
    obj.anno.transform_index = index
    if index < 0:
        return
    local = Matrix(transform_to_blender_matrix(_transform_of(transformer_subs(obj.anno.element)[index])).tolist())
    extents = _decal_extents(obj)
    if extents is not None:
        local = local @ Matrix.Diagonal((*extents, 1.0))
    with FieldEditGuard():
        if joint_parented(obj):
            set_joint_local(obj, local)
        else:
            obj.matrix_world = root.matrix_world @ local


def _descendants(root: Any) -> Iterator[tuple[Any, bool]]:
    """(object, hidden by an ancestor's condition) parent first.

    A sub-asset made real starts hidden when its FILE is: Blender does not hide children with their parent.
    """
    start = bool(root.get(REALIZED_KEY)) and bool(root.anno.condition_hidden)
    # ``Object.children`` scans every object of the file per call: map the subtree in one pass instead (same order).
    kids: dict[Any, list[Any]] = {}
    for obj in root.children_recursive:
        kids.setdefault(obj.parent, []).append(obj)
    stack = [(child, start) for child in kids.get(root, ())]
    while stack:
        obj, parent_hidden = stack.pop(0)
        yield obj, parent_hidden
        if obj.get(REALIZED_KEY):  # a Make Real sub-asset has its own asset space and state (apply_state)
            continue
        hidden = parent_hidden or bool(obj.anno.condition_hidden)
        stack.extend((child, hidden) for child in kids.get(obj, ()))


def element_objects(root: Any) -> list[Any]:
    return [o for o, _ in _descendants(root) if str(o.anno.kind) != kinds.NONE and o.anno.element.spec]


def apply_state(root: Any, playback: bool = False) -> None:
    """Re-place and show/hide every element of the asset under its effective condition state (viewport only).

    ``playback``: the light path of a sequence preview: nothing is written back into the ORIENTATIONs and
    only objects whose binding or visibility changes are touched.
    """
    with FieldEditGuard():
        _apply(root, playback)


def _apply(root: Any, playback: bool) -> None:
    active = effective_conditions(root)
    objects = element_objects(root)
    if not playback:
        for obj in objects:  # first keep what the user did in the old state
            try:
                sync_from_object(obj, root)
            except Exception:
                log.exception("condition sync of %s (uid %s) failed", obj.name, obj.anno.element.uid)
    for obj in objects:
        try:
            if (
                not playback
                or bound_position(obj.anno.element, active) != int(obj.anno.transform_index)
                or link_stale(obj, active)
            ):
                place_object(obj, root, active)
            apply_color(obj, active)
        except Exception:
            log.exception("condition placement of %s (uid %s) failed", obj.name, obj.anno.element.uid)
    for obj, parent_hidden in _descendants(root):
        try:
            data = obj.anno.element
            hide = parent_hidden or (bool(data.spec) and not visible(data, active))
            if hide != bool(obj.anno.condition_hidden):
                obj.anno.condition_hidden = hide
                show_hidden(obj)
        except Exception:
            log.exception("condition visibility of %s failed", obj.name)
    for obj, _hidden in _descendants(root):  # sub-assets made real follow the state of the asset
        if obj.get(REALIZED_KEY) and str(obj.anno.kind) == kinds.ASSET:
            sub = obj.anno.asset
            if not sub.active_sequence_uid:  # one that plays its own sequence gets its bits from the preview
                sub.sequence_conditions = root.anno.asset.sequence_conditions
            if not playback and sub.active_conditions != root.anno.asset.active_conditions:
                sub.active_conditions = root.anno.asset.active_conditions
            _apply(obj, playback)


def show_hidden(obj: Any) -> None:
    """``hide_viewport`` from the two layers that hide an object: the condition state and the sequence preview."""
    hide = bool(obj.anno.condition_hidden) or bool(obj.anno.sequence_hidden)
    if bool(obj.hide_viewport) != hide:
        obj.hide_viewport = hide
    sync_visibility(obj)


def reset_visibility(root: Any) -> None:
    for obj, _ in _descendants(root):
        if obj.anno.condition_hidden:
            obj.anno.condition_hidden = False
            show_hidden(obj)


def add_state_orientation(obj: Any, active: int) -> int:
    """Append an ORIENTATION with Conditions ``active`` holding the object's current transform; bind it."""
    root = asset_root(obj)
    if root is None:
        raise ValueError(f"{obj.name} is not in an asset")
    data = obj.anno.element
    template = next((s for s in transformer_subs(data) if s.spec == ORIENTATION), None)
    transform = blender_matrix_to_transform(_local(obj, root))
    with FieldEditGuard():
        sub = data.sub_elements.add()
        sub.spec = ORIENTATION
        sub.uid = new_uid()
        sub.list_key = TRANSFORMER_LIST
        sub.parent = -1
        sub.order = str(template.order) if template is not None else ""
        set_scalar(sub.fields, "ConfigType", FieldKind.STRING, ORIENTATION)
        set_scalar(sub.fields, "Conditions", FieldKind.INT, signed(active))
        set_vector(sub.fields, "Position", transform.position)
        set_vector(sub.fields, "Rotation", transform.rotation)
        set_scalar(sub.fields, "Scale", FieldKind.FLOAT, transform.scale)
        set_vector(sub.fields, "NonUniformScale", transform.non_uniform_scale)
    order = [k for k in str(data.order).split("|") if k]
    if order and TRANSFORMER_LIST not in order:
        data.order = "|".join([*order, TRANSFORMER_LIST])
    obj.anno.transform_index = len(transformer_subs(data)) - 1
    return int(obj.anno.transform_index)


def sub_index_of(item: Any) -> int:
    """Index of the sub-element a field item belongs to (-1: the element itself or unknown)."""
    path = item.path_from_id()
    marker = "sub_elements["
    start = path.rfind(marker)
    if start < 0:
        return -1
    end = path.find("]", start)
    return int(path[start + len(marker) : end])


def on_field_edit(item: Any) -> None:
    """A field of an object's element was edited in the panel: re-apply the state when it matters."""
    if guarded() or str(item.name) not in _WATCHED_FIELDS:
        return
    owner = item.id_data
    if not isinstance(owner, bpy.types.Object):
        return
    root = asset_root(owner)
    if root is None:
        return
    index = sub_index_of(item)
    if index < 0 or owner.anno.element.sub_elements[index].list_key != TRANSFORMER_LIST:
        return
    if str(item.name) == "Conditions":
        apply_state(root)
        return
    if str(owner.anno.element.sub_elements[index].spec) == BONELINK:
        place_object(owner, root, effective_conditions(root))
        return
    subs = transformer_subs(owner.anno.element)
    bound = int(owner.anno.transform_index)
    if 0 <= bound < len(subs) and subs[bound] == owner.anno.element.sub_elements[index]:
        place_object(owner, root, effective_conditions(root))


def _state_masks(data: Any) -> Iterator[int]:
    """Condition masks a sequence's state track elements set (TrackElement Type 2) in ``data``."""
    for sub in data.sub_elements:
        if get_scalar(sub.fields, "Type") == 2:
            value = get_scalar(sub.fields, "Condition", 0)
            if isinstance(value, int) and value:
                yield unsigned(value)


def known_states(root: Any) -> tuple[tuple[int, ...], tuple[int, ...], tuple[tuple[str, str, int], ...]]:
    """(masks the asset's sequences set, masks its transformers use, (uid, name, mask) of each sequence).

    The masks are sorted with zero left out; sequences keep file order and are named ``Sequence <SequenceID>``
    (the panel swaps in the catalog title).
    """
    sequences: set[int] = set()
    transformers: set[int] = set()
    datas = [root.anno.element, root.anno.asset.cfg_root]
    for obj in element_objects(root):
        datas.append(obj.anno.element)
        transformers.update(m for s in transformer_subs(obj.anno.element) if (m := conditions_of(s)))
    for data in datas:
        sequences.update(_state_masks(data))
    named = tuple((s.uid, f"Sequence {s.sequence_id}", s.state_mask()) for s in asset_sequences(root))
    return tuple(sorted(sequences)), tuple(sorted(transformers)), named


def bit_users(root: Any, bit: int, masks: list[tuple[Any, int]] | None = None) -> list[Any]:
    """The element objects of ``root`` with a transformer that uses condition bit ``bit``.

    ``masks``: ``used_masks(root)`` when the caller asks for many bits (one walk and one read of the transformers).
    """
    flag = 1 << bit
    return [obj for obj, mask in (used_masks(root) if masks is None else masks) if mask & flag]


def used_masks(root: Any) -> list[tuple[Any, int]]:
    """(element object, OR of the condition masks of its transformers) for every element object of ``root``."""
    result = []
    for obj in element_objects(root):
        mask = 0
        for sub in transformer_subs(obj.anno.element):
            mask |= conditions_of(sub)
        result.append((obj, mask))
    return result


def bit_setters(root: Any, bit: int) -> list[Any]:
    """The sequences of ``root`` whose state elements switch condition bit ``bit`` on."""
    return [s for s in asset_sequences(root) if s.state_mask() & (1 << bit)]


def sequences_showing(obj: Any) -> list[Any]:
    """The sequences under whose state bits ``obj`` is visible, empty for a part without a VISIBILITY."""
    data = obj.anno.element
    if not any(sub.spec == VISIBILITY for sub in transformer_subs(data)):
        return []
    root = asset_root(obj)
    if root is None:
        return []
    return [s for s in asset_sequences(root) if visible(data, s.state_mask())]


def condition_labels(root: Any) -> dict[int, str]:
    """The asset's own names for ``Common`` bits (Blender-only), bit -> label."""
    try:
        raw = json.loads(str(root.anno.asset.condition_labels) or "{}")
    except ValueError:
        return {}
    return {int(k): str(v) for k, v in raw.items() if str(k).isdigit() and 0 <= int(k) < 32 and v}


def set_condition_label(root: Any, bit: int, label: str) -> None:
    labels = condition_labels(root)
    if label.strip():
        labels[bit] = label.strip()
    else:
        labels.pop(bit, None)
    root.anno.asset.condition_labels = json.dumps({str(k): v for k, v in sorted(labels.items())})
