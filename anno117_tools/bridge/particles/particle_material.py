"""Unlit sprite materials for ``.rdp`` previews.

colour = texture x tick colour (``anno_color``) x object tint (``COLOR_KEY``: cfg and COLOR_TRANSFORM), alpha likewise;
additive materials add their emission, the others blend over by alpha. Flipbook textures (``flipbook_grid``) show
the cell of the particle's age: spread over its life, or at ``MovieFPS`` when that is set. ``cropUVWH`` then picks
the atlas region. A colour ramp (``EmissiveRampPath``, else ``AlbedoRampPath``) recolours the sprite by its green
channel. Six-way lightmaps are not previewed. Refractive materials (heat haze) are built by ``heat_haze``.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

import bpy
import numpy as np

from ...core.particles.flipbook_grid import SINGLE, Grid, flipbook_grid, strip_grid
from ...core.particles.rdp_material import RdpMaterial
from ..materials.image_loader import ImageLoader, is_placeholder
from .cache_mesh import AGE, AGE_SECONDS, COLOR, ROTATION, SCALE
from .heat_haze import HAZE_KEY, fill_haze, sync_material
from .playback_nodes import CENTER, CORNER, FACING, UV_NAME

if TYPE_CHECKING:
    from ..mapping.build_context import BuildContext

BOOST_PER_STEP = 0.1  # ColorBoost is HDR in game (0..29); a gentle approximation keeps previews readable
VERSION_KEY = "anno117_version"
VERSION = 5  # of the node tree; also raise PREVIEW_SHADER_VERSION, library entries hold built materials
COLOR_KEY = "anno117_particle_color"  # object property: the preview's RGBA tint
GRID_KEY = "anno117_flipbook"  # image custom property caching the detected (columns, rows)


def image_grid(image: bpy.types.Image) -> Grid:
    """The flipbook layout of ``image``; the pixel scan of square sheets runs once per image."""
    if is_placeholder(image):
        return SINGLE
    cached = image.get(GRID_KEY)
    if cached is not None and len(cached) == 2:
        return (int(cached[0]), int(cached[1]))
    width, height = image.size
    grid = strip_grid(width, height)
    if grid is None and width == height and width > 0:
        pixels = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        grid = flipbook_grid(pixels.reshape(height, width, 4)[:, :, 3])
    grid = grid or SINGLE
    image[GRID_KEY] = grid
    return grid


class _Tree:
    def __init__(self, mat: bpy.types.Material) -> None:
        self.tree = mat.node_tree

    def node(self, kind: str, **props: Any) -> Any:
        node = self.tree.nodes.new(kind)
        for key, value in props.items():
            setattr(node, key, value)
        return node

    def link(self, out: Any, into: Any) -> None:
        self.tree.links.new(out, into)

    def math(self, operation: str, a: Any, b: Any = None) -> Any:
        node = self.node("ShaderNodeMath", operation=operation)
        for socket, value in ((node.inputs[0], a), (node.inputs[1], b)):
            if isinstance(value, (int, float)):
                socket.default_value = float(value)
            elif value is not None:
                self.link(value, socket)
        return node.outputs[0]

    def multiply_color(self, a: Any, b: Any) -> Any:
        node = self.node("ShaderNodeMix", data_type="RGBA", blend_type="MULTIPLY")
        node.inputs["Factor"].default_value = 1.0
        self.link(a, node.inputs[6])
        self.link(b, node.inputs[7])
        return node.outputs[2]

    def attribute(self, name: str, output: str = "Fac") -> Any:
        node = self.node("ShaderNodeAttribute", attribute_name=name)
        return node.outputs[output]


def _cell_uv(t: _Tree, uv: Any, grid: Grid, fps: float) -> Any:
    """``uv`` moved into the flipbook cell of the particle's age (cells left to right, top to bottom)."""
    columns, rows = grid
    cells = columns * rows
    if fps > 0.0:
        index = t.math("FLOORED_MODULO", t.math("FLOOR", t.math("MULTIPLY", t.attribute(AGE_SECONDS), fps)), cells)
    else:
        index = t.math("MINIMUM", t.math("FLOOR", t.math("MULTIPLY", t.attribute(AGE), cells)), cells - 1)
    column = t.math("FLOORED_MODULO", index, columns)
    row_from_bottom = t.math("SUBTRACT", rows - 1, t.math("FLOOR", t.math("DIVIDE", index, columns)))
    split = t.node("ShaderNodeSeparateXYZ")
    t.link(uv, split.inputs[0])
    joined = t.node("ShaderNodeCombineXYZ")
    t.link(t.math("DIVIDE", t.math("ADD", split.outputs["X"], column), columns), joined.inputs["X"])
    t.link(t.math("DIVIDE", t.math("ADD", split.outputs["Y"], row_from_bottom), rows), joined.inputs["Y"])
    return joined.outputs[0]


