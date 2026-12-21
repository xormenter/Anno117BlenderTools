"""Shared helpers of the operators: the active asset, building new parts, job start. No format logic."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from ...bridge import kinds
from ...bridge.mapping.build_context import BuildContext
from ...bridge.mapping.children import collect_children
from ...bridge.mapping.condition_state import REALIZED_KEY
from ...bridge.mapping.new_elements import new_part
from ...bridge.services.project_service import ProjectService
from ...core.domain.data_path import DataPath
from ...core.domain.element import Element
from ...core.schema.schema_registry import SchemaRegistry
from ...core.vfs.layered_file_system import LayeredFileSystem
from .set_mod_folder import offer_mod_folder

if TYPE_CHECKING:
    from bpy.types import Context, Object

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def schema_registry() -> SchemaRegistry:
    """The default schema registry, loaded once."""
    return SchemaRegistry.load_default()


def is_realized_root(obj: Object) -> bool:
    """An ASSET root made from an instanced sub-file (Make Real): preview content, never exported on its own."""
    return bool(obj.get(REALIZED_KEY))


def asset_of(obj: Object | None) -> Object | None:
    """The exportable ASSET root that is ``obj`` or one of its ancestors, else None."""
    current = obj
    while current is not None:
        if current.anno.kind == kinds.ASSET and not is_realized_root(current):
            return current
        current = current.parent
    return None


def active_asset(context: Context) -> Object | None:
    """The ASSET root that is the active object or an ancestor of it."""
    return asset_of(getattr(context, "active_object", None))


def all_assets(context: Context) -> list[Object]:
    """Every ASSET root object of the scene."""
    return [o for o in context.scene.objects if o.anno.kind == kinds.ASSET and not is_realized_root(o)]


def selected_assets(context: Context) -> list[Object]:
    """The distinct ASSET roots of the selected objects (and of the active one)."""
    found: dict[str, Object] = {}
    for obj in (*context.selected_objects, context.active_object):
        root = asset_of(obj)
        if root is not None:
            found.setdefault(root.name, root)
    return list(found.values())


def find_group(root: Object, kind: str) -> Object | None:
    """The INFO_GROUP / FEEDBACK_GROUP child of ``root``."""
    return next((child for child in root.children if child.anno.kind == kind), None)


def next_order(owner: Object, list_key: str) -> int:
    """The ``anno.order`` after the last item of ``list_key`` below ``owner``."""
    items = collect_children(owner, list_key)
    return max((int(o.anno.order) for o in items), default=-1) + 1


def select_only(context: Context, obj: Object) -> None:
    """Make ``obj`` the only selected and the active object."""
    for other in context.selected_objects:
        other.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj


def build_context(context: Context, parent: Object | None, fs: LayeredFileSystem | None = None) -> BuildContext:
    """A BuildContext for adding objects next to ``parent`` (``fs`` overrides the project file system)."""
    project = ProjectService(context)
    collection = (
        parent.users_collection[0] if parent is not None and parent.users_collection else context.scene.collection
    )
    return BuildContext(
        registry=project.registry(),
        mappers=project.mappers(),
        fs=fs if fs is not None else project.file_system(),
        settings=project.settings,
        collection=collection,
    )


def build_part(
    context: Context,
    element: Element,
    parent: Object,
    owner: Object,
    list_key: str,
    *,
    at_cursor: bool = True,
    fs: LayeredFileSystem | None = None,
) -> Object:
    """Build ``element`` below ``parent`` as item of ``owner``'s ``list_key``; nothing is left on error."""
    ctx = build_context(context, parent, fs)
    order = next_order(owner, list_key)
    try:
        obj = ctx.mappers.get(element.spec).build(element, parent, ctx)
    except Exception:
        log.exception("could not build %s (uid %s)", element.spec, element.uid)
        ctx.remove_created()
        raise
    obj.anno.list_key = list_key
    obj.anno.order = order
    if at_cursor:
        matrix = obj.matrix_world.copy()
        matrix.translation = context.scene.cursor.location
        obj.matrix_world = matrix
    select_only(context, obj)
    return obj


def ensure_group(context: Context, root: Object, kind: str) -> Object:
    """The Info or Feedback group of ``root``; created (and enabled for export) when missing."""
    group = find_group(root, kind)
    if group is not None:
        return group
    spec = "IFO_FILE" if kind == kinds.INFO_GROUP else "FC_FILE"
    element = new_part(schema_registry(), spec, with_transformer=False)
    ctx = build_context(context, root)
    try:
        group = ctx.mappers.get(spec).build(element, root, ctx)
    except Exception:
        ctx.remove_created()
        raise
    if kind == kinds.INFO_GROUP:
        root.anno.asset.export_ifo = True
    else:
        root.anno.asset.export_fc = True
    return group


def max_dummy_id(root: Object) -> int:
    """The largest ``Id`` of the dummies and groups below the Feedback group of ``root`` (0 if none)."""
    group = find_group(root, kinds.FEEDBACK_GROUP)
    best = 0
    stack = list(group.children_recursive) if group is not None else []
    for obj in stack:
        if obj.anno.kind in (kinds.DUMMY, kinds.DUMMY_GROUP):
            item = obj.anno.element.fields.get("Id")
            if item is not None:
                best = max(best, int(item.int_value))
    return best


def resolve_file(context: Context, file: Path) -> tuple[DataPath, LayeredFileSystem]:
    """The data path of ``file`` and a file system that can read it (B2); remembers the mod it came from."""
    project = ProjectService(context)
    data_path, fs, root = project.resolve_source(file)
    if root is not None:
        known = project.mod_roots
        project.remember_source(root)
        offer_mod_folder(context, known)
    return data_path, fs


def target_asset(context: Context) -> Object | None:
    """The active asset, else the only asset of the scene."""
    root = active_asset(context)
    if root is not None:
        return root
    roots = all_assets(context)
    return roots[0] if len(roots) == 1 else None
