"""One language for the whole Hub (facet ``language``): what is chosen with ES/EN is kept here and holds for the window, for any
browser and for the phone. With nothing chosen, the one of this computer; and when it does not say, the browser's.

* ``GET /api/language``: ``{language: es | en | null, chosen, choice}``.
* ``POST /api/language`` ``{language: es | en | auto}``: keeps it and tells the open pages (event ``hub.language``).

Every page of the Hub starts with ``/ui/browser-session.js``: the server puts :func:`first_lines` before it, so the page is
drawn in that language from its first letter."""

from __future__ import annotations

from typing import Any, Optional

from .config import known_language
from .facets import Facet, Request, deny_anonymous

CHOICES = ("es", "en", "auto")


def current(config: Any) -> tuple[Optional[str], bool]:
    """``(language, chosen)``; ``None`` when neither the person nor the computer says."""
    said = str(getattr(config, "language", "") or "auto").lower()[:2]
    return (said, True) if said in ("es", "en") else (known_language(), False)


def first_lines(config: Any) -> str:
    """What a page runs before anything else. A choice holds everywhere; the computer's language only where there is none."""
    lang, chosen = current(config)
    if lang is None:
        return ""
    ask = "" if chosen else "if(!localStorage.getItem('hub.lang'))"
    return f"try{{{ask}localStorage.setItem('hub.lang','{lang}');document.documentElement.lang=localStorage.getItem('hub.lang');}}catch(_){{document.documentElement.lang='{lang}';}}\n"


class LanguageFacet(Facet):
    id = "language"
    ui_scripts = ()

    def view(self, _args: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        lang, chosen = current(self.hub.config)
        return {"ok": True, "language": lang, "chosen": chosen, "choice": lang if chosen else "auto"}

    def choose(self, args: dict[str, Any]) -> dict[str, Any]:
        said = str(args.get("language") or "").strip().lower()
        if said not in CHOICES:
            return {"ok": False, "status": 400, "error": "language: es, en, auto"}
        if said != str(self.hub.config.language or "auto"):
            self.hub.config.language = said
            self.hub.config.save()
            self.hub.events.emit("hub.language", {"language": current(self.hub.config)[0]}, source="hub")
        return self.view()

    def get(self, req: Request) -> Any:
        return self.view() if req.path == "/api/language" else None

    def post(self, req: Request) -> Any:
        if req.path != "/api/language":
            return None
        return deny_anonymous(req) or self.choose(req.body or {})

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [{"name": "hub_language", "description": "The language of the Hub's pages, in the window, the browser and the phone / idioma del Hub. Without arguments, which one; "
                 "with language (es, en, auto: the one of the computer), change it. Keywords: idioma, español, inglés, language.",
                 "inputSchema": {"type": "object", "properties": {"language": {"type": "string", "enum": list(CHOICES)}}}}]

    def handlers(self) -> dict[str, Any]:
        return {"hub_language": lambda a: self.choose(a) if a.get("language") else self.view()}

