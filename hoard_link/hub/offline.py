"""The Hub on a phone without a connection: what its page shows from what was kept, and what may leave when it is back.

How it is done is the family's (``hoard_link/fam_offline.py``, ``docs/commons/offline.md``). Here is only which addresses of
the Hub take part. On this computer the page does not install the worker: there is always a Hub to ask.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import time
from typing import Any, Iterable

from .. import fam_offline

UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")
#: What the page says of itself; the worker that keeps those same files gives them at once, without asking for each one.
BUILD_HEADER = "X-Hoard-Build"
_built: tuple[float, str] = (0.0, "")


def build() -> str:
    """What names the files of the page as they are on the disk now: another one as soon as any of them changes."""
    global _built
    at, name = _built
    if not name or time.monotonic() - at > 3.0:
        mark = hashlib.sha1()      # noqa: S324 - tells two builds apart, nothing else
        for folder in (UI_DIR, os.path.join(os.path.dirname(os.path.dirname(UI_DIR)), "ui")):
            for base, folders, names in os.walk(folder):
                folders[:] = sorted(d for d in folders if not d.startswith((".", "__")))
                for file in sorted(names):
                    with contextlib.suppress(OSError):
                        info = os.stat(os.path.join(base, file))
                        mark.update(f"{os.path.relpath(os.path.join(base, file), folder)}|{info.st_size}|{info.st_mtime_ns}\n".encode())
        name = mark.hexdigest()[:12]
        _built = (time.monotonic(), name)
    return name

#: What Home, the Inbox and the screens a phone opens read (whole paths, without the query).
READS = (
    r"/api/(apps|modes|talk|tray|proposals|night|summary|today|things|waiting|matters|places|agenda|calendar|world|screens|deshacer|undo|travel)",
    r"/api/waiting/count",
    r"/api/(facets|autostart|spheres)",                    # without them the older screens, and the apps in them, stay empty
    r"/api/desk(/(timeline|at|versions))?",
    r"/api/things/(one|preview|thumb)",
    r"/api/proposals/(count|[^/]+/[^/]+)",
    r"/api/night/(plan|queue|deliveries/[^/]+(/preview(\.png)?)?)",
    r"/api/summary/(last|hours)",
    r"/api/today/(home|agenda|return)",
    r"/api/agenda/(plan|settings|event|calendars)",
    r"/api/(places/recent|matters/(one|of)|comeback|materials/(stale|lineage|routes))",
    r"/api/capture(/(one|count|habits|file/[^/]+))?",
    r"/api/family/gestures/info",
    r"/api/(app-restore|backends|coordination/config|events|flows|hub-lifecycle|jobs|lane|lease|notify|placement|rules|services|search/scopes|refs/recent)",
    r"/api/agora/(draft_passes|inbox|pending_decisions|spaces)",
    r"/api/apps/[^/]+/icon",
    r"/api/(changes(/groups)?|desk/ideas|comeback)",
    r"/api/(chats|mail)/(messages|sources|attention|config|interests|status|unclaimed|message(/[^/]+)?)",
    r"/api/(proposals|copilot/launcher)\.js",
)
#: What can be repeated or undone: deciding, noting, putting aside, leaving something at the door.
SENDS = (
    r"/api/proposals/[^/]+/[^/]+/(decide|undo)",
    r"/api/night/(deliveries|suggestion)/[^/]+/decide",
    r"/api/night/queue(/[^/]+/remove)?",
    r"/api/summary/act",
    r"/api/waiting/act",
    r"/api/tray(/.*)?",
    r"/api/desk/(place|project|order|hide|title|undo)",
    r"/api/capture(/.*)?",
    r"/api/talk/later",
    r"/api/agenda/(add|change|undo|place|lasts|apart)",
    r"/api/(places|matters/edit|comeback/(settle|close))",
)
#: The door of ``capture``: it answers by itself while there is a Hub, and what arrives without one waits here.
SHARE = {"at": "/capture/share", "to": "/api/capture/add?source=share", "then": "/capture?saved=1"}
SHELL = ("/", "/capture")
ICONS = (
    {"src": "/ui/hub-icon-128.png", "sizes": "128x128", "type": "image/png", "purpose": "any"},
    {"src": "/ui/hub-icon.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
    {"src": "/ui/hub-icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"},
)


def serve(path: str, *, capture: bool = True, scripts: Iterable[str] = ()) -> Any:
    """``(body, content type, headers)`` of the worker or of the manifest, or None. ``capture``: whether this Hub takes in
    what the phone shares. ``scripts``: the ones of the facets, which the page asks for by itself and are kept with it."""
    share = SHARE if capture else None
    if path == fam_offline.WORKER_PATH:
        text = fam_offline.worker(name="the Hub", prefix="hub", mark=build(), reads=READS, sends=SENDS, share=share,
                                  shell=(*(SHELL if capture else SHELL[:1]), *(f"/ui/{name}" for name in dict.fromkeys(scripts))))
        return text.encode("utf-8"), "application/javascript; charset=utf-8", {"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"}
    if path == fam_offline.MANIFEST_PATH:
        import json
        text = json.dumps(fam_offline.manifest(name="Hoard Hub", short_name="Hub", icons=ICONS, theme="#1c1a14", background="#1c1a14", share=share), ensure_ascii=False)
        return text.encode("utf-8"), "application/manifest+json; charset=utf-8", {"Cache-Control": "no-cache"}
    return None
