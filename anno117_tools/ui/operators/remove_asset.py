"""anno.remove_asset: delete an asset completely (objects, preview actors, collection and orphaned data)."""

from __future__ import annotations

import logging
from typing import Any

import bpy

from ...bridge.error_log import report_error
from ...bridge.feedback import actor_builder
from ...bridge.incidents import incident_preview
from ..panels.panel_helpers import find_asset_root

log = logging.getLogger(__name__)

REGISTER_PRIORITY = 30

# object.data kinds whose datablocks may be orphaned once their objects are gone
_DATA_COLLECTIONS = ("meshes", "curves", "armatures", "lights")


def _descendants(root: Any) -> list[Any]:
    """``root`` and every object below it (children, grandchildren, ...)."""
    found: list[Any] = []
    stack = [root]
    seen: set[int] = set()
    while stack:
        obj = stack.pop()
        ptr = obj.as_pointer()
        if ptr in seen:
            continue
        seen.add(ptr)
        found.append(obj)
        stack.extend(obj.children)
    return found


def _owned_data(objects: list[Any]) -> list[Any]:
    """Datablocks used by ``objects``: object data, materials, images, actions and node groups."""
    data: dict[int, Any] = {}

    def add(block: Any) -> None:
        if block is not None:
            data[block.as_pointer()] = block

    for obj in objects:
        add(obj.data)
        for slot in getattr(obj, "material_slots", ()):
            material = slot.material
            add(material)
            tree = getattr(material, "node_tree", None)
            if tree is not None:
                for node in tree.nodes:
                    add(getattr(node, "image", None))
                    add(getattr(node, "node_tree", None))
        anim = obj.animation_data
        if anim is not None:
            add(anim.action)
            for track in anim.nla_tracks:
                for strip in track.strips:
                    add(strip.action)
        anim = getattr(obj.data, "animation_data", None)
        if anim is not None:
            add(anim.action)
    return list(data.values())


class ANNO_OT_remove_asset(bpy.types.Operator):
    bl_idname = "anno.remove_asset"
    bl_label = "Remove Asset"
    bl_description = (
        "Delete the whole asset: all its objects (info, feedback, particles, dummies, models), the feedback preview "
        "actors and incident preview, its collection and every mesh, material, image and action nothing else uses"
    )
    bl_options = {"REGISTER", "UNDO"}  # noqa: RUF012

    @classmethod
    def poll(cls, context: Any) -> bool:
        return find_asset_root(getattr(context, "active_object", None)) is not None

    def invoke(self, context: Any, event: Any) -> set[str]:
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context: Any) -> set[str]:
        try:
            root = find_asset_root(getattr(context, "active_object", None))
            if root is None:
                return {"CANCELLED"}
            name = root.name
            collections = list(root.users_collection)
            actor_builder.clear(root)  # the preview actors live in a separate collection
            incident_preview.clear(root)  # so does the incident preview
            objects = _descendants(root)
            data = _owned_data(objects)
            bpy.data.batch_remove(objects)
            bpy.data.batch_remove([d for d in data if d.users == 0])
            for collection in collections:
                if collection is not context.scene.collection and not collection.objects and not collection.children:
                    bpy.data.collections.remove(collection)
            self.report({"INFO"}, f"Removed asset {name} ({len(objects)} objects)")
            return {"FINISHED"}
        except Exception:
            report_error("removing the asset failed", logger=log)
            self.report({"ERROR"}, "Could not remove the asset (see log)")
            return {"CANCELLED"}


BPY_CLASSES = (ANNO_OT_remove_asset,)
