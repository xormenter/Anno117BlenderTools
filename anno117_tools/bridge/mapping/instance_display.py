"""How a FILE Empty that instances a sub-file is drawn."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .. import kinds

if TYPE_CHECKING:
    from bpy.types import Collection, Object

# Blender draws an instancer's axes too; at the default 1 m, many small props bury the model under lines.
INSTANCE_DISPLAY_SIZE = 0.01


def show_instance(obj: Object, collection: Collection) -> None:
    """Make ``obj`` instance ``collection`` with barely visible axes (display only, the transform is untouched)."""
    obj.instance_type = "COLLECTION"
    obj.instance_collection = collection
    obj.empty_display_type = "PLAIN_AXES"
    obj.empty_display_size = INSTANCE_DISPLAY_SIZE


def hide_helper_empties(collection: Collection) -> None:
    """Instances draw the Empties of their collection: hide all but nested instances and missing-file cubes."""
    for obj in collection.all_objects:
        if obj.type == "EMPTY" and obj.instance_type != "COLLECTION" and obj.anno.kind != kinds.FILE:
            obj.hide_viewport = True
