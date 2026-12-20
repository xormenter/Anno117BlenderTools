from __future__ import annotations

import random
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from codec_fixtures import REG, TWO_MAINS, lines

from anno117_tools.core.codecs.document_codec import DocumentCodec, detect_float_style
from anno117_tools.core.domain.asset_document import FileType, FloatStyle
from anno117_tools.core.domain.element import ElementRef
from anno117_tools.core.errors import SchemaError
from anno117_tools.core.tagtree.tag_reader import read_tree

CODEC = DocumentCodec(REG)


def test_two_mains_identical_and_refs_resolved() -> None:
    doc = CODEC.read(TWO_MAINS, FileType.CFG)
    assert CODEC.write(doc) == TWO_MAINS
    first, second = doc.root.items("Config")
    models = first.items("Models")
    link = models[0].items("Transformer")[0]
    assert link.value("ModelID") == ElementRef(target_uid=models[1].uid)
    element = first.items("Sequences")[0].items("Track")[0].items("TrackElement")[0]
    assert element.value("ModelID") == ElementRef(target_uid=models[0].uid)
    assert element.value("ParticleID") == ElementRef(target_uid=first.items("Particles")[0].uid)
    own, dangling = second.items("Models")[0].items("Transformer")
    assert own.value("ModelID") == ElementRef(target_uid=second.items("Models")[0].uid)  # scope: its own MAIN
    assert dangling.value("ModelID") == ElementRef(unresolved_index=5)


def test_reordered_models_rewrite_indices() -> None:
    doc = CODEC.read(TWO_MAINS, FileType.CFG)
    first = doc.root.items("Config")[0]
    a, b = first.items("Models")
    swapped = first.with_items("Models", (b, a))
    root = doc.root.with_items("Config", (swapped, doc.root.items("Config")[1]))
    from dataclasses import replace

    out = CODEC.write(replace(doc, root=root))
    text = out.decode("latin-1")
    # a now sits at index 1, its bone link to b points at 0; the track element pointing at a now says 1
    assert "<Name>b</Name>" in text.split("<Name>a</Name>")[0]
    assert "<ModelID>0</ModelID>" in text.split("</Models>")[0]
    assert "<TrackElement><Type>1</Type>\r\n<ModelID>1</ModelID>" in text


def test_preamble_and_file_end_kept() -> None:
    body = lines("<Config><ConfigType>MAIN</ConfigType>", "</Config>")
    for data in (b"\xef\xbb\xbf" + body, b"  junk " + body, body[:-2], body + b"\r\n\r\n"):
        doc = CODEC.read(data, FileType.CFG)
        assert CODEC.write(doc) == data


def test_preamble_field() -> None:
    doc = CODEC.read(b"\xef\xbb\xbf<Config><ConfigType>MAIN</ConfigType>\r\n</Config>\r\n", FileType.CFG)
    assert doc.preamble == b"\xef\xbb\xbf"
    assert doc.root.text is None


def test_fixed6_detected_and_written() -> None:
    data = lines(
        "<Config><ConfigType>MAIN</ConfigType>",
        "<Center.x>1.000000</Center.x>",
        "<Center.y>0.500000</Center.y>",
        "<Center.z>2.250000</Center.z>",
        "<Radius>0.5</Radius>",
        "</Config>",
    )
    doc = CODEC.read(data, FileType.CFG)
    assert doc.float_style is FloatStyle.FIXED6
    assert CODEC.write(doc) == data


def test_detect_float_style_ties_are_shortest() -> None:
    assert detect_float_style(read_tree(b"<a>1.5</a>\r\n<b>1.500000</b>\r\n")) is FloatStyle.SHORTEST
    assert detect_float_style(read_tree(b"<a>Name</a>\r\n<b>7</b>\r\n")) is FloatStyle.SHORTEST


def test_ifo_lenient_shape_round_trip() -> None:
    data = (
        b"<Height>1.5</Height>\r\n<BuildBlocker>\r\n  <Position>\r\n    <x>1</x>\r\n    <z>-2</z>\r\n  </Position>\r\n"
        b"  <Position>\r\n    <x>3</x>\r\n    <z>4</z>\r\n  </Position>\r\n</BuildBlocker>"
    )
    doc = CODEC.read(data, FileType.IFO)
    blocker = doc.root.items("BuildBlocker")[0]
    assert len(blocker.items("Position")) == 2
    assert CODEC.write(doc) == data


