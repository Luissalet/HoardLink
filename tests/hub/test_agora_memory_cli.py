"""``agora.py remember / recall / forget``: agents write their durable notes to the central memory through the hub."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


def _cli():
    spec = importlib.util.spec_from_file_location("agora_cli_memory", Path(__file__).resolve().parents[2] / "scripts" / "agora.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fake(cli, monkeypatch, answer=None):
    calls = []

    def fake_call(method, path, body=None, timeout=150.0):
        calls.append((method, path, body, cli._SELECTED_SPACE))
        tool = (body or {}).get("tool")
        if tool == "mopple_recall":
            return {"ok": True, "result": {"ok": True, "hits": [
                {"uri": "hoard://agents/note/x", "kind": "note", "title": "Prueba heron", "snippet": "a test note"}]}}
        return answer or {"ok": True, "result": {"ok": True}}

    monkeypatch.setattr(cli, "call", fake_call)
    return calls


def test_remember_is_stable_per_agent_key_and_scope(monkeypatch, capsys):
    cli = _cli()
    calls = _fake(cli, monkeypatch)
    argv = ["--as", "builder", "--space", "mopple", "remember", "Prueba heron", "--text", "A test note.", "--project", "demo"]
    assert cli.main(argv) == 0
    assert cli.main(argv) == 0
    writes = [c for c in calls if c[2]["tool"] == "mopple_remember"]
    first, second = writes[0][2]["arguments"], writes[1][2]["arguments"]
    item = first["item"]
    # the same note twice: same address and the same idempotency key, so Mopple keeps one item
    assert item["uri"] == second["item"]["uri"] and first["idempotency_key"] == second["idempotency_key"]
    assert item["uri"].startswith("hoard://agents/note/") and item["by_app"] == "agents"
    assert item["scope"] == {"sphere": "work", "project": "demo", "world": None}
    assert item["meta"] == {"author": "builder", "key": "prueba heron", "origin": "agent"}
    assert item["source"] == {"agent": "builder", "via": "agora-cli"}
    # an app call, not an Agora request: no space id in the body, and the space is selected again afterwards
    assert all(c[1] == "/api/apps/mopple/call" and "space_id" not in c[2] and c[3] == "" for c in calls)
    assert cli._SELECTED_SPACE == "mopple"
    assert [c[2]["tool"] for c in calls] == ["mopple_remember", "mopple_restore"] * 2
    assert "hoard://agents/note/" in capsys.readouterr().out
    # new text under the same key updates the same note; another agent, key or scope is another note
    assert cli.main(["--as", "builder", "remember", "Prueba heron", "--text", "Changed.", "--project", "demo"]) == 0
    assert calls[-2][2]["arguments"]["item"]["uri"] == item["uri"]
    assert calls[-2][2]["arguments"]["idempotency_key"] != first["idempotency_key"]
    other = {cli.memory_uri("reviewer", "prueba heron", item["scope"]),
             cli.memory_uri("builder", "other", item["scope"]),
             cli.memory_uri("builder", "prueba heron", cli.memory_scope(None, None, None))}
    assert item["uri"] not in other and len(other) == 3


def test_forget_silences_in_scope_and_recall_reads(monkeypatch, capsys):
    cli = _cli()
    calls = _fake(cli, monkeypatch)
    assert cli.main(["--as", "builder", "forget", "Prueba heron", "--project", "demo"]) == 0
    silence = calls[-1][2]["arguments"]
    assert calls[-1][2]["tool"] == "mopple_silence"
    assert silence["uri"] == cli.memory_uri("builder", "prueba heron", cli.memory_scope(None, "demo", None))
    assert silence["scope"]["project"] == "demo" and silence["by_app"] == "agents"
    assert cli.main(["recall", "heron", "--mine", "--sphere", "freelance"]) == 0  # recall needs no agent id
    args = calls[-1][2]["arguments"]
    assert args == {"query": "heron", "scope": {"sphere": "freelance", "project": None, "world": None}, "limit": 8, "source_app": "agents"}
    assert "hoard://agents/note/x" in capsys.readouterr().out


def test_refusals_and_bad_input(monkeypatch, capsys):
    cli = _cli()
    _fake(cli, monkeypatch, answer={"ok": True, "result": {"ok": False, "kind": "invalid_arguments", "error": "bad"}})
    assert cli.main(["--as", "builder", "remember", "T", "--text", "x"]) == 1
    assert '"bad"' in capsys.readouterr().out
    _fake(cli, monkeypatch, answer={"ok": False, "kind": "app_down", "error": "mopple is not running", "status": 503})
    assert cli.main(["--as", "builder", "forget", "T"]) == 1
    with pytest.raises(SystemExit):
        cli.main(["--as", "builder", "remember", "T"])  # no text
    with pytest.raises(SystemExit):
        cli.main(["--as", "builder", "remember", "T", "--text", "x" * (cli.MEMORY_TEXT_MAX + 1)])
    with pytest.raises(SystemExit):
        cli.main(["remember", "T", "--text", "x"])  # writing needs an agent id
