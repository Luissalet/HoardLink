"""Default public search via the registered research service. No transport recursion."""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def available(hub):
    get = getattr(hub, "get", None)
    if not callable(get) or getattr(hub.config, "isolated", False):
        return False
    app = get("magellan")
    return bool(app and app.expect_service == "magellans-hoard"
                and not hub.automation_blocked("magellan"))


def search(hub, caller, query, limit, days):
    try:
        if not available(hub) or caller == "magellan":
            return None
        args = {"query": query, "limit": limit, "freshness_days": days or 0}
        def invoke():
            return hub.call_app("magellan", "magellan_search", args, caller=caller, timeout=19)
        reply = invoke()
        if not reply.get("ok") and reply.get("status") in (None, 503):
            if not hub.start("magellan", wait=True, automatic=True).get("ok"):
                return None
            reply = invoke()
        data = reply.get("result") if reply.get("ok") else None
        if not isinstance(data, dict) or not data.get("hits"):
            return None
        return data
    except Exception:
        log.debug("Research service unavailable, using local providers", exc_info=True)
        return None
