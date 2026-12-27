"""The Sparks one by one, for Home: which are on, how warm and busy each is, and what it carries (facet ``sparks``).

Three voices, none of them in the way of the page (read behind it, at most every ``TTL_S`` and only while somebody looks):

* Prometheus, which measures them all while it answers;
* the relay's post of each Spark (port ``POST_PORT``, read only, Prometheus' ``docs/RELAY.md``), which needs nobody else to be up: it says
  that its machine is on, and which Spark goes on with Faustus and Hermes when their own is off (:func:`Sparks.relay`, asked by ``placement``);
* SSH, one short question to each, only while Prometheus does not answer.

``GET /api/sparks`` and ``hub_sparks_status``; the snapshot of the page carries the same under ``sparks``. See docs/facets/sparks.md."""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from .facets import Facet, Request

ROUTE = "/api/sparks"
POST_PORT = 5297                 # the relay's post, on every Spark
TTL_S = 10.0                     # how old the picture may be before it is read again
TTL_SSH_S = 30.0                 # and when Prometheus does not answer and each one is asked over SSH
POST_TIMEOUT_S = 2.5
SSH_TIMEOUT_S = 14.0
GONE_S = 120.0                   # an older picture is not shown as if it were now
NOBODY = "-"
MEASURE = ("nvidia-smi --query-gpu=temperature.gpu,utilization.gpu,power.draw --format=csv,noheader,nounits 2>/dev/null | head -1 | sed 's/^/gpu /'; "
           "awk '/^MemTotal/{t=$2} /^MemAvailable/{a=$2} END{print \"mem\", t*1024, a*1024}' /proc/meminfo")


def ask_post(host: str, timeout: float = POST_TIMEOUT_S) -> Optional[dict[str, Any]]:
    """What the relay's post of that machine says, None when it does not answer."""
    try:
        address = f"[{host}]" if ":" in host else host
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://{address}:{POST_PORT}/", timeout=timeout) as r:
            said = json.loads(r.read(200_000))
        return said if isinstance(said, dict) and isinstance(said.get("term"), dict) else None
    except (OSError, ValueError):
        return None


def parse_measure(text: str) -> dict[str, Any]:
    """The answer of ``MEASURE``. A GB10 says «[N/A]» for what it does not know: that figure is left out, not zero."""
    def number(value: str) -> Optional[float]:
        try:
            return float(value.strip())
        except ValueError:
            return None
    out: dict[str, Any] = {}
    for line in (text or "").splitlines():
        kind, _, rest = line.partition(" ")
        if kind == "gpu":
            values = [number(v) for v in rest.split(",")] + [None] * 3
            out.update({k: v for k, v in zip(("temp_c", "gpu", "power_w"), values) if v is not None})
        elif kind == "mem":
            values = [number(v) for v in rest.split()] + [None] * 2
            if values[0] and values[1] is not None:
                out["memory"] = {"used": values[0] - values[1], "total": values[0]}
    return out


