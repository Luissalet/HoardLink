"""Report storage declarations in registered Hoard source checkouts."""

from __future__ import annotations

import json
import os
import re
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from .facets import Facet
from .registry import App, expand_env
from .repos import run_git

TOOL_NAME = "hub_knowledge_scan"
TIMEOUT_S = 180
_ALLOWLIST = Path(__file__).resolve().parents[1] / "_data" / "knowledge-allowlist.json"
_SOURCE_SUFFIXES = frozenset({
    ".sql", ".prisma", ".py", ".js", ".cjs", ".mjs", ".ts", ".cts", ".mts",
    ".go", ".rs", ".cs", ".java", ".kt", ".rb", ".php", ".swift", ".ex", ".exs",
})
_EXCLUDED_DIRS = frozenset({
    "data", "_data", "appdata", "storage_data", "runtime", "cache", "caches", "dbs",
    "vault", "vaults", "uploads", "exports", "export", "dumps", "backups", "profiles",
    "logs", "tmp", "temp", "fixtures", "testdata", "snapshots", "seeds",
    "test", "tests", "__tests__", "examples", "docs", "benchmarks",
    "vendor", "vendored", "hoard_link", "hoard-commons", "node_modules", "dist", "build",
})
_DATA_FILENAME = re.compile(r"(?:^|[_.-])(?:dump|backup|export|seed|fixture|snapshot)s?(?:[_.-]|$)", re.I)
_TEST_FILENAME = re.compile(r"^test_|[._](?:test|spec)$", re.I)
_MAX_SOURCE_BYTES = 2 * 1024 * 1024

_IDENTIFIER = r"""(?:"[^"\r\n]+"|'[^'\r\n]+'|\x60[^\x60\r\n]+\x60|\[[^\]\r\n]+\]|[a-zA-Z_]\w*)"""
_OBJECT = rf"{_IDENTIFIER}(?:\s*\.\s*{_IDENTIFIER}){{0,2}}"
_IF_ABSENT = r"(?:IF\s+NOT\s+EXISTS\s+)?"
_DDL = re.compile(
    rf"\bCREATE\s+(?:OR\s+REPLACE\s+)?"
    rf"(?:(?:VIRTUAL|TEMP(?:ORARY)?|NODE|REL|UNLOGGED)\s+)?TABLE\s+{_IF_ABSENT}(?P<table>{_OBJECT})"
    rf"|\bCREATE\s+(?:UNIQUE\s+|VECTOR\s+)?INDEX\s+(?:CONCURRENTLY\s+)?{_IF_ABSENT}"
    rf"(?P<index>{_OBJECT})\s+ON\s+(?P<target>{_OBJECT})"
    rf'|\b(?:__tablename__\s*=\s*|(?:op\.create_table|createTable)\s*\(\s*)'
    rf'(?P<quote>[\'"\x60])(?P<orm>[a-zA-Z_]\w*)(?P=quote)'
    rf'|\bget_or_create_collection\s*\(\s*(?:name\s*=\s*)?'
    rf'(?P<collection_quote>[\'"\x60])(?P<collection>[a-zA-Z_][\w-]*)(?P=collection_quote)',
    re.I,
)
_PRISMA_MODEL = re.compile(r"(?m)^\s*model\s+([a-zA-Z_]\w*)")
_COMMENT = re.compile(r"/\*[\s\S]*?\*/|(?m:^[ \t]*(?:--|//|#)[^\n]*)")
_VECTOR_DDL = re.compile(r"\b(?:vec0|vss0)\s*\(|\b(?:vector|halfvec)\s*\(\s*\d+|\bUSING\s+(?:ivfflat|hnsw)\b", re.I)
_NON_TEXT = re.compile(r"\b(?:audio|faces?|frames?|images?|photos?|video|visual|vision)\b")
_VECTORS = re.compile(r"\b(?:embedding|embeddings|vec|vecs|vector|vectors)\b")
_FRAGMENTS = re.compile(r"\b(?:chunks?|fragments?|passages?)\b")
_NOTES = re.compile(r"\b(?:notes?|notebook|notebooks|memories|memos|memo)\b")
_GRAPH = re.compile(r"\b(?:entities|relations?|relationships|graph|triples|capability tree)\b")
_GRAPH_DDL = re.compile(r"\b(?:NODE|REL)\s+TABLE\b", re.I)
_EDGE_COLUMNS = re.compile(r"\b(?:from_uri|source_id|subject_id)\b[\s\S]*\b(?:to_uri|target_id|object_id)\b", re.I)
_CAPABILITY_PARENT = re.compile(r"\bparent_key\b", re.I)
_FACT_SUBJECT = re.compile(r"\b(?:entity_id|person_id|subject(?:_id)?)\b", re.I)
_FACT_VALUE = re.compile(r"\b(?:attribute|key|predicate|valid_from)\b", re.I)
_NOTES_FTS = re.compile(r"\bUSING\s+fts[345]\s*\([^)]*\bnotes?\b", re.I)
_DOC_ENTRY = re.compile(r"\b(?:summary|docstring|documentation)\b", re.I)
_DOC_SIGNATURE = re.compile(r"\b(?:signature|qualname)\b", re.I)


