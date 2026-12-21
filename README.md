# Anno 117 Blender Tools

A Blender 5.3 extension for importing, editing and exporting **Anno 117 – Pax Romana** assets: `.cfg` / `.ifo` / `.fc` data, `.rdm` models, `.rdp` particle effects, materials and textures.

Import an asset's cfg and you get the model, its materials and textures, and the ifo/fc data as ordinary Blender objects. Edit them, validate, and export back into a mod folder. **Nothing is lost on the way:** anything the add-on does not understand is kept as raw data and written back unchanged, and unedited meshes are written back byte for byte.

## About this add-on

There is also an older Blender add-on for Anno 117 by the anno-mods team: [anno-mods/Blender-Anno-117](https://github.com/anno-mods/Blender-Anno-117). That one was hand-coded a few years ago. This add-on was vibe-coded with Claude from scratch.

Its workflows are not properly tested yet, so expect rough edges and report what you find. What it does well is display how assets look in game, accurately, and it crashes on far fewer assets than the old add-on.

## Features

- **Import** a whole asset from its `.cfg` (File > Import or drag and drop), or a single `.rdm` mesh or `.rdp` particle effect. Broken sub-files become placeholders and are listed in the validation panel; the rest of the import carries on.
- **Heat effects** (heat haze particles) bend the picture behind them. **This requires EEVEE raytracing**: select the effect and click **Distort (Raytracing)** in the sidebar (N) > Anno > Element > Particle, which sets raytracing up for the scene. Without it they show only as a faint shimmer; Cycles always distorts.
- **Edit** in the *Anno* sidebar tabs (*Anno*, *Anno Animation*, *Anno Library*):
  - configs, elements and sub-files of the cfg; materials with Anno material settings
  - dummies, dummy groups, decals, lights, info boxes and info polygons, with viewport handles
  - animations and sequences, including clip playback
  - feedback (`.fc`) sequences, steps and lanes, with a live feedback preview
  - condition states: toggle bits and see which parts each state shows
- **Helpers:** generate bounding boxes and build blockers, place dummies on the ground, make instances real, start a new asset from scratch.
- **Validate** before export: errors block that asset's export, warnings do not. Many issues offer a one-click *Fix Issue*.
- **Export** one asset, all assets, or just a mesh or texture into your mod folder.
- **Library:** browse the game's assets inside Blender (built once from your game folder).

## Requirements

- Blender 5.3 or newer
- Anno 117 game files, **unpacked** (a folder containing `data/` and `shared/`). The add-on only reads this folder.

## Install

1. Download `anno117_tools-<version>.zip` from the GitHub Releases page.
2. In Blender: *Edit > Preferences > Get Extensions > Install from Disk* and pick the zip.
3. In the add-on preferences set:
   - **Game Folder**: the unpacked Anno 117 data
   - **Mod Folder**: where exported files go (the mod's `data/...` tree)

To build the zip yourself: `python tools/build_extension.py` (result: `dist/anno117_tools-<version>.zip`).

## Quick start

1. *File > Import > Anno 117 (.cfg, .rdm)* and pick an asset cfg from the game folder.
2. Open the *Anno* tab in the 3D viewport sidebar (`N`) to inspect and edit the asset.
3. Run *Validate Anno Asset* and fix what it reports.
4. *File > Export* (or *Export Anno Asset* in the sidebar). The files appear in your mod folder.

The full walkthrough is in [docs/getting-started.md](docs/getting-started.md).

## Documentation

| For | Read |
| --- | --- |
| Users | [Getting started](docs/getting-started.md), [Known issues](docs/known-issues.md) |
| File formats | [Overview](docs/file-formats.md), [Meshes and coordinates](docs/meshes-and-coordinates.md), [Materials and textures](docs/materials-and-textures.md), [Animations and sequences](docs/animations-and-sequences.md), [Condition state](docs/condition-state.md), [Feedback data](docs/feedback-format.md), [Particles](docs/particles.md), [Field reference](docs/reference/index.md) |
| Contributors | [Contributing](docs/contributing.md), [Architecture](docs/architecture.md), [Versioning](docs/versioning.md), [Manual test checklist](docs/manual-test-checklist.md) |

## Known limitations

A few rarely used structures stay raw (still written back unchanged), and multi-mesh `.rdm` files are imported as one merged mesh. Details in [docs/known-issues.md](docs/known-issues.md). When reporting a problem, attach the log (*Open Log File*).

## Contributing

Developer setup, tests and conventions: [docs/contributing.md](docs/contributing.md). Architecture rules: [docs/architecture.md](docs/architecture.md). AI agents: read [AGENTS.md](AGENTS.md) first.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE). Anno 117 is a trademark of Ubisoft; this project is not affiliated with Ubisoft and ships no game files.
