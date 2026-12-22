"""The PC's own paths inside an app's data, written for the Spark while the app is there and put back when it returns.

Some apps keep the full path of their files in their database (``E:\\…\\data\\files\\x.pdf``). On the Spark that file is
``/home/…/data/files/x.pdf``, so the copy there is changed: only values that *are* a path of the app itself (its folder,
its data, a folder of its own elsewhere), or JSON holding one. Prose, logs and paths of other things stay as they are.
What each value said before is kept in a list, so a value nobody touched comes back letter by letter, and what the app
wrote on the Spark is turned into a path of the PC. The PC's copy is never changed on the way out.

Standard library only: the Spark runs it with the system ``python3`` and the PC imports it.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Optional

if __package__:
    from .travel_carry import checksum, database_of, databases, left_out, read_json, replace, unlimited, ALWAYS_LEFT, PART, _connect
else:
    from travel_carry import checksum, database_of, databases, left_out, read_json, replace, unlimited, ALWAYS_LEFT, PART, _connect

LARGEST_TEXT = 8 << 20
_STRING = r'"((?:[^"\\]|\\.)*)"'


class Paths:
    """``pairs``: ``[[path on the PC, path on the Spark], …]``."""

    def __init__(self, pairs: Iterable[Iterable[str]]):
        rows = [(str(pc).replace("/", "\\").rstrip("\\"), str(node).rstrip("/")) for pc, node in pairs]
        self.pairs = sorted({(pc, node) for pc, node in rows if len(pc) > 3 and len(node) > 1}, key=lambda row: -len(row[0]))
        self.back_pairs = sorted(self.pairs, key=lambda row: -len(row[1]))
        self.slash = "/" if self.pairs and all(re.match(r"\\[^\\]", pc) for pc, _ in self.pairs) else "\\"      # a PC with Linux

    # -- one path
    def _there(self, text: str) -> Optional[str]:
        flat = text.replace("/", "\\")
        while "\\\\" in flat[2:]:
            flat = flat[:2] + flat[2:].replace("\\\\", "\\")
        for pc, node in self.pairs:
            if flat[:len(pc)].lower() == pc.lower() and flat[len(pc):len(pc) + 1] in ("", "\\", "|"):
                return node + flat[len(pc):].replace("\\", "/")
        return None

    def _here(self, text: str) -> Optional[str]:
        for pc, node in self.back_pairs:
            if text.startswith(node) and text[len(node):len(node) + 1] in ("", "/", "|"):
                return pc.replace("\\", self.slash) + text[len(node):].replace("/", self.slash)
        return None

    # -- one value: a path, or JSON with paths in it
    def _value(self, text: str, change: Any) -> str:
        if len(text) > 2 and text.lstrip("\ufeff \t\r\n")[:1] in ("[", "{", '"'):
            try:
                json.loads(text.lstrip("\ufeff"))
            except ValueError:
                return text

            def one(match: "re.Match[str]") -> str:
                try:
                    plain = json.loads(match[0])
                except ValueError:
                    return match[0]
                new = change(plain) if "\n" not in plain else None
                return match[0] if new is None else json.dumps(new, ensure_ascii="\\u" in match[0])
            return re.sub(_STRING, one, text)
        if "\n" in text or len(text) > 4096:
            return text
        new = change(text)
        return text if new is None else new

    def out(self, text: str) -> str:
        return self._value(text, self._there)

    def back(self, text: str) -> str:
        return self._value(text, self._here)

    def needles(self, way: str) -> list[str]:
        """What a value must contain (in small letters) to be worth reading."""
        found: list[str] = []
        for pc, node in self.pairs:
            if way == "out":
                low = pc.lower()
                found += [low, low.replace("\\", "/"), low.replace("\\", "\\\\")]
            else:
                found.append(node.lower())
        return list(dict.fromkeys(found))


# ============================================================================================ databases
def _plain_tables(con: sqlite3.Connection) -> list[str]:
    virtual = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND sql LIKE 'CREATE VIRTUAL%'")}
    names = [row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    return [n for n in names if n not in virtual and not any(n.startswith(v + "_") for v in virtual)]


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _indexes_on(con: sqlite3.Connection, table: str, column: str) -> list[str]:
    """Full-text indexes that read their text from ``table`` and include ``column``: they are rebuilt after a change."""
    out = []
    for name, sql in con.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND sql LIKE 'CREATE VIRTUAL%fts5%'"):
        content = re.search(r"content\s*=\s*['\"]?([\w]+)", sql or "", re.I)
        if content and content[1].lower() == table.lower():
            columns = [row[1].lower() for row in con.execute(f"PRAGMA table_info({_quoted(name)})")]
            if column.lower() in columns:
                out.append(name)
    return out


def change_database(path: str | Path, change: Any, needles: list[str], restore: Optional[dict[tuple[str, str, str], str]] = None) -> list[list[str]]:
    """Run ``change`` over every text value holding one of ``needles``; ``[[table, column, before, after], …]``. ``restore``
    gives the exact earlier text of a value. All or nothing, with the app's own triggers asleep."""
    if not needles:
        return []
    con = _connect(path, "rw")
    done: list[list[str]] = []
    try:
        con.isolation_level = None
        try:
            con.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)       # type: ignore[attr-defined]
            quiet = True
        except (AttributeError, sqlite3.Error):
            quiet = False
        con.execute("BEGIN IMMEDIATE")
        rebuild: set[str] = set()
        noisy = {row[0].lower() for row in con.execute("SELECT tbl_name FROM sqlite_master WHERE type='trigger'")} if not quiet else set()
        for table in _plain_tables(con):
            if table.lower() in noisy:
                continue
            name = _quoted(table)
            try:
                con.execute(f"SELECT rowid FROM {name} LIMIT 0")
                rowid = True
            except sqlite3.Error:
                rowid = False
            for column in [row[1] for row in con.execute(f"PRAGMA table_xinfo({name})") if row[6] not in (1, 2, 3)]:
                col = _quoted(column)
                where = " OR ".join(["instr(lower(" + col + "), ?) > 0"] * len(needles))
                rows = con.execute(f"SELECT {'rowid' if rowid else 'NULL'}, {col} FROM {name} WHERE typeof({col}) = 'text' AND ({where})",
                                   needles).fetchall()
                seen: set[str] = set()
                for key, before in rows:
                    after = (restore or {}).get((table, column, before))
                    if after is None:
                        after = change(before)
                    if after == before or (not rowid and before in seen):
                        continue
                    if rowid:
                        con.execute(f"UPDATE {name} SET {col} = ? WHERE rowid = ?", (after, key))
                    else:
                        con.execute(f"UPDATE {name} SET {col} = ? WHERE {col} = ?", (after, before))
                    if before not in seen:
                        done.append([table, column, before, after])
                        rebuild.update(_indexes_on(con, table, column))
                    seen.add(before)
        for index in sorted(rebuild):
            con.execute(f"INSERT INTO {_quoted(index)}({_quoted(index)}) VALUES('rebuild')")
        con.execute("COMMIT")
        if done:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    finally:
        con.close()
    return done


