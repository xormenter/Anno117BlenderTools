from __future__ import annotations

import struct
from dataclasses import replace
from pathlib import Path

import bpy
import numpy as np
import pytest
from part_helpers import (
    asset_with,
    ctx,  # noqa: F401
    item,
    round_trip,
)

from anno117_tools.bridge import kinds
from anno117_tools.bridge.mapping.build_context import BuildContext
from anno117_tools.bridge.mapping.condition_state import apply_state, show_hidden
from anno117_tools.bridge.particles.particle_preview import (
    MODIFIER,
    get_input,
    is_preview,
    previews_of,
    restart,
    sync_color,
)
from anno117_tools.bridge.particles.particle_material import COLOR_KEY
from anno117_tools.bridge.particles.playback_nodes import LOOP, SPEED, START, VIEW_SWITCH
from anno117_tools.bridge.particles.view_follower import VIEW_NAME
from anno117_tools.core.domain.element import ChildList, Element, FieldValue
from anno117_tools.core.particles.rdp_codec import write_rdp
from anno117_tools.core.particles.rdp_node import RdpNode
from anno117_tools.core.vfs.layered_file_system import LayeredFileSystem
from anno117_tools.core.vfs.memory_source import MemorySource

RDP_PATH = "data/test/fx/chimney.rdp"
PARTICLE = item("PARTICLE", "p0", (FieldValue("Name", "smoke"), FieldValue("FileName", RDP_PATH)))
_BIT = 1 << 4


def _rdp() -> bytes:
    """Two particles, 4 frames at 30 fps, not looped: p0 lives in frames 1-2, p1 in frames 2-3."""

    def value(tag: str, text: str) -> RdpNode:
        return RdpNode(tag, text=text)

    def vec(tag: str, x: float, y: float, z: float) -> RdpNode:
        return RdpNode(tag, children=(value("x", str(x)), value("y", str(y)), value("z", str(z))))

    material = RdpNode("Material", children=(value("ViewAligned", "1"), value("Additive", "1")))
    return write_rdp(
        (
            value("FrameCount", "4"),
            value("FrameTime", "33.333332"),
            value("Looped", "0"),
            value("ParticleCount", "2"),
            value("MaxScale", "1.0"),
            vec("Center", 0.0, 0.0, 0.0),
            vec("Extents", 1.0, 1.0, 1.0),
            RdpNode("Materials", children=(material,)),
            RdpNode("P_Starts", data=struct.pack("<2H", 1, 2)),
            RdpNode("P_Ends", data=struct.pack("<2H", 2, 3)),
            RdpNode("P_Materials", data=bytes(2)),
            value("TotalTickCount", "4"),
            RdpNode("T_Positions", data=struct.pack("<12h", *([0] * 12))),
            RdpNode("T_Rotations", data=bytes(12)),
            RdpNode("T_Scales", data=bytes([255] * 12)),
            RdpNode("T_Colors", data=bytes([255] * 16)),
        )
    )


@pytest.fixture
def fx_ctx(ctx: BuildContext) -> BuildContext:  # noqa: F811
    ctx.fs = LayeredFileSystem([MemorySource({RDP_PATH: _rdp()})])
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.0
    return ctx


def _owner(root: bpy.types.Object) -> bpy.types.Object:
    return next(o for o in root.children if o.anno.kind == kinds.PARTICLE)


def _quads_at(preview: bpy.types.Object, frame: int) -> int:
    bpy.context.scene.frame_set(frame)
    evaluated = preview.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return len(evaluated.data.polygons)


def test_particle_without_file(ctx: BuildContext) -> None:  # noqa: F811
    asset = asset_with("Particles", PARTICLE)
    root, out = round_trip(asset, ctx)
    obj = _owner(root)
    assert obj.name == "chimney"
    assert obj.empty_display_type == "SPHERE"
    assert abs(obj.empty_display_size - 0.3) < 1e-6
    assert previews_of(obj) == []  # missing file: the Empty only, plus an issue
    assert any(i.code == "particle.missing" for i in ctx.issues)
    assert out == asset


def test_show_particles_off_builds_no_preview(fx_ctx: BuildContext) -> None:
    fx_ctx.settings = replace(fx_ctx.settings, show_particles=False)
    asset = asset_with("Particles", PARTICLE)
    root, out = round_trip(asset, fx_ctx)
    assert out == asset
    assert previews_of(_owner(root)) == []


