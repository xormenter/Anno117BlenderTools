"""Tests for the ifo mappers: group, boxes, polygons, heightmap, feedback area."""

from __future__ import annotations

import random
from collections.abc import Iterator
from pathlib import Path

import bpy
import pytest

from anno117_tools.bridge import kinds
from anno117_tools.bridge.mapping.build_context import BuildContext
from anno117_tools.bridge.mapping.extract_context import ExtractContext
from anno117_tools.bridge.mapping.mapper_registry import MapperRegistry
from anno117_tools.core.codecs.document_codec import DocumentCodec
from anno117_tools.core.domain.asset_document import AssetDocument, FileType
from anno117_tools.core.infra.settings import Settings
from anno117_tools.core.schema.schema_registry import SchemaRegistry
from anno117_tools.core.tagtree.tree_compare import CompareLevel, compare_bytes
from anno117_tools.core.vfs.layered_file_system import LayeredFileSystem

SAMPLE = b"""<Info>
  <BoundingBox>
    <Name>BoundingBox</Name>
    <Extents>
      <xf>2</xf>
      <yf>3</yf>
      <zf>4</zf>
    </Extents>
  </BoundingBox>
  <IntersectBox>
    <Position>
      <xf>1</xf>
      <yf>2</yf>
      <zf>3</zf>
    </Position>
    <Rotation>
      <xf>0</xf>
      <yf>0</yf>
      <zf>0</zf>
      <wf>1</wf>
    </Rotation>
    <Extents>
      <xf>0.5</xf>
      <yf>0.5</yf>
      <zf>0.5</zf>
    </Extents>
    <Name>box1</Name>
  </IntersectBox>
  <BuildBlocker>
    <Position>
      <xf>-1</xf>
      <zf>2.5</zf>
    </Position>
    <Position>
      <zf>1</zf>
    </Position>
    <Position>
      <xf>1.5</xf>
    </Position>
  </BuildBlocker>
  <WaterBlocker>
    <Position>
      <xf>1</xf>
      <zf>1</zf>
    </Position>
  </WaterBlocker>
  <FeedbackArea>
    <XZ>
      <AABBMin>
        <X>-0.5</X>
        <Z>-0.5</Z>
      </AABBMin>
      <Data>
        <Line>0110</Line>
        <Line>0010</Line>
      </Data>
    </XZ>
    <AQ>
      <AABBMin>
        <X>0</X>
        <Z>0</Z>
      </AABBMin>
      <Data>
        <Line>01</Line>
      </Data>
    </AQ>
  </FeedbackArea>
  <MeshHeightmap>
    <StartPos>
      <x>-1</x>
      <y>-2</y>
    </StartPos>
    <StepSize>
      <x>0.5</x>
      <y>0.5</y>
    </StepSize>
    <MaxHeight>0.4</MaxHeight>
    <Heightmap>
      <Width>3</Width>
      <Height>2</Height>
      <Map>
        <i />
        <i>
          <Height>0.25</Height>
        </i>
        <i />
        <i>
          <Height>0.125</Height>
        </i>
        <i />
        <i />
      </Map>
    </Heightmap>
  </MeshHeightmap>
  <VersionNumber>2.0</VersionNumber>
</Info>
"""

Env = tuple[BuildContext, ExtractContext, bpy.types.Object]


@pytest.fixture
def env() -> Iterator[Env]:
    collection = bpy.data.collections.new("test")
    bpy.context.scene.collection.children.link(collection)
    registry = SchemaRegistry.load_default()
    mappers = MapperRegistry.discover()
    ctx = BuildContext(
        registry=registry,
        mappers=mappers,
        fs=LayeredFileSystem([]),
        settings=Settings(game_dir=None, cache_dir=Path()),
        collection=collection,
    )
    root = bpy.data.objects.new("root", None)
    ctx.link(root)
    root.anno.kind = kinds.ASSET
    ex = ExtractContext(registry=registry, mappers=mappers, settings=ctx.settings, depsgraph=None)
    yield ctx, ex, root
    ctx.remove_created()
    bpy.data.collections.remove(collection)


def _build(env: Env, data: bytes = SAMPLE) -> tuple[DocumentCodec, AssetDocument, bpy.types.Object]:
    ctx, _, root = env
    codec = DocumentCodec(ctx.registry)
    doc = codec.read(data, FileType.IFO)
    group = ctx.mappers.get("IFO_FILE").build(doc.root, root, ctx)
    return codec, doc, group


