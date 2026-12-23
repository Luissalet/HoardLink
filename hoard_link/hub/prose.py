"""Prose and voices, once for the whole family (facet ``prose``).

* ``POST /api/prose/check`` ``{text | uri, genre?, lang?, voice?, min?}``: what makes a text read as if a machine had written it;
  ``POST /api/prose/fix``: the same text with its mechanical fixes; ``GET /api/prose/rules``: the rules.
* ``GET /api/prose/voices``: the voices kept here; ``POST /api/prose/voices``: keep one, worked out elsewhere (``{profile}``) or
  here from texts or things (``{name, genre, texts?, uris?}``).
* ``GET /api/prose/voices/<id>``, ``GET /api/prose/voices/<id>/brief?about=``, ``POST /api/prose/voices/<id>/compare``
  ``{text | uri}`` and ``POST /api/prose/voices/<id>/delete`` (it goes to a folder beside the others, not away).

* ``POST /api/prose/text`` ``{uri}``: the text of a thing, for the page (``#hub/prose``, ``?uri=`` opens it there); ``POST /api/prose/rewrite`` ``{text, genre?, voice?, ask?}``: the family's own model
  writes it again without the tells and in that voice, twice at most, and the best version comes back.

A voice is one JSON file in ``<data>/voices/``, on this machine: figures, words and a few passages its owner chose. It is worked out
when they ask for it and at no other time. Tools: ``hub_prose_check``, ``hub_prose_rewrite`` and ``hub_voice``.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .. import fam_materials as fm
from .. import fam_prose, fam_voice
from ..atomic import replace_with_retry
from ..text import slugify
from .facets import Facet, Request, deny_anonymous

ROUTE = "/api/prose"
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
TEXTS = "text,document/markdown,document/docx,document/pdf"
MAX_TEXT = 2_000_000
MAX_REWRITE = 24_000
REWRITE = {
    "es": ("Corriges un texto de una persona para que suene escrito por ella. Te doy el texto entre <<< y >>> y, delante, lo que hay que corregir. Devuelve el texto entero corregido y nada más: sin comillas, "
           "sin explicaciones, sin saludarme. Los mismos párrafos y en el mismo orden. No cambies datos, nombres, cifras ni lo que se dice; no añadas nada que no esté. Lo que ya está bien, déjalo como está, "
           "palabra por palabra. Frases concretas, verbos normales, ninguna moraleja, nada de «no es X, sino Y», ni tres cosas en fila, ni palabras de folleto."),
    "en": ("You correct a person's text so that it reads as written by them. The text comes between <<< and >>> and, before it, what has to be corrected. Give back the whole text corrected and nothing else: no quotation "
           "marks around it, no explanations, no greeting. The same paragraphs in the same order. Do not change facts, names, figures or what is said; add nothing. What is already right stays as it is, word for word. "
           "Concrete sentences, plain verbs, no morals, no “not X but Y”, no threes, no brochure words."),
}
_FACTS = re.compile(r"\d+(?:[.,:]\d+)*")


def _plain(answer: str) -> str:
    """The text of an answer: without the marks it was asked between, a fence or its thinking."""
    said = re.sub(r"<think>[\s\S]*?</think>", "", answer).strip()
    inside = re.search(r"<<<\s*([\s\S]*?)\s*>>>", said)
    said = inside.group(1) if inside else said
    return re.sub(r"^```\w*\n|\n```$", "", said).strip()


def _keeps(before: str, after: str) -> bool:
    words = len(before.split())
    return len(after.split()) >= (0.66 if words > 120 else 0.45) * words and set(_FACTS.findall(before)) <= set(_FACTS.findall(after))


def _wrong(error: str, status: int = 400) -> dict[str, Any]:
    return {"ok": False, "status": status, "error": error}


class ProseFacet(Facet):
    id = "prose"
    ui_scripts = ("page_tabs.js",)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.folder = Path(hub.config.data_dir) / "voices"
        self._lock = threading.Lock()

    # -- texts -------------------------------------------------------------------
    def text_of(self, args: dict[str, Any]) -> tuple[str, Optional[dict[str, Any]]]:
        """``(text, error)`` of ``text`` or of the thing at ``uri``."""
        if args.get("text"):
            return str(args["text"])[:MAX_TEXT], None
        uri = str(args.get("uri") or "").strip()
        if not uri:
            return "", _wrong("give a text or the uri of a thing")
        materials = self.hub.facet("materials")
        got = materials.take(uri, TEXTS) if materials else {"ok": False, "error": "no materials"}
        if not got.get("ok"):
            return "", _wrong(str(got.get("error") or "that thing gives no text"), int(got.get("status") or 502))
        kind = str(got.get("type") or "")
        try:
            if got.get("path"):
                from ..docs import readers_lite
                raw = Path(got["path"]).read_bytes()
                units = readers_lite.read_docx(raw) if kind.endswith("/docx") else readers_lite.read_pdf(raw) if kind.endswith("/pdf") else [{"text": raw.decode("utf-8", "replace")}]
                return "\n\n".join(str(u.get("text") or "") for u in units)[:MAX_TEXT], None
            return fm.raw_bytes(got).decode("utf-8", "replace")[:MAX_TEXT], None
        except Exception as exc:  # noqa: BLE001 - said to whoever asked
            return "", _wrong(f"its text could not be read: {exc}", 502)

    # -- voices ------------------------------------------------------------------
    def voices(self) -> list[dict[str, Any]]:
        out = []
        for path in sorted(self.folder.glob("*.json")):
            voice = self.voice(path.stem)
            if voice:
                out.append({"id": path.stem, **{k: voice.get(k) for k in ("name", "genre", "lang", "words", "texts", "enough", "made", "source")}})
        return sorted(out, key=lambda v: -(v.get("made") or 0))

    def voice(self, id: Any) -> Optional[dict[str, Any]]:
        if not ID.fullmatch(str(id or "")):
            return None
        try:
            return json.loads((self.folder / f"{id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def find(self, wanted: Any) -> tuple[str, Optional[dict[str, Any]]]:
        """A voice by its id or its name."""
        name = str(wanted or "").strip()
        voice = self.voice(name)
        if voice:
            return name, voice
        for row in self.voices():
            if str(row.get("name") or "").lower() == name.lower() and name:
                return row["id"], self.voice(row["id"])
        return "", None

    def keep(self, voice: dict[str, Any], *, id: str = "", source: str = "") -> dict[str, Any]:
        if not isinstance(voice, dict) or not isinstance(voice.get("traits"), dict) or not voice.get("small") or not voice.get("lang"):
            return _wrong("that is not a voice profile")
        key = id if ID.fullmatch(id or "") else slugify(voice.get("name") or "voz", max_len=60, fallback="voz")
        voice = {**voice, "made": time.time(), **({"source": source} if source else {})}
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.folder / f"{key}.json"
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(voice, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            replace_with_retry(tmp, path)
        return {"ok": True, "id": key, "voice": {k: voice.get(k) for k in ("name", "genre", "lang", "words", "texts", "enough", "made")}}

    def make(self, args: dict[str, Any]) -> dict[str, Any]:
        """Work a voice out here, from texts or from things of the apps, and keep it."""
        name = str(args.get("name") or "").strip()
        if not name:
            return _wrong("give the voice a name")
        texts = [t for t in (args.get("texts") or []) if t]
        failed = []
        for uri in args.get("uris") or []:
            text, wrong = self.text_of({"uri": uri})
            if wrong:
                failed.append({"uri": uri, "error": wrong["error"]})
            else:
                texts.append({"text": text, "uri": uri})
        voice = fam_voice.profile(texts, name=name, genre=args.get("genre") or "general", lang=args.get("lang"))
        if not voice["pages"]:
            return {**_wrong("there is not enough text to tell a voice"), "failed": failed}
        return {**self.keep(voice, id=str(args.get("id") or ""), source="hub"), "failed": failed}

    def remove(self, id: str) -> dict[str, Any]:
        with self._lock:
            path = self.folder / f"{id}.json"
            if not ID.fullmatch(id) or not path.is_file():
                return _wrong("no such voice", 404)
            gone = self.folder / "deleted"
            gone.mkdir(exist_ok=True)
            os.replace(path, gone / f"{id}-{int(time.time())}.json")
        return {"ok": True, "id": id, "kept_at": str(gone)}

    # -- what is asked -------------------------------------------------------------
    def check(self, args: dict[str, Any]) -> dict[str, Any]:
        text, wrong = self.text_of(args)
        if wrong:
            return wrong
        voice = None
        if args.get("voice"):
            _, voice = self.find(args["voice"])
            if voice is None:
                return _wrong(f"no such voice: {args['voice']}", 404)
        genre = args.get("genre") or (voice or {}).get("genre") or "general"
        seen = fam_prose.check(text, genre=genre, lang=args.get("lang") or (voice or {}).get("lang"), voice=voice, min=str(args.get("min") or "note"))
        do = args.get("do") or "check"
        if do == "fix":
            return {"ok": True, **fam_prose.fix(text, seen), "verdict": seen["verdict"], "left": [f for f in seen["findings"] if not f.get("fix") and f["grade"] != "note"]}
        if do == "advice":
            return {"ok": True, "verdict": seen["verdict"], "score": seen["score"], "counts": seen["counts"], "advice": fam_prose.advice(seen)}
        return seen

    def compare(self, id: Any, args: dict[str, Any]) -> dict[str, Any]:
        _, voice = self.find(id)
        if voice is None:
            return _wrong(f"no such voice: {id}", 404)
        text, wrong = self.text_of(args)
        return wrong or fam_voice.distance(text, voice)

    def brief(self, id: Any, about: str = "", lang: Optional[str] = None, examples: int = 4) -> dict[str, Any]:
        key, voice = self.find(id)
        if voice is None:
            return _wrong(f"no such voice: {id}", 404)
        return {**fam_voice.brief(voice, about=about, lang=lang, examples=max(0, min(8, examples))), "id": key}

    def rewrite(self, args: dict[str, Any]) -> dict[str, Any]:
        """The text written again by the model the Hub serves: without what reads as a machine's and, with a voice, as its owner
        writes. The same things are said in the same paragraphs: a version that loses a figure or too much of it is thrown away."""
        text, wrong = self.text_of(args)
        if wrong:
            return wrong
        if len(text) > MAX_REWRITE:
            return _wrong(f"too long to write again at once: {MAX_REWRITE} characters at most", 413)
        voice = None
        if args.get("voice"):
            _, voice = self.find(args["voice"])
            if voice is None:
                return _wrong(f"no such voice: {args['voice']}", 404)
        genre = fam_prose.genre_of(args.get("genre") or (voice or {}).get("genre") or "general")
        lang = args.get("lang") or (voice or {}).get("lang") or fam_prose.language(text)
        wish, system = str(args.get("ask") or "").strip()[:600], REWRITE["es" if lang == "es" else "en"]
        if voice:
            system += "\n\n" + fam_voice.brief(voice, about=text[:1500], lang=lang, examples=3, max=4200)["text"]
        failed: list[dict[str, Any]] = []

        def again(now: str, advice: str) -> str:
            if failed:
                return now
            asked = "\n\n".join(part for part in (advice, wish) if part)
            status, got = self.hub.link.chat("hoard-hub", {"messages": [{"role": "system", "content": system}, {"role": "user", "content": f"{asked}\n\n<<<\n{now}\n>>>"}],
                                                          "need": "person", "effort": "low", "max_tokens": min(8000, 400 + len(now)), "temperature": 0.5, "timeout_s": 300, "task": "prose-rewrite"})
            if status != 200 or not got.get("ok"):
                failed.append({"ok": False, "status": status if status >= 400 else 502, "error": str(got.get("detail") or got.get("error") or "the model did not answer"), "code": str(got.get("error") or "no_model")})
                return now
            return _plain(str(got.get("text") or got.get("content") or ""))
        seen = fam_prose.check(text, genre=genre, lang=lang, voice=voice)
        said, best = fam_prose.advice(seen), text
        if said or wish or voice:                                  # asked for: also when the text would pass as it is
            new = again(text, said)
            best = new if _keeps(text, new) else text
        done = fam_prose.polish(best, again, genre=genre, lang=lang, voice=voice, tries=1)
        if failed and best == text:                                # nothing of the model's: the fixes that need none are the check's
            return failed[0]
        return {"ok": True, "text": done["text"], "changed": done["text"].strip() != text.strip(), "genre": genre, "lang": lang,
                "before": seen["counts"], "after": fam_prose.check(done["text"], genre=genre, lang=lang, voice=voice)["counts"]}

    # -- routes ------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        parts = req.path[len(ROUTE) + 1:].split("/")
        if parts == ["rules"]:
            return {"ok": True, "genres": list(fam_prose.GENRES), "rules": fam_prose.rules()}
        if parts == ["voices"]:
            return {"ok": True, "voices": self.voices()}
        if parts[0] == "voices" and len(parts) == 2:
            voice = self.voice(parts[1])
            return {"ok": True, "id": parts[1], "voice": voice} if voice else _wrong("no such voice", 404)
        if parts[0] == "voices" and parts[2:] == ["brief"]:
            return self.brief(parts[1], str(req.q("about") or ""), req.q("lang"), req.q_int("examples", 4))
        return _wrong("not found", 404)

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        body = req.body if isinstance(req.body, dict) else {}
        parts = req.path[len(ROUTE) + 1:].split("/")
        if parts in (["check"], ["fix"]):
            return self.check({**body, **({"do": "fix"} if parts == ["fix"] else {})})
        if parts == ["text"]:
            text, wrong = self.text_of(body)
            return wrong or {"ok": True, "text": text, "lang": fam_prose.language(text)}
        if parts == ["rewrite"]:
            return self.rewrite(body)
        if parts == ["voices"]:
            return self.keep(body["profile"], id=str(body.get("id") or ""), source=str(body.get("source") or "")) if body.get("profile") else self.make(body)
        if parts[0] == "voices" and parts[2:] == ["compare"]:
            return self.compare(parts[1], body)
        if parts[0] == "voices" and parts[2:] == ["delete"]:
            return self.remove(parts[1])
        return _wrong("not found", 404)

    # -- tools -------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text = {"type": "string"}
        source = {"text": text, "uri": {"type": "string", "description": "hoard://<app>/<kind>/<id>, instead of text"}}
        genre = {"type": "string", "enum": [*fam_prose.GENRES, "line", "gesture"]}
        lang = {"type": "string", "enum": ["es", "en"]}
        return [{
            "name": "hub_prose_check",
            "description": "Does a text read as if a machine had written it? / ¿parece escrito por una máquina?\nMarks each tell (stock openings and endings, «it's not X, it's Y», empty words, trailing "
                           "participles, translated turns, worn images, dashes, bold…) with its place, why and a fix when it is mechanical. Pass whatever you write for the person before handing it "
                           "over, correct the faults and check again, twice at most. do: check (default), fix (the text with the safe fixes) or advice (what to tell whoever rewrites it). voice: the id "
                           "or name of a voice of hub_voice, to see also where the text leaves it. genre ui takes one label per line. Read only. Keywords: estilo, prosa, vicios, revisar texto.",
            "inputSchema": {"type": "object", "properties": {**source, "genre": genre, "lang": lang, "voice": text, "do": {"type": "string", "enum": ["check", "fix", "advice"]},
                                                             "min": {"type": "string", "enum": list(fam_prose.GRADES)}}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }, {
            "name": "hub_prose_rewrite",
            "description": "Write a text again without what makes it read as a machine's, with the family's own model / reescribir un texto para que no suene a máquina.\nThe same facts, figures and paragraphs; "
                           "two rounds at most and the best version comes back, with how many tells there were and are left. voice: write it as that person does (hub_voice). ask: what else is wanted, in a sentence. "
                           "Nothing is saved anywhere. An agent that can write corrects its own text instead: hub_prose_check says where.",
            "inputSchema": {"type": "object", "properties": {**source, "genre": genre, "lang": lang, "voice": text, "ask": text}, "additionalProperties": False},
        }, {
            "name": "hub_voice",
            "description": "The voice of the person who signs, to write as they do / la voz de quien firma.\ndo: list (default), brief (what they do and never do, with passages of theirs: read it before "
                           "writing in their name; about says what is going to be written), compare (how far a text is from the voice, and where), make (work one out from texts or uris the person "
                           "chose: only when they ask) or delete. voice: id or name. Keywords: mi voz, mi estilo, escribe como yo.",
            "inputSchema": {"type": "object", "properties": {"do": {"type": "string", "enum": ["list", "brief", "compare", "make", "delete"]}, "voice": text, "about": text, **source, "name": text, "genre": genre,
                                                             "lang": lang, "examples": {"type": "integer", "minimum": 0, "maximum": 8}, "texts": {"type": "array", "items": text},
                                                             "uris": {"type": "array", "items": text}}, "additionalProperties": False},
        }]

    def handlers(self) -> dict[str, Any]:
        def voice(args: dict[str, Any]) -> dict[str, Any]:
            do = args.get("do") or ("brief" if args.get("voice") and not args.get("text") and not args.get("uri") else "compare" if args.get("voice") else "list")
            if do == "list":
                return {"ok": True, "voices": self.voices()}
            if do == "make":
                return self.make({**args, "id": args.get("voice") or ""})
            if not args.get("voice"):
                return _wrong("say which voice (hub_voice lists them)")
            if do == "brief":
                return self.brief(args["voice"], str(args.get("about") or ""), args.get("lang"), int(args.get("examples") or 4))
            if do == "compare":
                return self.compare(args["voice"], args)
            key, _ = self.find(args["voice"])
            return self.remove(key) if key else _wrong("no such voice", 404)
        return {"hub_prose_check": self.check, "hub_prose_rewrite": self.rewrite, "hub_voice": voice}


__all__ = ["ProseFacet"]
