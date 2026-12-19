"""Focal test selection, paired baseline runs and optional Spark execution."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shlex
import site
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from .. import _process
from .._process import run_hidden
from ..atomic import read_json, write_bytes_atomic
from .config import REPO_DIR
from .integration_git import IntegrationError, diff_bytes, git, test_path, test_runner


SUITE_LOCK = Path(tempfile.gettempdir()) / "hoard-integration-test-slot.json"
MARKERS = "not (inference or live_model or gpu)"
CONFIG = ".hoard-integration.json"
TIMEOUT = 300
BATCH_SIZE = 40
EXCLUDED_ENV = ("AGORA_", "HOARD_HUB_", "PYTEST_", "GIT_DIR", "GIT_WORK_TREE",
                "GIT_INDEX_FILE", "GIT_COMMON_DIR", "PYTHONPATH", "VIRTUAL_ENV")
SYSTEM_ENV = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE",
              "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "LANG", "LC_ALL", "LC_CTYPE"}
ISOLATED_DIRS = {"HOME": "home", "USERPROFILE": "home", "APPDATA": "home/roaming",
                 "LOCALAPPDATA": "home/local", "XDG_CONFIG_HOME": "home/config",
                 "XDG_DATA_HOME": "home/share", "XDG_CACHE_HOME": "home/cache",
                 "XDG_STATE_HOME": "home/state", "TMP": "temp", "TEMP": "temp", "TMPDIR": "temp",
                 "FAUSTUS_DIR": "faustus", "HOARD_HUB_DATA_DIR": "hub", "HOARD_HUB_ROOTS": "roots"}
ISOLATED_FLAGS = {"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "HOARD_HUB_AUTOSTART": "0",
                  "HOARD_HUB_ISOLATED_CATALOG": "1", "HOARD_HUB_URL": "http://127.0.0.1:1",
                  "HOARD_HUB_PORT": "1", "HOARD_HUB_JOBS": "0", "HOARD_NO_BROWSER": "1", "HOARD_SKILLS": "0"}
ISOLATED_FILES = {"HOARD_HUB_TOKEN_FILE": "hub/mcp-token"}

# Keep access to installed test libraries when Python normally finds them through
# the account's site-packages, without activating the account's .pth files.
PYTEST_WITH_USER_SITE = """
import os, runpy, site, sys
directory, version = sys.argv[1:3]
if site.ENABLE_USER_SITE and ".".join(map(str, sys.version_info[:2])) == version:
    sys.path.append(directory)
    # Redirecting APPDATA hides pywin32's normal .pth paths. Restore only
    # its extension directories, without executing user-site startup hooks.
    if sys.platform == "win32" and os.path.isfile(os.path.join(directory, "pywin32.pth")):
        win32 = os.path.join(directory, "win32")
        sys.path.extend([win32, os.path.join(win32, "lib")])
