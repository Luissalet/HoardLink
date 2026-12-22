"""Where each kind of entry goes and what is handed over, on top of the routes of the ``materials`` facet.

A *way* is a material made from the entry (its file, its words, its address, or the data read from it as JSON) and the place
that takes it, ``app/kind``. The places here are only the order of preference: a way exists when an installed app accepts that
material (:meth:`Registry.routes`), and when none of the preferred ones is there, whoever accepts the same type gets it. No
app is called from here.
"""

from __future__ import annotations

from typing import Any, NamedTuple, Optional


class Way(NamedTuple):
    material: str                    # file, text, url, or a type to build from the data: expense/json, product/json…
    to: str                          # app/kind, or a type when any app will do


#: The ways of each kind of entry, the best first. ``file``, ``text`` and ``url`` are what came in.
WAYS: dict[str, tuple[Way, ...]] = {
    "paper": (Way("file", "kafka/document"), Way("text", "kafka/document"), Way("file", "mopple/document")),
    "ticket": (Way("text", "cookhoard/ticket"), Way("file", "cookhoard/ticket"), Way("file", "kafka/document"), Way("expense/json", "ledger/tx")),
    "expense": (Way("expense/json", "ledger/tx"), Way("expense/json", "expense")),
    "item": (Way("item/json", "homehoard/item"), Way("product/json", "homehoard/item"), Way("item/json", "item")),
    "recipe": (Way("recipe/json", "cookhoard/recipe"), Way("page-text", "cookhoard/recipe-draft"), Way("recipe-url", "cookhoard/recipe"), Way("text", "cookhoard/recipe-draft"), Way("file", "cookhoard/recipe-draft"), Way("text", "recipe")),
    "shopping": (Way("text", "cookhoard/shopping"),),
    "contact": (Way("file", "people/person"), Way("contact/json", "people/person"), Way("contact/json", "contact")),
    "reminder": (Way("file", "people/reminder"), Way("deadline/json", "people/reminder"), Way("deadline/json", "kafka/deadline"), Way("deadline/json", "deadline")),
    "shipment": (Way("words", "hermes/shipment"),),
    "trip": (Way("words", "hermes/segment"),),
    "idea": (Way("text", "writer/note"), Way("text", "mopple/note")),
    "note": (Way("text", "mopple/note"), Way("text", "writer/note")),
    "quote": (Way("quote/json", "mopple/note"), Way("text", "mopple/note")),
    "page": (Way("url", "links/link"), Way("url", "mopple/document"), Way("url", "page")),
    "watch": (Way("url", "hermes/watcher"), Way("product/json", "hermes/watcher")),
    "game": (Way("url", "gamerhoard/game"), Way("product/json", "gamerhoard/game")),
    "photo": (Way("file", "daguerre/photo"), Way("file", "image")),
    "screenshot": (Way("file", "baird/capture"), Way("file", "daguerre/photo")),
    "recording": (Way("file", "talos/recording"), Way("file", "cyrano/transcript")),
    "video": (Way("file", "daguerre/video"), Way("file", "baird/recording")),
    "model3d": (Way("file", "vulcan/model"), Way("file", "nikias/project")),
    "book": (Way("file", "mopple/document"), Way("file", "hypatia/subject")),
    "statement": (Way("file", "ledger/account"), Way("file", "coase/portfolio")),
    "cards": (Way("file", "hypatia/subject"),),
    "table": (Way("file", "nightingale/dataset"), Way("file", "coase/portfolio"), Way("file", "table")),
    "file": (Way("file", "atlas/file"),),
}


#: The material of each way that is not named by its own type; ``file`` is whatever the file is.
MATERIAL = {"file": "", "text": "text/plain", "words": "text/plain", "page-text": "text/plain", "url": "link/url", "recipe-url": "link/url"}


def usable(way: Way, reading: Any) -> bool:
    """Whether the entry has what a way hands over."""
    if way.material == "file":
        return bool(reading.path)
    if way.material == "text":
        return bool(reading.text.strip()) and reading.form != "url"
    if way.material in ("url", "recipe-url"):
        return bool(reading.url)
    if way.material == "recipe/json":
        return bool(reading.page.get("recipe"))
    if way.material == "page-text":
        return reading.form == "url" and len(reading.text) > 80
    if way.material == "words":
        return bool(reading.text.strip() or reading.url)
    return True


