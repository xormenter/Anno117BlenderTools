"""unit_materials.apply: simple materials replace preview materials and switching back restores every slot exactly."""

from __future__ import annotations

import bpy

from anno117_tools.bridge.feedback import unit_materials


def _preview_material(name: str, image: bpy.types.Image | None) -> bpy.types.Material:
    name_ = "AnnoPreview_Test"
    group = bpy.data.node_groups.get(name_) or bpy.data.node_groups.new(name_, "ShaderNodeTree")
    if "Diffuse Tex" not in group.interface.items_tree:
        group.interface.new_socket("Diffuse Tex", in_out="INPUT", socket_type="NodeSocketColor")
        group.interface.new_socket("Use Alpha", in_out="INPUT", socket_type="NodeSocketFloat")
        group.interface.new_socket("Use Clip", in_out="INPUT", socket_type="NodeSocketFloat")
    mat = bpy.data.materials.new(name)
    node = mat.node_tree.nodes.new("ShaderNodeGroup")
    node.node_tree = group
    node.inputs["Use Alpha"].default_value = 1.0
    node.inputs["Use Clip"].default_value = 1.0
    if image is not None:
        tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
        tex.image = image
        mat.node_tree.links.new(tex.outputs["Color"], node.inputs["Diffuse Tex"])
    return mat


def _part(materials: list[bpy.types.Material], links: list[str]) -> bpy.types.Object:
    mesh = bpy.data.meshes.new("unit_mat_test")
    obj = bpy.data.objects.new("unit_mat_test", mesh)
    for mat, link in zip(materials, links, strict=True):
        mesh.materials.append(mat)
        slot = obj.material_slots[len(mesh.materials) - 1]
        slot.link = link
        if link == "OBJECT":
            slot.material = mat
    return obj


def test_simple_on_off_restores_slots() -> None:
    image = bpy.data.images.new("unit_mat_diffuse", 2, 2)
    textured = _preview_material("textured", image)
    plain = _preview_material("plain", None)
    other = bpy.data.materials.new("not_a_preview")  # no AnnoPreview group: left alone
    obj = _part([textured, plain, other], ["DATA", "OBJECT", "DATA"])
    before = [(s.link, s.material) for s in obj.material_slots]

    assert unit_materials.apply([obj], True) == 2
    simple = obj.material_slots[0].material
    assert simple is not textured and simple[unit_materials.SOURCE_KEY] == textured
    assert any(n.bl_idname == "ShaderNodeTexImage" and n.image == image for n in simple.node_tree.nodes)
    assert obj.material_slots[1].material[unit_materials.SOURCE_KEY] == plain
    assert obj.material_slots[2].material == other
    assert obj.data.materials[0] == textured  # the unit's own data is untouched

    assert unit_materials.apply([obj], True) == 0  # applying twice changes nothing, reuses the simple material
    second = _part([textured], ["DATA"])
    unit_materials.apply([second], True)
    assert second.material_slots[0].material == simple

    assert unit_materials.apply([obj], False) == 2
    assert [(s.link, s.material) for s in obj.material_slots] == before
    assert not [k for k in obj.keys() if k.startswith("anno117_full_")]  # noqa: SIM118 (ID has no __iter__)
