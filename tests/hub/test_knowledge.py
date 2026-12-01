from __future__ import annotations

import json
from pathlib import Path

import pytest

from hoard_link.hub import cli, knowledge, mcp, registry, tools
from hoard_link.hub.config import HubConfig
from hoard_link.hub.core import Hub
from hoard_link.hub.repos import run_git

from ._hub_fakes import http, serve
from .conftest import free_port, write_manifest


def _file(repo: Path, name: str, text: str) -> Path:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _stage(repo: Path, *names: str) -> None:
    init = run_git(str(repo), "init", "-q")
    assert init.ok, init.err
    added = run_git(str(repo), "add", "-f", "--", *names)
    assert added.ok, added.err


def test_scan_only_reads_tracked_code_and_schema(tmp_path, monkeypatch):
    repo = write_manifest(tmp_path / "toy", "toy", 5255)
    path = repo / "faustus-plugin.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["defaults"]["DATA_DIR"] = "{TOY_DIR}/private"
    raw["x-knowledge"] = {"catalog": {"engine": "sqlite", "path": "catalog.sql", "tables": ["jobs"]}}
    path.write_text(json.dumps(raw), encoding="utf-8")
    schema = _file(repo, "migrations/001.sql", """-- CREATE TABLE commented_notes (body TEXT);
CREATE TABLE IF NOT EXISTS [notes] (body TEXT);
CREATE INDEX notes_body_idx
    ON [notes] (body);
/* CREATE VIRTUAL TABLE commented_chunks USING fts5(body); */
CREATE VIRTUAL TABLE chunks_fts USING fts5(body);
CREATE TABLE chunk_vecs (embedding VECTOR(768));
CREATE TABLE graph_edges (source_id TEXT, target_id TEXT);
CREATE TABLE image_embeddings (vector VECTOR(768));
CREATE INDEX ix_vector ON image_embeddings USING hnsw (vector);
CREATE TABLE uploads_chunks (number INT);
CREATE TABLE orders (note TEXT);
CREATE INDEX order_idx ON orders (note);
CREATE TABLE facts (person_id TEXT, key TEXT, value TEXT);
CREATE INDEX facts_person ON facts (person_id);
CREATE VIRTUAL TABLE people_fts USING fts5(name, summary, notes);
CREATE TABLE frame_vectors (embedding BLOB);
""")
    orm = _file(repo, "store.py", """class TextPassage:
    __tablename__ = "text_passages"

db.get_or_create_collection(name="notebook")
""")
    prisma = _file(repo, "db/schema.prisma", "model KnowledgeGraph {\n  id Int @id\n}\n")
    unsafe = [_file(repo, name, "CREATE TABLE private_notes (body TEXT);") for name in (
        "data/schema.sql", "private/schema.sql", "also.db", "catalog.sql", "src/database_dump.sql", "fixtures/fake.sql",
        "vendor/schema.sql", "other_tests/test_oracle.py", "untracked.py",
    )]
    _stage(repo, *(p.relative_to(repo).as_posix() for p in (schema, orm, prisma, *unsafe[:-1])))

    app = registry.read_manifest(path)
    read_text = Path.read_text
    reads = []

    def record_read(candidate, *args, **kwargs):
        reads.append(candidate)
        return read_text(candidate, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", record_read)
    report = knowledge.scan([app])
    scanned = report["apps"][0]
    assert set(reads) == {knowledge._ALLOWLIST, schema, orm, prisma}
    assert scanned["files_scanned"] == 3
    assert [(row["name"], row["kind"], row["line"]) for row in scanned["findings"]] == [
        ("KnowledgeGraph", "knowledge_graph", 1),
        ("[notes]", "notes", 2),
        ("notes_body_idx", "notes", 3),
        ("chunks_fts", "document_fragments", 6),
        ("chunk_vecs", "text_vectors", 7),
        ("graph_edges", "knowledge_graph", 8),
        ("facts", "knowledge_graph", 14),
        ("facts_person", "knowledge_graph", 15),
        ("people_fts", "notes", 16),
        ("text_passages", "document_fragments", 2),
        ("notebook", "text_vectors", 4),
    ]
    assert report["ok"] and report["counts"] == {"new": 11, "allowed": 0, "owner": 0}
    assert "private_notes" not in knowledge.format_report(report)


def test_baseline_matches_exact_declarations_and_keeps_owner(tmp_path, monkeypatch):
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"version": 1, "as_of": "2026-12-01", "apps": {
        "toy": {"status": "scanned", "exceptions": [{"file": "schema.sql", "name": "notes", "kind": "notes"}]},
    }}), encoding="utf-8")
    monkeypatch.setattr(knowledge, "_ALLOWLIST", baseline)
    for app_id in ("toy", "mopple", "installed"):
        repo = write_manifest(tmp_path / app_id, app_id, 5255)
        if app_id == "installed":
            continue
        _file(repo, "schema.sql", "\nCREATE TABLE notes (body TEXT);\nCREATE TABLE other_notes (body TEXT);")
        _file(repo, "elsewhere.sql", "CREATE TABLE notes (body TEXT);")
        _stage(repo, "schema.sql", "elsewhere.sql")

    report = knowledge.scan(registry.scan([str(tmp_path)]))
    assert report["mode"] == "report"
    assert report["allowlist"] == {"version": 1, "as_of": "2026-12-01"}
    assert report["counts"] == {"new": 2, "allowed": 1, "owner": 3}
    installed, _, toy = report["apps"]
    assert installed["status"] == "not_checkout"
    assert toy["findings"][1]["disposition"] == "allowed"
    assert toy["findings"][1]["line"] == 2
    assert toy["findings"][0]["disposition"] == "new"


