"""A picture of a 3D model from the angle the person chose, made without a browser or a graphics card.

The camera and the light are those of the models in ``ui/gestures.js`` (``Scene``), so the picture of a document that leaves is the one
on the screen. ``render(path, view)`` reads binary or text STL and GLB, and gives PNG bytes with a transparent background and the
shadow the piece drops. Needs numpy and Pillow; without them it says so with ``ImportError`` and the caller uses another picture."""

from __future__ import annotations

import json
import math
import struct
from io import BytesIO
from pathlib import Path
from typing import Any, Optional, Sequence

STONE = (0.86, 0.85, 0.82)
VIEW = (-0.95, 0.5, 1.0, 0.0, 0.0)         # yaw, pitch, zoom, pan x, pan y
FRAGMENTS = 3_000_000
MAX_TRIANGLES = 1_500_000


def _soup(np: Any, points: Any, normals: Any, colors: Any, uv: Any = None, image: Any = None) -> dict[str, Any]:
    return {"p": points.astype("f4"), "n": normals.astype("f4"), "c": colors.astype("f4"), "uv": uv, "image": image}


def _flat(np: Any, points: Any) -> Any:
    n = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    length = np.linalg.norm(n, axis=1, keepdims=True)
    n = np.divide(n, length, out=np.zeros_like(n), where=length > 0)
    return np.repeat(n[:, None, :], 3, axis=1)