def _roundtrip(env: Env, codec: DocumentCodec, doc: AssetDocument, group: bpy.types.Object) -> bytes:
    _, ex, _ = env
    bpy.context.view_layer.update()
    element = ex.mappers.get("IFO_FILE").extract(group, ex)
    return codec.write(AssetDocument(doc.file_type, element, doc.float_style, doc.preamble))


def _child(group: bpy.types.Object, spec: str) -> bpy.types.Object:
    return next(c for c in group.children if c.anno.element.spec == spec)


def test_group_and_kinds(env: Env) -> None:
    _, _, group = _build(env)
    assert group.name.startswith("Info") and group.anno.kind == kinds.INFO_GROUP
    assert _child(group, "IFO_BoundingBox").anno.kind == kinds.IFO_BOX
    assert _child(group, "IFO_BuildBlocker").anno.kind == kinds.IFO_POLYGON
    assert _child(group, "IFO_MeshHeightmap").anno.kind == kinds.IFO_HEIGHTMAP


def test_roundtrip_unchanged(env: Env) -> None:
    codec, doc, group = _build(env)
    out = _roundtrip(env, codec, doc, group)
    assert compare_bytes(SAMPLE, out).level <= CompareLevel.EQUIVALENT
    assert b"<i />" in out


def test_box_geometry_and_scale_edit(env: Env) -> None:
    codec, doc, group = _build(env)
    box = _child(group, "IFO_IntersectBox")
    assert box.empty_display_type == "CUBE"
    assert tuple(round(v, 4) for v in box.location) == (1.0, 3.0, 2.0)
    assert tuple(round(v, 4) for v in box.scale) == (0.5, 0.5, 0.5)
    box.scale = (1.0, 2.0, 3.0)
    out = codec.read(_roundtrip(env, codec, doc, group), FileType.IFO)
    ext = out.root.items("IntersectBox")[0].value("Extents")
    assert tuple(round(c, 4) for c in ext if c is not None) == (1.0, 3.0, 2.0)


def test_polygon_points_and_vertex_edit(env: Env) -> None:
    codec, doc, group = _build(env)
    poly = _child(group, "IFO_BuildBlocker")
    assert [tuple(v.co) for v in poly.data.vertices] == [(-1.0, 2.5, 0.0), (0.0, 1.0, 0.0), (1.5, 0.0, 0.0)]
    assert len(poly.data.polygons) == 1
    poly.data.vertices[2].co.x = 3.0
    out = _roundtrip(env, codec, doc, group)
    pts = codec.read(out, FileType.IFO).root.items("BuildBlocker")[0].items("Position")
    assert pts[2].value("xf") == 3.0 and pts[2].field("zf") is None
    assert pts[1].field("xf") is None


def test_single_point_polygon(env: Env) -> None:
    _, _, group = _build(env)
    poly = _child(group, "IFO_WaterBlocker")
    assert len(poly.data.vertices) == 1 and len(poly.data.polygons) == 0


def test_heightmap_grid_edit_and_empty_cells(env: Env) -> None:
    codec, doc, group = _build(env)
    hm = _child(group, "IFO_MeshHeightmap")
    assert len(hm.data.vertices) == 6
    assert tuple(hm.data.vertices[1].co) == (-0.5, -2.0, 0.25)
    assert not hm.data.attributes["_anno_has_height"].data[0].value
    hm.data.vertices[4].co.z = 0.5
    out = _roundtrip(env, codec, doc, group)
    cells = codec.read(out, FileType.IFO).root.items("MeshHeightmap")[0].items("Heightmap")[0].items("Map")
    assert [c.value("Height") for c in cells] == [None, 0.25, None, 0.125, 0.5, None]
    assert out.count(b"<i />") == 3


