"""Effect configurations (``IncidentEffectConfiguration``) from ``assets.xml`` and a mod's ``assets*.xml``.

Vanilla is streamed with ``iterparse`` (only the ~40 assets that carry a configuration are kept) and cached as
JSON keyed by size+mtime with a BLAKE2b digest fallback, like ``AssetIndex``. Mod files are small and read on
demand with ``with_mod``: new ``<Asset>``s and ``replace``/``add``/``remove`` ModOps on a GUID whose path ends in
``IncidentEffectConfiguration`` or ``IncidentEffectConfiguration/EffectsToSpawn``. Other ModOps touching these
paths are listed in ``skipped``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import asdict, replace
from pathlib import Path
from types import MappingProxyType
from xml.etree import ElementTree

from ..errors import MissingFileError, ReadError
from .content_hash import file_digest
from .effect_spawn import EffectSpawn
from .incident_effect import IncidentEffect

log = logging.getLogger(__name__)

CACHE_VERSION = 1
_CONFIG = "IncidentEffectConfiguration"


class IncidentCatalog:
    """GUID to ``IncidentEffect``. Immutable; ``with_mod`` returns a new catalog."""

    def __init__(self, effects: Mapping[int, IncidentEffect], skipped: tuple[str, ...] = ()) -> None:
        self._effects: Mapping[int, IncidentEffect] = MappingProxyType(dict(effects))
        self._skipped = skipped

    @property
    def skipped(self) -> tuple[str, ...]:
        """Mod ModOps on effect configurations that were not understood (``file:line text``)."""
        return self._skipped

    def get(self, guid: int) -> IncidentEffect | None:
        """The effect configuration of ``guid``, or ``None``."""
        return self._effects.get(guid)

    def effects(self) -> tuple[IncidentEffect, ...]:
        """All configurations: incidents first, then by name."""
        return tuple(
            sorted(self._effects.values(), key=lambda e: (e.template != "IncidentInfection", e.name.lower(), e.guid))
        )

    def __len__(self) -> int:
        return len(self._effects)

    @staticmethod
    def build(assets_xml: Path) -> IncidentCatalog:
        """Stream ``assets.xml`` and keep every asset with an ``IncidentEffectConfiguration``.

        Raises:
            MissingFileError: the file does not exist.
            ReadError: the file cannot be read or is not valid XML.
        """
        if not assets_xml.is_file():
            raise MissingFileError("assets.xml not found", path=str(assets_xml))
        effects: dict[int, IncidentEffect] = {}
        try:
            for _event, elem in ElementTree.iterparse(assets_xml, events=("end",)):
                if elem.tag == "Asset":
                    effect = _effect_of(elem, "vanilla")
                    if effect is not None and effect.guid not in effects:
                        effects[effect.guid] = effect
                    elem.clear()
        except ElementTree.ParseError as exc:
            raise ReadError(f"assets.xml is not valid XML: {exc}", path=str(assets_xml)) from exc
        except OSError as exc:
            raise ReadError(f"cannot read assets.xml: {exc}", path=str(assets_xml)) from exc
        log.info("incident catalog: %d effect configurations from %s", len(effects), assets_xml)
        return IncidentCatalog(effects)

    @staticmethod
    def load_or_build(assets_xml: Path, cache_file: Path, force: bool = False) -> IncidentCatalog:
        """Load the cache when the source is unchanged (size+mtime, else digest), otherwise build and cache.

        ``force`` ignores the cache. A cache that cannot be written is logged and ignored.
        """
        try:
            stat = assets_xml.stat()
        except OSError as exc:
            raise MissingFileError("assets.xml not found", path=str(assets_xml)) from exc
        stamp = [stat.st_size, stat.st_mtime_ns]
        raw = None if force else _read_cache(cache_file)
        digest: str | None = None
        if raw is not None:
            if raw.get("stamp") == stamp:
                cached = _decode(raw)
                if cached is not None:
                    return cached
            digest = file_digest(assets_xml)
            if raw.get("digest") == digest:
                cached = _decode(raw)
                if cached is not None:
                    cached._save(cache_file, stamp, digest)
                    return cached
        catalog = IncidentCatalog.build(assets_xml)
        catalog._save(cache_file, stamp, digest or file_digest(assets_xml))
        return catalog

    def with_mod(self, mod_root: Path) -> IncidentCatalog:
        """This catalog with the mod's ``assets*.xml`` effect configurations and patches applied."""
        effects = dict(self._effects)
        skipped: list[str] = []
        root = mod_root.resolve()
        seen: set[Path] = set()
        for path in _mod_files(root):
            _read_mod_file(path, root, effects, skipped, seen)
        return IncidentCatalog(effects, tuple(skipped))

    def _save(self, cache_file: Path, stamp: list[int], digest: str) -> None:
        payload = {
            "version": CACHE_VERSION,
            "stamp": stamp,
            "digest": digest,
            "effects": [
                {**{k: v for k, v in asdict(e).items() if k != "items"}, "items": [asdict(i) for i in e.items]}
                for e in self._effects.values()
            ],
        }
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        except OSError as exc:
            log.warning("could not write incident catalog cache %s: %s", cache_file, exc)