def _ramp_color(t: _Tree, texture: Any, ramp: bpy.types.Image) -> Any:
    """The ramp colour at the sprite's green channel (fire sprites are pure green masks; the ramp makes them orange).

    The sprite is read as sRGB, so its green is brought back to the raw value the game samples with; every ramp row is
    the same, so the middle row is used."""
    split = t.node("ShaderNodeSeparateColor")
    t.link(texture.outputs["Color"], split.inputs["Color"])
    raw = t.math("POWER", split.outputs["Green"], 1.0 / 2.2)
    joined = t.node("ShaderNodeCombineXYZ")
    t.link(raw, joined.inputs["X"])
    joined.inputs["Y"].default_value = 0.5
    lookup = t.node("ShaderNodeTexImage", image=ramp, extension="EXTEND")
    t.link(joined.outputs[0], lookup.inputs["Vector"])
    return lookup.outputs["Color"]


def _to_world(t: _Tree, kind: str, source: str, value: Any) -> Any:
    node = t.node("ShaderNodeVectorTransform", vector_type=kind, convert_from=source, convert_to="WORLD")
    if isinstance(value, tuple):
        node.inputs["Vector"].default_value = value
    else:
        t.link(value, node.inputs["Vector"])
    return node.outputs["Vector"]


def _vector_math(t: _Tree, operation: str, a: Any, b: Any = None) -> Any:
    """``b`` is the factor of SCALE, else the second vector."""
    node = t.node("ShaderNodeVectorMath", operation=operation)
    t.link(a, node.inputs[0])
    if b is not None:
        t.link(b, node.inputs["Scale"] if operation == "SCALE" else node.inputs[1])
    return node.outputs["Value" if operation == "LENGTH" else "Vector"]


def _face_view(t: _Tree, output: Any) -> None:
    """Turn camera-facing quads to the view in the shader (EEVEE and Cycles; Solid view shows no displacement).

    The node group can only face the quads relative to the particle object. Inside a collection instance that is
    wrong: all instances share one evaluated mesh, whatever their rotation. The shader sees each instance's own
    matrix, so it moves every corner to world centre + view right / up x corner."""
    rotation = t.node("ShaderNodeSeparateXYZ")
    t.link(t.attribute(ROTATION, "Vector"), rotation.inputs[0])
    spin = t.node("ShaderNodeVectorRotate", rotation_type="Z_AXIS")
    corner = _vector_math(t, "MULTIPLY", t.attribute(CORNER, "Vector"), t.attribute(SCALE, "Vector"))
    t.link(corner, spin.inputs["Vector"])
    t.link(t.math("MULTIPLY", rotation.outputs["Y"], math.tau), spin.inputs["Angle"])
    instance_scale = _vector_math(t, "LENGTH", _to_world(t, "VECTOR", "OBJECT", (1.0, 0.0, 0.0)))
    offset = t.node("ShaderNodeSeparateXYZ")
    t.link(_vector_math(t, "SCALE", spin.outputs["Vector"], instance_scale), offset.inputs[0])
    right = _vector_math(t, "SCALE", _to_world(t, "VECTOR", "CAMERA", (1.0, 0.0, 0.0)), offset.outputs["X"])
    up = _vector_math(t, "SCALE", _to_world(t, "VECTOR", "CAMERA", (0.0, 1.0, 0.0)), offset.outputs["Y"])
    center = _to_world(t, "POINT", "OBJECT", t.attribute(CENTER, "Vector"))
    target = _vector_math(t, "ADD", center, _vector_math(t, "ADD", right, up))
    move = _vector_math(t, "SUBTRACT", target, t.node("ShaderNodeNewGeometry").outputs["Position"])
    displace = t.node("ShaderNodeVectorDisplacement", space="WORLD")
    displace.inputs["Midlevel"].default_value = 0.0
    displace.inputs["Scale"].default_value = 1.0
    t.link(_vector_math(t, "SCALE", move, t.attribute(FACING)), displace.inputs["Vector"])
    t.link(displace.outputs[0], output.inputs["Displacement"])