def test_preview_plays_the_recording_and_is_not_exported(fx_ctx: BuildContext) -> None:
    asset = asset_with("Particles", PARTICLE)
    root, out = round_trip(asset, fx_ctx)
    assert out == asset  # the preview child is viewport-only
    (preview,) = previews_of(_owner(root))
    assert is_preview(preview) and preview.anno.kind == kinds.NONE and preview.hide_select
    assert len(preview.data.vertices) == 4 and len(preview.data.materials) == 1
    assert preview.modifiers[MODIFIER].node_group is not None
    assert [(s.link, s.material.name) for s in preview.material_slots] == [("OBJECT", "RDP:chimney:0")]
    assert [_quads_at(preview, f) for f in range(4)] == [0, 1, 2, 1]  # one quad per live particle
    assert _quads_at(preview, 5) == 1  # on its own it loops: frame 5 plays recording frame 1


def test_same_file_shares_the_cache(fx_ctx: BuildContext) -> None:
    asset = asset_with("Particles", PARTICLE)
    main = asset.graphics.root.items("Config")[0]
    both = ChildList("Particles", (PARTICLE, replace(PARTICLE, uid="p1")))
    main = replace(main, lists=tuple(both if lst.key == "Particles" else lst for lst in main.lists))
    asset = replace(asset, graphics=replace(asset.graphics, root=asset.graphics.root.with_items("Config", (main,))))
    root, _out = round_trip(asset, fx_ctx)
    meshes = {p.data.name for o in root.children if o.anno.kind == kinds.PARTICLE for p in previews_of(o)}
    assert len(meshes) == 1


def test_sequence_restart_plays_once_like_the_game(fx_ctx: BuildContext) -> None:
    root, _out = round_trip(asset_with("Particles", PARTICLE), fx_ctx)
    owner = _owner(root)
    (preview,) = previews_of(owner)
    restart(owner, 10 / 30, sequence=True)
    assert get_input(preview, LOOP) is False  # the file is not looped
    assert abs(get_input(preview, START) - 10 / 30) < 1e-6
    assert _quads_at(preview, 5) == 0  # before the span starts
    assert _quads_at(preview, 12) == 2
    assert _quads_at(preview, 20) == 0  # played out
    restart(owner, 0.0, sequence=False)
    assert get_input(preview, LOOP) is True


def test_visibility_sequence_and_tint_follow_the_owner(fx_ctx: BuildContext) -> None:
    visibility = Element(
        spec="VISIBILITY_TRANSFORM",
        uid="vis",
        fields=(FieldValue("ConfigType", "VISIBILITY_TRANSFORM"), FieldValue("Conditions", _BIT)),
    )
    particle = PARTICLE.with_items("Transformer", (*PARTICLE.items("Transformer"), visibility))
    root, _out = round_trip(asset_with("Particles", particle), fx_ctx)
    owner = _owner(root)
    (preview,) = previews_of(owner)

    root.anno.asset.active_conditions = 1 << 2  # a state without the bit: the effect is off
    apply_state(root)
    assert owner.hide_viewport and preview.hide_viewport and preview.hide_render
    root.anno.asset.active_conditions = _BIT
    apply_state(root)
    assert not owner.hide_viewport and not preview.hide_viewport

    owner.anno.sequence_hidden = True  # a sequence track switches the effect off
    show_hidden(owner)
    assert preview.hide_viewport
    owner.anno.sequence_hidden = False
    show_hidden(owner)
    assert not preview.hide_viewport

    owner.color = (1.0, 0.0, 0.0, 0.5)  # a COLOR_TRANSFORM tint reaches the sprites through Object Info
    sync_color(owner)
    assert tuple(preview.color) == (1.0, 0.0, 0.0, 0.5)
    # the material reads the property, which unlike the object colour survives collection instancing
    assert tuple(preview[COLOR_KEY]) == (1.0, 0.0, 0.0, 0.5)


def test_cfg_speed_and_tint_apply(fx_ctx: BuildContext) -> None:
    fields = (FieldValue("TimeScale", 2.0), FieldValue("Color", (0.5, 1.0, 1.0)), FieldValue("Alpha", 0.4))
    particle = replace(PARTICLE, fields=(*PARTICLE.fields, *fields))
    root, _out = round_trip(asset_with("Particles", particle), fx_ctx)
    owner = _owner(root)
    (preview,) = previews_of(owner)
    assert get_input(preview, SPEED) == pytest.approx(2.0)
    assert tuple(preview.color) == pytest.approx((0.5, 1.0, 1.0, 0.4))
    assert [_quads_at(preview, f) for f in (0, 1)] == [0, 2]  # twice as fast: scene frame 1 plays frame 2
    owner.color = (0.5, 0.5, 0.5, 1.0)  # a COLOR_TRANSFORM tint stacks on the cfg tint
    sync_color(owner)
    assert tuple(preview.color) == pytest.approx((0.25, 0.5, 0.5, 0.4))


