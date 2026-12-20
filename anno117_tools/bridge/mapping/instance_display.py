"""How a FILE Empty that instances a sub-file is drawn."""

from __future__ import annotations

from typing import TYPE_CHECKING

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
