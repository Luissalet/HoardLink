from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from typing import Callable, Optional

import httpx
import pytest

from hoard_link.config import LinkConfig
from hoard_link.link import Link


#: ``HOARD_TESTS_STRICT=1``: a test that did not run for lack of something on this machine fails the session. What
#: belongs to another system (Windows declarations on Linux, POSIX permissions on Windows) is not lacking.
STRICT = os.environ.get("HOARD_TESTS_STRICT") == "1"
OTHER_SYSTEM = ("windows", "win32", "posix", "symlink", "privileges", "opt-in", "shell fakes", "shell-script")


def pytest_configure(config: pytest.Config) -> None:
    """The browser tests ask for the installed Chrome. Where there is none they run on Playwright's own Chromium:
    before this they were skipped one by one, and a green run did not say that the pages had not been looked at."""
    try:
        from playwright.sync_api import BrowserType, Error
    except ImportError:
        return
    launch = BrowserType.launch
    if getattr(launch, "either_browser", False):
        return

    def either(self, **options):
        try:
            return launch(self, **options)
        except Error as exc:
            if options.get("channel") != "chrome" or "not found" not in str(exc):
                raise
            return launch(self, **{key: value for key, value in options.items() if key != "channel"})

    either.either_browser = True
    BrowserType.launch = either


def lacking(reports) -> dict[str, int]:
    """Why tests were skipped, counted, without the reasons of :data:`OTHER_SYSTEM`."""
    out: dict[str, int] = {}
    for report in reports:
        reason = str(report.longrepr[2] if isinstance(report.longrepr, tuple) else report.longrepr or "")
        reason = reason.removeprefix("Skipped: ").strip()
        if not any(word in reason.lower() for word in OTHER_SYSTEM):
            out[reason] = out.get(reason, 0) + 1
    return out


def pytest_terminal_summary(terminalreporter) -> None:
    missing = lacking(terminalreporter.stats.get("skipped", []))
    if missing:
        terminalreporter.section(f"{sum(missing.values())} tests did not run on this machine", red=STRICT, yellow=not STRICT)
        for reason, count in sorted(missing.items(), key=lambda row: -row[1]):
            terminalreporter.line(f"{count:4}  {reason[:200]}")


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if STRICT and reporter is not None and exitstatus == 0 and lacking(reporter.stats.get("skipped", [])):
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


ISOLATED_HUB_PORT = 1
_HUB_TESTS = Path(__file__).parent / "hub"
_HUB_PACKAGE = pytest.StashKey[pytest.Package]()


@pytest.hookimpl(tryfirst=True)
def pytest_collect_directory(path: Path, parent: pytest.Collector) -> pytest.Package | None:
    """Keep Hub fixtures visible when explicit test files interleave the two packages."""
    if path != _HUB_TESTS:
        return None
    # Collecting an explicit file in tests/ can recreate the tests/hub package node.
    # Pytest binds its conftest fixtures to the first node, so reuse it on later scans.
    if _HUB_PACKAGE not in parent.stash:
        parent.stash[_HUB_PACKAGE] = pytest.Package.from_parent(parent, path=path)
    return parent.stash[_HUB_PACKAGE]


class FakeClock:
    """A controllable clock + no-delay sleep for wait_idle() tests."""

    def __init__(self, start: float = 0.0):
        self.t = start
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds
        await asyncio.sleep(0)  # yield control, but don't actually wait


def make_client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    transport = httpx.MockTransport(handler)
    return httpx.AsyncClient(transport=transport)


def make_link(
    handler: Callable[[httpx.Request], httpx.Response],
    config: Optional[LinkConfig] = None,
    fake_clock: Optional[FakeClock] = None,
) -> Link:
    client = make_client(handler)
    link = Link(config or LinkConfig.load(None, env={}, app="test"), client=client)
    if fake_clock is not None:
        link._now = fake_clock.now
        link._sleep = fake_clock.sleep
    return link


def json_response(status_code: int, data) -> httpx.Response:
    return httpx.Response(status_code, json=data)


