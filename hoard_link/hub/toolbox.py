"""What an agent needs to use the family without reading every catalogue.

The apps of the family have thousands of tools between them. ``hub_tool_find`` answers "which one does this?" from a
plain sentence, in Spanish or English, and answers the few that fit with their arguments. It also covers stopped apps:
each catalogue is kept in ``<data>/toolbox/<app>.json`` when the Hub reads it, and what an app declares in its
``materials`` is known without ever starting it.

The same module gives definitions their short form (:func:`brief`, :func:`signature`): ``hub_app_tools`` and the errors
of ``hub_call_app`` use it, so nobody has to read eighty thousand characters of JSON schema to add a slide.
"""

from __future__ import annotations

import difflib
import json
import logging
import math
import os
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Iterable, Optional

from ..atomic import replace_with_retry
from .facets import Facet

logger = logging.getLogger("hoard_hub.toolbox")

STALE_S = 900.0          # a running app's catalogue is read again after this
LINE = 150
PER_APP = 4              # of one app, among the first answers
_LOOKING = {"hub_tool_find", "hub_app_tools", "hub_call_app", "hub_capability_find"}      # they are the way to the answer, not the answer
_ELSEWHERE = ("hub_agora_", "hub_order_", "hub_integration_", "hub_coordination_", "hub_skill_bench")     # work between agents

# ---------------------------------------------------------------------------
# definitions, in short
# ---------------------------------------------------------------------------

_TYPES = {"string": "str", "integer": "int", "number": "num", "boolean": "bool", "object": "object", "null": "null"}


def _first_line(text: Any, limit: int = LINE) -> str:
    line = next((x.strip() for x in str(text or "").splitlines() if x.strip()), "")
    return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"


def _ref(node: dict[str, Any]) -> str:
    ref = node.get("$ref")
    return ref.rsplit("/", 1)[-1] if isinstance(ref, str) else ""


def _kind(node: Any, defs: dict[str, Any], used: list[str], depth: int = 0) -> str:
    """The type of one value in a few characters; the definitions it names are added to ``used``."""
    if not isinstance(node, dict):
        return "any"
    name = _ref(node)
    if name:
        if name not in used:
            used.append(name)
        return name
    if "const" in node:
        return json.dumps(node["const"], ensure_ascii=False)
    if isinstance(node.get("enum"), list):
        return "|".join(str(v) for v in node["enum"][:24]) + ("|…" if len(node["enum"]) > 24 else "")
    for key in ("anyOf", "oneOf", "allOf"):
        options = node.get(key)
        if isinstance(options, list) and options:
            kinds = [_kind(o, defs, used, depth) for o in options if not (isinstance(o, dict) and o.get("type") == "null")]
            return "|".join(dict.fromkeys(kinds)) or "null"
    kind = node.get("type")
    if isinstance(kind, list):
        return "|".join(_TYPES.get(k, str(k)) for k in kind if k != "null")
    if kind == "array" or "items" in node:
        return f"[{_kind(node.get('items'), defs, used, depth + 1)}]"
    if isinstance(node.get("properties"), dict) and depth < 3:
        need = set(node.get("required") or [])
        return "{" + ", ".join(f"{k}{'' if k in need else '?'}: {_kind(v, defs, used, depth + 1)}" for k, v in node["properties"].items()) + "}"
    if isinstance(node.get("additionalProperties"), dict) and node["additionalProperties"]:
        return "{…: " + _kind(node["additionalProperties"], defs, used, depth + 1) + "}"
    return _TYPES.get(str(kind), "any")


def _note(node: Any, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(node.get("description") or "")).strip() if isinstance(node, dict) else ""
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _description(text: Any, limit: int = 900) -> str:
    """The description without the lines that only feed a search index."""
    lines = [x.strip() for x in str(text or "").splitlines()]
    kept = [x for x in lines if x and not re.match(r"(?i)(sin[oó]nimos|keywords|palabras clave)\s*:", x)]
    whole = re.sub(r"\s*(?:Keywords|Sin[oó]nimos): [^\n]*$", "", " ".join(kept)).strip()
    return whole if len(whole) <= limit else whole[:limit - 1].rstrip() + "…"


