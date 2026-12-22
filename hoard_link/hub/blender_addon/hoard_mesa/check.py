"""What a printer would trip over in a part: thin walls, overhangs, open borders and loose bodies, in millimetres.

numpy and mathutils only, so it runs in a thread for small parts and in a second Blender for large ones. ``run`` takes the
triangles in millimetres with Z up and answers ``{issues, size_mm, ...}``; each issue carries its faces (or its border), the
measure that matters and where to put the label."""

from __future__ import annotations

import time

import numpy as np

KINDS = ("wall", "overhang", "hole", "loose")
DEFAULTS = {"wall_mm": 0.8, "angle": 45.0, "bed_mm": 0.25, "min_area_mm2": 0.5, "samples": 260_000}
MAX_ISSUES = 60


def _groups(count, a, b):
    """The connected set each of ``count`` nodes belongs to, for the links ``a[i]``-``b[i]``."""
    root = np.arange(count)
    if not len(a):
        return root
    while True:
        low = np.minimum(root[a], root[b])
        new = root.copy()
        np.minimum.at(new, root[a], low)
        np.minimum.at(new, root[b], low)
        new = new[new]
        while True:
            further = new[new]
            if np.array_equal(further, new):
                break
            new = further
        if np.array_equal(new, root):
            return root
        root = new


