"""InfoFeedbackAreaMapper: the ifo FeedbackArea (two 0/1 bitmaps, XZ and AQ) as two editable cell grids.

Each ``<XZ>`` / ``<AQ>`` layer has ``AABBMin{X,Z}`` and ``Data`` with ``Line`` rows of ``0``/``1`` characters
(``core.domain.feedback_grid``). Each layer becomes one mesh with a quad for every cell of its grid, active or not:
material slot 1 ("active", orange) marks a set cell, slot 0 ("inactive", grey) an unset one. The XZ mesh is the
element's object; the AQ mesh is its child (kind NONE, so the ownership walk ignores it). Grid placement is kept in
the custom properties ``anno_fa_layer`` / ``anno_fa_min`` / ``anno_fa_size`` so the grid can be resized.

On export the active faces are mapped back to cells by their centres. An unchanged grid writes only the digits, so
the formatting is kept; a resized grid rewrites ``AABBMin`` and the ``Data`` rows with the original indentation.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import bpy
import numpy as np

from ...core.domain.element import Element, FieldValue, RawFragment
from ...core.domain.feedback_grid import CELL_SIZE, FeedbackGrid
from ...core.validation.issue import Severity
from .. import kinds
from .part_mapper import asset_root_of
from .transform_locks import lock_transform

if TYPE_CHECKING:
    from .build_context import BuildContext
    from .extract_context import ExtractContext

LAYERS: tuple[str, ...] = ("XZ", "AQ")
LAYER_PROP = "anno_fa_layer"
MIN_PROP = "anno_fa_min"
SIZE_PROP = "anno_fa_size"
ACTIVE_SLOT = 1
_MATERIALS = (
    ("Anno FeedbackArea Inactive", (0.35, 0.35, 0.35, 0.25)),
    ("Anno FeedbackArea Active", (1.0, 0.45, 0.05, 0.75)),
)
_STYLE_PROP = "anno_fa_style"
_STYLE_VERSION = 1
_LINE = re.compile(rb"(<Line>)([01]*)(</Line>)")
_LINE_INDENT = re.compile(rb"([ \t]*)<Line>")
_DATA_BODY = re.compile(rb"(<Data>)(.*?)([ \t]*</Data>)", re.S)


def _data_index(layer: Element) -> int | None:
    for i, frag in enumerate(layer.raw):
        if b"<Data>" in frag.data:
            return i
    return None


def _origin(layer: Element) -> tuple[float, float]:
    items = layer.items("AABBMin")
    if not items:
        return (0.0, 0.0)
    x, z = items[0].value("X"), items[0].value("Z")
    return (float(x) if isinstance(x, (int, float)) else 0.0, float(z) if isinstance(z, (int, float)) else 0.0)


def _rows(layer: Element) -> list[bytes] | None:
    index = _data_index(layer)
    if index is None:
        return None
    return [m.group(2) for m in _LINE.finditer(layer.raw[index].data)]


def layer_grid(layer: Element) -> FeedbackGrid | None:
    """The stored grid of a layer element, or None when it has no ``Data``."""
    rows = _rows(layer)
    if rows is None:
        return None
    return FeedbackGrid.from_lines(*_origin(layer), rows)


def materials() -> tuple[bpy.types.Material, bpy.types.Material]:
    """The shared inactive / active materials (created on first use)."""
    out = []
    for name, color in _MATERIALS:
        mat = bpy.data.materials.get(name)
        if mat is None:
            mat = bpy.data.materials.new(name)
        if mat.get(_STYLE_PROP) != _STYLE_VERSION:
            _style(mat, color)
        out.append(mat)
    return out[0], out[1]


def _style(mat: bpy.types.Material, color: tuple[float, float, float, float]) -> None:
    """Flat, unlit colour in Solid view and in Material Preview / Rendered (emission, alpha blended)."""
    mat.diffuse_color = color
    mat.blend_method = "BLEND"
    mat.use_backface_culling = False
    tree = mat.node_tree
    if tree is None:
        mat.use_nodes = True
        tree = mat.node_tree
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    emit = tree.nodes.new("ShaderNodeEmission")
    clear = tree.nodes.new("ShaderNodeBsdfTransparent")
    mix = tree.nodes.new("ShaderNodeMixShader")
    emit.inputs["Color"].default_value = color
    emit.inputs["Strength"].default_value = 1.0
    mix.inputs[0].default_value = color[3]  # 0 = transparent, 1 = emission
    tree.links.new(clear.outputs[0], mix.inputs[1])
    tree.links.new(emit.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], out.inputs["Surface"])
    mat[_STYLE_PROP] = _STYLE_VERSION


def is_grid_object(obj: bpy.types.Object | None) -> bool:
    """True for an XZ or AQ feedback-area grid mesh."""
    return obj is not None and obj.type == "MESH" and obj.get(LAYER_PROP) in LAYERS


def write_grid(obj: bpy.types.Object, grid: FeedbackGrid) -> None:
    """Fill the object's mesh with a quad per cell of ``grid`` (local XY = Anno XZ) and store the placement."""
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    slots: list[int] = []
    for r in range(grid.rows):
        for c in range(grid.cols):
            x0, y0 = grid.min_x + c * CELL_SIZE, grid.min_z + r * CELL_SIZE
            b = len(verts)
            verts += [(x0, y0, 0.0), (x0 + CELL_SIZE, y0, 0.0), (x0 + CELL_SIZE, y0 + CELL_SIZE, 0.0)]
            verts.append((x0, y0 + CELL_SIZE, 0.0))
            faces.append((b, b + 1, b + 2, b + 3))
            slots.append(ACTIVE_SLOT if (r, c) in grid.cells else 0)
    mesh = obj.data
    mesh.clear_geometry()
    mesh.materials.clear()
    mesh.from_pydata(verts, [], faces)
    for mat in materials():
        mesh.materials.append(mat)
    if slots:
        mesh.polygons.foreach_set("material_index", np.array(slots, dtype=np.int32))
    mesh.update()
    obj[MIN_PROP] = (grid.min_x, grid.min_z)
    obj[SIZE_PROP] = (grid.cols, grid.rows)


