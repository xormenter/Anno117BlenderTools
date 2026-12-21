"""Heat haze materials: which output is active follows the scene's raytracing switch."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import bpy
import pytest
from part_helpers import ctx  # noqa: F401

from anno117_tools.bridge.mapping.build_context import BuildContext
from anno117_tools.bridge.materials.image_loader import ImageLoader
from anno117_tools.bridge.particles.heat_haze import (
    HAZE_KEY,
    REFRACT,
    SHIMMER,
    THICKNESS_KEY,
    can_refract,
    shows_haze,
    sync_haze,
)
from anno117_tools.bridge.particles.particle_material import particle_material
from anno117_tools.core.particles.rdp_material import RdpMaterial


@pytest.fixture
def scene() -> Iterator[bpy.types.Scene]:
    scene = bpy.context.scene
    options = scene.eevee.ray_tracing_options
    before = scene.render.engine, scene.eevee.use_raytracing, options.screen_trace_thickness
    scene.render.engine = "BLENDER_EEVEE"
    scene.eevee.use_raytracing = False
    options.screen_trace_thickness = 1.0
    yield scene
    scene.render.engine, scene.eevee.use_raytracing, options.screen_trace_thickness = before


@pytest.fixture
def haze(ctx: BuildContext, scene: bpy.types.Scene, monkeypatch: pytest.MonkeyPatch) -> bpy.types.Material:  # noqa: F811
    sprite = bpy.data.images.new("haze_sprite", 2, 2)
    monkeypatch.setattr(ImageLoader, "load", lambda _self, _path, _role: sprite)
    return particle_material("haze", RdpMaterial(texture="s.psd", refractive=True), ctx)


def _state(mat: bpy.types.Material) -> tuple[bool, bool, str]:
    nodes = mat.node_tree.nodes
    return nodes[REFRACT].is_active_output, nodes[SHIMMER].is_active_output, mat.surface_render_method


def test_output_follows_raytracing(haze: bpy.types.Material, scene: bpy.types.Scene) -> None:
    assert _state(haze) == (False, True, "BLENDED")
    scene.eevee.use_raytracing = True
    assert sync_haze() >= 1
    assert _state(haze) == (True, False, "DITHERED") and haze.use_raytrace_refraction
    assert sync_haze() == 0  # nothing to write while the switch stays
    scene.eevee.use_raytracing = False
    sync_haze()
    assert _state(haze) == (False, True, "BLENDED")
    scene.render.engine = "CYCLES"  # refracts without the switch
    sync_haze()
    assert _state(haze)[0]


def test_toggle_sets_up_the_trace_and_restores_it(haze: bpy.types.Material, scene: bpy.types.Scene) -> None:
    options = scene.eevee.ray_tracing_options
    options.screen_trace_thickness = 0.1
    scene.eevee.use_raytracing = True  # by hand: the thin trace would show the environment, so keep the shimmer
    sync_haze()
    assert not can_refract(scene) and _state(haze)[1]
    assert bpy.ops.anno.toggle_heat_haze() == {"FINISHED"}
    assert options.screen_trace_thickness == pytest.approx(1.0) and _state(haze)[0]
    assert bpy.ops.anno.toggle_heat_haze() == {"FINISHED"}
    assert not scene.eevee.use_raytracing and options.screen_trace_thickness == pytest.approx(0.1)
    assert _state(haze)[1] and THICKNESS_KEY not in scene


def test_haze_casts_no_shadow(haze: bpy.types.Material) -> None:
    paths = [n for n in haze.node_tree.nodes if n.bl_idname == "ShaderNodeLightPath"]
    assert len(paths) == 2 and all(n.outputs["Is Shadow Ray"].is_linked for n in paths)


def test_both_outputs_turn_the_quads_and_keep_small_bounds(haze: bpy.types.Material) -> None:
    for name in (REFRACT, SHIMMER):
        assert haze.node_tree.nodes[name].inputs["Displacement"].is_linked
    assert haze.max_vertex_displacement == 0.0


def test_plain_sprites_are_no_haze(ctx: BuildContext, haze: bpy.types.Material) -> None:  # noqa: F811
    plain = particle_material("no_haze", RdpMaterial(), ctx)
    assert HAZE_KEY not in plain

    def owner(mat: bpy.types.Material | None) -> SimpleNamespace:
        return SimpleNamespace(children=[SimpleNamespace(material_slots=[SimpleNamespace(material=mat)])])

    assert shows_haze(owner(haze)) and not shows_haze(owner(plain)) and not shows_haze(owner(None))
