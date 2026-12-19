import shlex
import site
import shutil
from hoard_link._process import run_hidden
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoard_link.atomic import write_json_atomic
from hoard_link.hub import integration_checks as checks
from hoard_link.hub import integration_git as git
from hoard_link.hub.agora import Agora, AgoraError
from hoard_link.hub.integration import IntegrationFacet, submission_tests
from hoard_link.hub.config import HubConfig, REPO_DIR


def test_nested_hub_uses_its_own_catalog_and_token(tmp_path, monkeypatch):
    private = tmp_path / "outside"
    monkeypatch.setenv("HOARD_HUB_ROOTS", str(private))
    monkeypatch.setenv("HOARD_HUB_TOKEN_FILE", str(private / "token"))
    env, recorded = checks.isolated_env(tmp_path / "outer", *checks.isolated_paths(REPO_DIR, REPO_DIR, "pytest"))
    assert not ({"HOARD_HUB_ROOTS", "HOARD_HUB_TOKEN_FILE"} & (env.keys() | recorded.keys()))
    outer = HubConfig.load(env=env)
    assert outer.isolated and outer.roots == []
    assert Path(outer.token_file) == tmp_path / "outer" / "hub" / "mcp-token"
    inner = Path(env["TEMP"]) / "pytest" / "profile"
    data = inner / "hub"
    data.mkdir(parents=True)
    write_json_atomic(data / "hub.json", {"roots": [str(inner / "apps")]})
    nested = HubConfig.load(env={**env, "HOARD_HUB_DATA_DIR": str(data),
                                 "FAUSTUS_DIR": str(inner / "faustus"), "HOARD_HUB_PORT": "50310"})
    assert nested.validate_isolation() == inner.resolve()
    assert nested.roots == [str(inner / "apps")]
    assert Path(nested.token_file) == data / "mcp-token"
    assert not private.exists()


@pytest.mark.parametrize("name,has_venv,expected", [("Faustus", True, True), ("faustus", False, False),
                                                    ("Other", True, False)])
def test_isolated_nested_python_uses_faustus_test_environment(tmp_path, monkeypatch, name, has_venv, expected):
    repo = tmp_path / name
    work = tmp_path / "candidate"
    work.mkdir()
    python = repo / "venv" / "Scripts" / "python.exe"
    if has_venv:
        python.parent.mkdir(parents=True)
        python.touch()
    key = "FAUSTUS_PROJECT_PYTHON"
    monkeypatch.setenv(key, "outside")
    seen = {}

    def run(repo, work, files, report, *args, env, **kwargs):
        seen.update(env)
        report.write_text('<testsuite><testcase classname="sample" name="test_child"/></testsuite>', encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout=b"")

    monkeypatch.setattr(checks, "local_tests", run)
    result = checks.suite(None, repo, work, ["test_child.py"], tmp_path / "report.xml", "contract",
                          remote=None, base="base", ref="published", isolated=True)
    assert seen.get(key) == result["execution"]["environment"].get(key) == (str(python) if expected else None)


def test_explicit_paths_remain_for_external_node_and_legacy_suites(tmp_path):
    for repo, work, runner in [(tmp_path, REPO_DIR, "pytest"), (REPO_DIR, REPO_DIR, "node"),
                                (REPO_DIR, tmp_path, "pytest")]:
        directories, files = checks.isolated_paths(repo, work, runner)
        assert directories["HOARD_HUB_ROOTS"] == "roots"
        assert files["HOARD_HUB_TOKEN_FILE"] == "hub/mcp-token"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows browser installation")
def test_isolated_browser_binaries_and_separate_profile(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    binaries = profile / "ms-playwright"
    binaries.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(profile))
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(profile))
    env, _ = checks.isolated_env(tmp_path / "data", checks.ISOLATED_DIRS)
    assert Path(env["PLAYWRIGHT_BROWSERS_PATH"]) == binaries
    assert Path(env["LOCALAPPDATA"]).is_relative_to(tmp_path / "data")
    assert Path(env["USERPROFILE"]).is_relative_to(tmp_path / "data")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows known folders")
def test_isolated_chrome_has_a_local_folder_even_without_installed_browsers(tmp_path, monkeypatch):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "outside"))
    dirs = {**checks.ISOLATED_DIRS, "USERPROFILE": "test-profile"}
    env, recorded = checks.isolated_env(tmp_path / "data", dirs)
    local = Path(env["USERPROFILE"]) / "AppData" / "Local"
    assert local == tmp_path / "data" / "test-profile" / "AppData" / "Local"
    assert local.is_dir() and not list(local.iterdir())
    assert recorded["LOCALAPPDATA"] == env["LOCALAPPDATA"] == str(tmp_path / "data" / dirs["LOCALAPPDATA"])
    assert not (tmp_path / "outside").exists()


