"""The incident catalog of the current game folder with the project's mod applied (cached per mod file state)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ...core.game_data.incident_catalog import IncidentCatalog
from ..session_state import get_session

log = logging.getLogger(__name__)


def _mod_stamp(mod_root: Path) -> tuple[tuple[str, int, int], ...]:
    stamps: list[tuple[str, int, int]] = []
    for base, pattern in ((mod_root, "*"), (mod_root / "data", "**/*")):
        if not base.is_dir():
            continue
        for path in base.glob(pattern):
            if path.suffix.lower() == ".xml" and path.is_file():
                stat = path.stat()
                stamps.append((path.as_posix(), stat.st_size, stat.st_mtime_ns))
    return tuple(sorted(stamps))


def incident_catalog(mod_root: Path | None) -> IncidentCatalog | None:
    """The loaded vanilla catalog (``None`` while loading) with ``mod_root``'s patches applied."""
    session = get_session()
    vanilla = session.catalog_values.get("incidents")
    if not isinstance(vanilla, IncidentCatalog):
        return None
    if mod_root is None or not mod_root.is_dir():
        return vanilla
    try:
        key: Any = (id(vanilla), str(mod_root), _mod_stamp(mod_root))
        cached = session.incident_mod
        if cached is not None and cached[0] == key:
            return cached[1]  # type: ignore[no-any-return]
        modded = vanilla.with_mod(mod_root)
        for line in modded.skipped:
            log.warning("incident catalog: ModOp not understood: %s", line)
        session.incident_mod = (key, modded)
        return modded
    except Exception:
        log.exception("mod effect configurations of %s could not be read", mod_root)
        return vanilla
