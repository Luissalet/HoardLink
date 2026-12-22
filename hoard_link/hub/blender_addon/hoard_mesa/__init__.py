"""The Mesa inside Blender: the family's tray and recent things in the sidebar, a print check over the mesh, and Faustus
working apart on what is chosen. It is installed by the Hub (``/blender``) in the Blender versions of this computer."""

bl_info = {"name": "Mesa", "author": "Luissalet", "version": (1, 0, 0), "blender": (3, 6, 0), "location": "View3D > Sidebar > Mesa",
           "description": "The things of your apps in the scene, and back", "category": "3D View"}

import bpy

from . import branch, core, pieces, printing, send, shelf, ui

PARTS = (ui, pieces, printing, branch, shelf)


def register():
    core.S.__init__()
    core.begin()
    for part in PARTS:
        part.begin()


def unregister():
    core.finish()
    for part in reversed(PARTS):
        part.finish()


__all__ = ["bpy", "send", "register", "unregister"]
