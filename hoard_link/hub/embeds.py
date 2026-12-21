"""Things of one app shown inside the documents of another (facet ``embeds``; contract in ``docs/commons/embeds.md``).

An app that shows a thing keeps its own snapshot of it (:mod:`hoard_link.fam_inlays`). The Hub does what needs both sides:

* ``GET /api/embeds/take?uri=&part=&host=`` makes the snapshot: it asks the owner for its preview and its export and cuts the part that
  was chosen (rows of a table, a page, a passage, the angle of a model...). No app has code for another: everything comes out of
  ``things``, ``preview`` and ``material``;
* ``POST /api/embeds/check {host, items}`` says in one answer how the originals of a document are now. A revision that is another is looked
  at again, and only counts as a change when the part itself is different;
* ``POST /api/embeds/placed`` keeps what each document holds in the lineage of ``materials`` (rows of ``made`` with the route ``embed``: from which
  revision, which part), so ``GET /api/embeds?uri=`` answers from both ends: where a thing is embedded and what a document has inside. With
  it a document cannot end up inside itself, however long the way round;
* when an original changes, the running apps that show it are told, and the change is waiting there as a proposal.

State: the lineage of ``materials``; files on their way to an app, ``<data>/embeds/``.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional
from urllib.parse import parse_qs, urlsplit

from .. import fam_materials as fm
from .. import fam_inlays as inlays
from ..atomic import write_bytes_atomic
from ..fam_inlays import Failed, digest, file_name, normal_part, read_part
from .facets import Facet, Reply, Request, deny_anonymous

logger = logging.getLogger("hoard_hub.embeds")

ROUTE = "/api/embeds"
KEEP_BYTES = 1 << 30
KEEP_S = 2 * 86400
FRESH_S = 4.0                             # a thing looked at this recently is not asked for again
TELL_AFTER_S = 1.5
MAX_IMAGE, MAX_MESH, MAX_SOUND, MAX_VIDEO = 40_000_000, 12_000_000, 40_000_000, 80_000_000
PAGE_WIDTH = 1600
#: What is shown whole, as a card: its picture, its facts and the start of its text.
CARDS = frozenset({"character", "place", "contact", "item", "product", "recipe", "task", "deadline", "expense", "game", "card", "voice", "model", "style"})
TABLE_FORMATS = ("table/csv", "table/tsv", "table/json", "table/xlsx")
TEXT_FORMATS = ("text/markdown", "text/plain", "page/markdown", "document/md", "document/txt")
PICTURES = {"image/png", "image/jpeg", "image/webp", "image/gif", "image/svg", "image/avif", "image/bmp", "image/tiff"}


class Lost(Failed):
    """The part that was chosen is no longer in the thing."""

    def __init__(self, message: str):
        super().__init__("lost", message, 409)


# ---------------------------------------------------------------------------------------------------------------------
# cutting a part out (no Hub needed)
# ---------------------------------------------------------------------------------------------------------------------
def read_table(data: bytes, type_: str) -> tuple[list[str], list[list[Any]]]:
    """Columns and rows of an exported table."""
    fmt = type_.partition("/")[2]
    if fmt == "xlsx":
        import openpyxl
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        rows = [[_plain(c) for c in row] for row in book.worksheets[0].iter_rows(values_only=True)]
        while rows and not any(c not in (None, "") for c in rows[-1]):
            rows.pop()
    elif fmt == "json":
        value = json.loads(data.decode("utf-8-sig"))
        if isinstance(value, Mapping) and isinstance(value.get("rows"), list):
            columns, body = value.get("columns") or value.get("headers") or [], value["rows"]
        else:
            columns, body = [], value if isinstance(value, list) else next((v for v in value.values() if isinstance(v, list)), []) if isinstance(value, Mapping) else []
        names = [str(c.get("name") or c.get("label") or c.get("id") or "") if isinstance(c, Mapping) else str(c) for c in columns]
        if body and isinstance(body[0], Mapping):
            names = names or list(dict.fromkeys(k for r in body[:200] if isinstance(r, Mapping) for k in r))
            return names, [[_plain(r.get(n)) for n in names] for r in body if isinstance(r, Mapping)]
        return names, [[_plain(c) for c in r] for r in body if isinstance(r, (list, tuple))]
    else:
        text = data.decode("utf-8-sig", "replace")
        try:
            dialect: Any = csv.excel_tab if fmt == "tsv" else csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        rows = [r for r in csv.reader(io.StringIO(text, newline=""), dialect) if r]
    return ([str(c if c is not None else "") for c in rows[0]] if rows else []), rows[1:]


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (int, float, bool, str)):
        return value
    return value.isoformat() if hasattr(value, "isoformat") else json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)


def cut_table(columns: list[str], rows: list[list[Any]], part: Mapping[str, Any]) -> dict[str, Any]:
    """The rows and columns chosen. Columns go by name, so another one in between moves nothing."""
    first, last = part.get("rows") or (1, None)
    chosen = rows[max(0, first - 1):last]
    if part.get("rows") and rows and not chosen:
        raise Lost("Those rows are no longer in the table.")
    names = [str(c if not isinstance(c, Mapping) else c.get("es") or "") for c in columns]
    at = list(range(len(names)))
    if part.get("cols"):
        at = [names.index(c) for c in part["cols"] if c in names]
        if not at:
            raise Lost("Those columns are no longer in the table.")
    at = at[:inlays.MAX_COLUMNS]
    return {"as": "table", "columns": [names[i] for i in at], "rows": [[r[i] if i < len(r) else None for i in at] for r in chosen[:inlays.MAX_ROWS]], "total": len(chosen)}


def _words(text: str) -> str:
    """Text as it reads, for finding a passage: no marks of Markdown and one space between words."""
    return re.sub(r"\s+", " ", re.sub(r"[*_`#>~]|\[([^\]]*)\]\([^)]*\)", lambda m: m.group(1) or "", text)).strip()


def cut_text(text: str, part: Mapping[str, Any]) -> tuple[str, bool]:
    """``(text, whether it is a quoted passage)``: the section, or the passage; what a changed passage says now is found by the words that
    were before and after it."""
    if part.get("section"):
        lines, wanted, out, level = text.splitlines(), _words(str(part["section"])).casefold(), [], 0
        for line in lines:
            head = re.match(r"^(#{1,6})\s+(.*?)\s*#*$", line)
            if head and level and len(head.group(1)) <= level:
                break
            if head and not level and _words(head.group(2)).casefold() == wanted:
                level = len(head.group(1))
            if level:
                out.append(line)
        if not out:
            raise Lost("That section is no longer in the text.")
        return "\n".join(out).strip(), False
    said = str(part.get("quote") or "")
    if not said:
        return text, False
    plain, wanted = _words(text), _words(said)
    before, after = _words(str(part.get("before") or "")), _words(str(part.get("after") or ""))
    spots = [m.start() for m in re.finditer(re.escape(wanted), plain)] if wanted else []
    if spots:
        return wanted if "\n" not in said and "*" not in said else said, True
    start = plain.find(before) + len(before) if before and before in plain else -1
    end = plain.find(after, max(start, 0)) if after else -1
    if start >= 0 and end > start and end - start <= max(400, len(wanted) * 4):
        return plain[start:end].strip(), True
    near = _nearest(plain, wanted)
    if near:
        return near, True
    raise Lost("That passage is no longer in the text.")


def _nearest(text: str, wanted: str) -> str:
    """The run of sentences most like the passage, when enough of it is still there."""
    import difflib
    pieces = [p for p in re.split(r"(?<=[.!?…»”])\s+", text) if p]
    many = max(1, len([p for p in re.split(r"(?<=[.!?…»”])\s+", wanted) if p]))
    best, found = 0.0, ""
    for size in {many, many + 1, max(1, many - 1)}:
        for i in range(0, max(0, len(pieces) - size + 1)):
            one = " ".join(pieces[i:i + size])
            if not 0.4 < len(one) / max(1, len(wanted)) < 2.5:
                continue
            match = difflib.SequenceMatcher(None, one, wanted, autojunk=False)
            if match.real_quick_ratio() > best and match.quick_ratio() > best:
                ratio = match.ratio()
                if ratio > best:
                    best, found = ratio, one
    return found if best >= 0.6 else ""


def crop_image(data: bytes, area: Iterable[float]) -> tuple[bytes, str]:
    from PIL import Image
    with Image.open(io.BytesIO(data)) as image:
        x, y, w, h = area
        box = (round(x * image.width), round(y * image.height), round(min(1, x + w) * image.width), round(min(1, y + h) * image.height))
        cut = image.crop((box[0], box[1], max(box[0] + 1, box[2]), max(box[1] + 1, box[3])))
        out = io.BytesIO()
        if image.format == "JPEG":
            cut.convert("RGB").save(out, "JPEG", quality=93, optimize=True)
            return out.getvalue(), "jpeg"
        cut.convert("RGBA" if "A" in cut.getbands() or cut.mode == "P" else "RGB").save(out, "PNG", optimize=True)
        return out.getvalue(), "png"


def picture_of_page(data: bytes, page: int, kind: str = "pdf", width: int = PAGE_WIDTH) -> tuple[bytes, int, int, int]:
    """``(png, width, height, pages)`` of a page of a PDF, or of an SVG."""
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf  # type: ignore[no-redef]
    with pymupdf.open(stream=data, filetype=kind) as doc:
        if page > len(doc):
            raise Lost(f"The document no longer has a page {page}.")
        one = doc[page - 1]
        scale = width / max(1.0, one.rect.width)
        drawn = one.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=kind == "svg")
        return drawn.tobytes("png"), drawn.width, drawn.height, len(doc)


def picture_of_sound(peaks: list[float], width: int = 1200, height: int = 240) -> tuple[bytes, bytes]:
    """The waveform as ``(png, svg)``."""
    from PIL import Image, ImageDraw
    n = min(len(peaks), 200)
    values = [max(peaks[i * len(peaks) // n:(i + 1) * len(peaks) // n] or [0]) for i in range(n)]
    step = width / n
    boxes = [(i * step + step * 0.2, height / 2 - max(1.5, v * height * 0.46), step * 0.6, max(3.0, v * height * 0.92)) for i, v in enumerate(values)]
    image = Image.new("RGBA", (width * 2, height * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for x, y, w, h in boxes:
        draw.rectangle([x * 2, y * 2, (x + w) * 2, (y + h) * 2], fill=(102, 102, 98, 255))
    out = io.BytesIO()
    image.resize((width, height), Image.LANCZOS).save(out, "PNG", optimize=True)
    path = "".join(f"M{x:.1f} {y:.1f}h{w:.1f}v{h:.1f}h{-w:.1f}z" for x, y, w, h in boxes)
    return out.getvalue(), f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}"><path fill="#666662" d="{path}"/></svg>'.encode()


# ---------------------------------------------------------------------------------------------------------------------
# the facet
# ---------------------------------------------------------------------------------------------------------------------
class EmbedsFacet(Facet):
    id = "embeds"

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.folder = os.path.join(hub.config.data_dir, "embeds")
        self._lock = threading.RLock()
        self._taken: "OrderedDict[tuple[str, str, str], dict[str, Any]]" = OrderedDict()
        self._looked: dict[str, tuple[float, Optional[dict[str, Any]], bool]] = {}
        self._waiting: dict[str, float] = {}
        self._pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="embeds")
        self._off: Any = None
        self._closed = threading.Event()

    # -- life
    @property
    def materials(self) -> Any:
        found = self.hub.facet("materials")
        if found is None:
            raise Failed("unavailable", "The Hub is running without its list of things.", 503)
        return found

    def start(self) -> None:
        facet = self.hub.facet("materials")
        if facet is not None:
            self._off = facet.on_change(self._changed)

    def close(self) -> None:
        self._closed.set()
        if self._off:
            self._off()
        self._pool.shutdown(wait=False, cancel_futures=True)

    # -- files on their way to an app
    def _file(self, data: bytes, ext: str) -> dict[str, Any]:
        sha = hashlib.sha256(data).hexdigest()
        meta = {"ext": ext, "bytes": len(data), "mime": fm.mime_of(fm.EXTENSIONS.get(ext, "data/" + ext))}
        path = os.path.join(self.folder, "files", file_name({**meta, "sha": sha}))
        if os.path.isfile(path):
            os.utime(path)
        else:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            write_bytes_atomic(Path(path), data)
            if int(sha[:2], 16) == 0:
                self._prune()
        return {"sha": sha, "meta": {**meta, "src": f"{ROUTE}/file/{file_name({**meta, 'sha': sha})}"}}

    def _prune(self) -> None:
        folder = os.path.join(self.folder, "files")
        try:
            files = sorted((e.stat().st_mtime, e.stat().st_size, e.path) for e in os.scandir(folder) if e.is_file())
            left, old = sum(s for _t, s, _p in files), time.time() - KEEP_S
            for when, size, path in files:
                if when < old or left > KEEP_BYTES:
                    os.remove(path)
                    left -= size
        except OSError:
            pass

    # -- the snapshot
    def look(self, uri: str) -> tuple[Optional[dict[str, Any]], bool]:
        """``(what the owner says of the thing now, whether its app runs)``; asked at most every few seconds."""
        ref = fm.parse_uri(uri)
        if ref is None:
            raise Failed("bad_uri", "The address of a thing is hoard://<app>/<kind>/<id>.", 400)
        with self._lock:
            when, row, running = self._looked.get(ref.uri, (0.0, None, False))
        if time.monotonic() - when < FRESH_S and when:
            return row, running
        running = bool(self.materials.status(ref.app)["running"])
        row = self.materials.look(ref.uri, fresh=running)
        with self._lock:
            self._looked[ref.uri] = (time.monotonic(), row, running)
            while len(self._looked) > 2000:
                self._looked.pop(next(iter(self._looked)))
        return row, running

    def take(self, uri: str, part: str = "", *, host: str = "", start: bool = True) -> dict[str, Any]:
        """The snapshot of a part of a thing as it is now. A stopped app is started when a person asks for its thing (``start``)."""
        ref = fm.parse_uri(uri)
        if ref is None:
            raise Failed("bad_uri", "The address of a thing is hoard://<app>/<kind>/<id>.", 400)
        part = normal_part(part) or inlays.part_of_locator(ref.locator)
        if host and self.holds(ref.uri, host):
            raise Failed("loop", "That document is already inside this thing: it would hold itself.")
        row, running = self.look(ref.uri)
        if not running and start and self.materials.status(ref.app)["can_start"]:
            why = self.materials.runner._ensure_running(ref.app)
            if why is None:
                with self._lock:
                    self._looked.pop(ref.uri, None)
                row, running = self.look(ref.uri)
        if row is None and running:
            raise Failed("not_found", "That thing no longer exists.", 404)
        key = (ref.uri, part, str((row or {}).get("revision") or ""))
        with self._lock:
            if key in self._taken and running:
                self._taken.move_to_end(key)
                return self._taken[key]
        view = self.materials.preview(ref.uri)
        if not view.get("ok"):
            raise Failed(str(view.get("reason") or "not_found"), str(view.get("error") or "That thing no longer exists."), int(view.get("status") or 404))
        made = _Cut(self, ref, view, row or {}, read_part(part), running).run()
        app_name = str(view.get("app_name") or ref.app)
        snap = {"ok": True, "v": inlays.VERSION, "uri": view.get("uri") or ref.uri, "part": part, "app": ref.app, "app_name": app_name, "kind": ref.kind,
                "type": view.get("type") or (row or {}).get("type") or "data", "title": view.get("title") or (row or {}).get("title") or ref.id,
                "revision": str(view.get("revision") or (row or {}).get("revision") or ""), "updated": view.get("updated") or (row or {}).get("updated"),
                "taken": fm.iso(time.time()), "blocks": made.blocks, "files": made.files, "seen": digest(made.blocks, part)}
        if running:
            with self._lock:
                self._taken[key] = snap
                while len(self._taken) > 300:
                    self._taken.popitem(last=False)
        return snap

    # -- how the originals are now
    def check(self, items: list[Mapping[str, Any]], host: str = "") -> dict[str, Any]:
        marks = [inlays.mark_of(i) for i in items[:500]]
        for uri in dict.fromkeys(m.uri for m in marks if m):                    # one question per thing, several at once
            self._pool.submit(self._quiet_look, uri)
        out = list(self._pool.map(lambda m: self._state(m, host) if m else {"state": "unknown", "why": "bad_uri"}, marks))
        if host:
            known = {(r["source_uri"], r["part"]): r for r in self.placed_rows("m.result_uri=?", (host,))}
            for mark, row in zip(marks, out):
                kept = known.get((mark.uri, mark.part)) if mark else None
                if kept and kept["state"] != row["state"]:
                    self.materials.write("UPDATE made SET options=? WHERE id=?", (json.dumps({**kept["options"], "state": row["state"]}, ensure_ascii=False), kept["id"]))
        return {"ok": True, "host": host, "items": out}

    def _quiet_look(self, uri: str) -> None:
        try:
            self.look(uri)
        except Exception:  # noqa: BLE001 - the answer of each item says it
            pass

    def _state(self, mark: inlays.Mark, host: str) -> dict[str, Any]:
        try:
            ref = fm.parse_uri(mark.uri)
            names = self.materials.registry().names
            if ref is None or ref.app not in names:
                return {"state": "unknown", "why": "not_installed"}
            row, running = self.look(mark.uri)
            status = self.materials.status(ref.app)
            about = {"app_name": names[ref.app], "running": running, "can_start": status["can_start"], "title_now": (row or {}).get("title"), "updated": (row or {}).get("updated")}
            if not running:                                       # a stopped app changes nothing: what the Hub kept is what there is
                if row and mark.revision and str(row["revision"]) == mark.revision:
                    return {**about, "state": "same"}
                return {**about, "state": "unknown", "why": "stopped" if row else "never_seen"}
            if row is None:
                return {**about, "state": "gone"}
            if mark.seen and mark.revision and str(row["revision"]) == mark.revision:
                return {**about, "state": "same"}
            if host and mark.live and self.holds(mark.uri, host):
                return {**about, "state": "unknown", "why": "loop"}
            snap = self.take(mark.uri, mark.part, start=False)
            return {**about, "state": "same"} if snap["seen"] == mark.seen else {**about, "state": "changed", "snapshot": snap}
        except Lost as error:
            return {"state": "lost", "why": str(error)}
        except Failed as error:
            return {"state": "gone"} if error.code == "not_found" else {"state": "unknown", "why": error.code}
        except Exception:  # noqa: BLE001 - one thing that fails does not leave the others without an answer
            logger.exception("%s could not be looked at", mark.uri)
            return {"state": "unknown", "why": "failed"}

    # -- who holds what: rows of the lineage
    def placed_rows(self, where: str, args: tuple = ()) -> list[dict[str, Any]]:
        """The embeds that match, each with its ``options`` read and ``part``, ``mode``, ``state`` at hand."""
        out = []
        for r in self.materials.rows(f"SELECT m.* FROM made m WHERE m.route='{inlays.ROUTE_ID}' AND {where} ORDER BY m.id", args):
            options = json.loads(r["options"] or "{}")
            out.append({**r, "options": options, **{k: str(options.get(k) or "") for k in ("part", "mode", "seen", "state")}})
        return out

    def holds(self, outer: str, inner: str) -> bool:
        """Whether ``outer`` is ``inner``, or has it inside at any depth."""
        if fm.same_thing(outer, inner):
            return True
        seen, todo = {outer}, [outer]
        while todo and len(seen) < 5000:
            for row in self.materials.rows(f"SELECT DISTINCT source_uri FROM made WHERE route='{inlays.ROUTE_ID}' AND result_uri=?", (todo.pop(),)):
                if fm.same_thing(row["source_uri"], inner):
                    return True
                if row["source_uri"] not in seen:
                    seen.add(row["source_uri"])
                    todo.append(row["source_uri"])
        return False

    def placed(self, body: Mapping[str, Any], who: str = "hub") -> dict[str, Any]:
        """Keep what a document holds: added to what is known, or instead of it when the list is ``complete``."""
        ref = fm.parse_uri(body.get("host"))
        if ref is None:
            raise Failed("bad_uri", "host must be hoard://<app>/<kind>/<id>.", 400)
        if who not in ("ui", "hub", ref.app):
            raise Failed("not_yours", "An app says what its own documents hold.", 403)
        host, title, store = ref.uri, " ".join(str(body.get("title") or "").split())[:300], self.materials
        marks = {m.key: m for m in (inlays.mark_of(i) for i in body.get("items") or []) if m and not fm.same_thing(m.uri, host)}
        new, gone = [], []
        with self._lock:
            known = {f"{r['source_uri']}|{r['part']}": r for r in self.placed_rows("m.result_uri=?", (host,))}
            title = title or next((r["result_title"] for r in known.values()), "")
            for key in ([k for k in known if k not in marks] if body.get("complete") else [k for k in body.get("gone") or [] if k in known and k not in marks]):
                gone.append(known[key]["source_uri"])
                store.write("DELETE FROM made WHERE id=?", (known[key]["id"],))
            for key, m in marks.items():
                old = known.get(key)
                options = {"part": m.part, "mode": m.mode, "seen": m.seen, "state": old["state"] if old and old["seen"] == m.seen else "same"}
                values = (title, m.title[:300], m.revision, json.dumps(options, ensure_ascii=False))
                if old is None:
                    new.append(m)
                    store.write("INSERT INTO made(flow_id, result_uri, result_type, result_title, app, source_uri, source_title, source_rev, route, options, whole, into_uri, ts) "
                                "VALUES('',?,?,?,?,?,?,?,?,?,0,?,?)", (host, "document", title, ref.app, m.uri, values[1], m.revision, inlays.ROUTE_ID, values[3], host, time.time()))
                elif values != (old["result_title"], old["source_title"], old["source_rev"], json.dumps(old["options"], ensure_ascii=False)):
                    store.write("UPDATE made SET result_title=?, source_title=?, source_rev=?, options=? WHERE id=?", (*values, old["id"]))
            left = {r["source_uri"] for r in self.placed_rows("m.result_uri=?", (host,))}
        refs = self.hub.facet("refs")
        if refs is not None:                                      # the same link in the family's graph, for «related»
            for m in new:
                refs.link(host, m.uri, "embeds", from_label=title, to_label=m.title, by=ref.app)
            for uri in set(gone) - left:
                refs.unlink(host, uri, "embeds")
        return {"ok": True, "host": host, "holds": len(left), "added": len(new), "removed": len(gone)}

    def around(self, uri: Any) -> dict[str, Any]:
        """Where a thing is embedded and what it has inside."""
        ref = fm.parse_uri(uri)
        if ref is None:
            raise Failed("bad_uri", "uri must be hoard://<app>/<kind>/<id>.", 400)
        names, kept = self.materials.registry().names, {}

        def about(address: str) -> dict[str, Any]:
            if address not in kept:
                other = fm.parse_uri(address)
                kept[address] = {"app": other.app if other else "", **((self.materials._kept(other) if other else None) or {})}
            return kept[address]

        def shown(r: Mapping[str, Any], side: str) -> dict[str, Any]:
            other, source = about(r[side + "_uri"]), about(r["source_uri"])
            now = source.get("revision")
            return {"uri": r[side + "_uri"], "app": other["app"], "app_name": names.get(other["app"], other["app"]), "title": other.get("title") or r[side + "_title"] or r[side + "_uri"],
                    "type": other.get("type"), "part": r["part"], "part_label": {"es": inlays.part_label(r["part"], "es", columns=True), "en": inlays.part_label(r["part"], "en", columns=True)}, "mode": r["mode"],
                    "behind": r["state"] == "changed" or bool(now and r["source_rev"] and now != r["source_rev"] and r["state"] not in ("same", "lost")), "state": r["state"], "since": fm.iso(r["ts"])}
        forms = tuple(ref.forms())
        spots = ",".join("?" * len(forms))
        return {"ok": True, "uri": ref.uri, "in": [shown(r, "result") for r in self.placed_rows(f"m.source_uri IN ({spots})", forms)][::-1],
                "holds": [shown(r, "source") for r in self.placed_rows(f"m.result_uri IN ({spots})", forms)]}

    # -- an original changed: whoever shows it is told
    def _changed(self, rows: list[dict[str, Any]]) -> None:
        for r in rows:
            if r["gone"]:                                         # a document that no longer exists holds nothing
                self.materials.write(f"DELETE FROM made WHERE route='{inlays.ROUTE_ID}' AND result_uri=?", (r["uri"],))
        moved = [r["uri"] for r in rows]
        if not moved or self._closed.is_set():
            return
        with self._lock:
            for uri in moved:
                self._looked.pop(uri, None)
            known = {r["uri"]: r["revision"] for r in rows}
            spots = ",".join("?" * len(moved[:400]))
            hosts = {r["result_uri"] for r in self.placed_rows(f"m.source_uri IN ({spots})", tuple(moved[:400])) if known.get(r["source_uri"]) != r["source_rev"]}
            fresh = [h for h in hosts if h not in self._waiting]
            for host in hosts:
                self._waiting[host] = time.monotonic()
        for host in fresh:
            timer = threading.Timer(TELL_AFTER_S, self._tell, (host,))
            timer.daemon = True
            timer.start()

    def _tell(self, host: str) -> None:
        with self._lock:
            when = self._waiting.pop(host, None)
        if when is None or self._closed.is_set():
            return
        from .contract import app_request
        ref = fm.parse_uri(host)
        try:
            if ref is None or not self.materials.status(ref.app)["running"]:
                return                                            # it looks by itself when the document is opened
            app = self.hub.get(ref.app)
            status, body = app_request(self.hub.reachable(app), "POST", f"{inlays.PATH}/check", {"host": host}, timeout=120.0)
            changed = [i for i in (body or {}).get("items") or [] if i.get("state") == "changed"] if status == 200 and isinstance(body, dict) else []
            if changed:
                title = next((r["result_title"] for r in self.placed_rows("m.result_uri=?", (host,))), "")
                self.hub.events.emit("embeds.changed", {"host": host, "title": title, "sources": [i["uri"] for i in changed][:20]})
        except Exception:  # noqa: BLE001 - the document looks by itself when it is opened
            logger.debug("%s was not told that something it shows has changed", host, exc_info=True)

    # -- HTTP and tools
    def _answer(self, work: Any) -> dict[str, Any]:
        try:
            return work()
        except Failed as error:
            return {"ok": False, "status": error.status, "reason": error.code, "error": str(error), **error.more}

    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        if req.path == ROUTE:
            return self._answer(lambda: self.around(req.q("uri")))
        if req.path == ROUTE + "/take":
            return self._answer(lambda: self.take(req.q("uri") or "", req.q("part") or "", host=req.q("host") or "", start=req.q("start") != "0"))
        if req.path.startswith(ROUTE + "/file/"):
            name = req.path.rsplit("/", 1)[1]
            path = os.path.join(self.folder, "files", name)
            if not inlays._FILE.fullmatch(name) or not os.path.isfile(path):
                return {"ok": False, "status": 404, "reason": "not_found", "error": "not found"}
            with open(path, "rb") as fh:
                return Reply(body=fh.read(), content_type=fm.mime_of(fm.type_of_file(name)),
                             headers={"Cache-Control": inlays.IMMUTABLE, "Content-Security-Policy": inlays.FILE_POLICY, "X-Content-Type-Options": "nosniff"})
        return None

    def post(self, req: Request) -> Optional[Any]:
        if req.path not in (ROUTE + "/check", ROUTE + "/placed"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        body = req.body if isinstance(req.body, dict) else {}
        if req.path.endswith("/check"):
            return self._answer(lambda: self.check([i for i in body.get("items") or [] if isinstance(i, dict)], str(body.get("host") or "")))
        return self._answer(lambda: self.placed(body, str(req.caller() or "hub")))

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        uri = {"type": "string", "description": "hoard://<app>/<kind>/<id>"}
        return [{
            "name": "hub_embeds", "annotations": {"readOnlyHint": True},
            "description": "Where a thing is embedded and what a document has inside / dónde está incrustada una cosa y qué tiene dentro un documento.\nBoth lists with title, app, part, "
                           "live or fixed, and whether the original has changed since (behind). To embed a thing, the app of the document has embed_make. Keywords: incrustado, dónde se usa, "
                           "embedded in, transclusion, backlinks.",
            "inputSchema": {"type": "object", "properties": {"uri": uri}, "required": ["uri"], "additionalProperties": False}}]

    def handlers(self) -> dict[str, Any]:
        def around(a: dict[str, Any]) -> dict[str, Any]:
            answer = self._answer(lambda: self.around(a.get("uri")))
            answer.pop("status", None)
            return answer
        return {"hub_embeds": around}


class _Cut:
    """One thing being cut: its preview, what else has to be asked for, and the blocks and files that come out."""

    def __init__(self, facet: EmbedsFacet, ref: fm.Ref, view: Mapping[str, Any], row: Mapping[str, Any], part: Mapping[str, Any], running: bool):
        self.facet, self.ref, self.view, self.part, self.running = facet, ref, view, part, running
        formats = row.get("formats") or []
        self.formats: list[str] = json.loads(formats) if isinstance(formats, str) else list(formats)
        self.type = str(view.get("type") or row.get("type") or "data").split("/")[0]
        self.blocks: list[dict[str, Any]] = []
        self.files: dict[str, dict[str, Any]] = {}

    def run(self) -> "_Cut":
        blocks = [b for b in self.view.get("blocks") or [] if isinstance(b, dict)]
        if "block" in self.part:
            if self.part["block"] >= len(blocks):
                raise Lost("That view of the thing is no longer there.")
            chosen = [blocks[self.part["block"]]]
        elif self.type in CARDS:
            chosen = self._card(blocks)
        else:
            chosen = [next((b for b in blocks if b.get("as") != "facts"), blocks[0] if blocks else {"as": "text", "text": str(self.view.get("summary") or self.view.get("title") or "")})]
            if any(k in self.part for k in ("quote", "section")):
                chosen = [next((b for b in blocks if b.get("as") == "text"), {"as": "text", "text": ""})]
            elif "page" in self.part:
                chosen = [next((b for b in blocks if b.get("as") in ("document", "gallery")), chosen[0])]
            elif "rows" in self.part or "cols" in self.part or "show" in self.part:
                chosen = [next((b for b in blocks if b.get("as") == "table"), {"as": "table", "columns": [], "rows": []})]
        for block in chosen:
            made = getattr(self, "_" + str(block.get("as")), self._other)(block)
            self.blocks += made if isinstance(made, list) else [made] if made else []
        if not self.blocks:
            raise Failed("nothing", "There is nothing of that thing to show.")
        return self

    @staticmethod
    def _card(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for kinds in (("image", "gallery", "mesh", "audio", "colors"), ("facts",), ("text",), ("table", "link", "place")):
            one = next((b for b in blocks if b.get("as") in kinds), None)
            if one and (len(out) < 3 or not out):
                out.append({**one, "text": _start(str(one.get("text") or ""), 700)} if one.get("as") == "text" else one)
        return out or blocks[:1]

    # -- bytes
    def keep(self, data: bytes, ext: str) -> dict[str, str]:
        made = self.facet._file(data, ext)
        self.files[made["sha"]] = made["meta"]
        return {"file": made["sha"]}

    def fetch(self, src: Any, limit: int) -> tuple[bytes, str]:
        """The bytes behind an address of the preview and their extension; empty when they cannot be had or are too many."""
        if not isinstance(src, str) or not src.startswith("/api/things/asset?"):
            return b"", ""
        query = parse_qs(urlsplit(src).query)
        app, inner = query["app"][0], query["src"][0]
        if self.running:
            status, headers, body = self.facet.materials.fetch(app, inner, timeout=120.0)
            if status != 200:
                return b"", ""
            kind = str(headers.get("content-type") or "")
        else:
            got = self.facet.materials.asset(app, inner)
            if not isinstance(got, Reply) or not got.body:
                return b"", ""
            body, kind = got.body, got.content_type
        return (body, _ext(kind, body)) if len(body) <= limit else (b"", "")

    def material(self, wanted: Iterable[str]) -> tuple[bytes, str]:
        """The thing exported in the first of these formats it has, or ``(b"", "")``."""
        have = [w for w in wanted if w in self.formats]
        if not have or not self.running:
            return b"", ""
        got = self.facet.materials.take(self.ref.uri, ",".join(have))
        if not got.get("ok"):
            return b"", ""
        if got.get("path"):
            with open(got["path"], "rb") as fh:
                return fh.read(), str(got["type"])
        return fm.raw_bytes(got), str(got["type"])

    # -- each kind of block
    def _table(self, block: Mapping[str, Any]) -> dict[str, Any]:
        columns, rows = list(block.get("columns") or []), list(block.get("rows") or [])
        data, kind = self.material(TABLE_FORMATS)
        if data:
            try:
                found = read_table(data, kind)
                if found[0]:
                    columns, rows = found
            except Exception:  # noqa: BLE001 - the preview's rows are still good
                logger.debug("the table of %s could not be read", self.ref.uri, exc_info=True)
        cut = cut_table(columns, rows, self.part)
        show = str(self.part.get("show") or "")
        if show not in inlays.CHARTS:
            return cut
        from .table_chart import HIGH, WIDE, chart_svg, series_of
        try:
            svg = chart_svg(cut["columns"], cut["rows"], show).encode("utf-8")
        except ValueError:
            raise Failed("no_figures", "That part of the table has no figures to draw.", 422) from None
        axis, points, series = series_of(cut["columns"], cut["rows"])          # the figures too: an app with charts of its own draws it as one
        out = {**cut, "as": "chart", "chart": show, "axis": axis, "points": points, "series": [{"name": n, "values": v} for n, v in series],
               "vector": self.keep(svg, "svg"), "width": WIDE, "height": HIGH}
        try:
            out["image"] = self.keep(picture_of_page(svg, 1, "svg", WIDE * 3)[0], "png")
        except ImportError:
            pass
        return out

    def _picture(self, data: bytes, ext: str, block: Mapping[str, Any], cut: bool = True) -> Optional[dict[str, Any]]:
        if not data:
            return None
        out: dict[str, Any] = {"as": "image", "alt": str(block.get("alt") or self.view.get("title") or "")}
        if ext == "svg":
            out["vector"] = self.keep(data, "svg")
            try:
                drawn = picture_of_page(data, 1, "svg", 2000)
                data, ext = drawn[0], "png"
            except Exception:  # noqa: BLE001 - the drawing alone, then
                return {**out, "src": out["vector"], **{k: block[k] for k in ("width", "height") if block.get(k)}}
        if cut and self.part.get("area"):
            data, ext = crop_image(data, self.part["area"])
            out.pop("vector", None)
        wide, high = _size(data) or (block.get("width"), block.get("height"))
        return {**out, "src": self.keep(data, {"jpeg": "jpg"}.get(ext, ext)), **({"width": wide, "height": high} if wide and high else {})}

    def _image(self, block: Mapping[str, Any]) -> Optional[dict[str, Any]]:
        data, ext = b"", ""
        if self.type == "image":                                  # the picture itself, and not the small one of the preview
            data, kind = self.material([f for f in self.formats if f in PICTURES])
            ext = kind.partition("/")[2]
        if not data or len(data) > MAX_IMAGE:
            data, ext = self.fetch(block.get("src"), MAX_IMAGE)
        return self._picture(data, ext, block)

    def _gallery(self, block: Mapping[str, Any]) -> Optional[dict[str, Any]]:
        images, page = block.get("images") or [], int(self.part.get("page") or 1)
        if page > len(images):
            if page > int(block.get("total") or len(images)):
                raise Lost(f"There is no longer a page {page}.")
            data, _kind = self.material(("document/pdf", "deck/pdf"))
            if data:
                return self._page(data, page)
            raise Failed("no_page", f"Page {page} cannot be shown.")
        chosen = images[page - 1]
        return self._picture(*self.fetch(chosen.get("src"), MAX_IMAGE), {**chosen})

    def _page(self, data: bytes, page: int) -> dict[str, Any]:
        png, _w, _h, pages = picture_of_page(data, page)
        return {**(self._picture(png, "png", {"alt": f"{self.view.get('title') or ''}, {page}"}) or {}), "page": page, "pages": pages}

    def _document(self, block: Mapping[str, Any]) -> Optional[dict[str, Any]]:
        page = int(self.part.get("page") or 1)
        data, _ = self.fetch(block.get("src"), 200_000_000)
        if data[:5] != b"%PDF-":
            data, _ = self.material(("document/pdf",))
        if data[:5] == b"%PDF-":
            try:
                return self._page(data, page)
            except ImportError:
                pass
        if page == 1 and block.get("image"):
            return self._picture(*self.fetch(block["image"], MAX_IMAGE), {})
        raise Failed("no_page", f"Page {page} cannot be shown.")

    def _text(self, block: Mapping[str, Any]) -> Any:
        text, form = str(block.get("text") or ""), str(block.get("format") or "plain")
        if self.type not in CARDS and (block.get("truncated") or self.part.get("quote") or self.part.get("section")):
            data, kind = self.material(TEXT_FORMATS)
            if data:
                text, form = data.decode("utf-8", "replace"), "markdown" if kind.endswith(("markdown", "/md")) else "plain"
        cut, quoted = cut_text(text.replace("\r\n", "\n"), self.part)
        if not cut.strip():
            return None
        out = {"as": "text", "text": _start(cut, inlays.MAX_TEXT), "format": "plain" if quoted else form}
        return {**out, **({"quote": True} if quoted or self.type == "quote" else {})}

    def _code(self, block: Mapping[str, Any]) -> dict[str, Any]:
        return {"as": "code", "text": str(block.get("text") or "")[:inlays.MAX_TEXT], "language": block.get("language") or ""}

    def _mesh(self, block: Mapping[str, Any]) -> Any:
        from . import mesh_picture
        view = tuple(self.part.get("view") or mesh_picture.VIEW)
        data, ext = self.fetch(block.get("src"), 200_000_000)
        out: dict[str, Any] = {"as": "mesh", "format": str(block.get("format") or ext), "view": [round(v, 3) for v in view]}
        if block.get("size_mm"):
            out["size_mm"] = block["size_mm"]
        if data:
            try:
                import tempfile
                with tempfile.TemporaryDirectory() as folder:
                    path = os.path.join(folder, "piece." + (ext or "stl"))
                    with open(path, "wb") as fh:
                        fh.write(data)
                    png, wide, high = mesh_picture.trim(mesh_picture.render(path, view))
                    out.update(image=self.keep(png, "png"), width=wide, height=high)
            except Exception:  # noqa: BLE001 - no numpy, or a file it does not read: the app's own picture
                logger.debug("the piece of %s could not be drawn", self.ref.uri, exc_info=True)
            if len(data) <= MAX_MESH:
                out["src"] = self.keep(data, ext or "stl")
        if "image" not in out and block.get("image"):
            shown = self._picture(*self.fetch(block["image"], MAX_IMAGE), {}, cut=False)
            if shown:
                out["image"] = shown["src"]
        return out if "image" in out or "src" in out else None

    def _sound(self, block: Mapping[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {k: block[k] for k in ("seconds", "chapters") if block.get(k)}
        a, b = self.part.get("t") or (0, None)
        long = float(block.get("seconds") or 0)
        if self.part.get("t"):
            if long and a >= long:
                raise Lost("The recording no longer gets that far.")
            out.update({"from": a, "to": b if b is not None else long or None, "seconds": round((b or long or a) - a, 2)})
        lines = [l for l in block.get("lines") or [] if isinstance(l, Mapping) and float(l.get("to") or l.get("at") or 0) >= a and (b is None or float(l.get("at") or 0) <= b)]
        if lines:
            out["lines"] = lines[:200]
        return out

    def _audio(self, block: Mapping[str, Any]) -> dict[str, Any]:
        out = {"as": "audio", **self._sound(block)}
        data, ext = self.fetch(block.get("src"), MAX_SOUND)
        if data:
            out["src"] = self.keep(data, ext or "mp3")
        peaks, long = [float(p) for p in block.get("peaks") or []], float(block.get("seconds") or 0)
        if peaks and out.get("from") is not None and long:
            peaks = peaks[int(out["from"] / long * len(peaks)):max(int(out["from"] / long * len(peaks)) + 1, int((out.get("to") or long) / long * len(peaks)))]
        if peaks:
            out["peaks"] = [round(p, 3) for p in peaks]
            try:
                png, svg = picture_of_sound(peaks)
                out["poster"], out["vector"] = self.keep(png, "png"), self.keep(svg, "svg")
            except ImportError:
                pass
        return out

    def _video(self, block: Mapping[str, Any]) -> dict[str, Any]:
        out = {"as": "video", **self._sound(block)}
        data, ext = self.fetch(block.get("src"), MAX_VIDEO)
        if data:
            out["src"] = self.keep(data, ext or "mp4")
        poster, kind = _frame(data, ext, float(out.get("from") or min(1.0, float(block.get("seconds") or 0) / 2))) if data and ("from" in out or not block.get("poster")) else (b"", "")
        if not poster and block.get("poster"):
            poster, kind = self.fetch(block["poster"], MAX_IMAGE)
        if poster:
            out["poster"] = self.keep(poster, {"jpeg": "jpg"}.get(kind, kind))
        return out

    def _link(self, block: Mapping[str, Any]) -> dict[str, Any]:
        out = {k: block[k] for k in ("as", "url", "title", "site", "lat", "lon", "label") if block.get(k) not in (None, "")}
        shown = self._picture(*self.fetch(block.get("image"), MAX_IMAGE), {}, cut=False) if block.get("image") else None
        return {**out, **({"image": shown["src"]} if shown else {})}

    _place = _link

    def _other(self, block: Mapping[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in block.items() if k in ("as", "items")}


def _start(text: str, limit: int) -> str:
    """The first ``limit`` characters, cut at the end of a sentence or a word."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    at = max(head.rfind(". "), head.rfind("\n"))
    return (head[:at + 1] if at > limit * 0.5 else head[:head.rfind(" ")] + "…").rstrip()


