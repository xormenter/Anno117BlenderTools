from __future__ import annotations

from dataclasses import dataclass

import bpy
from part_helpers import (
    asset_with,
    ctx,  # noqa: F401
    extract_ctx,
    item,
    round_trip,
    update,
)

from anno117_tools.bridge import kinds
from anno117_tools.bridge.mapping.asset_mapper import AssetMapper
from anno117_tools.bridge.mapping.build_context import BuildContext
from anno117_tools.core.domain.data_path import DataPath
from anno117_tools.core.domain.element import FieldValue

FILE = item("FILE", "f0", (FieldValue("Name", "sub"), FieldValue("FileName", "data/test/sub/part.cfg")))


@dataclass
class _Provider:
    collection: bpy.types.Collection

    def instance_collection(self, data_path: DataPath) -> bpy.types.Collection | None:
        return self.collection


def test_placeholder_and_round_trip(ctx: BuildContext) -> None:  # noqa: F811
    asset = asset_with("Files", FILE)
    root, out = round_trip(asset, ctx)
    obj = next(o for o in root.children if o.anno.kind == kinds.FILE)
    assert obj.name == "part"
    assert obj.empty_display_type == "CUBE"
    assert obj.empty_display_size == 0.5
    assert obj.instance_collection is None
    assert out == asset


def test_move_changes_only_transformer(ctx: BuildContext) -> None:  # noqa: F811
    asset = asset_with("Files", FILE)
    root = AssetMapper().build_asset(asset, ctx)
    obj = next(o for o in root.children if o.anno.kind == kinds.FILE)
    obj.location.x += 1.0
    update()
    out = AssetMapper().extract_asset(root, extract_ctx(ctx))
    new = out.graphics.root.items("Config")[0].items("Files")[0]
    assert new.fields == FILE.fields
    assert new.items("Transformer")[0] != FILE.items("Transformer")[0]


def test_instance_collection(ctx: BuildContext) -> None:  # noqa: F811
    col = bpy.data.collections.new("subfile")
    try:
        ctx.sub_files = _Provider(col)
        root = AssetMapper().build_asset(asset_with("Files", FILE), ctx)
        obj = next(o for o in root.children if o.anno.kind == kinds.FILE)
        assert obj.instance_type == "COLLECTION"
        assert obj.instance_collection is col
        assert obj.empty_display_size < 0.02
        assert tuple(obj.scale) == (1.0, 1.0, 1.0)
    finally:
        bpy.data.collections.remove(col)
