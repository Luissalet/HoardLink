"""How people say what happens in the apps: «cuando archive una factura en Kafka», «when a print finishes».

Each row of :data:`SAID` is an event some app publishes and the ways of saying it, without accents or capitals. A sentence is
only read as an event of an app this Hub has, and of the app it names when it names one. What the event carries narrows it down
(:data:`PAPERS`: which kind of document; the sender after «de»). What no app publishes is said, never replaced by the nearest
thing (:func:`notes_for`).
"""

from __future__ import annotations

import re
from typing import Any, Callable, Iterable, Optional

from .link_inventory import COMPATIBILITY_OWNERS

#: Who publishes the events of a family name that is now part of another app.
OWNERS = {**COMPATIBILITY_OWNERS, "scribe": "talos"}

_FILES = r"archiv\w*|guard\w*|met[ao]\w*|sub[ao]\w*|suba|escane\w*|entr\w+|llegu\w*|llega\w*|anad\w*|haya|fil(?:e|es|ed)|sav\w+|scan\w*|add\w*|upload\w*|arriv\w+|there is|get"
_ENDS = r"termin\w*|acab\w*|este list[oa]|quede list[oa]|finish\w*|ends?|is (?:done|ready|over|finished)|are (?:done|ready)"
_PROMISE = r"compromisos?|promesas?|commitments?|promises?"
_TERM = r"plazos?|vencimientos?|deadlines?|due dates?"

#: ``(kind of document of the event, how it is called)``; the first that fits wins.
PAPERS: tuple[tuple[str, str], ...] = (
    ("invoice", r"facturas?|invoices?"), ("receipt", r"tickets?|recibos? de (?:la )?compra|receipts?"), ("bill", r"recibos?|bills?"), ("contract", r"contratos?|contracts?"),
    ("insurance", r"polizas?|seguros?|insurance(?: polic(?:y|ies))?"), ("warranty", r"garantias?|warrant(?:y|ies)"), ("tax", r"impuestos?|declaracion(?:es)? de (?:la )?renta|tax(?:es| returns?)?"),
    ("fine", r"multas?|(?:parking |traffic )?fines?"), ("payslip", r"nominas?|payslips?"), ("bank", r"extractos?|bank statements?"), ("identity", r"dni|pasaportes?|carnets?|passports?|id cards?"),
    ("official", r"notificacion(?:es)? oficial(?:es)?|cartas? oficial(?:es)?|official letters?"), ("manual", r"manual(?:es)?|manuals?"), ("", r"papel(?:es)?|documentos?|papers?|documents?"),
)
_PAPER = "|".join(words for _kind, words in PAPERS)

