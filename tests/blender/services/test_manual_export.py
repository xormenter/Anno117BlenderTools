"""The asset export never writes rdm files; ManualExportService writes them to a chosen path."""

from __future__ import annotations

import bpy
import pytest
from service_fixtures import CFG, RDM, Env

from anno117_tools.bridge import kinds
from anno117_tools.bridge.mapping.extract_context import ExtractContext
from anno117_tools.bridge.services.export_service import ExportService
from anno117_tools.bridge.services.export_steps import PlannedFile, texture_step
from anno117_tools.bridge.services.import_service import ImportService
from anno117_tools.bridge.services.manual_export_service import ManualExportService
from anno117_tools.core.domain.data_path import DataPath
from anno117_tools.core.errors import ExportBlockedError

NEW = "data/mymod/tri_new.rdm"


def _import_edited(env: Env) -> tuple[bpy.types.Object, bpy.types.Object]:
    root = ImportService(bpy.context).import_now(env.cfg_file)
    model = next(o for o in root.children_recursive if o.anno.kind == kinds.MODEL and o.name.startswith("tri"))
    model.data.vertices[0].co.x += 0.5
    model.data.update()
    bpy.context.view_layer.update()
    return root, model


def test_asset_export_writes_no_mesh_and_warns(env: Env) -> None:
    root, _ = _import_edited(env)
    report = ExportService(bpy.context).export_now(root)
    assert not any(p.suffix == ".rdm" for p in report.written)
    assert "export.mesh_not_written" in [i.code for i in report.issues]


def test_game_path_needs_the_override(env: Env) -> None:
    _, model = _import_edited(env)
    service = ManualExportService(bpy.context)
    with pytest.raises(ExportBlockedError, match="game file"):
        service.export_mesh(model, RDM.text)
    assert not env.mod.joinpath(*RDM.text.split("/")).exists()
    service.export_mesh(model, RDM.text, override_game=True)
    assert env.mod.joinpath(*RDM.text.split("/")).is_file()


def test_new_path_is_written_and_referenced_by_the_cfg(env: Env) -> None:
    root, model = _import_edited(env)
    original = env.game.joinpath(*RDM.text.split("/")).read_bytes()
    ManualExportService(bpy.context).export_mesh(model, NEW)
    assert env.mod.joinpath(*NEW.split("/")).read_bytes() != original
    assert not env.mod.joinpath(*RDM.text.split("/")).exists()
    report = ExportService(bpy.context).export_now(root)
    assert "export.mesh_not_written" not in [i.code for i in report.issues]
    assert NEW.encode() in env.mod.joinpath(*CFG.text.split("/")).read_bytes()


def test_texture_export_repoints_the_image(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(ctx: ExtractContext) -> list[PlannedFile]:  # the real encoder needs etcpak
        return [PlannedFile(DataPath.of("data/mymod/wall_0.dds"), b"dds")]

    monkeypatch.setattr(texture_step, "plan_textures", fake)
    image = bpy.data.images.new("wall", 4, 4)
    ManualExportService(bpy.context).export_texture(image, "data/mymod/wall_0.dds")
    assert image.anno.data_path == "data/mymod/wall.psd"
    assert (env.mod / "data" / "mymod" / "wall_0.dds").read_bytes() == b"dds"


def test_modgraphics_path_needs_no_override(env: Env) -> None:
    _, model = _import_edited(env)
    path = "data/modgraphics/tri.rdm"
    existing = env.game.joinpath(*path.split("/"))
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"old")
    ManualExportService(bpy.context).export_mesh(model, path)
    assert env.mod.joinpath(*path.split("/")).is_file()
    assert existing.read_bytes() == b"old"


def test_only_the_shown_lod_is_written(env: Env) -> None:
    lower = env.game.joinpath(*["data", "base", "test", "m_lod1.rdm"])
    lower.write_bytes(env.game.joinpath(*RDM.text.split("/")).read_bytes())
    _, model = _import_edited(env)
    lods = model.anno.model.lods
    lods[0].data_path = "data/base/test/m_lod0.rdm"
    item = lods.add()
    item.lod, item.data_path = 1, "data/base/test/m_lod1.rdm"
    service = ManualExportService(bpy.context)
    service.export_mesh(model, "data/mymod/new_lod0.rdm")
    assert [p.name for p in (env.mod / "data" / "mymod").iterdir()] == ["new_lod0.rdm"]
    assert service.lod_gaps(model) == []  # a missing level is fine
    service.export_mesh(model, "data/base/test/m_lod0.rdm", override_game=True)
    assert service.lod_gaps(model) == ["LOD 1 is still the game's mesh"]


def test_a_lod_that_is_not_shown_can_be_written(env: Env) -> None:
    lower = env.game.joinpath(*["data", "base", "test", "m_lod1.rdm"])
    lower.write_bytes(env.game.joinpath(*RDM.text.split("/")).read_bytes())
    _, model = _import_edited(env)
    lods = model.anno.model.lods
    lods[0].data_path = "data/base/test/m_lod0.rdm"
    item = lods.add()
    item.lod, item.data_path = 1, "data/base/test/m_lod1.rdm"
    shown = model.data
    ManualExportService(bpy.context).export_mesh(model, "data/mymod/new_lod1.rdm", level=1)
    assert env.mod.joinpath("data", "mymod", "new_lod1.rdm").read_bytes() == lower.read_bytes()
    assert model.data == shown and model.anno.model.active_lod == 0
    assert lods[1].data_path == "data/mymod/new_lod1.rdm" and lods[0].data_path == "data/base/test/m_lod0.rdm"