def _words(identifier: str) -> str:
    return re.sub(r"[\W_]+", " ", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", identifier)).lower()


def _kind(name: str, declaration: str) -> str | None:
    words = _words(name)
    if _VECTORS.search(words) or _VECTOR_DDL.search(declaration):
        return None if _NON_TEXT.search(words) else "text_vectors"
    if _NOTES.search(words) or _NOTES_FTS.search(declaration):
        return "notes"
    if _FRAGMENTS.search(words) and not (_NON_TEXT.search(words) or re.search(r"\b(?:uploads?|downloads?)\b", words)):
        return "document_fragments"
    if _DOC_ENTRY.search(declaration) and _DOC_SIGNATURE.search(declaration):
        return "document_fragments"
    if _GRAPH.search(words) or (words in ("edges", "refs", "links") and _EDGE_COLUMNS.search(declaration)):
        return "knowledge_graph"
    if words == "capabilities" and _CAPABILITY_PARENT.search(declaration):
        return "knowledge_graph"
    if words in ("facts", "claims") and _FACT_SUBJECT.search(declaration) and _FACT_VALUE.search(declaration):
        return "knowledge_graph"
    return None


def _findings(source: str, path: PurePosixPath) -> Iterable[dict[str, Any]]:
    lowered = source.lower()
    if path.suffix.lower() != ".prisma" and not any(
        word in lowered for word in ("create", "__tablename__")
    ):
        return
    # Mask comments without moving declarations or their line numbers.
    code = _COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), source)
    declarations = list(_DDL.finditer(code))
    kinds_by_table = {}
    for i, match in enumerate(declarations):
        name = match["table"] or match["index"] or match["orm"] or match["collection"]
        end = declarations[i + 1].start() if i + 1 < len(declarations) else len(code)
        tail = code[match.end():min(end, match.end() + 2000)].partition(";")[0]
        # A collection declaration is an index, even if its name only mentions notes or chunks.
        kind = "knowledge_graph" if _GRAPH_DDL.search(match[0]) else _kind(match["target"] or name, tail)
        if match["target"] and not kind:
            target = match["target"]
            kind = kinds_by_table.get(_words(target))
            if not kind and not _NON_TEXT.search(_words(target)):
                kind = _kind(name, tail)
        if match["collection"] and kind:
            kind = "text_vectors"
        if kind:
            if match["table"]:
                kinds_by_table[_words(name)] = kind
            yield {"kind": kind, "name": name, "file": path.as_posix(), "line": code.count("\n", 0, match.start()) + 1}
    if path.suffix.lower() == ".prisma":
        for match in _PRISMA_MODEL.finditer(code):
            name = match[1]
            if kind := _kind(name, ""):
                yield {"kind": kind, "name": name, "file": path.as_posix(), "line": code.count("\n", 0, match.start(1)) + 1}