#: ``(event, ways of saying it)``, the narrower ones first.
SAID: tuple[tuple[str, str], ...] = (
    ("kafka.document.archived", rf"\b(?:{_FILES})\b.*\b(?:{_PAPER})\b|\b(?:{_PAPER})\b.*\b(?:is|are|gets?) (?:filed|saved|scanned|added)\b"),
    ("kafka.deadline.overdue", rf"\b(?:pas[ae]|pasen|venz\w+|cumpl\w+|caduqu\w+)\b.*\b(?:{_TERM})\b|\b(?:{_TERM})\b.*\b(?:pas[ae]|venz\w+|cumpl\w+|caduqu\w+|overdue|expires|missed|passes|passed|over)\b|\bmiss a deadline\b"),
    ("kafka.deadline.soon", rf"\b(?:qued\w+|falt\w+) (?:muy )?poc[oa]s?\b.*\b(?:{_TERM})\b|\b(?:{_TERM})\b.*\b(?:cerca|encima|a punto|poco|near|close|soon|coming up|approach\w*|about to)\b|\b(?:acerque|a punto)\b.*\b(?:{_TERM})\b"),
    ("ledger.budget.warning", r"\b(?:cerca|a punto|casi)\b.*\bpresupuesto\b|\bpresupuesto\b.*\b(?:casi|a punto|cerca)\b|\b(?:close to|near|nearly|almost|about to)\b.*\bbudget\b"),
    ("ledger.budget.over", r"\b(?:pas[eo]\w*|exced\w+|super\w+|salga|rebas\w+)\b.*\bpresupuesto\b|\b(?:over|exceed\w*|above|blow)\b.*\bbudget\b"),
    ("ledger.subscription.trial", r"\b(?:prueba gratuita|periodo de prueba|prueba gratis|free trial|trial)\b"),
    ("ledger.subscription.cancelled", r"\b(?:cancel\w*|de baja)\b.*\b(?:suscripcion|subscription)\b|\bsubscription is cancel\w+"),
    ("ledger.subscription.upcoming", r"\b(?:vaya|vayan|va|van) a (?:cobrar|renovar)\w*\b.*\bsuscripcion|\bsuscripcion\b.*\b(?:renuev\w+|renovar\w*)\b|\brenuev\w+\b.*\bsuscripcion|\bsubscription\b.*\b(?:renews|about to|coming up)\b"),
    ("ledger.receivables.payment_found", r"\b(?:paguen?|pague|abone\w*)\b.*\bfactura\b|\bcobre\b.*\bfactura\b|\binvoice\b.*\b(?:is |gets )?paid\b|\bpays?\b.*\binvoice\b"),
    ("ledger.mail.bill", r"\b(?:llegue|llega|reciba|recibo|manden|envien)\b.*\b(?:facturas?|recibos?)\b|\b(?:bill|invoice)\b.*\b(?:arrives|comes)\b|\bget\b.*\b(?:bill|invoice)\b"),
    ("people.commitment.overdue", rf"\b(?:pas[ae]|venz\w+|incumpl\w+|retras\w+)\b.*\b(?:{_PROMISE})\b|\b(?:{_PROMISE})\b.*\b(?:pas[ae]|venz\w+|overdue|late|broken)\b|\bbreak\b.*\bpromise\b"),
    ("people.commitment.done", rf"\b(?:cumpl\w+|termin\w*|acab\w*)\b.*\b(?:{_PROMISE})\b|\b(?:{_PROMISE})\b.*\b(?:cumpl\w+|done|kept|fulfilled)\b|\bkeep\b.*\bpromise\b"),
    ("people.commitment.added|people.commitment.noted", rf"\b(?:prometa|prometo|promet\w+|me comprometa)\b|\b(?:apunt\w*|anad\w*|anot\w*|nuev[oa]|add|note|new)\b.*\b(?:{_PROMISE})\b|\b(?:promise|commit)\b.*\b(?:to|something|anything)\b"),
    ("links.highlight.added", r"\bsubray\w+\b|\bhighlight\w*\b"),
    ("links.listen.ready", r"\blist[oa] para (?:oir|escuchar)\b|\bready to (?:listen|hear)\b"),
    ("links.watch.new", r"\b(?:nuev[oa]s?|novedad\w*)\b.*\b(?:pagina|web|busqueda)\b.*\b(?:sig[ou]|sigo|vigil\w+)|\b(?:new|news)\b.*\b(?:page|site|search)\b.*\b(?:follow|watch)"),
    ("links.watch.changed", r"\bcambi\w+\b.*\b(?:pagina|web)\b.*\b(?:sigo|vigil\w+)|\b(?:pagina|web)\b.*\b(?:sigo|vigilo)\b.*\bcambi\w+|\b(?:page|site)\b.*\b(?:follow|watch)\b.*\bchang\w+|\bchang\w+\b.*\b(?:page|site)\b.*\b(?:follow|watch)"),
    ("links.page.changed", r"\bcambi\w+\b.*\bpagina guardada\b|\bpagina guardada\b.*\bcambi\w+|\bsaved page changes\b"),
    ("cookhoard.pantry.expiring", r"\b(?:caduc\w+|caduqu\w+|estropear\w*)\b.*\b(?:despensa|nevera|comida|frigorifico)\b|\b(?:despensa|nevera|comida|frigorifico)\b.*\b(?:caduc\w+|caduqu\w+|estrope\w+)|\b(?:pantry|fridge|food)\b.*\b(?:expir\w+|go(?:es)? off|spoil\w*)|\bexpir\w+\b.*\b(?:pantry|fridge)"),
    ("cookhoard.menu.planned", r"\b(?:planifi\w+|planee|haga|prepare|este listo|cambi\w+)\b.*\bmenu\b|\bmenu\b.*\b(?:list[oa]|hecho|ready|planned|done)\b|\bplan\b.*\bmenu\b"),
    ("homehoard.fault.fixed", r"\b(?:arregl\w+|repar\w+)\b.*\b(?:averias?|algo|aparato|casa)\b|\baveria\b.*\b(?:arregl\w+|repar\w+)|\bfix\w*\b.*\b(?:fault|home|house|appliance)\b|\bfault\b.*\b(?:fixed|solved)\b"),
    ("homehoard.fault.opened", r"\b(?:se (?:me )?(?:estrope[ea]|averi[ea]|romp[ae])|apunt\w* una averia|haya una averia)\b|\b(?:breaks|is broken|breaks down)\b.*\b(?:home|house)\b|\bfault is (?:added|noted|reported)\b"),
    ("homehoard.maintenance.due", r"\btoqu?[ae]n? (?:revis\w+|cambi\w+|limpi\w+|hacer|repas\w+|purg\w+|un mantenimiento|mantenimiento)\b|\b(?:home )?maintenance\b.*\bdue\b"),
    ("phileas.checkin.open", r"\b(?:abra\w*|abre\w*|pueda (?:hacer|sacar))\b.*\b(?:facturacion|check.?in|tarjeta de embarque)\b|\bcheck.?in (?:opens|is open)\b|\bcan check in\b"),
    ("phileas.trip.changed", r"\bcambi\w+\b.*\b(?:vuelo|viaje|reserva|tren)\b|\b(?:vuelo|tren|viaje)\b.*\b(?:cambi\w+|retras\w+)|\bretras\w+\b.*\b(?:vuelo|tren)\b|\b(?:flight|trip|booking|train)\b.*\b(?:chang\w+|delayed)\b"),
    ("phileas.shipment.new", r"\b(?:salga|envien|manden|este en camino)\b.*\b(?:envio|paquete|pedido)\b|\b(?:envio|paquete|pedido)\b.*\b(?:salga|en camino)\b|\b(?:parcel|package|order)\b.*\b(?:ships|sent|on its way)\b"),
    ("tantalus.secondhand.found", r"\bsegunda mano\b|\bsecond.?hand\b"),
    ("mercator.post.scheduled", r"\bprogram\w+\b.*\b(?:publicacion|post)\b|\bschedul\w+\b.*\bpost\b|\bpost is scheduled\b"),
    ("mercator.post.published", r"\bpubli\w+\b.*\b(?:mercator|post|algo|publicacion|redes)\b|\bpublish\w*\b.*\b(?:mercator|post|something)\b|\bpost is published\b"),
    ("mercator.sales.imported", r"\b(?:ventas? nuevas?|nuevas? ventas?|entren ventas|venda algo|haga una venta)\b|\b(?:new sales?|make a sale|sell something)\b"),
    ("cicero.deck.exported", r"\bexport\w*\b.*\b(?:presentacion|diapositivas|deck|presentation|slides)\b"),
    ("vulcan.print.failed", r"\bfall\w*\b.*\bimpresion\b|\bimpresion\b.*\b(?:fall\w*|pare|se pare)\b|\bprint(?:er|ing)?\b.*\b(?:fails|failed|stops)\b"),
    ("vulcan.print.finished", rf"\b(?:{_ENDS})\b.*\b(?:impri\w+|impresion|impresora|print\w*)\b|\b(?:impresion|impresora|print|printer)\b.*\b(?:{_ENDS})(?:\b|$)"),
    ("vulcan.print.started", r"\b(?:empiece|empieza|arranque)\b.*\b(?:impri\w+|impresion)\b|\bprint\w*\b.*\bstarts?\b|\bstarts? printing\b"),
    ("lumiere.job.done", rf"\b(?:{_ENDS}|export\w*)\b.*\b(?:video|montaje|render)\b|\b(?:video|render|montaje)\b.*\b(?:{_ENDS})(?:\b|$)"),
    ("funes.minutes.ready", r"\bacta\b|\bminutes\b.*\b(?:ready|done|written)\b|\b(?:ready|done|get)\b.*\bminutes\b"),
    ("silver.cup.won", r"\b(?:gan\w*|win\w*|termin\w*|acab\w*)\b.*\b(?:copa|torneo|cup|tournament)\b"),
    ("silver.battle.ended", rf"\b(?:{_ENDS})\b.*\b(?:combate|battle)\b|\b(?:combate|battle)\b.*\b(?:{_ENDS})(?:\b|$)"),
    ("cassandra.site.cert_expiring", r"\bcertificado\b.*\b(?:caduc\w+|caduqu\w+|venz\w+)|\b(?:caduc\w+|caduqu\w+)\b.*\bcertificado\b|\bcertificate\b.*\bexpir\w+"),
    ("cassandra.site.down", r"\b(?:caiga|cae|caida|no (?:responda|funcione|cargue)|deje de (?:funcionar|responder))\b.*\b(?:web|sitio|pagina)\b|\b(?:web|sitio|pagina)\b.*\b(?:caiga|cae|caida|no (?:responda|funcione|cargue)|deje de)\b|\b(?:website|site)\b.*\b(?:down|not respond\w*)"),
    ("chat.received", r"\b(?:llegue|llega|reciba|recibo|manden|escriban)\b.*\b(?:mensaje|whatsapp|chat)\b|\bmessage arrives\b|\bget a (?:chat )?message\b"),
)
#: The rest of the sentence that says which one, by the event: the data it goes against.
_WHOSE = {"kafka.document.archived": "merchant", "mail.received": "subject"}
#: What has to be looked after, said after «toque»: it is in the title of the event.
_TITLED = {"homehoard.maintenance.due": r"\btoqu?[ae]n? (?:(?:revis|cambi|limpi|repas|purg|hac)\w+) (?:el |la |los |las )?(.+)$"}
#: ``event: (app, kind, name of its id in the data)``: what is in hand when the event does not carry an address of its own.
THINGS: dict[str, tuple[str, str, str]] = {
    "kafka.document.archived": ("kafka", "document", "doc_id"), "kafka.document.added": ("kafka", "document", "doc_id"), "kafka.warranty.created": ("kafka", "document", "doc_id"),
    "kafka.deadline.created": ("kafka", "deadline", "deadline_id"), "cicero.deck.exported": ("cicero", "deck", "id"), "cicero.deck.created": ("cicero", "deck", "id"),
    "links.highlight.added": ("links", "highlight", "highlight_id"), "homehoard.maintenance.due": ("homehoard", "task", "task_id"), "homehoard.item.added": ("homehoard", "item", "id"), "homehoard.item.created": ("homehoard", "item", "item_id"),
    "cookhoard.recipe.imported": ("cookhoard", "recipe", "recipe_id"), "links.listen.ready": ("links", "link", "link_id"), "silver.battle.ended": ("silver", "battle", "id"),
}
#: Verbs of something that is new, and of something that was already there and is another now.
ARRIVES = re.compile(r"\b(?:guard|archiv|llegu|llega|entr|cre[eoa]|crear|anad|apunt|anot|aparez|aparec|escrib|hag|hac|sub[aoi]|grab|import|recib|haya|hay|nuev|new|sav|add|arriv|creat|writ|mak|made|record|upload|download|descarg|get|receiv"
                     r"|there|appear|captur|tom[eoa]|pon[eg]|met[aeo]|registr|gener|dibuj|compr|bought|buy|tenga|sal[eg]|fil[ei]|note|scan|escane|hago|draw|draft|redact|convier|collect|colecc|junt|encuentr|find|pued|dej)")
