from __future__ import annotations

import random
import struct
from pathlib import Path

import numpy as np
import pytest

from anno117_tools.core.domain.element import Element, FieldValue
from anno117_tools.core.errors import ReadError
from anno117_tools.core.particles.emitter_settings import EmitterSettings
from anno117_tools.core.particles.flipbook_grid import flipbook_grid
from anno117_tools.core.particles.rdp_codec import read_rdp, write_rdp
from anno117_tools.core.particles.rdp_file import RdpFile
from anno117_tools.core.particles.rdp_material import RdpMaterial
from anno117_tools.core.particles.rdp_node import RdpNode
from anno117_tools.core.particles.rdp_ticks import RdpTicks


def _blob(tag: str, data: bytes) -> bytes:
    return f"<{tag}>CDATA[".encode() + struct.pack("<I", len(data)) + data + b"]</>\r\n"


def synthetic(looped: bool = False) -> bytes:
    """Two particles over 4 frames: p0 frames 1-2, p1 frames 3-0 (wraps when looped) or 2-3."""
    starts, ends = ((1, 3), (2, 0)) if looped else ((1, 2), (2, 3))
    ticks = 4
    head = (
        "<FrameCount>4</>\r\n<FrameTime>33.333332</>\r\n"
        f"<Looped>{int(looped)}</>\r\n<ParticleCount>2</>\r\n<MaxScale>2.000000</>\r\n"
        "<Center><x>1.0</>\r\n<y>2.0</>\r\n<z>3.0</>\r\n</>\r\n"
        "<Extents><x>1.0</>\r\n<y>1.0</>\r\n<z>2.0</>\r\n</>\r\n"
        "<Materials><Material><ViewAligned>1</>\r\n<Additive>1</>\r\n<ColorBoost>4</>\r\n"
        "<MovieTexPath>data\\fx\\smoke.psd</>\r\n"
        "<AlbedoRampPath>data\\fx\\albedo_ramp.psd</>\r\n<EmissiveRampPath>data\\fx\\emissive_ramp.psd</>\r\n"
        "<cropUVWH><w>0.5</>\r\n<x>0.25</>\r\n<y>0.0</>\r\n<z>0.5</>\r\n</>\r\n</>\r\n"
        "<Material>\r\n<ViewAligned>0</>\r\n<Additive>0</>\r\n</>\r\n</>\r\n"
    ).encode()
    body = (
        _blob("P_Starts", struct.pack("<2H", *starts))
        + _blob("P_Ends", struct.pack("<2H", *ends))
        + _blob("P_Materials", bytes((0, 1)))
        + f"<TotalTickCount>{ticks}</>\r\n".encode()
        + _blob("T_Positions", struct.pack("<12h", -32767, -32767, -32767, 32767, 32767, 32767, *([0] * 6)))
        + _blob("T_Rotations", bytes(range(12)))
        + _blob("T_Scales", bytes([255] * 12))
        + _blob("T_Colors", bytes([255, 128, 0, 255] * 4))
    )
    return head + body


def test_round_trip_is_byte_exact_including_odd_whitespace() -> None:
    data = synthetic()
    assert write_rdp(read_rdp(data)) == data


@pytest.mark.parametrize("bad", [b"<A>1", b"<A>CDATA[\x05\x00\x00\x00ab]</>", b"</>", b"junk"])
def test_malformed_input_raises(bad: bytes) -> None:
    with pytest.raises(ReadError):
        read_rdp(bad)


def test_header_and_materials() -> None:
    rdp = RdpFile.read(synthetic())
    assert (rdp.frame_count, rdp.particle_count, rdp.tick_count, rdp.looped) == (4, 2, 4, False)
    assert rdp.center == (1.0, 2.0, 3.0)
    assert rdp.duration_s == pytest.approx(4 / 30, rel=1e-5)
    first, second = rdp.materials()
    assert first.additive and first.color_boost == 4.0 and first.texture == "data\\fx\\smoke.psd"
    assert first.crop == (0.25, 0.0, 0.5, 0.5)
    assert first.ramp == "data\\fx\\emissive_ramp.psd" and second.ramp == ""
    assert second.view_aligned == 0 and not second.additive and second.crop == (0.0, 0.0, 1.0, 1.0)