def llama_health(port: Optional[int] = 8081, *, router: Optional["Router"] = None) -> httpx.Response:
    """200 ``/health`` body used by fake llama-server routes.

    When ``router`` is given, register ``GET {port}/health`` and return the response.
    """
    response = httpx.Response(200, json={"status": "ok"})
    if router is not None:
        router.get(port, "/health", response)
    return response


def refused(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


class Router:
    """A tiny (method, port, path) -> response dispatcher for MockTransport.

    Anything not explicitly registered raises ConnectError, i.e. "nothing
    is listening on that port" — the common case when probing ten llama.cpp
    ports for the one that answers.
    """

    def __init__(self):
        self.routes: dict[tuple[str, Optional[int], str], object] = {}

    def add(self, method: str, port: Optional[int], path: str, response) -> "Router":
        self.routes[(method.upper(), port, path)] = response
        return self

    def get(self, port: Optional[int], path: str, response) -> "Router":
        return self.add("GET", port, path, response)

    def post(self, port: Optional[int], path: str, response) -> "Router":
        return self.add("POST", port, path, response)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        key = (request.method.upper(), request.url.port, request.url.path)
        entry = self.routes.get(key)
        if entry is None:
            raise httpx.ConnectError("connection refused", request=request)
        if callable(entry):
            return entry(request)
        return entry


@pytest.fixture(autouse=True, scope="session")
def _no_real_toasts():
    """Never pop a real Windows notification from the suite: a test hub's toast reached the person, and its click
    opened a test port that no longer existed. Set for the whole session (not per test) so a toast sent from a
    background thread after a test's teardown is still a dry run. Tests that check the PowerShell call inject their
    own runner."""
    old = os.environ.get("HOARD_NOTIFY_DRY_RUN")
    os.environ["HOARD_NOTIFY_DRY_RUN"] = "1"
    yield
    if old is None:
        os.environ.pop("HOARD_NOTIFY_DRY_RUN", None)
    else:
        os.environ["HOARD_NOTIFY_DRY_RUN"] = old


@pytest.fixture(autouse=True, scope="session")
def _no_real_windows():
    """A test that forgets its stand-in opens nothing on the desktop of whoever runs the suite: neither a window of the Hub, nor
    a folder, nor a browser tab. Where Electron is installed, that window stayed there after the test. A test with its own
    ``subprocess.Popen`` still sees the command that would open it."""
    import webbrowser

    from hoard_link.hub import desktop
    real, launch = subprocess.Popen, desktop.popen_hidden

    def nothing(*_args, **_options):
        raise OSError("a test does not open windows")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(desktop, "popen_hidden", lambda *args, **options: (nothing if subprocess.Popen is real else launch)(*args, **options))
        patch.setattr(desktop, "open_browser_tab", lambda _url: False)
        patch.setattr(webbrowser, "open", lambda *_args, **_options: False)
        if hasattr(os, "startfile"):
            patch.setattr(os, "startfile", nothing)
        yield


@pytest.fixture(autouse=True)
def _no_real_hub(monkeypatch):
    """Tests that need a live Hub supply their own loopback URL."""
    monkeypatch.setenv("HOARD_HUB_AUTOSTART", "0")
    monkeypatch.setenv("HOARD_HUB_URL", f"http://127.0.0.1:{ISOLATED_HUB_PORT}")
    # The placement lookup (where Faustus lives when the Hub moved it to a Spark) must not read the real Hub either.
    from hoard_link import where
    where.forget()
    monkeypatch.setattr(where, "fetch", lambda *args, **kwargs: {})


@pytest.fixture(autouse=True)
def _private_hoard_home(tmp_path, monkeypatch):
    """hoard_link.launch keeps family-wide files in ~/.hoard: never the real one in tests."""
    monkeypatch.setenv("HOARD_HOME", str(tmp_path / "hoard-home"))
    monkeypatch.delenv("COMFYUI_DIR", raising=False)


@pytest.fixture(autouse=True)
def _fresh_registry_memory(monkeypatch):
    """hoard_link.link remembers the last Faustus registry per process: never across tests."""
    import hoard_link.link as link_mod

    monkeypatch.setattr(link_mod, "_last_registry", None)