CHANGES = re.compile(r"\b(?:cambi|modific|edit|actualiz|retoc|corrij|corrig|reescrib|chang|updat|revis|toqu|mejor|rewrit|correct)")
_OPENS = re.compile(r"\b(?:abr[aeo]n?|arranqu\w+|arranca|encienda|enciende|cierr[ae]n?|apagu\w+|apaga|opens?(?:ed)?|starts?(?:ed)?|clos(?:e|es|ed)|stops?|quits?)\b")
#: Nobody knows when something is finished being written: it is there from its first line.
STORES = re.compile(r"\b(?:guard|archiv|anad|cre[eo]|met[ao]|sub[ao]|apunt|anot|entr|haya|nuev|new|sav|add|creat|fil[ei]|upload|import)")
WRITTEN = re.compile(r"\b(?:termin\w*|acab\w*) de (?:escrib|redact)\w*|\bfinish\w* (?:writing|the (?:chapter|book|text))\b")
_PLAIN = re.compile(r"^(?:algun\w*|cualquier\w*|otr[oa]s?|any\w*|some\w*|another|more|mas|propi[oa]s?|own|solo|only|siempre|always|se|haya|vez|mismo|poco|sido|esten?|been|has|have|had|is|are|was|be|does|not|muy|very|entero|entera|app|hoard|aqui|here"
                    r"|nuev\w*|new\w*|list[oa]s?|ready|done|uno|one|cosas?|things?|tipo|kind|hayan|lo|un|parte|cuenta|ordenador|computer|casa|home|piez\w*|figur\w*|model\w*|client\w*|quien|ficha|sigo|seguimos|vigil[ao]|follow|watch|someone|someth\w*)$")


