from __future__ import annotations

import os
from pathlib import Path

import pytest

from anno117_tools.core.game_data.incident_catalog import IncidentCatalog

FIRE_ASSET = """
<Asset><Template>IncidentInfection</Template><Values>
<Standard><GUID>23870</GUID><Name>Infection Fire</Name></Standard>
<IncidentEffectConfiguration><EffectsToSpawn>
<Item><CFGs><Item><Path>fire_a.cfg</Path></Item><Item><Path>fire_b.cfg</Path></Item></CFGs>
<PickRandomCFG>1</PickRandomCFG>
<Amount><Min>2</Min><Max>8</Max><ScaleWithObjectSize>1</ScaleWithObjectSize></Amount>
<DummyData><Name>FireDummy</Name><ScaleWithDummySize>1</ScaleWithDummySize></DummyData></Item>
<Item><CFGs><Item><Path>window.cfg</Path></Item></CFGs>
<Amount><Min>1</Min><Max>3</Max></Amount>
<DummyData><Direction>Horizontal</Direction><Name>FireDummy</Name><MinDummyHeight>0.6</MinDummyHeight></DummyData></Item>
<Item><CFGs><Item><Path>crowd.cfg</Path></Item></CFGs><SpawnBehaviour>FALLBACK_ONLY</SpawnBehaviour>
<FallbackData><SpawnBlockSize>3</SpawnBlockSize><EffectScale>0.3</EffectScale></FallbackData></Item>
</EffectsToSpawn></IncidentEffectConfiguration></Values></Asset>
"""
OTHER_ASSET = "<Asset><Template>Residence</Template><Values><Standard><GUID>5</GUID></Standard></Values></Asset>"


def _assets(tmp_path: Path) -> Path:
    path = tmp_path / "assets.xml"
    path.write_text(
        f"<AssetList><Groups><Group><Assets>{FIRE_ASSET}{OTHER_ASSET}</Assets></Group></Groups></AssetList>"
    )
    return path


def test_build_reads_items(tmp_path: Path) -> None:
    catalog = IncidentCatalog.build(_assets(tmp_path))
    assert len(catalog) == 1
    fire = catalog.get(23870)
    assert fire is not None and fire.label == "Infection Fire (23870)"
    first, window, crowd = fire.items
    assert first.cfgs == ("fire_a.cfg", "fire_b.cfg") and first.pick_random and first.scale_with_dummy_size
    assert (first.amount_min, first.amount_max, first.scale_with_object_size) == (2, 8, True)
    assert (window.direction, window.min_dummy_height, window.dummy_name) == ("Horizontal", 0.6, "FireDummy")
    assert (crowd.spawn_behaviour, crowd.fallback_block_size, crowd.fallback_scale) == ("FALLBACK_ONLY", 3, 0.3)
    assert crowd.has_fallback and not first.has_fallback


def test_cache_round_trip_and_force(tmp_path: Path) -> None:
    xml = _assets(tmp_path)
    cache = tmp_path / "cache" / "incidents.json"
    built = IncidentCatalog.load_or_build(xml, cache)
    assert cache.is_file()
    loaded = IncidentCatalog.load_or_build(xml, cache)
    assert loaded.effects() == built.effects()
    cache.write_text('{"version": 1, "stamp": [0, 0], "digest": "x", "effects": []}')
    assert len(IncidentCatalog.load_or_build(xml, cache)) == 1  # stale stamp and digest: rebuilt
    assert len(IncidentCatalog.load_or_build(xml, cache, force=True)) == 1


def test_mod_adds_and_patches(tmp_path: Path) -> None:
    vanilla = IncidentCatalog.build(_assets(tmp_path))
    mod = tmp_path / "mod"
    (mod / "data" / "base" / "config" / "export").mkdir(parents=True)
    new_asset = FIRE_ASSET.replace("23870", "900001").replace("Infection Fire", "My Fire")
    amount_path = "/Values/IncidentEffectConfiguration/EffectsToSpawn/Item[1]/Amount"
    (mod / "data" / "base" / "config" / "export" / "assets.xml").write_text(
        f"""<ModOps>
<ModOp Type="add" Path="/Groups/Group/Assets">{new_asset}</ModOp>
<ModOp Type="add" GUID="23870" Path="/Values/IncidentEffectConfiguration/EffectsToSpawn">
<Item><CFGs><Item><Path>extra.cfg</Path></Item></CFGs><DummyData><Name>FireDummy</Name></DummyData></Item></ModOp>
<ModOp Type="merge" GUID="23870" Path="{amount_path}"><Max>4</Max></ModOp>
<ModOp Type="replace" GUID="5" Path="/Values/Standard/Name"><Name>x</Name></ModOp>
</ModOps>"""
    )
    modded = vanilla.with_mod(mod)
    assert modded.get(900001) is not None and modded.get(900001).name == "My Fire"
    fire = modded.get(23870)
    assert fire is not None and fire.items[-1].cfgs == ("extra.cfg",) and len(fire.items) == 4
    assert len(modded.skipped) == 1 and "Item[1]/Amount" in modded.skipped[0]
    assert len(vanilla.get(23870).items) == 3  # the vanilla catalog is unchanged


@pytest.mark.corpus
def test_vanilla_fire_has_window_item() -> None:
    xml = Path(os.environ["ANNO117_GAME_DIR"]) / "data" / "base" / "config" / "export" / "assets.xml"
    catalog = IncidentCatalog.build(xml)
    fire = catalog.get(23870)
    assert fire is not None and fire.name == "Infection Fire"
    assert [i.direction for i in fire.items] == ["", "", "Horizontal"]
    assert len(catalog) >= 30