def brief(spec: dict[str, Any], *, budget: int = 6000) -> dict[str, Any]:
    """A definition an agent can call from: every argument with its type and what it is for, required ones marked with ``*``.

    Definitions the arguments name go in ``types``. What does not fit in ``budget`` characters keeps its name and the
    fields it requires; ``full`` in ``hub_app_tools`` gives the JSON schema."""
    schema = spec.get("inputSchema") if isinstance(spec.get("inputSchema"), dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    defs = {**(schema.get("definitions") or {}), **(schema.get("$defs") or {})}
    need, used = set(schema.get("required") or []), []
    args: dict[str, str] = {}
    for name in sorted(props, key=lambda k: k not in need):
        node = props[name]
        text = _kind(node, defs, used)
        note = _note(node, 220 if len(props) <= 12 else 130)
        if isinstance(node, dict) and node.get("default") not in (None, "", [], {}):
            text += "=" + json.dumps(node["default"], ensure_ascii=False)
        args[name + ("*" if name in need else "")] = f"{text} · {note}" if note else text
    out: dict[str, Any] = {"tool": spec.get("name"), "does": _description(spec.get("description")), "args": args}
    left, types, short = budget - len(json.dumps(out, ensure_ascii=False)), {}, []
    i = 0
    while i < len(used):                       # naming a definition may name others
        name = used[i]
        i += 1
        node = defs.get(name)
        text = _kind(node, defs, used) if isinstance(node, dict) else "any"
        if len(text) > left:
            fields = list((node or {}).get("required") or []) or list((node or {}).get("properties") or {})[:8]
            text = "{" + ", ".join(fields) + ", …}"
            short.append(name)
        left -= len(name) + len(text)
        types[name] = text
    if types:
        out["types"] = types
    if short:
        out["shortened"] = short
    notes = spec.get("annotations") if isinstance(spec.get("annotations"), dict) else {}
    if notes.get("readOnlyHint") is True:
        out["reads"] = True
    if notes.get("destructiveHint") is True:
        out["destroys"] = True
    if spec.get("x-undo") == "no":
        out["undo"] = "no"
    return out


def signature(spec: dict[str, Any], *, limit: int = 9) -> str:
    """``deck_id, slide_id, title?, …``: the names of the arguments, the required ones first."""
    schema = spec.get("inputSchema") if isinstance(spec.get("inputSchema"), dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    need = [k for k in schema.get("required") or [] if isinstance(k, str)]
    names = need + [k + "?" for k in props if k not in need]
    room = max(limit, len(need))
    return ", ".join(names[:room]) + (", …" if len(names) > room else "")


def normal(spec: dict[str, Any]) -> dict[str, Any]:
    """A definition with the usual names: some apps say ``schema`` and ``writes`` for ``inputSchema`` and its annotations."""
    schema = next((spec[k] for k in ("inputSchema", "input_schema", "schema", "parameters") if isinstance(spec.get(k), dict)), None)
    if schema is spec.get("inputSchema") and "writes" not in spec:
        return spec
    out = {k: v for k, v in spec.items() if k not in ("input_schema", "schema", "parameters", "writes")}
    if schema is not None:
        out["inputSchema"] = schema
    if isinstance(spec.get("writes"), bool) and not isinstance(spec.get("annotations"), dict):
        out["annotations"] = {"readOnlyHint": not spec["writes"]}
    return out


def reads_only(spec: dict[str, Any]) -> bool:
    notes = spec.get("annotations")
    return isinstance(notes, dict) and notes.get("readOnlyHint") is True


# ---------------------------------------------------------------------------
# words
# ---------------------------------------------------------------------------

_STOP = frozenset("""a al algo ante aqui asi aun con como cual cuando cuanto de del desde donde dos el ella en entre era es esa ese eso esta este esto
estos fue ha hay hasta la las le les lo los mas me mi mis muy ni no nos o os otra otro para pero por porque que quien se sea ser si sin sobre son su
sus tan te tiene todo toda todos todas tu tus un una uno unos unas va y ya yo cada quiero quisiera necesito puedo puedes dame hazme haz hacer hace
partir luego and are as at be by can do does for from has have how i if in into is it its me my of on or so that the their them then this to up use
want what when which who will with you your need make made using out off any all some one each other also only
tambien solo estan estoy tengo tener algun alguna alguno present presente""".split())      # «present» would pass for a presentation

# Words that mean the same thing around a house: each line is one idea, in both languages.
_IDEAS = """
imprimir impresion impresora imprimible print printer printable printing cama placa laminar laminado slice slicer gcode filamento
voz voces voice voices speech tts hablar habla locucion locutor
leer lectura narrar narracion narrado narrador alto read aloud reading narrate narration listen listening escuchar oir audiolibro audiobook
audio sonido sound wav mp3 grabacion recording grabar record
transcribir transcripcion transcribe transcript dictado dictation subtitulos subtitles srt
retrato portrait imagen image picture foto photo photograph dibujo draw ilustracion illustration
personaje personajes character characters protagonista cast casting reparto
figura figurilla figure miniatura estatua escultura sculpt sculpture malla mesh modelo model 3d stl glb
pieza part cad soporte bracket caja carcasa solido solid parametrico parametric medidas dimensions
mapa map maps plano terreno terrain relieve lugar place ubicacion location
escena scene escenas scenes escaleta outline beat
capitulo chapter manuscrito manuscript texto text writing novela novel libro book
presentacion diapositiva diapositivas presentation slide slides deck pptx charla talk
informe report documento document docx pdf memoria acta minutes
investigar investigacion research fuente fuentes source sources cita citas cite citation quote evidencia evidence
web sitio pagina paginas website site page pages html landing
disenar diseno design aspecto style estilo paleta palette tipografia font
factura recibo ticket invoice receipt bill gasto gastos expense expenses pago payment importe amount
cuenta cuentas account accounts banco bank movimiento transaction presupuesto budget
plazo plazos vencimiento vence deadline due caduca expires expire caducidad
tarea tareas task tasks compromiso compromisos commitment pendiente
correo mail email carta letter responder respuesta reply answer
contacto contactos persona personas contact contacts person people gente
reunion meeting llamada call
cita agenda calendario calendar event evento recordatorio reminder aviso notificacion notify notification
receta recetas recipe recipes cocinar cook menu comida meal
compra comprar compras shopping buy purchase pedido order
despensa nevera pantry stock existencias inventario inventory
envio paquete parcel shipment delivery entrega
garantia warranty manual electrodomestico appliance
viaje viajar trip travel itinerario itinerary reserva booking hotel vuelo flight maleta packing equipaje
enlace enlaces link links marcador bookmark url articulo article
web website sitio site pagina page landing html aplicacion application
guardar guarda conservar save keep store archivar file
buscar busca encontrar encuentra search find lookup
resumir resumen summary summarize digest
traducir traduccion translate translation idioma language
tabla tablas table tables hoja spreadsheet csv xlsx datos data dataset filas rows
grafico graficos chart charts plot visualizar visualization
video videos clip pelicula film movie montaje timeline
musica cancion song music melodia
juego juegos partida game games
combate batalla battle pokemon
estudiar estudio study tarjetas flashcards examen exam quiz
color colores colour colorear paint pintar
coste costar cost price precio precios barato cheap
crear crea nuevo nueva create new add anadir
cambiar editar modificar change edit update modify actualizar
borrar quitar eliminar delete remove
deshacer undo revert restaurar restore
comparar comparacion diferencias compare comparison diff
convertir convierte transformar convert transform export exportar
comprobar revisar check validate verificar verify review
enviar mandar send share compartir
publicar publish publicacion post
codigo programa code program script aplicacion application
abrir open
listar lista list
copia seguridad backup
circuito electronica circuit electronics
empleo trabajo oferta job jobs candidatura
maquina ordenador computer pc
taller workshop
memoria recuerdo memory nota notas note notes apunte
"""

_ENDS = ("aciones", "ificar", "acion", "ciones", "cion", "ations", "ation", "iones", "ables", "able", "mente", "ando", "iendo", "ados", "adas",
         "idos", "idas", "ado", "ada", "ido", "ida", "ings", "ing", "ers", "er", "ar", "ir", "os", "as", "es", "ed", "s", "o", "a", "e")


def fold(text: Any) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(text or "").lower()) if not unicodedata.combining(c))