def _homes(event: str) -> set[str]:
    """The app that publishes it now and the name it had."""
    name = event.split("|")[0].split(".")[0]
    return {name, OWNERS.get(name, name)}


def opened(head: str, apps: dict[str, Iterable[str]]) -> Optional[dict[str, Any]]:
    """«cuando abra Writer»: an app that starts or stops. ``apps``: the words of each app the sentence names."""
    said = _OPENS.search(head)
    if said is None or len(apps) != 1:
        return None
    (app, names), = apps.items()
    if re.sub(r"\b(?:se|la|el|the|app|i|yo|is|gets?|hoard|s)\b", " ", head[said.end():] + " " + head[:said.start()]).split() not in [[n] for n in names] + [list(names)]:
        return None
    return {"type": "hub.app.stopped" if re.match(r"cierr|apag|clos|stop|quit", said[0]) else "hub.app.started", "only": [{"field": "event.data.app", "op": "is", "value": app}], "words": head}


def paper_of(head: str) -> tuple[str, str]:
    """``(kind, the word that said it)`` of the document a piece of text speaks of; the first noun said is the one."""
    found = [(m.start(), n, kind, m[0]) for n, (kind, words) in enumerate(PAPERS) if (m := re.search(rf"\b(?:{words})\b", head))]
    return min(found)[2:] if found else ("", "")


