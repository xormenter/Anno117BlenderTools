"""LibraryLinker: linking, caching, queued builds, placeholder re-pointing; ImportService ensure-lib phase."""

from __future__ import annotations

import shutil
from dataclasses import replace

import bpy
import pytest
from asset_fixtures import make_asset
from library_fixtures import FOLDER, LEAF, MID, LibEnv
from part_helpers import item

from anno117_tools.bridge import kinds
from anno117_tools.bridge.library.cache_blend_writer import write_cache_blend
from anno117_tools.bridge.library.cache_sub_file_provider import CacheSubFileProvider
from anno117_tools.bridge.library.library_build_service import LibraryBuildService
from anno117_tools.bridge.library.library_linker import (
    LibraryLinker,
    cache_blend_path,
    file_data_path,
    show_placeholder,
)
from anno117_tools.bridge.services.import_service import ImportService
from anno117_tools.core.codecs.asset_reader import asset_files
from anno117_tools.core.domain.data_path import DataPath
from anno117_tools.core.domain.element import ChildList, Element, FieldValue, RawFragment
from anno117_tools.core.infra.text_escape import escape_text
from anno117_tools.core.schema.schema_registry import SchemaRegistry

TEN = DataPath.of(f"{FOLDER}/ten.cfg")


def file_object(path: DataPath) -> bpy.types.Object:
    """A FILE object (placeholder) whose element has the given FileName."""
    obj = bpy.data.objects.new("file", None)
    obj.anno.kind = kinds.FILE
    field = obj.anno.element.fields.add()
    field.name = "FileName"
    field.string_value = escape_text(path.text)
    show_placeholder(obj)
    return obj


def _build_leaf(lib_env: LibEnv) -> None:
    write_cache_blend(LEAF, lib_env.fs, cache_blend_path(lib_env.cache_root, LEAF), lib_env.settings, previews=False)


def _anno_libraries() -> list[bpy.types.Library]:
    return [lib for lib in bpy.data.libraries if lib.filepath.replace("\\", "/").endswith(".cfg.blend")]


def test_links_once_and_caches_per_path(lib_env: LibEnv) -> None:
    _build_leaf(lib_env)
    linker = LibraryLinker(lib_env.settings, None, None, cache_root=lib_env.cache_root)
    first = linker.instance_collection(LEAF)
    assert first is not None and first.library is not None
    assert linker.instance_collection(LEAF) is first
    assert len(_anno_libraries()) == 1
    assert all(o.library is not None for o in first.all_objects)  # linked content is read-only


def test_unbuilt_known_entry_is_queued_and_placeholders_are_repointed(lib_env: LibEnv) -> None:
    service = LibraryBuildService(
        lib_env.settings, lib_env.index, cache_root=lib_env.cache_root, previews=False, register_library=False
    )
    linker = LibraryLinker(lib_env.settings, lib_env.index, service)
    placeholders = [file_object(LEAF) for _ in range(3)]
    assert linker.instance_collection(LEAF) is None
    assert linker.queued == (LEAF,)
    assert linker.start_queued_builds(bpy.context)  # background mode: the job runs to its end
    assert cache_blend_path(lib_env.cache_root, LEAF).is_file()
    assert all(o.instance_type == "COLLECTION" and o.instance_collection is not None for o in placeholders)
    assert len({o.instance_collection for o in placeholders}) == 1
    assert all(o.empty_display_size < 0.02 for o in placeholders)


def test_unknown_cfg_gives_none_and_queues_nothing(lib_env: LibEnv) -> None:
    service = LibraryBuildService(lib_env.settings, lib_env.index, cache_root=lib_env.cache_root, previews=False)
    linker = LibraryLinker(lib_env.settings, lib_env.index, service)
    assert linker.instance_collection(DataPath.of(f"{FOLDER}/nothing.cfg")) is None
    assert linker.queued == ()
    assert not linker.start_queued_builds(bpy.context)


def test_cache_sub_file_provider_adapter_never_builds(lib_env: LibEnv) -> None:
    provider = CacheSubFileProvider(lib_env.cache_root)
    assert provider.instance_collection(LEAF) is None
    _build_leaf(lib_env)
    assert provider.instance_collection(LEAF) is not None


def test_file_data_path_reads_the_element() -> None:
    assert file_data_path(file_object(MID)) == MID
    assert file_data_path(bpy.data.objects.new("x", None)) is None


def _ten_files_asset() -> dict[DataPath, bytes]:
    asset = make_asset()
    main = asset.graphics.root.items("Config")[0]
    files = tuple(
        item("FILE", f"f{i}", (FieldValue("Name", f"sub{i}"), FieldValue("FileName", LEAF.text))) for i in range(10)
    )
    main = replace(main, lists=(*main.lists, ChildList("Files", files)), order=(*main.order, "Files"))
    cfg = asset.graphics.root.with_items("Config", (main,))
    ifo = Element(spec="IFO_FILE", uid="ifo", raw=(RawFragment(b"<A>1</A>"),), order=("~0",))
    asset = replace(
        asset, data_path=TEN, graphics=replace(asset.graphics, root=cfg), info=replace(asset.info, root=ifo)
    )
    return asset_files(asset, SchemaRegistry.load_default())


def test_import_of_ten_file_instances_links_one_library(lib_env: LibEnv, monkeypatch: pytest.MonkeyPatch) -> None:
    for path, data in _ten_files_asset().items():
        lib_env.game.joinpath(*path.text.split("/")).write_bytes(data)
    monkeypatch.setenv("ANNO117_GAME_DIR", str(lib_env.game))
    monkeypatch.setenv("ANNO117_CACHE_DIR", str(lib_env.settings.cache_dir))
    monkeypatch.setenv("ANNO117_WORKERS", "1")
    root = ImportService(bpy.context).import_now(TEN)
    files = [o for o in root.children_recursive if o.anno.kind == kinds.FILE]
    assert len(files) == 10
    collections = {o.instance_collection for o in files}
    assert len(collections) == 1 and None not in collections
    (linked,) = collections
    assert linked is not None and linked.library is not None
    assert len(_anno_libraries()) == 1
    assert all(o.instance_type == "COLLECTION" for o in files)
    assert all(o.library is not None for o in linked.all_objects)  # instance content cannot be edited
    shutil.rmtree(lib_env.settings.cache_dir, ignore_errors=True)
