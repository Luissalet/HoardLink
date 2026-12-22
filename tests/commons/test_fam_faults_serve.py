"""The faults of an app whose server is not Starlette: the same routes, answered as ``(status, body)``."""
import json

from hoard_link import fam_faults


def _site(tmp_path, monkeypatch, answers):
    (tmp_path / "faustus-plugin.json").write_text('{"id": "atlas", "name": "Atlas", "version": "2.1"}', encoding="utf-8")
    (tmp_path / "atlas_hoard").mkdir()
    site = fam_faults.site_of("atlas", tmp_path / "atlas_hoard")
    asked = []

    def ask(method, path, body=None, timeout=12.0):
        asked.append((method, path, body))
        return answers.pop(0) if answers else (0, None)
    monkeypatch.setattr(site, "ask", ask)
    monkeypatch.setattr(site, "outbox", lambda: tmp_path / "data" / "faults.jsonl")
    return site, asked


def test_the_page_asks_what_is_fixed_and_a_report_waits_for_the_hub(tmp_path, monkeypatch):
    site, asked = _site(tmp_path, monkeypatch, [(200, {"ok": True, "fixed": [], "watching": ["f_1"]})])
    status, body = fam_faults.serve(site, "GET", "/api/family/faults/here", "screen=%2Fdocs")
    assert (status, body["watching"]) == (200, ["f_1"])
    assert asked[0][0] == "GET" and "screen=%2Fdocs" in asked[0][1] and "app=atlas" in asked[0][1]
    status, body = fam_faults.serve(site, "POST", "/api/family/faults/report", raw=json.dumps({"say": "se corta"}).encode())
    assert status == 202 and body["waiting"] and body["id"].startswith("f_")
    kept = json.loads((tmp_path / "data" / "faults.jsonl").read_text(encoding="utf-8"))
    assert (kept["body"]["app_name"], kept["body"]["version"]["version"]) == ("Atlas", "2.1")


def test_other_paths_and_bad_bodies(tmp_path, monkeypatch):
    site, asked = _site(tmp_path, monkeypatch, [])
    assert fam_faults.serve(site, "GET", "/api/health") is None
    assert fam_faults.serve(site, "GET", "/api/family/faults/other")[0] == 404
    assert fam_faults.serve(site, "GET", "/api/family/faults/version")[1]["version"] == "2.1"
    assert fam_faults.serve(site, "POST", "/api/family/faults/report", raw=b"[1]")[0] == 400
    assert fam_faults.serve(site, "POST", "/api/family/faults/report", raw=b" " * (fam_faults.MAX_REPORT + 1))[0] == 413
    assert asked == []
    monkeypatch.setenv("HOARD_FAULTS", "0")
    assert fam_faults.site_of("atlas", tmp_path) is None and fam_faults.serve(None, "GET", "/api/family/faults/here") is None
