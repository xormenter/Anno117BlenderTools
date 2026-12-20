# core/incidents

Where the game puts incident effects (fire, riot, disease, ...) on a model. No bpy.

- `dummy_info.py` `DummyInfo`: an ifo `<Dummy>` reduced to name, position, rotation, extents (Anno space).
- `spawn.py` `Spawn`: one planned effect: item index, cfg path, the dummy it sits on (or `None` for a fallback grid cell), position, scale.
- `placement.py` `plan_spawns`: emulates `IncidentEffectConfiguration` for an `IncidentEffect` and a model's dummies, seeded and repeatable. Matching by name prefix, `Direction Horizontal` (`core/domain/dummy_categories.py`), `MinDummyHeight`, amount scaling and the fallback grid are best guesses from the data (see the research notes), kept as named constants.