@pytest.mark.skipif(sys.platform != "win32" or not site.ENABLE_USER_SITE, reason="Windows user site")
def test_isolated_pywin32_paths_without_running_startup_hooks(tmp_path):
    packages = tmp_path / "packages"
    lib = packages / "win32" / "lib"
    lib.mkdir(parents=True)
    (lib / "example_extension.py").write_text("value = 42", encoding="utf-8")
    (packages / "pywin32.pth").write_text(
        "import os; os.environ['UNEXPECTED_HOOK']='1'\n", encoding="utf-8")
    test = tmp_path / "test_example.py"
    test.write_text("import os, example_extension\ndef test_extension():\n"
                    "    assert example_extension.value == 42\n"
                    "    assert 'UNEXPECTED_HOOK' not in os.environ\n", encoding="utf-8")
    env, _ = checks.isolated_env(tmp_path / "data", checks.ISOLATED_DIRS)
    # The fixture user site stands in for the actual dependency directory.
    env["PYTHONPATH"] = site.getusersitepackages()
    result = run_hidden([sys.executable, "-c", checks.PYTEST_WITH_USER_SITE, str(packages),
                         ".".join(map(str, sys.version_info[:2])), "-q", str(test)],
                        cwd=tmp_path, env=env, capture_output=True, timeout=60)
    assert result.returncode == 0, (result.stdout, result.stderr)


PYTHON_FOCAL = """
import os
from pathlib import Path

def test_isolated(tmp_path, request):
    import tempfile
    assert Path(tempfile.gettempdir()).resolve() in tmp_path.resolve().parents
    checkout = Path.cwd()
    data = Path(os.environ["TEMP"]).parent
    assert Path(request.config.option.xmlpath).parent == data.parent
    assert checkout.name in ("baseline", "candidate")
    assert data not in checkout.parents
    assert Path.home() == data / "home"
    for key in ("FAUSTUS_DIR", "HOARD_HUB_ROOTS", "HOARD_HUB_DATA_DIR",
                "APPDATA", "LOCALAPPDATA", "EXAMPLE_DATA_DIR", "TOY_STORAGE"):
        folder = Path(os.environ[key])
        assert folder.is_dir() and folder.is_relative_to(data)
        assert not (folder / "private.txt").exists()
    assert "HOARD_FAUSTUS_DIR" not in os.environ
    assert "HOARD_HUB_FAUSTUS_DIR" not in os.environ
    assert "HOARD_TEST_PRIVATE_PATH" not in os.environ
    assert os.environ["HOARD_HUB_AUTOSTART"] == "0"
    assert os.environ["HOARD_HUB_URL"] == "http://127.0.0.1:1"
    (checkout / "only-in-worktree.txt").write_text("test result")
"""

NODE_FOCAL = """
import assert from "node:assert/strict";
import { existsSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { describe, test } from "node:test";

describe("storage", () => {
    test("isolated", () => {
        const env = process.env;
        const data = path.dirname(env.TEMP);
        assert.equal(homedir(), path.join(data, "home"));
        for (const key of ["FAUSTUS_DIR", "HOARD_HUB_ROOTS", "HOARD_HUB_DATA_DIR",
                           "APPDATA", "LOCALAPPDATA", "EXAMPLE_DATA_DIR", "TOY_STORAGE"]) {
            assert.ok(env[key].startsWith(data + path.sep));
            assert.ok(existsSync(env[key]));
            assert.ok(!existsSync(path.join(env[key], "private.txt")));
        }
        assert.equal(env.NODE_OPTIONS, undefined);
        assert.equal(env.HOARD_TEST_PRIVATE_PATH, undefined);
        assert.equal(env.HOARD_HUB_AUTOSTART, "0");
        assert.equal(env.HOARD_HUB_URL, "http://127.0.0.1:1");
        assert.match(path.basename(process.cwd()), /^(baseline|candidate)$/);
        writeFileSync("only-in-worktree.txt", "test result");
    });
});
"""


def write(repo, file, text):
    path = repo / file
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(text, encoding="utf-8")


