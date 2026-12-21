"""What the log remembers of the machinery (calls between apps, pages read, turns) once its rows are pruned: how much in each minute."""

from __future__ import annotations

import json

from hoard_link.hub.events import COUNTED, EventLog


def test_pruned_calls_stay_counted_by_the_minute(tmp_path):
    clock = [1_800_000_000.0]
    log = EventLog(str(tmp_path / "events.db"), keep=20, now=lambda: clock[0])
    for i in range(90):
        clock[0] += 7
        log.emit("hub.call", {"caller": "hub", "app": "ledger", "tool": "ledger_today", "ok": i % 3 > 0, "ms": 10}, source="hub")
        if i % 9 == 0:
            log.emit("faustus.turn.completed", {"model": "big", "input_tokens": 100, "output_tokens": 5, "origin": {"kind": "app", "name": "hermes", "label": "Un asunto privado"}}, source="faustus")
    since, until = 1_800_000_000.0, clock[0] + 60
    before = log.minutes(since, until)
    log.prune()
    after = log.minutes(since, until)
    assert before == after and sum(r["n"] for r in after if r["type"] == "hub.call") == 90 and sum(r["bad"] for r in after) == 30
    assert sum(r["tokens"] for r in after) == 1050 and len(log.query(type="hub.call", limit=500)) < 90
    assert {json.dumps(r["data"].get("origin")) for r in after if r["type"].startswith("faustus")} == {'{"kind": "app", "name": "hermes"}'}      # who it was for, never what about
    assert {r["type"] for r in log.minutes(since, until, ["hub.call"])} == {"hub.call"} and log.first_ts() <= since + 60
    clock[0] += 121 * 86400
    log.emit("hub.call", {"caller": "hub", "app": "ledger"}, source="hub")
    log.prune()
    assert sum(r["n"] for r in log.minutes(since, clock[0] + 60)) <= 21
    assert set(COUNTED) >= {"hub.call", "web.fetch", "faustus.turn.completed"}
