"""The tray: what the person carries from one app to another, the same in every window because the Hub keeps it.

An item is a thing of the family (``hoard://…``) or something that is no app's yet: a text, a web address, a file. The
gestures of every page draw it (``docs/commons/gestures.md``); an agent leaves things there with ``hub_tray_add``.

``GET /api/tray?rev=`` (``same: true`` when nothing changed since that ``rev``) · ``POST /api/tray/add {items: [{uri|text|url|path, title?, type?}]}`` · ``/remove {id|uri}`` ·
``/clear`` · ``/undo`` (what left last comes back) · ``/order {ids}`` · ``/file {name, type?, data}`` (base64) ·
``GET /api/tray/file/<id>`` (its bytes, with ranges). Every answer carries ``items``, and ``tray.changed`` goes out.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import mimetypes
import re
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlsplit

from ..ids import new_ulid
from ..sqlkit import Database
from .facets import Facet, Reply, Request, deny_anonymous

ROUTE = "/api/tray"
FILE_ROUTE = "/api/tray/file"
MAX_FILE = 60 * 1024 * 1024
MAX_BODY = MAX_FILE * 4 // 3 + 4096
MAX_ITEMS = 60
MAX_TEXT = 200_000
#: What left the tray is kept this long, so it can come back.
KEEP_S = 7 * 86400
_URI = re.compile(r"hoard://[a-z0-9][a-z0-9_-]*/[^/?#\s]+/\S+", re.IGNORECASE)
_TYPES = {".stl": "mesh/stl", ".3mf": "mesh/3mf", ".glb": "mesh/glb", ".gltf": "mesh/gltf", ".obj": "mesh/obj", ".ply": "mesh/ply", ".step": "mesh/step",
          ".gcode": "print/gcode", ".pdf": "document/pdf", ".docx": "document/docx", ".odt": "document/odt", ".epub": "document/epub", ".pptx": "deck/pptx",
          ".csv": "table/csv", ".tsv": "table/tsv", ".xlsx": "table/xlsx", ".parquet": "table/parquet", ".md": "text/markdown", ".txt": "text/plain",
          ".srt": "text/srt", ".html": "page/html", ".json": "data/json", ".zip": "data/zip", ".ics": "deadline/ics", ".geojson": "place/geojson",
          ".svg": "image/svg", ".jpg": "image/jpeg", ".m4a": "audio/m4a", ".mp3": "audio/mp3", ".mkv": "video/mkv", ".mov": "video/mov"}


def material_of(name: str, mime: str = "") -> str:
    """The material a file is (``mesh/stl``), from its name and then from its MIME type."""
    known = _TYPES.get(Path(name).suffix.lower())
    if known:
        return known
    kind, _, form = (mime or mimetypes.guess_type(name)[0] or "").partition("/")
    if kind in ("image", "audio", "video"):
        return f"{kind}/{form.removeprefix('x-').split(';')[0] or 'data'}"
    return "text/plain" if kind == "text" else "data/" + (Path(name).suffix.lstrip(".").lower() or "bin")


def serve(path: Path, req: Request, mime: str = "") -> Reply:
    """A file of this computer as an answer, whole or the part that was asked for."""
    size, kind = path.stat().st_size, mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    headers = {"Accept-Ranges": "bytes", "X-Content-Type-Options": "nosniff"}
    if kind.split(";")[0] in ("text/html", "image/svg+xml", "application/xhtml+xml"):
        headers["Content-Security-Policy"] = "sandbox"
    asked = re.fullmatch(r"bytes=(\d*)-(\d*)", str((req.headers or {}).get("Range") or ""))
    with open(path, "rb") as fh:
        if not asked or not any(asked.groups()):
            return Reply(body=fh.read(), content_type=kind, headers=headers)
        first = int(asked[1]) if asked[1] else max(0, size - int(asked[2]))
        last = min(size - 1, int(asked[2])) if asked[1] and asked[2] else size - 1
        if first > last:
            return Reply(status=416, body=b"", headers={"Content-Range": f"bytes */{size}"})
        fh.seek(first)
        return Reply(status=206, body=fh.read(last - first + 1), content_type=kind, headers={**headers, "Content-Range": f"bytes {first}-{last}/{size}"})


class TrayFacet(Facet):
    id = "tray"

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.folder = Path(hub.config.data_dir) / "tray"
        self.db = Database(Path(hub.config.data_dir) / "tray.db", migrations=[
            "CREATE TABLE tray (id TEXT PRIMARY KEY, uri TEXT, title TEXT NOT NULL DEFAULT '', type TEXT NOT NULL DEFAULT '', app TEXT NOT NULL DEFAULT '', "
            "text TEXT, url TEXT, path TEXT, mime TEXT NOT NULL DEFAULT '', bytes INTEGER NOT NULL DEFAULT 0, own INTEGER NOT NULL DEFAULT 0, "
            "pos REAL NOT NULL, added REAL NOT NULL, gone REAL);"
            "CREATE INDEX tray_here ON tray(gone, pos);",
        ])

    def close(self) -> None:
        self.db.close()

    # ---- what is there
    def _row(self, row: Any) -> dict[str, Any]:
        out = {k: row[k] for k in ("id", "uri", "title", "type", "app", "text", "url", "path") if row[k]}
        out["added"] = row["added"]
        if not row["uri"]:
            out["preview"] = self._preview(row)
            capture = self.hub.facet("capture")
            goes = capture.goes(row["id"]) if hasattr(capture, "goes") else None
            if goes:
                out["goes"] = goes
        return out

    def became(self, key: str, uri: str, title: str) -> None:
        """A loose piece was taken to an app: what is carried from now on is the thing it became."""
        kind = (self._known(uri) or {}).get("type") or ""
        self.db.execute("UPDATE tray SET uri=?, title=?, type=CASE WHEN ?='' THEN type ELSE ? END, app=?, text=NULL, url=NULL WHERE id=?",
                        (uri, title[:300], kind, kind, uri[8:].split("/")[0].lower(), key))
        self._changed()

    def _read_loose(self, keys: list[str]) -> None:
        """Let the capture door read what has just been left, so each piece can say where it would go."""
        capture = self.hub.facet("capture")
        if hasattr(capture, "from_tray"):
            for row in self.db.query(f"SELECT * FROM tray WHERE uri IS NULL AND id IN ({','.join('?' * len(keys))})", tuple(keys)):
                capture.from_tray(dict(row))

    def _preview(self, row: Any, src: str = "") -> dict[str, Any]:
        """What a loose thing looks like. ``src``: the address of its bytes, when it is not in the tray."""
        src, kind, name = src or f"{FILE_ROUTE}/{quote(row['id'])}", row["type"].split("/")[0], row["title"]
        if row["text"]:
            block: dict[str, Any] = {"as": "text", "text": row["text"][:6000], "format": "markdown" if row["type"] == "text/markdown" else "plain",
                                     "truncated": len(row["text"]) > 6000}
        elif row["url"]:
            block = {"as": "link", "url": row["url"], "title": name, "site": (urlsplit(row["url"]).hostname or "").removeprefix("www.")}
        elif kind in ("image", "audio", "video"):
            block = {"as": kind, "src": src, "alt": name}
        elif row["type"] in ("mesh/stl", "mesh/glb"):
            block = {"as": "mesh", "src": src, "format": row["type"][5:]}
        elif row["type"] == "document/pdf":
            block = {"as": "document", "src": src}
        elif kind in ("text", "code") or row["type"] in ("table/csv", "table/tsv", "data/json"):
            try:
                with open(row["path"], encoding="utf-8", errors="replace") as fh:
                    head = fh.read(6001)
            except OSError:
                head = ""
            block = {"as": "text" if kind == "text" else "code", "text": head[:6000], "format": "markdown" if row["type"] == "text/markdown" else "plain", "truncated": len(head) > 6000}
        else:
            block = {"as": "facts", "items": [{"label": {"es": "Archivo", "en": "File"}, "value": name},
                                              {"label": {"es": "Tamaño", "en": "Size"}, "value": f"{row['bytes'] / 1048576:.1f} MB"}]}
        return {"ok": True, "v": 1, "title": name, "type": row["type"], "blocks": [block]}

    def items(self, _args: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        items = [self._row(r) for r in self.db.query("SELECT * FROM tray WHERE gone IS NULL ORDER BY pos, id")]
        return {"ok": True, "rev": hashlib.sha1(json.dumps(items, sort_keys=True).encode()).hexdigest()[:12], "items": items}      # noqa: S324

    def _changed(self, extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        out = {**self.items(), **(extra or {})}
        self.hub.events.emit("tray.changed", {"count": len(out["items"])}, source="hub")
        return out

    # ---- coming and going
    def _put(self, *, uri: Optional[str] = None, title: str = "", type: str = "", app: str = "", text: Optional[str] = None, url: Optional[str] = None,
             path: Optional[str] = None, mime: str = "", size: int = 0, own: bool = False, id: Optional[str] = None) -> str:
        now = time.time()
        for column, value in (("uri", uri), ("url", url), ("path", path)):
            if value and (known := self.db.one(f"SELECT id FROM tray WHERE {column}=? AND gone IS NULL", (value,))):
                self.db.execute("UPDATE tray SET pos=?, title=CASE WHEN ?='' THEN title ELSE ? END WHERE id=?", (now, title, title, known["id"]))
                return str(known["id"])
        key = id or new_ulid()
        self.db.execute("INSERT INTO tray(id, uri, title, type, app, text, url, path, mime, bytes, own, pos, added) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (key, uri, title[:300], type[:80], app, text, url, path, mime, size, int(own), now, now))
        extra = self.db.query("SELECT id FROM tray WHERE gone IS NULL ORDER BY pos DESC LIMIT -1 OFFSET ?", (MAX_ITEMS,))
        for row in extra:
            self.db.execute("UPDATE tray SET gone=? WHERE id=?", (now, row["id"]))
        self._forget(now - KEEP_S)
        return key

    def _forget(self, before: float) -> None:
        for row in self.db.query("SELECT id, path, own FROM tray WHERE gone < ?", (before,)):
            if row["own"] and row["path"]:
                Path(row["path"]).unlink(missing_ok=True)
            self.db.execute("DELETE FROM tray WHERE id=?", (row["id"],))

    def add(self, args: dict[str, Any]) -> dict[str, Any]:
        items = args.get("items")
        if items is None:
            items = [args]
        if not isinstance(items, list) or not items:
            return {"ok": False, "status": 400, "error": "items: a list of {uri}, {text}, {url} or {path}"}
        added = []
        for item in items[:MAX_ITEMS]:
            item = {"uri": item} if isinstance(item, str) else item
            if not isinstance(item, dict):
                continue
            uri, title, kind = (str(item.get(k) or "").strip() for k in ("uri", "title", "type"))
            if uri:
                if not _URI.fullmatch(uri):
                    return {"ok": False, "status": 400, "error": f"not an address of the family: {uri[:200]}"}
                if not title or not kind:
                    known = self._known(uri)
                    title, kind = title or known.get("title") or "", kind or known.get("type") or ""
                added.append(self._put(uri=uri, title=title, type=kind, app=uri[8:].split("/")[0].lower()))
            elif item.get("url"):
                url = str(item["url"]).strip()
                if urlsplit(url).scheme not in ("http", "https"):
                    return {"ok": False, "status": 400, "error": "url must start with http:// or https://"}
                added.append(self._put(url=url, title=title or (urlsplit(url).hostname or url), type="link/url"))
            elif item.get("path"):
                path = Path(str(item["path"]))
                if path.is_absolute() and path.is_dir():
                    return {"ok": False, "status": 400, "error": f"{path.name} es una carpeta: abre y elige sus archivos / {path.name} is a folder: open it and choose its files"}
                if not path.is_absolute() or not path.is_file():
                    return {"ok": False, "status": 404, "error": f"no such file: {path}"}
                added.append(self._put(path=str(path), title=title or path.name, type=kind or material_of(path.name), size=path.stat().st_size))
            elif str(item.get("text") or "").strip():
                text = str(item["text"])[:MAX_TEXT]
                added.append(self._put(text=text, title=title or " ".join(text.split())[:60], type=kind or "text/plain"))
        if not added:
            return {"ok": False, "status": 400, "error": "nothing to leave in the tray"}
        self._read_loose(added)
        return self._changed({"added": added})

    def _known(self, uri: str) -> dict[str, Any]:
        """What the Hub already knows of a thing (its title and type), without asking its app."""
        facet = self.hub.facet("materials")
        try:
            got = facet.one(uri) if facet is not None and hasattr(facet, "one") else None
        except Exception:  # noqa: BLE001 - a name is a nicety
            got = None
        got = got if isinstance(got, dict) else {}
        return got.get("thing") if isinstance(got.get("thing"), dict) else got

    def add_file(self, args: dict[str, Any]) -> dict[str, Any]:
        name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(args.get("name") or "").strip())[-150:] or "file"
        try:
            data = base64.b64decode(str(args.get("data") or ""), validate=True)
        except (binascii.Error, ValueError):
            return {"ok": False, "status": 400, "error": "data must be base64"}
        if not data or len(data) > MAX_FILE:
            return {"ok": False, "status": 413 if data else 400, "error": f"a file of up to {MAX_FILE // 1048576} MB"}
        key, mime = new_ulid(), str(args.get("type") or "")
        target = self.folder / key / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        self._put(id=key, path=str(target), title=str(args.get("title") or name), type=material_of(name, mime), mime=mime, size=len(data), own=True)
        self._read_loose([key])
        return self._changed({"added": [key]})

    def remove(self, args: dict[str, Any]) -> dict[str, Any]:
        column, value = ("uri", args["uri"]) if args.get("uri") else ("id", args.get("id"))
        if not isinstance(value, str) or not value:
            return {"ok": False, "status": 400, "error": "the id or the uri of what leaves"}
        n = self.db.execute(f"UPDATE tray SET gone=? WHERE {column}=? AND gone IS NULL", (time.time(), value)).rowcount
        return self._changed({"removed": n})

    def clear(self, _args: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        n = self.db.execute("UPDATE tray SET gone=? WHERE gone IS NULL", (time.time(),)).rowcount
        return self._changed({"removed": n})

    def undo(self, _args: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        last = self.db.one("SELECT max(gone) AS t FROM tray")
        n = self.db.execute("UPDATE tray SET gone=NULL WHERE gone=?", (last["t"],)).rowcount if last and last["t"] else 0
        return self._changed({"restored": n})

    def order(self, args: dict[str, Any]) -> dict[str, Any]:
        ids = args.get("ids")
        if not isinstance(ids, list):
            return {"ok": False, "status": 400, "error": "ids: the items in their new order"}
        now = time.time()
        for i, key in enumerate(ids[:MAX_ITEMS]):
            self.db.execute("UPDATE tray SET pos=? WHERE id=?", (now - 1 + i * 0.001, str(key)))
        return self._changed()

    def file(self, key: str, req: Request) -> Any:
        row = self.db.one("SELECT * FROM tray WHERE id=?", (key,))
        if row is not None and (row["text"] or row["url"]):              # dragged out of the window, a text and an address are files too
            body = row["text"] or f"[InternetShortcut]\r\nURL={row['url']}\r\n"
            return Reply(body=body.encode("utf-8"), content_type="text/plain; charset=utf-8", headers={"X-Content-Type-Options": "nosniff"})
        if row is None or not row["path"] or not Path(row["path"]).is_file():
            return {"ok": False, "status": 404, "error": "that file is no longer in the tray"}
        return serve(Path(row["path"]), req, row["mime"])

    # ---- routes and tools
    def get(self, req: Request) -> Optional[Any]:
        if req.path == ROUTE:
            if denied := deny_anonymous(req):
                return denied
            got = self.items()                       # a page that already has this asks again every few seconds
            return {"ok": True, "rev": got["rev"], "same": True} if req.q("rev") == got["rev"] else got
        if req.path.startswith(FILE_ROUTE + "/"):
            return deny_anonymous(req) or self.file(req.path[len(FILE_ROUTE) + 1:], req)
        return None

    def post(self, req: Request) -> Optional[Any]:
        does = {"add": self.add, "file": self.add_file, "remove": self.remove, "clear": self.clear, "undo": self.undo, "order": self.order}
        run = does.get(req.path.removeprefix(ROUTE + "/")) if req.path.startswith(ROUTE + "/") else None
        return None if run is None else deny_anonymous(req) or run(req.body if isinstance(req.body, dict) else {})

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [
            {"name": "hub_tray", "description": "What the person has in the tray: things they are carrying from one app to another (addresses, texts, links, "
                                                "files). Keywords: bandeja, lo que tengo a mano, tray, carry, clipboard.",
             "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
            {"name": "hub_tray_add", "description": "Leave things in the tray, where the person sees them in every window: a thing of the family by its hoard:// "
                                                    "address, a text, a web address or a local file. Keywords: déjame en la bandeja, put in the tray.",
             "inputSchema": {"type": "object", "properties": {"items": {"type": "array", "minItems": 1, "items": {"type": "object", "properties": {
                 "uri": {"type": "string", "description": "hoard://<app>/<kind>/<id>"}, "text": {"type": "string"}, "url": {"type": "string"},
                 "path": {"type": "string", "description": "Absolute path of a local file."}, "title": {"type": "string"},
                 "type": {"type": "string", "description": "Its material, such as document/pdf; worked out when missing."}}}}}, "required": ["items"]}},
            {"name": "hub_tray_remove", "description": "Take one thing out of the tray, by its id or its hoard:// address. hub_tray_undo brings it back.",
             "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "uri": {"type": "string"}}}},
            {"name": "hub_tray_undo", "description": "Bring back what left the tray last.", "inputSchema": {"type": "object", "properties": {}}},
        ]

    def handlers(self) -> dict[str, Any]:
        return {"hub_tray": self.items, "hub_tray_add": self.add, "hub_tray_remove": self.remove, "hub_tray_undo": self.undo}