def _texts(root: Path, patterns: Iterable[str]) -> list[str]:
    """Small JSON files: settings, lists, indexes."""
    out, patterns = [], [*ALWAYS_LEFT, *patterns]
    for folder, dirs, files in os.walk(root):
        where = os.path.relpath(folder, root).replace(os.sep, "/")
        prefix = "" if where == "." else where + "/"
        dirs[:] = [d for d in dirs if not left_out(prefix + d, patterns) and not os.path.islink(os.path.join(folder, d))]
        for name in files:
            rel = prefix + name
            if name.lower().endswith(".json") and not left_out(rel, patterns) and os.path.getsize(os.path.join(folder, name)) < LARGEST_TEXT:
                out.append(rel)
    return out


def _write_text(path: Path, text: str) -> None:
    part = path.with_name(path.name + PART)
    with open(part, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    replace(part, path)


# ============================================================================================ a whole folder
def write_out(root: str | Path, pairs: Iterable[Iterable[str]], patterns: Iterable[str] = ()) -> dict[str, Any]:
    """On the Spark, after the copy was checked. Returns the list that :func:`write_back` needs: every changed file with its
    size, date and checksum before and after, and what each value said."""
    base, paths, files = Path(root), Paths(pairs), {}
    if not paths.pairs:
        return {"v": 1, "pairs": [], "files": {}}
    for rel in databases(base, patterns):
        path = base.joinpath(*rel.split("/"))
        first = [path.stat().st_size, path.stat().st_mtime_ns, checksum(path)]
        values = change_database(path, paths.out, paths.needles("out"))
        if values:
            files[rel] = {"was": first, "is": [path.stat().st_size, path.stat().st_mtime_ns, checksum(path)], "values": values}
    needles = paths.needles("out")
    for rel in _texts(base, patterns):
        path = base.joinpath(*rel.split("/"))
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        low = text.lower()
        if not any(n in low for n in needles):
            continue
        new = paths.out(text)
        if new != text:
            st = path.stat()
            _write_text(path, new)
            files[rel] = {"was": [st.st_size, st.st_mtime_ns], "is": [path.stat().st_size, path.stat().st_mtime_ns, checksum(path)], "text": text}
    return {"v": 1, "pairs": [list(p) for p in paths.pairs], "files": files}


def as_it_left(listing: dict[str, list], root: str | Path, record: Optional[dict[str, Any]]) -> dict[str, list]:
    """``listing`` with the files that only :func:`write_out` has touched shown as they were on the PC: they need not travel back."""
    out = dict(listing)
    for rel, row in ((record or {}).get("files") or {}).items():
        now = listing.get(rel)
        if now is None or now[0] != row["is"][0]:
            continue
        path = Path(root).joinpath(*rel.split("/"))
        if (now[2] if len(now) > 2 else checksum(path)) == row["is"][2] and not any(rel + tail in listing for tail in ("-wal", "-journal")):
            out[rel] = list(row["was"])
            if database_of(rel) is not None:
                out.pop(rel + "-shm", None)
    return out


def write_back(root: str | Path, record: dict[str, Any], files: Iterable[str]) -> dict[str, int]:
    """On the PC, over the files that came back and still wait apart. Returns how many values were put back per file."""
    base, paths, done = Path(unlimited(root)), Paths(record.get("pairs") or []), {}
    known = record.get("files") or {}
    for rel in files:
        path = base.joinpath(*rel.split("/"))
        if not path.is_file():
            continue
        with open(path, "rb") as fh:
            sqlite = fh.read(16) == b"SQLite format 3\x00"
        if sqlite:
            earlier = {(t, c, after): before for t, c, before, after in (known.get(rel) or {}).get("values") or []}
            changed = change_database(path, paths.back, paths.needles("back"), earlier)
            if changed:
                done[rel] = len(changed)
        elif rel.lower().endswith(".json") and path.stat().st_size < LARGEST_TEXT:
            try:
                text = path.read_bytes().decode("utf-8")
            except UnicodeDecodeError:
                continue
            row = known.get(rel) or {}
            new = row["text"] if row.get("text") and checksum(path) == row["is"][2] else paths.back(text)
            if new != text:
                _write_text(path, new)
                done[rel] = 1
    return done


__all__ = ["Paths", "write_out", "write_back", "as_it_left", "change_database", "read_json"]