class SparksFacet(Facet):
    id = "sparks"

    def __init__(self, hub: Any, *, ask: Callable[..., Optional[dict[str, Any]]] = ask_post):
        super().__init__(hub)
        self._ask = ask
        self._lock = threading.Lock()
        self._reading = False
        self._seen: dict[str, Any] = {"checked": None, "rows": []}
        self._hosts: dict[str, str] = {}

    # ------------------------------------------------------------------ which there are
    def nodes(self) -> list[dict[str, str]]:
        """``[{id, name, ssh}]`` of every Spark this Hub knows, in order; none when it was never set up for them."""
        placement, shop = getattr(self.hub, "placement", None), self._facet("workshop")
        state = placement.state() if placement is not None else {}
        rows = list(shop.shell.sparks()) if shop is not None else []
        if placement is not None:
            rows += [{"id": self.key(n["name"]), "name": n["name"], "ssh": n["ssh"]} for n in placement._placement_nodes(state.get("node")).values()]
        out: dict[str, dict[str, str]] = {}
        for r in rows:
            if r.get("name") and r.get("ssh"):
                out.setdefault(self.key(r["name"]), {"id": self.key(r["name"]), "name": str(r["name"]), "ssh": str(r["ssh"])})
        return [out[k] for k in sorted(out)]

    @staticmethod
    def key(name: Any) -> str:
        return re.sub(r"[^a-z0-9]", "", str(name or "").lower())

    def _facet(self, name: str) -> Any:
        return self.hub.facet(name) if hasattr(self.hub, "facet") else None

    def host(self, node: dict[str, str]) -> str:
        """Its address in the house. OpenSSH knows it: the alias is the one this computer uses for everything else."""
        if node["ssh"] not in self._hosts:
            try:
                p = self.hub.placement._run(["ssh", "-G", node["ssh"]], capture_output=True, timeout=10, stdin=subprocess.DEVNULL)
                found = re.search(r"^hostname (\S+)", (p.stdout or b"").decode("utf-8", "replace"), re.M)
            except Exception:  # noqa: BLE001 - no OpenSSH here: the post is not asked
                found = None
            self._hosts[node["ssh"]] = found[1] if found else ""
        return self._hosts[node["ssh"]]

    # ------------------------------------------------------------------ who goes on with Faustus and Hermes
    def posts(self) -> dict[str, Optional[dict[str, Any]]]:
        nodes = self.nodes()
        if not nodes or getattr(getattr(self.hub, "placement", None), "here", False):
            return {}

        def one(node: dict[str, str]) -> Optional[dict[str, Any]]:
            host = self.host(node)
            return self._ask(host) if host else None
        with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
            return dict(zip((n["id"] for n in nodes), pool.map(one, nodes)))

    def relay(self, posts: Optional[dict[str, Optional[dict[str, Any]]]] = None) -> Optional[dict[str, Any]]:
        """Who is in charge now, by the highest term anybody has: ``{holder, home, since, planned, failed, ready, url, ssh, home_on}``.
        None when no post answers or the relay rests."""
        posts = self.posts() if posts is None else posts
        said = [p for p in posts.values() if p]
        term = max((p["term"] for p in said), key=lambda t: t.get("n") or 0, default=None)
        if not term or term.get("holder") in (None, "", NOBODY):
            return None
        home = next((p.get("me") for p in said if p.get("role") == "home"), None) or next(
            (n["name"] for n in self.nodes() if self.key(n["name"]) == self.key(((self.hub.placement.state().get("node")) or {}).get("name"))), "")
        holder = next((n for n in self.nodes() if n["id"] == self.key(term["holder"])), None)
        door = term.get("door") or {}
        return {"holder": holder["name"] if holder else str(term["holder"]), "ssh": holder["ssh"] if holder else "", "home": str(home), "since": term.get("since"),
                "planned": term.get("why") == "moved", "failed": bool(term.get("failed")), "ready": bool(term.get("ready")),
                "url": str(door.get("url") or "") if door.get("ok") else "", "home_on": bool(posts.get(self.key(home)))}

    # ------------------------------------------------------------------ the picture
    def view(self) -> dict[str, Any]:
        """The last picture, read again behind the caller when it is old: ``{ok, checked, source, sparks: […]}``."""
        nodes = self.nodes()
        if not nodes:
            return {"ok": True, "checked": None, "sparks": []}
        with self._lock:
            seen = self._seen
            if time.time() - float(seen["checked"] or 0) > (TTL_SSH_S if seen.get("source") == "ssh" else TTL_S) and not self._reading:
                self._reading = True
                threading.Thread(target=self._refresh, name="hub-sparks", daemon=True).start()
        old = not seen["checked"] or time.time() - seen["checked"] > GONE_S
        rows = {r["id"]: r for r in ([] if old else seen["rows"])}
        carried = self._carried()
        return {"ok": True, "checked": None if old else seen["checked"], "source": seen.get("source") or "",
                "sparks": [{"id": n["id"], "name": n["name"], "on": None, **rows.get(n["id"], {}), "carries": carried.get(n["id"], [])} for n in nodes]}

    def _carried(self) -> dict[str, list[str]]:
        """Which of the three apps that can live on a Spark is up on each: ``{spark3: ["Prometheus"]}``."""
        from .placement import APPS

        out: dict[str, list[str]] = {}
        for app in APPS:
            there = self.hub.placement.remote_app(app)
            if there and there["state"] in ("running", "starting") and there.get("checked"):
                out.setdefault(self.key(there["where"]), []).append(app.capitalize())
        return out

    def _refresh(self) -> None:
        try:
            result = self.read()
            with self._lock:
                self._seen = result
        finally:
            self._reading = False
        try:
            self.hub.invalidate_snapshot()
        except Exception:  # noqa: BLE001 - the page asks again on its own
            pass

    def read(self) -> dict[str, Any]:
        """Ask everybody now. Whoever does not answer is said to be off only when nobody else has seen it on."""
        nodes, shop = self.nodes(), self._facet("workshop")
        posts = self.posts()
        state = self.hub.placement.state()
        there = self.key((state.get("node") or {}).get("name")) if state["location"] == "sparks" else ""
        silent = bool(there) and any(posts.values()) and not posts.get(there)          # Prometheus lives on a Spark that is off: not waited for
        try:
            status = shop.status() if shop is not None and not silent else None
        except Exception:  # noqa: BLE001 - it is one voice of three
            status = None
        told = {self.key(s.get("name") or s.get("id")): s for s in (status or {}).get("sparks") or []}
        with ThreadPoolExecutor(max_workers=max(1, len(nodes))) as pool:
            measured = dict(zip((n["id"] for n in nodes), pool.map(lambda n: None if n["id"] in told else self._measure(n), nodes)))
        rows = []
        for n in nodes:
            s, m = told.get(n["id"]), measured[n["id"]]
            row: dict[str, Any] = {"id": n["id"], "on": bool((s or {}).get("online") or m is not None or posts.get(n["id"]))}
            if s and s.get("online"):
                row.update({k: s.get(k) for k in ("temp_c", "gpu", "cpu", "power_w", "agents")}, work=self._work(s) if s.get("mode") == "workshop" else None, mode=s.get("mode") or "", model=(s.get("model") or {}).get("title") or "",
                           memory={k: (s.get("memory") or {}).get(k) for k in ("used", "total")})
            elif m:
                row.update(m)
            rows.append(row)
        return {"checked": time.time(), "source": "prometheus" if told else "ssh", "rows": rows}

    @staticmethod
    def _work(spark: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Which pieces its jobs are on and, when none has come for a while, for how long: a workshop nobody is looking after."""
        w = spark.get("work")
        return {"pieces": [str(p) for p in w.get("pieces") or []][:4], "late_s": w.get("waiting_s") if w.get("late") else None} if isinstance(w, dict) else None

    def _measure(self, node: dict[str, str]) -> Optional[dict[str, Any]]:
        """Its figures over SSH; None when it cannot be reached."""
        try:
            return parse_measure(self.hub.placement._ssh(MEASURE, timeout=SSH_TIMEOUT_S, node=node["ssh"]))
        except Exception:  # noqa: BLE001 - a Spark that is off is an answer
            return None

    # ------------------------------------------------------------------ routes and tools
    def get(self, req: Request) -> Optional[Any]:
        return self.view() if req.path == ROUTE else None

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [{"name": "hub_sparks_status",
                 "description": "Each Spark now: on or off, temperature, GPU, memory, the model or workshop it is for, and which apps it carries / estado de cada Spark.\n"
                                "Also who goes on with Faustus and Hermes when their Spark is off (relay). checked null: not read yet, ask again in a few seconds. "
                                "Keywords: Sparks encendidas, temperatura, memoria, relevo, dónde está Faustus.",
                 "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}}]

    def handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        return {"hub_sparks_status": lambda a: {**self.view(), "relay": (self.hub.placement.remote_health().get("relay") if self.hub.placement.state()["location"] == "sparks" else None)}}


__all__ = ["SparksFacet", "ask_post", "parse_measure"]