def _ext(kind: str, body: bytes) -> str:
    kind = kind.split(";")[0].strip().lower()
    if body[:4] == b"glTF":
        return "glb"
    known = {"image/jpeg": "jpg", "image/svg+xml": "svg", "model/stl": "stl", "model/gltf-binary": "glb", "application/pdf": "pdf", "audio/mpeg": "mp3", "audio/mp4": "m4a",
             "video/quicktime": "mov", "audio/x-wav": "wav", "video/x-matroska": "mkv"}
    tail = kind.partition("/")[2]
    return known.get(kind) or (tail if re.fullmatch(r"[a-z0-9]{2,5}", tail) else "stl" if body[80:84] and b"facet" in body[:400] else "bin")


def _size(data: bytes) -> Optional[tuple[int, int]]:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as image:
            return image.size
    except Exception:  # noqa: BLE001 - no Pillow, or a format it does not read
        return None


def _frame(data: bytes, ext: str, at: float) -> tuple[bytes, str]:
    """A still of a video at a second, with ffmpeg when it is there."""
    import subprocess
    import tempfile

    from .._process import run_hidden
    from .eyes_render import find_program
    tool = find_program("ffmpeg")
    if not tool:
        return b"", ""
    try:
        with tempfile.TemporaryDirectory() as folder:
            source = os.path.join(folder, "video." + (ext or "mp4"))
            with open(source, "wb") as fh:
                fh.write(data)
            done = run_hidden([tool, "-v", "error", "-ss", str(at), "-i", source, "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60)
            return (done.stdout, "png") if done.returncode == 0 and done.stdout else (b"", "")
    except (OSError, subprocess.SubprocessError):
        return b"", ""


__all__ = ["EmbedsFacet", "read_table", "cut_table", "cut_text", "crop_image", "picture_of_page"]
