"""Dye mask and multi-dye palette reach the preview group (regression: cDyeMask was typed STRING)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import bpy
import pytest

from anno117_tools.bridge.feedback import unit_materials
from anno117_tools.bridge.mapping.build_context import BuildContext
from anno117_tools.bridge.mapping.mapper_registry import MapperRegistry
from anno117_tools.bridge.materials.material_builder import MaterialBuilder
from anno117_tools.bridge.materials.preview_updater import PreviewUpdater
from anno117_tools.core.domain.element import Element, FieldValue
from anno117_tools.core.infra.settings import Settings
from anno117_tools.core.schema.schema_registry import SchemaRegistry
from anno117_tools.core.textures.dds_writer import DxgiFormat, write_dds
from anno117_tools.core.vfs.directory_source import DirectorySource
from anno117_tools.core.vfs.layered_file_system import LayeredFileSystem

PINK = (225, 140, 130, 255)
BROWN = (140, 90, 50, 255)


def _dds(path: Path, w: int, h: int, pixels: list[tuple[int, int, int, int]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(write_dds([b"".join(bytes(p) for p in pixels)], w, h, DxgiFormat.R8G8B8A8_UNORM))


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[BuildContext]:
    _dds(tmp_path / "data/t/diff_0.dds", 2, 2, [(128, 128, 128, 255)] * 4)
    _dds(tmp_path / "data/t/norm_0.dds", 2, 2, [(128, 128, 255, 255)] * 4)
    _dds(tmp_path / "data/t/mask_0.dds", 2, 2, [(255, 255, 255, 255)] * 4)
    _dds(tmp_path / "data/t/pal_0.dds", 4, 2, [PINK] * 4 + [BROWN] * 4)
    collection = bpy.data.collections.new("TDye")
    bpy.context.scene.collection.children.link(collection)
    build = BuildContext(
        registry=SchemaRegistry.load_default(),
        mappers=MapperRegistry([]),
        fs=LayeredFileSystem([DirectorySource(tmp_path, "test")]),
        settings=Settings(game_dir=tmp_path, cache_dir=tmp_path),
        collection=collection,
    )
    yield build
    build.remove_created()
    for group in list(bpy.data.node_groups):
        bpy.data.node_groups.remove(group)
    bpy.data.collections.remove(collection)


def _element() -> Element:
    pairs = [
        ("ConfigType", "MATERIAL"),
        ("Name", "skin"),
        ("ShaderID", 8),
        ("cModelDiffTex", "data/t/diff.psd"),
        ("cModelNormalTex", "data/t/norm.psd"),
        ("DYE_MASK_ENABLED", 1),
        ("cDyeMask", "data/t/mask.psd"),
        ("MULTI_DYE_ENABLED", 1),
        ("cMultiDyeColorVariationTex", "data/t/pal.psd"),
        ("MULTI_DYE_CHANNEL_COUNT", 1),
    ]
    return Element(
        spec="MATERIAL", uid="d1", fields=tuple(FieldValue(k, v) for k, v in pairs), order=tuple(k for k, _ in pairs)
    )


def test_palette_is_wired_and_tints(ctx: BuildContext) -> None:
    mat = MaterialBuilder().build(_element(), ctx, None)
    tree = mat.node_tree
    grp = next(n for n in tree.nodes if n.bl_idname == "ShaderNodeGroup")
    assert grp.inputs["Dye Mask"].is_linked
    assert grp.inputs["Dye Color A"].is_linked
    assert grp.inputs["Use Multi Dye"].default_value == 1.0
    # the palette column comes from the object (and its instancer), not from a scene-wide setting
    attrs = [n for n in tree.nodes if n.bl_idname == "ShaderNodeAttribute"]
    assert {(n.attribute_type, n.attribute_name) for n in attrs} == {
        ("OBJECT", "anno_dye_variation"),
        ("INSTANCER", "anno_dye_variation"),
    }
    assert all(n.outputs["Fac"].is_linked for n in attrs)
    uvs = [n for n in tree.nodes if n.name.startswith("AnnoDyeUV")]
    assert uvs and all(n.inputs[0].is_linked for n in uvs)


def test_simple_unit_material_keeps_the_dye(ctx: BuildContext) -> None:
    """Regression: simple feedback unit materials showed only the grey diffuse texture."""
    full = MaterialBuilder().build(_element(), ctx, None)
    mesh = bpy.data.meshes.new("dye_unit")
    mesh.materials.append(full)
    obj = bpy.data.objects.new("dye_unit", mesh)
    unit_materials.apply([obj], True)
    simple = obj.material_slots[0].material
    assert simple != full

    def check() -> None:
        nodes = simple.node_tree.nodes
        bsdf = next(n for n in nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
        assert bsdf.inputs["Base Color"].links[0].from_node.bl_idname == "ShaderNodeMix"
        assert nodes["AnnoDyeA"].outputs["Color"].is_linked
        assert {n.attribute_name for n in nodes if n.bl_idname == "ShaderNodeAttribute"} == {"anno_dye_variation"}
        assert not any(n.bl_idname == "ShaderNodeNormalMap" for n in nodes)

    check()
    # a simple material saved by an older version is rebuilt in place
    del simple[unit_materials._VERSION_KEY]
    simple.node_tree.nodes.clear()
    unit_materials.apply([obj], True)
    assert obj.material_slots[0].material == simple
    check()
    bpy.data.objects.remove(obj)
    bpy.data.meshes.remove(mesh)
    bpy.data.materials.remove(simple)


def test_simple_unit_material_follows_the_player_color(ctx: BuildContext) -> None:
    element = _element()
    fields = tuple(f for f in element.fields if not f.key.startswith(("MULTI_DYE", "cMultiDye")))
    element = Element(spec="MATERIAL", uid="d2", fields=fields, order=tuple(f.key for f in fields))
    full = MaterialBuilder().build(element, ctx, None)
    mesh = bpy.data.meshes.new("dye_player")
    mesh.materials.append(full)
    obj = bpy.data.objects.new("dye_player", mesh)
    unit_materials.apply([obj], True)
    simple = obj.material_slots[0].material
    project = bpy.context.scene.anno_project
    before = tuple(project.player_color)
    updater = PreviewUpdater()
    updater.refresh_changed()
    try:
        project.player_color = (1.0, 0.0, 0.0)
        updater.refresh_changed([])
        assert tuple(simple.node_tree.nodes["AnnoPlayerColor"].outputs[0].default_value)[:3] == (1.0, 0.0, 0.0)
    finally:
        project.player_color = before
        bpy.data.objects.remove(obj)
        bpy.data.meshes.remove(mesh)
        bpy.data.materials.remove(simple)