def test_heightmap_resize_and_clear(env: Env) -> None:
    from anno117_tools.bridge.mapping.info_heightmap_mapper import read_heightmap, write_heightmap
    from anno117_tools.core.domain.heightmap_grid import fit_heightmap

    codec, doc, group = _build(env)
    hm = _child(group, "IFO_MeshHeightmap")
    new = fit_heightmap(read_heightmap(hm), (-1.0, -2.0, 0.0, -1.5), 0.5)
    assert (new.start, new.width, new.height) == ((-1.5, -2.5), 5, 4)
    write_heightmap(hm, new)
    assert len(hm.data.vertices) == 20
    root = codec.read(_roundtrip(env, codec, doc, group), FileType.IFO).root.items("MeshHeightmap")[0]
    assert root.value("StartPos")[:2] == (-1.5, -2.5)
    grid = root.items("Heightmap")[0]
    assert (grid.value("Width"), grid.value("Height")) == (5, 4)
    heights = [c.value("Height") for c in grid.items("Map")]
    assert heights[7] == 0.25 and heights[11] == 0.125
    assert sum(h is not None for h in heights) == 2
    write_heightmap(hm, read_heightmap(hm).cleared())
    root = codec.read(_roundtrip(env, codec, doc, group), FileType.IFO).root.items("MeshHeightmap")[0]
    assert all(c.value("Height") is None for c in root.items("Heightmap")[0].items("Map"))


def test_heightmap_readonly_with_other_content(env: Env) -> None:
    old = b"<i />\n        <i>\n          <Height>0.25"
    new = b"<i><Odd>1</Odd></i>\n        <i>\n          <Height>0.25"
    data = SAMPLE.replace(old, new, 1)
    assert data != SAMPLE
    codec, doc, group = _build(env, data)
    hm = _child(group, "IFO_MeshHeightmap")
    assert hm.get("anno_export_readonly")
    hm.data.vertices[1].co.z = 9.0
    out = _roundtrip(env, codec, doc, group)
    assert compare_bytes(data, out).level <= CompareLevel.EQUIVALENT


def test_feedback_area_edit(env: Env) -> None:
    codec, doc, group = _build(env)
    fa = _child(group, "IFO_FeedbackArea")
    assert len(fa.data.polygons) == 8  # full 4 x 2 grid
    assert sum(p.material_index == 1 for p in fa.data.polygons) == 3
    aq = next(c for c in fa.children if c.get("anno_fa_layer") == "AQ")
    assert len(aq.data.polygons) == 2
    out = _roundtrip(env, codec, doc, group)
    assert compare_bytes(SAMPLE, out).level <= CompareLevel.EQUIVALENT
    fa.data.polygons[1].material_index = 0
    aq.data.polygons[0].material_index = 1
    out = _roundtrip(env, codec, doc, group).replace(b"\r\n", b"\n")
    assert b"<Line>0010</Line>\n        <Line>0010</Line>" in out
    assert b"<Line>11</Line>" in out


def test_feedback_area_resize(env: Env) -> None:
    from anno117_tools.bridge.mapping.info_feedback_area_mapper import write_grid
    from anno117_tools.core.domain.feedback_grid import FeedbackGrid

    codec, doc, group = _build(env)
    fa = _child(group, "IFO_FeedbackArea")
    write_grid(fa, FeedbackGrid.from_lines(-1.0, -0.25, ["101", "111", "010"]))
    out = _roundtrip(env, codec, doc, group).replace(b"\r\n", b"\n")
    assert b"<X>-1</X>" in out and b"<Z>-0.25</Z>" in out
    assert b"<Line>101</Line>\n        <Line>111</Line>\n        <Line>010</Line>\n      </Data>" in out
    assert b"<Line>01</Line>" in out  # AQ untouched


@pytest.mark.corpus
def test_corpus_sample(env: Env, corpus_sample, game_dir: Path) -> None:
    files = [p for p in game_dir.rglob("*.ifo") if p.stat().st_size < 3_000_000]
    random.Random(24).shuffle(files)
    counts = {0: 0, 1: 0, 2: 0}
    bad: list[str] = []
    for path in corpus_sample(files, light=4, full=30):
        data = path.read_bytes()
        ctx, ex, root = env
        codec = DocumentCodec(ctx.registry)
        doc = codec.read(data, FileType.IFO)
        group = ctx.mappers.get("IFO_FILE").build(doc.root, root, ctx)
        element = ex.mappers.get("IFO_FILE").extract(group, ex)
        out = codec.write(AssetDocument(doc.file_type, element, doc.float_style, doc.preamble))
        level = int(compare_bytes(data, out).level)
        counts[min(level, 2)] += 1
        if level > 1:
            bad.append(str(path))
    assert not bad, (counts, bad[:5])