def stem(word: str) -> str:
    """Crude and the same for both languages: enough to join presentar, presentación and presentation."""
    if len(word) <= 4:
        return word[:-1] if len(word) == 4 and word.endswith("s") else word
    for end in _ENDS:
        if word.endswith(end) and len(word) - len(end) >= 4:
            return word[:-len(end)]
    return word


def _ideas() -> dict[str, list[str]]:
    table: dict[str, list[str]] = {}
    for i, line in enumerate(x for x in _IDEAS.splitlines() if x.strip()):
        for word in line.split():
            ideas = table.setdefault(stem(word), [])
            if f"§{i}" not in ideas:
                ideas.append(f"§{i}")
    return table


IDEAS = _ideas()
_WEAK = {idea for word in ("crear", "cambiar", "listar", "abrir", "guardar") for idea in IDEAS.get(stem(word), ())}


def words(text: Any) -> list[str]:
    return [stem(w) for w in re.findall(r"[a-z0-9]+", fold(text)) if w not in _STOP and (len(w) > 1 or w.isdigit())]


def tokens(text: Any) -> Iterable[tuple[str, float]]:
    """Every word, and the idea behind it with less weight."""
    for word in words(text):
        yield word, 1.0
        for idea in IDEAS.get(word, ()):
            yield idea, 0.55