def test_fc_name_ref_with_id_pair() -> None:
    data = lines(
        "<DummyRoot><Dummies><i><Name>door</Name>",
        "<Id>7</Id>",
        "</i>",
        "</Dummies>",
        "<Groups><i><DummyName>door</DummyName>",
        "<DummyId>7</DummyId>",
        "<Visible>True</Visible>",
        "</i>",
        "<i><DummyName>missing</DummyName>",
        "</i>",
        "<i><DummyName>door</DummyName>",
        "<DummyId>8</DummyId>",
        "</i>",
        "</Groups>",
        "</DummyRoot>",
    )
    doc = CODEC.read(data, FileType.FC)
    root = doc.root.items("DummyRoot")[0]
    dummy = root.items("Dummies")[0]
    ok, missing, mismatched = root.items("Groups")
    assert ok.value("DummyName") == ElementRef(target_uid=dummy.uid)
    assert missing.value("DummyName") == ElementRef(unresolved_name="missing")
    assert mismatched.value("DummyName") == ElementRef(unresolved_name="door")  # id pair disagrees
    assert CODEC.write(doc) == data
    from dataclasses import replace

    renamed = replace(dummy, fields=(replace(dummy.fields[0], value="gate"), replace(dummy.fields[1], value=9)))
    new_root = doc.root.with_items("DummyRoot", (root.with_items("Dummies", (renamed,)),))
    text = CODEC.write(replace(doc, root=new_root)).decode("latin-1")
    assert "<DummyName>gate</DummyName>\r\n<DummyId>9</DummyId>" in text


def test_missing_root_spec_raises() -> None:
    from codec_fixtures import FIXTURES

    from anno117_tools.core.schema.schema_registry import SchemaRegistry

    only_cfg = DocumentCodec(SchemaRegistry.load_files([FIXTURES / "schema" / "test_graphics.json"]))
    with pytest.raises(SchemaError):
        only_cfg.read(b"<a>1</a>", FileType.IFO)


def test_stats_are_filled() -> None:
    stats: dict[str, int] = {}
    CODEC.read(lines("<Config><ConfigType>MAIN</ConfigType>", "<Unknown>1</Unknown>", "</Config>"), FileType.CFG, stats)
    assert stats.get("raw_fragments") == 1


@pytest.mark.corpus
def test_corpus_cfg_sample_identical(game_dir: Path) -> None:
    from anno117_tools.core.schema.schema_registry import SchemaRegistry

    codec = DocumentCodec(SchemaRegistry.load_default())
    files = sorted(game_dir.rglob("*.cfg"))
    for path in random.Random(117).sample(files, min(50, len(files))):
        data = path.read_bytes()
        assert codec.write(codec.read(data, FileType.CFG)) == data, path


@pytest.mark.parametrize("indent", [b"", b"  "])
def test_lf_line_endings_read_like_crlf(indent: bytes) -> None:
    lf = TWO_MAINS.replace(b"\r\n", b"\n" + indent)
    assert CODEC.write(CODEC.read(lf, FileType.CFG)) == TWO_MAINS


def _indented(data: bytes) -> bytes:
    return b"".join(b"\t  " + line + b" \r\n" for line in data.replace(b"><", b">\r\n<").splitlines())


@pytest.mark.parametrize(
    "rewrite",
    [
        _indented,
        lambda d: _indented(d).replace(b"\r\n", b"\n"),
        lambda d: d.replace(b"\r\n", b"\r"),
        lambda d: d.replace(b"\r\n", b"") + b"\r\n",
        lambda d: d.replace(b"\r\n", b"\r\n\r\n\r\n").rstrip() + b"\r\n",
        lambda d: re.sub(rb">([^<>\r\n]+)<", rb">\r\n  \1\r\n<", d),
        lambda d: re.sub(rb"<(\w+)>([^<>]+)</\1>", rb"<\1 >\2</>", d),
        lambda d: d.replace(b"<Models>", b"<!-- note: <Config> -->\r\n<Models><!---->"),
    ],
    ids=["indented", "indented-lf", "cr", "one-line", "blank-lines", "value-on-own-line", "short-close", "comments"],
)
def test_layout_does_not_matter(rewrite: Callable[[bytes], bytes]) -> None:
    data = rewrite(TWO_MAINS)
    assert data != TWO_MAINS
    assert CODEC.write(CODEC.read(data, FileType.CFG)) == TWO_MAINS
