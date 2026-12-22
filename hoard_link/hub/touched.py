"""When something was last done with a thing, apart from when its app last wrote it down.

An app that reads its papers again, moves its data to a new form or looks at a price every hour dates everything it touches
with that moment, and what somebody filed in June would stand on the desk as of today. ``touched`` (column of ``things`` and
field of ``/api/things`` when it is not ``updated``) keeps the day it had when the change is one of these:

* nothing of what is shown of it is other than before: the same title, summary, project and contents;
* it was written at the same time as several old things of its app;
* nobody was at the computer and no agent or conversion says it did it.

A new thing, and one put in within the hour, is of the moment it came. An app that knows better sends ``touched`` with the
thing, and that is taken."""

from __future__ import annotations

import bisect
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional

from .. import fam_materials as fm

CROWD = 5                       # as many old things of an app written
CROWD_S = 20.0                  # within this are the app's own work
NEW_S = 3600.0                  # what is put in keeps being put in for a while: its text is read, its data are completed
HERE_S = 20 * 60.0              # signs of somebody closer than this are one visit
NEAR_S = 180.0                  # an agent's note and the change it speaks of


def seconds(value: Any) -> float:
    text = fm.iso(value) if value else None
    if not text:
        return 0.0
    when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()


def automatic(revision: Any) -> bool:
    """A revision made out of the date (:mod:`fam_materials`), which says nothing of the contents."""
    return str(revision or "").startswith("r-")


def alike(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """Nothing of what is shown of a thing is other than before."""
    if any(str(a.get(k) or "") != str(b.get(k) or "") for k in ("title", "summary", "project_title")):
        return False
    return str(a.get("revision") or "") == str(b.get("revision") or "") or automatic(a.get("revision")) and automatic(b.get("revision"))


def crowd(times: Iterable[float]) -> Callable[[float], bool]:
    """Whether a moment is one in which many were written at once."""
    line = sorted(t for t in times if t)
    return lambda t: bisect.bisect_right(line, t + CROWD_S) - bisect.bisect_left(line, t - CROWD_S) >= CROWD


def old_when_written(row: Mapping[str, Any]) -> float:
    """The moment an old thing was written again; 0 for a new one."""
    at, born = seconds(row.get("updated")), seconds(row.get("created"))
    return at if born and at - born >= NEW_S else 0.0


def last_told(history: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """From the states a thing has had (``uri, ts, title, summary``, by thing and oldest first): when it last came to say
    something else, or '' when it has always said the same."""
    out: dict[str, str] = {}
    last: dict[str, tuple[str, str]] = {}
    for r in history:
        says = (str(r["title"] or ""), str(r["summary"] or ""))
        if r["uri"] not in last:
            out[r["uri"]] = ""
        elif last[r["uri"]] != says:
            out[r["uri"]] = fm.iso(r["ts"]) or ""
        last[r["uri"]] = says
    return out


def when(row: Mapping[str, Any], before: Optional[Mapping[str, Any]], many: Callable[[float], bool], somebody: Callable[[str, float], bool]) -> str:
    """The moment of the last thing done with ``row``. ``before``: the same thing as it was kept."""
    at = old_when_written(row)
    if not at:
        return str(row.get("updated") or row.get("created") or "")
    kept = str((before or {}).get("touched") or (before or {}).get("updated") or row.get("created") or "")
    if before is not None and alike(before, row) or many(at) or not somebody(str(row["uri"]), at):
        return min(kept, str(row["updated"]))
    return str(row["updated"])


__all__ = ["CROWD", "HERE_S", "NEAR_S", "alike", "automatic", "crowd", "last_told", "old_when_written", "seconds", "when"]
