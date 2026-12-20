"""UIList of the LOD meshes of a MODEL object."""

from __future__ import annotations

from typing import Any

import bpy

REGISTER_PRIORITY = 50


class ANNO_UL_lods(bpy.types.UIList):
    bl_idname = "ANNO_UL_lods"

    def draw_item(
        self,
        context: Any,
        layout: Any,
        data: Any,
        item: Any,
        icon: int,
        active_data: Any,
        active_propname: str,
        index: int,
    ) -> None:
        """Draw ``LOD n  <path>`` with an eye on the shown level and a mark on levels not loaded yet."""
        shown = int(item.lod) == int(data.active_lod)
        row = layout.row(align=True)
        row.label(text=f"LOD {item.lod}", icon="HIDE_OFF" if shown else "BLANK1")
        row.label(text=str(item.data_path) or "(no file)")
        if item.mesh is None:
            row.label(text="not loaded")


BPY_CLASSES = (ANNO_UL_lods,)