sys.argv[1:3] = []
runpy.run_module("pytest", run_name="__main__", alter_sys=True)
"""


def config_at(repo, ref):
    raw = git(repo, "show", f"{ref}:{CONFIG}", check=False)
    if raw.returncode:
        return {}
    config = json.loads(raw.stdout)
    if not isinstance(config, dict):
        raise IntegrationError(f"{CONFIG} must contain an object")
    return config


def contract_timeout(config):
    seconds = config.get("contract_timeout_seconds", TIMEOUT)
    if type(seconds) is not int or seconds < 1:
        raise IntegrationError(f"{CONFIG}: contract_timeout_seconds must be a positive integer")
    return seconds


def tests_for(delta, available, declared, config):
    tests = {file for file in available if PurePosixPath(file).match("test_*.py") or test_runner(file) == "node"}
    selected = tests.intersection(delta) | set(declared)
    for name in delta:
        path = PurePosixPath(name)
        key = path.stem
        for pattern, items in config.get("paths", {}).items():
            if fnmatchcase(name, pattern):
                selected.update(test_path(item) for item in items)
        if key not in ("__init__", "conftest") and not path.match("test_*.py"):
            selected.update(test for test in tests if
                            (stem := PurePosixPath(test).stem.removeprefix("test_").removesuffix(".test")) == key
                            or stem.startswith(key + "_"))
    if missing := selected - available:
        raise IntegrationError("Configured tests are missing: " + ", ".join(sorted(missing)))
    inference = {name for name in selected if any(
        fnmatchcase(name, pattern) for pattern in config.get("inference", []))}
    contract = sorted(selected - inference)
    if not contract:
        raise IntegrationError("No affected contract test was selected")
    return {"contract": contract, "inference": sorted(inference)}


def test_roots(files, tracked):
    roots = {}
    for file in files:
        # Node's JUnit cases do not include the source file.
        if test_runner(file) == "node":
            roots[file] = file
            continue
        path = PurePosixPath(file)
        fallback = path.parts[0] if len(path.parts) > 1 else "."
        roots[file] = next((str(parent) for parent in path.parents
                            if parent != PurePosixPath(".") and str(parent / "conftest.py") in tracked),
                           fallback)
    return roots


def combine(results):
    counts = {key: sum(row["counts"][key] for row in results.values())
              for key in ("passed", "failed", "skipped")}
    failures = {(f"{root}/{key}" if len(results) > 1 else key): info
                for root, row in results.items() for key, info in row["failures"].items()}
    result = {"counts": counts, "failures": failures, "roots": results}
    result["elapsed_seconds"] = round(sum(row.get("elapsed_seconds", 0) for row in results.values()), 3)
    errors = [f"{root}: {row['runner_error']}" for root, row in results.items() if row.get("runner_error")]
    if errors:
        result["runner_error"] = "\n".join(errors)
        if all(row.get("case_errors") for row in results.values() if row.get("runner_error")):
            result["case_errors"] = [f"{root}/{case}" if len(results) > 1 else case
                                     for root, row in results.items() for case in row.get("case_errors", [])]
    return result


def test_env(data=None):
    """Start tests from an isolated context, even in a worker launched by Agora."""
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(EXCLUDED_ENV)}
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", HOARD_HUB_AUTOSTART="0")
    if data:
        env.update(HOARD_HUB_DATA_DIR=str(data), HOARD_HUB_TOKEN_FILE=str(data / "mcp-token"),
                   HOARD_HUB_URL="http://127.0.0.1:1")
    return env


def isolated_dirs(work):
    dirs = ISOLATED_DIRS.copy()
    # Retarget app-specific storage overrides. A manifest can declare its data
    # variable even when the Hub process does not have that variable set.
    app_keys = {key.upper() for key in os.environ
                if re.fullmatch(r"[A-Z][A-Z0-9_]*_(?:DATA_DIR|DATA_HOME|PROFILE_DIR)", key.upper())}
    if "DATA_DIR" in os.environ:
        app_keys.add("DATA_DIR")
    manifest = work / "faustus-plugin.json"
    if not manifest.is_symlink():
        data = read_json(manifest, {})
        family = data.get("x-family") if isinstance(data, dict) else None
        descriptor = family.get("isolated_instance") if isinstance(family, dict) else None
        if isinstance(descriptor, dict) and isinstance(key := descriptor.get("data_env"), str):
            if re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
                app_keys.add(key)
    dirs.update({key: f"apps/{key.lower()}" for key in sorted(app_keys - dirs.keys() - ISOLATED_FILES.keys())
                 if key not in SYSTEM_ENV and key not in ISOLATED_FLAGS})
    return dirs


def isolated_paths(repo, work, runner):
    directories = isolated_dirs(work)
    # A nested Hub validates every supplied path against its own temporary
    # directory. Let it derive the empty catalog and token from its own profile.
    # Keep explicit paths for other projects, Node and pre-isolation checkouts.
    if runner == "pytest" and repo.resolve() == REPO_DIR:
        config = work / "hoard_link" / "hub" / "config.py"
        if config.is_file() and config.resolve().is_relative_to(work.resolve()):
            source = config.read_text(encoding="utf-8")
            if "HOARD_HUB_ISOLATED_CATALOG" in source and "cfg.roots = []" in source:
                directories.pop("HOARD_HUB_ROOTS")
                return directories, {}
    return directories, ISOLATED_FILES


def isolated_env(data, directories, file_paths=ISOLATED_FILES):
    env = {key: value for key, value in os.environ.items() if key.upper() in SYSTEM_ENV}
    # Playwright's browser binaries are installed alongside Python tools.
    # Continue to put the browser profile and all application data in data.
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        browsers = Path(os.environ["LOCALAPPDATA"]) / "ms-playwright"
        if browsers.is_dir() and browsers.resolve() == browsers.absolute():
            env["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers)
    for relative in set(directories.values()):
        (data / relative).mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32" and "USERPROFILE" in directories:
        # Chrome resolves Windows' known folder even with an explicit Playwright profile.
        (data / directories["USERPROFILE"] / "AppData" / "Local").mkdir(parents=True, exist_ok=True)
    override = {key: str(data / rel) for key, rel in (directories | file_paths).items()} | ISOLATED_FLAGS
    return env | override, override


def arguments(files, report, lane, basetemp):
    markers = "inference or live_model or gpu" if lane == "marked_inference" else MARKERS
    options = [] if lane == "inference" else ["-m", markers]
    return ["-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "junit_family=xunit1", "--junitxml", str(report),
            "--basetemp", str(basetemp), *options, "--", *files]


def node_arguments(file, report):
    return ["--test", "--test-reporter=junit", f"--test-reporter-destination={report}", "--", file]


def _stable_message(message, paths):
    # Default Python reprs include process-specific addresses, unlike literal hex values in assertions.
    message = re.sub(r"(?<= at )0x[\da-fA-F]+(?=>)", "<address>", message.strip())
    for label, path in paths.items():
        path = str(path)
        variants = {path, path.replace("\\", "/"), path.replace("\\", "\\\\")}
        pattern = "|".join(re.escape(value) for value in sorted(variants, key=len, reverse=True))
        message = re.sub(rf"(?<![\w/\\])(?:{pattern})(?=[^\w.-]|$)", f"<{label}>", message)
    return message


def report_result(exit_code, report, output, *, paths=None, empty_ok=False, node_file=None):
    if exit_code == 5 and empty_ok:
        return {"counts": {"passed": 0, "failed": 0, "skipped": 0}, "failures": {}}
    if not report or exit_code not in (0, 1, 2):
        raise IntegrationError(f"Test runner exited {exit_code}: {output[-3500:]}")
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    failures = {}
    errors = []
    document = ET.fromstring(report)
    cases = ((node_file + "::" + name, case) for name, case in node_cases(document)) if node_file else (
        (case.get("classname", "") + "::" + case.get("name", ""), case) for case in document.iter("testcase"))
    for key, case in cases:
        failure = case.find("failure")
        if failure is None:
            failure = case.find("error")
            if failure is not None:
                errors.append(key)
        if failure is not None:
            counts["failed"] += 1
            # The message contains the assertion and exception. Tracebacks include
            # checkout paths and line numbers, which can differ between the two trees.
            details = _stable_message(failure.get("message", ""), paths or {})
            file = node_file or case.get("file")
            failures[key] = {"signature": hashlib.sha256(details.encode()).hexdigest(),
                             "file": file.replace("\\", "/") if file else None,
                             "message": details[:500]}
        elif case.find("skipped") is not None:
            counts["skipped"] += 1
        else:
            counts["passed"] += 1
    result = {"counts": counts, "failures": failures}
    if exit_code == 2 or errors or (node_file and exit_code and not failures):
        result["runner_error"] = output[-3500:]
        if node_file and not result["runner_error"]:
            result["runner_error"] = f"Node exited {exit_code} without reporting a failing case"
        if exit_code == 1:
            result["case_errors"] = errors
    return result


def node_cases(suite, prefix=""):
    for child in suite:
        if child.tag == "testsuite":
            yield from node_cases(child, prefix + child.get("name", "") + "::")
        elif child.tag == "testcase":
            yield prefix + child.get("name", ""), child


def app_python(repo):
    return next((repo / folder / path for folder in (".venv", "venv")
                 for path in ("Scripts/python.exe", "bin/python")
                 if (repo / folder / path).is_file()), None)


def local_tests(repo, work, files, report, lane, basetemp, *, timeout, env=None):
    if test_runner(files[0]) == "node":
        command = ["node", *node_arguments(files[0], report)]
    else:
        python = app_python(repo) or Path(sys.executable)
        args = arguments(files, report, lane, basetemp)
        if env is not None:
            version = ".".join(map(str, sys.version_info[:2]))
            args = ["-c", PYTEST_WITH_USER_SITE, site.getusersitepackages(), version, *args[2:]]
        command = [str(python), *args]
    return run_hidden(
        command, cwd=work, env=env if env is not None else test_env(report.with_suffix(".data")),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


# The Spark needs an existing checkout with the same base and an installed test
# environment. Only the proposed Git diff travels. No branch/ref is published.
REMOTE_RUNNER = """
import base64, json, os, pathlib, site, subprocess, sys, tempfile
p = json.load(sys.stdin)
repo = pathlib.Path(p["repo"]).expanduser().resolve()
env = {k: v for k, v in os.environ.items() if not k.upper().startswith(tuple(p["excluded"]))}
env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", HOARD_HUB_AUTOSTART="0")
with tempfile.TemporaryDirectory(prefix="hoard-tests-") as temp:
    temp = pathlib.Path(temp)
    work = temp / "checkout"
    report = temp / "report.xml"
    data = temp / "data"
    basetemp = temp / "pytest"
    env.update(HOARD_HUB_DATA_DIR=str(data), HOARD_HUB_TOKEN_FILE=str(data / "mcp-token"),
               HOARD_HUB_URL="http://127.0.0.1:1")
    run_hidden(["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null",
                "worktree", "add", "--detach", str(work), p["base"]],
               check=True, capture_output=True, env=env, timeout=60)
    try:
        patch = base64.b64decode(p["patch"])
        if patch:
            run_hidden(["git", "apply", "-"], cwd=work, input=patch, check=True,
                           capture_output=True, env=env, timeout=60)
        override = {}
        test_env = env
        if setup := p.get("isolation"):
            test_env = {k: v for k, v in os.environ.items() if k.upper() in setup["system"]}
            for rel in set(setup["dirs"].values()):
                (data / rel).mkdir(parents=True, exist_ok=True)
            override = {k: str(data / rel) for k, rel in (setup["dirs"] | setup["files"]).items()}
            override.update(setup["flags"])
            test_env.update(override)
            basetemp = pathlib.Path(test_env["TEMP"]) / "pytest"
        args = [a.replace("REPORT", str(report)) if a == "REPORT" or a.startswith("--test-reporter-destination=")
                else str(basetemp) if a == "PYTEST_TEMP" else a for a in p["args"]]
        if p["runner"] == "node":
            command = ["node", *args]
        else:
            python = next((str(repo / v / "bin/python") for v in (".venv", "venv")
                           if (repo / v / "bin/python").is_file()), sys.executable)
            if setup:
                if setup.get("faustus_project") and python != sys.executable:
                    test_env["FAUSTUS_PROJECT_PYTHON"] = override["FAUSTUS_PROJECT_PYTHON"] = python
                version = ".".join(map(str, sys.version_info[:2]))
                args = ["-c", setup["pytest_bootstrap"], site.getusersitepackages(), version, *args[2:]]
            command = [python, *args]
        try:
            r = run_hidden(command, cwd=work, env=test_env, capture_output=True, timeout=p["timeout"])
        except subprocess.TimeoutExpired:
            print(json.dumps({"timed_out": True}))
        else:
            print(json.dumps({"exit": r.returncode, "report": report.read_text(encoding="utf-8") if report.exists() else "",
                              "paths": {"checkout": str(work), "pytest-temp": str(basetemp),
                                        "hub-data": str(data / "hub" if setup else data), "test-data": str(data)},
                              "environment": override,
                              "output": (r.stdout + r.stderr).decode("utf-8", "replace")[-3500:]}))
    finally:
        run_hidden(["git", "-C", str(repo), "worktree", "remove", "--force", str(work)],
                   check=True, capture_output=True, env=env, timeout=60)
