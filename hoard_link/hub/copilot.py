"""Transport to the shared Faustus agent. No model, history or tool loop."""
from __future__ import annotations

import base64
import json
import os
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from .. import modelq


class CopilotProxy:
    def __init__(self, urls, token=None, placement=None):
        self.urls = [url.rstrip("/") for url in urls]
        self.token = token
        self.placement = placement      # callable returning the Hub's own placement state (the Hub does not ask itself over HTTP)
        self._url = None
        self._until = 0.0
        self._lock = threading.Lock()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def headers(self):
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def candidates(self):
        """The configured addresses followed by the one the Hub placed Faustus on (a Spark, "Run on")."""
        if self.placement is None:
            return list(self.urls)
        from .. import where
        try:
            document = self.placement()
        except Exception:  # noqa: BLE001 - a broken placement read falls back to the configured addresses
            document = {}
        return where.faustus_urls(self.urls, document if isinstance(document, dict) else {})

    def resolve(self):
        with self._lock:
            if self._url and time.monotonic() < self._until:
                return self._url
            for url in self.candidates():
                try:
                    request = urllib.request.Request(url + "/api/hoard-copilot/capabilities", headers=self.headers())
                    with self.opener.open(request, timeout=2 if url.startswith("http://127.") else 8) as response:
                        body = json.load(response)
                        if body.get("contract_version"):
                            self._url = url
                            self._until = time.monotonic() + 20
                            return url
                except (OSError, ValueError, urllib.error.URLError):
                    continue
        raise ConnectionError("Faustus copilot is unavailable on the configured endpoints")

    def open(self, caller, envelope):
        if not isinstance(envelope, dict):
            raise ValueError("The copilot request must be an object")
        path = envelope.get("path", "")
        if not isinstance(path, str):
            raise ValueError("Copilot operation path must be a string")
        route = urlsplit(path).path
        prefixes = ("/api/hoard-copilot/", "/api/chat/", "/api/session/", "/api/sessions/")
        if not isinstance(path, str) or not path.startswith("/") or path.startswith("//") or (not route.startswith(prefixes) and route not in ("/api/chat_stream", "/api/session", "/api/sessions")):
            raise ValueError("Unknown Faustus copilot operation path")
        method = str(envelope.get("method", "GET")).upper()
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            raise ValueError("Unsupported copilot request method")
        headers = {**self.headers(), "X-Hoard-Caller": caller, **modelq.passing()}
        content_type = envelope.get("content_type") or "application/json"
        headers["Content-Type"] = content_type
        for name in ("X-Faustus-Client-Version", "X-Odysseus-Run-Id"):
            value = (envelope.get("headers") or {}).get(name)
            if value:
                headers[name] = str(value)
        data = None
        if "raw_body" in envelope:
            data = base64.b64decode(envelope["raw_body"], validate=True)
            if caller not in ('hub', 'ui'):
                from ..copilot import multipart_context
                data = multipart_context(data, content_type, {'app_id': caller})
        elif "body" in envelope:
            body = envelope["body"]
            if isinstance(body, dict) and caller not in ("hub", "ui"):
                body = dict(body)
                for field in ("context", "hoard_context"):
                    if isinstance(body.get(field), dict):
                        body[field] = {**body[field], "origin": {**body[field].get("origin", {}), "app_id": caller}}
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(self.resolve() + path, data=data, headers=headers, method=method)
        try:
            # This is an observer timeout, not an execution cap; native runs are detached.
            return self.opener.open(request, timeout=900)
        except urllib.error.HTTPError as response:
            return response
        except urllib.error.URLError:
            self._url = None
            raise


def proxy_for(hub):
    if getattr(hub, "copilot", None) is None:
        from hoard_link.config import LinkConfig
        hub.copilot = CopilotProxy(hub.config.faustus_urls, LinkConfig.load().faustus_token,
                                   placement=lambda: hub.placement.state())
    return hub.copilot


def host_relay(hub):
    """The canonical stdlib host transport; the family /link alias stays unchanged."""
    from ..copilot_stdlib import CopilotRelay
    with hub._lock:
        if getattr(hub, 'copilot_host', None) is None:
            proxy = proxy_for(hub)
            hub.copilot_host = CopilotRelay('hoardhub', hub.config.data_dir, app_name='Hoard Hub',
                faustus_urls=hub.config.faustus_urls, token=proxy.token, candidates=proxy.candidates,
                local_probe_timeout=2)
        return hub.copilot_host


def host_info(hub, *, recheck=False):
    info = host_relay(hub).info(recheck=recheck)
    info["tool_server_id"] = os.environ.get("HOARD_HUB_COPILOT_TOOL_SERVER_ID") or info["tool_server_id"]
    facet = getattr(hub, "facet", None)
    if callable(facet) and facet("open_uri") is not None:
        # The Hub serves the «family links» script and its routes itself (open_uri.py): its own panel links too.
        from .open_uri import SCRIPT_PATH
        info["family_links"] = SCRIPT_PATH
    return info
