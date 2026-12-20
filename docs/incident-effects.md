# Incident effects (fire, riot, disease)

## How the game places them

A model's `.ifo` holds `<Dummy>` boxes named `<Prefix>_<n>`. Assets with an `IncidentEffectConfiguration` in
`assets.xml` (template `IncidentInfection`, e.g. *Infection Fire* 23870, and `StandaloneIncidentEffectConfiguration`)
list `EffectsToSpawn` items: cfgs, `Amount` Min/Max, and `DummyData` that selects dummies by the prefix
(`FireDummy`, `RiotDummy`, `DiseaseDummy`).

| Field | Meaning |
|---|---|
| `DummyData/Direction` `Horizontal` | Only dummies whose emit axis (local Anno X) lies level: wall/window dummies. `General`: any dummy. Unset: only upright dummies (roof flames, ground rubble). |
| `DummyData/MinDummyHeight` | Only dummies at least this high (Position Y). |
| `DummyData/ScaleWithDummySize` | Effect scaled by the dummy's extents. |
| `Amount/ScaleWithObjectSize` | Bigger building means a count closer to `Max`. |
| `PickRandomCFG` | One random cfg per spawn (a cfg listed twice counts twice). |
| `SpawnBehaviour` `FALLBACK_ONLY` / `DUMMY_AND_FALLBACK` | Grid of `FallbackData/SpawnBlockSize` cells over the footprint instead of / as well as dummies. |

So fire and window fire use the same `FireDummy`s; window fire only takes the tipped ones. The disease's boarded-up
windows use `RiotDummy`s.

The emit axis was measured on vanilla dummies: local X is either straight up (roof/ground dummies) or level and
pointing away from the wall (window dummies). The tilt limit (45 degrees) and the amount/size scaling are best guesses, kept as constants in
`core/domain/dummy_categories.py` and `core/incidents/placement.py`.

## In Blender

- **Add > Anno > Incident Dummy** adds a numbered dummy at the 3D cursor; pick Fire/Riot upright or window, or
  Disease, in the Adjust Last Operation panel.
- The overlay draws each incident dummy's emit direction in its category colour: long arrow = window dummy.
- **Asset > Incidents** shows the dummy counts, lets you choose an effect (vanilla and the project's mod), a seed and
  size, and lists per spawn item how many dummies of this model it can use (red: it would spawn nothing).
  The header checkbox shows the preview: linked cfg instances (spheres until the library has them) that follow their
  dummies. The preview is never exported. After adding or renaming dummies press Refresh.
- **Rebuild Catalog Caches** (trash button next to Reload Catalogs) re-reads `assets.xml` and the other catalogs.
