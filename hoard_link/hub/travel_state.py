"""Who holds the family's data: this PC or a Spark. One record on each side, and never two holders.

``<hub data>/travel/state.json`` on the PC and ``~/hoard-travel/state.json`` on the Spark say, for the Hub and for each app,
where its current data is (``pc`` or ``node``) and the number of the handover that put it there (``epoch``). A handover is
decided by one write of the side that holds the data at that moment:

* **Out.** The PC holds. It copies, both sides check the copy, and then the PC writes ``node`` in its own record. Before
  that write everything is still the PC's; after it, the Spark's.
* **Back.** The Spark holds. It stops, the PC copies and checks, and then the Spark writes ``pc`` in its record, with the
  number and the pass of this return. Only after that does the PC write its own.

A cut in between leaves one holder. The side that starts again reads its record and, when in doubt, asks the other.

Standard library only (the Spark runs this file too).
"""

from __future__ import annotations

import os
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Optional

if __package__:
    from .travel_carry import read_json, write_json
else:
    from travel_carry import read_json, write_json

HOME_ENV = "HOARD_TRAVEL_HOME"        # set in the services of the Spark: this process runs on the travelling side
FOLDER = "travel"                     # inside the Hub's data on the PC; never leaves it
HUB = "hub"
#: The request being answered came through the phone's door (``travel_front.py`` says so in this header, and takes it out of what
#: the phone sends): whoever asks is not in front of this machine, so nothing opens on its screen.
DOOR_HEADER = "X-Hoard-Door"
FROM_DOOR: ContextVar[bool] = ContextVar("hoard_from_door", default=False)
#: The Spark waits this long without news of the PC during a return, and then carries on by itself.
LEASE_S = 600.0


def node_home() -> Optional[Path]:
    """The travel folder of the Spark this process runs on; None on the PC."""
    raw = os.environ.get(HOME_ENV, "").strip()
    return Path(raw).expanduser() if raw else None


class Record:
    """The record of one side."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    @classmethod
    def of_pc(cls, data_dir: str | Path) -> "Record":
        return cls(Path(data_dir) / FOLDER / "state.json")

    @classmethod
    def of_node(cls, home: str | Path) -> "Record":
        return cls(Path(home) / "state.json")

    def read(self) -> dict[str, Any]:
        saved = read_json(self.path)
        data = saved if isinstance(saved, dict) else {}
        data.setdefault("v", 1)
        data.setdefault("epoch", 0)
        data.setdefault(HUB, "pc")
        if not isinstance(data.get("apps"), dict):
            data["apps"] = {}
        return data

    def write(self, data: dict[str, Any]) -> dict[str, Any]:
        write_json(self.path, data)
        return data

    def change(self, **values: Any) -> dict[str, Any]:
        return self.write({**self.read(), **values})

    # -- questions
    def away(self) -> bool:
        """The Hub's data is on the Spark: on the PC, no Hub may open its copy."""
        return self.read()[HUB] == "node"

    def where(self, app_id: str) -> str:
        data = self.read()
        return data[HUB] if app_id == HUB else data["apps"].get(app_id, "pc")

    def hand_over(self, to: str, apps: list[str], *, hub: bool, **values: Any) -> dict[str, Any]:
        """The one write that moves the holder. ``apps`` (and the Hub) are ``to``'s from here on."""
        data = self.read()
        return self.write({**data, **values, "epoch": int(data["epoch"]) + 1, "since": time.time(),
                           HUB: to if hub else data[HUB], "apps": {**data["apps"], **{app: to for app in apps}}})


def away(data_dir: str | Path) -> Optional[dict[str, Any]]:
    """What the Hub of the PC asks before it opens anything: the record while the Hub is away, else None."""
    if node_home() is not None:
        return None
    data = Record.of_pc(data_dir).read()
    return data if data[HUB] == "node" else None
