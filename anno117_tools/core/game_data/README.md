# core/game_data

Lazily built lookups from the unpacked game folder (`data/`), used by the UI and validation. No bpy.

- `asset_index.py` `AssetIndex`: GUID to `AssetRecord` (name, template, base asset, variations, turn speeds) with base-chain `resolve` and mod overlay, streamed from `data/base/config/export/assets.xml`. `load_or_build` caches it as JSON, keyed by a BLAKE2b digest (`content_hash.py` `file_digest`) with size and mtime as fast path.
- `condition_catalog.py` `ConditionCatalog`: names of the 32 render-condition bits from `data/script/types/generated/datasets/render_condition.lua`. Built-in table when the file is missing. Unknown bits are shown as `bit N`.
- `sequence_catalog.py` `SequenceCatalog`, `SequenceId`: feedback sequence ids `[action u8][info u16][variant u8]` and their names from `data/base/config/game/datasets.xml`, by XML data id (not Lua index). `SequenceId.value` is the signed int32 as stored in files.

Inputs are the game folder or file paths. Caches are written to a path the caller provides. Nothing is kept in module state.
- `incident_catalog.py` `IncidentCatalog`: every asset with an `IncidentEffectConfiguration` (incidents and standalone effect configurations) as `IncidentEffect` (`incident_effect.py`) with `EffectSpawn` items (`effect_spawn.py`). `load_or_build` caches it like `AssetIndex` (`force` rebuilds); `with_mod` applies a mod's `assets*.xml` (new assets, add/replace/remove on the configuration or its `EffectsToSpawn`; anything else on these paths lands in `skipped`).