def test_viewport_quads_face_the_view_empty(fx_ctx: BuildContext) -> None:
    root, _out = round_trip(asset_with("Particles", PARTICLE), fx_ctx)
    (preview,) = previews_of(_owner(root))
    switch = preview.modifiers[MODIFIER].node_group.nodes[VIEW_SWITCH]
    assert switch.inputs["True"].default_value == bpy.data.objects[VIEW_NAME]
    view = bpy.data.objects[VIEW_NAME]
    assert bpy.context.scene.collection.objects.get(VIEW_NAME) is view  # evaluated only when in the scene
    view.rotation_euler = (1.5707963, 0.0, 0.0)  # looking along +Y: the quad must stand up and face -Y
    bpy.context.scene.frame_set(1)
    evaluated = preview.evaluated_get(bpy.context.evaluated_depsgraph_get())
    normal = evaluated.data.polygons[0].normal
    assert normal.y < -0.999  # parallel to the screen, not lying flat


def test_colour_ramp_recolours_the_green_sprite(fx_ctx: BuildContext, monkeypatch: pytest.MonkeyPatch) -> None:
    from anno117_tools.bridge.materials.image_loader import ImageLoader
    from anno117_tools.bridge.particles.particle_material import particle_material
    from anno117_tools.core.particles.rdp_material import RdpMaterial

    sprite, ramp = bpy.data.images.new("sprite", 2, 2), bpy.data.images.new("ramp", 4, 1)
    monkeypatch.setattr(ImageLoader, "load", lambda _self, path, _role: sprite if path == "s.psd" else ramp)

    def sources(mat: bpy.types.Material) -> int:
        return sum(1 for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeTexImage")

    plain = particle_material("plain", RdpMaterial(texture="s.psd"), fx_ctx)
    fire = particle_material("fire", RdpMaterial(texture="s.psd", ramp="r.psd"), fx_ctx)
    assert plain.max_vertex_displacement == 0.0  # a large reach makes EEVEE crawl
    assert sources(plain) == 1
    assert sources(fire) == 2
    assert any(n.bl_idname == "ShaderNodeSeparateColor" for n in fire.node_tree.nodes)


def test_quads_face_the_camera_inside_a_rotated_instance(fx_ctx: BuildContext, tmp_path: Path) -> None:
    root, _out = round_trip(asset_with("Particles", PARTICLE), fx_ctx)
    (preview,) = previews_of(_owner(root))
    scene = bpy.context.scene
    source = bpy.data.collections.new("fx_source")
    source.objects.link(preview)
    for collection in [c for c in preview.users_collection if c != source]:
        collection.objects.unlink(preview)
    instance = bpy.data.objects.new("fx_instance", None)
    instance.instance_type = "COLLECTION"
    instance.instance_collection = source
    instance.rotation_euler = (1.5707963, 0.0, 0.0)  # the shared quads now lie edge-on to the camera
    for other in scene.objects:  # the startup scene's cube
        other.hide_render = other != preview
    scene.collection.objects.link(instance)
    camera = bpy.data.objects.new("fx_camera", bpy.data.cameras.new("fx_camera"))
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 2.0
    x, _y, z = preview.matrix_world.translation
    camera.location = (x, -z, 10.0)  # above the particle, where the turned instance puts it
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.frame_set(1)  # one live particle, 1 x 1
    scene.render.engine = "CYCLES"  # needs no GPU
    scene.cycles.samples = 1
    scene.render.resolution_x = scene.render.resolution_y = 32
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.filepath = str(tmp_path / "quad.exr")
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(scene.render.filepath)
    pixels = np.array(image.pixels[:]).reshape(32, 32, 4)[:, :, 0]  # the white sprite on the dim world
    rows, columns = np.nonzero(pixels > 0.5)
    assert len(rows) and 14 <= np.ptp(rows) + 1 <= 18 and 14 <= np.ptp(columns) + 1 <= 18
