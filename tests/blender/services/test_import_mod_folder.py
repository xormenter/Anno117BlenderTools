"""Importing from a mod folder that is not configured: it is inferred, and its sub-files are never cached."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import bpy
import pytest
from service_fixtures import CFG, RDM, Env, synthetic_asset

from anno117_tools.bridge import kinds
from anno117_tools.bridge.services.import_service import ImportService
from anno117_tools.bridge.services.project_service import ProjectService
from anno117_tools.core.codecs.asset_reader import asset_files
from anno117_tools.core.schema.schema_registry import SchemaRegistry
from anno117_tools.core.vfs.path_resolver import infer_mod_root

SUB = "data/base/test/sub.cfg"


@pytest.fixture(autouse=True)
def _forget_sources() -> Iterator[None]:
    """The scene outlives a test."""
    yield
    bpy.context.scene.anno_project.source_roots = ""


def _make_mod(env: Env) -> Path:
    """A mod with the asset, a sub-file and a model that the game folder does not have."""
    mod = env.game.parent / "mymod"
    folder = mod / "data" / "base" / "test"
    folder.mkdir(parents=True)
    (mod / "modinfo.json").write_text("{}", encoding="utf-8")
    for suffix in (".cfg", ".ifo", ".fc"):
        shutil.move(env.cfg_file.with_suffix(suffix), folder / f"asset{suffix}")
    shutil.move(env.game.joinpath(*RDM.text.split("/")), folder / "tri.rdm")
    sub = replace(synthetic_asset(), data_path=type(CFG).of(SUB))  # has the model; its own FILE part is a cycle
    for path, data in asset_files(sub, SchemaRegistry.load_default()).items():
        mod.joinpath(*path.text.split("/")).write_bytes(data)
    return mod


def _file_object() -> bpy.types.Object:
    return next(o for o in bpy.context.scene.objects if o.anno.kind == kinds.FILE)


def test_infer_mod_root(tmp_path: Path) -> None:
    file = tmp_path / "mod" / "data" / "x" / "a.cfg"
    file.parent.mkdir(parents=True)
    assert infer_mod_root(file) == (tmp_path / "mod").resolve()
    (tmp_path / "modinfo.json").write_text("{}", encoding="utf-8")
    assert infer_mod_root(file) == tmp_path.resolve()


def test_import_infers_the_mod_and_builds_its_sub_files_locally(env: Env) -> None:
    mod = _make_mod(env)
    bpy.context.scene.anno_project.mod_root = ""
    ImportService(bpy.context).import_now(mod.joinpath(*CFG.text.split("/")))

    project = ProjectService(bpy.context)
    assert project.mod_root is None  # only the user sets it
    assert project.mod_roots == [mod.resolve()]
    collection = _file_object().instance_collection
    assert collection is not None and collection.library is None
    assert any(o.type == "MESH" for o in collection.all_objects)
    assert collection.name not in bpy.context.scene.collection.children
    assert not list(env.cache.rglob("*.blend"))


def test_setting_the_mod_folder_keeps_the_old_one_readable(env: Env) -> None:
    mod = _make_mod(env)
    assert bpy.ops.anno.set_mod_folder(folder=str(mod)) == {"FINISHED"}
    project = ProjectService(bpy.context)
    assert project.mod_root == mod
    assert env.mod in project.mod_roots


def test_another_mod_folder_is_kept_and_the_source_remembered(env: Env) -> None:
    mod = _make_mod(env)
    ImportService(bpy.context).import_now(mod.joinpath(*CFG.text.split("/")))

    project = ProjectService(bpy.context)
    assert project.mod_root == env.mod
    assert project.mod_roots == [env.mod, mod.resolve()]
    assert project.file_system().exists(type(CFG).of(SUB))
    assert _file_object().instance_collection is not None
