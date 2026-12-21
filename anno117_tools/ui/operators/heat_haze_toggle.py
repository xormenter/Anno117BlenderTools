"""anno.toggle_heat_haze: heat haze particles as real distortion (EEVEE raytracing) or as a faint shimmer."""

from __future__ import annotations

import bpy

from ...bridge.particles.heat_haze import can_refract, set_distortion


class ANNO_OT_toggle_heat_haze(bpy.types.Operator):
    bl_idname = "anno.toggle_heat_haze"
    bl_label = "Distort Heat Haze"
    bl_description = (
        "Bend the picture behind heat haze particles. Turns on EEVEE raytracing for the whole scene, with a screen "
        "trace thickness of at least 1 m; slower. Off, they show as a faint shimmer"
    )
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        return context.scene is not None and context.scene.render.engine != "CYCLES"  # Cycles always distorts

    def execute(self, context: bpy.types.Context) -> set[str]:
        set_distortion(context.scene, not can_refract(context.scene))
        return {"FINISHED"}


BPY_CLASSES = (ANNO_OT_toggle_heat_haze,)
REGISTER_PRIORITY = 30
