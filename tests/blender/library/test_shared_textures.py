"""share_images: a game texture is written once to its own blend and every user links that one image."""

from __future__ import annotations

from pathlib import Path

import bpy

from anno117_tools.bridge.library.shared_textures import share_images, texture_blend_path


def _file_image(folder: Path, name: str) -> bpy.types.Image:
    source = bpy.data.images.new(f"src_{name}", 2, 2)
    source.filepath_raw = str(folder / name)
    source.file_format = "PNG"
    source.save()
    bpy.data.images.remove(source)
    image = bpy.data.images.load(str(folder / name))
    image.colorspace_settings.name = "Non-Color"
    image.anno.data_path = f"data/base/graphics/test/{name}"
    return image


def _material_with(image: bpy.types.Image) -> bpy.types.Material:
    mat = bpy.data.materials.new("shared_tex_test")
    node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    return mat


def test_images_are_shared_through_one_blend(tmp_path: Path) -> None:
    game, root = tmp_path / "game", tmp_path / "tex"
    game.mkdir()
    first = _file_image(game, "a_diff_0.png")
    mat = _material_with(first)
    blend = texture_blend_path(root, first, game / "a_diff_0.png")

    assert share_images([first], root) == 1
    assert blend.is_file()
    linked = mat.node_tree.nodes["Image Texture"].image
    assert linked.library is not None and linked.colorspace_settings.name == "Non-Color"
    assert str(linked.anno.data_path) == "data/base/graphics/test/a_diff_0.png"
    assert tuple(linked.size) == (2, 2)

    # a second entry using the same texture reuses the written blend and ends on the same linked image
    second = _file_image(game, "a_diff_0.png")
    other = _material_with(second)
    stamp = blend.stat().st_mtime_ns
    assert share_images([second], root) == 1
    assert blend.stat().st_mtime_ns == stamp
    assert other.node_tree.nodes["Image Texture"].image == linked


def test_unshareable_images_stay_local(tmp_path: Path) -> None:
    generated = bpy.data.images.new("generated_tex", 2, 2)
    missing = bpy.data.images.new("missing_tex", 2, 2)
    missing.source = "FILE"
    missing.filepath = str(tmp_path / "nope.png")
    missing.anno.data_path = "data/x/nope.png"
    assert share_images([generated, missing], tmp_path / "tex") == 0
    assert generated.library is None and missing.library is None
    assert not (tmp_path / "tex").exists()
