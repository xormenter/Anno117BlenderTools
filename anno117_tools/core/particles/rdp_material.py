"""RdpMaterial: the preview-relevant fields of one ``Materials/Material`` of an ``.rdp``."""

from __future__ import annotations

from dataclasses import dataclass

from .rdp_node import RdpNode


def _float(node: RdpNode, tag: str, default: float = 0.0) -> float:
    child = node.child(tag)
    try:
        return float(child.text) if child is not None and child.text is not None else default
    except ValueError:
        return default


def _text(node: RdpNode, tag: str) -> str:
    child = node.child(tag)
    return child.text.strip() if child is not None and child.text is not None else ""


@dataclass(frozen=True, slots=True)
class RdpMaterial:
    """``crop`` is (u, v, width, height) in texture space with v down, from ``cropUVWH`` x, y, z, w."""

    texture: str = ""
    view_aligned: int = 1
    additive: bool = False
    color_boost: float = 0.0
    order: int = 0
    movie_fps: float = 0.0
    crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    refractive: bool = False  # bends the picture behind it (heat haze); the sprite itself is not drawn
    ramp: str = ""  # emissive (else albedo) colour ramp; the texture's green channel indexes it

    @staticmethod
    def of(node: RdpNode, fallback_texture: str = "") -> RdpMaterial:
        crop = (0.0, 0.0, 1.0, 1.0)
        box = node.child("cropUVWH")
        if box is not None:
            crop = (_float(box, "x"), _float(box, "y"), _float(box, "z", 1.0), _float(box, "w", 1.0))
        return RdpMaterial(
            texture=_text(node, "MovieTexPath") or fallback_texture,
            view_aligned=int(_float(node, "ViewAligned", 1.0)),
            additive=_float(node, "Additive") != 0.0,
            refractive=_float(node, "Refractive") != 0.0,
            color_boost=_float(node, "ColorBoost"),
            order=int(_float(node, "Order")),
            movie_fps=_float(node, "MovieFPS"),
            crop=crop,
            ramp=_text(node, "EmissiveRampPath") or _text(node, "AlbedoRampPath"),
        )
