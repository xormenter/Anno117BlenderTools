"""Cache keys of library entries (dependencies are hashed, not just the cfg mtime)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ..infra.content_hash import hash_bytes

# Must equal blender_manifest.toml and pyproject.toml (enforced by tests); see docs/versioning.md
ADDON_VERSION: str = "0.12.0"


def library_epoch(addon_version: str) -> str:
    """The "MAJOR.MINOR" part of an addon version: library assets are only compatible within one epoch.

    A patch component (1.2 -> 1.2.1, or "1.2.0" in the manifest) never changes the epoch.
    """
    parts = addon_version.split(".")
    if len(parts) < 2 or len(parts) > 3 or not all(part.isdecimal() for part in parts):
        raise ValueError(f"addon version must be MAJOR.MINOR[.PATCH], got {addon_version!r}")
    return f"{int(parts[0])}.{int(parts[1])}"


# Version of the generated preview shader trees and light previews. Library entries hold built (linked, read-only) materials, so it is
# part of the converter version: raising it rebuilds them once with the new trees.
PREVIEW_SHADER_VERSION: int = 11

CONVERTER_VERSION: str = f"{library_epoch(ADDON_VERSION)}-s{PREVIEW_SHADER_VERSION}"  # a change marks entries stale


@dataclass(frozen=True, slots=True)
class CacheKey:
    """A computed cache key together with its inputs."""

    value: str
    file_hash: str
    converter_version: str


def compute_cache_key(file_hash: str, dep_hashes: Mapping[str, str], converter_version: str = CONVERTER_VERSION) -> str:
    """Key over the cfg hash, its dependency hashes (sub-cfg keys, rdm/texture file hashes) and the converter version.

    Independent of the mapping's iteration order.
    """
    parts = [f"v:{converter_version}", f"f:{file_hash}"]
    parts.extend(f"d:{path.lower()}={dep_hashes[path]}" for path in sorted(dep_hashes, key=str.lower))
    return hash_bytes("|".join(parts).encode("utf-8"))