# ---------------------------------------------------------------------------
# the facet
# ---------------------------------------------------------------------------

class ToolboxFacet(Facet):
    id = "toolbox"

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.dir = os.path.join(hub.config.data_dir, "toolbox")
        self._lock = threading.RLock()
        self._kept: dict[str, dict[str, Any]] = {}       # app → {at, instructions, tools}
        self._index: dict[str, dict[str, Any]] = {}      # app → {stamp, docs, post}
        self._pool: Optional[ThreadPoolExecutor] = None

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)

    def up(self, app: str) -> bool:
        materials = self.hub.facet("materials")
        try:
            return bool(materials.status(app)["running"]) if materials is not None else False
        except Exception:  # noqa: BLE001
            return False

    # -- catalogues ---------------------------------------------------------
    def _path(self, app: str) -> str:
        return os.path.join(self.dir, re.sub(r"[^a-z0-9_.-]", "_", app.lower()) + ".json")

    def keep(self, app: str, catalogue: dict[str, Any]) -> None:
        """Remember what an app offers (``Hub.app_tools`` calls it on every reading)."""
        tools = [normal(t) for t in catalogue.get("tools") or [] if isinstance(t, dict) and isinstance(t.get("name"), str)]
        if not catalogue.get("ok") or not tools:
            return
        row = {"app": app, "at": time.time(), "instructions": str(catalogue.get("instructions") or ""), "tools": tools}
        before = self.kept(app)
        with self._lock:
            self._kept[app] = row
            if before is not None and before["tools"] == tools and before["instructions"] == row["instructions"]:
                row["read"] = before.get("read", before["at"])
                return
            row["read"] = row["at"]
        try:
            os.makedirs(self.dir, exist_ok=True)
            path = self._path(app)
            temporary = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(temporary, "w", encoding="utf-8") as fh:
                json.dump(row, fh, ensure_ascii=False, separators=(",", ":"))
            replace_with_retry(temporary, path)
        except OSError:
            logger.debug("could not keep the catalogue of %s", app, exc_info=True)

    def kept(self, app: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._kept.get(app)
        if row is not None:
            return row
        try:
            with open(self._path(app), encoding="utf-8") as fh:
                row = json.load(fh)
        except (OSError, ValueError):
            return None
        if not isinstance(row, dict) or not isinstance(row.get("tools"), list) or not isinstance(row.get("at"), (int, float)):
            return None
        with self._lock:
            return self._kept.setdefault(app, row)

    def spec(self, app: str, tool: str) -> Optional[dict[str, Any]]:
        row = self.kept(app)
        return next((t for t in row["tools"] if t.get("name") == tool), None) if row else None

    def _refresh(self, wait: float = 2.0) -> None:
        """Read again the catalogues of running apps that are missing or old; never starts one."""
        now, due = time.time(), []
        for app in self.hub.apps:
            if app.agent_contract and app.url:
                row = self.kept(app.id)
                if row is None or now - row["at"] > STALE_S:
                    due.append((row is not None, app.id))
        if not due:
            return
        with self._lock:
            if self._pool is None:
                self._pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="toolbox")
        due.sort()
        futures = [(known, self._pool.submit(self._read, app)) for known, app in due]
        until = time.monotonic() + wait
        for known, future in futures:
            if not known:                     # what is kept will do for this answer
                try:
                    future.result(timeout=max(0.05, until - time.monotonic()))
                except Exception:  # noqa: BLE001 - late or failed: the next question finds it
                    pass

    def _read(self, app: str) -> None:
        try:
            if self.up(app):
                self.hub.app_tools(app)       # keeps it
        except Exception:  # noqa: BLE001
            logger.debug("could not read the catalogue of %s", app, exc_info=True)

    # -- index --------------------------------------------------------------
    @staticmethod
    def _routes(app: Any) -> dict[str, list[dict[str, Any]]]:
        """What the app declares in its materials, by tool: sentences written for a person, known without starting it."""
        block = (app.family or {}).get("materials")
        out: dict[str, list[dict[str, Any]]] = {}
        for side in ("accepts", "delivers"):
            for entry in (block.get(side) if isinstance(block, dict) else None) or []:
                if isinstance(entry, dict) and isinstance(entry.get("tool"), str):
                    out.setdefault(entry["tool"], []).append(entry)
        return out

    def _indexed(self, app: str, purpose: str, tools: list[dict[str, Any]], routes: dict[str, list[dict[str, Any]]], stamp: Any) -> dict[str, Any]:
        with self._lock:
            found = self._index.get(app)
        if found is not None and found["stamp"] == stamp:
            return found
        docs, post, seen = [], {}, set()
        known = {t["name"] for t in tools}
        about = list(tokens(purpose))
        for spec in tools + [{"name": name, "description": ""} for name in routes if name not in known]:
            name, lines = str(spec["name"]), str(spec.get("description") or "").splitlines()
            head = lines[0] if lines else ""
            # The same operation under two names (an engine kept for old callers): one is enough.
            twin = (re.sub(r"^[a-z0-9]+_", "", name), fold(head)[:120])
            if twin[1] and twin in seen and not routes.get(name):
                continue
            seen.add(twin)
            does = " ".join(f"{(e.get('does') or {}).get('es', '')} {(e.get('does') or {}).get('en', '')}" for e in routes.get(name, []))
            weights: dict[str, float] = {}
            for text, weight in ((name.replace("_", " "), 2.2), (head, 1.6), (does, 2.4), (" ".join(lines[1:])[:900], 0.4)):
                for token, share in tokens(text):
                    share = 1.0 if token.startswith("§") else share         # a tool told in the other language counts as much
                    weights[token] = min(4.5, weights.get(token, 0.0) + weight * share)
            for token, share in about:
                weights[token] = weights.get(token, 0.0) + 0.25 * share
            i = len(docs)
            docs.append((name, spec, routes.get(name, [])))
            for token, weight in weights.items():
                post.setdefault(token, []).append((i, weight))
        found = {"stamp": stamp, "docs": docs, "post": post}
        with self._lock:
            self._index[app] = found
        return found

    def _all(self) -> dict[str, tuple[Any, dict[str, Any]]]:
        out: dict[str, tuple[Any, dict[str, Any]]] = {}
        for app in self.hub.apps:
            row, routes = self.kept(app.id), self._routes(app)
            if row is None and not routes:
                continue
            stamp = (row.get("read", row["at"]) if row else 0, app.manifest_path, app.purpose, len(routes))
            out[app.id] = (app, self._indexed(app.id, f"{app.name} {app.purpose}", row["tools"] if row else [], routes, stamp))
        from .tools import all_tools
        own = [t for t in all_tools() if t["name"] not in _LOOKING and not t["name"].startswith(_ELSEWHERE)]
        out["hub"] = (None, self._indexed("hub", "", own, {}, len(own)))
        return out

    # -- questions ----------------------------------------------------------
    def find(self, query: str, *, app: str = "", limit: int = 8, lang: str = "") -> dict[str, Any]:
        query = re.sub(r"\s+", " ", str(query or "")).strip()[:400]
        limit = max(1, min(30, int(limit or 8)))
        if not query:
            return {"ok": False, "error": "Say what you want to do, in a sentence. / Di qué quieres hacer, en una frase."}
        self._refresh()
        if lang not in ("es", "en"):
            lang = "es" if re.search(r"[áéíóúñ¿¡]|\b(el|la|de|un|una|con|para|los|las|del|mi)\b", query.lower()) else "en"
        # One entry per word: the word itself or, nearly as good, the idea behind it, which joins both languages.
        asked = [{word: 1.0, **{idea: 0.35 if idea in _WEAK else 0.8 for idea in IDEAS.get(word, ())}} for word in dict.fromkeys(words(query))]
        sources = {k: v for k, v in self._all().items() if not app or k == app}
        total = sum(len(v[1]["docs"]) for v in sources.values()) or 1
        scores: dict[tuple[str, int], list[float]] = {}
        for options in asked:
            best: dict[tuple[str, int], tuple[float, float]] = {}
            for token, share in options.items():
                rows = [(k, i, w) for k, v in sources.items() for i, w in v[1]["post"].get(token, ())]
                idf = math.log(1 + (total - len(rows) + 0.5) / (len(rows) + 0.5))
                for owner, i, weight in rows:
                    score, met = share * idf * weight * 2.2 / (weight + 1.2), share * min(1.0, weight)    # a word lost in a long explanation counts less
                    if score > best.get((owner, i), (0.0, 0.0))[0]:
                        best[(owner, i)] = (score, met)
            for key, (score, met) in best.items():
                cell = scores.setdefault(key, [0.0, 0.0])
                cell[0] += score
                cell[1] += met
        whole = float(len(asked)) or 1.0
        ranked = []
        for (owner, i), (score, met) in scores.items():
            name, spec, routes = sources[owner][1]["docs"][i]
            score *= 0.45 + 0.55 * min(1.0, met / whole * 1.4)            # answers the whole question, not one word of it
            score *= (1.2 if routes else 1.0) * (0.55 if "_api_" in name else 1.0)
            ranked.append((score, owner, name, spec, routes))
        ranked.sort(key=lambda r: (-r[0], r[1], r[2]))
        found, count, floor = [], {}, (ranked[0][0] * 0.3 if ranked else 0)
        for score, owner, name, spec, routes in ranked:
            if len(found) >= limit or score < floor:
                break
            if not app and count.get(owner, 0) >= max(PER_APP, limit // 2):
                continue
            count[owner] = count.get(owner, 0) + 1
            found.append(self._row(owner, name, spec, routes, lang))
        out: dict[str, Any] = {"ok": True, "tools": found}
        if not found:
            out["note"] = ("Nada con esas palabras. Prueba con el resultado que quieres (presentación, malla, plazo) o mira hub_list_apps."
                           if lang == "es" else "Nothing with those words. Try the result you want (deck, mesh, deadline) or look at hub_list_apps.")
        stopped = [a for a in dict.fromkeys(r.get("app") for r in found) if a and not self.up(a)]
        if stopped:
            out["stopped"] = stopped
        unread = [a.id for a in self.hub.apps if a.agent_contract and self.kept(a.id) is None and (not app or a.id == app)]
        if unread:                           # never read: only what their manifest says is known
            out["only_declared"] = unread if len(unread) <= 6 else len(unread)
        out["next"] = "hub_call_app {app, tool, arguments, reason}; hub_convert for what has convert; hub_app_tools {app, tool} explains the arguments"
        return out

    @staticmethod
    def _row(owner: str, name: str, spec: dict[str, Any], routes: list[dict[str, Any]], lang: str) -> dict[str, Any]:
        said = next(((r.get("does") or {}).get(lang) for r in routes if (r.get("does") or {}).get(lang)), "")
        head = _first_line(re.sub(r"\s*(?:Keywords|Sin[oó]nimos): .*$", "", next(iter(str(spec.get("description") or "").splitlines()), "")))
        row: dict[str, Any] = {"tool": name} if owner == "hub" else {"app": owner, "tool": name}
        row["does"] = f"{said}. {head}"[:220] if said and head else said or head
        args = signature(spec)
        if args:
            row["args"] = args
        ways: list[str] = []
        for entry in routes:
            takes = entry.get("type") or entry.get("kinds") or entry.get("kind") or ""
            takes = "/".join(dict.fromkeys(str(t).split("/")[0] for t in (takes if isinstance(takes, list) else [takes])))[:60]
            gives = entry.get("gives")
            gives = gives[0] if isinstance(gives, list) and gives else gives
            to = (f"{owner}/{gives['kind']}" if gives.get("kind") else gives.get("type")) if isinstance(gives, dict) else ""
            way = f"{takes} → {to}" if to else f"{takes} into {owner}/{entry['into']}" if entry.get("into") else ""
            if way and way not in ways:
                ways.append(way)
        if ways:
            row["convert"] = "; ".join(ways[:3])
        if spec.get("inputSchema") and not reads_only(spec):
            row["writes"] = True
        return row

    def similar(self, app: str, name: str, limit: int = 4) -> list[str]:
        """Names close to one that does not exist."""
        row = self.kept(app)
        close = difflib.get_close_matches(name, [t["name"] for t in row["tools"]] if row else [], n=limit, cutoff=0.6)
        if len(close) < limit:
            found = self.find(name.replace("_", " "), app=app, limit=limit).get("tools") or []
            close += [r["tool"] for r in found if r["tool"] not in close]
        return close[:limit]

    # -- tools --------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [{
            "name": "hub_tool_find",
            "description": "START HERE: which tool does this, in any app / empieza aquí: qué herramienta hace esto, en cualquier app.\n"
                           "Ask with a plain sentence in Spanish or English (\"leer un capítulo con una voz por personaje\"). Searches the tools of "
                           "every app, also stopped ones, and answers the few that fit, best first, with their arguments. Then hub_call_app "
                           "(it starts the app by itself), or hub_convert for what has `convert`. app narrows it to one app.\n"
                           "Keywords: buscar herramienta, cómo hago, qué app, find tool, how do I.",
            "inputSchema": {"type": "object", "properties": {
                "q": {"type": "string", "maxLength": 400, "description": "What you want to do."},
                "app": {"type": "string", "description": "Only this app."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 8},
                "lang": {"type": "string", "enum": ["es", "en"]}},
                "required": ["q"], "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }]

    def handlers(self) -> dict[str, Any]:
        def find(a: dict[str, Any]) -> dict[str, Any]:
            app = str(a.get("app") or "")
            if app and app != "hub":
                known = self.hub.get(app)
                if known is None:
                    return {"ok": False, "error": f"unknown app: {app}", "apps": [x.id for x in self.hub.apps]}
                app = known.id
            return self.find(a.get("q") or a.get("query") or "", app=app, limit=a.get("limit") or 8, lang=str(a.get("lang") or ""))
        return {"hub_tool_find": find}


__all__ = ["ToolboxFacet", "brief", "normal", "signature", "reads_only", "fold", "stem", "tokens"]
