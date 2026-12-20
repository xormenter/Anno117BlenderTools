"""PreviewNodeGroupFactory: shared preview node groups per family and the per-material preview tree."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import bpy

from ...core.library.cache_key import PREVIEW_SHADER_VERSION
from ...core.materials.material_schema import MaterialDescription, ParamKind, ParamSpec, SectionSpec, ShaderSchema
from ...core.materials.preview_semantics import PreviewFamily, PreviewSlots, preview_slots
from ...core.schema.field_spec import FieldKind
from ..properties.field_access import find_field, get_scalar, get_vector

if TYPE_CHECKING:
    from ...core.materials.shader_catalog import ShaderCatalog

log = logging.getLogger(__name__)

GROUP_VERSION = PREVIEW_SHADER_VERSION  # in the library cache key: built unit materials follow a change
_FULL_FAMILIES = frozenset({PreviewFamily.PBR, PreviewFamily.CLOTH})
_WHITE = (1.0, 1.0, 1.0, 1.0)
_TEX_SUFFIXES = ("tex", "mask", "map")

# (name, socket type, default). Shared by every family so the per-material wiring is uniform.
_INPUTS: tuple[tuple[str, str, Any], ...] = (
    ("Diffuse Color", "NodeSocketColor", _WHITE),
    ("Diffuse Tex", "NodeSocketColor", _WHITE),
    ("Diffuse Alpha", "NodeSocketFloat", 1.0),
    ("Use Alpha", "NodeSocketFloat", 0.0),
    ("Use Clip", "NodeSocketFloat", 0.0),
    ("Normal Tex", "NodeSocketColor", (0.5, 0.5, 1.0, 1.0)),
    ("Normal Alpha", "NodeSocketFloat", 0.5),
    ("Metal Tex", "NodeSocketColor", (0.0, 0.0, 0.0, 1.0)),
    ("Metal Alpha", "NodeSocketFloat", 1.0),
    ("Glow Tex", "NodeSocketColor", (0.0, 0.0, 0.0, 1.0)),
    ("Has Glow", "NodeSocketFloat", 0.0),
    ("Dye Mask", "NodeSocketColor", (0.0, 0.0, 0.0, 1.0)),
    ("Night", "NodeSocketFloat", 0.0),
    ("Player Color", "NodeSocketColor", _WHITE),
    ("Use Multi Dye", "NodeSocketFloat", 0.0),
    ("Dye Color A", "NodeSocketColor", _WHITE),
    ("Dye Color B", "NodeSocketColor", _WHITE),
    ("Use Dye B", "NodeSocketFloat", 0.0),
    ("Gloss Tex", "NodeSocketColor", (0.0, 0.0, 0.0, 1.0)),
    ("Use Gloss Tex", "NodeSocketFloat", 0.0),
    ("Gloss Factor", "NodeSocketFloat", 1.0),
    ("Opacity", "NodeSocketFloat", 1.0),
    ("Alpha Tex", "NodeSocketColor", _WHITE),
    ("Use Alpha Tex", "NodeSocketFloat", 0.0),
    ("AO Tex", "NodeSocketColor", _WHITE),
    ("Use Separate AO", "NodeSocketFloat", 0.0),
    ("Emissive Color", "NodeSocketColor", _WHITE),
    ("Use Glow", "NodeSocketFloat", 0.0),
    # UV rotation/flip also rotate the normal (ENABLE_UV_TRANSFORM); identity defaults
    ("UV Rotation", "NodeSocketFloat", 0.0),
    ("Flip U", "NodeSocketFloat", 0.0),
    ("Flip V", "NodeSocketFloat", 0.0),
)

# Inputs of the separate UV group. The UV lives in its own group (not an output of the preview group): the textures
# that feed the preview group sample it, and a group output feeding its own inputs is a dependency cycle (black).
_UV_INPUTS: tuple[tuple[str, str, Any], ...] = (
    ("UV Tiling", "NodeSocketVector", (1.0, 1.0, 1.0)),
    ("UV Offset", "NodeSocketVector", (0.0, 0.0, 0.0)),
    ("UV Rotation", "NodeSocketFloat", 0.0),
    ("Flip U", "NodeSocketFloat", 0.0),
    ("Flip V", "NodeSocketFloat", 0.0),
    ("Rotate Center", "NodeSocketFloat", 0.0),
    ("Scroll Speed", "NodeSocketFloat", 0.0),
    ("Scroll Time", "NodeSocketFloat", 0.0),
)
_UV_GROUP_PREFIX = "AnnoUVTransform_v"


def group_name(family: PreviewFamily) -> str:
    """Name of the node group of ``family`` (carries the version suffix)."""
    return f"AnnoPreview_{family.value}_v{GROUP_VERSION}"


def uv_group_name() -> str:
    """Name of the UV transform node group (carries the version suffix)."""
    return f"{_UV_GROUP_PREFIX}{GROUP_VERSION}"


_DYE_NODE_PREFIX = "AnnoDye"
_DYE_VEC_PREFIX = "AnnoDyeUV"
# Object custom property with the multi-dye palette column, read by an Attribute node: on the drawn object and on
# the empty instancing it (a sub-file / library instance); the two are added. Set via ``Object.anno.dye_variation``.
DYE_ATTRIBUTE = "anno_dye_variation"
# RGB node holding the player colour in a simple unit material (feedback/unit_materials.py)
PLAYER_COLOR_NODE = "AnnoPlayerColor"


@dataclass(frozen=True, slots=True)
class PreviewState:
    """Scene-wide preview inputs."""

    night: bool = False
    player_color: tuple[float, float, float] = (1.0, 1.0, 1.0)
    scroll_time: float = 0.0  # scene time in seconds (frame / fps), drives cTexScrollSpeed


class _Nodes:
    """Small helper to add and wire nodes of one tree."""

    def __init__(self, tree: bpy.types.NodeTree) -> None:
        self.tree = tree
        self._x = 0

    def add(self, idname: str, **props: Any) -> Any:
        node = self.tree.nodes.new(idname)
        node.location = (self._x, 0)
        self._x += 200
        for key, value in props.items():
            setattr(node, key, value)
        return node

    def link(self, src: Any, dst: Any) -> None:
        self.tree.links.new(src, dst)

    def math(self, op: str, *args: Any) -> Any:
        node = self.add("ShaderNodeMath", operation=op)
        for i, arg in enumerate(args):
            if isinstance(arg, bpy.types.NodeSocket):
                self.link(arg, node.inputs[i])
            else:
                node.inputs[i].default_value = float(arg)
        return node.outputs[0]

    def mix(self, blend: str, factor: Any, a: Any, b: Any) -> Any:
        node = self.add("ShaderNodeMix", data_type="RGBA", blend_type=blend)
        for index, value in ((0, factor), (6, a), (7, b)):
            if isinstance(value, bpy.types.NodeSocket):
                self.link(value, node.inputs[index])
            elif index == 0:
                node.inputs[index].default_value = float(value)
            else:
                node.inputs[index].default_value = value
        return node.outputs[2]


def flag(fields: Any, key: str, default: bool = False) -> bool:
    """Boolean value of the field ``key``; ``default`` when it is absent."""
    value = get_scalar(fields, key)
    return default if value is None else bool(value)


def scene_state() -> PreviewState:
    """Night/player colour of the current scene (defaults when the add-on's properties are not registered)."""
    scene = bpy.context.scene
    project = getattr(scene, "anno_project", None) if scene is not None else None
    if project is None:
        return PreviewState()
    color = tuple(float(c) for c in project.player_color)
    render = scene.render
    fps = float(render.fps) / float(render.fps_base or 1.0)
    return PreviewState(
        bool(project.night_preview),
        (color[0], color[1], color[2]),
        float(scene.frame_current) / max(fps, 1e-6),
    )


def apply_state(mat: bpy.types.Material, state: PreviewState) -> None:
    """Write night and player colour into the preview group node(s) of ``mat``."""
    tree = mat.node_tree
    if tree is None:
        return
    player = tree.nodes.get(PLAYER_COLOR_NODE)
    if player is not None:
        player.outputs[0].default_value = (*state.player_color, 1.0)
    for node in tree.nodes:
        if node.bl_idname != "ShaderNodeGroup" or node.node_tree is None:
            continue
        if node.node_tree.name.startswith("AnnoPreview_"):
            node.inputs["Night"].default_value = 1.0 if state.night else 0.0
            node.inputs["Player Color"].default_value = (*state.player_color, 1.0)
        elif node.node_tree.name.startswith(_UV_GROUP_PREFIX):
            node.inputs["Scroll Time"].default_value = state.scroll_time


def add_dye_palette(n: _Nodes, image: Any) -> dict[str, Any]:
    """Nodes sampling the multi-dye palette at the object's column; colour outputs by preview group input name."""
    image.colorspace_settings.name = "sRGB"  # the loader only marks diffuse as sRGB; the palette is colour
    # Column: the object's dye variation (+ its instancer's), u = (column mod width + 0.5) / width, per object in
    # one shared material. Row 0 is the top of the image (v near 1).
    width = float(max(1, image.size[0]))
    own = n.add("ShaderNodeAttribute", attribute_type="OBJECT", attribute_name=DYE_ATTRIBUTE)
    inst = n.add("ShaderNodeAttribute", attribute_type="INSTANCER", attribute_name=DYE_ATTRIBUTE)
    column = n.math("FLOORED_MODULO", n.math("ADD", own.outputs["Fac"], inst.outputs["Fac"]), width)
    u = n.math("DIVIDE", n.math("ADD", n.math("FLOOR", column), 0.5), width)
    colors: dict[str, Any] = {}
    for socket, v in (("Dye Color A", 0.75), ("Dye Color B", 0.25)):
        node = n.add("ShaderNodeTexImage", image=image, interpolation="Closest", extension="EXTEND")
        node.name = f"{_DYE_NODE_PREFIX}{socket[-1]}"
        node.location = (-600, -(1.0 - v) * 800 - 1400)
        # an unlinked Vector input means "use the mesh UVs", so the sample point is a linked node
        uv = n.add("ShaderNodeCombineXYZ")
        uv.name = f"{_DYE_VEC_PREFIX}{socket[-1]}"
        n.link(u, uv.inputs[0])
        uv.inputs[1].default_value = v
        n.link(uv.outputs[0], node.inputs["Vector"])
        colors[socket] = node.outputs["Color"]
    return colors


class PreviewNodeGroupFactory:
    """Creates the preview node groups and rebuilds the node tree of a generated material."""

    def __init__(self, catalog: ShaderCatalog | None = None) -> None:
        self.catalog = catalog

    # ----- groups -----

    def group_for(self, family: PreviewFamily) -> bpy.types.NodeTree:
        """The shared group of ``family``; created on first use, groups of other versions are removed."""
        name = group_name(family)
        for old in [g for g in bpy.data.node_groups if g.name.startswith(f"AnnoPreview_{family.value}_v")]:
            if old.name != name:
                bpy.data.node_groups.remove(old)
        existing = bpy.data.node_groups.get(name)
        if existing is not None:
            return existing
        tree = bpy.data.node_groups.new(name, "ShaderNodeTree")
        tree.use_fake_user = True
        self._fill_group(tree, family in _FULL_FAMILIES)
        return tree

    def uv_group(self) -> bpy.types.NodeTree:
        """The shared UV transform group; created on first use, groups of other versions are removed."""
        name = uv_group_name()
        for old in [g for g in bpy.data.node_groups if g.name.startswith(_UV_GROUP_PREFIX) and g.name != name]:
            bpy.data.node_groups.remove(old)
        existing = bpy.data.node_groups.get(name)
        if existing is not None:
            return existing
        tree = bpy.data.node_groups.new(name, "ShaderNodeTree")
        tree.use_fake_user = True
        iface = tree.interface
        for sock_name, sock_type, default in _UV_INPUTS:
            iface.new_socket(name=sock_name, in_out="INPUT", socket_type=sock_type).default_value = default
        iface.new_socket(name="UV", in_out="OUTPUT", socket_type="NodeSocketVector")
        n = _Nodes(tree)
        gin = n.add("NodeGroupInput")
        gout = n.add("NodeGroupOutput")
        self._build_uv_transform(n, gin.outputs, gout)
        return tree

    def _fill_group(self, tree: bpy.types.NodeTree, full: bool) -> None:
        iface = tree.interface
        for name, sock_type, default in _INPUTS:
            sock = iface.new_socket(name=name, in_out="INPUT", socket_type=sock_type)
            sock.default_value = default
        iface.new_socket(name="BSDF", in_out="OUTPUT", socket_type="NodeSocketShader")
        n = _Nodes(tree)
        gin = n.add("NodeGroupInput")
        gout = n.add("NodeGroupOutput")
        bsdf = n.add("ShaderNodeBsdfPrincipled")
        i = gin.outputs
        ang = n.math("RADIANS", i["UV Rotation"])
        sin_a = n.math("SINE", ang)
        cos_a = n.math("COSINE", ang)
        base = n.mix("MULTIPLY", 1.0, i["Diffuse Tex"], i["Diffuse Color"])
        # normal from RG, z rebuilt
        sep = n.add("ShaderNodeSeparateColor")
        n.link(i["Normal Tex"], sep.inputs[0])
        x = n.math("MULTIPLY_ADD", sep.outputs[0], 2.0, -1.0)
        y = n.math("MULTIPLY_ADD", sep.outputs[1], 2.0, -1.0)
        # ApplyUVTransformToNormalTS: flip, then rotate by -angle (no tiling)
        x = n.math("MULTIPLY", x, n.math("MULTIPLY_ADD", i["Flip U"], -2.0, 1.0))
        y = n.math("MULTIPLY", y, n.math("MULTIPLY_ADD", i["Flip V"], -2.0, 1.0))
        x, y = (
            n.math("ADD", n.math("MULTIPLY", x, cos_a), n.math("MULTIPLY", y, sin_a)),
            n.math("SUBTRACT", n.math("MULTIPLY", y, cos_a), n.math("MULTIPLY", x, sin_a)),
        )
        xx = n.math("MULTIPLY", x, x)
        sq = n.math("MULTIPLY_ADD", y, y, xx)
        rest = n.math("MAXIMUM", n.math("SUBTRACT", 1.0, sq), 0.0)
        z = n.math("SQRT", rest)
        comb = n.add("ShaderNodeCombineXYZ")
        n.link(x, comb.inputs[0])
        n.link(y, comb.inputs[1])
        n.link(z, comb.inputs[2])
        vm = n.add("ShaderNodeVectorMath", operation="MULTIPLY_ADD")
        n.link(comb.outputs[0], vm.inputs[0])
        vm.inputs[1].default_value = (0.5, 0.5, 0.5)
        vm.inputs[2].default_value = (0.5, 0.5, 0.5)
        nmap = n.add("ShaderNodeNormalMap", space="TANGENT")
        n.link(vm.outputs[0], nmap.inputs["Color"])
        n.link(nmap.outputs[0], bsdf.inputs["Normal"])
        if full:
            sepm = n.add("ShaderNodeSeparateColor")
            n.link(i["Metal Tex"], sepm.inputs[0])
            n.link(sepm.outputs[0], bsdf.inputs["Metallic"])
            # gloss: normal alpha, or the gloss texture's R when enabled; scaled by the gloss factor
            sepgl = n.add("ShaderNodeSeparateColor")
            n.link(i["Gloss Tex"], sepgl.inputs[0])
            gloss_diff = n.math("SUBTRACT", sepgl.outputs[0], i["Normal Alpha"])
            gloss = n.math("MULTIPLY_ADD", gloss_diff, i["Use Gloss Tex"], i["Normal Alpha"])
            gloss = n.math("MINIMUM", n.math("MULTIPLY", gloss, i["Gloss Factor"]), 1.0)
            n.link(n.math("SUBTRACT", 1.0, gloss), bsdf.inputs["Roughness"])
            # ambient occlusion: metal alpha, or the separate AO texture's R when enabled
            sepao = n.add("ShaderNodeSeparateColor")
            n.link(i["AO Tex"], sepao.inputs[0])
            ao_diff = n.math("SUBTRACT", sepao.outputs[0], i["Metal Alpha"])
            ao_val = n.math("MULTIPLY_ADD", ao_diff, i["Use Separate AO"], i["Metal Alpha"])
            ao = n.add("ShaderNodeCombineColor")
            for k in range(3):
                n.link(ao_val, ao.inputs[k])
            base = n.mix("MULTIPLY", 1.0, base, ao.outputs[0])
            sepd = n.add("ShaderNodeSeparateColor")
            n.link(i["Dye Mask"], sepd.inputs[0])
            # Mask R tints with the player colour, or with the first palette row when multi-dye is on;
            # mask G tints with the second palette row.
            dye_a = n.mix("MIX", i["Use Multi Dye"], i["Player Color"], i["Dye Color A"])
            tint = n.mix("MIX", sepd.outputs[0], _WHITE, dye_a)
            weight_b = n.math("MULTIPLY", sepd.outputs[1], i["Use Dye B"])
            tint = n.mix("MIX", weight_b, tint, i["Dye Color B"])
            base = n.mix("MULTIPLY", 1.0, base, tint)
            sepg = n.add("ShaderNodeSeparateColor")
            n.link(i["Glow Tex"], sepg.inputs[0])
            night_glow = n.math("MAXIMUM", sepg.outputs[0], n.math("MAXIMUM", sepg.outputs[1], sepg.outputs[2]))
            night_glow = n.math("MULTIPLY", night_glow, sep.outputs[2])
            night_glow = n.math("MULTIPLY", night_glow, i["Has Glow"])
            night_glow = n.math("MULTIPLY", night_glow, i["Night"])
            # always-on glow (GLOW_ENABLED): the normal's B channel scales the emissive colour
            glow_on = n.math("MULTIPLY", sep.outputs[2], i["Use Glow"])
            glow = n.math("MAXIMUM", night_glow, glow_on)
            n.link(n.mix("MULTIPLY", i["Use Glow"], base, i["Emissive Color"]), bsdf.inputs["Emission Color"])
            n.link(glow, bsdf.inputs["Emission Strength"])
        sepat = n.add("ShaderNodeSeparateColor")
        n.link(i["Alpha Tex"], sepat.inputs[0])
        tex_diff = n.math("SUBTRACT", sepat.outputs[0], i["Diffuse Alpha"])
        alpha = n.math("MULTIPLY_ADD", tex_diff, i["Use Alpha Tex"], i["Diffuse Alpha"])
        alpha = n.math("MULTIPLY_ADD", n.math("SUBTRACT", alpha, 1.0), i["Use Alpha"], 1.0)
        # alpha ref: the game discards pixels below a threshold instead of blending (ref value is an engine constant)
        clipped = n.math("GREATER_THAN", alpha, 0.5)
        alpha = n.math("MULTIPLY_ADD", n.math("SUBTRACT", clipped, alpha), i["Use Clip"], alpha)
        alpha = n.math("MULTIPLY", alpha, i["Opacity"])
        n.link(alpha, bsdf.inputs["Alpha"])
        n.link(base, bsdf.inputs["Base Color"])
        n.link(bsdf.outputs["BSDF"], gout.inputs[0])

    @staticmethod
    def _build_uv_transform(n: _Nodes, i: Any, gout: Any) -> None:
        """Build the UV math feeding the UV group's "UV" output.

        The game computes in DirectX UV space (V down); the importer stores Blender V as 1 - v. The transform is
        therefore done on (u, 1 - v) and converted back, so rotation, flip and offset signs match the game.
        Scroll adds speed * time to U before the transform (game: vertex TexCoord, then ApplyUVTransform).
        """
        uvmap = n.add("ShaderNodeUVMap")
        sepuv = n.add("ShaderNodeSeparateXYZ")
        n.link(uvmap.outputs[0], sepuv.inputs[0])
        u = n.math("ADD", sepuv.outputs[0], n.math("MULTIPLY", i["Scroll Speed"], i["Scroll Time"]))
        v = n.math("SUBTRACT", 1.0, sepuv.outputs[1])
        ang = n.math("RADIANS", i["UV Rotation"])
        sin_a = n.math("SINE", ang)
        cos_a = n.math("COSINE", ang)
        centre = n.math("MULTIPLY", i["Rotate Center"], 0.5)
        px = n.math("SUBTRACT", u, centre)
        py = n.math("SUBTRACT", v, centre)
        rx = n.math("ADD", n.math("SUBTRACT", n.math("MULTIPLY", px, cos_a), n.math("MULTIPLY", py, sin_a)), centre)
        ry = n.math("ADD", n.math("ADD", n.math("MULTIPLY", px, sin_a), n.math("MULTIPLY", py, cos_a)), centre)
        septile = n.add("ShaderNodeSeparateXYZ")
        n.link(i["UV Tiling"], septile.inputs[0])
        sepoff = n.add("ShaderNodeSeparateXYZ")
        n.link(i["UV Offset"], sepoff.inputs[0])
        sx = n.math("MULTIPLY", septile.outputs[0], n.math("MULTIPLY_ADD", i["Flip U"], -2.0, 1.0))
        sy = n.math("MULTIPLY", septile.outputs[1], n.math("MULTIPLY_ADD", i["Flip V"], -2.0, 1.0))
        fu = n.math("MULTIPLY_ADD", rx, sx, sepoff.outputs[0])
        fv = n.math("MULTIPLY_ADD", ry, sy, sepoff.outputs[1])
        comb = n.add("ShaderNodeCombineXYZ")
        n.link(fu, comb.inputs[0])
        n.link(n.math("SUBTRACT", 1.0, fv), comb.inputs[1])
        n.link(comb.outputs[0], gout.inputs["UV"])

    # ----- material tree -----

    def slots_for(self, mat: bpy.types.Material) -> PreviewSlots:
        """Preview slots of the material's shader; without a catalog the element's own texture fields are used."""
        fields = mat.anno.element.fields
        sid = get_scalar(fields, "ShaderID", -1)
        shader_id = int(sid) if sid is not None else -1
        schema = self.catalog.shader(shader_id) if self.catalog is not None else None
        if schema is None:
            params = tuple(
                ParamSpec(
                    str(f.name),
                    ParamKind.TEXTURE if str(f.name).lower().endswith(_TEX_SUFFIXES) else ParamKind.COLOR,
                )
                for f in fields
                if str(f.name).startswith("c") and FieldKind(f.kind) in (FieldKind.PATH, FieldKind.VECTOR)
            )
            desc = MaterialDescription("Fallback", "", (), (SectionSpec("Common", (), params),))
            schema = ShaderSchema(shader_id, "", ((desc, ()),))
        return preview_slots(schema)

    @staticmethod
    def _hook_multi_dye(n: _Nodes, grp: Any, fields: Any, slots: PreviewSlots, tex: Any) -> None:
        """Sample the multi-dye palette (columns = variation, rows = dye channel) once per mask channel."""
        palette = tex(slots.multi_dye_tex, 5) if flag(fields, "MULTI_DYE_ENABLED") else None
        if palette is None:
            return
        for socket, color in add_dye_palette(n, palette.image).items():
            n.link(color, grp.inputs[socket])
        n.tree.nodes.remove(palette)
        grp.inputs["Use Multi Dye"].default_value = 1.0
        channels = get_scalar(fields, "MULTI_DYE_CHANNEL_COUNT", 1) or 1
        grp.inputs["Use Dye B"].default_value = 1.0 if channels >= 2 else 0.0

    @staticmethod
    def _set_uv_inputs(grp: Any, uv: Any, fields: Any) -> None:
        """UV transform inputs from the material fields (only when ENABLE_UV_TRANSFORM) and the scroll speed."""
        speed = get_scalar(fields, "cTexScrollSpeed")
        if speed is not None:
            uv.inputs["Scroll Speed"].default_value = float(speed)
        if not flag(fields, "ENABLE_UV_TRANSFORM"):
            return

        def vec2(key: str, default: float) -> tuple[float, float, float]:
            raw = get_vector(fields, key)
            vals = [default if c is None else float(c) for c in (raw or [])[:2]]
            vals += [default] * (2 - len(vals))
            return (vals[0], vals[1], 0.0)

        tiling = vec2("cTexTiling", 1.0)
        uv.inputs["UV Tiling"].default_value = (tiling[0], tiling[1], 1.0)
        uv.inputs["UV Offset"].default_value = vec2("cTexOffset", 0.0)
        rotation = float(get_scalar(fields, "cTexRotation", 0.0) or 0.0)
        flip_u = 1.0 if flag(fields, "cTexFlipU") else 0.0
        flip_v = 1.0 if flag(fields, "cTexFlipV") else 0.0
        uv.inputs["Rotate Center"].default_value = 1.0 if flag(fields, "cTexRotateAboutCenter") else 0.0
        for node in (grp, uv):  # the preview group needs rotation/flip for the normal
            node.inputs["UV Rotation"].default_value = rotation
            node.inputs["Flip U"].default_value = flip_u
            node.inputs["Flip V"].default_value = flip_v

    def rebuild(self, mat: bpy.types.Material, state: PreviewState | None = None) -> None:
        """(Re)build the preview tree of ``mat`` from its stored element; ``state`` defaults to the scene's."""
        state = state if state is not None else scene_state()
        slots = self.slots_for(mat)
        fields = mat.anno.element.fields
        if mat.node_tree is None:
            mat.use_nodes = True
        tree = mat.node_tree
        tree.nodes.clear()
        n = _Nodes(tree)
        out = n.add("ShaderNodeOutputMaterial")
        grp = n.add("ShaderNodeGroup")
        grp.node_tree = self.group_for(slots.family)
        n.link(grp.outputs["BSDF"], out.inputs["Surface"])
        out.location = (400, 0)
        grp.location = (150, 0)
        uv = n.add("ShaderNodeGroup")
        uv.node_tree = self.uv_group()
        uv.location = (-600, 200)
        uv.label = "UV Transform"

        def tex(param: str | None, row: int) -> Any:
            item = find_field(fields, param) if param else None
            if item is None or item.image is None:
                return None
            node = n.add("ShaderNodeTexImage", image=item.image)
            node.location = (-300, -row * 280)
            n.link(uv.outputs["UV"], node.inputs["Vector"])
            return node

        def hook(node: Any, color_in: str, alpha_in: str | None = None) -> None:
            if node is None:
                return
            n.link(node.outputs["Color"], grp.inputs[color_in])
            if alpha_in:
                n.link(node.outputs["Alpha"], grp.inputs[alpha_in])

        self._set_uv_inputs(grp, uv, fields)
        diffuse = tex(slots.diffuse_tex, 0)
        hook(diffuse, "Diffuse Tex", "Diffuse Alpha")
        blended = flag(fields, "ALPHA_BLEND_ENABLED") or flag(fields, "cAlphaBlendEnabled")
        # The game alpha-tests diffuse alpha on model_pbr, plants and cloth (USE_ALPHA_REF / AlphaTest in their .fx,
        # see preview_semantics alpha_mode); ALPHA_BLEND_ENABLED blends with it instead of clipping.
        use_alpha = slots.alpha_mode != "OPAQUE" or blended
        grp.inputs["Use Alpha"].default_value = 1.0 if use_alpha and diffuse is not None else 0.0
        grp.inputs["Use Clip"].default_value = 0.0 if blended else 1.0
        hook(tex(slots.normal_tex, 1), "Normal Tex", "Normal Alpha")
        hook(tex(slots.metal_tex, 2), "Metal Tex", "Metal Alpha")
        glow = tex(slots.night_glow_tex, 3)
        hook(glow, "Glow Tex")
        grp.inputs["Has Glow"].default_value = 0.0 if glow is None else 1.0
        if flag(fields, "DYE_MASK_ENABLED", True):
            hook(tex(slots.dye_mask_tex, 4), "Dye Mask")
            self._hook_multi_dye(n, grp, fields, slots, tex)
        if flag(fields, "GLOSS_TEX_ENABLED"):
            gloss_tex = tex(slots.gloss_tex, 6)
            hook(gloss_tex, "Gloss Tex")
            grp.inputs["Use Gloss Tex"].default_value = 0.0 if gloss_tex is None else 1.0
        gloss_factor = get_scalar(fields, "cGlossinessFactor")
        if gloss_factor is not None:
            grp.inputs["Gloss Factor"].default_value = float(gloss_factor)
        if flag(fields, "SEPARATE_AO_TEXTURE"):
            ao_tex = tex(slots.separate_ao_tex, 7)
            hook(ao_tex, "AO Tex")
            grp.inputs["Use Separate AO"].default_value = 0.0 if ao_tex is None else 1.0
        if flag(fields, "ALPHA_TEXTURE_ENABLED"):
            alpha_tex = tex(slots.alpha_tex, 8)
            hook(alpha_tex, "Alpha Tex")
            grp.inputs["Use Alpha Tex"].default_value = 0.0 if alpha_tex is None else 1.0
        opacity = 1.0
        # The game ignores the opacity of solid materials: many that render fine there have cOpacity 0.
        if blended or slots.family in (PreviewFamily.DECAL, PreviewFamily.WATER):
            for key in ("cOpacity", "cDiffuseOpacity"):
                value = get_scalar(fields, key)
                if value is not None:
                    opacity *= float(value)
        grp.inputs["Opacity"].default_value = max(0.0, min(1.0, opacity))
        if flag(fields, "GLOW_ENABLED"):
            grp.inputs["Use Glow"].default_value = 1.0
            emissive = get_vector(fields, "cEmissiveColor")
            if emissive:
                rgb = [1.0 if c is None else float(c) for c in emissive[:3]]
                grp.inputs["Emissive Color"].default_value = (*rgb, 1.0)
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "BLENDED" if blended else "DITHERED"
        color = get_vector(fields, slots.diffuse_color) if slots.diffuse_color else None
        if color:
            rgb = [1.0 if c is None else float(c) for c in color[:3]]
            grp.inputs["Diffuse Color"].default_value = (*rgb, 1.0)
        apply_state(mat, state)
