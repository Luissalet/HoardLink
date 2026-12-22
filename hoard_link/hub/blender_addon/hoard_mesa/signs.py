"""What tells one state of an object from another, part by part: its surface, its place, its modifiers and its materials. The
open Blender and the one that works apart sign the same way, so they can tell who changed what."""

from __future__ import annotations

import hashlib
import json

import bpy
import numpy as np

PARTS = ("mesh", "place", "modifiers", "materials")


def _short(value):
    return hashlib.sha1(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def _plain(value):
    if isinstance(value, float):
        return round(value, 5)
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, bpy.types.ID):
        return (value.get("hoard_of") if hasattr(value, "get") else None) or value.name
    if isinstance(value, set):
        return sorted(value)
    try:
        return [_plain(v) for v in value]
    except TypeError:
        return type(value).__name__


def settings(item):
    out = {}
    for prop in item.bl_rna.properties:
        if prop.is_readonly or prop.identifier in ("rna_type", "is_active", "show_expanded", "execution_time", "persistent_uid", "use_pin_to_last"):
            continue
        try:
            out[prop.identifier] = _plain(getattr(item, prop.identifier))
        except (AttributeError, TypeError, ValueError):
            continue
    return out


def _surface(obj):
    data = obj.data
    if obj.type != "MESH":
        return _short([type(data).__name__, settings(data) if data is not None else None]) if data is not None else ""
    said = hashlib.sha1(b"%d %d %d" % (len(data.vertices), len(data.edges), len(data.polygons)))
    for collection, field, count, kind in ((data.vertices, "co", 3, np.float32), (data.loops, "vertex_index", 1, np.int32), (data.polygons, "material_index", 1, np.int32)):
        values = np.empty(len(collection) * count, dtype=kind)
        collection.foreach_get(field, values)
        said.update((np.round(values, 5) if kind is np.float32 else values).tobytes())
    for layer in data.uv_layers:
        values = np.empty(len(layer.data) * 2, dtype=np.float32)
        layer.data.foreach_get("uv", values)
        said.update(np.round(values, 5).tobytes())
    said.update(json.dumps([g.name for g in obj.vertex_groups]).encode("utf-8"))
    return said.hexdigest()[:16]


def material(m):
    if m is None:
        return ""
    nodes = []
    if m.node_tree:
        for n in m.node_tree.nodes:
            nodes.append([n.bl_idname, [_plain(getattr(s, "default_value", None)) for s in n.inputs], getattr(getattr(n, "image", None), "name", None)])
        nodes.append(sorted("%s.%s>%s.%s" % (k.from_node.bl_idname, k.from_socket.identifier, k.to_node.bl_idname, k.to_socket.identifier) for k in m.node_tree.links))
    return _short([nodes, _plain(m.diffuse_color)])


def sign(obj):
    place = [[round(float(v), 5) + 0.0 for v in row] for row in obj.matrix_world]
    return {"mesh": _surface(obj), "place": _short(place),
            "modifiers": _short([[m.type, m.name, settings(m), {k: _plain(m[k]) for k in m.keys()} if hasattr(m, "keys") and m.type == "NODES" else None] for m in obj.modifiers]),
            "materials": _short([material(s.material) for s in obj.material_slots])}


def differ(a, b):
    return [p for p in PARTS if a.get(p) != b.get(p)]


def counts(obj):
    data = obj.data
    return [len(data.vertices), len(data.polygons)] if obj.type == "MESH" else [0, 0]


def size(obj):
    return [round(float(v), 6) for v in obj.dimensions]