"""


def suite(hub, repo, work, files, report, lane, *, remote, base, ref, empty_ok=False, timeout=TIMEOUT, isolated=False):
    if not files:
        return {"counts": {"passed": 0, "failed": 0, "skipped": 0}, "failures": {}}
    runner = test_runner(files[0].split("::", 1)[0])
    node_file = files[0] if runner == "node" else None
    if isolated:
        directories, file_paths = isolated_paths(repo, work, runner)
        # A test workspace without its own venv needs pytest in its child
        # interpreter even when the host user site is hidden by the profile.
        faustus_project = runner == "pytest" and repo.name.casefold() == "faustus"
    override = {}
    if remote:
        delta = diff_bytes(repo, base, ref) if base != ref else b""
        args = node_arguments(node_file, "REPORT") if node_file else arguments(files, "REPORT", lane, "PYTEST_TEMP")
        payload = {"repo": remote, "base": base, "patch": base64.b64encode(delta).decode("ascii"),
                   "args": args, "timeout": timeout, "runner": runner, "excluded": EXCLUDED_ENV}
        if isolated:
            payload["isolation"] = {"system": sorted(SYSTEM_ENV), "dirs": directories,
                                    "files": file_paths, "flags": ISOLATED_FLAGS,
                                    "faustus_project": faustus_project,
                                    "pytest_bootstrap": PYTEST_WITH_USER_SITE}
        script = Path(_process.__file__).read_text(encoding="utf-8") + "\n" + REMOTE_RUNNER
        result = json.loads(hub.placement._ssh("python3 -c " + shlex.quote(script),
                                                input=json.dumps(payload), timeout=timeout + 130))
        if result.get("timed_out"):
            raise subprocess.TimeoutExpired(f"remote {runner}", timeout)
        paths, override = result["paths"], result["environment"]
        exit_code, raw, output = result["exit"], result["report"], result["output"]
    else:
        with tempfile.TemporaryDirectory(prefix="hoard-tests-") as folder:
            basetemp = Path(folder) / "pytest"
            paths = {"checkout": work, "pytest-temp": basetemp}
            options = {}
            if isolated:
                data = Path(folder) / "data"
                options["env"], override = isolated_env(data, directories, file_paths)
                if faustus_project and (python := app_python(repo)):
                    options["env"]["FAUSTUS_PROJECT_PYTHON"] = override["FAUSTUS_PROJECT_PYTHON"] = str(python)
                basetemp = Path(options["env"]["TEMP"]) / "pytest"
                paths["pytest-temp"] = basetemp
                paths.update({"hub-data": data / "hub", "test-data": data})
            else:
                paths["hub-data"] = report.with_suffix(".data")
            runner_report = Path(folder) / "report.xml" if isolated else report
            completed = local_tests(repo, work, files, runner_report, lane, basetemp, timeout=timeout, **options)
            raw = runner_report.read_bytes() if runner_report.exists() else b""
        exit_code = completed.returncode
        output = completed.stdout.decode("utf-8", "replace")
    if isolated and raw:
        write_bytes_atomic(report, raw.encode("utf-8") if isinstance(raw, str) else raw)
    result = report_result(exit_code, raw, output, paths=paths, empty_ok=empty_ok, node_file=node_file)
    if isolated:
        result["execution"] = {"runner": runner, "commit": ref, "cwd": str(paths["checkout"]),
                               "environment": override, "files": files}
    return result


def compare(base, candidate):
    known, new = {}, {}
    for key, info in candidate["failures"].items():
        bucket = known if base["failures"].get(key, {}).get("signature") == info["signature"] else new
        bucket[key] = info
    result = {"main": base, "candidate": candidate, "known": known, "new": new}
    if "roots" in base and "roots" in candidate:
        result["roots"] = {root: compare(row, candidate["roots"][root])
                           for root, row in base["roots"].items()}
        for root, row in base["roots"].items():
            ran = lambda data: data["counts"]["passed"] + data["counts"]["failed"]
            if ran(row) and not ran(candidate["roots"].get(root, {"counts": {"passed": 0, "failed": 0}})):
                # A root that ran contract tests on main and collected none in the candidate lost its contract.
                new[f"{root}::<no tests ran>"] = {"signature": "root-lost", "file": root,
                                                  "message": f"{ran(row)} contract tests ran on main and none in the candidate"}
    return result