def read(head: str, *, here: Iterable[str], named: Iterable[str] = ()) -> Optional[dict[str, Any]]:
    """The event ``head`` speaks of, ``{type, only, words}``, among the apps that are ``here``. ``named``: the ones the sentence names."""
    here, named = set(here) | {"chat", "mail", "hub"}, set(named)
    for event, ways in SAID:
        homes = _homes(event)
        if not homes & here or named and not homes & named:
            continue
        said = re.search(ways, head)
        if said is None:
            continue
        only, words = [], said[0]
        if event == "kafka.document.archived":
            kind, _word = paper_of(head)
            if kind:
                only.append({"field": "event.data.kind", "op": "is", "value": kind})
        what = re.search(_TITLED[event], head) if event in _TITLED else None
        if what and what[1].strip():
            only.append({"field": "event.data.title", "op": "contains", "value": what[1].strip(" ,.;")})
            words = head
        whose = _WHOSE.get(event)
        if whose:
            of = re.search(r"\b(?:de|del|from|by|que mande|que envie)\s+(?:la |el |los |las |the )?(?!compra\b|la compra\b|renta\b|la renta\b|kafka\b)([a-z0-9][a-z0-9&.\- ]*?)(?=\s+(?:en|a|al|in|to|into)\b|$)", head)
            if of:
                only.append({"field": f"event.data.{whose}", "op": "contains", "value": of[1]})
                words += " " + of[0]
        return {"type": event, "only": only, "words": words}
    return None


def left_over(head: str, known: Iterable[str], stem: Callable[[str], str], words_of: Callable[[Any], list[str]]) -> list[str]:
    """The words of ``head`` that nothing understood: names, places, whatever would make it another thing."""
    have = {stem(w) for text in known for w in words_of(text)}
    return [w for w in words_of(head) if len(w) > 2 and stem(w) not in have and not any(len(stem(w)) > 4 and h.startswith(stem(w)[:6]) for h in have)
            and not _PLAIN.match(w) and not any((m := verbs.match(w)) and len(w) - m.end() <= 4 for verbs in (ARRIVES, CHANGES))]


def nobody_says(words: str) -> dict[str, str]:
    """No app publishes what the sentence waits for."""
    return {"es": f"Ninguna app avisa de esto: «{words}». Elige cuándo.", "en": f"No app tells when this happens: “{words}”. Choose when."}


def any_of_them(words: str) -> dict[str, str]:
    """It is understood, but not down to the one that was meant."""
    return {"es": f"No puedo comprobar «{words}»: saltará con cualquiera.", "en": f"I cannot check “{words}”: any of them will set it off."}


__all__ = ["ARRIVES", "CHANGES", "OWNERS", "PAPERS", "SAID", "STORES", "THINGS", "WRITTEN", "any_of_them", "left_over", "nobody_says", "opened", "paper_of", "read"]