def read_grid(obj: bpy.types.Object) -> tuple[FeedbackGrid, int]:
    """The grid as edited: placement from the properties, active cells from the faces' slots and centres.

    Returns the grid and the number of active faces that fall outside it.
    """
    min_x, min_z = (float(v) for v in obj.get(MIN_PROP, (0.0, 0.0)))
    cols, rows = (int(v) for v in obj.get(SIZE_PROP, (0, 0)))
    empty = FeedbackGrid(min_x, min_z, cols, rows)
    cells: set[tuple[int, int]] = set()
    outside = 0
    for poly in obj.data.polygons:
        if poly.material_index != ACTIVE_SLOT:
            continue
        cell = empty.cell_at(poly.center.x, poly.center.y)
        if cell is None:
            outside += 1
        else:
            cells.add(cell)
    return FeedbackGrid(min_x, min_z, cols, rows, frozenset(cells)), outside


def aq_child(obj: bpy.types.Object) -> bpy.types.Object | None:
    """The AQ grid under the XZ (element) object."""
    for child in obj.children:
        if child.type == "MESH" and child.get(LAYER_PROP) == "AQ":
            return child
    return None


def element_object(obj: bpy.types.Object | None) -> bpy.types.Object | None:
    """The XZ (element) object for either grid object."""
    if not is_grid_object(obj):
        return None
    return obj if obj.get(LAYER_PROP) == "XZ" else obj.parent


def _set_origin(layer: Element, grid: FeedbackGrid) -> Element:
    items = layer.items("AABBMin")
    if not items:
        return layer
    box = items[0].with_field(FieldValue("X", float(grid.min_x))).with_field(FieldValue("Z", float(grid.min_z)))
    return layer.with_items("AABBMin", (box, *items[1:]))


def _rewrite_data(data: bytes, grid: FeedbackGrid, same_shape: bool) -> bytes:
    lines = [line.encode("ascii") for line in grid.lines()]
    if same_shape:
        counter = iter(lines)
        return _LINE.sub(lambda m: m.group(1) + next(counter) + m.group(3), data)
    m = _DATA_BODY.search(data)
    if m is None:
        return data
    indent_m = _LINE_INDENT.search(m.group(2))
    close_indent = re.match(rb"[ \t]*", m.group(3)).group(0)  # type: ignore[union-attr]
    indent = indent_m.group(1) if indent_m else close_indent + b"  "
    nl = b"\r\n" if b"\r\n" in data else b"\n"
    body = nl + b"".join(indent + b"<Line>" + line + b"</Line>" + nl for line in lines)
    return data[: m.start()] + m.group(1) + body + m.group(3) + data[m.end() :]


