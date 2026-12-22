"""The Hub's screens refresh when something happens, and everybody shares one look at who listens."""

import os
import re
import socket
import sys
from pathlib import Path

import pytest

from hoard_link.hub import procs

UI = Path(procs.__file__).parent / "ui"


def test_one_look_serves_everybody_until_something_starts_or_stops(monkeypatch):
    looks = []
    monkeypatch.setattr(procs, "_look_at_listeners", lambda: looks.append(1) or {5200: 7})
    procs.forget_listeners()
    first = procs.listening_pids()
    first.clear()                                              # each caller owns its copy
    assert procs.listening_pids() == {5200: 7} and len(looks) == 1
    procs.forget_listeners()
    assert procs.listening_pids() == {5200: 7} and len(looks) == 2
    procs.forget_listeners()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_linux_names_the_owner_of_a_listener():
    with socket.socket() as mine:
        mine.bind(("127.0.0.1", 0))
        mine.listen()
        port = mine.getsockname()[1]
        assert procs._linux_listeners()[port] == os.getpid()
    assert port not in procs._linux_listeners()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_listener_missed_while_its_process_was_starting_is_found_the_next_time(monkeypatch):
    read, mine = os.readlink, f"/proc/{os.getpid()}/fd/"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port, own = sock.getsockname()[1], mine + str(sock.fileno())

        def shut(path, *args, hide=(lambda p: p != own)):
            if str(path).startswith(mine) and hide(str(path)):
                raise FileNotFoundError(path)                    # closed since the list was made
            return read(path, *args)
        monkeypatch.setattr(os, "readlink", shut)
        assert procs._linux_listeners()[port] == os.getpid()          # the ones after it still count
        procs._owners.clear()
        monkeypatch.setattr(os, "readlink", lambda path, *args: shut(path, *args, hide=lambda p: True))
        assert port not in procs._linux_listeners()
        monkeypatch.setattr(os, "readlink", read)
        assert procs._linux_listeners()[port] == os.getpid()


def test_the_older_screens_never_keep_their_own_clock():
    for name in ("app.js", "family.js", "facets.js", "drafts.js", "notify.js", "work.js", "agora.js", "purchases.js",
                 "agora_review.js", "agora_debate.js", "production_decisions.js"):
        assert not re.search(r"\bsetInterval\(", (UI / name).read_text(encoding="utf-8")), name
    assert "'pulse.js', 'discovery.js'" in (UI / "shell.js").read_text(encoding="utf-8")
