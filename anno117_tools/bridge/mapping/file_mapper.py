"""FileMapper: FILE parts (linked sub-cfgs) as collection-instance Empties."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import bpy

from ...core.domain.data_path import DataPath
from ...core.domain.element import Element
from .. import kinds
from ..error_log import report_error
from .instance_display import show_instance
from .part_mapper import asset_root_of
from .transform_binding import apply_transform, extract_transform

if TYPE_CHECKING:
    from .build_context import BuildContext
    from .extract_context import ExtractContext

log = logging.getLogger(__name__)


class FileMapper:
    """Empty that instances the sub-file's collection, or shows a cube placeholder."""

    kind: str = kinds.FILE
    spec_names: tuple[str, ...] = ("FILE",)
    native_fields: frozenset[str] = frozenset()
    object_lists: tuple[str, ...] = ()

    def build(self, element: Element, parent: bpy.types.Object, ctx: BuildContext) -> bpy.types.Object:
        file_name = element.value("FileName")
        path = DataPath.of(file_name) if isinstance(file_name, str) and file_name else None
        name = element.value("Name")
        base = path.stem if path is not None and path.stem else (name if isinstance(name, str) and name else "FILE")
        obj = bpy.data.objects.new(ctx.unique_name(base), None)
        collection = None
        if path is not None and ctx.sub_files is not None:
            try:
                collection = ctx.sub_files.instance_collection(path)
            except Exception:
                report_error(f"sub-file {path} (uid {element.uid}) failed", logger=log)
        if collection is not None:
            show_instance(obj, collection)
        else:
            obj.empty_display_type = "CUBE"
            obj.empty_display_size = 0.5
        ctx.link(obj)
        obj.parent = parent
        obj.anno.kind = self.kind
        ctx.store(element, obj.anno.element)
        apply_transform(obj, element, asset_root_of(parent), ctx)
        return obj

    def extract(self, obj: bpy.types.Object, ctx: ExtractContext) -> Element:
        element = ctx.load(obj.anno.element)
        return extract_transform(obj, element, asset_root_of(obj), ctx)


MAPPERS: tuple[FileMapper, ...] = (FileMapper(),)
