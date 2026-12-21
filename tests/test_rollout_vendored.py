"""scripts/rollout_vendored.py: one commit per app, nobody's work overwritten, and a way back."""
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "rollout_vendored.py"
spec = importlib.util.spec_from_file_location("rollout_vendored", SCRIPT)
rollout = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rollout)
OLD = '__version__ = "0"\n'


def _git(repo, *args):
    res = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return res.stdout.strip()


@pytest.fixture
def family(tmp_path):
    root = tmp_path / "apps"
    for name in ("Alpha Hoard", "Beta Hoard", "Gamma Hoard"):
        repo = root / name
        pkg = repo / "pkg" / "hoard_link"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text(OLD, encoding="utf-8")
        (pkg / "gone_upstream.py").write_text("X = 1\n", encoding="utf-8")
        (repo / "mine.txt").write_text("app\n", encoding="utf-8")
        (repo / "faustus-plugin.json").write_text(json.dumps({"id": name.split()[0].lower()}), encoding="utf-8")
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "config", "user.name", "Test")
        _git(repo, "config", "user.email", "test@example.invalid")
        _git(repo, "config", "core.autocrlf", "false")
        _git(repo, "add", ".")
        _git(repo, "commit", "-q", "-m", "Start")
    return root, tmp_path / "data"


def _version_in(repo):
    return (repo / "pkg/hoard_link/__init__.py").read_text(encoding="utf-8")


def test_the_copy_is_committed_alone_and_can_be_taken_back(family):
    root, data = family
    alpha, beta, gamma = (root / f"{n} Hoard" for n in ("Alpha", "Beta", "Gamma"))
    (alpha / "mine.txt").write_text("the author is still writing\n", encoding="utf-8")
    (beta / "pkg/hoard_link/__init__.py").write_text(OLD + "# a local fix\n", encoding="utf-8")

    dry = rollout.roll_out([str(root)], data, dry=True, say=lambda _s: None)
    assert {r["app"]: r["state"] for r in dry["apps"]} == {"alpha": "would update", "beta": "skipped", "gamma": "would update"}
    assert _version_in(alpha) == OLD and not data.exists()

    done = rollout.roll_out([str(root)], data, say=lambda _s: None)
    rows = {r["app"]: r for r in done["apps"]}
    assert rows["alpha"]["state"] == rows["gamma"]["state"] == "updated"
    assert rows["beta"]["state"] == "skipped" and "uncommitted" in rows["beta"]["why"]
    assert "a local fix" in _version_in(beta)
    assert _version_in(alpha) == (rollout.sync.SRC_PY / "__init__.py").read_text(encoding="utf-8")
    assert not (alpha / "pkg/hoard_link/gone_upstream.py").exists()
    assert _git(alpha, "status", "--porcelain") == "M mine.txt"          # the author's file was not committed
    assert rollout.roll_out([str(root)], data, ["alpha"], say=lambda _s: None)["apps"][0]["state"] == "current"

    back = rollout.undo(data, done["id"], say=lambda _s: None)
    assert {r["app"]: r["state"] for r in back["apps"]} == {"alpha": "undone", "beta": "skipped", "gamma": "undone"}
    assert _version_in(gamma) == OLD and (gamma / "pkg/hoard_link/gone_upstream.py").is_file()
    assert _git(alpha, "status", "--porcelain") == "M mine.txt"


def test_an_app_that_cannot_load_the_new_copy_keeps_the_old_one(family):
    root, data = family
    res = rollout.roll_out([str(root)], data, check=lambda folder: "boom" if folder.name.startswith("Alpha") else None,
                           say=lambda _s: None)
    rows = {r["app"]: r for r in res["apps"]}
    assert rows["alpha"]["state"] == "restored" and "boom" in rows["alpha"]["why"] and rows["beta"]["state"] == "updated"
    alpha = root / "Alpha Hoard"
    assert _version_in(alpha) == OLD and _git(alpha, "status", "--porcelain") == ""


def test_verify_compares_what_the_app_answers_with_each_copy(family):
    root, data = family
    good = {"GET /": [200, "text/html", 10], "GET /x": [404, "", 0], "tools": ["a", "b"], "tool a": [200, "", {}]}

    def look(folder):
        new = _version_in(folder) != OLD
        if folder.name.startswith("Alpha"):
            return ({**good, "tool a": [500, "", {}], "tools": ["a"]} if new else good), ""
        if folder.name.startswith("Beta"):
            return (None, "it does not start") if new else (good, "")
        return ({**good, "GET /": [200, "text/html", 12], "tool c": [200, "", {}]} if new else good), ""

    rows = {r["app"]: r for r in rollout.roll_out([str(root / "Alpha Hoard"), str(root)], data, look=look, say=lambda _s: None)["apps"]}
    assert rows["alpha"]["state"] == "restored" and "tool b is gone" in rows["alpha"]["why"] and "now 500" in rows["alpha"]["why"]
    assert rows["beta"]["state"] == "restored" and "does not start" in rows["beta"]["why"]
    assert rows["gamma"]["state"] == "updated" and rows["gamma"]["verified"] == "5 answers, 3 the same"
    assert _version_in(root / "Beta Hoard") == OLD and _git(root / "Beta Hoard", "status", "--porcelain") == ""


def test_an_app_that_does_not_come_back_is_reverted(family):
    root, data = family
    restarts = []

    class Hub:
        def state(self, ident):
            return "running" if ident in ("alpha", "beta") else "down"

        def restart(self, ident):
            restarts.append(ident)
            return ident != "alpha"

    res = rollout.roll_out([str(root)], data, hub=Hub(), say=lambda _s: None)
    rows = {r["app"]: r for r in res["apps"]}
    assert rows["alpha"]["state"] == "reverted" and rows["beta"]["restarted"] and rows["gamma"]["state"] == "updated"
    assert restarts == ["alpha", "alpha", "beta"] and _version_in(root / "Alpha Hoard") == OLD
