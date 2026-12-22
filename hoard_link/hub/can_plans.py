"""From «quiero imprimir el mapa de mi novela» to what does it, with the person's own map already in it.

Nothing here is a list of answers. The :class:`Catalogue` reads what the installed apps declare — the materials they take
and give (:mod:`materials_graph`), their tools with the title and the synonyms every description carries, and whatever
the facet adds (modes, procedures, shortcuts) — and every word of it leads to what declared it. :meth:`Catalogue.plan`
takes a text apart, looks at once for the things it names and for what can be done with them, and keeps the pairs that
cover the most of what was said: «mapa» and «novela» belong to a thing, «imprimir» to an ability, and only a route that
joins both answers for the three.

No model is needed. When the family's text encoder is installed (:mod:`hoard_link.encoder`) the facet passes how near each
ability is in meaning, and it is one more hint. Pure: no network, no disk.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Iterable, Optional

from .. import fam_materials as fm
from .materials_graph import Route, Step
from .find_words import _ALIKE, FORMATS, STOP, TYPE_WORDS, WORD, low, read_when, stem

# ---------------------------------------------------------------------------------------------------------------- words
#: What people call the same doing. A language, not answers: any ability that says one of them is found by the others.
_DOING = """
imprimir impreso impresion impresora imprimible print printed printable printer|
escuchar oir oyendo audiolibro locutar narrar listen hear audiobook aloud|podcast audio sonido|leer lectura lector read reading|
transcribir transcripcion transcribe|subtitulos subtitular srt subtitles captions|traducir traduccion translate|ingles frances italiano aleman portugues catalan gallego japones chino idioma english french italian german portuguese language|
resumir resumen acta minutes summary summarize|vender venta vendo sell sale listing|publicar publicacion redes post publish share|
estudiar repasar repaso examen aprender aprobar temario oposicion tarjetas test preguntas asignatura leccion study learn quiz exam|
avisar aviso recordar recordatorio olvidar olvide plazo vence vencimiento caduca acabe termine expire alarma remind reminder deadline|
vigilar vigila rastrear pendiente watch track monitor|comprar compra pedido conseguir buy purchase|precio oferta barato rebaja baje cheaper price vale valer valor cuesta costar worth value cost|
paquete envio pedido llega mensajero parcel shipment delivery|guardar archivar conservar meter keep save store|
ensenar presentar exponer presentacion diapositivas powerpoint slides charla present presentation show|pintar colorear color colores paint colour|
dibujar ilustrar ilustracion dibujo draw illustrate|retrato cara aspecto portrait face|animar animacion mover animate|video corto trailer pelicula videoclip clip film|
montar editar montaje cortar edit cut|jugar combate combatir batalla pelear retar partida play fight battle|jugar juego videojuego game play|entrenador trainer|
investigar averiguar informe research investigate report|gastar gasto pagar pago cuentas dinero presupuesto spend expense money budget|
cocinar receta cenar comer cena comida plato menu almuerzo cook recipe dinner meal lunch|despensa nevera ingredientes pantry|viajar viaje vuelo hotel reserva maleta escapada trip travel flight booking|
casa hogar mueble habitacion home house room|garantia manual averia warranty|regalar regalo cumpleanos cumple gift birthday|quedar amigo amiga conocido friend meet|
web pagina sitio website site page|correo email mail bandeja mensaje|grabar grabacion record recording|reunion junta llamada meeting call|grafico grafica graficos chart graph plot|tabla hoja excel csv columnas filas spreadsheet table|
figura miniatura muneco estatuilla personaje figure miniature|maqueta relieve terreno ciudad edificio terrain city|pieza soporte carcasa caja tapa part bracket case|
mapa plano territorio map|novela libro manuscrito novel book manuscript|capitulo escena chapter scene|cuento relato historia story|cancion musica song music|voz hablar voice speak|
foto imagen fotografia photo picture image|documento papel pdf word document paper|enlace url link|articulo noticia article|apuntes notas nota note notes|idea ocurrencia|
empleo trabajo oferta curriculum cv candidatura job|modelo entrenar entrenamiento training model|servidor ordenador pc computer|disco espacio disk space|pantalla monitor captura screen screenshot|
factura recibo ticket invoice receipt|contrato poliza seguro contract insurance|impuestos renta hacienda declaracion tax taxes|empresa compania negocio company business|bolsa acciones cartera stocks portfolio|
convertir pasar transformar sacar convert turn extract|firmar firma sign signature|juntar unir combinar merge join|comprimir ligero aligerar reducir pesa compress lighter smaller|descargar bajar download|
organizar ordenar limpiar organize sort tidy|comparar diferencias diferencia compare difference|decidir elegir choose decide|decision acuerdo acordar agreement|planificar plan planear programar optimizar schedule optimise optimize|lista listado list|
fondo background|vectorial vector svg trazado|logotipo logo|recortar recorte crop cutout|sesion partida session|pausado pendiente empezado backlog unfinished paused|
memoria preferencia prefiero memory preference|estilo tono style tone|doblaje doblar dub dubbing|horas hours|minutos minutes|filamento bobina rollo plastico filament spool plastic|
cargado loaded|aguantar aguanta soportar soporta resistir hold load|lavadora electrodomestico aparato appliance|error fallo contradiccion error mistake|continuidad coherencia continuity consistency|
comprobar revisar comprueba check review verify|suscripcion cuota subscription|orador ponente speaker|repositorio codigo repo repository code|cabeza head|profundidad depth|camara camera|escanear escaneo scan|
boceto esbozo sketch|proyecto project|regla norma rule|clase aula class lesson|deberes ejercicio homework exercise|semana semanal week weekly|cita appointment|habitacion sala room|pieza part|tornillo screw|
circuito esquema circuit schematic|resistencia resistor|taller workshop|pedido encargo order job|ruta itinerario route itinerary|tiempo meteorologico weather|contrasena password|copia respaldo backup|
hueco libre free|hermano hermana primo madre padre familiar relative|jefe boss|enemigo villano enemy villain|escenario decorado scenery|trama argumento plot|dialogo dialogue|ortografia gramatica spelling grammar
"""
#: Verb forms a stem does not bring together.
_FORMS: dict[str, str] = {}
for _root, _said in {
    "leer": "lee lea lean leeme leame leanme lees leo leido leida leyendo leyera", "oir": "oye oiga oido oyendo oyera", "decir": "di dime diga digo dicho", "ver": "ve vea veo visto",
    "imprimir": "impreso impresa impresos impresas", "vender": "vendo venda vendes", "cenar": "ceno cenas cenamos cene", "jugar": "juego juegue jugamos", "seguir": "sigue siga sigo siguiendo", "pedir": "pide pida pido",
    "traer": "trae traiga traigo", "deshacer": "deshaz deshazlo deshago deshagas deshecho deshice deshizo", "decision": "decidio decidimos decidieron decidido decidida acordo acordamos acordaron", "aprender": "aprenda aprendo",
}.items():
    for _word in _said.split():
        _FORMS[_word] = stem(_root)
#: Names whose ending is not one.
_FORMS.update({w: w for w in "poster papel cartel pastel carcel control panel personal animal manual portal general".split()})
#: Words a stem brings together and have nothing to do: a page and a payment, a list and listening, a case and a house.
for _said in """page pages|case cases|caso casos|casa casas|file files|fila filas|log logs|logo logos|listen listens listening listened listener|cuento cuentos|plate plates|recordar recuerda recuerdame recuerdes recordarme|
rent rents|renta|minuto minutos|sala salas|partida partidas|partir parte partes partido|part parts|car cars|cara caras|cama camas|camara camaras|act acts|acta actas|red|redes|tiempo tiempos|temp temps|related relates|relato relatos|
trail trailing|trailer trailers|order orders|orden ordenes|sello sellos|lighter|declared declares|computed computes|articulacion articulaciones|informacion|copa copas|copia copias|entrenador entrenadora entrenadores|trainer trainers|
extracto extractos|tramo tramos|notice notices|drawer drawers|valido valida|cite cites cited|conocimiento|place places placed|voice voices voiced|face faces|price prices priced|piece pieces|invoice invoices|source sources|
resource resources|reference references|device devices|service services|space spaces|choice choices|sentence sentences|sequence sequences|difference differences|soporte soportes|public|primo prima|register registers registered|registro registros|juego juegos""".replace("\n", "").split("|"):
    for _word in _said.split():
        _FORMS[_word] = _said.split()[0]
#: Set phrases whose words say nothing one by one.
_IDIOMS = tuple((re.compile(p), said) for p, said in (
    (r"\b(?:que|lo que|cuanto) (?:se|sabemos|sabes)(?: ya)? (?:de|sobre|del)\b", "sabe"), (r"\bwhat (?:do )?(?:i|we) know (?:about|of)\b", "sabe"),
    (r"\bque no se me (?:olvide|pase|escape)\b|\bdon'?t let me forget\b", "avisar"), (r"\bdonde (?:esta|anda|viene)\b", "seguir"),
    (r"\b(?:(?:para|antes de) (?:ver|verme con|quedar con) a?|(?:he quedado|quedo|quedamos|me reuno|reunirme) con|before (?:i )?(?:see|meet|meeting|seeing)) ", "quedar"),
    (r"\b(?:donde|en que sitio|where) (?:lo |la |los |las )?(?:guarde|deje|puse|meti|tengo|tenemos|he (?:guardado|dejado|puesto|metido)|esta guardad[oa]|did i (?:put|leave|store)|is my|are my)\b", "localizar"),
    (r"\b(?:cesta|carrito)\b", "compra lista"), (r"\bingredientes\b", "compra falta"), (r"\ben la mano\b|\ben 3d\b", "imprimir"), (r"\ben alto\b|\ba viva voz\b|\bout loud\b", "escuchar"), (r"\bpor escrito\b", "transcribir"),
    (r"\b(?:me|nos) (?:lo |la )?(?:lea|leas|lean|lee|lees)\b|\bleer?(?:me|nos)(?:lo|la)?\b|\bread (?:it |this )?to me\b|\bmientras (?:conduzco|cocino|plancho|corro|camino|friego|ando|voy|viajo)\b|\bwhile (?:i|driving|cooking|walking|running)\b", "escuchar"),
    (r"\brecuerda que (?:prefiero|me gusta|no me gusta|odio|soy|siempre|nunca|mi|vivo|trabajo|uso)\b|\bremember (?:that )?(?:i|my)\b", "memoria"),
    (r"\b(?:suena|suene|sonar) (?:a mi|como yo|a lo mio)\b|\bsounds? like me\b", "estilo"), (r"\ba medias\b|\bsin (?:acabar|terminar)\b|\bhalf[- ](?:done|finished)\b", "pendiente"),
    (r"\b(?:dobla|doblar|doblame)\b.*\b(?:voz|voces|espanol|ingles)\b", "doblaje"), (r"\bque (?:me |nos )?(?:llevo|llevamos|llevar|meto|metemos|meter)\b", "maleta preparativos"), (r"\bquien (?:prometio|dijo|quedo en|se encarga)\b|\bwho promised\b", "prometido"), (r"\bcuanto (?:gaste|he gastado|gasto|llevo)\b", "gasto"),
))
_WHILE = re.compile(r"\s*\b(?:mientras (?:conduzco|cocino|plancho|corro|camino|friego|limpio|ando|voy|viajo|entreno|hago la (?:comida|cena|compra))|while (?:i (?:drive|cook|walk|run|iron|clean)|driving|cooking|walking|running|cleaning))\b")
#: Where it will be heard says nothing of what is heard: «quiero oír el cuento en el coche».
_ON_THE_WAY = re.compile(r"(?<=\w)\s+(?:en|por) (?:el|la|mi) (?:coche|avion|tren|autobus|bus|metro|barco|cama|sofa|camino|viaje)\b")
#: How much and how long before is what it is given, not what it is: «me debe veinte euros», «diez días antes de que acabe».
_COUNT = r"(?:\d+(?:[.,]\d+)?|un[oa]?|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|quince|veinte|treinta|cuarenta|cincuenta|sesenta|cien|mil|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|fifty)"
_AMOUNT = re.compile(rf"(?<=\w)\s+(?:de )?{_COUNT} (?:euros?|dolares|dollars|€)(?!\w)|\b{_COUNT} (?:minutos?|horas?|dias?|semanas?|mes(?:es)?|minutes?|hours?|days?|weeks?|months?) (?:antes|before)\b")
#: Phrases that are one thing, and the words that say it.
_PHRASES = tuple((re.compile(p), said) for p, said in (
    (r"\b(?:tres dimensiones|three dimensions)\b", "3d"), (r"\bjuego de (?:preguntas|tarjetas)\b", "test preguntas"),
    (r"\b(?:pon(?:le|er|erle|ga|me)?|dar(?:le)?|dale) (?:una )?cara a\b", "retrato de"), (r"\bput a face (?:to|on)\b", "portrait of"), (r"\b(?:dale|da|dar(?:le)?) vida a\b", "anima"), (r"\bbring to life\b", "animate"),
    (r"\b(?:sub(?:e|ir)|pon(?:er)?|cuelga|colgar|mete(?:r)?|saca(?:r)?) (.{3,60}?) (?:a|en) la tienda\b|\b(?:sube|pon|cuelga|mete) (?:a|en) la tienda (.{3,60})", r"vender \1\2"),
))
#: It wants to know, or to see, and not to have something made.
_ASKS = re.compile(r"^(?:y |oye |dime |cuentame |explicame |tell me )?(?:(?:a|de|en|con|por|para) )?(?:que|cuanto|cuanta|cuantos|cuantas|cuando|donde|quien|quienes|cual|cuales|hay|tengo|ensename|muestrame|busca|buscame|buscar|encuentra|encuentrame|search|find|what|how (?:much|many|long)|when|where|who|which|show me|is there|do i)\b(?! (?:puedo|podria|se puede|can i) (?:hacer|do))")
_LET = re.compile(r"^que (?:me|nos|se|lo|la|los|las|le|les|te) ")
_PLEASE = re.compile(r"^(?:puedes|podrias|quieres|can you|could you|will you|would you|haz|make)\b")
_MAY = re.compile(r"^[Qq]ue (?:(?:el|la|los|las|mi|mis|tu|tus|este|esta|estos|estas|ese|esa) |[A-ZÁÉÍÓÚÑ])")      # «que Mateo salga a combatir», «que el dragón tenga escamas»
_CLITIC = re.compile(r"^(.{3,}?(?:ar|er|ir|ando|iendo|a|e))(?:me|te|se|nos)?(?:lo|la|le|los|las|les|me|te|se|nos)$")

ALIKE: dict[str, dict[str, float]] = {}
for _group in re.split(r"[|\n]", _DOING.strip()):
    _roots = tuple(dict.fromkeys(_FORMS.get(w) or stem(w) for w in _group.split()))
    for _root in _roots:
        for _other in _roots:
            if _other != _root:
                ALIKE.setdefault(_root, {}).setdefault(_other, 0.72)
for _root, _others in _ALIKE.items():
    for _other in _others:
        ALIKE.setdefault(_root, {}).setdefault(_other, 0.7)

#: Verbs that only say that something is to be made: the word after them says what.
_MAKING = frozenset(stem(w) for w in """convertir convierte conviertelo pasar pasa pasalo pasala transformar transforma sacar saca preparar prepara preparame mandar manda montar monta crear crea generar genera armar enviar envia
turn convert transform create build generate prepare send export""".split())
_MAKING_SAID = frozenset("haz hazme hacer hacerme haga".split())
#: Everyday orders that name what is to be done with something, in any of their forms.
_IMPERATIVE = re.compile(r"^(?:imprim|grab|record|dobl|escan|scan|escuch|traduc|resum|transcrib|dibuj|pint|vend|cocin|estudi|comprim|aliger|anim|escul|subtitul|vigil|public|compar|deshaz|deshac|recuper|restaur|print|listen|translat|summar|transcrib|draw|paint|sell|cook|stud|compress|watch|publish|compare|undo|recover|restor)")
_MADE = re.compile(r"\b(?:haz(?:me)?|hacer(?:me)?|haga|prepara(?:r|me)?|crea(?:r|me)?|genera(?:r|me)?|monta(?:r|me)?|saca(?:r|me)?|quiero|necesito|querria|dame|make(?: me)?|create|build|generate|i want|i need|give me|get)\s+"
                   r"(?:una?\s+|unos\s+|unas\s+|el\s+|la\s+|los\s+|las\s+|an?\s+|the\s+|some\s+)?([a-z0-9]+)")

#: What meaning the same without sharing a word is worth (:mod:`can_meaning`).
NEAR = 0.3
#: What it costs to answer for the thing and to say nothing of what is to be done; to be a tool that Faustus has to use; and
#: what it is worth that the app keeps things called like that.
MUTE, TOOL, HOUSE, TWICE, THERE, FOR = 0.15, 0.06, 0.1, 0.3, 0.3, 0.85

_ENDS = frozenset(_FORMS.get(w) or stem(w) for w in "quitar borrar eliminar descartar vaciar purgar olvidar desvincular cancelar delete remove trash purge discard forget unlink cancel erase".split())

#: What a result is for, by its type.
_GOOD_FOR = {"mesh": "imprimir", "audio": "escuchar", "deck": "presentar"}
GOOD = 0.75

#: Verbs half of the abilities begin with.
_COMMON = frozenset(stem(w) for w in """anadir anade guardar guarda leer lee abrir abre apuntar apunta anotar anota quitar quita borrar cambiar cambia editar edita meter mete
add save read open note write remove delete change edit list set put busca buscar buscame search find""".split())

#: Said around what is wanted, never what is wanted.
EMPTY = STOP - frozenset("guarda abre abreme open busca buscame buscar search find".split()) | frozenset("""
puedo puede podria podrias podemos pueden poder querria quisiera gustaria apetece apeteceria necesito tengo hay hacer haz hago hazme hagas hizo hice hicieron hiciste ayudame ayuda favor porfa manera forma modo saber algo alguna algun
poner pon ponme ponle ponles ponlo ponla ponlos ponlas ponmelo ponmela ponselo cuentame cuentanos explicame dejar deja deje sacar llevar mandame tener tenga usar uso utilizar mientras cuando luego ahora hoy manana antes despues ultimo ultima nuevo nueva bien mejor facil rapido
todo toda mis mio mia tuyo sin con eso esto esta ese aqui alli ella ello estar parece creo ver mira quiera would could want need please make let get put some something way able like
lleva llevo lleve llevas llevan llevarme llevaba queda quedan quede quedo quedaba pide pido pidas dejo dejas dejan pone pongo pongas dice diga digo viene vengo venga vaya mientras cuanto cuanta cuantos cuantas
dado dada dan doy hecho hecha hacen hace haya
the a an and or of for from with its it this that these those is are was be been to in on at by as my your our i me we you he she they them their there do does did have has had
met come comes came haciendo how what when where which who whose about into out up still much many any just only also then than but not no if so can will shall should may might
""".split())


def ways(word: str) -> dict[str, float]:
    """The stems that answer a word, each with how much it is worth."""
    out = {_FORMS.get(word) or stem(word): 1.0}
    stripped = _CLITIC.match(word)
    if stripped and word not in FORMATS:                              # imprimirla, guardalo, leermelo
        bare = _FORMS.get(stripped.group(1)) or stem(stripped.group(1))
        out.setdefault(bare, 0.95)
    for known in list(out):
        for other, worth in ALIKE.get(known, {}).items():
            out[other] = max(out.get(other, 0.0), worth * out[known])
    return out


#: Where a word is not itself: nobody plays a «punto de partida».
_PUNS = re.compile(r"\b(?:punto de partida|starting point|en juego|a la vista|de un vistazo|en cuenta|a mano|por mano)\b")


def add_words(bag: dict[str, float], text: Any, worth: float) -> None:
    for word in WORD.findall(_PUNS.sub(" ", low(text))):
        if len(word) < 2 and not word.isdigit() or word in EMPTY and word not in FORMATS:
            continue
        root, stripped = _FORMS.get(word) or stem(word), _CLITIC.match(word)
        if bag.get(root, 0.0) < worth:
            bag[root] = worth
        if stripped and re.search(r"(?:[aei]r|ndo)$", stripped.group(1)):     # «para imprimirla»
            bare = _FORMS.get(stripped.group(1)) or stem(stripped.group(1))
            if bag.get(bare, 0.0) < worth:
                bag[bare] = worth


def roots_of(text: Any) -> frozenset[str]:
    """The stems of what a text says, without the empty words."""
    bag: dict[str, float] = {}
    add_words(bag, text, 1.0)
    return frozenset(bag)


#: What is done with a thing does not name it.
_DONE = roots_of("imprimir impreso imprimi cocinar comprar compra pagar pago pague cobro escrito vender")
#: The words of each type, from the vocabulary of the search and from what the type is called.
_OF_TYPE: dict[str, dict[str, float]] = defaultdict(dict)
for _word, _types in TYPE_WORDS.items():                              # as they are written; here, their stems
    _root = _FORMS.get(_word) or stem(_word)
    if _root in _DONE:
        continue
    for _type, _much in _types.items():
        _OF_TYPE[_type][_root] = 0.8 * _much
for _type in fm.TYPES:
    _named: dict[str, float] = {}
    add_words(_named, " ".join(fm.label_of(_type).values()), 0.9)
    for _root, _much in _named.items():
        _OF_TYPE[_type].setdefault(_root, _much)


# --------------------------------------------------------------------------------------------------------- what it is for
#: What a person gets, in the order it is shown: ``(id, name, words of the sentence that settle it, else its result)``.
GOALS = (
    ("print", {"es": "Imprimir", "en": "Print"}, r"imprim|laminar|maqueta|cuadernillo", ("print", "mesh")),
    ("listen", {"es": "Escuchar", "en": "Listen"}, r"voz alta|escuch|\bvoces\b|cancion|sonido", ("audio", "voice")),
    ("sell", {"es": "Vender y publicar", "en": "Sell and publish"}, r"\bventas?\b|vend|publicacion|\bpublica(?:r|lo|la)?\b|lanzamiento|escaparate", ()),
    ("study", {"es": "Estudiar", "en": "Study"}, r"pregunt|leccion|repas|estudi|examen|simulacro|asignatura", ("card",)),
    ("play", {"es": "Jugar", "en": "Play"}, r"combate|entrenador|(?<!punto de )partida|jug(?:ar|ador)|retar|gimnasio|medalla|juego", ("game",)),
    ("dates", {"es": "Que no se pase", "en": "Not to miss it"}, r"plazo|avisa (?:antes|cuando (?:haya|baje|caiga|venza|llegue))|recordatorio|vigila|preparativos|\bviaje|caduc", ("deadline", "task")),
    ("money", {"es": "Compras y cuentas", "en": "Shopping and accounts"}, r"gasto|\bpago|recibo|movimiento|compra|precio|extracto|cartera|envio", ("expense", "product")),
    ("home", {"es": "Casa y cocina", "en": "Home and kitchen"}, r"receta|despensa|\bcasa\b|objeto", ("recipe", "item")),
    ("people", {"es": "Con alguien", "en": "With somebody"}, r"persona|contacto|regalo|\bamig|prometido|entrega", ("contact",)),
    ("show", {"es": "Enseñar", "en": "Show"}, r"presentacion|diapositiva|video|pagina web|poster|recorrido|clip|anima", ("deck", "video", "design")),
    ("draw", {"es": "Ilustrar y pintar", "en": "Illustrate and paint"}, r"dibuj|retrato|color|pinta|figura|personaje|tablero|foto", ("image", "style", "character")),
    ("data", {"es": "Sacar los datos", "en": "Get the data out"}, r"tabla|grafico|cifras|serie|columnas", ("table", "data", "model")),
    ("write", {"es": "Escribir y leer", "en": "Write and read"}, r"texto|capitulo|transcri|acta|borrador|nota|resum|informe|lugar", ("text", "quote", "document", "page", "place", "code")),
    ("keep", {"es": "Guardar con lo suyo", "en": "Keep with the rest"}, r"^(?:guarda|anade|archiva|enlaza|lo guarda|lo anade)|^deja .*enlazad", ("link",)),
)
GOAL_NAMES = {g[0]: g[1] for g in GOALS}
_GOAL_RX = tuple((g[0], re.compile(g[2])) for g in GOALS)
_GOAL_TYPE = {t: g[0] for g in reversed(GOALS) for t in g[3]}


def goal_of(does: str, gives: str, into: bool = False) -> str:
    said = low(does)
    if into and _GOAL_RX[-1][1].search(said) and not re.search(r"plazo|avisa", said):
        return "keep"
    for goal, pattern in _GOAL_RX[:-1]:
        if pattern.search(said):
            return goal
    return _GOAL_TYPE.get(fm.split_type(gives)[0] if gives else "", "keep")


#: What only some texts hold. A tool that reads one of these out of any text is right when that is what was asked, and a
#: poor thing to offer with a chapter in hand.
_HELD_BY_FEW = frozenset(("expense", "deadline", "contact", "product", "recipe", "task", "place", "item", "game", "mesh", "card"))


#: Things whose picture is them, or good enough. Printing the silhouette of the picture of a part, or of a page of a
#: chapter, is not printing the part nor the chapter.
_A_PICTURE_OF = frozenset(("image", "design", "character", "style", "place", "game", "item", "contact", "product", "recipe", "link"))


def through_a_picture(route: Any) -> bool:
    """Whether a route goes on with a picture of something that is more than its picture."""
    return route.start.base not in _A_PICTURE_OF and any(s.takes.startswith("image") for s in route.steps)


def by_its_description(route: Any) -> bool:
    """Whether what is seen of something (a character, a place) is made out of the words that describe it."""
    return route.start.base in _A_PICTURE_OF and route.steps[0].takes.startswith("text") and route.end.base in ("mesh", "image", "design")


_WORDS = {"document": "text", "page": "text", "quote": "text", "task": "text", "deadline": "text"}


def goes_over_it_again(route: Any) -> bool:
    """Whether a route makes something only to come back to what it was, or to work on it again: a policy read aloud and
    written down, a figure of somebody cut in parts when what was asked is to print it."""
    been = [_WORDS.get(b, b) for b in (route.start.base, *(s.out.base for s in route.steps))]
    return len(route.steps) > 1 and been[-1] in been[:-1]


def far_fetched(entry: Optional[dict[str, Any]], gives: str) -> bool:
    if not entry or entry.get("side") == "delivers" or not entry.get("types"):
        return False
    return all(fm.split_type(t)[0] in ("text", "page", "document") for t in entry["types"]) and fm.split_type(gives)[0] in _HELD_BY_FEW if gives else False


#: Results that are plainly another thing than the text they come from.
_ANOTHER_THING = frozenset(("audio", "deck", "video", "card", "image", "design", "mesh"))
_POINTS = re.compile(r"^(?:guarda|anade|archiva|enlaza|copia|lo |la |los )|\b(?:eso|esa|ese|esas|esos|lo que contiene|lo anade|lo guarda)\b")


def tells_itself(ability: "Ability") -> bool:
    """Whether its own sentence says it well to somebody who asked for nothing. «Lee un acta escrita» with a chapter in it, or
    «Añade cada línea a la lista de la compra», are right when they are looked for and nonsense as news."""
    entry = ability.entry
    if entry is None:
        return True
    if entry["into"] or ability.extra.get("far") or entry["quality"] == "guess" or ability.goal == "keep" or _POINTS.search(low(ability.does["es"])):
        return False
    if ability.extra.get("side") == "delivers" or not entry["types"]:
        return True
    first = fm.split_type(entry["types"][0])
    if first[0] not in ("text", "page", "document", "quote"):
        return True
    if first[1] and first[1] not in ("markdown", "plain", "html", "pdf", "docx", "epub"):
        return False                                                  # it wants subtitles, a calendar: a chapter only passes for one
    named = bool(ability.extra.get("core", frozenset()) & roots_of("texto capitulo documento papel pagina articulo"))
    return named or fm.split_type(str(ability.extra.get("gives") or "text"))[0] in _ANOTHER_THING


#: Something to be made, that is not there yet.
_NEW = re.compile(r"^(?:quiero |puedes |me )?(?:(?:haz(?:me|nos)?|hacer(?:me)?|haga|crea(?:r|me)?|genera(?:r|me)?|prepara(?:r|me)?|monta(?:r|me)?)\s+(?:una?|otr[oa]|unos|unas)"
                  r"|(?:make(?: me)?|create|build|generate)\s+(?:an?|another|some))\s+([a-z0-9]+)")
#: Orders to put one thing in another.
_PUTS = re.compile(r"^(?:llev|met|pon|anad|agreg|guard|sub|dej|mand|pas|us|incorpor|adjunt|asoci|vincul|enlaz|put|add|take|use|save|attach|keep|move)")


def _saying(ability: "Ability") -> set[str]:
    return {root for root, worth in ability.words.items() if worth >= 0.8}


def is_a(want: str, thing: dict[str, Any]) -> bool:
    """``want`` is ``app/kind`` or a material type."""
    app, slash, kind = want.partition("/")
    return bool(want) and ((thing["app"], thing["kind"]) == (app, kind) if slash else fm.split_type(thing["type"])[0] == want)


# ------------------------------------------------------------------------------------------------------------- abilities
@dataclass
class Ability:
    """One thing that can be done. ``key`` is the same from one version to the next: what is new today is told by it."""
    key: str
    app: str
    does: dict[str, str]
    source: str                                                       # material | tool | mode | procedure | facet | place
    goal: str = "keep"
    tool: str = ""
    entry: Optional[dict[str, Any]] = None                            # the declared material entry
    words: dict[str, float] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)
    reads: bool = False


_SYNONYMS = re.compile(r"(?:sin[oó]nimos|keywords|palabras clave|synonyms)\s*:\s*([^.\n]*(?:\.[^\s.][^.\n]*)*)", re.I)
_SPANISH = re.compile(r"[áéíóúñ¿¡]|\b(?:el|la|los|las|una?|de|del|con|para|por|que|al|en|mis?|sus?|sin|crear|ver|abrir|guardar|quitar|poner|editar|borrar|listar|buscar|importar|exportar|estado)\b", re.I)
_ENGLISH = re.compile(r"\b(?:the|of|and|with|from|to|an?|for|its?|every|new|this|that|by|is|are|or|one|set)\b", re.I)

#: Advice for whoever calls the tool, not what it does.
_TO_A_MODEL = re.compile(r"^(?:no (?:cuentes|uses|inventes|digas|repitas|llames)|nunca|siempre|s[oó]lo lee)\b|;", re.I)


def tool_says(tool: dict[str, Any]) -> tuple[dict[str, str], str]:
    """The short sentence of a tool in each language and its synonyms, from the way the family writes descriptions:
    «Add an object to a room. Guardar objeto nuevo. … Sinónimos: apunta que tengo, guarda en»."""
    text = " ".join(str(tool.get("description") or "").split())
    synonyms = " ".join(m.group(1) for m in _SYNONYMS.finditer(text))
    text = _SYNONYMS.split(text)[0]
    sentences = [s.strip(" .") for s in re.split(r"(?<=[.!?])\s+", text)[:6] if s.strip(" .")]
    parts = [p.strip(" .") for s in sentences for p in re.split(r"\s+(?:/|—|–|\|)\s+|\s+\((?=[^)]{6,}\)$)", s)]      # «Read a quote / Leer una cita», «… — borrar descarga»
    if len(parts) > len(sentences):
        sentences = [p.rstrip(")") for p in parts if p.strip(")")]
    es = next((s for s in sentences if len(s) <= 110 and _SPANISH.search(s) and len(_ENGLISH.findall(s)) <= 1 and "_" not in s and "`" not in s and not _TO_A_MODEL.search(s)), "")
    en = next((s for s in sentences if s != es and "_" not in s and not re.search(r"[áéíóúñ]", s)), sentences[0] if sentences else str(tool.get("name") or ""))
    en = en.split(": ")[0] if len(en) > 110 else en
    return {"es": es[:1].upper() + es[1:] or en[:110], "en": en[:110]}, synonyms


@dataclass
class Asked:
    text: str
    terms: list[tuple[str, dict[str, float]]] = field(default_factory=list)
    lean: list[float] = field(default_factory=list)                   # what each word weighs for its place: «el mapa de mi novela» is a map
    into: set[str] = field(default_factory=set)                       # types named after «a», «en», «como»: what it must become
    source: set[str] = field(default_factory=set)                     # types named after «de», «del», «con»: what there is
    at: list[bool] = field(default_factory=list)                      # words said after «en», «al», «con»: where something goes
    latest: bool = False
    url: str = ""
    asks: bool = False                                                # a question: something to know, not to make
    verb: bool = False                                                # it begins with what is to be done, and it is not only «make»
    body: str = ""                                                    # the words given to work on: «apunta: comprar pan»


_URL = re.compile(r"https?://\S+", re.I)
_OF = re.compile(r"\b(?:de|del|of|sobre|about)\s+(?:(?:el|la|los|las|mi|mis|tu|su|un|una|este|esta|the|my|a|an)\s+)?$")
_AT = re.compile(r"\b(?:en|al|a|con|dentro|como|in|into|to|on|with|as)\s+(?:(?:el|la|los|las|mi|mis|tu|su|un|una|este|esta|the|my|a|an)\s+)?$")
_LATEST = re.compile(r"\b(?:ultim[oa]s?|mas recientes?|latest|newest|last)\b")
_BECOMES = re.compile(r"\b(?:a|en|como|into|to|as)\s+(?:formato\s+)?(?:una?\s+|unos\s+|unas\s+|el\s+|la\s+|an?\s+|the\s+)?([a-z0-9]+)")
_WANTED = re.compile(r"^(?:una?|an?)\s+([a-z0-9]+)\b")                   # «una figura de Inés», without saying to make it
_FROM = re.compile(r"\b(?:de|del|con|from|with|este|esta|estos|estas|ese|esa|this|my|mi|mis)\s+(?:el\s+|la\s+|los\s+|las\s+|mi\s+|mis\s+|una?\s+|este\s+|esta\s+|my\s+|the\s+|an?\s+)?([a-z0-9]+)")


def read(text: Any, today: Optional[date] = None) -> Asked:
    raw = " ".join(str(text or "").split())[:600]
    found = _URL.search(raw)
    asked = Asked(raw, url=found.group().rstrip(").,;»\"'") if found else "")
    spoken = _URL.sub(" ", raw)
    head, colon, tail = spoken.partition(": ")
    if colon and len(tail) > 3 and len(head) < 90:
        asked.body, spoken = tail.strip(), head
    quoted = re.search(r"«([^»]{12,})»|“([^”]{12,})”|\"([^\"]{12,})\"", raw)
    if quoted and not asked.body:
        asked.body = next(g for g in quoted.groups() if g)
    folded = low(spoken).lstrip(" ¿¡«\"")
    for pattern, instead in _PHRASES:
        folded = pattern.sub(instead, folded)
    if re.search(r"\b(?:oir|oirl[oae]s?|escuch\w+|leeme\w*|listen|hear)\b", folded):
        folded = _ON_THE_WAY.sub("", folded)
    folded = _AMOUNT.sub(" ", folded)
    folded = _WHILE.sub(" escuchar", folded)                          # «mientras cocino»: to be listened to, and nothing about cooking
    asked.asks = bool(_ASKS.match(folded)) and not _MAY.match(spoken.strip()) and not (_LET.match(folded) and "é" not in spoken[:6].lower() and "¿" not in spoken)
    asked.latest = bool(_LATEST.search(folded))
    when = read_when(folded, today) if today else None
    folded += "".join(" " + said for pattern, said in _IDIOMS if pattern.search(folded))
    for word in [*_BECOMES.findall(folded), *_MADE.findall(folded)]:
        asked.into.update(TYPE_WORDS.get(word, {}))
        if word in FORMATS:
            asked.into.add("format:" + FORMATS[word])
    asked.into.update(TYPE_WORDS.get(said.group(1), {}) if (said := _WANTED.match(folded)) else {})
    ends = WORD.findall(folded)
    if not asked.into and len(ends) > 1 and ends[-2] not in STOP and (_FORMS.get(ends[0]) or stem(ends[0])) in _MAKING:      # «pásalo audio», as it is heard
        asked.into.update(TYPE_WORDS.get(ends[-1], {}))
    for word in _FROM.findall(folded):
        asked.source.update(TYPE_WORDS.get(word, {}))
    seen: set[str] = set()
    first = next((h.group() for h in WORD.finditer(folded) if h.group() not in EMPTY or h.group() in _MAKING_SAID), "")
    asked.verb = bool(_IMPERATIVE.match(first)) and (_FORMS.get(first) or stem(first)) not in _MAKING
    if "?" in spoken and not asked.verb and (_FORMS.get(first) or stem(first)) not in _MAKING and not _LET.match("que " + folded) and not _PLEASE.match(folded):
        asked.asks = True                                             # «¿esta frase suena a mí?», «is it still under warranty?»
    for hit in WORD.finditer(folded):
        word = hit.group()
        if (word in EMPTY and word not in FORMATS) or len(word) < 2 and not word.isdigit():
            continue
        if when and when.start <= hit.start() and hit.end() <= when.end:
            continue
        many = ways(word)
        root = next(iter(many))
        if root not in seen:
            seen.add(root)
            asked.terms.append((word, many))
            asked.at.append(bool(_AT.search(folded[:hit.start()])))
            asked.lean.append((0.3 if asked.into else 0.6) if root in _MAKING else 0.5 if root in _COMMON else 0.6 if _OF.search(folded[:hit.start()]) else 1.0)
    return asked


# ------------------------------------------------------------------------------------------------------------ the search
@dataclass
class Plan:
    ability: Ability
    score: float
    act: float                                                        # how much of what was said is about doing
    thing: Optional[dict[str, Any]] = None
    into: Optional[dict[str, Any]] = None
    route: Any = None                                                 # materials_graph.Route
    guessed: bool = False                                             # the thing was not named: it is the last one that fits
    others: list[dict[str, Any]] = field(default_factory=list)
    loose: Optional[dict[str, str]] = None                            # {"url"} or {"text"}
    covers: tuple[float, ...] = ()
    sure: bool = False                                                # good enough to be the answer
    missed: tuple[str, ...] = ()                                      # what was said and nothing in it answers


def _kind_words(row: dict[str, Any]) -> frozenset[str]:
    return frozenset(_OF_TYPE.get(fm.split_type(row["type"])[0], ()))


class Catalogue:
    """Everything that can be done with the installed apps. ``tools`` is ``{app: [tool, …]}``, ``more`` ready abilities,
    ``about`` what each app is for, in its own words."""

    def __init__(self, registry: Any, tools: Optional[dict[str, list[dict[str, Any]]]] = None, more: Iterable[Ability] = (),
                 about: Optional[dict[str, str]] = None):
        self.reg = registry
        self.about: dict[str, dict[str, float]] = {}
        for app, text in (about or {}).items():
            bag = self.about.setdefault(app, {})
            add_words(bag, text, 0.42)
            add_words(bag, f"{registry.names.get(app, app)} {app}", 0.6)
        self.abilities: dict[str, Ability] = {}
        self._entry: dict[int, Ability] = {}
        for side, app, entry in [("accepts", a, e) for a, e in registry.accepts] + [("delivers", a, e) for a, rows in registry.delivers.items() for e in rows]:
            self._add_entry(side, app, entry)
        declared: dict[tuple[str, str], list[Ability]] = defaultdict(list)
        for ability in self.abilities.values():
            declared[(ability.app, ability.tool)].append(ability)
        shared = Counter(name for rows in (tools or {}).values() for name in {str(t.get("name")) for t in rows or () if isinstance(t, dict)})
        for app, rows in (tools or {}).items():
            for tool in rows or ():
                if not isinstance(tool, dict) or not tool.get("name"):
                    continue
                if (app, tool["name"]) not in declared and not tool["name"].startswith("family_") and shared[tool["name"]] < 6:      # the plumbing every app has is nothing to do
                    self._add_tool(app, tool)
                for ability in declared.get((app, tool["name"]), ()):      # what its own catalogue also calls it
                    says, synonyms = tool_says(tool)
                    several = 0.7 if len(declared[(app, tool["name"])]) > 1 else 1.0
                    ability.extra.setdefault("also", synonyms)
                    add_words(ability.words, synonyms, 0.85 * several)
                    add_words(ability.words, says["es"], 0.8 * several)
        for ability in more:
            self.abilities[ability.key] = ability
        self.order = list(self.abilities.values())
        self.at = {a.key: i for i, a in enumerate(self.order)}
        self.posts: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for i, ability in enumerate(self.order):
            for root, worth in ability.words.items():
                self.posts[root].append((i, worth))
        self._next: dict[tuple, list[Any]] = {}
        self._reach: dict[tuple, dict[int, Any]] = {}
        self._into: dict[tuple, Any] = {}
        self._things: dict[tuple, dict[str, float]] = {}
        self._kept: Optional[dict[str, frozenset[str]]] = None

    # -- reading the declarations ------------------------------------------------------------------------------------------
    def _add_entry(self, side: str, app: str, entry: dict[str, Any]) -> None:
        if entry.get("handoff"):
            return                                                    # the old way in: only the app's name, no sentence to find it by
        gives = entry["gives"][0] if entry["gives"] else {}
        kind = gives.get("kind") or entry.get("into") or ""
        type_ = gives.get("type") or (self.reg.type_of_kind(app, kind) if kind else "")
        bag: dict[str, float] = {}
        for said in entry["does"].values():
            does, _, after = re.sub(r" (?:para|so that|so it|in order to|to|for) (?!(?:el|la|los|las|un|una|su|the|a|an|its) )", "\n", said, count=1).partition("\n")
            add_words(bag, does, 1.0)
            add_words(bag, after, FOR)                                # «…, para imprimirla»: what it is good for, not what it does
        add_words(bag, entry["tool"].replace("_", " "), 0.65)
        label = (self.reg.kinds.get((app, kind)) or {}).get("label") or {}
        add_words(bag, " ".join(label.values()), 0.85)
        for root, worth in _OF_TYPE.get(fm.split_type(type_)[0] if type_ else "", {}).items():
            bag.setdefault(root, worth * 0.8)
        if type_ and "/" in type_:
            add_words(bag, type_.split("/")[1], 0.9)
        for root in roots_of(_GOOD_FOR.get(fm.split_type(type_)[0] if type_ else "", "")):       # a part is there to be printed, whether its sentence says it or not
            bag[root] = max(bag.get(root, 0.0), GOOD)
        for root, worth in self.about.get(app, {}).items():
            bag.setdefault(root, worth)
        key, n = f"{app}:{entry['id']}" + (f"@{entry['into']}" if entry.get("into") else ""), 1
        while key in self.abilities:                                  # the same tool for other materials: another way in
            n += 1
            key = re.sub(r"~\d+$", "", key) + f"~{n}"
        self.abilities[key] = self._entry[id(entry)] = Ability(
            key, app, dict(entry["does"]), "material", goal_of(entry["does"]["es"], type_, bool(entry.get("into"))), entry["tool"], entry, bag,
            {"side": side, "gives": type_, "core": roots_of(entry["does"]["es"]), "far": far_fetched(entry, type_)})

    def _add_tool(self, app: str, tool: dict[str, Any]) -> None:
        name = str(tool["name"])
        says, synonyms = tool_says(tool)
        bag: dict[str, float] = {}
        add_words(bag, synonyms, 0.95)
        spoken = low(f"{synonyms}. {says['es']}. {says['en']}")
        add_words(bag, " ".join(said for pattern, said in _IDIOMS if pattern.search(spoken)), 0.9)
        add_words(bag, says["es"], 1.0)
        add_words(bag, says["en"], 0.95)
        add_words(bag, name.replace("_", " "), 0.7)
        for root, worth in self.about.get(app, {}).items():
            bag.setdefault(root, worth)
        notes = tool.get("annotations") if isinstance(tool.get("annotations"), dict) else {}
        self.abilities[f"{app}:{name}"] = Ability(f"{app}:{name}", app, says, "tool", goal_of(says["es"], ""), name, None, bag, {"also": synonyms, "core": roots_of(says["es"]),
                                                             "ends": bool(roots_of(f"{name.replace('_', ' ')} {says['es'].split(' ')[0]}") & _ENDS)},
                                                 reads=notes.get("readOnlyHint") is True)

    def _houses(self) -> dict[str, frozenset[str]]:
        """What each app keeps, by the words it calls it: games, recipes, expenses."""
        if self._kept is None:
            kept: dict[str, set[str]] = defaultdict(set)
            for (app, _), thing in self.reg.kinds.items():
                kept[app] |= roots_of(" ".join(thing["label"].values()))
            self._kept = {app: frozenset(roots) for app, roots in kept.items()}
        return self._kept

    def ability_of(self, step: Any) -> Optional[Ability]:
        return self._entry.get(id(step.entry))

    # -- how to get there, kept: it depends on what the thing is, not on which ------------------------------------------------------
    def _steps(self, held: Any, start: Any) -> list[Any]:
        """The tools that take ``held``, with their cost. Unlike the graph, what the thing's own app does with it counts
        too, also when it gives the same type: a shorter model, a mock exam, the tables of a document."""
        key = (held.key, held.formats)
        if key not in self._next:
            rows = list(self.reg.steps_from(held))
            for app, entry in self.reg.accepts:
                if app == held.app and entry["into"] is None and not entry["outside"] and not entry.get("handoff"):
                    way = self.reg.enters(held, app, entry)
                    rows += [Step(app, entry["tool"], entry, way[0], i, self.reg._out(app, entry, give), way[1]) for i, give in enumerate(entry["gives"][:1])
                             if way and (app, give.get("kind")) != (held.app, held.kind)]
            self._next[key] = [s for s in rows if s.give == 0 and self.ability_of(s) is not None]
        return self._next[key]

    def reach(self, start: Any, status: Callable[[str], dict[str, Any]], trust: Any = None) -> dict[int, Any]:
        """``{id of an ability: its best route}`` for all that can be done from ``start`` in one or two steps."""
        key = (start.key, start.formats)
        if key in self._reach:
            return self._reach[key]
        cost, best = {}, {}
        firsts = sorted(((self.reg._cost(s, status, trust), n, s) for n, s in enumerate(self._steps(start, start))), key=lambda r: r[:2])
        for much, _, step in firsts:
            name = id(self.ability_of(step))
            if much < cost.get(name, 99.0):
                cost[name], best[name] = much, (step,)
        halfway: set[str] = set()
        for much, _, step in firsts:
            held = step.out
            if held.base not in fm.PIVOTS or held.base == start.base or held.key in halfway:
                continue
            halfway.add(held.key)
            for after in self._steps(held, start):
                if after.out.base == start.base and not after.out.thing or after.app == start.app and after.entry["side"] == "accepts" and after.out.base == start.base:
                    continue
                if after.entry["quality"] == "guess" and step.entry["quality"] == "guess":
                    continue
                name, total = id(self.ability_of(after)), much + self.reg._cost(after, status, trust) + 0.6
                if total < cost.get(name, 99.0):
                    cost[name], best[name] = total, (step, after)
        apps = [start.app] if start.thing else []
        self._reach[key] = {name: Route(start, list(steps), steps[-1].out, "", cost[name], self.reg._blocked([*apps, *(s.app for s in steps)], status)) for name, steps in best.items()}
        return self._reach[key]

    def way_into(self, holder: Any, ability: Ability, status: Any, trust: Any = None) -> Any:
        """``holder`` added to a thing by an ability of the kind «add to»."""
        key = (holder.key, holder.formats, ability.key)
        if key not in self._into:
            way = self.reg.enters(holder, ability.app, ability.entry)
            entry = ability.entry
            out = self.reg._out(ability.app, entry, entry["gives"][0]) if entry["gives"] else self.reg.holder(ability.app, entry["into"])
            step = Step(ability.app, ability.tool, entry, way[0], 0, out, way[1]) if way else None
            self._into[key] = Route(holder, [step], out, "", self.reg._cost(step, status, trust), self.reg._blocked([holder.app, ability.app], status)) if step else None
        return self._into[key]

    def forget_routes(self) -> None:
        """The state of the apps is another, or something failed: work the ways out again."""
        self._reach, self._into = {}, {}

    def holder(self, row: dict[str, Any]) -> Any:
        return self.reg.holder(row["app"], row["kind"], type_=row["type"], formats=row.get("formats") or ())

    def place(self, text: str) -> str:
        """The app that is for what a few words say («el correo», «las recetas»), when one stands out; else empty."""
        asked = read(text)
        if not asked.terms:
            return ""
        many: dict[str, float] = defaultdict(float)
        for ability in self.order:                                    # how much of what it does is about that
            many[ability.app] += min(self.answers(ability.words, asked)) >= 0.7
        holds: dict[str, float] = defaultdict(float)
        for (app, _), thing in self.reg.kinds.items():                # and whether it keeps things called that
            bag: dict[str, float] = {}
            add_words(bag, " ".join(thing["label"].values()), 1.0)
            holds[app] = max(holds[app], min(self.answers(bag, asked)))
        scores = sorted(((2 * min(self.answers(bag, asked)) + holds[app] + 0.6 * math.log1p(many.get(app, 0.0)), app) for app, bag in self.about.items()), reverse=True)
        return scores[0][1] if scores and scores[0][0] >= 0.8 and (len(scores) < 2 or scores[0][0] >= 1.2 * scores[1][0]) else ""

    # -- an intention -----------------------------------------------------------------------------------------------------------
    def cover(self, asked: Asked) -> tuple[list[float], dict[int, list[float]]]:
        """The weight of each word asked and, for every ability that answers some, how well it answers each."""
        total, weights = max(1, len(self.order)), []
        rows: dict[int, list[float]] = {}
        for n, (_, many) in enumerate(asked.terms):
            seen = 0
            for root, worth in many.items():
                for i, much in self.posts.get(root, ()):
                    seen += worth == 1.0 and much >= 0.7
                    row = rows.setdefault(i, [0.0] * len(asked.terms))
                    row[n] = max(row[n], worth * much)
            weights.append((0.35 + 0.65 * math.log(1 + total / (1 + seen)) / math.log(1 + total)) * asked.lean[n])
        return weights, rows

    @staticmethod
    def _goes_in(row: dict[str, Any], asked: "Asked", spoken: frozenset[str]) -> bool:
        """Is it where the sentence puts the other thing: named, and first named after «a», «en» or «con»."""
        own = roots_of(row.get("title"))
        order = int(bool(asked.terms) and low(asked.text).startswith(asked.terms[0][0]))
        n = next((n for n, (_, many) in enumerate(asked.terms) if any(root in own for root, worth in many.items() if worth >= 0.9)), 0)
        # «Mete a Bastián en el vídeo»: what comes right after the order is what is put, unless it is for somebody («mándale a Marta…»).
        return (n > order or re.match(r"\w+les?\b", low(asked.text)) is not None) and asked.at[n] and 2 * len(own & spoken) >= len(own)

    def thing_words(self, row: dict[str, Any]) -> dict[str, float]:
        key = (row["uri"], row.get("title"), row.get("summary"), (row.get("project") or {}).get("title"))
        kept = self._things.get(key)
        if kept is not None:
            return kept
        if len(self._things) > 60_000:
            self._things.clear()
        bag = self._things[key] = {}
        add_words(bag, row.get("title"), 1.0)
        add_words(bag, " ".join(((self.reg.kinds.get((row["app"], row["kind"])) or {}).get("label") or {}).values()), 0.9)
        add_words(bag, (row.get("project") or {}).get("title"), 0.75)
        add_words(bag, row.get("summary"), 0.6)
        for root, worth in _OF_TYPE.get(fm.split_type(row["type"])[0], {}).items():
            bag.setdefault(root, worth)
        for root, worth in self.about.get(row["app"], {}).items():
            bag.setdefault(root, 1.4 * worth)
        return bag

    @staticmethod
    def answers(bag: dict[str, float], asked: Asked) -> list[float]:
        return [max((worth * bag.get(root, 0.0) for root, worth in many.items()), default=0.0) for _, many in asked.terms]

    def plan(self, asked: Asked, things: list[dict[str, Any]], *, status: Callable[[str], dict[str, Any]], trust: Any = None, used: Optional[dict[str, int]] = None,
             near: Optional[dict[str, float]] = None, chosen: Optional[dict[str, float]] = None, latest: Callable[[Iterable[str], int], list[dict[str, Any]]] = lambda wants, n: [], limit: int = 6,
             fixed: bool = False) -> list[Plan]:
        """The best things to do for what was said. ``things`` are the ones it may be about (rows of the materials facet,
        best first); ``fixed`` when they are chosen already and nothing else will do."""
        if not asked.terms and not asked.url and not asked.body and not fixed:
            return []
        weights, rows = self.cover(asked)
        numbers = {n for n, (word, _) in enumerate(asked.terms) if word.isdigit()}      # «capítulo 3» is a name: «en tres pasadas» does not answer it
        if numbers:
            rows = {i: [0.0 if n in numbers else v for n, v in enumerate(row)] for i, row in rows.items()}
        whole, used, near, chosen = sum(weights) or 1.0, used or {}, near or {}, chosen or {}
        nothing = [0.0] * len(asked.terms)
        spoken = frozenset(root for _, many in asked.terms for root in many)
        act_of = {i: sum(w * v for w, v in zip(weights, row)) / whole for i, row in rows.items()}
        for key, close in near.items():                               # what means the same without sharing a word
            i = self.at.get(key)
            if i is not None and close > 0:
                act_of[i] = act_of.get(i, 0.0) + NEAR * close
                rows.setdefault(i, nothing)
        for key, alike in chosen.items():                             # what he did the other times he said it
            i = self.at.get(key)
            if i is not None:
                act_of[i] = max(act_of.get(i, 0.0), 0.3)
                rows.setdefault(i, nothing)
        found: dict[str, Plan] = {}
        # What it begins with is what is to be done: an ability that does not say so is not it, however well it knows the thing.
        verb = bool(asked.verb and asked.terms)
        # What it must become counts when something here gives it.
        becomes = any(f"format:{g.partition('/')[2]}" in asked.into or fm.split_type(g)[0] in asked.into for a in self.order if (g := str(a.extra.get("gives") or "")))
        held = [(t, self.answers(self.thing_words(t), asked)) for t in things[:14]]
        new = _NEW.match(low(asked.text))                             # «haz un tráiler de la novela» is not about the trailer there is
        at_new = next((n for n, (word, _) in enumerate(asked.terms) if new and word == new.group(1)), None)
        if at_new is not None and not fixed:
            held = [(t, [0.0 if n == at_new else v for n, v in enumerate(said)]) for t, said in held]
        houses = {app for app, roots in self._houses().items() if any(root in roots and worth == 1.0 for _, many in asked.terms for root, worth in many.items())}

        # The app the rest of the sentence is about, when it does not have the thing that is named: «Bastián en un combate» is to take him there.
        about = ""
        if held and max(held[0][1], default=0.0) >= 0.9:
            rest = [w * (v < 0.6) for w, v in zip(weights, held[0][1])]
            near_to = sorted(((sum(w * v for w, v in zip(rest, self.answers(bag, asked))), app) for app, bag in self.about.items()), reverse=True)
            if near_to and near_to[0][0] >= 0.2 * sum(rest) > 0 and (len(near_to) < 2 or near_to[0][0] >= 1.8 * near_to[1][0]) and near_to[0][1] != held[0][0]["app"]:
                about = near_to[0][1]

        # What is to be made, when it is not something he has: the first thing it says.
        heads = [] if asked.asks or verb and held and max(held[0][1], default=0.0) >= 0.9 else [{root for root, worth in many.items() if worth == 1.0} for _, many in asked.terms[:2]]

        clear = {fm.split_type(t["type"])[0] for t, said in held if any(v > 0.95 for v in said) and roots_of(t.get("title")) & spoken}      # of what kind is what it names

        # «El mapa de la costa» is not another thing of the costa, nor one it does not name.
        said_of = {t["uri"]: roots_of(t.get("title")) & spoken for t, _ in held}
        lesser = {uri for uri, some in said_of.items() if any(some < more and (some or len(more) > 1) for more in said_of.values())}

        def put(i: int, *, row=None, thing=None, said=None, into=None, into_said=None, route=None, loose=None, guessed=False, place=0) -> None:
            ability, act, does = self.order[i], act_of.get(i, 0.0), row or rows.get(i) or nothing
            pairs = [max(a, 0.96 * s, 0.96 * t) for a, s, t in zip(does, said or nothing, into_said or nothing)]
            cover = sum(w * v for w, v in zip(weights, pairs)) / whole
            if (makes := ability.extra.get("makes")) and heads and (heads[0] & makes.keys() or len(heads) > 1 and heads[0] & _saying(ability) and heads[1] & makes.keys()):
                cover = act = max(cover, 0.92)                        # «un gancho de pared para la mochila, 8 kg»: the rest says how he wants it
            gives = str(ability.extra.get("gives") or "")
            base = fm.split_type(gives)[0] if gives else ""
            more, less = 0.0, 0.0                                     # what speaks for it, worth as much as it answers; what speaks against it
            if becomes and (base in asked.into or f"format:{gives.partition('/')[2]}" in asked.into):
                more += 0.3
            elif becomes and ability.source == "material":
                less += 0.1
            if thing is not None:
                own = fm.split_type(thing["type"])[0]
                more += 0.08 if own in asked.source else 0.0
                less += (0.12 if own in asked.into and base not in asked.into else 0.0) + 0.015 * min(place, 12) + (0.10 if guessed and ability.source != "place" else 0.0) + (0.45 if thing["uri"] in lesser and not fixed and ability.source != "place" else 0.35 if guessed and own in clear else 0.0)      # «dibuja a Inés» is not for whoever else can be drawn
                if not fixed:                                         # it answers for the thing and not for what is to be done with it
                    left = [w * (1.0 - max(s, t)) for w, s, t in zip(weights, said or nothing, into_said or nothing)]
                    done = sum(w * max(0.0, a - max(s, t)) for w, a, s, t in zip(weights, does, said or nothing, into_said or nothing))
                    less += MUTE * max(0.0, 1.0 - done / max(1e-6, 0.6 * sum(left))) if sum(left) > 0.04 * whole else 0.0
            if route is not None:
                less += (0.22 if through_a_picture(route) else 0.0) + 0.14 * (len(route.steps) - 1) + (0.25 if route.blocked else 0.0) + (TWICE if goes_over_it_again(route) else 0.0) + (0.08 if by_its_description(route) else 0.0)      # with a picture of it is not with it
                more += 0.10 * route.score + (THERE if about and thing is held[0][0] and ability.app == about and len(route.steps) == 1 and route.steps[0].takes.split("/")[0] == own else 0.0)
            elif ability.source == "material":                        # known how, with nothing of his to do it with
                less += 0.22
            if loose is not None:
                more += 0.35
            core = ability.extra.get("core")
            if core:                                                  # the rest of its sentence was asked for too, or is it about something else
                more += 0.22 * len(core & (spoken | (_kind_words(thing) if thing else frozenset()))) / len(core)
            if thing is not None and thing["app"] == ability.app:      # what its own app does with it comes first to mind
                more += 0.08
            if ability.app in houses:                                 # and what is done where such things are kept
                more += HOUSE
            if into is not None and into["uri"] in places:            # it says where it has to go
                more += 0.15
            if ability.source == "place" and ability.extra["note"]["try"].get("open"):      # it is one touch away, and needs nobody
                more += 0.08
            if ability.source == "tool":                              # and later still one whose only sentence is written for a model
                less += TOOL + (0.0 if asked.asks else 0.03 if ability.reads else 0.0) + (0.06 if ability.does["es"] == ability.does["en"] else 0.0)
                if ability.extra.get("ends") and (asked.asks or not spoken & _ENDS):      # nobody is offered to delete what he did not ask to delete
                    less += 0.5
            if asked.asks:
                more += 0.12 if ability.source == "tool" and ability.reads else 0.0
                less += (0.0 if ability.reads else 0.04) if ability.source == "tool" else 0.25 if ability.source == "material" else 0.0
            score = cover + more * min(1.0, cover / 0.7) - less + NEAR * near.get(ability.key, 0.0) + min(0.06, 0.02 * used.get(ability.key, 0))
            without = tuple(word for (word, _), value, lean in zip(asked.terms, pairs, asked.lean) if value < 0.3 and lean >= 0.6)
            alone = ability.source == "tool" and len(asked.terms) < 2 and not (verb or asked.asks or fixed)                      # one word looks for a thing: it orders nothing
            sure = not alone and score >= (0.62 if ability.source != "tool" or not without and act >= 0.35 else 0.8) and act >= 0.12 and (not verb or does[0] >= 0.4 or near.get(ability.key, 0.0) >= 0.5) and (route is None or len(route.steps) == 1 or score >= 0.8) or ability.key in chosen
            plan, before = Plan(ability, score, act, thing, into, route, guessed, [], loose, tuple(pairs), sure,
                                without), found.get(ability.key)
            if before is None or score > before.score + 1e-9:
                if before is not None:
                    plan.others = ([before.thing] if before.thing else []) + before.others
                found[ability.key] = plan
            elif thing:
                before.others.append(thing)

        # «Lleva el contrato a la mudanza»: one thing put in another, both by their name; how each app says it does not matter.
        places = [t["uri"] for t, _ in held if self._goes_in(t, asked, spoken)] if len(held) > 1 and _PUTS.match(low(asked.text)) else []
        first = int(bool(asked.terms) and low(asked.text).startswith(asked.terms[0][0]))      # the order itself, when it was not left out as empty
        for t in (t for t, _ in held if t["uri"] in places):
            for i, ability in enumerate(self.order):
                if ability.entry is not None and ability.entry["into"] and (ability.app, ability.entry["into"]) == (t["app"], t["kind"]):
                    act_of[i] = max(act_of.get(i, 0.0), 0.35)
                    rows[i] = [max(v, 0.85 if n < first else 0.0) for n, v in enumerate(rows.get(i) or nothing)]
        best = sorted((i for i, act in act_of.items() if act > (0.0 if fixed else 0.10)), key=lambda i: -act_of[i])
        if asked.terms and next(iter(asked.terms[0][1])) in _ENDS:    # to do away with something: nothing else will do, and what does it is asked to Faustus
            best = [i for i in best if self.order[i].extra.get("ends")]
        doable = [i for i in best if self.order[i].source == "material"][:60]
        for place, (thing, said) in enumerate(held):                  # with the things it names
            holder = self.holder(thing)
            reach = self.reach(holder, status, trust)
            for i in doable:
                ability = self.order[i]
                if ability.entry["into"]:                             # added to another thing it names: both have to be named
                    for other_place, (target, target_said) in enumerate(held):
                        if target["uri"] == thing["uri"] or (ability.app, ability.entry["into"]) != (target["app"], target["kind"]):
                            continue
                        route = self.way_into(holder, ability, status, trust)
                        own = [w * (a - max(b, c)) > 0.12 for w, a, b, c in zip(weights, said, target_said, rows[i])]
                        its = [w * (b - max(a, c)) > 0.12 for w, a, b, c in zip(weights, said, target_said, rows[i])]
                        # What the ability says too («Guarda el papel: factura o manual») does not stop it from being their name.
                        one = any(own) or any(w * (a - b) > 0.12 and a > 0.95 for w, a, b in zip(weights, said, target_said))
                        two = any(its) or any(w * (b - a) > 0.12 and b > 0.95 for w, a, b in zip(weights, said, target_said)) or target["uri"] in places and thing["uri"] not in places
                        if route is not None and one and two:
                            put(i, thing=thing, said=said, into=target, into_said=target_said, route=route, place=place + other_place + (0 if (asked.at[its.index(True)] if any(its) else True) else 8))
                    continue
                route = reach.get(id(ability))
                if route is not None:
                    row = rows[i]
                    for step in route.steps[:-1]:                     # what it goes through also answers
                        other = self.ability_of(step)
                        if other is not None:
                            row = [max(a, 0.6 * b) for a, b in zip(row, self.answers(other.words, asked))]
                    put(i, row=row, thing=thing, said=said, route=route, place=place, guessed=not fixed and max(said, default=0.0) < 0.8)
        if not fixed:
            for loose, type_ in (({"url": asked.url}, "link/url"), ({"text": asked.body}, "text/plain")):    # with what was pasted
                if not next(iter(loose.values())):
                    continue
                for route in self.reach(self.reg.loose(type_), status, trust).values():
                    put(self.at[self.ability_of(route.steps[-1]).key], route=route, loose=loose)
            for i in best[:14]:                                       # nothing named will do: the last thing that fits
                ability = self.order[i]
                if ability.source != "material" or ability.key in found or ability.entry["into"] or act_of[i] < 0.2:
                    continue
                accepts = ability.extra["side"] == "accepts"
                wants = [*(fm.split_type(t)[0] for t in ability.entry["types"]), *ability.entry["kinds"]] if accepts else [f"{ability.app}/{k}" for k in ability.entry["from"]]
                fits = []
                for row in latest(wants, 12):
                    route = self.reach(self.holder(row), status, trust).get(id(ability))
                    if route is not None and len(route.steps) == 1:
                        fits.append((row, route))
                if fits:
                    put(i, thing=fits[0][0], route=fits[0][1], guessed=True)
                    found[ability.key].others = [r for r, _ in fits[1:6]]
                else:
                    put(i)
            named = held[0] if held and max(held[0][1], default=0.0) >= 0.9 else None
            # The apps that can take what is named: there it has to go in first, and none of their tools knows of it yet.
            takes = {self.order[self.at[self.ability_of(r.steps[0]).key]].app for r in self.reach(self.holder(named[0]), status, trust).values() if len(r.steps) == 1 and self.ability_of(r.steps[0])} if named else set()
            for i in best[:40]:
                if self.order[i].source == "place" and (want := self.order[i].extra["with"]):      # a page that opens with a thing of his in it: the one he names, or the last
                    his = [(t, said) for t, said in held if is_a(want, t) and max(said, default=0.0) >= 0.5] or [(t, None) for t in latest([want], 6)]
                    if his:
                        put(i, thing=his[0][0], said=his[0][1], guessed=his[0][1] is None and len(his) > 1)
                        found[self.order[i].key].others = [t for t, _ in his[1:]]
                elif self.order[i].source != "material":
                    near_it = 0.3 if self.order[i].source == "place" else 0.9 if named and named[0]["app"] == self.order[i].app else 0.45 if self.order[i].app in takes else 0.75      # a page that opens without it is about something else
                    put(i, thing=named[0] if named and self.order[i].source != "place" else None, said=[near_it * v for v in named[1]] if named else None)
        else:
            for thing, said in held[:1]:
                for i in best[:40]:
                    if self.order[i].source == "place" and is_a(self.order[i].extra["with"], thing):
                        put(i, thing=thing, said=said)
        best_score = max((p.score for p in found.values()), default=0.0)     # what answers much worse than the best is noise, unless it is what he chose
        out = sorted((p for p in found.values() if fixed or p.score > best_score - 0.3 or p.ability.key in chosen), key=lambda p: (-p.score - 1.2 * chosen.get(p.ability.key, 0.0) ** 2, p.ability.key))
        shown, seen = [], set()
        for plan in out:                                              # one tool that takes two materials is one thing to do
            same = (plan.ability.app, plan.ability.does["es"]) if plan.ability.source != "tool" or plan.ability.does["es"] != plan.ability.does["en"] else ("", "")      # one that has no words of its own for him: Faustus is asked what he said, once
            if same in seen:
                continue
            seen.add(same)
            uris = {plan.thing["uri"]} if plan.thing else set()
            plan.others = [t for t in plan.others if not (t["uri"] in uris or uris.add(t["uri"]))][:6]
            shown.append(plan)
            if len(shown) >= limit:
                break
        return shown


__all__ = ["Ability", "Asked", "Catalogue", "GOALS", "GOAL_NAMES", "Plan", "add_words", "far_fetched", "goal_of", "is_a", "read", "roots_of", "tells_itself", "through_a_picture", "tool_says", "ways"]
