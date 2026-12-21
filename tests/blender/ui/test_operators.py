"""Poll and execute of every Anno operator in a minimal context (file operators run with ``filepath=``)."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from pathlib import Path

import bpy
import pytest
from service_fixtures import RDM_FIXTURE, Env

from anno117_tools.bridge import kinds
from anno117_tools.ui.menus.menu_collect import collect_items, context_items
from anno117_tools.ui.operators.context_helpers import active_asset, select_only


def cancelled(call: Callable[[], set[str]]) -> bool:
    """True when the operator was cancelled (bpy raises RuntimeError for operators that report an ERROR)."""
    try:
        return call() == {"CANCELLED"}
    except RuntimeError:
        return True


@pytest.fixture
def root(env: Env) -> bpy.types.Object:
    """The imported synthetic asset, selected and active."""
    assert bpy.ops.anno.import_asset(filepath=str(env.cfg_file)) == {"FINISHED"}
    asset = next(o for o in bpy.data.objects if o.anno.kind == kinds.ASSET)
    select_only(bpy.context, asset)
    return asset


def _children(root: bpy.types.Object, kind: str) -> list[bpy.types.Object]:
    return [o for o in root.children_recursive if o.anno.kind == kind]


def test_import_asset_selects_root_and_active_asset(root: bpy.types.Object) -> None:
    assert active_asset(bpy.context) == root
    assert _children(root, kinds.MODEL)


def test_import_missing_file_is_cancelled(env: Env) -> None:
    assert cancelled(lambda: bpy.ops.anno.import_asset(filepath=str(env.game / "nope.cfg")))


def test_import_rdm_into_asset_and_standalone(root: bpy.types.Object, tmp_path: Path) -> None:
    rdm = tmp_path / "extra.rdm"
    rdm.write_bytes(RDM_FIXTURE.read_bytes())
    before = len(_children(root, kinds.MODEL))
    assert bpy.ops.anno.import_rdm(filepath=str(rdm)) == {"FINISHED"}
    assert len(_children(root, kinds.MODEL)) == before + 1
    for obj in list(bpy.context.selected_objects):
        obj.select_set(False)
    bpy.context.view_layer.objects.active = None
    assert bpy.ops.anno.import_rdm(filepath=str(rdm)) == {"FINISHED"}
    assert bpy.context.active_object.anno.kind == kinds.NONE
    assert bpy.context.active_object.type == "MESH"


def test_import_rdm_rejects_missing_file(env: Env) -> None:
    assert cancelled(lambda: bpy.ops.anno.import_rdm(filepath=str(env.game / "nope.rdm")))


def test_export_polls(env: Env) -> None:
    for obj in list(bpy.context.selected_objects):
        obj.select_set(False)
    bpy.context.view_layer.objects.active = None
    assert not bpy.ops.anno.export_asset.poll()
    assert not bpy.ops.anno.validate_asset.poll()
    assert not bpy.ops.anno.export_all.poll()
    assert not bpy.ops.anno.make_model.poll()


def test_export_requires_mod_folder(root: bpy.types.Object) -> None:
    assert bpy.ops.anno.export_asset.poll()
    bpy.context.scene.anno_project.mod_root = ""
    assert not bpy.ops.anno.export_asset.poll()
    assert not bpy.ops.anno.export_all.poll()


def test_export_asset_and_validate(root: bpy.types.Object, env: Env) -> None:
    assert bpy.ops.anno.validate_asset() == {"FINISHED"}
    assert bpy.ops.anno.export_asset() == {"FINISHED"}
    assert (env.mod / "data" / "base" / "test" / "asset.cfg").is_file()


def test_export_asset_as_with_part_toggles(root: bpy.types.Object, tmp_path: Path) -> None:
    target = tmp_path / "out"
    target.mkdir()
    cfg = target / "chosen.cfg"
    result = bpy.ops.anno.export_asset_as(filepath=str(cfg), export_ifo=False, export_fc=False)
    assert result == {"FINISHED"}
    assert cfg.is_file()
    assert not cfg.with_suffix(".ifo").exists()
    assert not (target / "data").exists()
    assert not root.anno.asset.export_ifo


def test_export_all(root: bpy.types.Object, env: Env) -> None:
    assert bpy.ops.anno.export_all() == {"FINISHED"}
    assert (env.mod / "data" / "base" / "test" / "asset.cfg").is_file()


def test_new_asset_with_groups_and_all_parts_exports(env: Env, tmp_path: Path) -> None:
    assert bpy.ops.anno.new_asset(asset_name="Fresh", with_info=True, with_feedback=True) == {"FINISHED"}
    asset = bpy.context.active_object
    assert asset.anno.kind == kinds.ASSET
    assert _children(asset, kinds.INFO_GROUP) and _children(asset, kinds.FEEDBACK_GROUP)

    assert bpy.ops.anno.add_decal() == {"FINISHED"}
    assert bpy.ops.anno.add_light() == {"FINISHED"}
    assert bpy.ops.anno.add_particle() == {"FINISHED"}
    assert bpy.ops.anno.add_dummy_group() == {"FINISHED"}  # becomes the DummyRoot
    assert bpy.ops.anno.add_dummy() == {"FINISHED"}
    first_id = int(bpy.context.active_object.anno.element.fields["Id"].int_value)
    assert bpy.ops.anno.add_dummy() == {"FINISHED"}
    assert int(bpy.context.active_object.anno.element.fields["Id"].int_value) == first_id + 1
    assert bpy.context.active_object.anno.element.fields["Name"].string_value == "Dummy2"
    assert bpy.ops.anno.add_ifo_box(box_type="IFO_HitBox") == {"FINISHED"}
    assert bpy.ops.anno.add_ifo_polygon(polygon_type="IFO_QuayArea") == {"FINISHED"}

    for kind in (
        kinds.DECAL,
        kinds.LIGHT,
        kinds.PARTICLE,
        kinds.DUMMY,
        kinds.DUMMY_GROUP,
        kinds.IFO_BOX,
        kinds.IFO_POLYGON,
    ):
        assert _children(asset, kind), kind
    polygon = _children(asset, kinds.IFO_POLYGON)[0]
    assert polygon.anno.list_key == "QuayArea"
    assert len(polygon.data.vertices) == 4

    target = tmp_path / "fresh"
    target.mkdir()
    select_only(bpy.context, asset)
    assert bpy.ops.anno.export_asset_as(filepath=str(target / "Fresh.cfg")) == {"FINISHED"}
    assert (target / "Fresh.cfg").is_file()
    assert (target / "Fresh.ifo").is_file()
    assert (target / "Fresh.fc").is_file()


def test_add_sub_file_makes_placeholder(root: bpy.types.Object, env: Env) -> None:
    sub = env.game / "data" / "base" / "test" / "asset.cfg"
    before = len(_children(root, kinds.FILE))
    assert bpy.ops.anno.add_file(filepath=str(sub)) == {"FINISHED"}
    files = _children(root, kinds.FILE)
    assert len(files) == before + 1
    assert any(f.anno.element.fields["FileName"].string_value == "data/base/test/asset.cfg" for f in files)


def test_add_poll_without_asset(env: Env) -> None:
    assert not bpy.ops.anno.add_decal.poll()
    assert not bpy.ops.anno.add_ifo_box.poll()


def test_make_model_converts_selected_mesh(root: bpy.types.Object, tmp_path: Path) -> None:
    bpy.ops.mesh.primitive_cube_add(location=(1.0, 2.0, 3.0))
    cube = bpy.context.active_object
    assert bpy.ops.anno.make_model() == {"FINISHED"}
    assert cube.anno.kind == kinds.MODEL
    assert cube.parent == root
    assert cube.anno.list_key == "Models"
    assert tuple(round(v, 4) for v in cube.matrix_world.translation) == (1.0, 2.0, 3.0)
    assert bpy.ops.anno.export_asset_as(filepath=str(tmp_path / "asset.cfg")) == {"FINISHED"}
    assert any(tmp_path.rglob("*.rdm"))


def test_lod_operators(root: bpy.types.Object) -> None:
    model = next(m for m in _children(root, kinds.MODEL) if len(m.anno.model.lods))
    select_only(bpy.context, model)
    assert bpy.ops.anno.load_lods() == {"FINISHED"}
    assert bpy.ops.anno.set_active_lod(lod=0) == {"FINISHED"}
    assert cancelled(lambda: bpy.ops.anno.set_active_lod(lod=7))
    select_only(bpy.context, root)
    with contextlib.suppress(RuntimeError):  # a poll that sets a message raises when called from Python
        assert not bpy.ops.anno.load_lods.poll()


def test_add_remove_field(root: bpy.types.Object) -> None:
    light = _children(root, kinds.LIGHT)[0]
    select_only(bpy.context, light)
    data = light.anno.element
    assert bpy.ops.anno.add_field.poll()
    from anno117_tools.ui.operators.fields import absent_fields

    absent = absent_fields(data)
    assert absent
    key = absent[0].key
    assert bpy.ops.anno.add_field(field=key) == {"FINISHED"}
    assert key in data.fields
    assert bpy.ops.anno.remove_field(key=key) == {"FINISHED"}
    assert key not in data.fields
    assert cancelled(lambda: bpy.ops.anno.remove_field(key="ConfigType"))
    assert cancelled(lambda: bpy.ops.anno.remove_field(key="NoSuchField"))


def test_remove_raw_tag_renumbers_order(root: bpy.types.Object) -> None:
    select_only(bpy.context, root)
    data = root.anno.element
    data.raw.clear()
    data.raw.add().data = "a"
    data.raw.add().data = "b"
    data.order = "Mass|~0|~1"
    assert bpy.ops.anno.remove_raw_tag(index=0) == {"FINISHED"}
    assert [r.data for r in data.raw] == ["b"]
    assert data.order == "Mass|~0"
    assert cancelled(lambda: bpy.ops.anno.remove_raw_tag(index=5))


def test_select_issue(root: bpy.types.Object) -> None:
    light = _children(root, kinds.LIGHT)[0]
    items = bpy.context.scene.anno_project.issues
    item = items.add()
    item.severity = "WARNING"
    item.code = "x"
    item.message = "m"
    item.element_uid = light.anno.element.uid
    select_only(bpy.context, root)
    assert bpy.ops.anno.select_issue(index=0) == {"FINISHED"}
    assert bpy.context.active_object == light
    assert cancelled(lambda: bpy.ops.anno.select_issue(index=9))


def test_setup_game_folder(env: Env) -> None:
    assert bpy.ops.anno.setup_game_folder() == {"FINISHED"}
    assert any(env.cache.rglob("file_index.json"))


def test_menu_items_are_collected_and_sorted() -> None:
    for menu in ("ADD", "IMPORT", "EXPORT", "OBJECT_CONTEXT"):
        items = collect_items(menu)
        assert items, menu
        assert [i.order for i in items] == sorted(i.order for i in items)
        for item in items:
            operator = bpy.ops
            for part in item.operator.split("."):
                operator = getattr(operator, part)
            assert operator.idname_py() == item.operator


def test_file_handler_and_menus_registered() -> None:
    assert hasattr(bpy.types, "IO_FH_anno_files")
    assert hasattr(bpy.types, "VIEW3D_MT_anno_add")


def test_field_widget_operators(root: bpy.types.Object) -> None:
    from anno117_tools.bridge.properties.field_access import set_scalar, set_vector
    from anno117_tools.core.schema.field_spec import FieldKind

    select_only(bpy.context, root)
    fields = root.anno.element.fields
    set_scalar(fields, "TestConditions", FieldKind.INT, 0)
    assert bpy.ops.anno.toggle_condition_bit(key="TestConditions", bit=31) == {"FINISHED"}
    assert fields["TestConditions"].int_value == -(1 << 31)
    assert bpy.ops.anno.toggle_condition_bit(key="TestConditions", bit=31) == {"FINISHED"}
    assert fields["TestConditions"].int_value == 0
    set_vector(fields, "TestVector", [1.0, None, 3.0])
    assert bpy.ops.anno.toggle_vector_component(key="TestVector", index=1) == {"FINISHED"}
    assert fields["TestVector"].vector_mask == 0b111
    assert cancelled(lambda: bpy.ops.anno.toggle_vector_component(key="TestVector", index=3))
    assert cancelled(lambda: bpy.ops.anno.toggle_condition_bit(key="NoSuchField", bit=1))


def _context_ids(obj: bpy.types.Object) -> list[str]:
    select_only(bpy.context, obj)
    return [item.operator for item in context_items(bpy.context)]


def test_context_menu_entries_follow_the_active_kind(root: bpy.types.Object) -> None:
    light = _children(root, kinds.LIGHT)[0]
    assert "anno.export_asset_as" in _context_ids(root)
    assert "anno.select_asset_root" not in _context_ids(root)
    ids = _context_ids(light)
    assert "anno.select_asset_root" in ids
    assert "anno.export_asset_as" not in ids
    assert "anno.dummies_to_ground" not in ids
    assert "anno.edit_subfile" not in ids


def test_select_parent_skips_the_asset_root(root: bpy.types.Object) -> None:
    light = _children(root, kinds.LIGHT)[0]
    select_only(bpy.context, light)
    light.parent = root
    assert not bpy.ops.anno.select_parent.poll()
    model = _children(root, kinds.MODEL)[0]
    light.parent = model
    assert "anno.select_parent" in _context_ids(light)
    assert bpy.ops.anno.select_parent() == {"FINISHED"}
    assert bpy.context.active_object == model
    assert list(bpy.context.selected_objects) == [model]


def test_picking_a_lod_row_shows_it(root: bpy.types.Object) -> None:
    model = next(m for m in _children(root, kinds.MODEL) if len(m.anno.model.lods))
    lod0 = model.data
    model.anno.model.lod_index = 0
    assert model.data == lod0 and model.anno.model.active_lod == 0
    if len(model.anno.model.lods) > 1:
        model.anno.model.lod_index = 1
        assert model.anno.model.active_lod == 1 and model.data != lod0
        assert bpy.ops.anno.set_active_lod(lod=0) == {"FINISHED"}
        assert model.anno.model.lod_index == 0 and model.data == lod0


def test_export_mesh_is_in_the_file_export_menu() -> None:
    from anno117_tools.ui.menus.menu_collect import collect_items

    assert "anno.export_mesh" in [item.operator for item in collect_items("EXPORT")]


def test_import_several_assets_at_once(env: Env) -> None:
    second = env.cfg_file.with_name("second.cfg")
    second.write_bytes(env.cfg_file.read_bytes())
    files = [{"name": env.cfg_file.name}, {"name": second.name}, {"name": "nope.cfg"}]
    directory = str(env.cfg_file.parent)
    assert bpy.ops.anno.import_asset(directory=directory, files=files) == {"FINISHED"}
    roots = [o for o in bpy.data.objects if o.anno.kind == kinds.ASSET]
    assert len(roots) == 2
    assert all(o.select_get() for o in roots)