def test_ticks_dequantise() -> None:
    ticks = RdpTicks.decode(RdpFile.read(synthetic()))
    assert len(ticks) == 4
    assert ticks.particle.tolist() == [0, 0, 1, 1]
    assert ticks.frame.tolist() == [1, 2, 2, 3]
    assert ticks.material.tolist() == [0, 0, 1, 1]
    np.testing.assert_allclose(ticks.position[0], (0.0, 1.0, 1.0))
    np.testing.assert_allclose(ticks.position[1], (2.0, 3.0, 5.0))
    np.testing.assert_allclose(ticks.scale[0], (2.0, 2.0, 2.0))
    np.testing.assert_allclose(ticks.color[0], (1.0, 128 / 255, 0.0, 1.0), rtol=1e-6)


def test_looped_particles_wrap_past_the_last_frame() -> None:
    ticks = RdpTicks.decode(RdpFile.read(synthetic(looped=True)))
    assert ticks.frame.tolist() == [1, 2, 3, 0]
    assert ticks.age.tolist() == [0, 1, 0, 1] and ticks.life.tolist() == [2, 2, 2, 2]


@pytest.mark.corpus
def test_corpus_rdp_round_trip_and_decode(game_dir: Path) -> None:
    files = sorted(game_dir.rglob("*.rdp"))
    for path in random.Random(117).sample(files, min(40, len(files))):
        data = path.read_bytes()
        rdp = RdpFile.read(data)
        assert rdp.write() == data, path
        ticks = RdpTicks.decode(rdp)
        assert len(ticks) == rdp.tick_count, path
        assert int(ticks.frame.max(initial=0)) < rdp.frame_count, path
        assert int(ticks.material.max(initial=0)) < max(len(rdp.materials()), 1), path


def _sheet(n: int, size: int = 256) -> np.ndarray:
    """An n x n sheet: one opaque blob in the middle of every cell, transparent gutters."""
    alpha = np.zeros((size, size), dtype=np.float32)
    cell = size // n
    for r in range(n):
        for c in range(n):
            alpha[r * cell + cell // 4 : r * cell + 3 * cell // 4, c * cell + cell // 4 : c * cell + 3 * cell // 4] = 1
    return alpha


@pytest.mark.parametrize("n", [1, 2, 4, 8])
def test_flipbook_square_sheets(n: int) -> None:
    assert flipbook_grid(_sheet(n)) == (n, n)


def test_flipbook_strip_and_single() -> None:
    assert flipbook_grid(np.ones((256, 3072), dtype=np.float32)) == (12, 1)
    assert flipbook_grid(np.ones((64, 64), dtype=np.float32)) == (1, 1)  # no gutters
    assert flipbook_grid(np.zeros((64, 64), dtype=np.float32)) == (1, 1)


def test_emitter_settings_from_the_cfg() -> None:
    fields = (
        FieldValue("TimeScale", 3.0),
        FieldValue("Color", (1.0, 0.5, None)),
        FieldValue("Alpha", 0.4),
        FieldValue("SubImageSize", (8.0, 8.0, 64.0)),
    )
    settings = EmitterSettings.of(Element(spec="PARTICLE", uid="p", fields=fields))
    assert settings == EmitterSettings(3.0, (1.0, 0.5, 0.0, 0.4), (8, 8))
    assert EmitterSettings.of(Element(spec="PARTICLE", uid="p")) == EmitterSettings()


def test_refractive_flag_is_read() -> None:
    on = RdpNode("Material", children=(RdpNode("Refractive", text="1"),))
    assert RdpMaterial.of(on).refractive and not RdpMaterial.of(RdpNode("Material")).refractive
