"""What a captured entry is, from what was read of it: rules with evidence, no model.

:func:`sort` takes a :class:`~hoard_link.hub.capture_read.Reading` and returns :class:`Guess` rows, the best first. A guess
says *what* it is (``paper``, ``ticket``, ``recipe``, ``reminder``…), how sure that is (0 to 1), the words that say so and the
data taken from it (amount, date, name…). Where each thing goes is :mod:`capture_ways`; what the person has answered before
is added by the facet (``habits``).

Scores add up as independent evidence (``1 - Π(1 - w)``): two weak signs make a fair one and none of them alone decides.
Patterns run on accent-free lowercase text and every space in them is optional, because text read from a photo loses spaces.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

from .. import dates, merchants, money, tracking
from ..text import fold

#: Every kind of entry: its name on screen.
WHATS: dict[str, dict[str, str]] = {
    "paper": {"es": "Papel", "en": "Paper"},
    "ticket": {"es": "Ticket del súper", "en": "Grocery receipt"},
    "expense": {"es": "Gasto", "en": "Expense"},
    "item": {"es": "Objeto de casa", "en": "Household item"},
    "recipe": {"es": "Receta", "en": "Recipe"},
    "shopping": {"es": "Lista de la compra", "en": "Shopping list"},
    "contact": {"es": "Contacto", "en": "Contact"},
    "reminder": {"es": "Recordatorio", "en": "Reminder"},
    "shipment": {"es": "Envío", "en": "Shipment"},
    "trip": {"es": "Viaje", "en": "Trip"},
    "idea": {"es": "Idea para escribir", "en": "Writing idea"},
    "note": {"es": "Nota", "en": "Note"},
    "quote": {"es": "Cita", "en": "Quote"},
    "page": {"es": "Página para leer", "en": "Page to read"},
    "watch": {"es": "Precio que vigilar", "en": "Price to watch"},
    "game": {"es": "Juego", "en": "Game"},
    "photo": {"es": "Foto", "en": "Photo"},
    "screenshot": {"es": "Captura de pantalla", "en": "Screenshot"},
    "recording": {"es": "Grabación", "en": "Recording"},
    "video": {"es": "Vídeo", "en": "Video"},
    "model3d": {"es": "Modelo 3D", "en": "3D model"},
    "book": {"es": "Documento para leer", "en": "Document to read"},
    "statement": {"es": "Extracto del banco", "en": "Bank statement"},
    "cards": {"es": "Tarjetas de estudio", "en": "Study cards"},
    "table": {"es": "Tabla", "en": "Table"},
    "file": {"es": "Archivo", "en": "File"},
}

#: What a paper is, for its name. The first that fits.
PAPERS: tuple[tuple[str, str, dict[str, str]], ...] = (
    ("payslip", r"recibo de salarios|\bnomina\b|liquido (total )?a percibir|salario base|total devengado|payslip|gross pay", {"es": "Nómina", "en": "Payslip"}),
    ("insurance", r"\bpoliza|\btomador\b|insurance policy|policyholder", {"es": "Seguro", "en": "Insurance"}),
    ("contract", r"contrato de|arrendatari|\bclausula|lease agreement|this agreement", {"es": "Contrato", "en": "Contract"}),
    ("fine", r"sancion|denuncia|\bmulta\b|penalty charge|parking fine", {"es": "Multa", "en": "Fine"}),
    ("tax", r"impuesto sobre|agencia tributaria|recaudacion|\bibi\b|modelo \d{3}\b|tax return|council tax", {"es": "Impuesto", "en": "Tax"}),
    ("appointment", r"justificante de cita|fecha de la cita|\bcita (previa|medica)|appointment (date|confirmation)", {"es": "Cita", "en": "Appointment"}),
    ("warranty", r"certificado de garantia|tarjeta de garantia|warranty (card|certificate)", {"es": "Garantía", "en": "Warranty"}),
    ("medical", r"informe (medico|clinico)|diagnostico|receta medica|medical report", {"es": "Papel médico", "en": "Medical paper"}),
    ("invoice", r"\bfactura(?! simplificada)|\binvoice\b", {"es": "Factura", "en": "Invoice"}),
    ("receipt", r"factura simplificada|\brecibo\b|\breceipt\b|\bticket\b|justificante de (compra|pago)", {"es": "Recibo", "en": "Receipt"}),
    ("notice", r"notificacion|ayuntamiento|ministerio|juzgado|resolucion|expediente", {"es": "Notificación", "en": "Notice"}),
)

_FOOD = set("""aceite aceitunas agua aguacate ajo ajos albahaca almendras arroz atun avena azucar bacalao bacon berenjena bizcocho bolleria brocoli cacao cafe
calabacin calabaza calamares canela carne cebolla cebollas cereales cerveza champinones chocolate chorizo cilantro clara claras coliflor congelados crema
croquetas cuajada curry dorada embutido ensalada entero esparragos especias espinacas filetes flan frambuesas fresas fruta frutos galletas gambas garbanzos
gazpacho granada guisantes harina helado hielo huevo huevos integral jamon judias kiwi laurel leche lechuga legumbres lentejas levadura limon limones lomo
macarrones magdalenas mahonesa maiz mandarina mandarinas mango mantequilla manzana manzanas margarina mayonesa mejillones melocoton melon merluza mermelada
miel mostaza nata naranja naranjas nueces oregano pan panceta papel papas pasta patata patatas pavo pechuga pepino pera peras perejil pescado picada pienso
pimenton pimienta pimiento pimientos pina pistachos pizza platano platanos pollo puerro puerros queso quesos quinoa refresco remolacha rucula sal salchichas
salmon salsa sandia sardinas sepia servilletas soja solomillo sopa tomate tomates tomillo tortilla tortillas trucha tunas turron uvas vainilla verdura verduras
vinagre vino yogur yogures zanahoria zanahorias zumo detergente lejia suavizante lavavajillas champu gel esponja estropajo bolsas basura compresas panales pilas
milk eggs bread butter cheese flour sugar apples bananas onions garlic chicken rice beans coffee tea cereal yogurt tomatoes potatoes carrots oil salt pepper soap
detergent""".split())
_COOK = r"\b(horne[ao]|hornear|bat(ir|e|imos)\b|sofri[ea]|sofreir|coce[rd]|cuec[ea]|hierv[ea]|hervir|mezcla|mezclar|anad(e|ir)|amas[ae]r?|tritura|triturar|reposar|dora(r)?\b|fuego (medio|lento|bajo|alto)|precalienta|remuev[ea]|vierte|bake|simmer|whisk|stir|chop|preheat|boil)"
_QTY = r"(?:^|[\s•\-])(\d+([.,/]\d+)?|media|medio|un|una|½|¼)\s*(kg|gr?|gramos|ml|cl|l|litros?|cucharad(a|ita)s?|tazas?|vasos?|dientes?|pizca|sobres?|hojas?|rebanadas?|cups?|tbsp|tsp|oz)\b"
_DURABLE = r"\b(lavadora|secadora|lavavajillas|nevera|frigorifico|congelador|horno|microondas|vitroceramica|campana|caldera|termo|calentador|taladro|lijadora|sierra|atornillador|amoladora|compresor|televisor|television|smart ?tv|portatil|ordenador|monitor|movil|telefono|tableta|tablet|impresora|escaner|aspirador|aspiradora|cafetera|batidora|robot de cocina|freidora|tostadora|plancha|ventilador|estufa|radiador|deshumidificador|purificador|silla|sillon|sofa|mesa|escritorio|estanteria|armario|cama|colchon|somier|lampara|bicicleta|patinete|camara|objetivo|auriculares|altavoz|barra de sonido|hervidor|exprimidor|licuadora|humidificador|secador|bascula|olla|sarten|cafetera|cepillo electrico|maquina de coser|kettle|toaster|blender|router|teclado|raton|disco duro|reloj|mochila|maleta|consola|mando|proyector|tarjeta grafica|washing machine|fridge|dishwasher|drill|laptop|headphones|vacuum|printer|chair|desk|sofa|mattress|lamp|bicycle|camera|speaker)\b"
_NOT_ITEM = r"\b(total|subtotal|iva|base imponible|transporte|envio|portes|instalacion|montaje|descuento|cuota|potencia|energia|impuesto|recargo|limpieza|empaste|consulta|servicio|mano de obra|pagado|tarjeta|efectivo|cambio|entrega|garantia|prima|consumo|gasoleo|gasolina|alquiler|renta|shipping|discount|tax|vat)\b"
_ROOMS = r"(armario|cajon|cajonera|balda|estante|estanteria|caja|trastero|garaje|pasillo|cocina|salon|dormitorio|bano|despacho|altillo|sotano|desvan|terraza|mueble|mesilla|comoda|perchero|taller|maletero|drawer|shelf|closet|cupboard|garage|attic|basement|box)"
_ASK_VERBS = (r"llamar|llama|escribir a|contestar|responder|preguntar|avisar|pedir|pide|reservar|renovar|devolver(le|les|lo|la)?|recoger|entregar|enviar|mandar(le|les)?|llevar|"
              r"traer|pagar|cancelar|cambiar|arreglar|limpiar|regar|revisar|mirar|buscar|terminar|acabar|preparar|imprimir|firmar|presentar|hacer|quedar con|felicitar|vacunar|sacar|"
              r"investigar|probar|instalar|actualizar|call|email|reply|ask|book|renew|return|pick up|send|pay|cancel|fix|clean|water|check|finish|prepare|print|sign|submit|buy")
_WRITE = (r"\b(escena|capitulo|personaje|protagonista|antagonista|novela|relato|cuento|trama|subtrama|dialogo|narrador|prologo|epilogo|poema|verso|argumento|giro final|"
          r"scene|chapter|character arc|protagonist|villain|novel|short story|plot( twist)?|dialogue|narrator)\b")


@dataclass
class Guess:
    what: str
    score: float
    title: str = ""
    why: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
    kind: str = ""                   # what a paper is: invoice, warranty…
    also: list["Guess"] = field(default_factory=list)

    def label(self) -> dict[str, str]:
        if self.what == "paper" and self.kind:
            return next(l for k, _, l in PAPERS if k == self.kind)
        return WHATS[self.what]


def rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern.replace(" ", r"\s*"), re.M)


_COMPILED: dict[str, re.Pattern[str]] = {}


def has(folded: str, pattern: str) -> Optional[re.Match[str]]:
    found = _COMPILED.get(pattern)
    if found is None:
        found = _COMPILED[pattern] = rx(pattern)
    return found.search(folded)


def count(folded: str, pattern: str) -> int:
    has("", pattern)
    return sum(1 for _ in _COMPILED[pattern].finditer(folded))


def weigh(folded: str, original: str, table: Iterable[tuple[str, float]]) -> tuple[float, list[str]]:
    """``(score, the words found)`` for a table of ``(pattern, weight)``."""
    miss, why = 1.0, []
    for pattern, weight in table:
        hit = has(folded, pattern)
        if hit:
            miss *= 1 - weight
            why.append(" ".join(original[hit.start():hit.end()].split())[:40])
    return 1 - miss, why


# ---- facts ------------------------------------------------------------------------------------------------------------------

_NUMBER = re.compile(r"(?<![\d.,/:])\d{1,3}(?:[. ]\d{3})*(?:,\d{2})(?!\d)|(?<![\d.,/:])\d+[.,]\d{2}(?![\d/:])")
_TOTAL = rx(r"total a pagar|importe a pagar|importe total|total factura|total amount|amount due|total price|precio total|liquido total a percibir|"
            r"(?<!sub)total(?! devengado)|importe de la sancion|prima anual|\bcuota\b|\bimporte\b")
_LABEL_ORDER = ("total a pagar", "importe a pagar", "amount due", "total factura", "importe total", "total amount", "total price", "precio total", "liquido", "total",
                "prima anual", "importe de la sancion", "cuota", "importe")


def amount_of(text: str, folded: str) -> Optional[float]:
    """The total a paper states: the number on the line of its label, or alone on one of the next two."""
    lines, folds = text.split("\n"), folded.split("\n")
    found: list[tuple[int, float]] = []
    for i, line in enumerate(folds):
        label = _TOTAL.search(line)
        if not label:
            continue
        word = " ".join(label.group(0).split())
        order = next((n for n, x in enumerate(_LABEL_ORDER) if x.replace(" ", "") in word.replace(" ", "")), 9)
        values = [money.parse_amount(m.group(0)) for m in _NUMBER.finditer(lines[i][label.end():])]
        if not values:
            for near in lines[i + 1:i + 3]:
                if re.fullmatch(r"[\s€$£]*\d[\d., ]*[\s€$£EURur]*", near):
                    values = [money.parse_amount(m.group(0)) for m in _NUMBER.finditer(near)]
                    break
        if values and values[-1] is not None:
            found.append((order, float(values[-1])))
    if found:
        best = min(o for o, _ in found)
        return max(v for o, v in found if o == best)
    prices = [float(p.amount) for p in money.find_prices(text) if p.amount > 0]
    return max(prices) if prices else None


def currency_of(text: str) -> str:
    codes = [p.currency for p in money.find_prices(text) if p.currency]
    return max(set(codes), key=codes.count) if codes else "EUR"


def dated(text: str, folded: str, today: date) -> dict[str, str]:
    """``{date, due}`` of a paper: when it was issued and when it has to be paid or attended."""
    out: dict[str, str] = {}
    hits = dates.find_dates(text, today=today)
    for role in ("due", "expires", "renewal"):
        hit = next((h for h in hits if h.role == role), None)
        if hit and "due" not in out:
            out["due"] = hit.date.isoformat()
    for h in hits:
        before = folded[max(0, h.start - 70):h.start].split("\n")[-1] if "\n" in folded[max(0, h.start - 70):h.start] else folded[max(0, h.start - 70):h.start]
        if has(before, r"cargo|limite|vencimiento|hasta( el)?\s*$|antes del?|plazo|cita|check.?in|entrada|salida") and "due" not in out:
            out["due"] = h.date.isoformat()
        elif h.role in ("issued", "purchase") and "date" not in out:
            out["date"] = h.date.isoformat()
    if "date" not in out:
        past = [h for h in hits if h.date <= today and h.date.isoformat() != out.get("due") and not h.role]
        if past:
            out["date"] = past[0].date.isoformat()
    return out


_TIME = re.compile(r"\b(?:a las?|at|hora:?|desde las|from)\s*(\d{1,2})(?:[:.h](\d{2}))?\s*(am|pm|h)?\b|\b(\d{1,2}):(\d{2})\b")


def time_of(folded: str) -> str:
    m = _TIME.search(folded)
    if not m:
        return ""
    hour, minute = int(m[1] or m[4]), int(m[2] or m[5] or 0)
    if m[3] == "pm" and hour < 12:
        hour += 12
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else ""


def first_line(text: str) -> str:
    """The line that names a paper: the first one with letters."""
    for line in text.split("\n"):
        clean = " ".join(line.split()).strip(" #*-·|")
        if len(re.sub(r"[^A-Za-zÀ-ÿ]", "", clean)) >= 4:
            return clean[:90]
    return ""


def calm(text: str, *, name: bool = True) -> str:
    """«ELECTRO SALINAS S.L.» as «Electro Salinas S.L.», and an article («name=False») as a sentence. Anything not all in capitals stays."""
    letters = re.sub(r"[^A-Za-zÀ-ÿ]", "", text)
    if len(letters) < 5 or letters != letters.upper() or " " not in text.strip() and len(letters) < 7:
        return text

    def word(m: re.Match[str]) -> str:
        w, first = m[0], not re.search(r"\w", text[:m.start()])
        if re.search(r"\d", w) or re.fullmatch(r"(?:[A-Z]\.){2,}[A-Z]?|S\.?[AL]\.?[UL]?\.?|IVA|NIF|CIF|ITV|USB|LED|TV|HD|IBI|DNI|II|III|IV", w) or not name and not re.search(r"[AEIOUÁÉÍÓÚÜ]", w):
            return w
        if first or name and w.lower() not in ("de", "del", "la", "las", "el", "los", "y", "e", "en", "a", "para", "of", "the", "and"):
            return w[:1] + w[1:].lower()
        return w.lower()
    return re.sub(r"(?:[A-ZÀ-Þ]\.){2,}[A-ZÀ-Þ]?|[\wÀ-ÿ]+", word, text)


def warranty_months(folded: str) -> Optional[int]:
    if not has(folded, r"garanti|warranty"):
        return None
    m = has(folded, r"garanti[a-z]*[^.\n]{0,40}?(\d{1,2}) (ano|mes)") or has(folded, r"(\d{1,2})[ -](year|month) warranty")
    if not m:
        return None
    return int(m.group(1)) * (12 if m.group(2) in ("ano", "year") else 1)


def item_of(text: str, folded: str) -> str:
    """The lasting thing a receipt or a warranty is about; empty when it is about nothing one keeps."""
    lines, folds = [" ".join(x.split()) for x in text.split("\n")], folded.split("\n")
    for i, line in enumerate(folds):
        m = has(line, r"^\W*(producto|articulo|modelo|aparato|product|item)\s*[:.]\s*(.{3,})$")
        if m:
            return _clean_item(lines[i].split(":", 1)[-1])
    for i, line in enumerate(folds):
        if has(line, r"^\W*(n.{0,3} de serie|numero de serie|s/n|serial)") and i:
            for back in range(i - 1, max(-1, i - 4), -1):
                if len(re.sub(r"[^a-z]", "", folds[back])) >= 4 and not has(folds[back], _NOT_ITEM):
                    return _clean_item(lines[back])
    for i, line in enumerate(folds):
        if has(line, _DURABLE) and not has(line, _NOT_ITEM) and len(line) < 90:
            return _clean_item(lines[i])
    return ""


def _clean_item(line: str) -> str:
    line = re.sub(r"\s+[\d.]+,\d{2}\s*(€|eur)?\s*$", "", line, flags=re.I)
    return re.sub(r"^\s*\d+\s*(x|uds?\.?)\s+", "", line, flags=re.I).strip(" .:;,-€")[:120]


# ---- contacts ----------------------------------------------------------------------------------------------------------------

_MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<![\w.,/-])(\+?\d[\d ().-]{7,16}\d)(?![\w,/-])")
_NAME = re.compile(r"^(?:(?:D|Dª|Dña|Dr|Dra|Sr|Sra|Mr|Ms|Mrs)\.?\s+)?[A-ZÁÉÍÓÚÑ][\w'’áéíóúñü-]+(?:\s+(?:de|del|la|los|y|van|von))*(?:\s+[A-ZÁÉÍÓÚÑ][\w'’áéíóúñü-]+){1,3}$")


def phones(text: str) -> list[str]:
    out = []
    for m in _PHONE.finditer(text):
        digits = re.sub(r"\D", "", m.group(1))
        if 9 <= len(digits) <= 13 and not re.search(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", m.group(1)):
            out.append(" ".join(m.group(1).split()))
    return list(dict.fromkeys(out))


def contact_of(text: str) -> dict[str, Any]:
    parts = [p.strip(" .;·|") for p in re.split(r"[\n,;|]|\s[-–·]\s|(?<=[a-zà-ÿ]):\s", text) if p.strip(" .;·|")]
    parts = [q.strip(" .;·|") for p in parts for q in ([_MAIL.sub("", _PHONE.sub("", p)), *_MAIL.findall(p), *phones(p)] if len(p.split()) > 3 else [p]) if q.strip(" .;·|")]
    mails, tel = list(dict.fromkeys(m.group(0).rstrip(".") for m in _MAIL.finditer(text))), phones(text)
    out: dict[str, Any] = {"name": "", "phones": tel, "emails": mails}
    rest = []
    for p in parts:
        bare = re.sub(r"^\W*(tel[eé]?fono|tel|m[oó]vil|phone|mobile|e-?mail|correo)\W*", "", p, flags=re.I)
        if _MAIL.search(p) or phones(bare) or not bare:
            continue
        if not out["name"] and _NAME.match(p):
            out["name"] = p
        elif re.search(r"\b(www\.|https?://)", p):
            out["url"] = p
        elif re.match(r"(?i)(c/|calle|av\.?|avda|avenida|plaza|pza|paseo|rua|street|road)\b", p):
            out["address"] = p
        else:
            rest.append(p)
    if rest:
        company = next((p for p in rest if re.search(r"(?i)\b(taller|cl[ií]nica|estudio|empresa|bar|restaurante|asesor[ií]a|s\.?l\.?|s\.?a\.?|ltd|inc)\b", p)), "")
        role = next((p for p in rest if p != company and len(p.split()) <= 6 and not re.search(r"\d", p)), "")
        out.update({k: v for k, v in (("company", company), ("role", role)) if v})
        notes = [p for p in rest if p not in (company, role)]
        if notes:
            out["notes"] = ", ".join(notes)[:400]
    return out


# ---- tables of evidence ------------------------------------------------------------------------------------------------------

_PAPER = (
    (r"\bfactura(?! simplificada)|\binvoice\b", .45), (r"factura simplificada|\brecibo\b|\breceipt\b|justificante de (compra|pago)", .4),
    (r"\b(nif|cif|vat number|tax id)\b", .3), (r"base imponible|\biva\b|\bvat\b|\birpf\b", .3), (r"total a pagar|importe a pagar|amount due|total factura", .35),
    (r"fecha (limite|de vencimiento|de cargo)|plazo de (ingreso|pago)|due date|payment due", .35), (r"\bpoliza|\btomador|policyholder", .5), (r"coberturas|condiciones (particulares|generales)|renovacion automatica|terms and conditions", .4),
    (r"contrato de|arrendador|arrendatari|\bclausula|landlord|tenant|this agreement", .55),
    (r"ayuntamiento|agencia tributaria|ministerio|juzgado|notificacion|sancion|denuncia|impuesto sobre|recargo de apremio|alegaciones", .5),
    (r"certificado de|garantia legal|\bgarantizado|\bwarranty\b", .4), (r"recibo de salarios|\bnomina\b|devengado|liquido (total )?a percibir|salario base|payslip", .7),
    (r"informe (medico|clinico)|justificante de|centro de salud|\bpaciente\b|diagnostico", .45),
    (r"numero de (serie|contrato|poliza|cuenta|expediente|referencia)|n.{0,2} (de )?factura|referencia catastral|n.{0,2} de serie", .3),
    (r"\btotal\b", .12), (r"titular|domiciliad|periodo de (facturacion|liquidacion)", .25),
)
_SHIPMENT = (
    (r"numero de seguimiento|n.{0,2} de (seguimiento|envio)|localizador de envio|tracking (number|no|code)", .5), (r"en camino|ha salido|en reparto|on its way|has shipped|out for delivery", .4),
    (r"tu (pedido|paquete|envio)|your (order|parcel|package)", .3), (r"entrega (estimada|prevista)|llega (el|manana|hoy)|estimated delivery|arriving", .3),
    (r"transportista|mensajeria|repartidor|courier|punto de recogida", .25),
)
_TRIP = (
    (r"\b(vuelo|flight) [a-z]{2} ?\d{2,4}|\bvuelo\b|\bflight\b", .4), (r"tarjeta de embarque|boarding pass|puerta de embarque|facturacion abre|check.?in online", .4),
    (r"localizador|booking (number|reference|code)|codigo de reserva|n.{0,2} de reserva", .35), (r"check.?in\b|check.?out\b|\d+ noches?\b|\d+ nights?\b", .4),
    (r"\bhotel\b|hostal|apartamento|\broom\b|habitacion", .3), (r"\basiento\b|\bpasajero|\bpassenger|\bseat\b|\bcoche \d+", .3), (r"\btren\b|\btrain\b|\bferry\b|estacion de origen", .3),
    (r"reserva (confirmada|esta confirmada)|confirmacion de reserva|booking is confirmed", .35), (r"\bsalida\b.{0,60}\bllegada\b|departure|arrival", .2),
)
_EVENT = (r"\b(quedamos|quedar|cita|reunion|junta|cena|comida|boda|cumpleanos|concierto|dentista|medico|pediatra|veterinario|peluqueria|entrevista|clase|examen|partido|obra|"
          r"revision|itv|meeting|appointment|dinner|lunch|wedding|birthday|concert|dentist|doctor|interview|exam)\b")


# ---- the sorter --------------------------------------------------------------------------------------------------------------------

def sort(r: Any, *, today: Optional[date] = None, names: Iterable[str] = ()) -> list[Guess]:
    """The guesses for a reading, the best first, one per kind. ``names``: the characters and works the person writes about."""
    today = today or date.today()
    rows: list[Guess] = []
    if r.form == "url":
        rows = _url(r, today)
    elif r.form == "text":
        rows = _words(r, today, names)
    elif r.form in ("image", "document"):
        rows = _document(r, today, names)
    elif r.form in ("audio", "video"):
        rows = _sound(r, today, names)
    else:
        rows = _file(r, today)
    best: dict[str, Guess] = {}
    for g in rows:
        g.score = round(max(0.0, min(0.99, g.score)), 3)
        if g.score >= 0.05 and (g.what not in best or best[g.what].score < g.score):
            best[g.what] = g
    out = sorted(best.values(), key=lambda g: -g.score)
    for g in out:
        g.title = g.title or r.title or first_line(r.text) or r.name or g.label()["es"]
        for one in (g, *g.also):                                         # a till shouts: names are kept as people write them
            one.title = calm(one.title, name=one.what != "item")
            one.data.update({k: calm(one.data[k], name=k == "merchant") for k in ("merchant", "name") if isinstance(one.data.get(k), str)})
    return out


def _file(r: Any, today: date) -> list[Guess]:
    kind, _, fmt = r.type.partition("/")
    title = r.title or re.sub(r"[_-]+", " ", re.sub(r"\.\w{1,5}$", "", r.name)).strip()
    if kind in ("mesh", "print"):
        return [Guess("model3d", .97, title, [fmt.upper()])]
    if kind == "contact":
        return [Guess("contact", .97, r.facts.get("name") or title, ["VCF"], {"vcf": True, "name": r.facts.get("name") or ""})]
    if kind == "deadline":
        return [Guess("reminder", .95, r.facts.get("title") or title, ["ICS"], {"ics": True, "due": r.facts.get("due") or "", "time": r.facts.get("time") or ""})]
    if kind == "place":
        return [Guess("trip", .5, title, [fmt.upper()]), Guess("file", .4, title)]
    if kind == "table":
        head, columns = fold(r.text[:3000].split("\n")[0]), r.facts.get("columns") or 0
        if has(head, r"importe|amount|cargo|debe") and has(head, r"fecha|date") and has(head, r"saldo|concepto|balance|descri|movimiento"):
            return [Guess("statement", .92, title, [r.text.split("\n")[0][:60]]), Guess("table", .4, title)]
        if has(head, r"anverso|reverso|pregunta|respuesta|\bfront\b|\bback\b|question|answer|termino|definicion") or columns == 2 and r.facts.get("rows", 0) >= 3 and not re.search(r"\d", r.text[:400]):
            return [Guess("cards", .85, title, [r.text.split("\n")[0][:60]]), Guess("table", .4, title)]
        return [Guess("table", .8, title)]
    if kind == "deck":
        return [Guess("book", .7, title), Guess("file", .4, title)]
    return [Guess("file", .5, title)]


def _sound(r: Any, today: date, names: Iterable[str]) -> list[Guess]:
    seconds = float(r.facts.get("seconds") or 0)
    if r.form == "video":
        return [Guess("video", .75, r.title), Guess("recording", .45, r.title)]
    if not r.text:
        return [Guess("recording", .6 if seconds >= 240 else .45, r.title, data={"seconds": seconds})]
    if seconds >= 240:
        return [Guess("recording", .9, r.title, data={"seconds": seconds}), Guess("note", .35)]
    rows = _words(r, today, names)                                       # a voice note is what it says
    rows.append(Guess("recording", .35, r.title, data={"seconds": seconds}))
    return rows


def _url(r: Any, today: date) -> list[Guess]:
    page, types, url = r.page or {}, set((r.page or {}).get("types") or ()), r.url
    words, folded = r.note, fold(r.note)
    title = page.get("title") or ""
    rows = [Guess("page", .8, title or url, [page.get("site") or ""])]
    parcel = tracking.from_url(url)
    if parcel:
        rows.append(Guess("shipment", .95, tracking.carrier_name(parcel.carrier) + " " + parcel.number, [parcel.number], {"number": parcel.number, "carrier": parcel.carrier}))
    if "recipe" in types:
        rows.append(Guess("recipe", .95, title, ["Recipe"], {"structured": True}))
    elif r.text:
        cooked = _recipe(r.text, fold(r.text))
        if cooked >= .7:
            rows.append(Guess("recipe", cooked, title))
    shop = merchants.lookup(url) or {}
    if types & {"product", "productgroup"} or page.get("og_type", "").startswith("product") or page.get("price"):
        rows.append(Guess("watch", .72, title, [str(page.get("price") or "")], {"price": page.get("price"), "currency": page.get("currency") or "EUR"}))
    elif shop.get("category") in ("shop", "shops", "shopping", "marketplace", "electronics", "retail"):
        rows.append(Guess("watch", .5, title, [shop.get("display") or ""]))
    when = page.get("starts") or ""
    if when:
        rows.append(Guess("reminder", .86 if when[:10] >= today.isoformat() else .2, title, [when[:10]], {"due": when[:10], "time": when[11:16], "place": page.get("place") or "", "url": url, "event": True}))
    if types & {"videogame"} or page.get("kind") == "game":
        rows.append(Guess("game", .9, _shop_title(page.get("name") or title), ["VideoGame"]))
    if folded:
        if has(folded, r"baj[ae] de precio|avisa(me)? (si|cuando)|vigila|oferta|precio|cuando baje|en stock"):
            rows.append(Guess("watch", .85, title, [words[:40]], {"price": page.get("price")}))
        if has(folded, r"\breceta|cocinar|para cenar"):
            rows.append(Guess("recipe", .85, title, [words[:40]]))
        if has(folded, r"\bleer|para luego|articulo|interesante"):
            rows.append(Guess("page", .9, title, [words[:40]]))
    top = max((g.score for g in rows if g.what != "page"), default=0)
    if top >= .85 and not has(folded, r"\bleer|para luego"):
        rows[0].score = .55
    elif top >= .6:
        rows[0].score = .7
    return rows


def _shop_title(title: str) -> str:
    return re.sub(r"\s+(en|on|in|\||-|–)\s+[\w ]{3,20}$", "", title).strip() or title


def _recipe(text: str, folded: str) -> float:
    miss = 1.0
    if has(folded, r"^\W*ingredient(e|es|s)\b"):
        miss *= .45
    if has(folded, r"^\W*(preparacion|elaboracion|instrucciones|pasos|modo de hacerlo|method|directions|instructions)\b"):
        miss *= .55
    quantities, verbs = len(re.findall(_QTY, folded, re.M)), count(folded, _COOK)
    miss *= .5 if quantities >= 3 else .8 if quantities else 1
    miss *= .5 if verbs >= 3 else .7 if verbs else 1
    miss *= .7 if has(folded, r"para \d+ (personas|raciones)|\d+ servings|serves \d+") else 1
    miss *= .75 if sum(w in _FOOD for w in re.findall(r"[a-z]{3,}", folded)) >= 4 else 1
    return 1 - miss


def _prices_in_lines(folded: str) -> int:
    return max(sum(1 for line in folded.split("\n") if re.search(r"[a-z]{3,}.*\s\d{1,4}[.,]\d{2}\s*(€|eur|[ab])?\s*$", line)), len(_NUMBER.findall(folded)) - 2)


def _document(r: Any, today: date, names: Iterable[str]) -> list[Guess]:
    """A photo, a screenshot, a scan or a document: by its words when it has them."""
    text, folded, facts = r.text, fold(r.text), r.facts
    words = re.findall(r"[a-z]{2,}", folded)
    shot, picture = bool(facts.get("screenshot")), r.form == "image"
    rows: list[Guess] = []
    if picture and shot:
        rows.append(Guess("screenshot", .8 if len(words) < 12 else .55, r.title or r.name, [str(facts.get("size") or "")]))
    if picture and len(words) < 4 and not shot:
        outside = facts.get("gps") or facts.get("landscape")
        rows.append(Guess("photo", .8 if outside else .5, r.title or r.name, ["GPS"] if facts.get("gps") else []))
        rows.append(Guess("item", .2 if outside else .48, r.title or "", data={"photo": True}))
        return rows
    if picture and not shot and len(words) < 12:
        rows.append(Guess("photo", .3, r.title or r.name))
    if picture and not shot and len(words) < 12:
        rows.append(Guess("item", .42, first_line(text), data={"photo": True, "name": " ".join(text.split())[:120]}))
        rows.append(Guess("note", .4, first_line(text)))
    data: dict[str, Any] = {**dated(text, folded, today)}
    amount = amount_of(text, folded)
    if amount is not None:
        data.update(amount=amount, currency=currency_of(text))
    parcels = tracking.find(text)
    trip, trip_why = weigh(folded, text, _TRIP)
    ship, ship_why = weigh(folded, text, _SHIPMENT)
    if parcels:
        ship = 1 - (1 - ship) * .35
        rows.append(Guess("shipment", ship, tracking.carrier_name(parcels[0].carrier) + " " + parcels[0].number, ship_why + [parcels[0].number], {"number": parcels[0].number}))
    elif ship >= .5:
        rows.append(Guess("shipment", ship * .85, first_line(text), ship_why))
    if trip >= .5:
        rows.append(Guess("trip", trip, first_line(text), trip_why))
    cooked = _recipe(text, folded)
    if cooked >= .5:
        rows.append(Guess("recipe", cooked, _recipe_title(text)))
    food = [w for w in words if w in _FOOD]
    priced = _prices_in_lines(folded)
    if len(set(food)) >= 3 and has(folded, r"\btotal\b") and priced >= 3 and cooked < .6:
        rows.append(Guess("ticket", min(.95, .55 + .07 * len(set(food)) + .02 * priced), first_line(text), sorted(set(food))[:4], dict(data)))
    paper, why = weigh(folded, text, _PAPER)
    kind = next((k for k, pattern, _ in PAPERS if has(folded, pattern)), "")
    if shot:
        paper *= .6
    if any(g.what == "ticket" and g.score > .7 for g in rows):
        paper *= .55
    till = not kind and amount is not None and len(words) < 70 and priced >= 2 and has(folded, r"\btotal\b") and cooked < .6 and max(trip, ship) < .5
    if till:                                                             # lines with their price and a total: a till slip, whatever it calls itself
        kind, paper, why = "receipt", max(paper, .74 if picture and not shot else .5), why or ["TOTAL"]
    if picture and not shot and kind and len(words) >= 12:
        paper = max(paper, .74)                                          # a photographed paper that says what it is
    if paper >= .3:
        rows.append(Guess("paper", paper, first_line(text), why, dict(data), kind))
    card = contact_of(text)
    if (card["phones"] or card["emails"]) and card["name"] and len(words) < 45 and max(paper, ship, trip) < .5:
        rows.append(Guess("contact", .6 + (.15 if card["emails"] else 0) + (.12 if card["phones"] else 0) + (.05 if card.get("role") else 0), card["name"], card["phones"][:1] + card["emails"][:1], card))
    if shot or len(words) < 60:
        said = _when(text, folded, today)
        if said and said["due"] >= today.isoformat() and paper < .45 and (shot or not kind) and not page_like_shop(folded) and trip < .5 and ship < .5:
            rows.append(Guess("reminder", .78 if has(folded, _EVENT) else .5, _event_title(text, r.title), [said["due"]], said))
    if shot and page_like_shop(folded):
        price = next((float(p.amount) for p in money.find_prices(text) if p.amount > 0), None)
        rows.append(Guess("watch", .6, _product_line(text), ["precio"], {"price": price, "name": _product_line(text)}))
    if not picture and len(words) >= 250 and paper < .75:
        rows.append(Guess("book", .8 if len(words) > 900 else .6, r.title or first_line(text)))
    if not picture and r.type == "document/epub":
        rows.append(Guess("book", .95, r.title))
    if picture and not shot and len(words) >= 12 and not any(g.score >= .5 for g in rows):
        rows.append(Guess("paper", .55, first_line(text), [], dict(data), kind))
    if not rows or max(g.score for g in rows) < .45:
        rows.append(Guess("note", .45, first_line(text)) if picture else Guess("book", .5, r.title or first_line(text)))
    if shot and any(g.score >= .55 for g in rows if g.what != "screenshot"):
        rows[0].score = .35                                              # what it says is worth more than the picture
    for g in rows:
        g.also = _second(g, text, folded, data, today)
    return rows


def page_like_shop(folded: str) -> bool:
    return bool(has(folded, r"anadir (al|a la) (carrito|cesta)|comprar ya|add to (cart|basket)|buy now|envio gratis"))


def _product_line(text: str) -> str:
    lines = [" ".join(x.split()) for x in text.split("\n")]
    at = next((i for i, x in enumerate(lines) if money.find_prices(x)), len(lines))
    named = [x for x in lines[:at] if len(re.sub(r"[^A-Za-zÀ-ÿ]", "", x)) >= 8 and not re.search(r"(?i)valoraci|reviews|opiniones|\bde 5\b", x)]
    return (max(named, key=len) if named else "")[:120]


def _recipe_title(text: str) -> str:
    for line in text.split("\n"):
        clean = " ".join(line.split()).strip(" #*-")
        if len(clean) >= 5 and not has(fold(clean), r"^(recetas?|ingredientes|para \d+|preparacion|elaboracion)\b") and not re.search(r"\d{1,2}:\d{2}|%", clean):
            return clean[:90]
    return first_line(text)


def _second(g: Guess, text: str, folded: str, data: dict[str, Any], today: date) -> list[Guess]:
    """The other things the same entry gives: the expense of a receipt, the object of a warranty, the day of an appointment."""
    out: list[Guess] = []
    if g.what == "ticket" and data.get("amount"):
        out.append(Guess("expense", .7, g.title, data={**_expense(g, text, data), "paid": True}))
    if g.what == "paper":
        if g.kind in ("invoice", "receipt", "tax", "fine", "insurance") and data.get("amount"):
            paid = bool(has(folded, r"\bpagado|pago con tarjeta|pagada|\btarjeta \*|\bpaid\b|en efectivo")) or g.kind == "receipt"
            out.append(Guess("expense", .75 if paid else .45, g.title, data={**_expense(g, text, data), "paid": paid}))
        months, named = warranty_months(folded), item_of(text, folded)
        if named and g.kind in ("invoice", "receipt", "warranty") and (months or has(folded, _DURABLE) or has(folded, r"de serie|serial")):
            shop = g.title if g.kind != "warranty" else _labelled(text, folded, r"^\W*(establecimiento|vendedor|tienda|comercio|dealer|store)\s*:")
            out.append(Guess("item", .8 if months or g.kind == "warranty" else .55, named, data={"name": named, "price": _price_of(named, text) or (data.get("amount") if g.kind == "receipt" else None), "currency": data.get("currency"),
                                                                                                "merchant": shop, "date": data.get("date") or "", "warranty_months": months}))
        if g.kind in ("appointment", "medical") and data.get("due"):
            place = first_line(text)
            out.append(Guess("reminder", .8, _labelled(text, folded, r"^\W*(consulta|especialidad|servicio|motivo)\s*:") or place, data={"due": data["due"], "time": time_of(folded), "place": place}))
    return out


def _labelled(text: str, folded: str, pattern: str) -> str:
    lines = text.split("\n")
    for i, line in enumerate(folded.split("\n")):
        if has(line, pattern) and ":" in lines[i]:
            return lines[i].split(":", 1)[1].strip()[:90]
    return ""


def _price_of(name: str, text: str) -> Optional[float]:
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if name[:24] and name[:24] in " ".join(line.split()):
            after = lines[i + 1] if i + 1 < len(lines) and re.fullmatch(r"[\s€]*[\d.,]+[\s€EURur]*", lines[i + 1]) else ""
            found = _NUMBER.findall(line) or _NUMBER.findall(after)          # a photo reads the price column line by line
            return float(money.parse_amount(found[-1])) if found else None
    return None


def _expense(g: Guess, text: str, data: dict[str, Any]) -> dict[str, Any]:
    out = {"merchant": g.title, "amount": data["amount"], "currency": data.get("currency") or "EUR"}
    out.update({k: data[k] for k in ("date", "due") if data.get(k)})
    return out


def _when(text: str, folded: str, today: date) -> Optional[dict[str, Any]]:
    """The day a sentence names, with its time when it says one."""
    due = dates.parse_due(text, today=today) or _month_end(folded, today) or next((h.date for h in dates.find_dates(text, today=today) if h.date >= today), None)
    if due is None:
        due = _weekday(folded, today)
    if due is None or due < today - timedelta(days=1):
        return None
    return {"due": due.isoformat(), "time": _hour(text, today) or time_of(folded)}


def _spoken(text: str, today: date) -> dict[str, Any]:
    """What :func:`dates.parse_when` reads of a short sentence, as if it were said that morning."""
    try:
        return (dates.parse_when(text, now=datetime.combine(today, datetime.min.time()).replace(hour=9)) if len(text) < 400 else None) or {}
    except (ValueError, OverflowError):
        return {}


def _hour(text: str, today: date) -> str:
    """«a las cinco y media de la tarde»: 17:30. Empty when only the part of the day was said."""
    said = _spoken(text, today)
    return str(said["at"])[11:16] if said and not said.get("all_day") and not said.get("part") else ""


_WHEN = re.compile(r"(?i)[\s,]*(?<!\w)(?:(?:para |antes d)?(?:el |del |este |próximo |on |by |next )?(?:pasado mañana|mañana|hoy|esta tarde|esta noche|tomorrow|today|tonight|"
                   r"(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo|monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:\s+(?:d[ií]a\s+)?\d{1,2})?(?:\s+de\s+[a-zé]+)?)|"
                   r"(?:antes )?(?:el |del |on |by )?(?:d[ií]a )?\d{1,2}(?: de|/)\s?(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre|\d{1,2})(?:(?: de|/)\s?\d{2,4})?|"
                   r"(?:a las|at) \d{1,2}(?:[:.h]\d{0,2})?\s?(?:h|am|pm)?|\d{1,2}:\d{2}\s?h?)(?!\w)")


def bare(text: str, today: Optional[date] = None) -> str:
    """A reminder without the words of its day, which are wrong the day after: «mañana a las 10:30 dentista» is «Dentista»."""
    said = _spoken(text, today) if today else {}
    left = " ".join(_WHEN.sub(" ", said.get("rest") or text).split()).strip(" ,.;:-")
    left = re.sub(r"(?i)\s+(antes|para|el|del|a|on|by)$", "", left)
    kept = left if len(re.sub(r"\W", "", left)) >= 4 else text.strip()
    return kept[:1].upper() + kept[1:]


def _month_end(folded: str, today: date) -> Optional[date]:
    """«antes de que acabe enero», «a finales de marzo»: the last day of that month."""
    m = re.search(r"\b(?:acab[ea]|termin[ea]|finales de|final de|fin de|end of)\s+(?:de\s+)?([a-z]{3,10})\b", folded)
    month = dates.month_number(m[1]) if m else None
    if not month:
        return None
    first = date(today.year + (month < today.month), month, 1)
    return (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def _weekday(folded: str, today: date) -> Optional[date]:
    m = re.search(r"\b(lunes|martes|miercoles|jueves|viernes|sabado|domingo|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b(?:\s+(\d{1,2})\b(?![:.]))?", folded)
    if not m:
        return None
    day = next(n for n in range(7) if m[1] in (("lunes", "monday"), ("martes", "tuesday"), ("miercoles", "wednesday"), ("jueves", "thursday"), ("viernes", "friday"), ("sabado", "saturday"), ("domingo", "sunday"))[n])
    if m[2]:                                                             # «sábado 26»: the next day that is both
        for ahead in range(0, 370):
            d = today + timedelta(days=ahead)
            if d.day == int(m[2]) and d.weekday() == day:
                return d
    return today + timedelta(days=(day - today.weekday()) % 7 or 7)


def _event_title(text: str, title: str) -> str:
    lines = [" ".join(x.split()) for x in text.split("\n") if len(x.split()) >= 2]
    said = next((x for x in lines if has(fold(x), _EVENT)), lines[0] if lines else "")
    return (said or title)[:120]


# ---- sentences ----------------------------------------------------------------------------------------------------------------------

_LEAD = r"^\W*(por favor,?\s*)?(recuerdame|acuerdate de|recordar(me)?|que no se me olvide|no olvidar|no olvides|tengo que|hay que|tenemos que|apunta(me)?( que)?|anota(me)?( que)?|remind me to|remember to|i have to|don.?t forget to)\b[:,]?\s*(de |que |a )?"


def _words(r: Any, today: date, names: Iterable[str]) -> list[Guess]:
    text = r.text.strip()
    folded = fold(text)
    words = re.findall(r"[a-z0-9]{2,}", folded)
    lines = [x.strip() for x in text.split("\n") if x.strip()]
    if len(words) >= 25 or len(lines) >= 6:
        rows = [g for g in _document(r, today, names) if g.what not in ("book",)]
    else:
        rows = []
        parcels = tracking.find(text)
        if parcels:
            rows.append(Guess("shipment", .9 if len(words) > 2 else .8, tracking.carrier_name(parcels[0].carrier) + " " + parcels[0].number, [parcels[0].number], {"number": parcels[0].number}))
        card = contact_of(text)
        if card["phones"] or card["emails"]:
            rows.append(Guess("contact", (.84 if card["name"] else .45) + (.08 if card["phones"] and card["emails"] else 0), card["name"] or text[:60], card["phones"][:1] + card["emails"][:1], card))
        cooked = _recipe(text, folded)
        if cooked >= .6:
            rows.append(Guess("recipe", cooked, _recipe_title(text).split(":")[0]))
    said = _when(text, folded, today)
    lead = has(folded, _LEAD)
    body = text[lead.end():].strip() if lead else text
    todo = has(fold(body), r"^\W*(" + _ASK_VERBS.replace(" ", r"\s+") + r")\b") or \
        (re.match(r"\W*(?!lugar|hogar|mujer|ayer|taller|bar |mar |azucar)[a-z]{2,}[aei]r(?:le|les|lo|la|los|las|me|nos)?\s+\S+\s+\S+", fold(body)) if len(words) <= 16 else None)
    short = len(words) <= 30
    # shopping
    bought = has(fold(body), r"^\W*(comprar|compra|hace falta|hacen falta|falta|faltan|buy|need|lista de la compra)\b:?")
    pieces = [p.strip(" -•*·.") for p in re.split(r"\n|,|;|\by\b|\be\b|\band\b", fold(body)[bought.end():] if bought else fold(body)) if p.strip(" -•*·.")]
    food = sum(1 for p in pieces if any(w in _FOOD for w in re.findall(r"[a-z]{2,}", p)))
    brief = bool(pieces) and all(len(p.split()) <= 6 for p in pieces)
    if brief and pieces and _recipe(text, folded) < .55:
        share = food / len(pieces)
        if bought and food:
            rows.append(Guess("shopping", .7 + .25 * share, body[:60], [bought.group(0).strip()], {"lines": len(pieces)}))
        elif len(pieces) >= 3 and share >= .5:
            rows.append(Guess("shopping", .55 + .3 * share, ", ".join(pieces[:3]), pieces[:3], {"lines": len(pieces)}))
        elif bought:
            rows.append(Guess("shopping", .5, body[:60], [bought.group(0).strip()], {"lines": len(pieces)}))
            rows.append(Guess("reminder", .52, body[:120], [], said or {}))
    # reminders
    if short:
        score = 0.0
        if lead:
            score = .82
        if todo:
            score = max(score, .55)
        if said:
            score = 1 - (1 - score) * (.35 if has(folded, _EVENT) or todo or lead else .6)
        elif has(folded, _EVENT) and time_of(folded):
            score = max(score, .6)
        if score >= .3 and not (bought and food):
            title = bare(body, today) if said else body[:1].upper() + body[1:]
            rows.append(Guess("reminder", score, title[:160], [x for x in ((said or {}).get("due"), lead and lead.group(0).strip()) if x], said or {}))
    # money said in a sentence
    paid = has(folded, r"\b(he pagado|pague|me ha costado|me costo|he gastado|gaste|cobr(e|ado)|i paid|i spent|cost me)\b|^\W*(pagad[oa]|gastad[oa]|paid|spent)\b")
    cost = money.find_prices(text) or [None]
    slip = re.fullmatch(r"\s*([^\d\n]{3,40}?)[\s:,]+(\d{1,4}[.,]\d{2}|\d{1,4}(?:[.,]\d{1,2})?\s*(?:€|euros?|eur))\s*", text, re.I) if len(words) <= 7 and not paid else None
    if slip and not has(folded, r"precio|cuesta|vale|baj[ae]|presupuesto|mide|pesa"):                 # «taxi 14,20»
        value, name = money.parse_amount(re.sub(r"[^\d.,]", "", slip[2])), " ".join(slip[1].split())
        if value:
            rows.append(Guess("expense", .76, name[:1].upper() + name[1:], [slip[2].strip()], {"amount": float(value), "currency": currency_of(text), "date": today.isoformat(),
                                                                                                "merchant": name[:1].upper() + name[1:], "concept": text[:200], "paid": True}))
    if short and paid:
        value = float(cost[0].amount) if cost[0] else next((float(money.parse_amount(m)) for m in re.findall(r"\d+(?:[.,]\d{1,2})?", text) if money.parse_amount(m)), None)
        if value:
            about = has(folded, r"\b(?:del?|por|en|para|on|for)\s+(?:el |la |los |las |un |una |the |a )?([a-z][^.,;]{2,50})")
            rest = re.search(r"\d+(?:[.,]\d{1,2})?\s*(?:€|euros?\b|eur\b|pavos\b)?\s*(?:(?:del?|por|en|para|on|for|at)\s+)?(?:(?:el|la|los|las|un|una|the|a)\s+)?([^\W\d_][^.,;\n]{2,80})$", text, re.I)
            of = (rest[1] if rest else text[about.start(1):about.end(1)] if about else "").strip()[:80]
            of = of[:1].upper() + of[1:]
            rows.append(Guess("expense", .88, of or text[:1].upper() + text[1:80], [paid.group(0)],
                              {"amount": value, "currency": currency_of(text), "date": today.isoformat(), "merchant": of, "concept": text[:200], "paid": True}))
    # where something is
    kept = has(folded, r"\b(esta|estan|lo he dejado|la he dejado|los he dejado|he dejado|he guardado|he metido|guarde|deje|is in|are in|i put|i left)\b[^.]{0,30}?\b(en|dentro de|detras de|debajo de|encima de|in|on|under|behind)\b (?:el |la |los |las |un |una |del |the )?([^.\n]{3,80})")
    if short and kept and not todo:
        place = text[kept.start(3):kept.end(3)].strip()
        thing = re.sub(r"(?i)^(el|la|los|las|mi|mis|un|una|the|my)\s+", "", text[:kept.start()].strip(" ,.:")).strip()
        keeper = bool(re.search(r"\b" + _ROOMS + r"\b", fold(place)))
        durable = bool(has(fold(thing), _DURABLE)) or bool(re.search(r"dejado|guardado|metido|guarde|deje|put|left", kept.group(1)))
        if thing and len(thing.split()) <= 5 and keeper:
            rows.append(Guess("item", .72 if durable else .5, thing[:1].upper() + thing[1:], [place[:40]], {"name": thing[:1].upper() + thing[1:], "place": place, "note": text[:300]}))
        rows.append(Guess("note", .6, text[:80], [kept.group(1)]))
    # writing
    idea, why = weigh(folded, text, ((_WRITE, .7), (r"\bcap(itulo)?\.? ?\d{1,3}\b", .5), (r"^\W*titulos? (para|de|del)\b", .4), (r"^\W*(idea|escena|dialogo)\s*:", .5), (r"^\s*[—–]\s*[¿¡]?[a-z]", .6), (r"\bidea (para|de)\b", .35)))
    known = next((n for n in names if len(n) >= 3 and re.search(r"(?<!\w)" + re.escape(fold(n)) + r"(?!\w)", folded)), None)
    if known:
        idea = 1 - (1 - idea) * .5
        why.append(known)
    if idea >= .3:
        rows.append(Guess("idea", idea if len(words) >= 4 else idea * .6, text[:80], why))
        for g in rows:
            if g.what in ("reminder", "note") and idea >= .6:
                g.score *= .6
    # a quotation
    q = re.match(r"^\s*[«“\"](.{15,800}?)[»”\"][\s,.—–-]*(.{0,120})$", text, re.S)
    if q:
        rows.append(Guess("quote", .82 if q[2].strip() else .6, q[1][:80], [q[2].strip()[:40]], {"text": q[1].strip(), "source": q[2].strip()}))
        for g in rows:
            if g.what in ("reminder", "idea", "item"):
                g.score *= .5
    if short:
        other = max((g.score for g in rows), default=0)
        rows.append(Guess("note", (.5 if len(words) >= 5 else .3) if other >= .5 else (.55 if len(words) >= 5 else .34), text[:80]))
        if len(words) < 5 and other < .5:
            rows += [Guess("idea", .26, text[:80]), Guess("reminder", max(.24, 0), text[:80], [], said or {})]
    elif not rows or max(g.score for g in rows) < .45:
        rows.append(Guess("note", .55, r.title or first_line(text)))
    return rows


# ---- what to do with the guesses ----------------------------------------------------------------------------------------------------------

SURE = 0.72
CLEAR = 0.12


def _lead(rows: list[Guess]) -> float:
    """How far the first guess is from the next one that says something (a plain note is what is left, not a rival)."""
    return rows[0].score - next((g.score for g in rows[1:] if g.what != "note"), 0.0)


def certain(rows: list[Guess]) -> bool:
    """Likely and well ahead of the second: what may go by itself once the person has said yes a few times."""
    return bool(rows) and rows[0].score >= SURE and (_lead(rows) >= CLEAR or rows[0].score >= .9)


def settled(rows: list[Guess]) -> bool:
    """Good enough to show one proposal with nothing to ask."""
    return certain(rows) or (bool(rows) and rows[0].score >= .5 and _lead(rows) >= .2 and not (rows[0].what == "note" and rows[0].score < .55))


def question(rows: list[Guess], r: Any) -> Optional[dict[str, Any]]:
    """One concrete question when it is not clear, with the answers to tap: ``{text, options: [what…]}``."""
    if settled(rows) or not rows:
        return None
    whats = [g.what for g in rows]
    if r.form == "image" and rows[0].what in ("photo", "item") and not r.text.strip():
        return {"text": {"es": "¿Qué guardas con esta foto?", "en": "What is this photo for?"}, "options": ["item", "photo", "paper"]}
    if "watch" in whats[:2]:
        return {"text": {"es": "¿Aviso si cambia de precio o la guardo?", "en": "Watch its price or just keep it?"}, "options": ["watch", "page"] if r.form == "url" else ["watch", "screenshot"]}
    if r.form == "image" and "item" in whats:
        return {"text": {"es": "¿Es algo de casa o una nota?", "en": "Something at home or a note?"}, "options": ["item", "note", "photo"]}
    if r.form == "audio" and not r.text.strip():
        return {"text": {"es": "¿Dónde guardo esta grabación?", "en": "Where does this recording go?"}, "options": ["recording"]}
    if r.form in ("text", "audio") and rows[0].score < .5:
        short = " ".join(r.text.split())[:40]
        return {"text": {"es": f"¿Qué hago con «{short}»?", "en": f"What should I do with “{short}”?"}, "options": list(dict.fromkeys([*whats[:2], "note", "idea", "reminder", "shopping"]))[:4]}
    pair = whats[:2] if len(whats) > 1 else whats
    if len(pair) < 2:
        return {"text": {"es": "¿Qué es?", "en": "What is it?"}, "options": whats[:1]}
    a, b = WHATS[pair[0]], WHATS[pair[1]]
    return {"text": {"es": f"¿{a['es']} o {b['es'][:1].lower() + b['es'][1:]}?", "en": f"{a['en']} or {b['en'][:1].lower() + b['en'][1:]}?"}, "options": whats[:3]}


__all__ = ["Guess", "WHATS", "PAPERS", "sort", "calm", "certain", "settled", "question", "contact_of", "amount_of", "item_of", "warranty_months", "SURE"]
