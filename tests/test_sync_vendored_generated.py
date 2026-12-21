"""scripts/sync_vendored.py writes the Node commons generated from Python strings (the copilot launcher and the
``<hoard-related>`` element) and refreshes ``fam-related.js`` together with what it needs. Runs on a copy of the
script in a scratch folder, never on this repository's files."""
from __future__ import annotations

import runpy
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "sync_vendored.py"


def _lab(tmp_path: Path, *, related: bytes = b"stale", launcher: bytes = b"canonical launcher") -> Path:
    lab = tmp_path / "lab"
    fixtures = {
        "scripts/sync_vendored.py": SCRIPT.read_bytes(),
        "scripts/py311.py": (ROOT / "scripts" / "py311.py").read_bytes(),
        "hoard_link/hub/drift.py": (ROOT / "hoard_link/hub/drift.py").read_bytes(),
        "hoard_link/copilot_launcher.py": b"LAUNCHER_JS = 'canonical launcher'\n",
        "hoard_link/related_element.py": "RELATED_JS = 'canonical «related»'\n".encode("utf-8"),
        "hoard_link/_data/family-services.json": b"{}\n",
        "js/hoard-commons/copilot-launcher.js": launcher,
        "js/hoard-commons/related.js": related,
        "js/hoard-commons/family-services.json": b"{}\n",
    }
    for rel, data in fixtures.items():
        path = lab / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (lab / "family").mkdir()
    return lab


def _sync(lab: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", str(lab / "scripts/sync_vendored.py"), "--roots", str(lab / "family"),
                           *args], capture_output=True, text=True, timeout=120, encoding="utf-8")


def test_check_reports_a_stale_related_js_and_writes_nothing(tmp_path):
    lab = _lab(tmp_path)
    out = _sync(lab, "--check")
    assert out.returncode == 1, out.stdout + out.stderr
    assert "Node related.js needs regeneration" in out.stdout
    assert "copilot-launcher.js" not in out.stdout                               # that one is current
    assert (lab / "js/hoard-commons/related.js").read_bytes() == b"stale"


def test_a_run_regenerates_related_js_from_related_js_source(tmp_path):
    lab = _lab(tmp_path, launcher=b"old launcher")
    out = _sync(lab)
    assert out.returncode == 0, out.stdout + out.stderr
    assert (lab / "js/hoard-commons/related.js").read_text(encoding="utf-8") == "canonical «related»"
    assert (lab / "js/hoard-commons/copilot-launcher.js").read_bytes() == b"canonical launcher"
    again = _sync(lab, "--check")
    assert again.returncode == 0 and "0 change(s)" in again.stdout, again.stdout


def test_files_selection_reaches_the_generated_element_through_its_companions(tmp_path):
    lab = _lab(tmp_path)
    out = _sync(lab, "--files", "fam-related.js", "--check")
    assert out.returncode == 1 and "Node related.js needs regeneration" in out.stdout, out.stdout
    unrelated = _sync(lab, "--files", "link.py", "--check")
    assert unrelated.returncode == 0 and "related.js" not in unrelated.stdout, unrelated.stdout


def test_a_checkout_without_the_element_source_skips_it(tmp_path):
    lab = _lab(tmp_path)
    (lab / "hoard_link/related_element.py").unlink()
    out = _sync(lab, "--check")
    assert out.returncode == 0 and "related.js" not in out.stdout, out.stdout + out.stderr


def test_companions_and_generated_list():
    script = runpy.run_path(str(SCRIPT))
    assert ("related.js", "related_element.py", "RELATED_JS") in script["GENERATED_JS"]
    assert ("copilot-launcher.js", "copilot_launcher.py", "LAUNCHER_JS") in script["GENERATED_JS"]
    assert script["with_companions"](None) is None
    assert script["with_companions"]({"fam-related.js"}) == {"fam-related.js", "related.js", "fam-services.js", "fam-known.js", "known.js"}
    assert script["with_companions"]({"related_element.py"}) >= {"related.js", "fam-related.js"}
    assert script["with_companions"]({"link.py"}) == {"link.py"}


def test_the_repository_copies_are_current():
    """What the script would write for this repository equals what is committed (read-only)."""
    script = runpy.run_path(str(SCRIPT))
    for name, filename, attribute in script["GENERATED_JS"]:
        text = script["_module_text"](filename, attribute).encode("utf-8")
        assert (ROOT / "js" / "hoard-commons" / name).read_bytes() == text, name
