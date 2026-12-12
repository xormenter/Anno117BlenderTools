"""Entry script of a library worker.

Run as ``blender -b --factory-startup --python-exit-code 1 -P worker_main.py -- job.json``.

The job file (written by ``LibraryBuildService``) holds ``game_dir``, ``cache_root``, ``cache_dir``, ``previews``,
``result_path`` and ``entries`` (``data_path``, ``out_path``). After every entry the result file is rewritten
atomically: ``{"done": bool, "startup_seconds": float, "results": [{"data_path", "ok", "seconds", "error",
"blend_path", "preview_path", "issues": [...]}]}``. A failing entry is recorded and the batch continues.

Importing this module has no side effects (the registration walk imports every module of the package).
"""

from __future__ import annotations

import importlib
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("anno117_tools.bridge.library.worker_main")


def _write_result(path: Path, payload: dict[str, Any]) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(payload), encoding="utf-8")
    for attempt in range(5):
        try:
            temp.replace(path)
            return
        except PermissionError:  # Windows: the reader may hold the file open for a moment
            if attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))


def _package(script: Path) -> tuple[str, Path]:
    """(package name, parent folder of the extension) from this script's location."""
    extension = script.resolve().parents[2]
    return extension.name, extension.parent


def run_job(job_file: Path, started: float) -> int:
    """Build every entry of the job file; returns the process exit code."""
    job = json.loads(job_file.read_text(encoding="utf-8"))
    package, parent = _package(Path(__file__))
    if str(parent) not in sys.path:
        sys.path.insert(0, str(parent))
    root = importlib.import_module(package)
    root.register()
    writer = importlib.import_module(f"{package}.bridge.library.cache_blend_writer")
    provider_module = importlib.import_module(f"{package}.bridge.library.cache_sub_file_provider")
    data_path_module = importlib.import_module(f"{package}.core.domain.data_path")
    settings_module = importlib.import_module(f"{package}.core.infra.settings")
    vfs_module = importlib.import_module(f"{package}.core.vfs.directory_source")
    fs_module = importlib.import_module(f"{package}.core.vfs.layered_file_system")

    game_dir = Path(job["game_dir"])
    cache_root = Path(job["cache_root"])
    settings = settings_module.Settings(
        game_dir=game_dir, cache_dir=Path(job["cache_dir"]), preview_engine=str(job.get("preview_engine", "EEVEE"))
    )
    fs = fs_module.LayeredFileSystem([vfs_module.DirectorySource(game_dir, "game")])
    project = writer.make_project(settings, fs)
    provider = provider_module.CacheSubFileProvider(cache_root)
    textures = importlib.import_module(f"{package}.bridge.library.shared_textures").texture_root(cache_root)
    result_path = Path(job["result_path"])
    results: list[dict[str, Any]] = []
    startup = time.perf_counter() - started
    for entry in job["entries"]:
        data_path = data_path_module.DataPath.of(entry["data_path"])
        began = time.perf_counter()
        if job.get("skip_existing_previews") and Path(entry["out_path"]).with_suffix(".png").is_file():
            continue
        record: dict[str, Any] = {"data_path": entry["data_path"], "ok": False, "error": "", "issues": []}
        try:
            built = writer.write_cache_blend(
                data_path,
                fs,
                Path(entry["out_path"]),
                settings,
                previews=bool(job.get("previews", True)),
                sub_files=provider,
                project=project,
                textures=textures,
            )
            record.update(
                ok=True,
                blend_path=str(built.blend_path),
                preview_path=str(built.preview_path) if built.preview_path else "",
                issues=[[int(i.severity), i.code, i.message] for i in built.issues],
            )
        except Exception as exc:
            log.exception("library entry %s failed", data_path)
            record["error"] = f"{type(exc).__name__}: {exc}"
        record["seconds"] = time.perf_counter() - began
        results.append(record)
        _write_result(result_path, {"done": False, "startup_seconds": startup, "results": results})
    _write_result(result_path, {"done": True, "startup_seconds": startup, "results": results})
    return 0


def main(argv: list[str]) -> int:
    """Parse the arguments after ``--`` and run the job."""
    started = time.perf_counter()
    args = argv[argv.index("--") + 1 :] if "--" in argv else []
    if len(args) != 1:
        sys.stderr.write("usage: blender -b -P worker_main.py -- <job.json>\n")
        return 2
    return run_job(Path(args[0]), started)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
