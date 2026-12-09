"""Back off from model servers that reject the Hub's credentials.

The Hub's Link checks, on every model resolution, that an OpenAI-compatible server Faustus lists still serves its
model (``GET <server>/v1/models``). A server on the local network that answers ``401``/``403`` was asked again on
every resolution, several times a minute, forever, and each refusal was a log line.

:class:`AuthBackoffTransport` wraps the Link's shared HTTP transport. After a ``401``/``403`` on a model catalogue
(a ``GET`` whose path ends in ``/v1/models``) it stops asking that URL for an exponentially growing pause
(``BASE_S`` doubling up to ``MAX_S``) and answers the refusal itself meanwhile, so the Link reaches the same verdict
without touching the network. Any other answer from the server ends the pause. Each episode is logged once as
"credentials rejected" and is listed in the Link status (``credentials_rejected``).
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Optional

import httpx

log = logging.getLogger("hoard_hub.link")

BASE_S = 30.0
MAX_S = 600.0
REJECTED = (401, 403)
MAX_TRACKED = 64


def watched(request: httpx.Request) -> bool:
    """The requests this back-off covers: model catalogue reads."""
    return request.method == "GET" and request.url.path.rstrip("/").endswith("/v1/models")


def _key(request: httpx.Request) -> str:
    url = request.url
    return f"{url.scheme}://{url.host}:{url.port or ''}{url.path}"


class AuthBackoffTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport, *, base_s: float = BASE_S, max_s: float = MAX_S,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time):
        self._inner = inner
        self.base_s, self.max_s = float(base_s), float(max_s)
        self._clock, self._wall = clock, wall
        self._lock = threading.Lock()
        self._rejected: dict[str, dict[str, Any]] = {}
        self.suppressed = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if not watched(request):
            return await self._inner.handle_async_request(request)
        key = _key(request)
        with self._lock:
            entry = self._rejected.get(key)
            if entry is not None and self._clock() < entry["until"]:
                self.suppressed += 1
                entry["suppressed"] += 1
                status = entry["status"]
                return httpx.Response(status, json={"error": "credentials rejected; the Hub is backing off",
                                                    "retry_in_s": round(entry["until"] - self._clock(), 1)},
                                      request=request)
        response = await self._inner.handle_async_request(request)
        self._observe(key, response.status_code)
        return response

    def _observe(self, key: str, status: int) -> None:
        with self._lock:
            entry = self._rejected.get(key)
            if status in REJECTED:
                failures = (entry["failures"] if entry else 0) + 1
                pause = min(self.max_s, self.base_s * (2 ** (failures - 1)))
                if entry is None:
                    if len(self._rejected) >= MAX_TRACKED:
                        self._rejected.pop(next(iter(self._rejected)))
                    entry = self._rejected[key] = {"url": key, "first_at": self._wall(), "suppressed": 0}
                    log.warning("credentials rejected by %s (HTTP %s): asking again in %.0f s, backing off up to %.0f s",
                                key, status, pause, self.max_s)
                entry.update(status=status, failures=failures, last_at=self._wall(), until=self._clock() + pause,
                             pause_s=pause)
            elif entry is not None:
                self._rejected.pop(key, None)
                log.info("%s answers again (HTTP %s) after %d rejected attempts", key, status, entry["failures"])

    def rejected(self) -> list[dict[str, Any]]:
        """The URLs refusing the Hub's credentials now: ``[{url, status, failures, first_at, last_at, retry_in_s,
        suppressed}]``."""
        now = self._clock()
        with self._lock:
            return [{"url": e["url"], "status": e["status"], "failures": e["failures"], "first_at": e["first_at"],
                     "last_at": e["last_at"], "retry_in_s": max(0.0, round(e["until"] - now, 1)),
                     "suppressed": e["suppressed"], "state": "credentials_rejected"}
                    for e in self._rejected.values()]

    async def aclose(self) -> None:
        await self._inner.aclose()


def find(client: Optional[httpx.AsyncClient]) -> Optional[AuthBackoffTransport]:
    transport = getattr(client, "_transport", None)
    return transport if isinstance(transport, AuthBackoffTransport) else None


__all__ = ["AuthBackoffTransport", "BASE_S", "MAX_S", "find", "watched"]