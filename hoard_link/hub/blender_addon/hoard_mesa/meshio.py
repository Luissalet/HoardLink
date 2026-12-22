"""Mesh files read and written with numpy alone, in millimetres with Z up. No bpy: it runs in any thread."""

from __future__ import annotations

import re
import struct
import zipfile
import zlib
from xml.etree import ElementTree

import numpy as np

UNITS_MM = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}
CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
MATERIAL = "http://schemas.microsoft.com/3dmanufacturing/material/2015/02"
PRODUCTION = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"


class Part:
    """One body: ``vertices`` (n, 3), ``faces`` (m, 3) and, when it has them, ``colours`` (names and #rrggbb) with the one of each face."""

    def __init__(self, name, vertices, faces, colours=None, face_colour=None):
        self.name = name
        self.vertices = np.asarray(vertices, dtype=np.float32).reshape(-1, 3)
        self.faces = np.asarray(faces, dtype=np.int32).reshape(-1, 3)
        self.colours = list(colours or [])
        self.face_colour = None if face_colour is None else np.asarray(face_colour, dtype=np.int32)


def welded(vertices, faces, tolerance=1e-4):
    """The same surface with one vertex per place, without the triangles that lose their area on the way."""
    if not len(vertices):
        return vertices, faces, np.arange(len(faces))
    grid = np.round(np.asarray(vertices, dtype=np.float64) / tolerance).astype(np.int64)
    low = grid.min(axis=0)
    span = grid.max(axis=0) - low + 1
    if float(span[0]) * float(span[1]) * float(span[2]) < 9e18:
        rel = grid - low
        key = (rel[:, 0] * span[1] + rel[:, 1]) * span[2] + rel[:, 2]
        _, first, inverse = np.unique(key, return_index=True, return_inverse=True)
    else:
        _, first, inverse = np.unique(grid, axis=0, return_index=True, return_inverse=True)
    order = np.argsort(first, kind="stable")            # keep the order of the file: names and weights follow it
    rank = np.empty_like(order)
    rank[order] = np.arange(len(order))
    faces = rank[inverse.reshape(-1)][faces]
    whole = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])
    return np.asarray(vertices)[first[order]], faces[whole].astype(np.int32), np.flatnonzero(whole)


