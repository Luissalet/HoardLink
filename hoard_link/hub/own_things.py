"""What is the person's own work and what something keeps by itself.

* ``found``: what a robot gathered to read. Its title is an address, or most of its kind's are, or its app says so
  (``"gathered": true`` in the kind of its manifest).
* ``log``: what a machine writes down by itself: texts with the same few titles over and over.

And the words that name nothing of his: networks, addresses, who issued a bill, the label of a field. Used by the things
facet (``apart`` in ``/api/things``), the matters and the projects that are suggested. No model."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

ADDRESS = re.compile(r"^(?:https?://|www\.)\S+$", re.I)
_DOMAIN = re.compile(r"\b[\w-]+\.(?:com|es|net|org|io|ai|dev|app|co|eu|info|me|tv|shop|store|uk|de|fr|it|pt|cat|gal|eus)\b", re.I)
_COMPANY = re.compile(r"\b(?:s\.?\s?l\.?(?:\s?u\.?)?|s\.?\s?a\.?(?:\s?u\.?)?|ltd|llc|inc|gmbh|opco|corp|pte|b\.?v|s\.?\s?coop)\.?$", re.I)
_WORD = re.compile(r"[^\W_]+", re.U)
NETWORKS = frozenset("""x twitter instagram facebook tiktok youtube threads linkedin reddit whatsapp telegram discord pinterest twitch bluesky mastodon github gitlab
google gmail chrome firefox amazon ebay aliexpress paypal bizum""".split())
#: Labels of a form and states of a paper: they say what kind of thing it is, never what it is about.
LABELS = frozenset("""fin garantia garantias warranty factura facturas invoice invoices ticket tickets recibo recibos receipt receipts compra compras purchase pedido
pedidos order orders envio envios shipment entrega delivery pago pagos payment payments plazo plazos deadline vencimiento vence renovacion renewal renueva suscripcion
subscription contrato contract poliza seguro cuota importe total presupuesto extracto devolucion refund reserva booking entrada resuelto resuelta resueltos resueltas
solved blanco blank corregido corregida pendiente pendientes pending hecho hecha done enviado sent terminado finished modelo model tipo type numero number codigo code
sprite sprites layer layers capa capas render renders preview previsualizacion montaje background fondo removed draw demo prueba pruebas test tests ensayo
fecha date anexo original escaneado scanned firmado signed adjunto attachment captura screenshot pantallazo post story reel status likes comments""".split())
#: What a paper of a shop says it is: whoever is named before it sold or billed something.
_BILLS = frozenset("""garantia warranty factura facturas invoice ticket recibo receipt compra purchase pedido order pago payment suscripcion subscription poliza cuota
extracto devolucion refund renovacion presupuesto""".split())
SMALL = frozenset("de del la el los las un una y o a en por para con sin al su sus the of and or for to in on with by at my".split())
#: What a person makes or keeps to work with. Movements, contacts, stock and dates are records.
WORKS = frozenset("text document deck image audio video voice mesh print page link code design style character quote table recipe game place".split())
#: Kinds of record that name who sold or billed: the first piece of the title is a shop, a company or a person.
_BILLED = {"document", "expense", "deadline", "product"}
_FOR = re.compile(r"^(?:para|for)\s", re.I)
_TOLD = re.compile(r"^(?:le[ií]d|read\b|abiert|opened\b|guardad|saved\b|visto|seen\b|capturad|captured\b|recogid|encontrad|found\b)", re.I)
#: Kinds that are a robot's finds, for apps whose manifest does not say it yet.
GATHERED = frozenset({("darwin", "source"), ("coase", "source")})
#: What the agents keep for themselves: how they do things and what they say to each other.
AGENTS = frozenset("skill skills procedure playbook agent agent-note agent_note handoff".split())
AGENT_APPS = frozenset({"mopple", "hub", "agora"})
#: Computers: how one is doing is nothing anybody made.
MACHINES = frozenset("node machine host server gpu".split())
#: Who only carries a parcel.
CARRIERS = ("correos", "correosexpress", "correos express", "seur", "mrw", "gls", "dhl", "ups", "fedex", "tipsa", "nacex", "ctt", "ctt express", "celeritas", "inpost", "dpd",
            "zeleris", "envialia", "sending", "ecoscooting", "paack", "boyaca", "asm", "royal mail", "usps", "chronopost", "colissimo", "evri", "poste italiane")
#: Words alone that a program gives a thing, or that say its kind.
_PLAIN = frozenset("""job jobs task tasks file files item items run runs output input result results data dataset list set page image picture video audio text table figure sheet
chart report note new user world map scene shot frame part object thing trabajo tarea archivo fichero dato lista pagina imagen foto texto tabla figura hoja grafico informe
escena plano parte objeto cosa ventas pokemon grabacion grabaciones recording recordings sesion session orden encargo""".split())
#: Letters and figures a program made up: «6f3ff95907ba6c28», «01M4YC36JV».
_CODE = re.compile(r"(?=.*\d)(?:[0-9a-f]{6,}|[0-9a-z]{9,})")
#: What somebody made to try something out.
TRIAL = re.compile(r"^(?:zz|qa|tests?|pruebas?|tmp|temp)\b|\bde pruebas?\b|\bpruebas? (?:ficticia|provisional|de)\b|\bejemplo inventado\b|\bmade[- ]up example\b", re.I)
_ON_NETWORK = re.compile(r"\b(?:on|en) (?:x|twitter|instagram|facebook|tiktok|youtube|threads|linkedin|reddit)$", re.I)
_PAGES = frozenset("reel reels watch shorts status search p i post posts article articles blog product products item es en index.html".split())
MANY = 20                       # fewer than this of a kind says nothing about the kind


def fold(text: Any) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(text or "")) if not unicodedata.combining(c)).casefold().strip()


def plain(text: Any) -> str:
    return " ".join(_WORD.findall(fold(text)))


def is_address(title: Any) -> bool:
    return bool(ADDRESS.match(str(title or "").strip()))


def kind_apart(n: int, names: int, addresses: int, *, gathered: bool = False, type_: str = "", key: tuple[str, str] = ("", "")) -> str:
    """What a whole kind of an app is, from how many it has, how many different titles and how many are addresses."""
    if gathered or key in GATHERED or key[0] in AGENT_APPS or key[1] in AGENTS or n >= MANY and addresses >= .5 * n:
        return "found"
    if key[1] in MACHINES:
        return "log"
    base = type_.split("/")[0]
    if n >= MANY and (names <= .2 * n and base in ("text", "document", "data", "card") or names <= .05 * n and base not in ("expense", "deadline", "contact", "product", "task")):
        return "log"
    return ""


def title_of(title: str, summary: str = "") -> str:
    """How to call what is titled with its own address: what is said of it, else who is there and where."""
    if not is_address(title):
        return title
    for said in re.split(r"(?<=[.!?])\s+", " ".join(str(summary or "").split())):
        said = re.sub(r"\s*\((?:https?://|www\.)?[\w.-]+\.\w{2,}[^)]*\)?", "", said).strip(" .:;,·-")
        if len(said) >= 6 and not _TOLD.match(said) and not is_address(said) and not (len(said) < 48 and _FOR.match(said)):
            return said if len(said) <= 90 else said[:89].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    at = urlsplit(title if "://" in title else "https://" + title)
    host, parts = (at.hostname or "").removeprefix("www."), [p for p in at.path.split("/") if p]
    return ", ".join([*(parts[:1] if parts and re.search("[a-z]", parts[0], re.I) and parts[0].lower() not in _PAGES else []), host]) or title


def issuers(rows: Iterable[Mapping[str, Any]]) -> set[str]:
    """Who billed or sold, from the papers and movements themselves: «Tienda S.L., Factura, 12» names a shop."""
    out: set[str] = set()
    for r in rows:
        kind, title = str(r.get("type") or "").split("/")[0], str(r.get("title") or "")
        if kind not in _BILLED:
            continue
        if str(r.get("kind") or "") in ("shipment", "parcel"):                            # it goes by the name of who sends it or brings it
            out.add(plain(title))
            continue
        head, _, tail = title.partition(",")
        words = set(_WORD.findall(fold(tail))) | set(_WORD.findall(fold(str(r.get("summary") or "").partition(",")[0])))
        if kind == "expense" or words & _BILLS:
            name = plain(head)
            if name and not set(name.split()) <= LABELS | SMALL:
                out.add(name)
    return out


def is_bare(blocks: Any) -> bool:
    """A view with nothing to look at: a table without rows, a page that says nothing."""
    said = 0
    for b in blocks if isinstance(blocks, list) else []:
        kind = b.get("as") if isinstance(b, dict) else ""
        if kind == "table":
            if b.get("rows"):
                return False
        elif kind in ("text", "code"):
            said += len(str(b.get("text") or "").strip())
        elif kind == "facts":
            said += 60 * (len(b.get("items") or []) > 1)
        elif kind:
            return False
    return said < 60 or any(isinstance(b, dict) and b.get("as") == "table" for b in blocks[:1])


def is_billed(row: Mapping[str, Any], billed: Iterable[str]) -> bool:
    """A paper or a movement of somebody who sold something: it is kept, not worked on."""
    kind = str(row.get("type") or "").split("/")[0]
    return kind == "expense" or kind in _BILLED and plain(str(row.get("title") or "").partition(",")[0]) in billed


def is_work(row: Mapping[str, Any], billed: Iterable[str]) -> bool:
    return not row.get("apart") and str(row.get("type") or "").split("/")[0] in WORKS and not is_billed(row, billed)


def names_nothing(name: Any, billed: Iterable[str] = ()) -> bool:
    """A name that does not say what somebody is working on."""
    text, words = " ".join(str(name or "").split()), plain(name).split()
    real = [w for w in words if w not in SMALL and not w.isdigit() and not _CODE.fullmatch(w)]
    if TRIAL.search(fold(text)) or _ON_NETWORK.search(text):
        return True
    if len(real) == 1 and (real[0] in _PLAIN or real[0].removesuffix("s") in _PLAIN):
        return True
    if not real or is_address(text) or all(w in LABELS or w in NETWORKS or len(w) < 3 for w in real) or _COMPANY.search(text):
        return True
    if _DOMAIN.search(text) and len(real) <= 3:
        return True
    flat = " ".join(words)
    if flat in CARRIERS or flat.startswith(tuple(c + " " for c in CARRIERS if len(c) > 4)):
        return True
    return any(flat == b or b.startswith(flat + " ") or flat.startswith(b + " ") and len(b) > 3 for b in billed)


__all__ = ["fold", "is_address", "is_billed", "is_work", "issuers", "kind_apart", "names_nothing", "title_of", "LABELS", "NETWORKS", "TRIAL"]
