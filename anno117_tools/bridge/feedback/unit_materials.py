"""Simple materials for feedback preview units: diffuse texture, dye colours and alpha clip only.

The full Anno preview material samples a normal map, so Blender recomputes the tangents of every re-skinned unit mesh
each frame in Material Preview, plus metal, gloss and AO maths per pixel. Units are small on screen, so the preview
swaps each actor part's material for a simple one (object-linked slot; the unit's own data stays untouched). The
full material and the slot's link mode are kept on the object, so switching back restores them exactly. Materials
without an Anno preview group (particles, effects) are left as they are.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

import bpy

from ..materials.preview_node_group_factory import PLAYER_COLOR_NODE, _Nodes, add_dye_palette, scene_state

log = logging.getLogger(__name__)

SOURCE_KEY = "anno117_simple_source"  # on a simple material: the full material it stands for
_FULL_KEY = "anno117_full_material_"  # + slot index, on an actor part: the full material of that slot
_LINK_KEY = "anno117_full_link_"  # + slot index: the slot's link mode before the swap
_VERSION_KEY = "anno117_simple_version"  # on a simple material: the _VERSION that built it
_VERSION = 2  # raise when _fill changes: simple materials saved in a file are then rebuilt
_GROUP_PREFIX = "AnnoPreview_"
_CLIP = 0.5  # same alpha reference as the full preview


def _preview_group(material: Any) -> Any:
    tree = material.node_tree
    if tree is None:
        return None
    for node in tree.nodes:
        group = getattr(node, "node_tree", None)
        if node.bl_idname == "ShaderNodeGroup" and group is not None and group.name.startswith(_GROUP_PREFIX):
            return node
    return None


def _input(node: Any, name: str, default: float = 0.0) -> float:
    socket = node.inputs.get(name)
    return float(socket.default_value) if socket is not None and hasattr(socket, "default_value") else default


def _image(group: Any, name: str) -> Any:
    """The image linked to the group's input ``name``, or None."""
    socket = group.inputs.get(name)
    if socket is None:
        return None
    for link in socket.links:
        image = getattr(link.from_node, "image", None)
        if image is not None:
            return image
    return None


def _dyed(n: _Nodes, group: Any, base: Any) -> Any:
    """``base`` tinted like in the full preview: mask R with the player or first palette colour, G with the second."""
    mask = _image(group, "Dye Mask")
    if mask is None:
        return base
    weights = n.add("ShaderNodeSeparateColor")
    n.link(n.add("ShaderNodeTexImage", image=mask).outputs["Color"], weights.inputs[0])
    palette = _image(group, "Dye Color A") if _input(group, "Use Multi Dye") > 0.5 else None
    if palette is None:
        player = n.add("ShaderNodeRGB", name=PLAYER_COLOR_NODE)
        player.outputs[0].default_value = (*scene_state().player_color, 1.0)
        return n.mix("MULTIPLY", weights.outputs[0], base, player.outputs[0])
    colors = add_dye_palette(n, palette)
    tint = n.mix("MIX", weights.outputs[0], (1.0, 1.0, 1.0, 1.0), colors["Dye Color A"])
    if _input(group, "Use Dye B") > 0.5:
        tint = n.mix("MIX", weights.outputs[1], tint, colors["Dye Color B"])
    return n.mix("MULTIPLY", 1.0, base, tint)


def _fill(mat: Any, full: Any, group: Any) -> None:
    """(Re)build the simple material ``mat`` of ``full``."""
    mat[SOURCE_KEY] = full
    mat[_VERSION_KEY] = _VERSION
    mat.surface_render_method = full.surface_render_method
    mat.use_backface_culling = full.use_backface_culling
    tree = mat.node_tree
    tree.nodes.clear()
    n = _Nodes(tree)
    out = n.add("ShaderNodeOutputMaterial")
    bsdf = n.add("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.8
    n.link(bsdf.outputs["BSDF"], out.inputs["Surface"])
    image = _image(group, "Diffuse Tex")
    if image is None:
        bsdf.inputs["Base Color"].default_value = (0.6, 0.6, 0.6, 1.0)
        return
    tex = n.add("ShaderNodeTexImage", image=image)
    n.link(_dyed(n, group, tex.outputs["Color"]), bsdf.inputs["Base Color"])
    if _input(group, "Use Alpha") > 0.5:
        alpha = tex.outputs["Alpha"]
        if _input(group, "Use Clip") > 0.5:
            alpha = n.math("GREATER_THAN", alpha, _CLIP)
        n.link(alpha, bsdf.inputs["Alpha"])


class _Simple:
    """Simple materials by full material, found in the file or built once."""

    def __init__(self) -> None:
        self.known: dict[int, Any] = {}
        for mat in bpy.data.materials:
            source = mat.get(SOURCE_KEY)
            if source is not None:
                group = _preview_group(source) if mat.get(_VERSION_KEY) != _VERSION else None
                if group is not None:
                    _fill(mat, source, group)
                self.known[source.as_pointer()] = mat

    def of(self, full: Any) -> Any:
        key = full.as_pointer()
        if key not in self.known:
            group = _preview_group(full)
            mat = None
            if group is not None:
                mat = bpy.data.materials.new(f"Simple {full.name}")
                _fill(mat, full, group)
            self.known[key] = mat
        return self.known[key]


def apply(parts: Iterable[Any], simple: bool) -> int:
    """Give the mesh parts simple materials (``simple``) or their full ones back; returns the slots changed."""
    cache = _Simple() if simple else None
    changed = 0
    for obj in parts:
        if obj.type != "MESH":
            continue
        for index, slot in enumerate(obj.material_slots):
            full_key, link_key = f"{_FULL_KEY}{index}", f"{_LINK_KEY}{index}"
            if cache is not None:
                full = obj.get(full_key) or slot.material
                lite = None if full is None else cache.of(full)
                if lite is None or slot.material == lite:
                    continue
                if full_key not in obj:
                    obj[full_key] = full
                    obj[link_key] = slot.link
                slot.link = "OBJECT"
                slot.material = lite
                changed += 1
            elif full_key in obj:
                full, link = obj[full_key], str(obj.get(link_key, "DATA"))
                slot.link = link
                if link == "OBJECT":
                    slot.material = full
                del obj[full_key]
                if link_key in obj:
                    del obj[link_key]
                changed += 1
    return changed
