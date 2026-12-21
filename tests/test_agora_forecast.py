"""The reviewer's note: left when a delivery is flagged, never in the way."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from hoard_link.hub import agora_forecast as F
from hoard_link.hub.agora import Agora

SAID = {"enabled": True, "changes": True, "probability": 0.62, "usual": 0.28, "why": [{"key": "why_no_tests"}, {"key": "why_sent_back"}, {"key": "unknown"}], "reason": ""}


@pytest.fixture
def board(tmp_path):
    store = Agora(tmp_path / "agora.db")
    yield store
    store.close()


def deliver(store, **extra):
    task = store.task_add({"agent": "builder", "title": "Export the shop", **extra})["task"]
    store.task_claim({"agent": "builder", "task_id": task["id"]})
    return store.task_submit({"agent": "builder", "task_id": task["id"], "summary": "Done", "commits": ["abc1234"]})["task"]


def texts(store, task):
    return [(m["author"], m["kind"], m["body"]) for m in store.thread({"thread_id": task["thread_id"], "agent": "checker"})["messages"]]


def test_a_flagged_delivery_gets_one_line_and_stays_as_it_was(board):
    task = deliver(board)
    assert F.Forecaster(board, lambda t, r: SAID).ask(task["id"], 1, task.get("space_id") or "")
    author, kind, body = texts(board, task)[-1]
    assert (author, kind) == ("revisor", "system")
    assert "62 %" in body and "28 %" in body and "no toca pruebas" in body and "no es un veredicto" in body and "unknown" not in body
    assert board.task({"task_id": task["id"]})["task"]["status"] == "review"


@pytest.mark.parametrize("said", [None, {"enabled": False, "system": "x"}, {**SAID, "changes": False}])
def test_nothing_is_said_when_it_is_off_or_not_flagged(board, said):
    task = deliver(board)
    before = texts(board, task)
    assert F.Forecaster(board, lambda t, r: said).ask(task["id"], 1) is None
    assert texts(board, task) == before


def test_a_late_answer_is_dropped(board):
    task = deliver(board)
    board.task_review({"agent": "checker", "task_id": task["id"], "expected_submission_revision": 1, "verdict": "approve", "body": "Fine"})
    assert F.Forecaster(board, lambda t, r: SAID).ask(task["id"], 1) is None


def test_the_delivery_does_not_wait_and_a_failure_is_silent(board):
    task, gate, asked = deliver(board), threading.Event(), []

    def slow(t, r):
        asked.append((t, r))
        gate.wait(5)
        if len(asked) == 1:
            raise RuntimeError("no model")
        return SAID

    worker = F.Forecaster(board, slow)
    started = time.monotonic()
    assert worker.delivered(task) and worker.delivered(task)
    assert time.monotonic() - started < 0.5
    gate.set()
    worker._queue.join()
    assert len(asked) == 2 and texts(board, task)[-1][0] == "revisor"
    worker.close()
    assert not worker._thread.is_alive() and worker.delivered(task) is False


def test_the_hub_does_not_wake_the_app_for_a_note():
    app = SimpleNamespace(id="pygmalion")
    calls = []
    hub = SimpleNamespace(get=lambda i: app, reachable=lambda a: a, _listening=lambda a: False, call_app=lambda *a, **k: calls.append(a) or {"ok": True, "result": SAID})
    assert F.ask_family(hub)(5, 1) is None and calls == []
    hub._listening = lambda a: True
    assert F.ask_family(hub)(5, 1) == SAID and calls[0][:2] == ("pygmalion", "reviews_predict")
    hub.call_app = lambda *a, **k: {"ok": False, "error": "409"}
    assert F.ask_family(hub)(5, 1) is None
