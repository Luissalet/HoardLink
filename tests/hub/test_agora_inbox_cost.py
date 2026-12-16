"""Reading an inbox or a list costs a fixed number of queries, however many tasks and messages the spaces hold."""
from __future__ import annotations

from hoard_link.hub import agora as agora_module
from hoard_link.hub.agora import Agora


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        self.now += 1
        return self.now


def _agora(tmp_path):
    return Agora(tmp_path / "agora.db", clock=Clock(), emit=lambda *_a: None)


def _waiting(ag, n, reviewer=""):
    ids = []
    for i in range(n):
        tid = ag.task_add({"agent": "planner", "title": f"Piece {i}", "repo": "Toy"})["task"]["id"]
        ag.db.execute("UPDATE tasks SET status='review', owner='builder', reviewer=?, submitted_at=? WHERE id=?",
                      (reviewer, ag.clock(), tid))
        ids.append(tid)
    return ids


def _count_queries(ag, call):
    seen = []
    ag.db.conn.set_trace_callback(seen.append)
    try:
        return call(), len([s for s in seen if s.lstrip().upper().startswith("SELECT")])
    finally:
        ag.db.conn.set_trace_callback(None)


def test_a_long_review_queue_is_counted_whole_and_listed_in_part(tmp_path):
    ag = _agora(tmp_path)
    anyone = _waiting(ag, agora_module.INBOX_REVIEWS + 7)
    mine = _waiting(ag, 2, reviewer="critic")
    out = ag.inbox({"agent": "critic", "peek": True})
    assert out["counts"]["reviews"] == len(anyone) + 2
    assert len(out["reviews"]) == agora_module.INBOX_REVIEWS
    assert [t["id"] for t in out["reviews"][:3]] == [*mine, anyone[0]]       # the ones asked of it come first
    everywhere = ag.inbox({"agent": "critic", "all_spaces": True, "peek": True})
    assert everywhere["counts"]["reviews"] == len(anyone) + 2
    ag.close()


def test_the_queries_do_not_grow_with_the_tasks(tmp_path):
    ag = _agora(tmp_path)
    _waiting(ag, 3)
    _, few = _count_queries(ag, lambda: ag.inbox({"agent": "critic", "peek": True}))
    _, few_tasks = _count_queries(ag, lambda: ag.tasks({"limit": 100}))
    _waiting(ag, 30)
    _, many = _count_queries(ag, lambda: ag.inbox({"agent": "critic", "peek": True}))
    _, many_tasks = _count_queries(ag, lambda: ag.tasks({"limit": 100}))
    assert many == few and many_tasks == few_tasks
    ag.close()


def test_a_page_of_tasks_says_the_same_as_each_task_alone(tmp_path):
    ag = _agora(tmp_path)
    first, second, third = _waiting(ag, 3)
    ag.db.execute("INSERT INTO agora_task_deps(task_id, blocker_id) VALUES(?,?)", (second, first))
    ag.heartbeat({"agent": "builder", "state": "working"})
    ag.post({"agent": "builder", "thread_id": ag.task({"task_id": second})["task"]["thread_id"], "body": "Half way"})
    rows = {t["id"]: t for t in ag.tasks({"limit": 10})["tasks"]}
    for tid in (first, second, third):
        alone = ag._task_dict(ag.db.one("SELECT * FROM tasks WHERE id=?", (tid,)))
        assert {k: v for k, v in rows[tid].items() if k != "activity"} == {k: v for k, v in alone.items() if k != "activity"}
        assert rows[tid]["activity"]["last_progress_at"] == alone["activity"]["last_progress_at"]
        assert rows[tid]["activity"]["message_id"] == alone["activity"]["message_id"]
        assert rows[tid]["activity"]["heartbeat_at"] == alone["activity"]["heartbeat_at"]
    assert rows[second]["blocked_by"][0]["id"] == first and rows[first]["dependents"] == [second]
    assert rows[second]["activity"]["message_id"]
    ag.close()


def test_unread_messages_and_mentions_of_each_space(tmp_path):
    ag = _agora(tmp_path)
    other = ag.space_create({"agent": "planner", "title": "Other"})["space"]["id"]
    for sid in (ag.space_id, other):
        here = ag.for_space(sid)
        th = here.thread_open({"agent": "planner", "title": f"About {sid}", "body": "Look at this", "mentions": ["critic"]})
        here.post({"agent": "critic", "thread_id": th["thread"]["id"], "body": "Seen"})
        here.post({"agent": "planner", "thread_id": th["thread"]["id"], "body": "And this", "mentions": ["critic"]})
    for sid in (ag.space_id, other):
        out = ag.for_space(sid).inbox({"agent": "critic", "peek": True})
        assert [m["body"] for m in out["messages"]] == ["Look at this", "And this"]
        assert [m["body"] for m in out["pending"]][-1] == "And this"
    everywhere = ag.inbox({"agent": "critic", "all_spaces": True, "peek": True})
    assert sorted({m["space_id"] for m in everywhere["pending"]}) == sorted([ag.space_id, other])
    assert len(everywhere["messages"]) == 4
    ag.close()
