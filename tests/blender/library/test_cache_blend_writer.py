"""write_cache_blend: one asset collection per cfg, graphics only, sub-files linked from other cache blends."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import bpy
import pytest
from library_fixtures import LEAF, MID, SOLO, LibEnv

from anno117_tools.bridge import kinds
from anno117_tools.bridge.library.cache_blend_writer import tags_for, write_cache_blend
from anno117_tools.bridge.library.cache_sub_file_provider import CacheSubFileProvider, cache_blend_path
from anno117_tools.core.domain.data_path import DataPath
from anno117_tools.core.errors import AnnoError
from anno117_tools.core.library.catalogs import catalog_id_for


def _counts() -> tuple[int, int, int]:
    return len(bpy.data.objects), len(bpy.data.collections), len(bpy.data.meshes)


def _listing(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def _load(blend: Path) -> bpy.types.Collection:
    with bpy.data.libraries.load(str(blend), link=True, assets_only=True) as (src, dst):
        assert list(src.collections) == [f"ANNO_{blend.name.split('.')[0]}"]
        dst.collections = list(src.collections)
    return dst.collections[0]


def test_tags_follow_the_folders_below_graphics() -> None:
    assert tags_for(DataPath.of("data/base/graphics/buildings/res/x.cfg")) == ("buildings", "res")


def test_writes_an_asset_collection_graphics_only(lib_env: LibEnv) -> None:
    before = _counts()
    game_before = _listing(lib_env.game)
    out = cache_blend_path(lib_env.cache_root, LEAF)
    result = write_cache_blend(LEAF, lib_env.fs, out, lib_env.settings, previews=True)

    assert out.is_file() and out.name == "leaf.cfg.blend"
    assert result.blend_path == out and result.tags == ("props",) and result.seconds > 0
    assert result.preview_path is not None and result.preview_path.is_file()
    assert _counts() == before  # the session is left as it was
    assert _listing(lib_env.game) == game_before  # nothing written into the game folder
    assert not list(out.parent.glob("*.tmp*"))

    collection = _load(out)
    assert collection.asset_data is not None
    assert collection.asset_data.catalog_id == catalog_id_for("base/graphics/props")
    assert [t.name for t in collection.asset_data.tags] == ["props"]
    assert collection.preview is not None and any(collection.preview.image_pixels_float)
    found = {o.anno.kind for o in collection.all_objects}
    assert kinds.MODEL in found and kinds.ASSET in found
    assert kinds.INFO_GROUP not in found and kinds.FEEDBACK_GROUP not in found  # the cfg has an ifo and an fc
    assert not any(image.packed_file for image in bpy.data.images)


def test_without_previews_no_render_happens(lib_env: LibEnv) -> None:
    out = cache_blend_path(lib_env.cache_root, SOLO)
    result = write_cache_blend(SOLO, lib_env.fs, out, lib_env.settings, previews=False)
    assert result.preview_path is None and not out.with_suffix(".png").exists()
    assert out.is_file()


def test_sub_file_becomes_an_instance_of_its_cache_entry(lib_env: LibEnv) -> None:
    provider = CacheSubFileProvider(lib_env.cache_root)
    leaf = cache_blend_path(lib_env.cache_root, LEAF)
    mid = cache_blend_path(lib_env.cache_root, MID)
    write_cache_blend(LEAF, lib_env.fs, leaf, lib_env.settings, previews=False)
    result = write_cache_blend(MID, lib_env.fs, mid, lib_env.settings, previews=False, sub_files=provider)
    assert result.issues == ()

    collection = _load(mid)
    files = [o for o in collection.all_objects if o.anno.kind == kinds.FILE]
    assert len(files) == 1
    target = files[0].instance_collection
    assert target is not None and target.name == "ANNO_leaf"
    assert Path(bpy.path.abspath(target.library.filepath)).resolve() == leaf.resolve()


def test_missing_sub_file_stays_a_placeholder_with_an_issue(lib_env: LibEnv) -> None:
    provider = CacheSubFileProvider(lib_env.cache_root)  # leaf is not built
    mid = cache_blend_path(lib_env.cache_root, MID)
    result = write_cache_blend(MID, lib_env.fs, mid, lib_env.settings, previews=False, sub_files=provider)
    assert [i.code for i in result.issues] == ["library.subfile_missing"]
    collection = _load(mid)
    files = [o for o in collection.all_objects if o.anno.kind == kinds.FILE]
    assert files and files[0].instance_collection is None


def test_failing_sub_file_provider_is_isolated(lib_env: LibEnv) -> None:
    class Broken:
        def instance_collection(self, data_path: DataPath) -> bpy.types.Collection | None:
            raise RuntimeError("boom")

    mid = cache_blend_path(lib_env.cache_root, MID)
    result = write_cache_blend(MID, lib_env.fs, mid, lib_env.settings, previews=False, sub_files=Broken())
    assert {i.code for i in result.issues} == {"library.subfile_failed", "library.subfile_missing"}
    assert mid.is_file()


def test_unreadable_cfg_raises_and_leaves_nothing_behind(lib_env: LibEnv) -> None:
    before = _counts()
    missing = DataPath.of("data/base/graphics/props/nope.cfg")
    out = cache_blend_path(lib_env.cache_root, missing)
    with pytest.raises(AnnoError):
        write_cache_blend(missing, lib_env.fs, out, lib_env.settings)
    assert not out.exists() and _counts() == before


def test_cache_blend_holds_no_preview_state(lib_env: LibEnv) -> None:
    """No Actions, no NLA preview tracks, no sequence state in a cache blend."""
    stale = bpy.data.actions.new("anno:stale_clip")
    out = cache_blend_path(lib_env.cache_root, LEAF)
    write_cache_blend(LEAF, lib_env.fs, out, lib_env.settings, previews=False)
    with bpy.data.libraries.load(str(out), link=True) as (src, _dst):
        assert list(src.actions) == []
    collection = _load(out)
    assert not any(o.animation_data for o in collection.all_objects)
    roots = [o for o in collection.all_objects if o.anno.kind == kinds.ASSET]
    assert roots and all(r.anno.asset.sequence_conditions == 0 and not r.anno.asset.active_sequence_uid for r in roots)
    bpy.data.actions.remove(stale)


def test_strip_preview_state_clears_a_previewed_asset() -> None:
    from anno117_tools.bridge.library.cache_blend_writer import _strip_preview_state

    collection = bpy.data.collections.new("previewed")
    root = bpy.data.objects.new("root", None)
    collection.objects.link(root)
    root.anno.kind = kinds.ASSET
    root.anno.asset.active_sequence_uid = "s1"
    root.anno.asset.sequence_conditions = 32
    root.animation_data_create().nla_tracks.new().name = "anno_preview"
    root.delta_rotation_euler = (0.1, 0.0, 0.0)
    _strip_preview_state(collection)
    assert root.animation_data is None and root.anno.asset.sequence_conditions == 0
    assert not root.anno.asset.active_sequence_uid and tuple(root.delta_rotation_euler) == (0.0, 0.0, 0.0)
    bpy.data.objects.remove(root)
    bpy.data.collections.remove(collection)


def test_cache_blend_shows_no_helper_empties(lib_env: LibEnv) -> None:
    out = cache_blend_path(lib_env.cache_root, LEAF)
    write_cache_blend(LEAF, lib_env.fs, out, lib_env.settings, previews=False)
    collection = _load(out)
    empties = [o for o in collection.all_objects if o.type == "EMPTY" and o.instance_type != "COLLECTION"]
    assert empties and all(o.hide_viewport for o in empties if o.anno.kind != kinds.FILE)
    assert not any(o.hide_viewport for o in collection.all_objects if o.type == "MESH")


def test_workbench_preview_engine(lib_env: LibEnv) -> None:
    settings = replace(lib_env.settings, preview_engine="WORKBENCH")
    result = write_cache_blend(SOLO, lib_env.fs, cache_blend_path(lib_env.cache_root, SOLO), settings, previews=True)
    assert result.preview_path is not None and result.preview_path.is_file()
