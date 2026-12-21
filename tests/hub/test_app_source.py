"""A patch becomes a branch without touching what the person has on disk, and goes away again."""
import io
import subprocess
import tarfile
from types import SimpleNamespace

import pytest

from hoard_link.hub.app_source import AppSourceFacet
from hoard_link.hub.facets import Request
from hoard_link.hub.server import MAX_BODY

from ._hub_fakes import http, make_hub, serve


def git(repo, *args, data=None):
    return subprocess.run(["git", "-C", str(repo), *args], input=data, check=True, capture_output=True).stdout.decode().strip()


@pytest.fixture
def app(tmp_path):
    repo = tmp_path / "app"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Somebody")
    git(repo, "config", "user.email", "somebody@example.org")
    (repo / "page.txt").write_text("one\ntwo\nthree\n", newline="\n")
    git(repo, "add", "page.txt")
    git(repo, "commit", "-qm", "Start")
    row = SimpleNamespace(id="demo", folder=str(repo))
    return repo, AppSourceFacet(SimpleNamespace(get=lambda ident: row if ident == "demo" else None))


def patch_for(repo, text):
    (repo / "page.txt").write_text(text, newline="\n")
    diff = subprocess.run(["git", "-C", str(repo), "diff"], check=True, capture_output=True).stdout.decode()
    git(repo, "checkout", "-q", "page.txt")
    return diff


def test_branch_leaves_the_work_folder_alone_and_can_be_undone(app):
    repo, facet = app
    patch = patch_for(repo, "one\nTWO\nthree\n")
    (repo / "page.txt").write_text("half written", newline="\n")
    git(repo, "add", "page.txt")
    before = git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD")
    made = facet.branch("demo", {"branch": "test-users/two", "patch": patch, "message": "Shout two"})
    assert made["ok"], made
    assert git(repo, "show", f"{made['commit']}:page.txt") == "one\nTWO\nthree"
    assert (repo / "page.txt").read_text() == "half written"
    assert (git(repo, "status", "--porcelain"), git(repo, "rev-parse", "HEAD")) == before
    assert facet.branch("demo", {"branch": "test-users/two", "patch": patch, "message": "Again"})["status"] == 409
    assert facet.remove("demo", made["undo"]["arguments"])["removed"]
    assert "test-users/two" not in git(repo, "branch", "--list")


def test_a_patch_for_an_older_version_goes_on_that_version(app):
    repo, facet = app
    base = git(repo, "rev-parse", "HEAD")
    patch = patch_for(repo, "one\nTWO\nthree\n")
    (repo / "page.txt").write_text("rewritten\n", newline="\n")
    git(repo, "commit", "-qam", "Rewrite")
    asked = {"branch": "test-users/old", "patch": patch, "message": "Shout two"}
    assert facet.branch("demo", asked)["status"] == 409
    made = facet.branch("demo", {**asked, "base": base})
    assert made["ok"] and made["on"] == base and not made["current"]


def test_a_branch_somebody_worked_on_stays(app):
    repo, facet = app
    made = facet.branch("demo", {"branch": "test-users/two", "patch": patch_for(repo, "one\nTWO\nthree\n"), "message": "Shout two"})
    git(repo, "update-ref", "refs/heads/test-users/two", git(repo, "rev-parse", "HEAD"))
    assert facet.remove("demo", made["undo"]["arguments"])["status"] == 409


def ask(facet, path, *, agent=True):
    return facet.get(Request("GET", path, {}, {}, lambda: None, lambda: agent))


def test_archive_is_the_last_commit(app):
    repo, facet = app
    (repo / "page.txt").write_text("not committed")
    reply = ask(facet, "/api/app-source/demo")
    with tarfile.open(fileobj=io.BytesIO(reply.body)) as tar:
        assert tar.extractfile("page.txt").read() == b"one\ntwo\nthree\n"
    assert reply.headers["X-App-Commit"] == git(repo, "rev-parse", "HEAD")
    assert ask(facet, "/api/app-source/nobody")["status"] == 404
    assert ask(facet, "/api/app-source/demo", agent=False)["status"] == 403


def test_a_patch_with_the_compiled_page_in_it_gets_through(tmp_path):
    hub = make_hub(tmp_path, extra_apps=["demo"])
    repo = tmp_path / "apps" / "Demo's Hoard"
    (repo / "page.txt").write_text("one\n", newline="\n")
    for args in (["init", "-q", "-b", "main"], ["config", "user.name", "Somebody"], ["config", "user.email", "somebody@example.org"],
                 ["add", "page.txt"], ["commit", "-qm", "Start"]):
        git(repo, *args)
    asked = {"branch": "test-users/big", "patch": patch_for(repo, "x" * (MAX_BODY + 100) + "\n"), "message": "Bring the page along"}
    server = serve(hub)
    url = hub.config.url.rstrip("/") + "/api/app-source/demo/branch"
    try:
        status, made = http(url, asked, headers={"Authorization": f"Bearer {hub.token}"})
        assert status == 200 and made["ok"], made
        assert made["files"] == ["page.txt"] and "test-users/big" in git(repo, "branch", "--list")
    finally:
        server.shutdown()
        hub.close()
