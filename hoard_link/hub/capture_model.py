"""A second opinion on a captured entry from the model that is already loaded, when the rules are not enough.

Nothing is started for this: without a model at hand there is no answer, and the entry keeps its question. A picture without
words goes to the vision model, everything else to the language model.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any, Optional

from . import capture_sort as S
from .capture_read import Reading


def ask_model(service: Any, reading: Reading, guesses: list[S.Guess]) -> Optional[dict[str, Any]]:
    """``{what, name, why}``, or None. ``service``: the Hub's :class:`~hoard_link.hub.linkchat.LinkService`."""
    wordless = reading.form == "image" and not reading.text.strip()
    if not (service.status().get("vision" if wordless else "llm") or {}).get("available"):
        return None
    whats = [w for w in S.WHATS if w != "file"]
    schema = {"type": "object", "properties": {"what": {"type": "string", "enum": whats}, "name": {"type": "string"}, "why": {"type": "string"}}, "required": ["what", "name", "why"]}
    rules = ("A person has captured one thing and it has to be kept in the right place. Say what it is. Kinds: " + "; ".join(f"{k} = {S.WHATS[k]['en']}" for k in whats) +
             ". name: a short title in the language of the entry (for an object, what it is). why: up to six words, same language.")
    body: dict[str, Any] = {"json": schema, "effort": "off", "max_tokens": 200, "temperature": 0, "timeout_s": 40, "task": "capture-kind", "need": "sight"}
    if wordless:
        from ..docs.imaging import thumbnail
        body.update(capability="vision", images=[base64.b64encode(thumbnail(Path(reading.path), size=768, fmt="jpeg")).decode("ascii")],
                    messages=[{"role": "system", "content": rules}, {"role": "user", "content": "item: one household object; photo: people, places or moments; paper: a document that could not be read. Write in Spanish."}])
    else:
        seen = {"form": reading.form, "title": reading.title, "text": reading.text[:2500], "url": reading.url, "note": reading.note, "page": {k: reading.page.get(k) for k in ("title", "site", "description")},
                "likely": [g.what for g in guesses[:3]]}
        body.update(messages=[{"role": "system", "content": rules}, {"role": "user", "content": json.dumps(seen, ensure_ascii=False)}])
    status, got = service.chat("hoard-hub", body)
    if status != 200 or not got.get("ok"):
        return None
    data = got.get("json")
    if not isinstance(data, dict):
        from .linkchat import parse_json_loose
        data = parse_json_loose(got.get("text") or got.get("content") or "")[0]
    return data if isinstance(data, dict) and data.get("what") in S.WHATS else None


__all__ = ["ask_model"]
