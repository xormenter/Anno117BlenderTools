"""Heat haze: the material of refractive ``.rdp`` particles, which bend the picture behind them.

The texture's alpha holds the shapes; its colour is a meaningless white. The material has two outputs. ``REFRACT``
uses that alpha as the bump of a Refraction BSDF; EEVEE needs the scene's raytracing for it (without, it renders
the environment instead). ``SHIMMER`` is the cheap stand-in: the same sprite, blended and barely visible.
Only the active output is compiled, so the other one costs nothing. A timer follows the scene's raytracing settings.
"""

from __future__ import annotations

import logging
from typing import Any

import bpy

from ..timer_registry import add_timer, cancel_timers

log = logging.getLogger(__name__)

HAZE_KEY = "anno117_heat_haze"  # material property: marks the materials to switch
REFRACT = "Heat Haze Refraction"
SHIMMER = "Heat Haze Shimmer"
THICKNESS_KEY = "anno117_trace_thickness"  # scene property: the user's trace thickness while distortion is on
MIN_THICKNESS = 1.0  # metres; with EEVEE's 0.1 the rays slip past near surfaces and show the environment
INTERVAL = 0.5  # seconds between looks at the raytracing settings
BUMP_DISTANCE = 0.0015  # metres; matched by eye
IOR = 1.1
CUTOFF = 0.004  # alpha below this is a hole, so an empty part of a quad hides no haze behind it
SHIMMER_OPACITY = 0.04


def fill_haze(t: Any, color: Any, alpha: Any) -> tuple[Any, Any]:
    """Build both surfaces into the tree helper ``t``; returns the two output nodes."""
    bump = t.node("ShaderNodeBump")
    bump.inputs["Distance"].default_value = BUMP_DISTANCE
    t.link(alpha, bump.inputs["Height"])
    # seen head-on, a surface bends nothing: flat parts leave the picture alone from every side
    t.link(t.node("ShaderNodeNewGeometry").outputs["Incoming"], bump.inputs["Normal"])
    refraction = t.node("ShaderNodeBsdfRefraction")
    refraction.inputs["Roughness"].default_value = 0.0
    refraction.inputs["IOR"].default_value = IOR
    t.link(bump.outputs["Normal"], refraction.inputs["Normal"])
    refract = _output(t, REFRACT, t.math("GREATER_THAN", alpha, CUTOFF), refraction)

    emission = t.node("ShaderNodeEmission")
    t.link(color, emission.inputs["Color"])
    shimmer = _output(t, SHIMMER, t.math("MULTIPLY", alpha, SHIMMER_OPACITY), emission)
    return refract, shimmer


def _output(t: Any, name: str, factor: Any, surface: Any) -> Any:
    # haze casts no shadow: a shadow ray finds a transparent quad
    lit = t.math("SUBTRACT", 1.0, t.node("ShaderNodeLightPath").outputs["Is Shadow Ray"])
    mix = t.node("ShaderNodeMixShader")
    t.link(t.math("MULTIPLY", factor, lit), mix.inputs["Fac"])
    t.link(t.node("ShaderNodeBsdfTransparent").outputs[0], mix.inputs[1])
    t.link(surface.outputs[0], mix.inputs[2])
    output = t.node("ShaderNodeOutputMaterial", name=name)
    t.link(mix.outputs[0], output.inputs["Surface"])
    return output


def can_refract(scene: Any) -> bool:
    if scene is None:
        return False
    if scene.render.engine == "CYCLES":
        return True
    eevee = scene.eevee
    return bool(eevee.use_raytracing) and eevee.ray_tracing_options.screen_trace_thickness >= MIN_THICKNESS - 1e-4


def set_distortion(scene: Any, on: bool) -> None:
    """Set EEVEE up for the distortion, or switch raytracing off and give back the user's trace thickness."""
    eevee = scene.eevee
    options = eevee.ray_tracing_options
    if on:
        eevee.use_raytracing = True
        if options.screen_trace_thickness < MIN_THICKNESS:
            scene[THICKNESS_KEY] = options.screen_trace_thickness
            options.screen_trace_thickness = MIN_THICKNESS
    else:
        eevee.use_raytracing = False
        if THICKNESS_KEY in scene:
            options.screen_trace_thickness = scene[THICKNESS_KEY]
            del scene[THICKNESS_KEY]
    sync_haze()


def sync_material(mat: bpy.types.Material) -> bool:
    """Activate the output that fits the scene; True when it changed. Writes only on change (it recompiles)."""
    refract = can_refract(bpy.context.scene)
    nodes = mat.node_tree.nodes
    wanted, other = nodes.get(REFRACT), nodes.get(SHIMMER)
    if wanted is None or other is None:
        return False
    if not refract:
        wanted, other = other, wanted
    method = "DITHERED" if refract else "BLENDED"  # EEVEE raytraces dithered surfaces only
    if wanted.is_active_output and not other.is_active_output and mat.surface_render_method == method:
        return False
    other.is_active_output = False
    wanted.is_active_output = True
    mat.surface_render_method = method
    mat.use_raytrace_refraction = refract
    return True


def sync_haze() -> int:
    """Bring every heat haze material in line with the scene; returns how many changed."""
    return sum(sync_material(mat) for mat in bpy.data.materials if mat.get(HAZE_KEY))


def shows_haze(owner: Any) -> bool:
    """True when a preview under ``owner`` has a heat haze material."""
    slots = (slot for child in owner.children for slot in child.material_slots)
    return any(slot.material is not None and slot.material.get(HAZE_KEY) for slot in slots)


def _tick() -> float:
    try:
        sync_haze()
    except Exception:  # never let the timer die
        log.debug("heat haze sync failed", exc_info=True)
    return INTERVAL


def register_extra() -> None:
    if not bpy.app.background:
        add_timer(__name__, _tick, INTERVAL, persistent=True)


def unregister_extra() -> None:
    cancel_timers(__name__)