@pytest.mark.parametrize("engine", ["sqlite", "duckdb"])
def test_registry_preserves_valid_extension_without_opening_db(tmp_path, engine):
    block = {"writes": ["link", "digest"], "events": ["links.saved"], "catalog": {
        "engine": engine, "path": "{DATA_DIR}/absent.db", "tables": ["links"], "hidden_columns": ["sessions.cookies"],
    }}
    repo = write_manifest(tmp_path / "toy", "toy", 5255, extra={"x-knowledge": block, "x-other": 123})
    app, = registry.scan([str(repo)])
    assert app.knowledge == block
    assert app.knowledge_errors == []
    assert app.to_dict()["x-knowledge"] == block
    assert "knowledge_errors" not in app.to_dict()
    public = app.to_dict()
    public["x-knowledge"]["catalog"]["tables"].clear()
    assert app.knowledge["catalog"]["tables"] == ["links"]


@pytest.mark.parametrize(("block", "field"), [
    (None, "x-knowledge"),
    ([], "x-knowledge"),
    ({"writes": "link"}, "x-knowledge.writes"),
    ({"events": [""]}, "x-knowledge.events"),
    ({"event": ["links.saved"]}, "x-knowledge.event"),
    ({"catalog": True}, "x-knowledge.catalog"),
    ({"catalog": {"engine": "postgres", "path": "catalog.db", "tables": []}}, "x-knowledge.catalog.engine"),
    ({"catalog": {"engine": "sqlite", "path": "", "tables": []}}, "x-knowledge.catalog.path"),
    ({"catalog": {"engine": "sqlite", "path": "catalog.db"}}, "x-knowledge.catalog.tables"),
    ({"catalog": {"engine": "sqlite", "path": "catalog.db", "tables": [], "hidden_columns": ["cookie"]}},
     "x-knowledge.catalog.hidden_columns"),
])
def test_invalid_extension_keeps_app_and_quarantines_declaration(tmp_path, block, field):
    repo = write_manifest(tmp_path / "toy", "toy", 5255, extra={"x-knowledge": block})
    app, = registry.scan([str(repo)])
    assert app.knowledge is None
    assert app.knowledge_errors[0].startswith(field + " ")
    assert "x-knowledge" not in app.to_dict()
    assert app.to_dict()["knowledge_errors"] == app.knowledge_errors


def test_knowledge_tool_and_cli_over_isolated_hub(tmp_path, capsys):
    repo = write_manifest(tmp_path / "toy", "toy", 5255)
    _file(repo, "schema.sql", "CREATE TABLE notes (body TEXT);")
    _stage(repo, "schema.sql")
    data = tmp_path / "hub-data"
    cfg = HubConfig.load(env={"HOARD_HUB_DATA_DIR": str(data), "HOARD_HUB_ROOTS": str(repo),
                              "HOARD_HUB_PORT": str(free_port())})
    hub = Hub(cfg)
    server = serve(hub)
    headers = {"Authorization": f"Bearer {Path(cfg.token_file).read_text(encoding='utf-8').strip()}"}
    try:
        tool = next(row for row in tools.all_tools() if row["name"] == "hub_knowledge_scan")
        assert tool["annotations"] == {"readOnlyHint": True}
        assert len(tool["description"].splitlines()[0]) <= 110
        status, reply = http(cfg.url + "/api/agent/tools/hub_knowledge_scan", {"app": "toy"}, headers)
        assert status == 200 and reply["result"]["counts"]["new"] == 1
        args = ["--hub-url", cfg.url, "--token-file", cfg.token_file, "knowledge-scan", "--app", "toy"]
        assert cli.main(args) == 0
        assert "schema.sql:1  notes  notes  [new]" in capsys.readouterr().out
        assert cli.main([*args, "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["result"] == reply["result"]
        assert cli.main([*args[:-1], "unknown"]) == 1
        assert "Unknown registered app" in capsys.readouterr().err
    finally:
        server.shutdown()
        server.server_close()
        hub.close()


def test_stdio_scan_does_not_autostart_hub(monkeypatch):
    def forbidden():
        pytest.fail("A knowledge scan must never start the Hub")

    monkeypatch.setattr(mcp, "_hub_up", lambda: False)
    monkeypatch.setattr(mcp, "_ensure_hub", forbidden)
    reply = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": knowledge.TOOL_NAME, "arguments": {}}})
    assert reply["result"]["isError"]
    assert "requires a running Hub" in reply["result"]["content"][0]["text"]