def _fill(
    mat: bpy.types.Material, spec: RdpMaterial, image: bpy.types.Image | None, ramp: bpy.types.Image | None = None
) -> None:
    mat.node_tree.nodes.clear()
    t = _Tree(mat)
    uv = t.node("ShaderNodeUVMap", uv_map=UV_NAME).outputs["UV"]
    tint = t.node("ShaderNodeAttribute", attribute_type="OBJECT", attribute_name=f'["{COLOR_KEY}"]')
    color = t.multiply_color(t.attribute(COLOR, "Color"), tint.outputs["Color"])
    alpha = t.math("MULTIPLY", t.attribute(COLOR, "Alpha"), tint.outputs["Alpha"])
    if image is not None:
        grid = image_grid(image)
        if grid != SINGLE:
            uv = _cell_uv(t, uv, grid, spec.movie_fps)
        u, v, w, h = spec.crop
        crop = t.node("ShaderNodeMapping")
        crop.inputs["Location"].default_value = (u, 1.0 - v - h, 0.0)  # texture v runs down, Blender v up
        crop.inputs["Scale"].default_value = (w, h, 1.0)
        t.link(uv, crop.inputs["Vector"])
        texture = t.node("ShaderNodeTexImage", image=image)
        t.link(crop.outputs["Vector"], texture.inputs["Vector"])
        sprite = texture.outputs["Color"]
        if ramp is not None and not is_placeholder(ramp):
            sprite = _ramp_color(t, texture, ramp)
        color = t.multiply_color(color, sprite)
        alpha = t.math("MULTIPLY", alpha, texture.outputs["Alpha"])
    mat.pop(HAZE_KEY, None)
    if spec.refractive:
        for output in fill_haze(t, color, alpha):
            _face_view(t, output)
        _set_surface(mat)
        mat[HAZE_KEY] = True
        sync_material(mat)
        return
    emission = t.node("ShaderNodeEmission")
    emission.inputs["Strength"].default_value = 1.0 + spec.color_boost * BOOST_PER_STEP
    transparent = t.node("ShaderNodeBsdfTransparent")
    if spec.additive:  # adds light, faded by alpha
        t.link(t.multiply_color(color, alpha), emission.inputs["Color"])
        shader = t.node("ShaderNodeAddShader")
        t.link(transparent.outputs[0], shader.inputs[0])
        t.link(emission.outputs[0], shader.inputs[1])
    else:
        t.link(color, emission.inputs["Color"])
        shader = t.node("ShaderNodeMixShader")
        t.link(alpha, shader.inputs["Fac"])
        t.link(transparent.outputs[0], shader.inputs[1])
        t.link(emission.outputs[0], shader.inputs[2])
    output = t.node("ShaderNodeOutputMaterial")
    t.link(shader.outputs[0], output.inputs["Surface"])
    _face_view(t, output)
    _set_surface(mat)


def _set_surface(mat: bpy.types.Material) -> None:
    mat.displacement_method = "DISPLACEMENT"
    # EEVEE grows the culling bounds by this, and large blended bounds are very slow (50 m: 20x the frame time). The
    # bounds already hold every particle centre, so without it a sprite can at most vanish early at the view's edge.
    mat.max_vertex_displacement = 0.0
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = False


def particle_material(name: str, spec: RdpMaterial, ctx: BuildContext, grid: Grid | None = None) -> bpy.types.Material:
    """The material ``name`` (reused when it already exists, e.g. from another asset playing the same file).

    ``grid`` is the flipbook layout the cfg names (``SubImageSize``); without it the texture is scanned."""
    existing = bpy.data.materials.get(name)
    if existing is not None and existing.get(VERSION_KEY) == VERSION:
        return existing
    if existing is not None and existing.library is None:
        mat = existing  # from an older version: refill it
    else:
        mat = bpy.data.materials.new(name)
        ctx.track(mat)
    if mat.node_tree is None:  # Blender 5 materials always have a node tree; older ones need use_nodes
        mat.use_nodes = True
    image = ImageLoader(ctx).load(spec.texture, "diffuse") if spec.texture else None
    if image is not None and grid is not None and not is_placeholder(image):
        image[GRID_KEY] = grid
    ramp = ImageLoader(ctx).load(spec.ramp, "diffuse") if spec.ramp and image is not None else None
    _fill(mat, spec, image, ramp)
    mat[VERSION_KEY] = VERSION
    return mat