def targets(what: str, reading: Any) -> list[str]:
    """The places of a kind of entry, by name only (no app is looked at)."""
    return list(dict.fromkeys(w.to for w in WAYS.get(what, ()) if usable(w, reading)))


def ways(what: str, reading: Any, data: dict[str, Any]) -> list[Way]:
    """The ways of an entry, without the ones that would hand over less than what was read: a card photographed is not a vCard."""
    out = [w for w in WAYS.get(what, ()) if usable(w, reading)]
    if what == "contact" and not data.get("vcf") or what == "reminder" and not data.get("ics"):
        out = [w for w in out if w.material != "file"]
    if what == "reminder" and data.get("ics"):
        out = [w for w in out if w.material == "file"] or out
    return out


def arguments(what: str, data: dict[str, Any]) -> dict[str, Any]:
    """What else the tool may take, by the names of its own arguments (:class:`Runner` gives a tool only those it declares)."""
    names = {"item": {"price": "price", "merchant": "merchant", "date": "date", "place": "place"}, "watch": {}}.get(what, {})
    out = {arg: data[key] for arg, key in names.items() if data.get(key) not in (None, "")}
    paper = data.get("document") or {}
    if what == "item" and str(paper.get("uri") or "").startswith("hoard://kafka/document/"):
        out["warranty_ref"] = paper["uri"]
    return out


def payload(what: str, material: str, reading: Any, data: dict[str, Any], title: str) -> Optional[dict[str, Any]]:
    """The material of a way as :meth:`Runner.convert` takes it: ``{path|text|url, type, title}``. JSON goes as ``json``."""
    title = " ".join(str(title or "").split())[:200]
    if material == "file":
        return {"path": reading.path, "type": reading.type, "title": title} if reading.path else None
    if material in ("text", "words"):
        words = f"{title}\n{reading.note}\n{reading.url}".strip() if reading.form == "url" else reading.text
        if what == "shipment" and data.get("number") and len(words) < 200 and "seguimiento" not in words.lower():
            words = f"Número de seguimiento: {data['number']}\n{words}"
        return {"text": words, "type": "text/plain", "title": title} if words.strip() else None
    if material == "page-text":
        return {"text": f"{reading.text}\n\n{reading.url}", "type": "text/plain", "title": title}
    if material == "recipe/json":
        return {"json": reading.page["recipe"], "type": material, "title": title}
    if material in ("url", "recipe-url"):
        return {"url": reading.url, "type": "link/url", "title": title} if reading.url else None
    body = {k: v for k, v in _data(what, material, reading, data, title).items() if v not in (None, "", [], {})}
    return {"json": body, "type": material, "title": title}


def _data(what: str, material: str, reading: Any, data: dict[str, Any], title: str) -> dict[str, Any]:
    kind = material.partition("/")[0]
    if kind == "expense":
        return {"merchant": data.get("merchant") or title, "amount": data.get("amount"), "currency": data.get("currency") or "EUR", "date": data.get("date"),
                "due": data.get("due"), "concept": data.get("concept") or title, "document": data.get("document")}
    if kind in ("item", "product"):
        return {"title": data.get("name") or title, "name": data.get("name") or title, "price": data.get("price"), "currency": data.get("currency"), "merchant": data.get("merchant"),
                "date": data.get("date"), "warranty_months": data.get("warranty_months"), "place": data.get("place"), "note": data.get("note"), "url": reading.url,
                "document": data.get("document")}
    if kind == "deadline":
        note = data.get("note") or (reading.text[:600] if reading.form == "text" and len(reading.text) > len(title) + 8 else "")
        said = " ".join(x for x in (title, f"({data['time']})" if data.get("time") and data["time"].lstrip("0") not in title else "", f"en {data['place']}" if data.get("place") and data["place"] not in title else "") if x)
        return {"title": said, "due": data.get("due"), "time": data.get("time"), "place": data.get("place"), "url": data.get("url") or reading.url, "notes": note}
    if kind == "contact":
        return {k: data.get(k) for k in ("name", "phones", "emails", "company", "role", "address", "url", "notes")}
    if kind == "quote":
        return {"text": data.get("text") or reading.text, "title": data.get("source") or title, "uri": reading.url}
    return dict(data)


__all__ = ["Way", "WAYS", "MATERIAL", "usable", "ways", "targets", "arguments", "payload"]