def _read_cache(cache_file: Path) -> dict[str, object] | None:
    try:
        raw = json.loads(cache_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        log.warning("incident catalog cache %s unreadable, rebuilding: %s", cache_file, exc)
        return None
    if not isinstance(raw, dict) or raw.get("version") != CACHE_VERSION:
        return None
    return {str(k): v for k, v in raw.items()}


def _decode(raw: Mapping[str, object]) -> IncidentCatalog | None:
    rows = raw.get("effects")
    if not isinstance(rows, list):
        return None
    effects: dict[int, IncidentEffect] = {}
    try:
        for row in rows:
            items = tuple(EffectSpawn(**{**i, "cfgs": tuple(i["cfgs"])}) for i in row["items"])
            effect = IncidentEffect(int(row["guid"]), str(row["name"]), str(row["template"]), items, str(row["source"]))
            effects[effect.guid] = effect
    except (TypeError, ValueError, KeyError) as exc:
        log.warning("incident catalog cache is malformed, rebuilding: %s", exc)
        return None
    return IncidentCatalog(effects)


def _effect_of(asset: ElementTree.Element, source: str) -> IncidentEffect | None:
    config = asset.find(f"Values/{_CONFIG}")
    if config is None:
        return None
    guid = _int(asset.findtext("Values/Standard/GUID"))
    if guid is None:
        return None
    return IncidentEffect(
        guid=guid,
        name=(asset.findtext("Values/Standard/Name") or "").strip(),
        template=(asset.findtext("Template") or "").strip(),
        items=_items(config.find("EffectsToSpawn")),
        source=source,
    )


def _items(effects_to_spawn: ElementTree.Element | None) -> tuple[EffectSpawn, ...]:
    if effects_to_spawn is None:
        return ()
    return tuple(_spawn(item) for item in effects_to_spawn.findall("Item"))


def _spawn(item: ElementTree.Element) -> EffectSpawn:
    amount_min = _int(item.findtext("Amount/Min"))
    amount_max = _int(item.findtext("Amount/Max"))
    lo = 1 if amount_min is None else amount_min
    hi = lo if amount_max is None else amount_max
    return EffectSpawn(
        cfgs=tuple(p.strip() for p in (e.text or "" for e in item.findall("CFGs/Item/Path")) if p.strip()),
        pick_random=_flag(item.findtext("PickRandomCFG")),
        amount_min=min(lo, hi),
        amount_max=max(lo, hi),
        scale_with_object_size=_flag(item.findtext("Amount/ScaleWithObjectSize")),
        dummy_name=(item.findtext("DummyData/Name") or "").strip(),
        direction=(item.findtext("DummyData/Direction") or "").strip(),
        min_dummy_height=_float(item.findtext("DummyData/MinDummyHeight")),
        scale_with_dummy_size=_flag(item.findtext("DummyData/ScaleWithDummySize")),
        spawn_behaviour=(item.findtext("SpawnBehaviour") or "").strip(),
        fallback_block_size=_int(item.findtext("FallbackData/SpawnBlockSize")),
        fallback_scale=_float(item.findtext("FallbackData/EffectScale")),
    )


def _mod_files(root: Path) -> list[Path]:
    found: dict[str, Path] = {}
    for base, pattern in ((root, "*"), (root / "data", "**/*")):
        if base.is_dir():
            for path in base.glob(pattern):
                name = path.name.lower()
                if name.startswith("assets") and name.endswith(".xml") and path.is_file():
                    found[path.as_posix()] = path
    return [found[key] for key in sorted(found)]


def _read_mod_file(
    path: Path, root: Path, effects: dict[int, IncidentEffect], skipped: list[str], seen: set[Path]
) -> None:
    resolved = path.resolve()
    if resolved in seen:
        return
    seen.add(resolved)
    rel = resolved.relative_to(root).as_posix()
    try:
        tree = ElementTree.parse(resolved).getroot()
    except (OSError, ElementTree.ParseError) as exc:
        log.warning("incident catalog: cannot read %s: %s", resolved, exc)
        return
    for elem in tree.iter():
        if elem.tag == "Include":
            target = (resolved.parent / elem.get("File", "")).resolve()
            if target.is_file() and target.is_relative_to(root):
                _read_mod_file(target, root, effects, skipped, seen)
        elif elem.tag == "ModOp":
            _apply_modop(elem, rel, effects, skipped)


def _apply_modop(op: ElementTree.Element, rel: str, effects: dict[int, IncidentEffect], skipped: list[str]) -> None:
    kind = (op.get("Type") or "").lower()
    path = (op.get("Path") or "").strip().strip("/")
    guid_attr = op.get("GUID")
    if guid_attr is None:
        for asset in op.iter("Asset"):
            effect = _effect_of(asset, rel)
            if effect is not None:
                effects[effect.guid] = effect
        return
    if _CONFIG not in path and op.find(f".//{_CONFIG}") is None:
        return
    guids = [g for g in (_int(part) for part in guid_attr.split(",")) if g is not None]
    tail = path.split(_CONFIG, 1)[1].strip("/") if _CONFIG in path else None
    for guid in guids:
        base = effects.get(guid) or IncidentEffect(guid, "", "", (), rel)
        changed = _patched(base, op, kind, tail)
        if changed is None:
            skipped.append(f"{rel} ModOp Type={op.get('Type', '')} GUID={guid} Path={op.get('Path', '')}")
        else:
            effects[guid] = replace(changed, source=rel)


def _patched(base: IncidentEffect, op: ElementTree.Element, kind: str, tail: str | None) -> IncidentEffect | None:
    if op.get("Condition") is not None:
        return None
    if tail is None:  # path above the configuration (e.g. /Values): the content carries the whole configuration
        config = op.find(f".//{_CONFIG}")
        if kind in ("add", "replace", "merge") and config is not None:
            return replace(base, items=_items(config.find("EffectsToSpawn")))
        return None
    if tail == "":  # path is the configuration itself
        if kind == "remove":
            return replace(base, items=())
        config = op.find(_CONFIG)
        source = config if config is not None else op
        if kind in ("replace", "merge", "add"):
            return replace(base, items=_items(source.find("EffectsToSpawn")))
        return None
    if tail == "EffectsToSpawn":
        if kind == "remove":
            return replace(base, items=())
        if kind == "replace":
            inner = op.find("EffectsToSpawn")
            return replace(base, items=_items(inner if inner is not None else op))
        if kind == "add":
            return replace(base, items=base.items + _items(op))
    return None


def _int(text: str | None) -> int | None:
    if text is None:
        return None
    try:
        return int(text.strip())
    except ValueError:
        return None


def _float(text: str | None) -> float | None:
    if text is None:
        return None
    try:
        return float(text.strip())
    except ValueError:
        return None


def _flag(text: str | None) -> bool:
    return (text or "").strip() not in ("", "0")
