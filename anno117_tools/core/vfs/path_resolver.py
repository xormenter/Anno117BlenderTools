"""Path helpers for models, LODs, textures and sibling files, and for mapping disk paths to game paths."""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from pathlib import Path

from ..domain.data_path import DataPath
from .file_source import FileSource

_LOD0_MARKER: str = "_lod0"
_TRAILING_NUMBER: re.Pattern[str] = re.compile(r"_\d+$")


def _dedupe(paths: list[DataPath]) -> list[DataPath]:
    result: list[DataPath] = []
    for path in paths:
        if path not in result:
            result.append(path)
    return result


def _in_parent(parent: DataPath, name: str) -> DataPath:
    return DataPath.of(f"{parent.text}/{name}" if parent.text else name)


def model_path_candidates(text: str) -> list[DataPath]:
    """Candidate paths of a model reference: the path as written, then the same path with `.rdm` (B7).

    A `.rdm` reference yields only itself.
    """
    path = DataPath.of(text)
    if path.suffix == ".rdm":
        return [path]
    return _dedupe([path, path.with_suffix(".rdm")])


def lod_paths(lod0: DataPath, fs: FileSource, max_lod: int = 4) -> list[DataPath]:
    """`lod0` followed by the existing `<stem>_lod1`..`_lod<max_lod>` files in the same folder (E3).

    Discovery stops at the first missing LOD. A name without `_lod0` yields only `lod0` itself.
    """
    stem = lod0.stem
    marker = stem.rfind(_LOD0_MARKER)
    if marker < 0:
        return [lod0]
    extension = lod0.name[len(stem) :]
    result: list[DataPath] = [lod0]
    for level in range(1, max_lod + 1):
        new_stem = f"{stem[:marker]}_lod{level}{stem[marker + len(_LOD0_MARKER) :]}"
        candidate = _in_parent(lod0.parent, f"{new_stem}{extension}")
        if not fs.exists(candidate):
            break
        result.append(candidate)
    return result


def texture_candidates(text: str, quality: int) -> list[DataPath]:
    """Candidate texture files for a reference.

    `foo.psd` gives `foo_<quality>.dds`, then `foo_0.dds`. A reference that already ends in `.dds` is tried as
    written first; its stem has any trailing `_<digits>` removed before the two quality-based names are derived,
    so `foo_0.dds` does not become `foo_0_0.dds`.
    """
    path = DataPath.of(text)
    if path.suffix == ".dds":
        stem = _TRAILING_NUMBER.sub("", path.stem)
        parent = path.parent
        return _dedupe(
            [
                path,
                _in_parent(parent, f"{stem}_{quality}.dds"),
                _in_parent(parent, f"{stem}_0.dds"),
            ]
        )
    return _dedupe([path.with_suffix(f"_{quality}.dds"), path.with_suffix("_0.dds")])


def sibling(path: DataPath, suffix: str) -> DataPath:
    """The file with the same folder and stem as `path` but another extension, e.g. `x.cfg` -> `x.ifo`.

    Raises ValueError when `suffix` does not start with a dot.
    """
    if not suffix.startswith("."):
        raise ValueError(f"suffix must start with '.': {suffix!r}")
    return path.with_suffix(suffix)


def _normalised(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path.resolve())))


def relative_data_path(file: Path, roots: Sequence[Path]) -> DataPath | None:
    """The path of `file` relative to the first root that contains it (B2), or None.

    Comparison is case-insensitive on Windows; the returned text keeps the case of the file on disk.
    """
    file_text = os.path.normpath(str(file.resolve()))
    file_key = os.path.normcase(file_text)
    for root in roots:
        root_text = os.path.normpath(str(root.resolve()))
        prefix = os.path.normcase(root_text.rstrip(os.sep) + os.sep)
        if file_key.startswith(prefix) and len(file_text) > len(prefix):
            return DataPath.of(file_text[len(prefix) :].replace(os.sep, "/"))
    return None


def infer_mod_root(file: Path) -> Path | None:
    """The mod folder `file` belongs to, judged by its location; None when nothing tells.

    The nearest folder above it holding a `modinfo.json`, else the folder above its innermost `data` folder.
    """
    parents = file.resolve().parents
    for folder in parents:
        if (folder / "modinfo.json").is_file():
            return folder
    for folder in parents:
        if folder.name.lower() == "data":
            return folder.parent
    return None


def is_inside(path: Path, folder: Path) -> bool:
    """True when `path` is `folder` or lies below it, after resolving both (B4).

    Comparison is case-insensitive on Windows.
    """
    path_key = _normalised(path)
    folder_key = _normalised(folder)
    return path_key == folder_key or path_key.startswith(folder_key.rstrip(os.sep) + os.sep)
