# File formats: cfg, ifo, fc

> **Caveat:** everything on this page was deduced from the unpacked game files and from reading shader sources, not from official documentation. It may be incomplete or wrong. Verify against the game data (or in game) before relying on it, and correct this page when you find a mistake.

Findings measured on the unpacked vanilla Anno 117 data. Counts are from samples of about 2,000 files per type and only give the order of magnitude.

## Game folder and paths
- The **game folder** is the folder above `data/`: it holds the unpacked, unmodified `data/` and `shared/` folders. The add-on never reads `.rda` archives. Unpack once with existing tools.
- Paths in cfgs start with `data/` (for example `data/base/graphics/...`). Both `/` and `\` occur; `DataPath` normalises them (forward slash, case-insensitive). It is the only type for game paths in `core`.
- The file index of the game folder is built once and cached, keyed by folder mtimes.
- Reads resolve through a layered file system: `[mod folder] -> [game folder]`, so mod files override vanilla. Export writes into the mod folder.
- `shared/`: many cfgs also exist as baked copies under `shared/<path without data/>`. The game reads the `shared/` copy instead of the `data/` one when it exists; paths are used as written and export goes to the user's mod folder.
- `.bfg` files (baked data next to almost every cfg) are binary and **not required**: the add-on neither reads nor writes them.
- ModOps patches (`.cfg.xml`) are not used: the add-on always writes whole files.

## The files are not XML
Roughly 86% of sampled vanilla cfgs are not well-formed XML. **Never use an XML parser** (`ElementTree`, `lxml`...) for cfg/ifo/fc: it would silently lose data. One tag-tree reader/writer in `core/tagtree/` (derived from anno-toolbox's `isd2070` parser) handles all of it. Its tag pattern is `<(/?)([A-Za-z0-9_ .;\[\]]*)(/?)>`.

| Quirk | Example | Where |
|---|---|---|
| Material section headings: tag names with a space and brackets, text repeats the name | `<Common [ModelCommon]>Common [ModelCommon]</Common [ModelCommon]>` | almost every cfg with materials |
| Semicolon in tag names | `<DistanceScaleStartDistance;>10</DistanceScaleStartDistance;>` | about 7% of cfgs |
| Generic close tag | `<Name>BoundingBox</>` | some ifo |
| Self-closing tags | `<Foo/>` | some ifo |
| Control characters and raw bytes in values | `<PresetName>\x01\x08\x01` | about 2% of cfgs |
| Escaped text | `<Name>&lt;Default Material&gt;</Name>` | some cfgs; kept as written |
| No single root, CRLF line endings | files start with `<Config>` or `<DummyRoot>` | all |

Consequences:
- **Tag names are opaque strings.** `DistanceScaleStartDistance;` differs from `DistanceScaleStartDistance` and is written back with the `;`. The schema stores the exact on-disk name.
- **Material headings are elements.** `Common [ModelCommon]` marks the start of a section: the parameters up to the next heading belong to that section of the `.fxm` material description (`ModelCommon`). The same section name appears with different descriptions (`Common [ModelCommon]` and `Common [PhysicallyBasedSubstance]`), so a heading is identified by both parts. Headings are kept in the material's ordered parameter list so export puts them back in place. Descriptions seen: `ModelCommon`, `PhysicallyBasedSubstance`, `ModelPlant`, `ModelDecal`, `ModelVAT2`, `Cloth`, `ModelWater`, `CutOut`, `Flipbook`, `LowPoly`, `TerrainDecal`, `VolumeCutout`, `ModelSkin`, `ModelHair`; each resolves to an `.fxm` in `data/shaders/materials/`.
- **ifo `</>`** closes whatever tag is open; an XML parser leaves everything "open" until the end of the file (this is the cause of the long "not closed" warning lists in naive scans).
- Every quirk gets a unit test with a self-written fixture (never copied game data).

## `.fc` and `.cf7`
All `.fc` files are plain text in the same tag-tree format (root `<DummyRoot>`, CRLF) and use the same reader/writer. No FileDB is needed. A few `.cf7` files exist next to `.fc` files with slightly different content; they look like older versions or tool output, and the add-on does not use them.

## Round trip and formatting
- **cfg and fc:** all vanilla files use one style (no indentation, nested open tags on one line such as `<Models><Config>`, CRLF). The writer uses exactly that, so an unedited import then export gives the same bytes.
- **ifo:** vanilla ifo files come from different tools (indented, `</>`, `<Foo/>`); the game ignores whitespace. The writer uses one clean indented style, so ifo is compared by content ignoring whitespace. Legacy flat-style ifo files round trip as EQUIVALENT, not byte-identical.
- **Reading hand-edited files:** layout never matters. The reader gives every cfg, fc and ifo tree the style above before decoding (indentation, line ends, spaces around values, `<Foo/>`, `</>`) and drops `<!-- -->` comments, so an export writes the clean style and the comments are gone.
- **Field order:** inside an element every config type except MATERIAL always uses the same field order, so the schema order reproduces vanilla. Material parameter order varies, so each material keeps its own ordered list. The stored per-element `order` (see [architecture](architecture.md)) makes this independent of schema completeness.
- **Numbers:** each number keeps its original text (`0.500000` vs `0.5`) while its value is unchanged and is written in the game's usual format once changed.
- Unknown content (unknown tags, unknown ConfigTypes, unexpected shapes) is kept as raw bytes on the element it belongs to and travels with it when copied, which is what makes kitbashing between assets lossless.

## Transforms in cfgs
`ORIENTATION_TRANSFORM` holds `Position.x/y/z`, `Rotation.x/y/z/w` (a unit quaternion stored x, y, z, w; both q and -q occur), `Scale` (uniform), `NonUniformScale.x/y/z` and `Conditions`. Nested transforms compose outermost first; the effective scale is `Scale x NonUniformScale`. A transformer with `Conditions != 0` is a state pose and is not part of the base placement. `ANIMATION_TRANSFORM.Rotation.x/y/z` is a sway in degrees (Euler). Coordinate conversion to Blender is described in [Meshes and coordinates](meshes-and-coordinates.md).

## LODs in the cfg
- The cfg names only `_lod0.rdm`. LOD1 to LOD4 are found by the naming convention `<base>_lodN.rdm` (N up to 4); an rdm without `_lod` is a single-level mesh.
- `MaterialLODInfos` always has 5 `<i>` entries (LOD0 to LOD4); each entry's `<Indices>` maps the rdm material index to the cfg `Materials` index for that level. Unused levels have empty `<Indices>`. Write 5 entries on export.
- There is no LOD distance in the cfg; distances are global per quality level in the engine settings.

## Further reading
- [Animations and sequences](animations-and-sequences.md), [Condition state](condition-state.md), [Feedback data](feedback-format.md), [Particles](particles.md), [Meshes and coordinates](meshes-and-coordinates.md), [Materials and textures](materials-and-textures.md), [Known issues](known-issues.md).