class Mesh:
    def __init__(self, vertices, faces):
        self.v = np.asarray(vertices, dtype=np.float64)
        self.f = np.asarray(faces, dtype=np.int64)
        a, b, c = (self.v[self.f[:, i]] for i in range(3))
        cross = np.cross(b - a, c - a)
        length = np.linalg.norm(cross, axis=1)
        self.area = length / 2
        self.n = np.divide(cross, length[:, None], out=np.zeros_like(cross), where=length[:, None] > 1e-12)
        self.centre = (a + b + c) / 3
        ends = self.f[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
        self.edge_face = np.repeat(np.arange(len(self.f)), 3)
        self.directed = ends
        low, high = ends.min(axis=1), ends.max(axis=1)
        key = low * (len(self.v) + 1) + high
        order = np.argsort(key, kind="stable")
        self.order, sorted_key = order, key[order]
        start = np.flatnonzero(np.concatenate([[True], sorted_key[1:] != sorted_key[:-1]])) if len(key) else np.zeros(0, dtype=np.int64)
        self.start, self.uses = start, np.diff(np.append(start, len(key)))
        pairs = start[self.uses == 2]
        self.near = np.stack([self.edge_face[order[pairs]], self.edge_face[order[pairs + 1]]], axis=1) if len(pairs) else np.zeros((0, 2), dtype=np.int64)

    def clusters(self, chosen, also=None):
        """The chosen faces as lists of faces that touch by an edge (or by a pair of ``also``), the largest area first."""
        ids = np.flatnonzero(chosen)
        if not len(ids):
            return []
        place = np.full(len(self.f), -1, dtype=np.int64)
        place[ids] = np.arange(len(ids))
        links = place[self.near if also is None else np.concatenate([self.near, also])]
        links = links[(links >= 0).all(axis=1)]
        root = _groups(len(ids), links[:, 0], links[:, 1])
        order = np.argsort(root, kind="stable")
        cut = np.flatnonzero(np.diff(root[order])) + 1
        return sorted((ids[g] for g in np.split(order, cut)), key=lambda g: -self.area[g].sum())


def _where(mesh, faces, weight=None):
    """A point on the faces, near the middle of them: where the label goes."""
    w = mesh.area[faces] if weight is None else weight
    middle = (mesh.centre[faces] * w[:, None]).sum(axis=0) / max(w.sum(), 1e-12)
    return mesh.centre[faces[np.argmin(((mesh.centre[faces] - middle) ** 2).sum(axis=1))]]


def _span(points):
    size = points.max(axis=0) - points.min(axis=0)
    return float(np.linalg.norm(size))


def _tree(mesh):
    from mathutils.bvhtree import BVHTree
    return BVHTree.FromPolygons(mesh.v.tolist(), mesh.f.tolist(), all_triangles=True, epsilon=0.0)


def borders(mesh):
    """Open borders, each as the vertices of a loop, and the edges that more than two faces share."""
    single = mesh.order[mesh.start[mesh.uses == 1]]
    ends = mesh.directed[single]
    crowded = mesh.directed[mesh.order[mesh.start[mesh.uses > 2]]]
    if not len(ends):
        return [], crowded
    follow = {}
    for a, b in ends.tolist():
        follow.setdefault(b, []).append(a)                      # around the opening, not around the face
    loops = []
    while follow:
        first = next(iter(follow))
        loop, at = [first], first
        while True:
            options = follow.get(at)
            if not options:
                break
            nxt = options.pop()
            if not options:
                del follow[at]
            if nxt == first:
                break
            loop.append(nxt)
            at = nxt
        if len(loop) > 1:
            loops.append(np.array(loop, dtype=np.int64))
    return loops, crowded


def bodies(mesh):
    """The body of each face (faces that share a vertex), numbered from the largest box down."""
    n = len(mesh.v)
    root = _groups(n, mesh.f[:, [0, 0]].reshape(-1), mesh.f[:, [1, 2]].reshape(-1))
    of_face = root[mesh.f[:, 0]]
    names, number = np.unique(of_face, return_inverse=True)
    area = np.bincount(number, weights=mesh.area)
    rank = np.empty(len(names), dtype=np.int64)
    rank[np.argsort(-area, kind="stable")] = np.arange(len(names))
    return rank[number], len(names)


def _touching(mesh, body, count, gap):
    """Bodies that meet: their surfaces cross or come within ``gap``. Returns the set each body belongs to."""
    if count < 2:
        return np.zeros(count, dtype=np.int64)
    corner = mesh.v[mesh.f]
    low, high = np.full((count, 3), np.inf), np.full((count, 3), -np.inf)
    np.minimum.at(low, body, corner.min(axis=1))
    np.maximum.at(high, body, corner.max(axis=1))
    faces = np.split(np.argsort(body, kind="stable"), np.cumsum(np.bincount(body, minlength=count))[:-1])
    trees, pairs = {}, []
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    def tree(i):
        if i not in trees:
            used, local = np.unique(mesh.f[faces[i]], return_inverse=True)
            points = mesh.v[used]
            trees[i] = (BVHTree.FromPolygons(points.tolist(), local.reshape(-1, 3).tolist(), all_triangles=True), points)
        return trees[i]
    order = np.argsort(low[:, 0], kind="stable")
    budget = 200_000
    for at, i in enumerate(order.tolist()):
        for j in order[at + 1:].tolist():
            if low[j, 0] > high[i, 0] + gap:
                break
            if (low[j] > high[i] + gap).any() or (low[i] > high[j] + gap).any():
                continue
            a, b = (i, j) if len(faces[i]) <= len(faces[j]) else (j, i)
            (ta, pa), (tb, _pb) = tree(a), tree(b)
            meets = bool(ta.overlap(tb))
            if not meets and budget > 0:
                some = pa[:: max(1, len(pa) // 400)]
                budget -= len(some)
                meets = any(tb.find_nearest(Vector(p), gap)[0] is not None for p in some.tolist())
            if meets:
                pairs.append((i, j))
    pairs = np.array(pairs, dtype=np.int64).reshape(-1, 2)
    return _groups(count, pairs[:, 0], pairs[:, 1])


def buried(mesh, tree, point, way):
    """Whether a point of the surface is inside another body: going out from it, more skins are left than entered."""
    normals, at, depth = mesh.n, [p + w * 1e-4 for p, w in zip(point, way)], 0
    for _ in range(64):
        hit, _normal, index, _distance = tree.ray_cast(at, way)
        if hit is None:
            break
        n = normals[index]
        depth += 1 if n[0] * way[0] + n[1] * way[1] + n[2] * way[2] > 0 else -1
        at = [h + w * 1e-4 for h, w in zip(hit, way)]
    return depth > 0


def walls(mesh, tree, limit, samples, crossed=False):
    """Where the wall behind each face is thinner than ``limit``: a ray goes in from several points of the face until it is
    out of every body (bodies that cross each other count as one). Returns, per face, how thin (the 10th percentile of its
    thin points), the area that is thin and the face on the other side; and, for the faces that are thin only in part, the
    pieces of them that are."""
    count = len(mesh.f)
    thin, share, far = np.full(count, np.inf), np.zeros(count), np.full(count, -1, dtype=np.int64)
    total = float(mesh.area.sum())
    if not total:
        return thin, share, far, {}
    step = max(total / max(samples - len(mesh.f), 1), 1e-6)
    want = np.clip(np.ceil(mesh.area / step), 1, 1200).astype(np.int64)
    want[mesh.area <= 1e-10] = 0
    which = np.repeat(np.arange(len(mesh.f)), want)
    rng = np.random.default_rng(3)
    u, v = rng.random(len(which)), rng.random(len(which))
    over = u + v > 1
    u[over], v[over] = 1 - u[over], 1 - v[over]
    u, v = 0.08 + u * 0.8, 0.08 + v * 0.8                        # away from the edges of the triangle
    single = want[which] == 1
    u[single] = v[single] = 1 / 3
    tri = mesh.v[mesh.f[which]]
    points = tri[:, 0] + u[:, None] * (tri[:, 1] - tri[:, 0]) + v[:, None] * (tri[:, 2] - tri[:, 0])
    inward = -mesh.n[which]
    found = {}
    cast, normals, eps = tree.ray_cast, mesh.n.tolist(), 1e-4
    starts = points + inward * eps
    for sample, (face, start, way) in enumerate(zip(which.tolist(), starts.tolist(), inward.tolist())):
        gone, depth = eps, 1
        at = start
        while gone < limit:
            hit, _normal, index, distance = cast(at, way, limit - gone)
            if hit is None:
                break
            gone += distance
            n = normals[index]
            facing = n[0] * way[0] + n[1] * way[1] + n[2] * way[2]
            depth += 1 if facing < 0 else -1
            if depth <= 0:
                # The far side looks the other way: a wall. The last tenths of an ordinary corner are not one.
                if facing > 0.8 and not (crossed and buried(mesh, tree, [s - w * eps for s, w in zip(start, way)], [-w for w in way])):
                    found.setdefault(face, []).append((gone, index, sample))
                break
            gone += eps
            at = [hit[0] + way[0] * eps, hit[1] + way[1] * eps, hit[2] + way[2] * eps]
    pieces = {}
    for face, hits in found.items():
        hits.sort()
        thin[face], far[face], _ = hits[len(hits) // 10]
        share[face] = mesh.area[face] * len(hits) / want[face]
        cells = int(np.sqrt(want[face] / 3))
        if len(hits) < want[face] * 0.7 and cells > 1:           # split it, and keep the small ones a thin point falls in
            ids = np.array([h[2] for h in hits])
            i, j = np.minimum((u[ids] * cells).astype(int), cells - 1), np.minimum((v[ids] * cells).astype(int), cells - 1)
            upper = (u[ids] * cells - i) + (v[ids] * cells - j) > 1
            corner, one, two = (mesh.v[mesh.f[face, k]] for k in range(3))
            du, dv = (one - corner) / cells, (two - corner) / cells
            small = []
            for a, b, high in {(int(a), int(b), bool(h)) for a, b, h in zip(i, j, upper)}:
                at = corner + du * a + dv * b
                small.append([at + du, at + du + dv, at + dv] if high and a + b + 1 < cells else [at, at + du, at + dv])
            pieces[face] = small
    return thin, share, far, pieces


def run(vertices, faces, options=None, tell=None):
    options = {**DEFAULTS, **{k: v for k, v in (options or {}).items() if v is not None}}
    started = time.perf_counter()
    mesh = Mesh(vertices, faces)
    say = tell or (lambda share: None)
    issues = []
    low, high = mesh.v[mesh.f].min(axis=(0, 1)), mesh.v[mesh.f].max(axis=(0, 1))
    bed, wall, angle = float(low[2]), float(options["wall_mm"]), float(options["angle"])

    # ---- open borders
    loops, crowded = borders(mesh)
    for loop in loops:
        ring = mesh.v[loop]
        length = float(np.linalg.norm(ring - np.roll(ring, -1, axis=0), axis=1).sum())
        issues.append({"kind": "hole", "value": round(_span(ring) if len(loop) < 4 else length / np.pi, 2), "length_mm": round(length, 2),
                       "at": ring.mean(axis=0) if len(loop) < 60 else ring[0], "loop": loop, "count": len(loop), "size": length})
    say(0.1)

    # ---- loose bodies
    body, count = bodies(mesh)
    joined = _touching(mesh, body, count, 0.03) if count <= 4000 else np.zeros(count, dtype=np.int64)
    sets = {}
    for i, j in enumerate(joined.tolist()):
        sets.setdefault(j, []).append(i)
    volumes = np.zeros(count)
    a, b, c = (mesh.v[mesh.f[:, i]] - low for i in range(3))
    np.add.at(volumes, body, np.einsum("ij,ij->i", a, np.cross(b, c)) / 6)
    groups = sorted(sets.values(), key=lambda g: -abs(volumes[g].sum()))
    for g in groups[1:]:
        chosen = np.flatnonzero(np.isin(body, g))
        points = mesh.v[mesh.f[chosen]].reshape(-1, 3)
        base = float(points[:, 2].min())
        size = points.max(axis=0) - points.min(axis=0)
        inner = volumes[g].sum() < 0                             # a cavity: a closed skin turned inside out
        if inner:
            continue
        issues.append({"kind": "loose", "value": round(float(size.max()), 2), "size_mm": [round(float(s), 2) for s in size], "faces": chosen,
                       "volume_mm3": round(abs(float(volumes[g].sum())), 2), "flying": bool(base > bed + options["bed_mm"]), "lift_mm": round(base - bed, 2),
                       "at": _where(mesh, chosen), "size": float(size.max())})
    say(0.25)

    # ---- overhangs: skin that looks down more than the printer can bridge without help
    down = -mesh.n[:, 2]
    lean = np.degrees(np.arcsin(np.clip(down, -1, 1)))           # 0 a vertical wall, 90 a ceiling
    top = mesh.v[mesh.f][:, :, 2].max(axis=1)
    hanging = (lean > angle + 0.5) & (top > bed + options["bed_mm"]) & (mesh.area > 1e-9)
    crossed = len(groups) < count
    tree = _tree(mesh)
    if crossed:                                                  # what looks down inside another body is not in the air
        for face in np.flatnonzero(hanging)[:200_000].tolist():
            if buried(mesh, tree, mesh.centre[face].tolist(), mesh.n[face].tolist()):
                hanging[face] = False
    for chosen in mesh.clusters(hanging):
        area = float(mesh.area[chosen].sum())
        if area < options["min_area_mm2"]:
            break
        flat = float((mesh.area[chosen] * down[chosen]).sum())
        issues.append({"kind": "overhang", "value": round(float((lean[chosen] * mesh.area[chosen]).sum() / area)), "worst": round(float(lean[chosen].max())),
                       "area_mm2": round(area, 1), "footprint_mm2": round(flat, 1), "faces": chosen, "at": _where(mesh, chosen), "size": flat,
                       "lift_mm": round(float(mesh.v[mesh.f[chosen]][:, :, 2].min()) - bed, 2)})
    say(0.4)

    # ---- thin walls
    thin, share, far, pieces = walls(mesh, tree, wall, int(options["samples"]), crossed)
    slim = thin < wall * 0.985
    across = np.stack([np.flatnonzero(slim), far[slim]], axis=1)
    for chosen in mesh.clusters(slim, across):
        area = float(share[chosen].sum())
        points = mesh.v[mesh.f[chosen]].reshape(-1, 3)
        if area < max(options["min_area_mm2"], wall * wall) or area < _span(points) * wall * 0.6:
            continue
        found, order = thin[chosen], np.argsort(thin[chosen], kind="stable")
        reached = np.cumsum(share[chosen][order])
        least = float(found[order][min(int(np.searchsorted(reached, reached[-1] * 0.1)), len(order) - 1)])
        issues.append({"kind": "wall", "value": round(least, 2), "usual": round(float(np.average(found, weights=share[chosen])), 2),
                       "area_mm2": round(area, 1), "faces": chosen, "at": _where(mesh, chosen, share[chosen]), "size": area})
        part = [f for f in chosen.tolist() if f in pieces]
        if part:
            whole = np.array([f for f in chosen.tolist() if f not in pieces], dtype=np.int64)
            issues[-1]["paint"] = np.concatenate([mesh.v[mesh.f[whole]].reshape(-1, 3, 3), np.array([t for f in part for t in pieces[f]]).reshape(-1, 3, 3)])
            if share[part].max() >= share[chosen].max():         # the label goes where it is thin, not in the middle of the face
                spot = max(part, key=lambda f: share[f])
                issues[-1]["at"] = np.array(pieces[spot]).mean(axis=(0, 1))
    say(1.0)

    order = {"hole": 0, "loose": 1, "wall": 2, "overhang": 3}
    totals = {kind: sum(1 for i in issues if i["kind"] == kind) for kind in KINDS}
    kept = []
    for kind in sorted(KINDS, key=order.get):
        kept += sorted((i for i in issues if i["kind"] == kind), key=lambda i: -i["size"])[:MAX_ISSUES]
    return {"issues": kept, "totals": totals, "crowded_edges": int(len(crowded)), "bodies": int(len(groups)), "size_mm": [round(float(s), 2) for s in high - low],
            "volume_mm3": round(abs(float(volumes.sum())), 1), "triangles": int(len(mesh.f)), "wall_mm": wall, "angle": angle,
            "took_s": round(time.perf_counter() - started, 2)}


def packed(result):
    """``(json-able, arrays)``: the faces and borders apart, so the answer of another process is small and quick to read."""
    arrays, rows = {}, []
    for i, issue in enumerate(result["issues"]):
        row = {k: v for k, v in issue.items() if k not in ("faces", "loop", "at", "paint")}
        row["at"] = [float(x) for x in issue["at"]]
        for name in ("faces", "loop"):
            if name in issue:
                arrays["%s_%d" % (name, i)] = np.asarray(issue[name], dtype=np.int32)
        if "paint" in issue:
            arrays["paint_%d" % i] = np.asarray(issue["paint"], dtype=np.float32)
        rows.append(row)
    return {**result, "issues": rows}, arrays


def unpacked(result, arrays):
    for i, issue in enumerate(result["issues"]):
        for name in ("faces", "loop", "paint"):
            key = "%s_%d" % (name, i)
            if key in arrays:
                issue[name] = arrays[key]
    return result
