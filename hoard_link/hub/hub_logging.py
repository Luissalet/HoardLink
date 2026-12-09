"""The Hub's own log and the logs it writes for the apps it starts: kept small and quiet.

* The HTTP client libraries log one INFO line per outgoing request (``httpx``, ``httpcore``, ``urllib3``): at the
  Hub's polling rate that was nearly the whole ``hub.log``. They log from WARNING up.
* ``hub.log`` rotates by size (``HUB_LOG_MAX_BYTES`` x ``HUB_LOG_BACKUPS`` files at most). Starting never empties the
  current log: an oversized one is moved aside as ``hub.log.1`` at once, and compacted in the background (the
  per-request INFO lines of the HTTP clients dropped, and only its newest ``COMPACT_KEEP_BYTES`` kept).
* ``<logs>/<app>.log`` (an app's output, written by the process the Hub starts) is rolled the same way just before
  the Hub starts that app again: a running process keeps its file open, so it can only be rolled between runs.
"""

from __future__ import annotations

import logging
import os
import threading
from logging.handlers import RotatingFileHandler
from typing import Iterable, Optional

HUB_LOG_NAME = "hub.log"
HUB_LOG_MAX_BYTES = 10 * 1024 * 1024
HUB_LOG_BACKUPS = 5
APP_LOG_MAX_BYTES = 10 * 1024 * 1024
APP_LOG_BACKUPS = 2
COMPACT_KEEP_BYTES = 20 * 1024 * 1024
FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
QUIET_LOGGERS = ("httpx", "httpcore", "urllib3", "hpack")
#: Lines of an old log that compaction drops: one per outgoing HTTP request, nothing else.
NOISE_MARKERS = (" INFO httpx: ", " INFO httpcore", " DEBUG httpcore", " DEBUG httpx: ")


def quiet_http_clients(names: Iterable[str] = QUIET_LOGGERS) -> None:
    for name in names:
        logging.getLogger(name).setLevel(logging.WARNING)


def roll(path: str, backups: int) -> bool:
    """``path`` -> ``path.1`` (``.1`` -> ``.2``..., the oldest dropped). False when the file is in use or missing."""
    if not os.path.isfile(path):
        return False
    try:
        for i in range(backups - 1, 0, -1):
            older, newer = f"{path}.{i}", f"{path}.{i + 1}"
            if os.path.exists(older):
                os.replace(older, newer)
        os.replace(path, f"{path}.1")
        return True
    except OSError:
        return False


def roll_if_large(path: str, max_bytes: int = APP_LOG_MAX_BYTES, backups: int = APP_LOG_BACKUPS) -> bool:
    """Roll an app's log before it is opened again, when it has grown past ``max_bytes``."""
    try:
        if os.path.getsize(path) < max_bytes:
            return False
    except OSError:
        return False
    return roll(path, backups)


def compact(path: str, keep_bytes: int = COMPACT_KEEP_BYTES, markers: Iterable[str] = NOISE_MARKERS) -> Optional[int]:
    """Rewrite an old log without the noise lines, keeping its newest ``keep_bytes``; the new size, or None when
    it could not be rewritten (the file is left as it was)."""
    markers = tuple(markers)
    tmp = path + ".compact"
    try:
        with open(path, "rb") as src, open(tmp, "wb") as dst:
            for line in src:
                text = line[:200].decode("utf-8", "replace")
                if not any(m in text for m in markers):
                    dst.write(line)
        size = os.path.getsize(tmp)
        if size > keep_bytes:
            with open(tmp, "rb") as src:
                src.seek(size - keep_bytes)
                src.readline()                     # start on a whole line
                tail = src.read()
            with open(tmp, "wb") as dst:
                dst.write(b"[older lines dropped when this log was compacted]\n" + tail)
        os.replace(tmp, path)
        return os.path.getsize(path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return None


def hub_file_handler(logs_dir: str, *, max_bytes: int = HUB_LOG_MAX_BYTES, backups: int = HUB_LOG_BACKUPS,
                     background: bool = True) -> RotatingFileHandler:
    """The rotating handler for ``hub.log``. An oversized log from an older Hub is moved aside first and compacted
    (in a thread unless ``background`` is false)."""
    os.makedirs(logs_dir, exist_ok=True)
    path = os.path.join(logs_dir, HUB_LOG_NAME)
    try:
        oversized = os.path.getsize(path) > max_bytes
    except OSError:
        oversized = False
    if oversized and roll(path, backups):
        target = path + ".1"
        if background:
            threading.Thread(target=compact, args=(target,), name="hoard-hub-log-compact", daemon=True).start()
        else:
            compact(target)
    handler = RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8", delay=True)
    handler.setFormatter(logging.Formatter(FORMAT))
    return handler


def configure(level: int, logs_dir: str, *, to_file: bool) -> Optional[RotatingFileHandler]:
    """The Hub process's logging: to a rotating ``hub.log`` when there is no console, else to stderr."""
    handler = hub_file_handler(logs_dir) if to_file else None
    if handler is not None:
        logging.basicConfig(level=level, handlers=[handler])
    else:
        logging.basicConfig(level=level, format=FORMAT)
    quiet_http_clients()
    return handler


__all__ = ["APP_LOG_BACKUPS", "APP_LOG_MAX_BYTES", "HUB_LOG_BACKUPS", "HUB_LOG_MAX_BYTES", "compact", "configure",
           "hub_file_handler", "quiet_http_clients", "roll", "roll_if_large"]