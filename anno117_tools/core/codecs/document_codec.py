"""Whole cfg/ifo/fc files <-> AssetDocument (tag tree, element codec, float style, references, file end)."""

from __future__ import annotations

import logging
import re
from dataclasses import replace

from ..domain.asset_document import AssetDocument, FileType, FloatStyle
from ..schema.schema_registry import SchemaRegistry
from ..tagtree.number_formatter import float_text_matches
from ..tagtree.tag_node import CRLF, TagNode
from ..tagtree.tag_reader import read_tree
from ..tagtree.tag_style import TagStyle, apply_style
from ..tagtree.tag_writer import write_tree
from .codec_context import DecodeContext
from .element_codec import ElementCodec
from .reference_pass import make_encode_context, resolve_references

log = logging.getLogger(__name__)

# What apply_style writes after the last top-level close tag; any other file end is kept on the root element.
DEFAULT_ENDING: dict[FileType, bytes] = {FileType.CFG: CRLF, FileType.FC: CRLF, FileType.IFO: b""}

_CDATA_OR_COMMENT = re.compile(rb"CDATA\[|<!--")


def _strip_comments(data: bytes) -> bytes:
    """``data`` without ``<!-- -->`` comments (the game format has none). Binary CDATA values are skipped over."""
    kept: list[bytes] = []
    start = pos = 0
    while (match := _CDATA_OR_COMMENT.search(data, pos)) is not None:
        at = match.start()
        if match.group() == b"<!--":
            end = data.find(b"-->", match.end())
            if end < 0:
                break
            kept.append(data[start:at])
            start = pos = end + 3
        else:  # CDATA[<u32 length><bytes>]
            pos = at + 11 + int.from_bytes(data[at + 6 : at + 10], "little")
    kept.append(data[start:])
    return b"".join(kept)


def _normalize_layout(tree: TagNode, file_type: FileType) -> None:
    """Give the tree the layout ``apply_style`` writes, so indentation, line ends, spacing and the way tags are
    closed never decide how a file is decoded (the element codec keeps anything else raw)."""
    for node in tree.iter():
        node.name = node.name.strip()
    apply_style(tree, TagStyle(file_type.value))


def detect_float_style(tree: TagNode) -> FloatStyle:
    """FIXED6 when strictly more fractional number texts match ``%.6f`` than the shortest form, else SHORTEST."""
    shortest = 0
    fixed = 0
    for node in tree.iter():
        text = node.text
        if text is None or node.children or ("." not in text and "e" not in text):
            continue
        if float_text_matches(text, FloatStyle.SHORTEST):
            shortest += 1
        if float_text_matches(text, FloatStyle.FIXED6):
            fixed += 1
    return FloatStyle.FIXED6 if fixed > shortest else FloatStyle.SHORTEST


class DocumentCodec:
    """Read and write one whole game file as an ``AssetDocument``.

    The preamble (bytes before the first tag) is kept in ``AssetDocument.preamble``. A file end other than the
    style's default (CRLF for cfg/fc, nothing for ifo) is kept as latin-1 text in ``root.text`` (file roots have
    no text of their own).
    """

    def __init__(self, registry: SchemaRegistry) -> None:
        self._registry = registry
        self._codec = ElementCodec(registry)

    def read(self, data: bytes, file_type: FileType, stats: dict[str, int] | None = None) -> AssetDocument:
        """Decode file bytes. ``stats`` (optional) receives the codec counters. Raises ReadError / SchemaError."""
        tree = read_tree(_strip_comments(data))
        # leading blank space is layout; anything else before the first tag is kept
        preamble = b"" if tree.text is None else tree.head + tree.text.encode("latin-1") + tree.trail
        # read from the file as written, before the layout is normalized
        ending = self._ending(tree, file_type)
        short = file_type is FileType.IFO and any(n.short for n in tree.iter())
        _normalize_layout(tree, file_type)
        style = detect_float_style(tree)
        ctx = DecodeContext(float_style=style, lenient_shape=file_type is FileType.IFO)
        if stats is not None:
            ctx.stats = stats
        spec = self._registry.root_spec(file_type)
        body = tree
        if file_type is FileType.IFO and len(tree.children) == 1 and tree.children[0].name == spec.tag:
            body = tree.children[0]  # the ifo tree is nameless; its single child is <Info>
        root = self._codec.decode(body, spec, ctx)
        if ending is not None:
            root = replace(root, text=ending.decode("latin-1"))
        doc = AssetDocument(file_type=file_type, root=root, float_style=style, preamble=preamble, short_close=short)
        return resolve_references(doc, self._registry)

    @staticmethod
    def _ending(tree: TagNode, file_type: FileType) -> bytes | None:
        if not tree.children:
            return None
        last = tree.children[-1]
        if last.tail == DEFAULT_ENDING[file_type] or last.tail.replace(CRLF, b""):  # only whole CR LFs are kept
            return None
        return last.tail

    def write(self, doc: AssetDocument) -> bytes:
        """Encode a document to file bytes. Raises WriteError (e.g. a dangling reference without index)."""
        tree = self._codec.encode(doc.root, make_encode_context(doc))
        ending = tree.text
        tree.text = None
        if doc.file_type is FileType.IFO and tree.name == self._registry.root_spec(doc.file_type).tag and tree.name:
            tree = TagNode(name="", children=[tree], tail=b"")
        apply_style(tree, TagStyle(doc.file_type.value))
        if ending is not None and tree.children and tree.children[-1].verbatim is None:
            tree.children[-1].tail = ending.encode("latin-1")
        if doc.short_close:
            for node in tree.iter():
                if node.verbatim is None and not node.empty and node.name:
                    node.short = True
        tree.head = b""
        tree.trail = doc.preamble
        return write_tree(tree)
