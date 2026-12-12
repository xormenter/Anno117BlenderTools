"""Shared texture blends: one small .blend per game texture, linked by every cache blend that uses it.

A cache blend used to hold its own Image of every texture it uses, so a scene linking many entries loaded (and
uploaded to the GPU) the same game texture once per entry: the forum's feedback preview had 920 images for 384
files. Now the build writes each texture once to ``<cache_root>/tex/<converter version>/<data path folders>/
<file>.<colour space>.<alpha>.blend`` and the entry links it, so Blender loads it once per session.

The texture blend only references the game's file (like the Image before), so a changed texture needs no new texture
blend: the entries that use it are rebuilt through their cache key (texture file hashes) and the pixels are read from
the file. The converter version in the folder keeps texture blends of other add-on epochs apart. An image that
cannot be shared stays local to its entry, as before.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable
from pathlib import Path

import bpy

from ...core.domain.data_path import DataPath
from ...core.library.cache_key import CONVERTER_VERSION
from ..materials.image_loader import is_placeholder

log = logging.getLogger(__name__)

TEXTURE_FOLDER = "tex"


def texture_root(cache_root: Path) -> Path:
    """Folder of the shared texture blends of a cache root."""
    return cache_root / TEXTURE_FOLDER / CONVERTER_VERSION


def _tag(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower()) or "none"


def texture_blend_path(root: Path, image: bpy.types.Image, real: Path) -> Path:
    """Where the shared blend of ``image`` (game file ``real``) lives below ``root``."""
    folders = DataPath.of(str(image.anno.data_path)).key.split("/")[:-1]
    name = f"{real.name}.{_tag(image.colorspace_settings.name)}.{_tag(image.alpha_mode)}.blend"
    return root.joinpath(*folders, name)


def _shareable(image: bpy.types.Image) -> Path | None:
    """The game file of a local, file-backed image, else None."""
    if image.library is not None or image.source != "FILE" or image.packed_file is not None:
        return None
    if not image.filepath or not str(image.anno.data_path) or is_placeholder(image):
        return None
    real = Path(bpy.path.abspath(image.filepath))
    return real if real.is_file() else None


def _write(image: bpy.types.Image, blend: Path) -> None:
    """Write ``image`` alone to ``blend`` (temp file, then rename: parallel workers may write the same texture)."""
    blend.parent.mkdir(parents=True, exist_ok=True)
    temp = blend.with_name(f"{blend.stem}.{os.getpid()}.tmp.blend")
    bpy.data.libraries.write(str(temp), {image}, fake_user=True, path_remap="RELATIVE_ALL")
    temp.replace(blend)


def _link(blend: Path) -> bpy.types.Image | None:
    with bpy.data.libraries.load(str(blend), link=True) as (src, dst):
        dst.images = list(src.images)[:1]
    linked = [i for i in dst.images if i is not None]
    return linked[0] if linked else None


def _same_file(path: str, real: Path) -> bool:
    return os.path.normcase(os.path.realpath(path)) == os.path.normcase(os.path.realpath(real))


def share_images(images: Iterable[bpy.types.Image], root: Path) -> int:
    """Replace each local file image by the linked image of its shared texture blend; returns the count.

    Never raises: an image that fails stays local (logged).
    """
    shared = 0
    for image in list(images):
        try:
            real = _shareable(image)
            if real is None:
                continue
            blend = texture_blend_path(root, image, real)
            if not blend.is_file():
                _write(image, blend)
            linked = _link(blend)
            if linked is None or not _same_file(bpy.path.abspath(linked.filepath, library=linked.library), real):
                log.warning("shared texture %s does not hold %s: kept local", blend, real)
                continue
            image.user_remap(linked)
            shared += 1
        except Exception:
            log.exception("could not share texture %s (%s): kept local", image.name, image.filepath)
    return shared
