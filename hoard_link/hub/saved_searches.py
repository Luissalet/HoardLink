"""Saved search parameters shared by the Hub page and agents."""

import hashlib
import json
import time
from pathlib import Path
from urllib.parse import urlencode

from ..sqlkit import Database
from .facets import Facet, deny_anonymous

ROUTE = "/api/search/saved"
FILTERS = ("view", "match", "order", "app", "kind", "scope")


def _shortcut(row):
    search = dict(row)
    search["filters"] = json.loads(search["filters"])
    search["href"] = "#hub/search?" + urlencode({"q": search["query"], **search["filters"]})
    return search


class SavedSearchesFacet(Facet):
    id = "saved_searches"

    def __init__(self, hub):
        super().__init__(hub)
        self.db = Database(Path(hub.config.data_dir) / "saved-searches.db", migrations=[
            "CREATE TABLE saved_searches (id TEXT PRIMARY KEY, query TEXT NOT NULL, "
            "filters TEXT NOT NULL, saved_at REAL NOT NULL);",
        ])

    def close(self):
        self.db.close()

    def list(self, _args, *, limit=-1):
        rows = self.db.query("SELECT * FROM saved_searches ORDER BY saved_at DESC, id LIMIT ?", (limit,))
        return {"ok": True, "searches": [_shortcut(row) for row in rows]}

    def save(self, args):
        query = args.get("query")
        filters = args.get("filters", {})
        if not isinstance(query, str) or not query.strip() or not isinstance(filters, dict):
            return {"ok": False, "status": 400, "error": "query and search filters are required"}
        query = query.strip()
        filters = {key: value for key, value in filters.items() if key in FILTERS and isinstance(value, str) and value}
        encoded = json.dumps(filters, sort_keys=True, ensure_ascii=False)
        key = hashlib.sha256(json.dumps([query, encoded], ensure_ascii=False).encode()).hexdigest()
        row = self.db.one(
            "INSERT INTO saved_searches(id, query, filters, saved_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET saved_at=excluded.saved_at RETURNING id, query, filters, saved_at",
            (key, query, encoded, time.time()),
        )
        return {"ok": True, "search": _shortcut(row)}

    def remove(self, args):
        key = args.get("id")
        if not isinstance(key, str) or not key:
            return {"ok": False, "status": 400, "error": "saved search id is required"}
        removed = self.db.execute("DELETE FROM saved_searches WHERE id=?", (key,)).rowcount
        return {"ok": True, "removed": bool(removed)}

    def get(self, req):
        if req.path == ROUTE:
            return deny_anonymous(req) or self.list({})
        return None

    def post(self, req):
        if req.path == ROUTE:
            return deny_anonymous(req) or self.save(req.body)
        if req.path == ROUTE + "/remove":
            return deny_anonymous(req) or self.remove(req.body)
        return None

    @classmethod
    def tools(cls):
        return [
            {"name": name, "description": description,
             "inputSchema": {"type": "object", "properties": properties, "required": required},
             "annotations": {"readOnlyHint": read_only}}
            for name, description, properties, required, read_only in [
                ("hub_search_saved", "List saved queries and their Search tab filters.", {}, [], True),
                ("hub_search_save", "Save a query and its Search tab filters.", {
                    "query": {"type": "string"},
                    "filters": {"type": "object", "properties": {key: {"type": "string"} for key in FILTERS}},
                }, ["query"], False),
                ("hub_search_remove_saved", "Remove a saved query by its id.", {"id": {"type": "string"}}, ["id"], False),
            ]
        ]

    def handlers(self):
        return {"hub_search_saved": self.list, "hub_search_save": self.save, "hub_search_remove_saved": self.remove}