def _with_layer(layer: Element, grid: FeedbackGrid) -> Element:
    """``layer`` rewritten for ``grid`` (unchanged when the stored grid is equal)."""
    index = _data_index(layer)
    stored = layer_grid(layer)
    if index is None or stored is None or stored == grid:
        return layer
    widths = {len(row) for row in _rows(layer) or []}
    same_shape = (stored.cols, stored.rows) == (grid.cols, grid.rows) and len(widths) <= 1
    if (stored.min_x, stored.min_z) != (grid.min_x, grid.min_z):
        layer = _set_origin(layer, grid)
    data = _rewrite_data(layer.raw[index].data, grid, same_shape)
    raw = (*layer.raw[:index], RawFragment(data), *layer.raw[index + 1 :])
    return Element(
        spec=layer.spec,
        uid=layer.uid,
        fields=layer.fields,
        lists=layer.lists,
        raw=raw,
        order=layer.order,
        text=layer.text,
    )


class InfoFeedbackAreaMapper:
    """XZ grid (element object) with the AQ grid as its child; everything else is kept on the stored element."""

    kind: str = kinds.IFO_POLYGON
    spec_names: tuple[str, ...] = ("IFO_FeedbackArea",)
    native_fields: frozenset[str] = frozenset({"XZ", "AQ"})
    object_lists: tuple[str, ...] = ()

    def _grid_object(
        self, name: str, layer: str, grid: FeedbackGrid, parent: bpy.types.Object, ctx: BuildContext
    ) -> bpy.types.Object:
        mesh = bpy.data.meshes.new(ctx.unique_name(name))
        ctx.track(mesh)
        obj = bpy.data.objects.new(ctx.unique_name(name), mesh)
        obj[LAYER_PROP] = layer
        write_grid(obj, grid)
        obj.show_wire = True
        obj.show_transparent = True
        obj.show_in_front = True  # drawn over the building, which otherwise hides the cells
        ctx.link(obj)
        obj.parent = parent
        lock_transform(obj)
        return obj

    def build(self, element: Element, parent: bpy.types.Object, ctx: BuildContext) -> bpy.types.Object:
        grids: dict[str, FeedbackGrid] = {}
        for key in LAYERS:
            items = element.items(key)
            grid = layer_grid(items[0]) if items else None
            grids[key] = grid if grid is not None else FeedbackGrid(0.0, 0.0, 0, 0)
        obj = self._grid_object("FeedbackArea XZ", "XZ", grids["XZ"], parent, ctx)
        obj.anno.kind = self.kind
        ctx.store(element, obj.anno.element)
        obj.matrix_world = asset_root_of(parent).matrix_world
        if element.items("AQ"):
            aq = self._grid_object("FeedbackArea AQ", "AQ", grids["AQ"], obj, ctx)
            aq.matrix_world = obj.matrix_world
            aq.hide_set(True)
        return obj

    def extract(self, obj: bpy.types.Object, ctx: ExtractContext) -> Element:
        element = ctx.load(obj.anno.element)
        sources = {"XZ": obj, "AQ": aq_child(obj)}
        for key in LAYERS:
            items = element.items(key)
            src = sources[key]
            if not items or src is None or not is_grid_object(src):
                continue
            grid, outside = read_grid(src)
            if outside:
                ctx.add_issue(
                    Severity.WARNING,
                    "ifo.feedback_area_outside",
                    f"{src.name}: {outside} active {key} cells outside the grid are not exported",
                    uid=element.uid,
                )
            new_layer = _with_layer(items[0], grid)
            if new_layer is not items[0]:
                element = element.with_items(key, (new_layer, *items[1:]))
        return element


MAPPERS: tuple[InfoFeedbackAreaMapper, ...] = (InfoFeedbackAreaMapper(),)