def _plain(info: stat.struct_result) -> bool:
    return not stat.S_ISLNK(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _candidate(path: PurePosixPath) -> bool:
    return (
        not path.is_absolute()
        and not any(part.startswith(".") or ":" in part for part in path.parts)
        and not any(part.lower() in _EXCLUDED_DIRS for part in path.parts[:-1])
        and not _DATA_FILENAME.search(path.stem)
        and not _TEST_FILENAME.search(path.stem)
        and path.suffix.lower() in _SOURCE_SUFFIXES
    )


def _scan_app(app: App) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": app.id, "status": "scanned", "files_scanned": 0, "findings": [], "skipped_files": [],
    }
    if app.knowledge_errors:
        result["knowledge_errors"] = list(app.knowledge_errors)
    if not app.folder:
        return {**result, "status": "not_checkout"}
    root = Path(app.folder).absolute()
    try:
        if not all(_plain(p.lstat()) for p in (root, *root.parents, root / ".git")):
            return {**result, "status": "not_checkout"}
    except OSError:
        return {**result, "status": "not_checkout"}
    git = run_git(str(root), "-c", "core.fsmonitor=false", "ls-files", "--cached", "--stage", "-z")
    if not git.ok:
        return {**result, "status": "git_error"}

    data_dir = Path(app.data_dir) if app.data_dir else root / "data"
    data_dir = Path(os.path.abspath(root / data_dir))
    catalog_path = (app.knowledge or {}).get("catalog", {}).get("path")
    catalog_db = (Path(os.path.abspath(root / expand_env(catalog_path.replace("{DATA_DIR}", str(data_dir)))))
                  if catalog_path else None)
    checked_dirs: dict[Path, bool] = {root: True}
    for entry in git.out.split("\0"):
        meta, _, filename = entry.partition("\t")
        if not meta.startswith(("100644 ", "100755 ")) or not meta.endswith(" 0"):
            continue
        path = PurePosixPath(filename)
        if not _candidate(path):
            continue
        file = root.joinpath(*path.parts)
        if file == catalog_db or file.is_relative_to(data_dir):
            continue
        try:
            for directory in reversed(file.parents):
                if directory.is_relative_to(root) and directory not in checked_dirs:
                    info = directory.lstat() if checked_dirs[directory.parent] else None
                    checked_dirs[directory] = bool(info and _plain(info) and stat.S_ISDIR(info.st_mode))
            if not checked_dirs[file.parent]:
                continue
            info = file.lstat()
            if not _plain(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                continue
            if info.st_size > _MAX_SOURCE_BYTES:
                result["skipped_files"].append({"file": filename, "reason": "size_limit"})
                continue
            source = file.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            continue  # The index can include removed working-tree files.
        except (OSError, UnicodeError):
            result["skipped_files"].append({"file": filename, "reason": "unreadable"})
            continue
        if "\0" in source:
            continue
        result["files_scanned"] += 1
        result["findings"].extend(_findings(source, path))
    result["findings"].sort(key=lambda row: (row["file"], row["line"], row["name"]))
    return result


def _key(row: dict[str, Any]) -> tuple[str, str, str]:
    return row["file"], row["kind"], row["name"].casefold()


def scan(apps: Iterable[App], *, app_id: str | None = None) -> dict[str, Any]:
    """Scan selected registry entries and apply the dated, declaration-level baseline."""
    selected = sorted((app for app in apps if app_id is None or app.id == app_id), key=lambda app: app.id)
    if app_id is not None and not selected:
        return {"ok": False, "error": f"Unknown registered app: {app_id}", "status": 404}
    baseline = json.loads(_ALLOWLIST.read_text(encoding="utf-8"))
    with ThreadPoolExecutor(max_workers=4) as executor:
        reports = list(executor.map(_scan_app, selected))
    counts = {"new": 0, "allowed": 0, "owner": 0}
    for report in reports:
        app_id = report["id"]
        previous = baseline["apps"].get(app_id)
        allowed = {_key(row) for row in previous["exceptions"]} if previous else set()
        report["baseline"] = {"as_of": baseline["as_of"], "status": previous["status"]} if previous else None
        for finding in report["findings"]:
            disposition = "owner" if app_id == "mopple" else "allowed" if _key(finding) in allowed else "new"
            finding["disposition"] = disposition
            counts[disposition] += 1
    return {"ok": True, "mode": "report", "allowlist": {"version": baseline["version"], "as_of": baseline["as_of"]},
            "counts": counts, "apps": reports}


def format_report(report: dict[str, Any]) -> str:
    counts = report["counts"]
    lines = [f"Knowledge scan ({report['allowlist']['as_of']} baseline) / Escáner de conocimiento",
             f"{counts['new']} new / nuevos, {counts['allowed']} allowed / permitidos, {counts['owner']} owner / propietario"]
    for app in report["apps"]:
        lines.append(f"{app['id']}  [{app['status']}]  {app['files_scanned']} files / ficheros")
        for finding in app["findings"]:
            lines.append(f"  {finding['file']}:{finding['line']}  {finding['kind']}  {finding['name']}  [{finding['disposition']}]")
        for skipped in app["skipped_files"]:
            lines.append(f"  {skipped['file']}  [{skipped['reason']}]")
        lines.extend(f"  {error}" for error in app.get("knowledge_errors", []))
    return "\n".join(lines)


class KnowledgeFacet(Facet):
    id = "knowledge"

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [{
            "name": TOOL_NAME,
            "description": "Report local knowledge stores in registered source repos. Knowledge, almacenes, escáner.",
            "inputSchema": {"type": "object", "properties": {
                "app": {"type": "string", "description": "Registered app ID. Omit to scan all apps."},
            }, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }]

    def run(self, args: dict[str, Any]) -> dict[str, Any]:
        app = args.get("app")
        if "app" in args and (not isinstance(app, str) or not app.strip()):
            return {"ok": False, "error": "app must be a non-empty registered app ID", "status": 400}
        return scan(self.hub.apps, app_id=app.strip() if app is not None else None)

    def handlers(self) -> dict[str, Any]:
        return {TOOL_NAME: self.run}
