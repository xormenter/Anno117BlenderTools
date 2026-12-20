"""ANNO_PT_element: the element of the active object, by kind."""

from __future__ import annotations

import logging
from typing import Any

import bpy

from ...bridge import kinds
from ...bridge.error_log import report_error
from ...bridge.feedback.dummy_usages import dummy_usages
from ...bridge.feedback.feedback_nodes import find_feedback_group, sub_nodes
from ...bridge.mapping.condition_state import VISIBILITY, active_of, conditions_of, winners
from .catalog_access import catalogs
from .catalog_widgets import draw_catalogs
from .field_drawer import draw_element, draw_sub_elements
from .panel_helpers import active_element_object, draw_condition_match, draw_operator, panel_services
from .state_panel import draw_visible_in

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 50
_TRANSFORMER_LIST = "Transformer"


def transformer_indices(data: Any) -> list[int]:
    """Indices into ``data.sub_elements`` of the top-level Transformer items, in order."""
    return [i for i, sub in enumerate(data.sub_elements) if sub.list_key == _TRANSFORMER_LIST and int(sub.parent) == -1]


def draw_transformers(layout: Any, obj: Any, conditions: Any) -> None:
    """List of transformers: green when it applies under the asset's active condition state, driver marked."""
    indices = transformer_indices(obj.anno.element)
    if not indices:
        return
    box = layout.box()
    box.label(text="Transformers")
    active = active_of(obj)
    active_positions = set(winners(obj.anno.element, active).values())
    for position, index in enumerate(indices):
        sub = obj.anno.element.sub_elements[index]
        mask = conditions_of(sub)
        names = ", ".join(name for _bit, name in conditions.bits(mask)) if mask else "always"
        text = f"{position}: {sub.spec}  [{names}]" + ("  (active)" if position in active_positions else "")
        drives = position in active_positions if sub.spec != VISIBILITY else None
        draw_condition_match(box, str(sub.spec), mask, active, conditions, text=text, drives=drives)
    if active:
        draw_operator(box, "anno.create_state_orientation", text="Add Transform for This State", icon="ADD")


def draw_lods(layout: Any, obj: Any) -> None:
    """LOD list (picking a row loads and shows that level) and the Export Mesh button."""
    model = obj.anno.model
    box = layout.box()
    box.label(text="LODs (click to show)")
    box.template_list("ANNO_UL_lods", "", model, "lods", model, "lod_index", rows=3)
    draw_operator(box, "anno.export_mesh", text="Export Mesh...", icon="EXPORT")


def draw_dummy_usages(layout: Any, obj: Any) -> None:
    """ "Used by" rows of a dummy: every feedback step field naming it, each with a jump button."""
    group = find_feedback_group(obj)
    if group is None:
        return
    usages = dummy_usages(sub_nodes(group.anno.element.sub_elements), str(obj.name))
    if not usages:
        return
    box = layout.box()
    box.label(text="Used by (in Anno Animation > Feedback)")
    for usage in usages:
        row = box.row(align=True)
        row.label(text=usage.label)
        draw_operator(
            row,
            "anno.feedback_select_step",
            text="",
            icon="RESTRICT_SELECT_OFF",
            config=usage.config,
            loop=usage.loop,
            step=usage.step,
        )


def kind_title(kind: str) -> str:
    """``"FEEDBACK_GROUP"`` -> ``"Feedback Group"``."""
    return kind.replace("_", " ").title()


class ANNO_PT_element(bpy.types.Panel):
    bl_idname = "ANNO_PT_element"
    bl_label = "Element"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Anno"
    bl_order = 20

    @classmethod
    def poll(cls, context: Any) -> bool:
        """Shown for an active object with an Anno kind."""
        return active_element_object(context) is not None

    def draw_header_preset(self, context: Any) -> None:
        """The element's kind, right-aligned in the header ("Element      Dummy")."""
        try:
            obj = active_element_object(context)
            if obj is not None:
                self.layout.label(text=kind_title(str(obj.anno.kind)))
        except Exception:
            report_error("element panel header failed to draw", once=True, logger=log)

    def draw(self, context: Any) -> None:
        """Fields (minus the mapper's native fields), transformers, LODs, FILE data path, sub-elements."""
        layout = self.layout
        obj = active_element_object(context)
        if obj is None:
            return
        try:
            draw_catalogs(layout, context, "sequences", "conditions")
            services = panel_services(context)
            data = obj.anno.element
            kind = str(obj.anno.kind)
            layout.label(text=f"{kind}: {data.spec}")
            if not data.spec:
                return
            spec = services.registry.spec(str(data.spec))
            hidden = frozenset(services.mappers.get(spec.name).native_fields)
            draw_element(layout, data, spec, hidden=hidden, registry=services.registry, conditions=services.conditions)
            draw_transformers(layout, obj, services.conditions)
            draw_visible_in(layout, obj, catalogs(context).sequences)
            if kind in (kinds.ASSET, kinds.MODEL, kinds.CLOTH, kinds.FILE):
                layout.prop(obj.anno, "dye_variation")
            if kind in (kinds.MODEL, kinds.CLOTH):
                draw_lods(layout, obj)
            if kind == kinds.DUMMY:
                draw_dummy_usages(layout, obj)
            if kind == kinds.FILE:
                row = layout.row(align=True)
                draw_operator(row, "anno.edit_subfile", text="Edit Sub-file", icon="GREASEPENCIL")
                draw_operator(row, "anno.edit_subfile_copy", text="Edit a Copy", icon="DUPLICATE")
                draw_operator(layout, "anno.make_real", text="Make Instance Real", icon="OUTLINER_OB_GROUP_INSTANCE")
            draw_sub_elements(
                layout,
                data,
                services.registry,
                hidden=hidden,
                conditions=services.conditions,
                dedicated=frozenset({"SEQUENCE"}),
            )
        except Exception:
            report_error("element panel failed to draw", once=True, logger=log)
            layout.label(text="Element panel failed, see the log", icon="ERROR")


BPY_CLASSES = (ANNO_PT_element,)