# ---------------------------------------------------------------------------------------------------------------- STL
_STL = np.dtype([("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("extra", "<u2")])


def read_stl(path):
    with open(path, "rb") as fh:
        data = fh.read()
    count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else -1
    if count >= 0 and len(data) >= 84 + count * 50 and not (data[:5].lower() == b"solid" and len(data) != 84 + count * 50):
        corners = np.frombuffer(data, dtype=_STL, count=count, offset=84)["corners"].reshape(-1, 3)
    else:
        found = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
        corners = np.array(found, dtype=np.float64).astype(np.float32).reshape(-1, 3)
    corners = corners[:len(corners) // 3 * 3]
    if not len(corners):
        raise ValueError("the STL has no triangles")
    vertices, faces, _ = welded(corners, np.arange(len(corners), dtype=np.int64).reshape(-1, 3))
    return [Part("", vertices, faces)]


def write_stl(path, parts):
    corners = np.concatenate([p.vertices[p.faces] for p in parts]).astype("<f4")
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    rows = np.zeros(len(corners), dtype=_STL)
    rows["normal"] = np.divide(normals, length, out=np.zeros_like(normals), where=length > 0)
    rows["corners"] = corners
    with open(path, "wb") as fh:
        fh.write(b"\0" * 80 + struct.pack("<I", len(rows)))
        fh.write(rows.tobytes())


# ---------------------------------------------------------------------------------------------------------------- 3MF
def _tag(name, space=CORE):
    return "{%s}%s" % (space, name)


def _matrix(text):
    m = np.eye(4)
    if text:
        v = [float(x) for x in text.split()]
        if len(v) == 12:
            m[:3, :3] = np.array(v[:9]).reshape(3, 3).T
            m[:3, 3] = v[9:]
    return m


def _colour(text):
    text = str(text or "").strip().lstrip("#")
    return "#" + text[:6].lower() if re.fullmatch(r"[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", text) else "#cccccc"


def read_3mf(path):
    """Every body the build places, with the colours of its base materials or colour groups."""
    with zipfile.ZipFile(path) as z:
        names = {n.lower().lstrip("/"): n for n in z.namelist()}
        main = names.get("3d/3dmodel.model") or next((n for k, n in names.items() if k.endswith(".model")), None)
        if main is None:
            raise ValueError("the 3MF has no model")
        docs = {}

        def doc(name):
            key = name.lstrip("/").lower()
            if key not in docs:
                docs[key] = ElementTree.fromstring(z.read(names[key]))
            return docs[key]

        parts = []

        def groups(root):
            out = {}
            for g in root.iter(_tag("basematerials")):
                out[g.get("id")] = [(b.get("name") or "", _colour(b.get("displaycolor"))) for b in g]
            for g in root.iter(_tag("colorgroup", MATERIAL)):
                out[g.get("id")] = [("", _colour(c.get("color"))) for c in g]
            return out

        def place(file, ident, matrix, scale, label, depth=0):
            root = doc(file)
            node = next((o for o in root.iter(_tag("object")) if o.get("id") == ident), None)
            if node is None or depth > 16:
                return
            name = node.get("name") or label
            mesh = node.find(_tag("mesh"))
            if mesh is not None and node.get("type", "model") in ("model", "solidsupport", "other"):
                body = _read_mesh(node, mesh, groups(root), matrix, scale, name)
                if body is not None:
                    parts.append(body)
            for c in node.iter(_tag("component")):
                place(c.get(_tag("path", PRODUCTION)) or file, c.get("objectid"), matrix @ _matrix(c.get("transform")), scale, name, depth + 1)

        root = doc(main)
        scale = UNITS_MM.get(root.get("unit") or "millimeter", 1.0)
        items = [i for i in root.iter(_tag("item"))]
        for i in items:
            place(i.get(_tag("path", PRODUCTION)) or main, i.get("objectid"), _matrix(i.get("transform")), scale, "")
        if not parts:
            for o in root.iter(_tag("object")):
                place(main, o.get("id"), np.eye(4), scale, "")
    if not parts:
        raise ValueError("the 3MF has no mesh")
    return parts


def _read_mesh(node, mesh, known, matrix, scale, name):
    vs, ts = mesh.find(_tag("vertices")), mesh.find(_tag("triangles"))
    if vs is None or ts is None or not len(ts):
        return None
    vertices = np.array([(v.get("x"), v.get("y"), v.get("z")) for v in vs], dtype=np.float64)
    faces = np.array([(t.get("v1"), t.get("v2"), t.get("v3")) for t in ts], dtype=np.int64)
    vertices = (vertices @ matrix[:3, :3].T + matrix[:3, 3]) * scale
    if np.linalg.det(matrix[:3, :3]) < 0:
        faces = faces[:, ::-1]
    colours, seen, chosen = [], {}, np.zeros(len(faces), dtype=np.int32)
    default = (node.get("pid"), node.get("pindex") or "0")
    for i, t in enumerate(ts):
        pid, index = (t.get("pid"), t.get("p1") or "0") if t.get("pid") else (default[0], t.get("p1") or default[1])
        group = known.get(pid)
        entry = group[int(index)] if group and int(index) < len(group) else None
        if entry not in seen:
            seen[entry] = len(colours)
            colours.append(entry)
        chosen[i] = seen[entry]
    if colours == [None]:
        return Part(name, vertices, faces)
    return Part(name, vertices, faces, [c or ("", "#cccccc") for c in colours], chosen)


def write_3mf(path, parts, title=""):
    from xml.sax.saxutils import quoteattr
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" xmlns="%s" xmlns:m="%s">' % (CORE, MATERIAL),
           '<metadata name="Title">%s</metadata><resources>' % quoteattr(title)[1:-1]]
    palette, first, ident = [], [], 1
    for p in parts:
        first.append(len(palette))
        palette += p.colours
    if palette:
        out.append('<basematerials id="1">%s</basematerials>' % "".join(
            '<base name=%s displaycolor="%s"/>' % (quoteattr(n or c), c.upper() + "FF") for n, c in palette))
        ident = 2
    items = []
    for p, base in zip(parts, first):
        coloured = p.colours and p.face_colour is not None
        out.append('<object id="%d" type="model" name=%s%s><mesh><vertices>' % (ident, quoteattr(p.name or title or "part"), ' pid="1" pindex="%d"' % base if p.colours else ""))
        out.append("".join('<vertex x="%.5f" y="%.5f" z="%.5f"/>' % tuple(v) for v in p.vertices.tolist()))
        out.append("</vertices><triangles>")
        if coloured:
            out.append("".join('<triangle v1="%d" v2="%d" v3="%d" pid="1" p1="%d"/>' % (a, b, c, base + k)
                               for (a, b, c), k in zip(p.faces.tolist(), p.face_colour.tolist())))
        else:
            out.append("".join('<triangle v1="%d" v2="%d" v3="%d"/>' % tuple(f) for f in p.faces.tolist()))
        out.append("</triangles></mesh></object>")
        items.append('<item objectid="%d"/>' % ident)
        ident += 1
    out.append("</resources><build>%s</build></model>" % "".join(items))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=4) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", "".join(out))


# ---------------------------------------------------------------------------------------------------------------- VOX
def read_vox(path, voxel_mm=1.0):
    """The visible faces of every model of a MagicaVoxel file, one colour per palette entry used."""
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:4] != b"VOX ":
        raise ValueError("not a voxel file")
    at, models, size, palette = 8, [], None, None
    while at + 12 <= len(data):
        kind, content, children = data[at:at + 4], *struct.unpack_from("<II", data, at + 4)
        body = data[at + 12:at + 12 + content]
        at += 12 + content
        if kind == b"SIZE":
            size = struct.unpack_from("<III", body)
        elif kind == b"XYZI":
            n = struct.unpack_from("<I", body)[0]
            models.append((size, np.frombuffer(body, dtype=np.uint8, count=n * 4, offset=4).reshape(-1, 4).astype(np.int32)))
        elif kind == b"RGBA":
            palette = np.frombuffer(body, dtype=np.uint8, count=1024).reshape(256, 4)
    parts, shift = [], 0
    for index, (size, cells) in enumerate(models):
        solid = np.zeros([s + 2 for s in size], dtype=np.uint8)
        solid[cells[:, 0] + 1, cells[:, 1] + 1, cells[:, 2] + 1] = cells[:, 3]
        corners, colours = [], []
        for axis in range(3):
            for side in (0, 1):
                step = np.zeros(3, dtype=np.int32)
                step[axis] = 1 if side else -1
                near = cells[:, :3] + 1 + step
                open_ = solid[near[:, 0], near[:, 1], near[:, 2]] == 0
                base = cells[open_, :3].astype(np.float32)
                u, v = (axis + 1) % 3, (axis + 2) % 3
                quad = np.zeros((4, 3), dtype=np.float32)
                quad[:, axis] = side
                quad[1, u] = quad[2, u] = 1
                quad[2, v] = quad[3, v] = 1
                corners.append(base[:, None, :] + (quad if side else quad[::-1])[None])
                colours.append(cells[open_, 3])
        quads, shade = np.concatenate(corners), np.concatenate(colours)
        n = len(quads)
        start = np.arange(n, dtype=np.int64)[:, None] * 4
        faces = np.concatenate([start + [0, 1, 2], start + [0, 2, 3]], axis=1).reshape(-1, 3)
        used, which = np.unique(shade, return_inverse=True)
        names = [("", "#%02x%02x%02x" % tuple(int(c) for c in (palette[u - 1][:3] if palette is not None else (180, 180, 180)))) for u in used]
        points = quads.reshape(-1, 3) - np.array([size[0] / 2, size[1] / 2, 0], dtype=np.float32) + np.array([shift, 0, 0], dtype=np.float32)
        vertices, faces, kept = welded(points * voxel_mm, faces)
        parts.append(Part("" if len(models) == 1 else str(index + 1), vertices, faces, names, np.repeat(which, 2)[kept]))
        shift += size[0] + 2
    if not parts:
        raise ValueError("the voxel file is empty")
    return parts


READERS = {"stl": read_stl, "3mf": read_3mf, "vox": read_vox}


# ---------------------------------------------------------------------------------------------------------- measures
def measures(parts):
    """``size_mm``, ``volume_mm3``, ``area_mm2`` and ``triangles`` of the bodies together."""
    boxes = [p.vertices for p in parts if len(p.vertices)]
    if not boxes:
        return {"size_mm": [0.0, 0.0, 0.0], "volume_mm3": 0.0, "area_mm2": 0.0, "triangles": 0}
    low, high = np.min([b.min(axis=0) for b in boxes], axis=0), np.max([b.max(axis=0) for b in boxes], axis=0)
    volume = area = 0.0
    for p in parts:
        a, b, c = (p.vertices[p.faces[:, i]].astype(np.float64) - low for i in range(3))
        cross = np.cross(b - a, c - a)
        volume += float(np.einsum("ij,ij->", a, np.cross(b, c)) / 6)
        area += float(np.linalg.norm(cross, axis=1).sum() / 2)
    return {"size_mm": [round(float(v), 3) for v in high - low], "volume_mm3": round(abs(volume), 2), "area_mm2": round(area, 2),
            "triangles": int(sum(len(p.faces) for p in parts))}


# ----------------------------------------------------------------------------------------------------------- pictures
def png(path, pixels):
    """``pixels`` (h, w, 4) uint8, first row on top."""
    h, w = pixels.shape[:2]
    raw = np.concatenate([np.zeros((h, 1), dtype=np.uint8), pixels.reshape(h, w * 4)], axis=1).tobytes()

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def picture(parts, size=256, samples=900_000, azimuth=-38.0, elevation=24.0):
    """A shaded view of the bodies by sampling their surface into a depth buffer: no window, no GPU, any thread."""
    parts = [p for p in parts if len(p.faces)]
    side = size * 2
    image = np.zeros((side, side, 4), dtype=np.float32)
    if not parts:
        return (image[::2, ::2] * 255).astype(np.uint8)
    az, el = np.radians(azimuth), np.radians(elevation)
    right = np.array([np.cos(az), np.sin(az), 0])
    ahead = np.array([-np.sin(az) * np.cos(el), np.cos(az) * np.cos(el), -np.sin(el)])
    up = np.cross(right, ahead)
    frame = np.stack([right, up, -ahead])                       # the third axis comes towards the eye
    corners, tints = [], []
    for p in parts:
        corners.append(p.vertices[p.faces].astype(np.float64) @ frame.T)
        if p.colours and p.face_colour is not None:
            rgb = np.array([[int(c[1][i:i + 2], 16) for i in (1, 3, 5)] for c in p.colours], dtype=np.float32) / 255
            tints.append(rgb[np.clip(p.face_colour, 0, len(rgb) - 1)])
        else:
            tints.append(np.full((len(p.faces), 3), 0.78, dtype=np.float32))
    tri, tint = np.concatenate(corners), np.concatenate(tints)
    low, high = tri[..., :2].min(axis=(0, 1)), tri[..., :2].max(axis=(0, 1))
    scale = side * 0.88 / max(float((high - low).max()), 1e-9)
    tri[..., :2] = (tri[..., :2] - (low + high) / 2) * scale + side / 2
    tri[..., 2] *= scale
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    length = np.linalg.norm(cross, axis=1)
    normal = np.divide(cross, length[:, None], out=np.zeros_like(cross), where=length[:, None] > 0)
    seen = normal[:, 2] > 0.01
    if not seen.any():
        seen = length > 0
    tri, normal, tint, flat = tri[seen], normal[seen], tint[seen], np.abs(cross[seen, 2]) / 2
    light = np.array([-0.35, 0.55, 0.76])
    shade = 0.32 + 0.68 * np.clip(normal @ (light / np.linalg.norm(light)), 0, 1)
    want = np.maximum(1, np.ceil(flat * min(2.2, samples / max(float(flat.sum()), 1.0)))).astype(np.int64)
    which = np.repeat(np.arange(len(tri)), want)
    rng = np.random.default_rng(7)
    u, v = rng.random(len(which)), rng.random(len(which))
    over = u + v > 1
    u[over], v[over] = 1 - u[over], 1 - v[over]
    points = tri[which, 0] + u[:, None] * (tri[which, 1] - tri[which, 0]) + v[:, None] * (tri[which, 2] - tri[which, 0])
    x, y = np.clip(points[:, 0].astype(np.int64), 0, side - 1), np.clip(side - 1 - points[:, 1].astype(np.int64), 0, side - 1)
    order = np.argsort(points[:, 2], kind="stable")             # the nearest is written last
    image[y[order], x[order], :3] = (tint * shade[:, None])[which[order]]
    image[y[order], x[order], 3] = 1
    depth = np.full((side, side), -np.inf)
    depth[y[order], x[order]] = points[order, 2]
    step = side * 0.02
    for _ in range(2):                                          # what shows through between the samples of a nearer skin
        nearer, colour, best = np.zeros((side, side)), np.zeros((side, side, 3), dtype=np.float32), np.full((side, side), -np.inf)
        for dy, dx in ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)):
            z = np.roll(depth, (dy, dx), axis=(0, 1))
            front = z > depth + step
            nearer += front
            colour += np.roll(image[..., :3], (dy, dx), axis=(0, 1)) * front[..., None]
            best = np.where(front, np.maximum(best, z), best)
        through = nearer >= 4
        image[through, :3], image[through, 3] = colour[through] / nearer[through][:, None], 1
        depth[through] = best[through]
    small = image.reshape(size, 2, size, 2, 4).sum(axis=(1, 3))
    alpha = small[..., 3:4]
    small[..., :3] = np.divide(small[..., :3], alpha, out=np.zeros_like(small[..., :3]), where=alpha > 0) ** (1 / 1.15)
    small[..., 3] = alpha[..., 0] / 4
    return (np.clip(small, 0, 1) * 255).astype(np.uint8)