def read_stl(np: Any, data: bytes) -> list[dict[str, Any]]:
    count = struct.unpack("<I", data[80:84])[0] if len(data) >= 84 else 0
    if count and 84 + count * 50 <= len(data) + 2:
        kind = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
        points = np.frombuffer(data, dtype=kind, offset=84, count=min(count, (len(data) - 84) // 50))["v"].astype("f8")
    else:
        rows = [line.split()[1:4] for line in data.decode("ascii", "ignore").splitlines() if line.lstrip().startswith("vertex")]
        points = np.array(rows[:len(rows) // 3 * 3], dtype="f8").reshape(-1, 3, 3)
    if not len(points):
        raise ValueError("empty mesh")
    return [_soup(np, points, _flat(np, points), np.broadcast_to(np.array(STONE), points.shape))]


def read_glb(np: Any, data: bytes) -> list[dict[str, Any]]:
    doc: dict[str, Any] = {}
    blob, at = b"", 12
    while at + 8 <= len(data):
        size, kind = struct.unpack("<II", data[at:at + 8])
        if kind == 0x4E4F534A:
            doc = json.loads(data[at + 8:at + 8 + size])
        elif kind == 0x004E4942:
            blob = data[at + 8:at + 8 + size]
        at += 8 + size
    if not doc or not blob or any("draco" in x.lower() or "meshopt" in x.lower() for x in doc.get("extensionsRequired") or []):
        raise ValueError("unsupported glb")
    kinds = {5120: ("i1", 127), 5121: ("u1", 255), 5122: ("<i2", 32767), 5123: ("<u2", 65535), 5125: ("<u4", 1), 5126: ("<f4", 1)}
    widths = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}

    def accessor(index: int) -> Any:
        a = doc["accessors"][index]
        n, (code, top) = widths[a["type"]], kinds[a["componentType"]]
        if a.get("bufferView") is None:
            return np.zeros((a["count"], n))
        view = doc["bufferViews"][a["bufferView"]]
        start, one = view.get("byteOffset", 0) + a.get("byteOffset", 0), np.dtype(code)
        stride = view.get("byteStride") or n * one.itemsize
        raw = np.ndarray((a["count"], n), dtype=one, buffer=blob, offset=start, strides=(stride, one.itemsize))
        return np.maximum(-1, raw / top) if a.get("normalized") else raw.copy()

    def picture(index: Optional[int]) -> Any:
        from PIL import Image
        try:
            view = doc["bufferViews"][doc["images"][doc["textures"][index]["source"]]["bufferView"]]
            start = view.get("byteOffset", 0)
            image = Image.open(BytesIO(blob[start:start + view["byteLength"]])).convert("RGB")
            image.thumbnail((2048, 2048))
            return np.asarray(image, dtype="f4") / 255
        except Exception:  # noqa: BLE001 - without its texture the piece keeps its colour
            return None

    def local(node: dict[str, Any]) -> Any:
        if node.get("matrix"):
            return np.array(node["matrix"], dtype="f8").reshape(4, 4).T
        x, y, z, w = node.get("rotation") or (0, 0, 0, 1)
        m = np.eye(4)
        m[:3, :3] = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)], [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                              [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]) * np.array(node.get("scale") or (1, 1, 1))
        m[:3, 3] = node.get("translation") or (0, 0, 0)
        return m
    up = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], dtype="f8")       # glTF's y is up; here it is z
    out: list[dict[str, Any]] = []

    def walk(index: int, matrix: Any, depth: int = 0) -> None:
        node = doc["nodes"][index]
        m = matrix @ local(node)
        for prim in doc["meshes"][node["mesh"]]["primitives"] if node.get("mesh") is not None else ():
            named = prim["attributes"]
            if prim.get("mode", 4) != 4 or "POSITION" not in named:
                continue
            place = accessor(named["POSITION"]).astype("f8") @ m[:3, :3].T + m[:3, 3]
            order = accessor(prim["indices"]).astype("i8").ravel() if prim.get("indices") is not None else np.arange(len(place))
            order = order[:len(order) // 3 * 3].reshape(-1, 3)
            points = (place @ up.T)[order]
            normals = ((accessor(named["NORMAL"]).astype("f8") @ m[:3, :3].T) @ up.T)[order] if "NORMAL" in named else _flat(np, points)
            material = (doc.get("materials") or [{}])[prim["material"]] if prim.get("material") is not None else {}
            pbr = material.get("pbrMetallicRoughness") or {}
            image = picture((pbr.get("baseColorTexture") or {}).get("index")) if "TEXCOORD_0" in named and pbr.get("baseColorTexture") else None
            tint = accessor(named["COLOR_0"])[:, :3] if "COLOR_0" in named else None
            own = image is not None or tint is not None or pbr.get("baseColorFactor")
            base = np.array(pbr.get("baseColorFactor") or (1, 1, 1, 1), dtype="f8")[:3] ** 0.4545 if own else np.array(STONE)
            colors = np.broadcast_to(base, points.shape) * (tint[order] if tint is not None else 1.0)
            out.append(_soup(np, points, normals, colors, accessor(named["TEXCOORD_0"])[order].astype("f4") if image is not None else None, image))
        for child in node.get("children") or ():
            if depth < 64:
                walk(child, m, depth + 1)
    scenes = doc.get("scenes") or []
    for index in (scenes[doc.get("scene", 0)].get("nodes") if scenes else None) or range(len(doc.get("nodes") or [])):
        walk(index, np.eye(4))
    if not out:
        raise ValueError("empty mesh")
    return out


def read(np: Any, path: Any) -> list[dict[str, Any]]:
    data = Path(path).read_bytes()
    return read_glb(np, data) if data[:4] == b"glTF" else read_stl(np, data)


def _cover(np: Any, spots: Any, depth: Any, wide: int, high: int) -> tuple[Any, Any]:
    """The nearest triangle of each pixel (-1: none) and its depth. ``spots`` are (n, 3, 2) pixels and ``depth`` (n, 3)."""
    near = np.full(wide * high, np.inf, dtype="f4")
    which = np.full(wide * high, -1, dtype="i4")
    low = np.maximum(np.floor(spots.min(axis=1)), 0).astype("i8")
    top = np.minimum(np.ceil(spots.max(axis=1)), (wide - 1, high - 1)).astype("i8")
    a, b, c = spots[:, 0], spots[:, 1], spots[:, 2]
    area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    size = np.maximum(top - low + 1, 0)
    count = size[:, 0] * size[:, 1] * (np.abs(area) > 1e-9) * np.isfinite(depth).all(axis=1)
    todo = np.nonzero(count)[0]
    ends = np.cumsum(count[todo])
    start = 0
    while start < len(todo):
        stop = max(start + 1, int(np.searchsorted(ends, (ends[start - 1] if start else 0) + FRAGMENTS, side="right")))
        rows = todo[start:stop]
        start = stop
        many = count[rows]
        tri = np.repeat(rows, many)
        step = np.arange(int(many.sum())) - np.repeat(np.cumsum(many) - many, many)
        across = size[tri, 0]
        x, y = low[tri, 0] + step % across, low[tri, 1] + step // across
        px, py = x + 0.5, y + 0.5
        w1 = ((px - a[tri, 0]) * (c[tri, 1] - a[tri, 1]) - (py - a[tri, 1]) * (c[tri, 0] - a[tri, 0])) / area[tri]
        w2 = ((b[tri, 0] - a[tri, 0]) * (py - a[tri, 1]) - (b[tri, 1] - a[tri, 1]) * (px - a[tri, 0])) / area[tri]
        inside = (w1 >= -1e-6) & (w2 >= -1e-6) & (w1 + w2 <= 1 + 1e-6)
        tri, w1, w2, at = tri[inside], w1[inside], w2[inside], (y * wide + x)[inside]
        z = depth[tri, 0] + w1 * (depth[tri, 1] - depth[tri, 0]) + w2 * (depth[tri, 2] - depth[tri, 0])
        closer = z < near[at]
        tri, z, at = tri[closer], z[closer], at[closer]
        order = np.argsort(-z, kind="stable")                    # the nearest is written last and stays
        near[at[order]], which[at[order]] = z[order], tri[order]
    return which, near


def render(path: Any, view: Sequence[float] = VIEW, *, width: int = 1200, height: int = 900, sharp: int = 2) -> bytes:
    """PNG bytes of the model seen from ``view`` (yaw, pitch, zoom, pan x, pan y)."""
    import numpy as np
    from PIL import Image, ImageFilter
    parts = read(np, path)
    yaw, pitch, zoom, pan_x, pan_y = (*view, *VIEW[len(view):])[:5]
    points = np.concatenate([p["p"] for p in parts]).astype("f8")
    if len(points) > MAX_TRIANGLES:
        raise ValueError("too many triangles")
    normals, colors = np.concatenate([p["n"] for p in parts]), np.concatenate([p["c"] for p in parts])
    owner = np.repeat(np.arange(len(parts)), [len(p["p"]) for p in parts])
    first = np.concatenate([[0], np.cumsum([len(p["p"]) for p in parts])])
    low, top = points.reshape(-1, 3).min(axis=0), points.reshape(-1, 3).max(axis=0)
    centre, radius = (low + top) / 2, max(1e-6, float(np.linalg.norm(top - low)) / 2)
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    D, R, U = np.array([cp * cy, cp * sy, sp]), np.array([-sy, cy, 0.0]), np.array([-sp * cy, -sp * sy, cp])
    aspect, tan = width / height, math.tan(0.24)
    away = radius / math.sin(0.24) / min(1, aspect) / max(0.05, zoom) * 1.04
    target = centre - (R * pan_x + U * pan_y) * radius
    wide, high = width * sharp, height * sharp

    def project(where: Any) -> tuple[Any, Any]:
        q = where - target
        far = away - q @ D
        safe = np.where(far > away * 0.02, far, np.nan)
        x = (q @ R) / (safe * tan * aspect)
        y = (q @ U) / (safe * tan)
        return np.stack([(x + 1) / 2 * wide, (1 - y) / 2 * high], axis=-1), far

    spots, far = project(points)
    which, _near = _cover(np, np.nan_to_num(spots, nan=-1e6), np.where(np.isfinite(spots).all(axis=-1), far, np.inf), wide, high)
    hit = np.nonzero(which >= 0)[0]
    canvas = np.zeros((wide * high, 4), dtype="f4")
    if len(hit):
        tri = which[hit]
        px, py = hit % wide + 0.5, hit // wide + 0.5
        a, b, c = spots[tri, 0], spots[tri, 1], spots[tri, 2]
        area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
        w1 = ((px - a[:, 0]) * (c[:, 1] - a[:, 1]) - (py - a[:, 1]) * (c[:, 0] - a[:, 0])) / area
        w2 = ((b[:, 0] - a[:, 0]) * (py - a[:, 1]) - (b[:, 1] - a[:, 1]) * (px - a[:, 0])) / area
        share = np.stack([1 - w1 - w2, w1, w2], axis=1) / far[tri]       # as seen in perspective
        share /= share.sum(axis=1, keepdims=True)

        def mix(values: Any) -> Any:
            return (values[tri] * share[:, :, None]).sum(axis=1)
        where, n, base = mix(points), mix(normals).astype("f8"), mix(colors).astype("f8")
        for i, part in enumerate(parts):
            if part["image"] is None:
                continue
            mine = owner[tri] == i
            uv = (part["uv"][tri[mine] - first[i]] * share[mine][:, :, None]).sum(axis=1) % 1.0
            tex = part["image"]
            base[mine] *= tex[(uv[:, 1] * (tex.shape[0] - 1)).astype("i4"), (uv[:, 0] * (tex.shape[1] - 1)).astype("i4")]
        length = np.linalg.norm(n, axis=1, keepdims=True)
        n = np.divide(n, length, out=np.zeros_like(n), where=length > 0)
        v = target + D * away - where
        v /= np.linalg.norm(v, axis=1, keepdims=True)
        n = np.where((n * v).sum(axis=1, keepdims=True) < 0, -n, n)
        light = -0.55 * R + 0.7 * U + 0.62 * D + np.array([0, 0, 0.35])
        light /= np.linalg.norm(light)
        half = light + v
        half /= np.linalg.norm(half, axis=1, keepdims=True)
        lit, sky = np.maximum(n @ light, 0), 0.5 + 0.5 * n[:, 2]
        rim, shine = np.power(1 - np.maximum((n * v).sum(axis=1), 0), 3), np.power(np.maximum((n * half).sum(axis=1), 0), 40)
        colour = np.power(np.clip(base, 0, 1), 2.2) * (0.10 + 0.24 * sky + 0.78 * lit)[:, None] + (0.05 * shine + 0.05 * rim * sky)[:, None]
        canvas[hit, :3] = np.power(np.clip(colour, 0, 1), 0.4545)
        canvas[hit, 3] = 1
    image = Image.fromarray((canvas.reshape(high, wide, 4) * [255, 255, 255, 255] + 0.5).astype("u1"), "RGBA")
    if pitch > 0.03:                                             # the shadow on the floor, soft at its edge
        floor = low[2] - radius * 0.002
        flat = points.copy()
        rise = flat[..., 2] - floor
        flat[..., 0] += (R[0] * 0.32 - D[0] * 0.18) * rise
        flat[..., 1] += (R[1] * 0.32 - D[1] * 0.18) * rise
        flat[..., 2] = floor
        on, deep = project(flat)
        small = max(1, sharp)
        dark, _ = _cover(np, np.nan_to_num(on / small, nan=-1e6), np.where(np.isfinite(on).all(axis=-1), deep, np.inf), width, height)
        shade = Image.fromarray(((dark.reshape(height, width) >= 0) * 112).astype("u1"), "L")
        shade = shade.filter(ImageFilter.GaussianBlur(max(2, 0.05 * min(width, height) * min(1.5, max(0.4, zoom)) * 0.45))).resize((wide, high))
        under = Image.new("RGBA", (wide, high), (0, 0, 0, 0))
        under.putalpha(shade)
        image = Image.alpha_composite(under, image)
    # colours weighted by how opaque they are, so the edge of the piece takes no dark line from the empty background
    image = image.convert("RGBa").resize((width, height), Image.LANCZOS if sharp > 1 else Image.NEAREST).convert("RGBA")
    out = BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()


def trim(png: bytes, margin: float = 0.03) -> tuple[bytes, int, int]:
    """``(png, width, height)`` without the empty part around the piece, but for a small margin."""
    from PIL import Image
    with Image.open(BytesIO(png)) as image:
        box = image.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
        if box is None:
            return png, image.width, image.height
        more = round(max(image.width, image.height) * margin)
        cut = image.crop((max(0, box[0] - more), max(0, box[1] - more), min(image.width, box[2] + more), min(image.height, box[3] + more)))
        out = BytesIO()
        cut.save(out, "PNG", optimize=True)
        return out.getvalue(), cut.width, cut.height


__all__ = ["render", "trim", "VIEW"]
