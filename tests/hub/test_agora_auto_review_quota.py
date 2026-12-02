from types import SimpleNamespace

from hoard_link.hub import agora_auto_review, agora_quota_floors


def test_overwritten_capacity_pool_is_unavailable_to_auto_review(monkeypatch):
    pool = {
        "pool_id": "shared", "agent_ids": ["claude-capacity", "other-meter"],
        "reported_by": "other-meter", "reported_at": 200, "stale": False,
        "windows": [{
            "window_id": "claude.week", "measurement": "measured", "stale": False,
            "reported_at": 200, "remaining_percent": 20,
        }],
    }
    agora = SimpleNamespace(_quota_pools=lambda: {"claude": [pool]})
    console = SimpleNamespace(
        _agora=lambda: agora,
        _provider_data=lambda: {"claude": {"state": "available", "catalog": [{"id": "haiku"}]}},
        _preferences=lambda: {},
    )
    monkeypatch.setattr(agora_quota_floors, "_policy", lambda _: (1, {"claude": 45}))
    monkeypatch.setattr(agora_auto_review, "codex_observation", lambda: None)

    assert agora_auto_review._choose(console, ["claude"]) is None

    pool["reported_by"] = "claude-capacity"
    assert agora_auto_review._choose(console, ["claude"]) is None
    pool["windows"][0]["remaining_percent"] = 45
    assert agora_auto_review._choose(console, ["claude"])[0] == "claude"
