"""Two videos, shot by shot: which shot is which, what is new, what is out, what moved, which are longer or shorter and which were touched.

ffmpeg reads a few small frames a second and the sound; the rest is arithmetic. :func:`compare_films` gives what ``<hoard-compare>`` paints
(``compare-film.js``): the shots of each side with a picture, the pairs and the changes, in seconds.
"""

from __future__ import annotations

import base64
import io
import math
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Mapping, Optional

from .. import fam_compare as fc
from .._process import run_hidden

FRAMES = 1500                    # how many are looked at, at most
SEEN_S = 1800.0                  # how much of a long video is read
SMALL = (32, 18)


class Unreadable(ValueError):
    """Not a video this can open."""


def _ffmpeg() -> list[str]:
    try:
        from ..media import bins
        found = bins.find("ffmpeg")
        if found:
            return list(found.command())
    except Exception:  # noqa: BLE001 - looked for in the path below
        pass
    exe = shutil.which("ffmpeg")
    if not exe:
        raise ImportError("ffmpeg")
    return [exe]


def _run(args: list[str], limit: float = 180) -> bytes:
    done = run_hidden([*_ffmpeg(), "-v", "error", "-nostdin", *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=limit)
    return done.stdout or b""


def _pictures(raw: bytes) -> Any:
    """The frames of a stream of PPM pictures, all of one size: an array (frame, row, column, colour)."""
    import numpy as np

    head = raw[:40].split(None, 4)
    if len(head) < 5 or head[0] != b"P6":
        raise Unreadable("no picture in that video")
    wide, high = int(head[1]), int(head[2])
    start = len(b"P6\n%d %d\n255\n" % (wide, high))
    size = start + wide * high * 3
    count = len(raw) // size
    return np.frombuffer(raw, np.uint8)[:count * size].reshape(count, size)[:, start:].reshape(count, high, wide, 3)


def read_film(data: bytes, folder: Optional[str] = None) -> dict[str, Any]:
    """``{fps, seconds, shots: [[from, to]…], small, frames, samples}``: what the comparison needs of a video."""
    import numpy as np

    handle, path = tempfile.mkstemp(suffix=".film", dir=folder)
    try:
        with os.fdopen(handle, "wb") as fh:
            fh.write(data)
        told = run_hidden([*_ffmpeg(), "-hide_banner", "-nostdin", "-i", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30).stderr or b""
        long = re.search(rb"Duration: (\d+):(\d+):([\d.]+)", told)
        about = min(SEEN_S, sum(float(v) * k for v, k in zip(long.groups(), (3600, 60, 1)))) if long else SEEN_S
        fps = max(0.2, min(5.0, FRAMES / max(1.0, about)))
        shape = "scale='if(gte(iw,ih),160,-2)':'if(gte(iw,ih),-2,160)'"
        frames = _pictures(_run(["-i", path, "-map", "0:v:0", "-t", str(SEEN_S), "-vf", f"fps={fps:.4f},{shape}", "-f", "image2pipe", "-c:v", "ppm", "-"]))
        sound = _run(["-i", path, "-map", "0:a:0?", "-t", str(SEEN_S), "-ac", "1", "-ar", "8000", "-f", "f32le", "-"])
    except subprocess.SubprocessError as exc:
        raise Unreadable(str(exc)) from None
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if not len(frames):
        raise Unreadable("no picture in that video")
    from PIL import Image
    small = np.stack([np.asarray(Image.fromarray(f).resize(SMALL, Image.Resampling.BOX), np.float32) for f in frames])
    return {"fps": fps, "seconds": len(frames) / fps, "frames": frames, "small": small, "shots": _shots(small, fps), "samples": np.frombuffer(sound[:len(sound) // 4 * 4], "<f4")}


def _shots(small: Any, fps: float) -> list[list[int]]:
    """Where the picture changes at once: more than what moves around that moment."""
    import numpy as np

    n = len(small)
    jump = np.zeros(n)
    if n > 1:
        jump[1:] = np.abs(small[1:] - small[:-1]).mean((1, 2, 3))
    cuts, least = [0], max(1, round(0.4 * fps))
    for i in range(1, n):
        near = np.concatenate([jump[max(1, i - 5):i], jump[i + 1:i + 6]])
        if jump[i] > 9 and jump[i] > 3 * (np.median(near) if len(near) else 0) + 4 and i - cuts[-1] >= least and n - i >= 1:
            cuts.append(i)
    return [[a, b] for a, b in zip(cuts, [*cuts[1:], n])]


def _like(a: Any, b: Any) -> float:
    """How alike two frames are, whatever their light: 1 is the same."""
    import numpy as np

    if float(np.abs(a - b).mean()) < 2.5:
        return 1.0
    p, q = a - a.mean((0, 1)), b - b.mean((0, 1))
    size = math.sqrt(float((p * p).sum()) * float((q * q).sum()))
    return max(0.0, float((p * q).sum()) / size) if size > 1 else 0.0


def _picks(shot: list[int], many: int = 5) -> list[int]:
    a, b = shot
    return sorted({a + int((b - a - 1) * k / (many - 1) + 0.5) for k in range(many)}) if b - a > 1 else [a]


def _slide(x: Any, y: Any) -> tuple[int, float]:
    """How many frames later the second begins, and how far apart the two are then."""
    import numpy as np

    best, at = 1e9, 0
    n, m = len(x), len(y)
    order = sorted(range(-(m - 1), n), key=abs)
    step = max(1, min(n, m) // 12)
    for off in order:
        a0, b0 = max(0, off), max(0, -off)
        size = min(n - a0, m - b0)
        if size < max(1, min(n, m) * 0.7):
            continue
        d = float(np.abs(x[a0:a0 + size:step] - y[b0:b0 + size:step]).mean())
        if d < best - 0.05:
            best, at = d, off
    return at, best


def _picture(frame: Any) -> str:
    from PIL import Image
    out = io.BytesIO()
    Image.fromarray(frame).save(out, "WEBP", quality=70)
    return "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode()


def compare_films(a: Mapping[str, Any], b: Mapping[str, Any]) -> dict[str, Any]:
    """The shots of two videos read by :func:`read_film`, paired, and the changes between them."""
    import numpy as np

    A, B = a["shots"], b["shots"]
    n, m = len(A), len(B)
    score = [[max(_like(a["small"][i], b["small"][j]) for i in _picks(x, 3) for j in _picks(y, 3)) if n * m <= 40000 else 0.0 for y in B] for x in A]
    to_b, to_a = [-1] * n, [-1] * m
    table = [[0.0] * (m + 1) for _ in range(n + 1)]
    good = 0.86
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            skip = max(table[i + 1][j], table[i][j + 1])
            table[i][j] = max(skip, table[i + 1][j + 1] + score[i][j] ** 2) if score[i][j] >= good else skip
    i = j = 0
    while i < n and j < m:
        if score[i][j] >= good and abs(table[i][j] - table[i + 1][j + 1] - score[i][j] ** 2) < 1e-9:
            to_b[i], to_a[j] = j, i
            i, j = i + 1, j + 1
        elif table[i + 1][j] >= table[i][j + 1]:
            i += 1
        else:
            j += 1
    moved: set[int] = set()
    for _s, i, j in sorted((-score[i][j], i, j) for i in range(n) if to_b[i] < 0 for j in range(m) if to_a[j] < 0 and score[i][j] >= 0.95):
        if to_b[i] < 0 and to_a[j] < 0:
            to_b[i], to_a[j] = j, i
            moved.add(j)

    def seat_of(rows: list[int], other: list[int], k: int) -> int:
        while k >= 0 and (rows[k] < 0 or (rows[k] if other is to_a else k) in moved):
            k -= 1
        return k if other is to_a or k < 0 else rows[k]

    # between the same two shots, one that was touched so much that it only looks like the one there was
    for _s, i, j in sorted((-score[i][j], i, j) for i in range(n) if to_b[i] < 0 for j in range(m) if to_a[j] < 0 and score[i][j] >= 0.6):
        if to_b[i] < 0 and to_a[j] < 0 and seat_of(to_b, to_a, i) == seat_of(to_a, to_b, j):
            to_b[i], to_a[j] = j, i

    def sec(frames: float, film: Mapping[str, Any]) -> float:
        return round(frames / film["fps"], 1)

    def times(i: int, j: int) -> list[list[float]]:
        return [[sec(v, a) for v in A[i]] if i >= 0 else [], [sec(v, b) for v in B[j]] if j >= 0 else []]

    changes: list[dict[str, Any]] = []
    pairs: list[dict[str, Any]] = []
    say = fc._say

    def put(op: str, how: str, i: int, j: int, **more: Any) -> dict[str, Any]:
        k = (j if j >= 0 else i) + 1
        c = {"op": op, "how": how, "path": f"shots/{k}", "label": say(f"Plano {k}", f"Shot {k}"), "before": None, "after": None, "pair": [i, j], "at": times(i, j), **more}
        changes.append(c)
        return c

    order: list[tuple[int, int]] = []
    seat = 0
    for j in range(m):                                # those out go where they were: behind the ones that stay before them
        i = to_a[j]
        if i >= 0 and j not in moved:
            order += [(k, -1) for k in range(seat, i) if to_b[k] < 0]
            seat = i + 1
        order.append((i, j))
    order += [(k, -1) for k in range(seat, n) if to_b[k] < 0]
    for i, j in order:
        mine: list[dict[str, Any]] = []
        off = 0
        if i < 0:
            mine.append(put("add", "shot", i, j, after=round(times(i, j)[1][1] - times(i, j)[1][0], 1)))
        elif j < 0:
            mine.append(put("remove", "shot", i, j, before=round(times(i, j)[0][1] - times(i, j)[0][0], 1)))
        else:
            x, y = a["small"][slice(*A[i])], b["small"][slice(*B[j])]
            off, _far = _slide(x, y)
            a0, b0 = max(0, off), max(0, -off)
            size = min(len(x) - a0, len(y) - b0)
            u, v = x[a0:a0 + size], y[b0:b0 + size]
            if j in moved:
                mine.append(put("move", "shot", i, j, before=i + 1, after=j + 1))
            span = [round(t[1] - t[0], 1) for t in times(i, j)]
            if abs(span[1] - span[0]) >= 0.4:
                mine.append(put("change", "length", i, j, before=span[0], after=span[1], delta=round(span[1] - span[0], 1)))
            shift = np.median(v - u, axis=(0, 1, 2))
            tone = {"light": float(shift @ (0.299, 0.587, 0.114)), "warm": float(shift[0] - shift[2])}
            rest = float(np.abs(v - u - shift).mean())
            if abs(tone["light"]) >= 5 or abs(tone["warm"]) >= 8:
                es = [w for w, on in (("más claro", tone["light"] >= 5), ("más oscuro", tone["light"] <= -5), ("más cálido", tone["warm"] >= 8), ("más frío", tone["warm"] <= -8)) if on]
                en = [w for w, on in (("lighter", tone["light"] >= 5), ("darker", tone["light"] <= -5), ("warmer", tone["warm"] >= 8), ("cooler", tone["warm"] <= -8)) if on]
                mine.append(put("change", "tone", i, j, after=say(fc._listed(es, "es"), fc._listed(en, "en"))))
            elif rest > 5:
                mine.append(put("change", "picture", i, j, share=round(min(1.0, float((np.abs(v - u - shift).mean((0, 3)) > 12).mean())), 3)))
        pairs.append({"i": i, "j": j, "off": round(off / b["fps"], 2), "changes": mine})
    busy = [c["at"] for c in changes if c["how"] in ("shot", "length")]
    heard = fc._compare_audio({"samples": a["samples"], "src": "a"}, {"samples": b["samples"], "src": "b"}) if len(a["samples"]) and len(b["samples"]) else {"changes": []}
    sound = []
    tail = abs(a["seconds"] - b["seconds"]) >= 0.4
    for c in heard["changes"]:
        t = c.get("at")
        if c["how"] == "length" or t and tail and t[0][1] > len(a["samples"]) / 8000 - 0.6 and t[1][1] > len(b["samples"]) / 8000 - 0.6 or t and any(s and r[1] > r[0] and r[0] < s[1] + 0.6 and r[1] > s[0] - 0.6 for at in busy for s, r in zip(at, t)):
            continue                                   # it goes with the picture that came, went or was cut
        sound.append({**c, "path": "sound/" + c["path"], "label": say("Sonido, " + c["label"]["es"][0].lower() + c["label"]["es"][1:], "Sound, " + c["label"]["en"][0].lower() + c["label"]["en"][1:])})
    changes += sound
    if bool(len(a["samples"])) != bool(len(b["samples"])):
        came = len(b["samples"]) > 0
        changes.append({"op": "add" if came else "remove", "how": "sound", "path": "sound", "label": say("Sonido", "Sound"), "before": None, "after": None})
    return {"changes": changes, "clauses": _clauses(changes, a, b), "pairs": pairs, "seconds": [round(a["seconds"], 1), round(b["seconds"], 1)],
            "shots": [[{"at": [sec(v, f) for v in s], "picture": _picture(f["frames"][(s[0] + s[1] - 1) // 2])} for s in f["shots"]] for f in (a, b)],
            "measures": {"seconds": [round(a["seconds"], 1), round(b["seconds"], 1)], "shots": [n, m]}}


def _clauses(changes: list[dict[str, Any]], a: Mapping[str, Any], b: Mapping[str, Any]) -> list[dict[str, Any]]:
    out = fc._Clauses()

    def tell(weight: float, rows: list[dict[str, Any]], one: Any, es: str, en: str) -> None:
        if len(rows) == 1:
            out.add(weight, *one(rows[0]))
        elif rows:
            out.add(weight, es.replace("#", str(len(rows))), en.replace("#", str(len(rows))))

    def of(op: str, *how: str) -> list[dict[str, Any]]:
        return [c for c in changes if c["op"] == op and c["how"] in how]

    def shot(c: Mapping[str, Any]) -> int:
        return (c["pair"][1] if c["pair"][1] >= 0 else c["pair"][0]) + 1

    tell(8, of("change", "picture", "tone"), lambda c: (f"el plano {shot(c)} es {fc.both(c['after'], 'es')}", f"shot {shot(c)} is {fc.both(c['after'], 'en')}") if c["how"] == "tone" else
         (f"cambia la imagen del plano {shot(c)}", f"the picture of shot {shot(c)} changes"), "cambia la imagen de # planos", "the picture of # shots changes")
    tell(7, of("remove", "shot"), lambda c: (f"fuera el plano {shot(c)}", f"shot {shot(c)} is out"), "# planos fuera", "# shots are out")
    tell(6.5, of("add", "shot"), lambda c: (f"nuevo el plano {shot(c)}", f"shot {shot(c)} is new"), "# planos nuevos", "# new shots")
    tell(6, of("change", "length"), lambda c: (f"el plano {shot(c)} dura {fc.num(abs(c['delta']), 'es', 1)} s {'más' if c['delta'] > 0 else 'menos'}", f"shot {shot(c)} lasts {fc.num(abs(c['delta']), 'en', 1)} s {'more' if c['delta'] > 0 else 'less'}"),
         "# planos con otra duración", "# shots of another length")
    tell(5, of("move", "shot"), lambda c: (f"el plano {c['before']} pasa al {c['after']}", f"shot {c['before']} moves to {c['after']}"), "# planos cambian de sitio", "# shots move")
    if any(str(c["path"]).startswith("sound") for c in changes):
        out.add(4.5, "cambia el sonido", "the sound changes")
    longer = b["seconds"] - a["seconds"]
    if abs(longer) >= 0.4:
        out.add(4, f"{fc.num(abs(longer), 'es', 1)} s más {'largo' if longer > 0 else 'corto'}", f"{fc.num(abs(longer), 'en', 1)} s {'longer' if longer > 0 else 'shorter'}")
    return list(out)
