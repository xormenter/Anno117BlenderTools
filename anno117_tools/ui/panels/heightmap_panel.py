"""Sidebar panel for the MeshHeightmap grid: size, fit to build blocker, clear."""

from __future__ import annotations

import logging
from typing import Any

import bpy

from ...bridge.mapping.info_heightmap_mapper import is_heightmap_object, is_readonly, read_heightmap

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 40


class ANNO_PT_heightmap(bpy.types.Panel):
    bl_idname = "ANNO_PT_heightmap"
    bl_label = "Mesh Heightmap"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Anno"
    bl_order = 21

    @classmethod
    def poll(cls, context: Any) -> bool:
        """Shown when a heightmap is active."""
        return is_heightmap_object(context.active_object)

    def draw(self, context: Any) -> None:
        layout = self.layout
        try:
            obj = context.active_object
            if obj.mode == "EDIT":
                layout.label(text="Move points in Z only (X/Y are ignored)", icon="INFO")
            else:
                try:
                    grid = read_heightmap(obj)
                    layout.label(text=f"{grid.width} x {grid.height} points", icon="MESH_GRID")
                    layout.label(text=f"Step {grid.step[0]:g} x {grid.step[1]:g} m")
                except ValueError as exc:
                    layout.label(text=str(exc), icon="ERROR")
            col = layout.column(align=True)
            if is_readonly(obj):
                col.label(text="Read-only: unsupported content", icon="LOCKED")
                col.enabled = False
            col.operator("anno.heightmap_fit_blocker", icon="FULLSCREEN_ENTER")
            col.operator("anno.heightmap_clear", icon="TRASH")
        except Exception:
            log.exception("heightmap panel failed to draw")
            layout.label(text="Heightmap panel failed, see the log", icon="ERROR")


BPY_CLASSES = (ANNO_PT_heightmap,)