def commit(repo, message, *files):
    git.git(repo, "add", "--", *files)
    git.git(repo, "commit", "-m", message)
    return git.git_text(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("new_failure", [False, True])
def test_published_focals_use_temporary_worktrees_and_data(tmp_path, monkeypatch, new_failure):
    if not shutil.which("node"):
        pytest.skip("Node is required for the focal test integration")
    private = tmp_path / "parent profile"
    private.mkdir()
    write(private, "private.txt", "original data")
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "FAUSTUS_DIR", "HOARD_FAUSTUS_DIR",
                 "HOARD_HUB_FAUSTUS_DIR", "HOARD_HUB_ROOTS", "HOARD_HUB_DATA_DIR", "EXAMPLE_DATA_DIR",
                 "HOARD_TEST_PRIVATE_PATH"):
        monkeypatch.setenv(name, str(private))
    monkeypatch.setenv("NODE_OPTIONS", "--require=nonexistent-parent-module")
    monkeypatch.setattr(checks, "SUITE_LOCK", tmp_path / "test-slot")

    repo = tmp_path / "Toy repository"
    repo.mkdir()
    git.git(repo, "init", "-b", "main")
    git.git(repo, "config", "user.name", "Test")
    git.git(repo, "config", "user.email", "test@example.invalid")
    py = "tests/test_isolation.py"
    js = "tests/rooms with spaces/storage.test.js"
    mjs = "tests/other.test.mjs"
    manifest = "faustus-plugin.json"
    write_json_atomic(repo / manifest, {"x-family": {"isolated_instance": {"data_env": "TOY_STORAGE"}}})
    write(repo, "package.json", '{"type":"module"}')
    write(repo, py, PYTHON_FOCAL)
    write(repo, js, NODE_FOCAL)
    write(repo, mjs, 'import { test } from "node:test"; test("other file", () => {});')
    base = commit(repo, "Create toy baseline", py, js, mjs, manifest, "package.json")
    git.git(repo, "switch", "-c", "delivery")
    regression = "throw Error('new failure');" if new_failure else ""
    write(repo, js, NODE_FOCAL + f'\ntest("delivery case", () => {{ {regression} }});')
    head = commit(repo, "Change Node tests", js)
    git.git(repo, "switch", "main")
    published = git.merge_candidate(repo, head)
    write(repo, js, 'throw Error("staged change");')
    git.git(repo, "add", "--", js)
    write(repo, js, 'throw Error("dirty checkout");')
    write(repo, "untracked.txt", "uncommitted data")
    original_status = git.git_text(repo, "status", "--porcelain")
    original_worktrees = git.git_text(repo, "worktree", "list", "--porcelain")

    registry = tmp_path / "suite-registry.json"
    write_json_atomic(registry, {"repositories": [{"name": repo.name, "commit": base, "status": "passed",
        "results": {"node": {"status": "passed"}}}]})
    monkeypatch.setenv("HOARD_HUB_SUITE_BASELINE", str(registry))
    monkeypatch.delenv("HOARD_HUB_SUITE_COMPARISON", raising=False)
    agora = Agora(tmp_path / "agora.db", repo_lookup=lambda name: repo if name == repo.name else None)
    hub = SimpleNamespace(config=SimpleNamespace(data_dir=str(tmp_path / "station")),
                          facet=lambda name: SimpleNamespace(agora=agora))
    facet = IntegrationFacet(hub)
    agora.check_integration_closure = facet.check_closure
    tools = facet.handlers()
    try:
        task = agora.task_add({"agent": "owner", "title": "Check focused tests", "repo": repo.name})["task"]
        args = {"agent": "owner", "task_id": task["id"]}
        agora.task_claim(args)
        agora.task_submit({**args, "branch": "delivery", "commits": [head], "summary": f"Test-Paths: {py}, {js}, {mjs}"})
        agora.task_review({**args, "agent": "reviewer", "verdict": "approve",
                           "expected_submission_revision": 1, "body": "Reviewed."})
        if not new_failure:
            git.git(repo, "branch", "-d", "delivery")
            plan = tools["hub_integration_plan"]({**args, "revision": 1})
            assert plan["plan"]["published_commit"] == published
            assert not tools["hub_integration_run"]({**args, "revision": 1, "merge": True})["ok"]
        close = {**args, "commits": [published], "result": "Checked."}
        with pytest.raises(AgoraError) as missing:
            agora.task_done(close)
        assert missing.value.extra["error_code"] == "integration_test_evidence"
        invalid = tools["hub_integration_plan"]({**args, "revision": 1, "test_paths": ["tests/absent.test.js"]})
        assert invalid["status"] == 400 and "absent from the delivery" in invalid["error"]

        run = tools["hub_integration_run"]({**args, "revision": 1, "merge": False})
        assert run["ok"], run
        receipt_id = run["receipt"]["id"]
        with facet.queue_changed:
            assert facet.queue_changed.wait_for(lambda: not facet.active, timeout=60)
        receipt = tools["hub_integration_status"]({"id": receipt_id})["receipt"]
        assert receipt["state"] == ("regressions" if new_failure else "checked"), receipt
        evidence = receipt["test_evidence"]
        archive = tmp_path / "station" / "integration" / receipt_id
        assert len(list(archive.glob("contract-*.xml"))) == 6
        assert (evidence["mode"], evidence["commit"], evidence["machine"]) == ("isolated", published, "local")
        for stage, revision in (("baseline", base), ("published", published)):
            assert {run["runner"] for run in evidence[stage]} == {"pytest", "node"}
            assert {file for run in evidence[stage] for file in run["files"]} == {py, js, mjs}
            assert {run["commit"] for run in evidence[stage]} == {revision}
            for process in evidence[stage]:
                cwd = Path(process["cwd"])
                assert not cwd.exists() and not cwd.is_relative_to(repo)
                assert not cwd.is_relative_to(tmp_path / "station")
                assert all(str(private) not in value for value in process["environment"].values())
                assert not Path(process["environment"]["FAUSTUS_DIR"]).exists()
        assert receipt["comparison"]["candidate"]["counts"] == {
            "passed": 3 if new_failure else 4, "failed": int(new_failure), "skipped": 0}
        assert git.git_text(repo, "status", "--porcelain") == original_status
        assert git.git_text(repo, "show", f":{js}") == 'throw Error("staged change");'
        assert (repo / js).read_text() == 'throw Error("dirty checkout");'
        assert git.git_text(repo, "worktree", "list", "--porcelain") == original_worktrees
        assert git.git_text(repo, "rev-parse", "HEAD") == published
        assert (private / "private.txt").read_text() == "original data"

        if new_failure:
            with pytest.raises(AgoraError) as rejected:
                agora.task_done(close)
            assert rejected.value.status == 409
            assert rejected.value.extra["error_code"] == "integration_new_test_failures"
            assert rejected.value.extra["closure_baseline"][0]["new"] == [f"{js}::delivery case"]
            assert agora._task_row(task["id"])["status"] == "approved"
        else:
            closure = agora.task_done(close)
            assert closure["task"]["status"] == "done"
            assert closure["closure_baseline"][0]["evidence"] == evidence
            resolution = agora.db.one("SELECT body FROM messages WHERE thread_id=? AND kind='resolution'",
                                      (task["thread_id"],))
            assert receipt_id in resolution["body"] and published in resolution["body"]
    finally:
        facet.close()
        agora.close()


