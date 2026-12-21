# Particles (`.rdp`)

A PARTICLE part imports as a sphere Empty that owns the cfg element (transform, `FileName`, transformers).
When its `.rdp` file can be found, the Empty also gets a child `<name>.fx` that plays the effect in the viewport
and in renders. The child can't be selected and is never exported. Design: plan `17-particles.md`.

## What an `.rdp` is

It is a recording of a particle effect that was already simulated, not a simulation. For every particle, the file
stores its first and last frame. For every frame in between, it stores the position, rotation, scale and RGBA
colour, plus one to six sprite materials. Code: `core/particles/` (`RdpFile`, `RdpTicks`, `read_rdp` /
`write_rdp`, byte-exact on all 417 game files).

## How the preview works

- **Cache mesh `RDP:<stem>`**: one vertex per particle-frame. It holds the attributes `anno_frame`, `anno_mat`,
  `anno_rot`, `anno_scale`, `anno_color`, `anno_billboard`, `anno_age` and `anno_age_s`. Every particle that plays
  the same file shares this one mesh.
- **Node group `ANNO_RDP_Playback`**: keeps the vertices of the current recording frame and draws each one as a
  quad. View-aligned materials face the 3D viewport (a timer keeps the tiny helper Empty `ANNO_ParticleView` on the
  view, since Geometry Nodes cannot read it) and the active camera in renders; others are turned by the rotation
  track. Geometry Nodes evaluate a mesh once for all collection instances (sub-files, incident previews), so inside
  a rotated instance this facing is wrong. The materials therefore turn the quads again by displacement, which sees
  each instance's matrix. This works in Material Preview and Rendered view, not in Solid view.
  Inputs: `Start` (the scene time in seconds where frame 0 plays), `Speed`, `Frame Time`, `Frame Count`
  and `Loop`.
- **Positions** are signed 16-bit values: `Center + value / 32767 * Extents`, so every particle starts at the
  emitter.
- **Materials `RDP:<stem>:<i>`**: unlit sprites, either additive or alpha-blended. The colour is texture × tick
  colour × object colour. The `cropUVWH` atlas crop is applied. Flipbooks are detected from the texture: square
  n×n sheets with transparent gutters, and horizontal strips of square cells. A flipbook cell is picked from the
  particle's age, or from `MovieFPS` when that is set. The materials are linked to the object's material slots,
  because the quads the node group builds have no material list of their own.

- **Heat haze** (`Refractive 1`, `bridge/particles/heat_haze.py`): the texture's alpha is the bump of a Refraction BSDF,
  so the picture behind the particle is bent. In EEVEE this needs the scene's *Raytracing* and a *Screen Trace
  Thickness* of at least 1 m (with the default 0.1 m rays slip past near surfaces and show the environment). The
  *Distort* button in the Particle panel sets both; Cycles needs nothing. Otherwise the material shows a faint shimmer instead, which costs as much as
  any other sprite. A timer switches between the two outputs. Limits in EEVEE: blended surfaces (smoke, fire) behind
  the haze vanish inside it, and overlapping haze particles do not add up. The strength is matched by eye.

## How the effect follows the asset

| Game behaviour | Preview |
|---|---|
| VISIBILITY_TRANSFORM conditions | The child is hidden together with its Empty (condition state) |
| COLOR_TRANSFORM tint | The Empty's object colour is copied to the child, and the material multiplies by it |
| Sequence effect track (`ParticleID`) | The child shows during the track span and plays from the span start. It loops only if the file is looped |
| cfg `TimeScale` | Sets `Speed` (playback rate) |
| cfg `Color` / `Alpha` | Multiplied onto the child's object colour, together with the COLOR_TRANSFORM tint |
| `EmissiveRampPath` (else `AlbedoRampPath`) | The sprite's green channel indexes the ramp, which gives its colour. Fire sprites are pure green masks, so without the ramp they showed green |
| cfg `SubImageSize` | The flipbook layout (columns x rows); without it the texture is scanned |
| Standalone (no sequence) | The effect loops so it stays visible while you scrub |

## Not previewed yet

- Six-way smoke lightmaps.
- `LineType` ribbons, wave and churn particles.
- Exact `ColorBoost` brightness: the preview uses a gentle approximation.
- How the rotation bytes encode non-billboard orientation is still unknown.
- Authoring and baking new `.rdp` files is planned (`17-particles.md` phase 3). Unchanged files are referenced by
  path, so exports keep them as they are.

## The `.rdp` format (for contributors)

> **Caveat:** the format details in this section were deduced from the game files and may be wrong or incomplete; verify before relying on them.

An `.rdp` is a **recorded particle animation**, not a simulation: per particle the frames it lives in, and per live particle-frame (a "tick") its position, rotation, scale and colour. The game plays it back as textured sprites. Frames are capped at 255 (16-bit indices).

**Container.** Same text-tag dialect as other Anno files (`<Tag>value</>`, CRLF). Binary blobs are `<Tag>CDATA[ <uint32 LE byte length> <raw bytes> ]</>`. No header or version; the file starts with `<FrameCount>`. Reader/writer: `core/particles/rdp_codec.py` (byte-exact).

**Header:** `FrameCount`, `FrameTime` (ms; 33.33 in most files), `Looped` (particles may wrap past the last frame), `ParticleCount`, `TotalTickCount` (length of every `T_*` track), `MaxScale`, `Center`/`Extents` (box that quantises positions), render flags `SelfOcclusion`, `Lighting`, `DoSort`, `Invincible`, optional `MaxSH`, `TexturePath`, `NormalMapPath`.

**Materials** (`Materials/Material`, 1 to 6 per file; each particle picks one by `P_Materials`): `ViewAligned` (1 billboard, 0 oriented quad), `Additive`, `Order`, `Refractive`, `OpaqueWithDepth`, `DistanceFade`, `TerrainAdapt`, texture fields `MovieTexPath`, `MovieFPS` (flipbook speed), `MovieNormPath`, `MovieMotionPath`, `cropUVWH` (atlas rectangle), colour ramps, six-way lightmaps, `ColorBoost` (HDR multiplier), special shapes (`LineType`, `WaveParticle`...). Texture paths end in `.psd`; on disk the game uses `<stem>_0.dds`.

**Per-particle tables** (length `ParticleCount`): `P_Starts` uint16, `P_Ends` uint16 (inclusive; `end < start` wraps across the loop seam in looped files), `P_Materials` uint8. Tick count rule: `TotalTickCount = sum((end - start) mod FrameCount + 1)`.

**Per-tick tracks** (length `TotalTickCount`, particle-major then frame order): `T_Positions` 3 x uint16 (`Center + (v / 65535 * 2 - 1) * Extents`), `T_Rotations` 3 x uint8 (encoding not fully understood; byte 1 looks like the in-plane spin), `T_Scales` 3 x uint8 (`v / 255 * MaxScale`), `T_Colors` 4 x uint8 RGBA, optional `T_Occlusion`.

**In the game:** a cfg `Particles/Config` part references the file; sequences start effects through TrackElement `Type 1` with `ParticleID`. At time t, frame = `t / FrameTime` (wrapped when looped); every particle whose range covers the frame is drawn as a quad. The cfg `Center`/`Extent` grow when particles exist, so cfg bounds should include the rdp box.
