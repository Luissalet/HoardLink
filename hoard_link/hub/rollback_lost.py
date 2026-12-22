"""What was done in an app since a moment, read from its files: the rows of its tables and the records of its JSON files that
are new, changed or gone, with their titles, and nothing about the ones an app writes for itself.

It is what a person needs to see before going back (``rollback.py``). It reads the present data without stopping the app, and
an app says nothing about itself for it: a table is recognised by its key and a title by the name of its column. Rows that a
newer version rewrote all at once are the update's work, not the person's, and are counted apart.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable, Optional

from . import rollback_files as files

#: A database bigger than this in the copy is compared by its number of rows, without unpacking it.
UNPACK_MAX = 600 << 20
TITLES = ("title", "titulo", "name", "nombre", "display_name", "subject", "asunto", "label", "concept", "concepto", "description",
          "descripcion", "merchant", "summary", "question", "text", "content", "body", "filename", "file_name", "path", "url", "message")
#: Columns that change without anybody touching the row.
RESTLESS = re.compile(r"(^|_)(updated|modified|accessed|seen|checked|synced|indexed|refreshed|scanned|used|hash|sha\d*|digest|embedding|vector|"
                      r"rev|revision|version|etag|cursor|score|rank|count|hits|size|mtime|checksum|fts|norm|search)(_|$)|_(at|ts|ms|on)$", re.I)
#: Tables an app keeps for itself.
QUIET = re.compile(r"(^|_)(fts\w*|idx|index\w*|cache\w*|logs?|events?|journal|queue|jobs?|runs?|sessions?|tokens?|locks?|leases?|meta|metadata|"
                   r"settings?|config|prefs|state|states|stats?|metrics?|usage|history|audit|traces?|spans?|embeddings?|vectors?|chunks?|sync\w*|"
                   r"cursors?|schema\w*|migrations?|outbox|inbox_seen|deliver\w*|heartbeats?|seen|views?|snapshots?|content|segments|segdir|docsize|"
                   r"data|stat|kv|undo\w*|revisions?|versions?|changes|calls|probes?|health|notifications?|activity)$", re.I)
SHADOW = re.compile(r"_(data|idx|content|docsize|config|segments|segdir|stat|node|parent|rowid)$", re.I)
#: Names that a program made up: they tell a person nothing.
NAMELESS = re.compile(r"^[0-9a-f][0-9a-f-]{15,}(\.\w+)*$", re.I)
QUIET_FILES = re.compile(r"(^|/)(agent_journal|.*shadow|.*-cache|dock-origins|copilot-space-id|mcp-token|window-state|token|.*\.pid|app-url|"
                         r"placement[^/]*|running-apps|keep-alive|modules|module-choices|watchdog|.*-endpoint|preferences|local state|.*-last)(\.\w+)?$", re.I)
WORDS = {
    "documents": ("documentos", "documents"), "docs": ("documentos", "documents"), "papers": ("papeles", "papers"), "notes": ("notas", "notes"),
    "tasks": ("tareas", "tasks"), "todos": ("tareas", "tasks"), "people": ("personas", "people"), "persons": ("personas", "people"),
    "contacts": ("contactos", "contacts"), "projects": ("proyectos", "projects"), "links": ("enlaces", "links"), "bookmarks": ("enlaces", "links"),
    "items": ("cosas", "items"), "things": ("cosas", "things"), "transactions": ("movimientos", "transactions"), "movements": ("movimientos", "movements"),
    "accounts": ("cuentas", "accounts"), "recipes": ("recetas", "recipes"), "ingredients": ("ingredientes", "ingredients"), "books": ("libros", "books"),
    "chapters": ("capítulos", "chapters"), "scenes": ("escenas", "scenes"), "characters": ("personajes", "characters"), "images": ("imágenes", "images"),
    "photos": ("fotos", "photos"), "assets": ("piezas", "assets"), "models": ("modelos", "models"), "decks": ("presentaciones", "decks"),
    "slides": ("diapositivas", "slides"), "deadlines": ("plazos", "deadlines"), "payments": ("pagos", "payments"), "invoices": ("facturas", "invoices"),
    "tags": ("etiquetas", "tags"), "collections": ("colecciones", "collections"), "folders": ("carpetas", "folders"), "files": ("ficheros", "files"),
    "messages": ("mensajes", "messages"), "conversations": ("conversaciones", "conversations"), "chats": ("conversaciones", "chats"),
    "memories": ("recuerdos", "memories"), "facts": ("datos", "facts"), "entities": ("entidades", "entities"), "relations": ("relaciones", "relations"),
    "watches": ("vigilancias", "watches"), "products": ("productos", "products"), "shipments": ("envíos", "shipments"), "orders": ("pedidos", "orders"),
    "games": ("juegos", "games"), "teams": ("equipos", "teams"), "decisions": ("decisiones", "decisions"), "cases": ("casos", "cases"),
    "sources": ("fuentes", "sources"), "claims": ("afirmaciones", "claims"), "companies": ("empresas", "companies"), "applications": ("candidaturas", "applications"),
    "inventory": ("existencias", "stock"), "shopping": ("compra", "shopping"), "meals": ("comidas", "meals"), "trips": ("viajes", "trips"),
    "proposals": ("propuestas", "proposals"), "threads": ("hilos", "threads"), "posts": ("mensajes", "posts"), "recordings": ("grabaciones", "recordings"),
    "transcripts": ("transcripciones", "transcripts"), "categories": ("categorías", "categories"), "budgets": ("presupuestos", "budgets"),
    "datasets": ("tablas", "datasets"), "cards": ("fichas", "cards"), "highlights": ("subrayados", "highlights"), "annotations": ("notas", "notes"),
    "library": ("biblioteca", "library"), "spools": ("rollos", "spools"), "devices": ("aparatos", "devices"), "rooms": ("habitaciones", "rooms"),
}


def label(name: str) -> dict[str, str]:
    key = name.lower().strip("_")
    for candidate in (key, key + "s", re.sub(r"^[a-z]{1,8}_", "", key), key.split("_")[-1], key.split("_")[-1] + "s"):
        if candidate in WORDS:
            es, en = WORDS[candidate]
            return {"es": es, "en": en}
    plain = key.replace("_", " ")
    return {"es": plain, "en": plain}


def _short(value: Any) -> str:
    text = " ".join(str(value if value is not None else "").split())
    return text[:60] + ("…" if len(text) > 60 else "")


# --------------------------------------------------------------------------------------------------------------------- databases

def _columns(conn: sqlite3.Connection, schema: str, table: str) -> tuple[list[str], list[str]]:
    rows = conn.execute(f"PRAGMA {schema}.table_info({_q(table)})").fetchall()
    return [r[1] for r in rows], [r[1] for r in sorted((r for r in rows if r[5]), key=lambda r: r[5])]


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _tables(conn: sqlite3.Connection, schema: str) -> dict[str, str]:
    rows = conn.execute(f"SELECT name, coalesce(sql, '') FROM {schema}.sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall()
    virtual = [name for name, sql in rows if sql.upper().startswith("CREATE VIRTUAL")]
    return {name: sql for name, sql in rows if name not in virtual
            and not any(name.startswith(v + "_") and SHADOW.search(name) for v in virtual)}


def _db(now: str, then: str, deadline: float) -> tuple[list[dict[str, Any]], int, bool]:
    """``(tables with something in them, quiet rows, whether everything was looked at)``."""
    conn = sqlite3.connect(Path(then).absolute().as_uri() + "?mode=ro&immutable=1", uri=True, timeout=5)
    out: list[dict[str, Any]] = []
    quiet, whole = 0, True
    try:
        conn.execute("ATTACH ? AS live", (Path(files._plain(now)).absolute().as_uri() + "?mode=ro",))
        conn.set_progress_handler(lambda: time.monotonic() > deadline, 50000)
        older, newer = _tables(conn, "main"), _tables(conn, "live")
        for table in sorted(older.keys() | newer.keys()):
            try:
                row = _table(conn, table, table in older, table in newer, newer.get(table) or older.get(table) or "")
            except sqlite3.OperationalError:
                whole = False
                if time.monotonic() > deadline:
                    break
                continue
            if row is None:
                continue
            if row.pop("quiet"):
                quiet += row["new"] + row["changed"] + row["gone"]
            else:
                out.append(row)
    finally:
        conn.close()
    return out, quiet, whole


def _table(conn: sqlite3.Connection, table: str, was: bool, is_: bool, sql: str) -> Optional[dict[str, Any]]:
    t = _q(table)
    if not is_:
        return None                                             # the newer version dropped it; its rows are in the copy
    now_cols, key = _columns(conn, "live", table)
    title = next((c for want in TITLES for c in now_cols if c.lower() == want), None)
    quiet = bool(QUIET.search(table)) or title is None
    if not was:
        rows = conn.execute(f"SELECT count(*) FROM live.{t}").fetchone()[0]
        return {"where": table, "new": rows, "changed": 0, "gone": 0, "titles": [], "quiet": quiet, "since_update": True} if rows else None
    then_cols, then_key = _columns(conn, "main", table)
    if key != then_key:
        return None
    if not key:
        if "WITHOUT ROWID" in sql.upper():
            return None
        key = ["rowid"]
    same_key = " AND ".join(f"a.{_q(k)} IS b.{_q(k)}" if k != "rowid" else "a.rowid = b.rowid" for k in key)
    if len(key) == 1 and key[0] != "rowid":
        same_key = f"a.{_q(key[0])} = b.{_q(key[0])}"
    shared = [c for c in now_cols if c in then_cols and c not in key and not RESTLESS.search(c)]
    new = conn.execute(f"SELECT count(*) FROM live.{t} a WHERE NOT EXISTS (SELECT 1 FROM main.{t} b WHERE {same_key})").fetchone()[0]
    gone = conn.execute(f"SELECT count(*) FROM main.{t} b WHERE NOT EXISTS (SELECT 1 FROM live.{t} a WHERE {same_key})").fetchone()[0]
    differs = " OR ".join(f"a.{_q(c)} IS NOT b.{_q(c)}" for c in shared)
    changed = conn.execute(f"SELECT count(*) FROM live.{t} a JOIN main.{t} b ON {same_key} WHERE {differs}").fetchone()[0] if differs else 0
    if not (new or gone or changed):
        return None
    row: dict[str, Any] = {"where": table, "new": new, "changed": changed, "gone": gone, "titles": [], "quiet": quiet}
    total = conn.execute(f"SELECT count(*) FROM main.{t}").fetchone()[0]
    if changed > 20 and changed > total * 0.5:
        row.update(changed=0, rewritten=changed)                # nobody edits half a table by hand: the update did it
        if not (new or gone):
            return None
    if title and not quiet:
        names = []
        order = "a.rowid DESC" if "WITHOUT ROWID" not in sql.upper() else f"a.{_q(key[0])} DESC"
        if new:
            names += conn.execute(f"SELECT a.{_q(title)} FROM live.{t} a WHERE NOT EXISTS (SELECT 1 FROM main.{t} b WHERE {same_key}) "
                                  f"ORDER BY {order} LIMIT 4").fetchall()
        if row["changed"] and len(names) < 4:
            names += conn.execute(f"SELECT a.{_q(title)} FROM live.{t} a JOIN main.{t} b ON {same_key} WHERE {differs} LIMIT 4").fetchall()
        if gone and len(names) < 4 and title in then_cols:
            names += conn.execute(f"SELECT b.{_q(title)} FROM main.{t} b WHERE NOT EXISTS (SELECT 1 FROM live.{t} a WHERE {same_key}) LIMIT 4").fetchall()
        row["titles"] = [s for s in dict.fromkeys(_short(n[0]) for n in names) if s][:4]
    return row


def _by_count(path: str, then: dict[str, Any], deadline: float) -> tuple[list[dict[str, Any]], int]:
    """For a big database: more rows than there were, or a later last row, table by table."""
    conn = sqlite3.connect(Path(files._plain(path)).absolute().as_uri() + "?mode=ro", uri=True, timeout=5)
    conn.set_progress_handler(lambda: time.monotonic() > deadline, 50000)
    out, quiet = [], 0
    try:
        for table, (count, last) in (then.get("t") or {}).items():
            if last is None:
                continue
            t = _q(table)
            try:
                cols, _key = _columns(conn, "main", table)
                new = conn.execute(f"SELECT count(*) FROM {t} WHERE rowid > ?", (last,)).fetchone()[0]
                if not new:
                    continue
                title = next((c for want in TITLES for c in cols if c.lower() == want), None)
                if QUIET.search(table) or title is None or SHADOW.search(table):
                    quiet += new
                    continue
                names = conn.execute(f"SELECT {_q(title)} FROM {t} WHERE rowid > ? ORDER BY rowid DESC LIMIT 4", (last,)).fetchall()
                out.append({"where": table, "new": new, "changed": 0, "gone": 0, "titles": [s for s in (_short(n[0]) for n in names) if s]})
            except sqlite3.OperationalError:
                continue
    finally:
        conn.close()
    return out, quiet


# --------------------------------------------------------------------------------------------------------------------- JSON files

def _records(value: Any, name: str = "", depth: int = 0) -> dict[str, dict[str, Any]]:
    """The lists of things of a JSON file: ``{name of the list: {id: record}}``."""
    out: dict[str, dict[str, Any]] = {}
    if depth > 3:
        return out
    if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
        key = next((k for k in ("id", "uuid", "key", "slug", "uid") if all(isinstance(v.get(k), (str, int)) for v in value)), None)
        if key:
            out[name or "items"] = {str(v[key]): v for v in value}
    elif isinstance(value, dict):
        if len(value) > 1 and all(isinstance(v, dict) for v in value.values()) and any(any(c in v for c in TITLES) for v in value.values()):
            out[name or "items"] = value
        else:
            for k, v in value.items():
                out.update(_records(v, str(k), depth + 1))
    return out


def _json(now: bytes, then: bytes) -> Optional[list[dict[str, Any]]]:
    """The same as for a table; None when the file is not made of things."""
    try:
        a, b = _records(json.loads(now)), _records(json.loads(then))
    except (ValueError, RecursionError):
        return None
    if not a and not b:
        return None
    out = []
    for name in sorted(a.keys() | b.keys()):
        x, y = a.get(name, {}), b.get(name, {})
        steady = lambda r: {k: v for k, v in r.items() if not RESTLESS.search(k)} if isinstance(r, dict) else r  # noqa: E731
        new, gone = [k for k in x if k not in y], [k for k in y if k not in x]
        changed = [k for k in x if k in y and steady(x[k]) != steady(y[k])]
        if len(changed) > 20 and len(changed) > len(y) * 0.5:
            changed = []
        if new or gone or changed:
            say = lambda r: next((_short(r[c]) for c in TITLES if isinstance(r, dict) and isinstance(r.get(c), str) and r[c].strip()), "")  # noqa: E731
            titles = [*(say(x[k]) for k in [*reversed(new), *changed][:4]), *(say(y[k]) for k in gone[:4])]
            out.append({"where": name, "new": len(new), "changed": len(changed), "gone": len(gone), "titles": [t for t in dict.fromkeys(titles) if t][:4]})
    return out


# ---------------------------------------------------------------------------------------------------------------------- a folder

def _read_then(parts: str, entry: dict[str, Any], tmp: str) -> str:
    """The earlier contents of a file, as a path."""
    if entry.get("a"):
        return entry["a"]
    files.take_out(parts, {**entry, "m": time.time_ns()}, tmp)
    return tmp


def _empty(path: str) -> bool:
    """A database that the program made for itself and nobody has put anything in."""
    try:
        conn = sqlite3.connect(Path(files._plain(path)).absolute().as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            names = [n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
                     if not files.VERSION_TABLES.match(n)]
            return not any(conn.execute('SELECT 1 FROM "' + n.replace('"', '""') + '" LIMIT 1').fetchone() for n in names)
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        return False


def compare(root: str, now: files.Listing, then: dict[str, dict[str, Any]], parts: str, *, budget_s: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + budget_s
    out: dict[str, Any] = {"things": [], "files": {"new": [], "changed": [], "gone": []}, "quiet": 0, "stay": {"count": 0, "bytes": 0},
                           "unknown": [], "whole": True}
    mine = {files.same_name(rel): rel for rel in now.entries}
    theirs = {files.same_name(rel): rel for rel in then}
    swap = files.Swap("", root)
    units: dict[str, float] = {}
    with tempfile.TemporaryDirectory(prefix="hoard-lost-") as folder:
        n = 0
        # Small databases first: a slow one must not leave the others without an answer.
        for key in sorted(mine.keys() | theirs.keys(), key=lambda k: (now.entries.get(mine.get(k, ""), {}).get("s", 0), k)):
            rel_now, rel_then = mine.get(key), theirs.get(key)
            a, b = now.entries.get(rel_now or ""), then.get(rel_then or "")
            rel = rel_now or rel_then or ""
            kind = (a or b)["k"]
            if a is not None and b is not None and swap._same(a, b, rel):
                continue
            if kind == "unit":
                unit = (a or b).get("u") or os.path.dirname(rel)
                units[unit] = max(units.get(unit, 0), (a or b)["m"] / 1e9)
                continue
            if kind == "heavy":
                if b is None:
                    out["stay"]["count"] += 1
                    out["stay"]["bytes"] += a["s"]
                elif a is None:
                    out["files"]["gone"].append(rel)
                continue
            n += 1
            tmp = os.path.join(folder, f"{n}{os.path.splitext(rel)[1]}")
            try:
                if kind == "db" and a is not None and b is not None and b["k"] == "db" and not b.get("raw"):
                    path = files.join(root, rel)
                    if (b.get("d") or 0) > UNPACK_MAX or time.monotonic() > deadline:
                        rows, quiet = _by_count(path, b, max(deadline, time.monotonic() + 2))
                        whole = False
                    else:
                        rows, quiet, whole = _db(path, _read_then(parts, b, tmp), deadline)
                    out["things"] += [{**r, "in": rel} for r in rows]
                    out["quiet"] += quiet
                    out["whole"] = out["whole"] and whole
                    continue
                if kind == "file" and a is not None and b is not None and rel.lower().endswith(".json") and a["s"] < 32 << 20:
                    with open(files.join(root, rel), "rb") as fh:
                        rows = _json(fh.read(), Path(_read_then(parts, b, tmp)).read_bytes())
                    if rows is not None:
                        out["things"] += [{**r, "in": rel} for r in rows]
                        if not rows:
                            out["quiet"] += 1
                        continue
            except (OSError, sqlite3.Error, files.Damaged):
                out["whole"] = False
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            if QUIET_FILES.search(rel) or rel.lower().endswith((".jsonl", ".log")) or (kind == "db" and b is None and _empty(files.join(root, rel))):
                out["quiet"] += 1
                continue
            out["files"]["new" if b is None else "gone" if a is None else "changed"].append(rel)
    out["unknown"] = [{"path": unit, "at": at} for unit, at in sorted(units.items())]
    return out


def merge(found: Iterable[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"things": [], "files": {"new": 0, "changed": 0, "gone": 0, "names": []}, "quiet": 0,
                           "stay": {"count": 0, "bytes": 0}, "unknown": [], "whole": True, "total": 0}
    for one in found:
        out["things"] += one["things"]
        for how in ("new", "changed", "gone"):
            out["files"][how] += len(one["files"][how])
            out["files"]["names"] += [os.path.basename(p) for p in one["files"][how][:6]]
        out["quiet"] += one["quiet"]
        out["stay"]["count"] += one["stay"]["count"]
        out["stay"]["bytes"] += one["stay"]["bytes"]
        out["unknown"] += one["unknown"]
        out["whole"] = out["whole"] and one["whole"]
    out["files"]["names"] = [n for n in dict.fromkeys(out["files"]["names"]) if not NAMELESS.match(n)][:6]
    for row in out["things"]:
        row["label"] = label(row["where"])
    out["things"].sort(key=lambda r: -(r["new"] + r["changed"] + r["gone"]))
    out["total"] = (sum(r["new"] + r["changed"] + r["gone"] for r in out["things"]) + sum(out["files"][k] for k in ("new", "changed", "gone"))
                    + len(out["unknown"]))
    return out


def sentences(r: dict[str, Any], lang: str = "es") -> list[str]:
    """The same, to be read."""
    es = lang == "es"
    how = (("new", "nuevo" if es else "new"), ("changed", "cambiado" if es else "changed"), ("gone", "borrado" if es else "deleted"))
    said = lambda n, word: f"{n} {word}{'s' if es and n != 1 else ''}"  # noqa: E731
    out = []
    for row in r["things"][:12]:
        counts = ", ".join(said(row[k], word) for k, word in how if row[k])
        titles = f": {'; '.join(row['titles'])}" if row.get("titles") else ""
        out.append(f"{row['label'][lang]}: {counts}{titles}")
    f = r["files"]
    if f["new"] or f["changed"] or f["gone"]:
        counts = ", ".join(said(f[k], word) for k, word in how if f[k])
        out.append(f"{'ficheros' if es else 'files'}: {counts}" + (f": {', '.join(f['names'])}" if f["names"] else ""))
    for unit in r["unknown"]:
        when = time.strftime("%d %H:%M", time.localtime(unit["at"]))
        name = unit["path"].split("/")[0]
        out.append(f"{name}: {'cambiado, lo último el ' if es else 'changed, last on the '}{when}")
    if r["stay"]["count"]:
        out.append((f"{said(r['stay']['count'], 'fichero')} grande{'s' if r['stay']['count'] != 1 else ''} de después se queda{'n' if r['stay']['count'] != 1 else ''} donde está{'n' if r['stay']['count'] != 1 else ''}" if es else
                    f"{r['stay']['count']} big files made since then stay where they are"))
    return out