@pytest.mark.parametrize("path", ["../escape.test.js", "C:/escape.test.mjs", "tests/../escape.test.js",
                                  "tests\\escape.test.mjs", "tests/support.js", "tests/a.test.js::case",
                                  "/tests/a.test.mjs", "tests/a\0.test.js", "tests//a.test.mjs"])
def test_invalid_node_path(path):
    with pytest.raises(git.IntegrationError, match="Invalid test path"):
        submission_tests(f"Test-Paths: {path}")


def test_published_node_runner_uses_remote_temporary_data(tmp_path, monkeypatch):
    if not shutil.which("node"):
        pytest.skip("Node is required for the focal test integration")
    parent = tmp_path / "parent"
    parent.mkdir()
    for key in ("FAUSTUS_DIR", "HOARD_HUB_ROOTS"):
        monkeypatch.setenv(key, str(parent))
    monkeypatch.setenv("NODE_OPTIONS", "--require=nonexistent-parent-module")
    repo = tmp_path / "remote"
    repo.mkdir()
    git.git(repo, "init", "-b", "main")
    git.git(repo, "config", "user.name", "Test")
    git.git(repo, "config", "user.email", "test@example.invalid")
    test_file = "tests/isolation.test.mjs"
    write(repo, test_file, """
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";
test("temporary data", () => {
    const data = path.dirname(process.env.TEMP);
    assert.equal(process.env.FAUSTUS_DIR, path.join(data, "faustus"));
    assert.equal(process.env.HOARD_HUB_ROOTS, path.join(data, "roots"));
    assert.ok(existsSync(process.env.HOARD_HUB_ROOTS));
    assert.equal(process.env.NODE_OPTIONS, undefined);
});
""")
    base = commit(repo, "Create toy remote", test_file)

    def ssh(command, *, input, timeout):
        _, *arguments = shlex.split(command)
        return run_hidden([sys.executable, *arguments], input=input, timeout=timeout, check=True,
                              encoding="utf-8", capture_output=True).stdout

    hub = SimpleNamespace(placement=SimpleNamespace(_ssh=ssh))
    result = checks.suite(hub, repo, repo, [test_file], tmp_path / "report.xml", "contract",
                          remote=str(repo), base=base, ref=base, isolated=True)
    assert result["counts"] == {"passed": 1, "failed": 0, "skipped": 0}
    run = result["execution"]
    assert run["runner"] == "node"
    assert Path(run["cwd"]).name == "checkout" and not Path(run["cwd"]).exists()
    assert not Path(run["environment"]["FAUSTUS_DIR"]).exists()
