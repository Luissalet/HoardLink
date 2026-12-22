"""Write the rules ``fam_prose`` reads: ``hoard_link/_data/prose.json`` and its Node twin ``js/hoard-commons/prose-data.js``.

The rules live here, in Spanish and in English, as short patterns; both files are generated and committed::

    python scripts/build_prose_data.py            # rewrite both
    python scripts/build_prose_data.py --check    # exit 1 when a generated file is stale

How to write a pattern:

* lowercase (the engine compares against the text in lowercase, one character per character); a space matches any run of
  spaces; the ends of the pattern are word boundaries unless ``nb`` is given;
* ``cs`` compares against the text as written, for patterns that need capitals;
* ``at``: ``doc`` (only opening the text), ``end`` (only in its last paragraph), ``block`` (opening a paragraph),
  ``sent`` (opening a sentence), ``close`` (closing a paragraph);
* ``fix``: the replacement when it is mechanical and safe (``$1`` is a group); the first letter keeps its case;
* a group named ``x`` narrows what is marked.

Grades, one letter per genre in the order of :data:`GENRES`: ``F`` a fault, ``C`` to look at, ``N`` a note that only
matters when it piles up, ``-`` off. ``tune`` (``scripts/prose_tune.json``) holds what was measured on real texts: the
density at which a note stops being one, and the weights of the verdict.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "hoard_link" / "_data" / "prose.json"
OUT_JS = ROOT / "js" / "hoard-commons" / "prose-data.js"
WORDS = ROOT / "hoard_link" / "_data" / "prose-words.json"               # how often people use each word, counted on the texts that tuned the rest
OUT_WORDS = ROOT / "js" / "hoard-commons" / "prose-words.js"
TUNE = Path(__file__).resolve().with_name("prose_tune.json")
LINES = Path(__file__).resolve().with_name("prose_lines.json")          # one line of dialogue, one gesture: [group, weight, es, en]
GLOSSARY = ROOT / "docs" / "commons" / "glossary.md"                    # its tables «Palabras» and «Words» are the vetoed words of the interface

GENRES = ("novel", "mail", "report", "essay", "diary", "ui", "docs", "general")
RULES: list[dict[str, Any]] = []


def rule(id: str, group: str, grades: str, why: tuple[str, str], hint: tuple[str, str], *, es: tuple = (), en: tuple = (),
         weight: float = 1.0, where: Optional[str] = None, at: Optional[str] = None, detector: bool = False) -> None:
    """One rule. ``why`` and ``hint`` are ``(Spanish, English)``; ``where`` is ``narration`` or ``speech``."""
    assert len(grades) == len(GENRES), id
    RULES.append({"id": id, "group": group, "grades": grades, "why": {"es": why[0], "en": why[1]}, "hint": {"es": hint[0], "en": hint[1]},
                  "es": list(es), "en": en if en == "es" else list(en), "weight": weight, "where": where, "at": at, "detector": detector})


def p(pattern: str, **options: Any) -> tuple[str, dict[str, Any]]:
    return pattern, options


# --------------------------------------------------------------------------------------------- what an assistant leaves behind
rule("chat-answer", "chat", "FCFFFFFF",
     ("Es la respuesta del asistente, no el texto.", "This is the assistant answering, not the text."),
     ("Quítalo.", "Take it out."), weight=4, where="narration", es=(
         p(r"¡?(?:claro(?: que sí)?|por supuesto|desde luego|perfecto|genial|excelente|entendido|con (?:mucho )?gusto|cómo no|encantad[oa](?: de ayudarte)?)\s*[!.,:]+\s*(?:aquí|a continuación|te (?:presento|dejo|comparto|propongo|muestro|ayudo)|est[ae] es|estas son|he (?:preparado|redactado|escrito|creado))\b[^\n]{0,220}", at="doc", nb=1, fix=""),
         p(r"¡?aquí (?:tienes|te (?:dejo|presento|comparto|va)|está|van?) (?:un|una|el|la|tu|unos|unas|algunas?|algunos?|varias|varios|dos|tres|cuatro|cinco) [^\n:]{2,180}:", at="doc", nb=1, fix=""),
         p(r"a continuación,? (?:te |le |se |os )?(?:presento|presenta|muestro|muestra|ofrezco|ofrece|comparto|detallo|encontrarás) [^\n:]{2,180}:", at="doc", nb=1, fix=""),
         p(r"¡?(?:excelente|buena|gran|qué buena|qué gran|interesante) pregunta\s*[!.]*", at="doc", nb=1, fix=""),
         r"como (?:modelo|asistente) de (?:lenguaje|inteligencia artificial|ia)",
         p(r"como (?:una )?(?:ia|inteligencia artificial),", nb=1),
         r"mi (?:fecha de corte|última actualización de conocimientos?|base de conocimientos? (?:llega|termina))",
         r"no (?:tengo|poseo) (?:opiniones|creencias|sentimientos|emociones) (?:propi|personal|human)\w*")
     , en=(
         p(r"(?:certainly|sure(?: thing)?|of course|absolutely|definitely|great|perfect|no problem|i'd be happy to(?: help)?|happy to help)\s*[!.,:]+\s*(?:here|below|this is|i've|i have|let me|let's)\b[^\n]{0,220}", at="doc", nb=1, fix=""),
         p(r"here(?:'s| is| are) (?:a|an|the|some|your|my|two|three|four|five|several) [^\n:]{2,180}:", at="doc", nb=1, fix=""),
         p(r"(?:great|good|excellent|interesting|fantastic) question\s*[!.]*", at="doc", nb=1, fix=""),
         r"as an? (?:ai|artificial intelligence|large language model|language model)(?: language model| model| assistant)?",
         r"my (?:knowledge cutoff|training data (?:only )?(?:goes|includes|ends))",
         r"i (?:don't|do not) have (?:personal )?(?:opinions|feelings|beliefs|emotions)"))

rule("chat-offer", "chat", "FNFFFFFF",
     ("Se ofrece a seguir trabajando: es el asistente hablando.", "It offers to keep working: that is the assistant talking."),
     ("Quítalo; el texto acaba antes.", "Take it out; the text ends before it."), weight=3, at="end", where="narration", es=(
         p(r"espero que (?:esto|este (?:texto|relato|cuento|resumen|artículo|informe|borrador|correo)|esta (?:historia|versión|información|guía|propuesta|carta))(?: te| le| os)? (?:haya|sea|resulte|sirva|ayude|guste)\w*[^\n]{0,80}", fix="", nb=1),
         p(r"si (?:necesitas|quieres|deseas|prefieres|te gustaría|tienes)\b[^\n.?!]{0,110}(?:no dudes en|házmelo saber|dímelo|avísame|puedo|aquí estoy|estaré encantad[oa]|estoy (?:aquí|a tu disposición))[^\n]{0,80}", nb=1),
         p(r"¿(?:quieres|te gustaría|deseas|prefieres) que (?:te|lo|la|le|los|las|ajuste|siga|continúe|haga|añada|prepare|escriba|profundice|desarrolle|adapte|cambie)\b[^\n?]{0,140}\?", nb=1, fix=""),
         p(r"puedo (?:ajustar|adaptar|modificar|ampliar|acortar|personalizar)\w*[^\n.]{0,100}(?:si (?:quieres|lo (?:deseas|prefieres|necesitas))|según)[^\n.]{0,60}[.]?", nb=1)), en=(
         p(r"i hope (?:this|that|these) (?:helps|is helpful|was helpful|answers|meets)[^\n]{0,80}", nb=1, fix=""),
         p(r"let me know if (?:you(?:'d|’d| would| want| need|'re|’re| have)|there|this|any)[^\n]{0,140}", nb=1),
         p(r"(?:please )?feel free to (?:ask|reach out|let me know|adjust|modify|customize)[^\n]{0,100}", nb=1),
         p(r"would you like me to [^\n?]{2,140}\?", nb=1, fix=""),
         p(r"i can (?:also )?(?:adjust|adapt|modify|expand|shorten|tailor|revise)[^\n.]{0,100}(?:if|to)[^\n.]{0,60}[.]?", nb=1)))

rule("chat-slot", "chat", "FFFFFCCF",
     ("Hueco sin rellenar.", "A slot nobody filled in."), ("Rellénalo o quítalo.", "Fill it in or take it out."), weight=3, es=(
         p(r"\[(?:tu|su|nombre|apellidos?|fecha|cargo|empresa|ciudad|teléfono|correo|dirección|insertar?|inserte|añadir|añade|completar)\b(?! (?:protegid|electrónico protegid))[^\]\n]{0,50}\]", nb=1),), en=(
         p(r"\[(?:your|name|date|company|city|phone|email|address|title|position|recipient|sender|insert|add|first|last|project (?:name|title))\b(?! protected)[^\]\n]{0,50}\]", nb=1),))

rule("chat-trace", "chat", "FFFFFFFF",
     ("Marca que dejó la herramienta al copiar.", "A mark the tool left when it was copied."), ("Quítala.", "Take it out."), weight=5, es=(
         p(r":contentreference\[oaicite[^\]]*\](?:\{[^}]*\})?", nb=1, raw=1, fix=""), p(r"turn[0-9]+(?:search|news|view|file)[0-9]+", nb=1, raw=1, fix=""),
         p(r"[?&]utm_source=(?:chatgpt|openai|perplexity|copilot)[a-z.]*", nb=1, raw=1, fix=""), p(r"【[0-9]+[^】]{0,20}】", nb=1, raw=1, fix=""),
         p(r"<\|(?:im_|end|assistant|user)[^|]*\|>", nb=1, raw=1, fix=""), p(r"</?think>", nb=1, raw=1, fix=""), p(r"\[cite(?:_start|: ?[0-9, ]+)\]", nb=1, raw=1, fix="")), en="es")

# --------------------------------------------------------------------------------------------------------- how it starts and ends
rule("open-era", "opening", "CCCFCFFC",
     ("Arranque que valdría para cualquier texto.", "An opening that would fit any text."),
     ("Empieza por el dato, la escena o la petición.", "Start with the fact, the scene or the request."), weight=2.5, at="sent", es=(
         r"en (?:el|un|nuestro|este) (?:mundo|panorama|entorno|mercado|contexto|escenario) (?:actual|moderno|digital|laboral|empresarial|de hoy|cada vez más|tan|vertiginoso|globalizado|hiperconectado|donde|en el que|en constante)",
         r"en (?:la|una|esta|nuestra) (?:era|época|sociedad) (?:digital|actual|moderna|de la información|contemporánea|cada vez más|donde|en la que|hiperconectada)",
         r"vivimos en (?:un|una) (?:mundo|época|era|sociedad)", r"desde (?:tiempos inmemoriales|el principio de los tiempos|los albores)",
         r"a lo largo de la historia", p(r"¿alguna vez (?:te has|has|se ha|nos hemos|os habéis)", nb=1), r"imagina(?:te)? (?:un|una|que|por un momento|poder|entrar|despertar|caminar)",
         r"en (?:el|un) (?:fascinante|apasionante|vasto|vibrante|dinámico|complejo) mundo (?:de|del)"), en=(
         r"in (?:today's|today’s|the modern|our (?:modern|digital|increasingly|fast-paced)|an? (?:increasingly|ever))(?: \w+-?\w*){0,4} (?:world|age|era|landscape|society|environment|marketplace)",
         r"in (?:a|the) world (?:where|of|that)", p(r"have you ever (?:wondered|felt|found|thought|noticed|imagined)", nb=0), r"(?:since|from) the dawn of", r"throughout history",
         r"imagine (?:a|an|you|if|walking|waking|being|having|standing)", r"we live in (?:a|an) (?:world|age|era|society|time)"))

rule("open-mail", "opening", "NFCCCCCC",
     ("Fórmula calcada del inglés que nadie dice en voz alta.", "A formula nobody would say aloud."),
     ("Quítala y entra en el asunto.", "Drop it and get to the point."), weight=2.5, es=(
         p(r"(?:espero|confío en|deseo) que (?:este|mi|el presente) (?:correo|mensaje|email|e-mail|mail|escrito)(?: electrónico)? (?:te|le|les|os) (?:encuentre|halle)[^.\n]{0,30}[.,]?\s*", nb=1, fix=""),
         p(r"(?:espero|confío en|deseo) que (?:te|se) encuentre[sn]? (?:muy )?bien[^.\n]{0,40}[.,]?\s*", nb=1, fix="")), en=(
         p(r"(?:i|we) (?:hope|trust) (?:this|my) (?:email|message|note|letter)(?: \w+)? (?:finds|reaches) you[^.\n]{0,40}[.!]?\s*", nb=1, fix=""),
         r"i am writing to (?:express|convey) my"))

rule("close-sum", "closing", "CCNCCFFC",
     ("Resume lo que se acaba de leer.", "It sums up what was just read."), ("Corta aquí o da el dato que falta.", "Stop before it, or give the fact that is missing."),
     weight=1.6, at="lastblock", es=(
         p(r"(?:en (?:resumen|conclusión|definitiva|síntesis|última instancia|resumidas cuentas)|para (?:concluir|resumir|finalizar)|a modo de conclusión|en pocas palabras|en suma|como conclusión)\s*[,:]", nb=1),), en=(
         p(r"(?:in (?:conclusion|summary|essence|short)|to (?:conclude|summarize|sum up)|overall|ultimately|all in all)\s*,", nb=1),))

rule("close-moral", "closing", "CCCCCFFC",
     ("Cierra con una moraleja.", "It closes with a moral."), ("Termina en el último hecho y deja que se entienda.", "End on the last fact and let it be understood."),
     weight=2, es=(
         r"nada (?:volvería|volverá|volvió|iba|va) a ser (?:igual|lo mismo|como antes)", r"(?:lo cambi(?:a|ó|aba|aría)|cambi(?:ó|aría|aba)) todo para siempre",
         p(r"(?:quizás?|tal vez),? (?:y )?(?:solo |sólo )?(?:quizás?|tal vez),", nb=1),
         r"y (?:eso|esto|aquello),? (?:a veces,? |quizás?,? |tal vez,? |al final,? |por ahora,? |de momento,? )?(?:es|era|fue|bastaba|basta) (?:suficiente|lo que (?:importa|importaba|cuenta|contaba)|todo lo que)",
         r"(?:y )?(?:por ahora|por esa noche|de momento|esa noche|aquella noche),? (?:eso|aquello) (?:era|es|fue) (?:suficiente|bastante)",
         r"no (?:era|es|fue) (?:un|el) final,? sino (?:un|el) (?:comienzo|principio|inicio)", r"(?:un|el) nuevo (?:comienzo|capítulo) (?:en|de|para) (?:su|sus|la|nuestra|tu|mi) vidas?",
         r"(?:la|su|nuestra) (?:aventura|historia|viaje|camino) (?:apenas|acababa de|acaba de|no había hecho más que) (?:comenz|empez)\w+",
         r"(?:nos|un) (?:recuerda|recordatorio de) que", r"(?:el futuro|el mañana) (?:es|está|será) (?:prometedor|brillante|lleno|en nuestras|en tus|hoy)",
         r"juntos,? (?:podemos|podremos|lograremos|construiremos|somos)", r"(?:había|han|he|hemos) (?:aprendido|comprendido|entendido|descubierto) que (?:el|la|los|las) (?:verdader|auténtic)\w+",
         r"(?:el|la) (?:verdader[oa]|auténtic[oa]) (?:tesoro|significado|magia|riqueza|valor|regalo|viaje|fuerza|esencia)"), en=(
         r"nothing would (?:ever )?be the same(?: again)?", p(r"(?:perhaps|maybe),? just (?:perhaps|maybe),", nb=1),
         r"and (?:for now|somehow|that night|maybe|perhaps|in that moment),? (?:that|it) (?:was|is) (?:enough|everything|all that mattered)", r"(?:that|it) was (?:only |just )?the beginning",
         r"(?:a|serves as a|stands as a) (?:\w+ )?reminder (?:that|of)", r"the (?:true|real) (?:treasure|meaning|magic|value|gift|power|journey|strength) (?:of|was|is|lies|lay)",
         r"a new (?:chapter|beginning|dawn) (?:in|of|for|had)", r"(?:their|his|her|our|the) (?:journey|adventure|story) (?:was|had|is|has) (?:only |just )(?:just )?(?:begun|beginning|started|starting)",
         r"together,? (?:we|they) (?:can|could|will|would)", r"one (?:step|day|breath|moment) at a time"))

rule("first-time", "closing", "CNNCCNNC",
     ("«Por primera vez en años»: atajo para decir que algo importa.", "“For the first time in years”: a shortcut to say that something matters."),
     ("Cuenta qué es distinto esta vez.", "Tell what is different this time."), weight=1.6, where="narration", es=(
         r"por primera vez en (?:mucho tiempo|muchos? \w+|años|meses|semanas|días|horas|décadas|siglos|(?:toda )?(?:su|mi|la) (?:vida|noche|tarde)|lo que (?:parecía|parecían))",), en=(
         r"for the first time in (?:years|months|weeks|days|decades|ages|forever|a (?:long|very long) (?:time|while)|(?:his|her|their|my) life|what (?:felt|seemed) like)",))

# ------------------------------------------------------------------------------------------------------------ «no es X, es Y»
rule("contrast", "contrast", "CCCCCFFC",
     ("Niega algo que nadie había dicho para que lo siguiente suene a hallazgo.", "It denies something nobody had said so that what follows sounds like a finding."),
     ("Di lo que es.", "Say what it is."), weight=2.2, es=(
         p(r"no (?:es|era|fue|son|eran) (?:solo |sólo |simplemente |únicamente |exactamente |ya )?(?!que\b|posible|necesario|cierto|verdad)[^.;:!?\n]{2,70}(?:[.;:,—–]+ *—? *)(?:es|era|fue|son|eran) ", nb=1),
         p(r"no se trata(?:ba)? (?:solo |sólo |únicamente |simplemente |tanto )?de [^.;!?\n]{2,90}(?:sino|[.;:,—–]+ *se trata(?:ba)? de|[.;:,—–]+ *es |[.;:—–]+ *era )", nb=1),
         r"no (?:es|era) (?:una )?cuestión de [^.;!?\n]{2,60}sino",
         p(r"no (?:es|era|fue) (?:solo |sólo |simplemente |únicamente )?(?:un|una|el|la) [^.;:!?\n]{2,50}, sino (?:un|una|el|la) ", nb=1)), en=(
         p(r"(?:it|this|that)(?:'s|’s| is| was)(?: not|n't|n’t) (?:just |only |merely |simply |really |about |even )*(?!that\b|sure|clear|possible|going|able|until|exhibited|much|necessary|surprising)[^.;:!?,\n]{2,70}(?:[.;,:—–]+ *—? *)(?:it|this|that)(?:'s|’s| is| was) ", nb=1),
         p(r"(?:he|she|they|we|you)(?:'re|’re| is| was| are| were)(?: not|n't|n’t) (?:just |only |merely |simply )[^.;:!?,\n]{2,70}(?:[.;,:—–]+ *—? *)(?:he|she|they|we|you)(?:'s|’s| is| was|'re|’re| are| were) ", nb=1),
         p(r"(?:is|was|are|were)(?: not|n't|n’t) (?:just|only|merely|simply) (?:a|an|the) [^.;:!?,\n]{2,60}(?:[.;,:—–]+ *—? *)(?:it|this|that|they)(?:'s|’s| is| was|'re|’re| are) ", nb=1),
         p(r"(?:is|was|are|were|'s|’s)(?: not|n't|n’t) (?:just |only |merely |simply )?about [^.;!?\n]{2,80}(?:[.;,:—–]+ *)(?:it(?:'s|’s| is| was)|this is|but) ", nb=1),
         p(r"not (?:just|merely|simply) (?:a|an|the|about) [^.;\n]{2,70}(?:, but|—|;|, it's) ", nb=1)))

rule("contrast-chain", "contrast", "CCCCCFCC",
     ("Encadena negaciones para crear expectación.", "A string of denials to build suspense."), ("Quédate con la afirmación.", "Keep the statement."), weight=1.8, where="narration", es=(
         p(r"(?<![^.!?…\n] )no [^.!?,\n]{1,45}[.] no [^.!?,\n]{1,45}[.]", nb=1, at="sent"), p(r"ni [^.!?,;\n]{1,30}[.] ni [^.!?,;\n]{1,30}[.]", nb=1, at="sent")), en=(
         p(r"not [^.!?,\n]{1,45}[.] not [^.!?,\n]{1,45}[.]", nb=1, at="sent"), p(r"no [^.!?,\n]{1,35}[.] no [^.!?,\n]{1,35}[.]", nb=1, at="sent"),
         p(r"no \w+(?: \w+)?, no \w+(?: \w+)?(?:,|[.;—–]) *just", nb=1)))

rule("contrast-tail", "contrast", "NNNNNCNN",
     ("Remata con lo que no es.", "It ends on what it is not."), ("Quita la coletilla: la frase ya lo ha dicho.", "Drop the tail: the sentence has already said it."), weight=1.0, where="narration", es=(
         p(r", no (?:un|una|el|por|para|como|de|en|con) [^.,;:!?\n]{2,40}[.]", nb=1, at="tail"),), en=(
         p(r", not (?:a|an|the|by|for|because|from|in|with|as) [^.,;:!?\n]{2,40}[.]", nb=1, at="tail"),))

rule("contrast-only", "contrast", "NNNNNCNN",
     ("«No solo… sino también» de molde.", "“Not only… but also” by default."), ("Di las dos cosas con «y».", "Say both things with “and”."), weight=1.2, es=(
         p(r"no (?:solo|sólo|solamente|únicamente) [^.;!?\n]{2,120}sino(?: que)?(?: también| además)?", nb=0),), en=(
         p(r"not only [^.;!?\n]{2,120}but(?: also)?", nb=0),))

rule("more-than", "contrast", "CCCCCFFC",
     ("«Es más que un…»: promete y no dice qué.", "“More than just a…”: it promises and does not say what."), ("Di qué es.", "Say what it is."), weight=1.8, es=(
         r"(?:es|son|era|eran|fue) (?:mucho |algo )?más que (?:(?:un|una|unos|unas) )?(?:simples?|meros?|meras?|solo|sólo)(?: \w+){0,2}", r"mucho más que (?:un|una) (?:simple|mer[oa]) \w+", r"(?:es|son) mucho más que (?:un|una) \w+(?= ?[:;])",
         r"va(?:n)? (?:mucho )?más allá de (?:lo|ser)"), en=(
         r"(?:is|are|was|were|it's|it’s|that's) (?:so |much )?more than (?:just|merely|simply|mere) (?:(?:a|an|the) )?\w+", r"goes? (?:far |well )?beyond (?:just|mere|simply)"))

# ---------------------------------------------------------------------------------------------- words that sound and do not say
ROLE_ES = r"(?:fundamental|crucial|clave|esencial|vital|importante|central|determinante|decisivo|protagonista|destacado|primordial|significativo)"
rule("empty-role", "empty", "CCCCCFFC",
     ("Dice que algo importa sin decir para qué.", "It says that something matters without saying what for."), ("Cuenta qué hace o qué pasa si falta.", "Tell what it does, or what happens without it."), weight=1.8, es=(
         rf"(?:juega|juegan|jugó|jugaba|jugar|jugando|desempeña|desempeñan|desempeñó|desempeñar|desempeñando) un (?:papel|rol) (?:\w+ )?{ROLE_ES}",
         r"(?:es|son|resulta|resultan|se (?:ha convertido en|vuelve|convierte en)) (?:un |una |el |la )?(?:\w+ )?(?:pilar|piedra angular|pieza (?:clave|fundamental)|elemento (?:clave|esencial|fundamental)|herramienta (?:clave|esencial|fundamental|indispensable|poderosa|invaluable))",
         r"(?:es|son|resulta) (?:de (?:vital|suma|gran|especial) importancia|(?:absolutamente )?(?:crucial|primordial) (?:para|que))"), en=(
         r"(?:plays?|played|playing) an? (?:\w+ )?(?:crucial|vital|pivotal|key|significant|central|important|essential|critical) (?:role|part)",
         r"(?:is|are|remains?) (?:absolutely )?(?:(?:crucial|paramount) (?:for|to|in)|(?:vital|essential) for)", r"(?:a|the) (?:cornerstone|linchpin|bedrock) of"))

rule("empty-phrase", "empty", "CCCCCFFC",
     ("Suena importante y no dice nada.", "It sounds important and says nothing."), ("Pon el dato, el ejemplo o el verbo concreto.", "Put the fact, the example or the plain verb."), weight=1.6, es=(
         r"una (?:amplia|vasta) (?:gama|variedad) de", r"un amplio abanico de", r"en constante (?:evolución|cambio|crecimiento|transformación|movimiento)",
         r"marca(?:r|n|ndo)? (?:la|una) (?:gran )?diferencia", r"(?:un|el) (?:testimonio|testamento) (?:vivo |silencioso |mudo |elocuente )?(?:del|(?:de|a) (?:la|el|su|los|las|una?))\b",
         r"(?:un|como|constante) (?:\w+ )?recordatorio (?:\w+ )?(?:de|del)\b", r"(?:cambiante|complejo|competitivo) panorama\b",
         r"(?:un|el) (?:\w+ )?(?:tapiz|mosaico|crisol|caleidoscopio) (?:de|del|cultural|vibrante)", r"(?:un|una|el|la) (?:delicada |compleja |eterna |intrincada )?(?:danza|sinfonía|melodía) (?:de|entre)",
         r"soluciones (?:innovadoras|robustas|creativas)", r"(?:un )?enfoque (?:holístico|integral|multidisciplinar|multidisciplinario|proactivo|estratégico|equilibrado|innovador)",
         r"(?:aprovech|maximiz|liber|desbloque|desat|explot)\w+ (?:al máximo |todo )?(?:el|su|tu|sus|nuestro) (?:máximo |verdadero |pleno )?potencial", r"(?:todo )?el poder (?:transformador|de la (?:ia|tecnología|colaboración|comunidad|narrativa))",
         r"(?:abord|afront|enfrent|super)\w+ (?:los|estos|las|estas|nuevos|estos nuevos) (?:desafíos|retos|complejidades|problemáticas)", r"(?:desafíos|retos) y (?:oportunidades|oportunidad)",
         r"(?:subraya|subrayando|resalta|resaltando|destaca|destacando)n? la (?:importancia|necesidad|relevancia)", r"(?:sienta|sientan|sentando|sentar|sentó) las bases",
         r"abr(?:e|en|ir|iendo|ió) (?:nuevas (?:puertas|posibilidades|oportunidades|vías)|un (?:abanico|mundo) de|las? puertas? a (?:nuev|un (?:nuevo |mundo|futuro)|una nueva|la posibilidad|posibilidades|oportunidades)\w*)", r"experiencia (?:única|inmersiva|enriquecedora|transformadora|envolvente)",
         r"(?:la )?riqueza (?:cultural|de matices|y diversidad)", r"(?:invita|invitan|invitando|invitó) a (?:la reflexión|reflexionar|explorar|descubrir|sumergir\w+)",
         r"(?:sumérge\w+|sumergir\w*|adentr\w+) en (?:el|la|un|una|este|esta) (?:\w+ )?(?:mundo|universo|viaje|historia|atmósfera)", r"el (?:delicado )?equilibrio entre",
         r"(?:lleva|llevar|llevará|llevando) (?:tu|tus|su|sus|la|el) [^.,\n]{2,40} al siguiente nivel", r"un viaje (?:de|hacia) (?:autodescubrimiento|transformación|crecimiento|descubrimiento)", r"(?:la|una) (?:verdadera|auténtica) (?:revolución|transformación)",
         r"en el corazón (?:de|del) (?:la|el|un|una|esta|este)? ?(?:innovación|cambio|debate|cuestión|proceso|experiencia|estrategia)"), en=(
         r"(?:a|the) (?:rich |vibrant |intricate |complex )?tapestry(?: of)?", r"(?:a|the) (?:lasting |living |enduring |silent |powerful )?testament to", r"(?:a|the) (?:delicate |intricate |complex |graceful )?(?:dance|symphony|interplay) (?:of|between)",
         r"(?:rapidly |ever-|constantly )(?:evolving|changing|growing|shifting)(?: \w+){0,2} (?:landscape|world|environment|field|market)", r"navigat(?:e|es|ing) (?:the|this|these|life's|their|your) (?:\w+ )?(?:complexit\w+|challenges?|landscape|world|waters|intricac\w+)",
         r"(?:unlock|unleash|harness|tap into|realize|maximize)(?:s|ing|ed)? (?:the |your |their |its )?(?:full |true |untapped )?(?:potential|power)", r"(?:elevate|transform|revolutionize|supercharge) (?:your|the way|how)", r"take (?:your|the) [^.,\n]{2,40} to the next level",
         r"(?:in|within) the realm of", r"at the (?:heart|forefront|intersection|core) of", r"(?:a|the) (?:treasure trove|beacon|hallmark) of", r"paving the way (?:for|to)",
         r"(?:rich|diverse) (?:cultural |historical )?(?:heritage|tapestry|history and)", r"(?:nestled|tucked away) (?:in|between|among|within)", r"(?:foster|cultivat|nurtur)(?:e|es|ing|ed|s)? (?:a |an )?(?:sense|culture|environment|deeper|stronger|innovation|collaboration|growth|connections?|inclusiv\w+)",
         r"(?:a )?(?:holistic|comprehensive|multifaceted|nuanced|proactive|data-driven) (?:approach|understanding|strategy|view|framework)", r"(?:seamless|seamlessly) (?:integrat\w+|blend\w*|experience|transition\w*|connect\w*)",
         r"(?:underscor|highlight|emphasiz)(?:es|ed|ing|e) the (?:importance|need|significance|value|role)", r"(?:dive|diving|delve|delves|delving|delved) into (?:the|this|how|what|a)", r"(?:a )?journey of (?:self-discovery|discovery|growth|transformation)", r"not all heroes"))

rule("empty-word", "empty", "NNNNNCCN",
     ("Palabra inflada.", "Inflated word."), ("Busca la que dirías hablando.", "Look for the one you would say aloud."), weight=0.9, es=(
         r"(?:holístic[oa]s?|sinérgic[oa]s?|transformador(?:a|es|as)?|enriquecedor(?:a|es|as)?|innovador(?:a|es|as)?|disruptiv[oa]s?|vibrantes?|polifacétic[oa]s?|multifacétic[oa]s?|intrincad[oa]s?|inquebrantables?|inigualables?|invaluables?|palpables?|significativ[oa]s?|significativamente)",
         r"(?:sinergias?|resiliencia|empoderamiento|autenticidad|crucial(?:es)?)", r"(?:optimizar|maximizar|fomentar|empoderar|dinamizar|catalizar|poner en valor)(?:lo|la|los|las)?", r"(?:optimiza|maximiza|fomenta|empodera|enriquece|fortalece)n"), en=(
         r"(?:pivotal|intricate|intricacies|multifaceted|vibrant|bustling|robust|seamless|holistic|nuanced|transformative|unwavering|invaluable|indelible|meticulous|meticulously|palpable|paramount|cutting-edge|groundbreaking|game-chang(?:er|ing)|ever-evolving|unparalleled|poignant|enigmatic|ethereal|otherworldly|labyrinthine|newfound|foundational|crucial)",
         r"(?:leverag|empower|resonat|underscor|showcas|streamlin|embark|embod|captivat|delv)(?:e|es|ed|ing|y|ies|ied|s)?", r"(?:synergy|synergies|resilience|tapestry|testament|interplay|nuances)"))

rule("announce", "filler", "CCCCCFFC",
     ("Anuncia que va a decir algo.", "It announces that it is going to say something."), ("Dilo directamente.", "Just say it."), weight=1.6, es=(
         p(r"es (?:importante|fundamental|esencial|crucial|relevante|interesante|vital) (?:destacar|señalar|mencionar|resaltar|subrayar|recordar|tener en cuenta|entender|comprender|reconocer|considerar) que ", nb=1, fix="", at="sent"),
         r"es (?:importante|fundamental|esencial|crucial|relevante|vital) (?:destacar|señalar|mencionar|resaltar|subrayar|recordar|tener en cuenta|entender|comprender|reconocer|considerar)"), en=(
         p(r"it(?:'s| is)(?: also)? (?:important|worth|crucial|essential|vital|interesting) (?:to note|noting|to remember|remembering|to understand|mentioning|to mention|to consider|considering|to recognize|to acknowledge) that ", nb=1, fix="", at="sent"),
         r"it(?:'s| is)(?: also)? (?:important|worth|crucial|essential|vital) (?:to note|noting|to remember|to understand|mentioning|to consider|to recognize)", r"(?:let's|let us) (?:dive|delve|explore|break (?:it|this|that|down)|unpack|take a (?:closer )?look)"))

rule("announce-soft", "filler", "NNNNNCNN",
     ("Se puede decir sin anunciarlo.", "It can be said without announcing it."), ("Quita el anuncio.", "Drop the announcement."), weight=0.4, es=(
         p(r"(?:cabe|vale la pena|conviene|es preciso|es necesario|hay que) (?:destacar|señalar|mencionar|resaltar|subrayar|recordar|tener en cuenta) que ", nb=1, fix="", at="sent"),
         r"(?:cabe|vale la pena|conviene) (?:destacar|señalar|mencionar|resaltar|subrayar)", r"no (?:podemos|se puede|debemos) (?:olvidar|obviar|ignorar|pasar por alto)"), en=(
         r"(?:needless to say|it goes without saying|it should be noted)",))

rule("reveal", "filler", "CCCCCFFC",
     ("Se pregunta y se responde para darse importancia.", "It asks itself a question to answer it."), ("Di la respuesta y ya.", "Give the answer."), weight=2, es=(
         p(r"¿(?:el|la|los|las|lo|y (?:el|la|lo)) (?:resultado|clave|problema|solución|razón|motivo|objetivo|respuesta|consecuencia|truco|secreto|mejor|peor|diferencia|lección|conclusión|moraleja|causa|parte)[^?\n]{0,30}\?", nb=1),
         p(r"(?:y )?(?:aquí|ahí) (?:está|es donde|viene|entra|radica|reside)n? (?:la clave|el truco|el problema|lo (?:interesante|importante|mejor|curioso)|la magia|el quid|el verdadero|la verdadera)", nb=0),
         p(r"(?:la clave|el secreto|lo importante|la pregunta|el problema|la respuesta|la verdad) (?:es|está|era) (?:simple|sencill[oa]|clar[oa]|esta|este)\s*:", nb=1)), en=(
         p(r"(?:the|and the) (?:result|kicker|catch|best part|worst part|upshot|answer|problem|solution|reason|takeaway|twist|key|bottom line)\?", nb=1),
         p(r"(?:but )?here(?:'s| is) (?:the (?:thing|kicker|catch|truth|deal|twist|key)|what (?:matters|most|nobody|no one)|where it gets)", nb=0), p(r"(?:the (?:truth|reality|key|secret|answer|bottom line|good news) is|and the best part) *[:?]", nb=1)))

rule("wordy", "filler", "NNNNNCCN",
     ("Rodeo.", "Roundabout."), ("Hay una forma corta.", "There is a short way."), weight=0.5, es=(
         p(r"con el (?:fin|objetivo|propósito) de", fix="para"), p(r"con la finalidad de", fix="para"), p(r"en el caso de que", fix="si"), p(r"debido al hecho de que", fix="porque"), p(r"a pesar del hecho de que", fix="aunque"),
         p(r"en el momento en que", fix="cuando"), p(r"la (?:gran|inmensa) mayoría de", fix=None), p(r"en la actualidad", fix="hoy"), p(r"hoy en día", fix="hoy"), p(r"un gran número de", fix="muchos"), p(r"a (?:la|el) mayor brevedad posible", fix="cuanto antes"),
         p(r"proceder a", fix=None), p(r"llevar a cabo", fix="hacer"), p(r"dar comienzo a", fix="empezar"), p(r"hacer uso de", fix="usar"), p(r"es capaz de", fix="puede"), p(r"son capaces de", fix="pueden")), en=(
         p(r"in order to", fix="to"), p(r"due to the fact that", fix="because"), p(r"in spite of the fact that", fix="although"), p(r"at this point in time", fix="now"), p(r"in the event that", fix="if"), p(r"a large number of", fix="many"),
         p(r"has the ability to", fix="can"), p(r"is able to", fix="can"), p(r"utilize", fix="use"), p(r"utilizing", fix="using"), p(r"prior to", fix="before"), p(r"with regards? to", fix="about"), p(r"the vast majority of", fix="most")))

rule("connector", "filler", "NNNNNCNN",
     ("Conector de adorno.", "A connector for show."), ("Si las frases van en orden, sobra.", "If the sentences follow, it is not needed."), weight=0.7, at="sent", es=(
         p(r"(?:además|asimismo|por otro lado|por otra parte|en este sentido|en este contexto|de esta manera|de este modo|dicho esto|por consiguiente|en consecuencia|no obstante|igualmente|adicionalmente|finalmente|en definitiva|por ende|del mismo modo|de igual manera)\s*,", nb=1),), en=(
         p(r"(?:additionally|moreover|furthermore|however|therefore|consequently|in addition|as a result|on the other hand|that said|that being said|similarly|likewise|notably|importantly|interestingly|finally|overall)\s*,", nb=1),))

# ----------------------------------------------------------------------------------------- the gerund that tells what comes after
RESULT_ES = (r"(?:permitiendo|generando|creando|revelando|garantizando|asegurando|facilitando|fomentando|promoviendo|contribuyendo|reflejando|demostrando|ofreciendo|brindando|proporcionando|reduciendo|mejorando|aumentando|"
             r"consolidando|transformando|subrayando|destacando|evitando|resultando|envolviendo|tiñendo|proyectando|iluminando|evidenciando|potenciando|impulsando|fortaleciendo|enriqueciendo|aportando|simbolizando|evocando|"
             r"recordándo(?:le|nos|me|les)|marcando|creándo\w+|muriendo)")
SOFT_ES = (r"(?:haciendo|dejando|abriendo|añadiendo|llenando|logrando|causando|provocando|obligando|sumiendo|sentando|dando lugar|convirtiéndo(?:se|lo|la|los|las)|convirtiendo)")
rule("gerund-tail", "gerund", "NCCCNFFC",
     ("El gerundio cuenta lo que pasó después.", "A participle tacked on to say what it all means."), ("Parte la frase, o «y» con el verbo conjugado.", "Split the sentence, or use “and” with a plain verb."), weight=1.7, es=(
         p(r", (?P<x>(?:así |de esta (?:manera|forma) |de este modo |a la vez |al mismo tiempo |además |también )?" + RESULT_ES + r")", nb=0, bl=0),), en=(
         p(r", (?P<x>(?:thereby |thus |further |ultimately |effectively |while |all while )?(?:highlighting|underscoring|emphasizing|reflecting|showcasing|allowing|enabling|creating|ensuring|fostering|contributing|demonstrating|illustrating|symbolizing|solidifying|cementing|marking|signaling|signalling|casting|transforming|reminding|revealing|evoking|promoting|encouraging|shaping|paving))", nb=0, bl=0),))

rule("gerund-soft", "gerund", "NNNNNNNN",
     ("El gerundio cuenta lo que pasó después.", "A participle tacked on."), ("Parte la frase, o «y» con el verbo conjugado.", "Split the sentence."), weight=0.6, es=(
         p(r", (?P<x>(?:así |de esta (?:manera|forma) |de este modo |además |también )?" + SOFT_ES + r")", nb=0, bl=0),), en=(
         p(r", (?P<x>(?:making|leaving|turning|bringing|adding|offering|providing|driving))", nb=0, bl=0),))

# ----------------------------------------------------------------------------------------------------------- borrowed from English
rule("calque", "calque", "CCCCCFFC",
     ("Calco del inglés.", "Translated word for word."), ("En español se dice de otra forma.", "Spanish says it another way."), weight=1.4, es=(
         p(r"hace(?P<n>n?) sentido", nb=0, fix="tiene$n sentido"), p(r"hacer sentido", fix="tener sentido"), p(r"tomó lugar", fix="tuvo lugar"), p(r"toma lugar", fix="tiene lugar"), p(r"tomar lugar", fix="tener lugar"),
         p(r"siéntete libre de", fix="puedes"), p(r"siéntase libre de", fix="puede"), p(r"déjame saber", fix="dime"), p(r"hazme saber", fix="dime"), p(r"háganme saber", fix="díganme"), r"no dudes? en (?:contactar|escribir|preguntar|consultar|ponerte|llamar)\w*",
         p(r"al final del día,", nb=1, fix="a fin de cuentas,"), p(r"dramáticamente", fix="drásticamente"), r"apalancar\w*", p(r"mandatorio", fix="obligatorio"), p(r"mandatoria", fix="obligatoria"),
         r"(?:estamos|estoy) (?:emocionad|entusiasmad|encantad)[oa]s? de (?:anunciar|compartir|presentar|ofrecer)\w*", r"(?:impulsad|potenciad)[oa]s? por (?:la )?(?:ia|inteligencia artificial)", r"abrazar (?:el cambio|la incertidumbre|la vulnerabilidad|su|tu|la diversidad)",
         r"(?:hacer|hace|hizo|haciendo|hacen) (?:la|una) diferencia", r"(?:sacudió|negó con|asintió con|meneó) su cabeza", r"(?:levantó|cerró|abrió|bajó|alzó|entrecerró|extendió|apretó|frotó|se frotó|se mordió|cruzó) sus? (?:mano|ojos|brazos?|mirada|puños?|labios?|cabeza|manos|cejas?|dedos)",
         r"basad[oa] en (?:el hecho|la idea) de que"), en=())

rule("calque-tag", "calque", "CCCCCFFC",
     ("Coletilla calcada del inglés («his voice firm»).", "Translated word for word."), ("«Con la voz firme», o una frase con su verbo.", "Spanish says it another way."), weight=2, where="narration", es=(
         p(r", (?P<x>sus? (?:voz|ojos|mirada|corazón|rostro|manos?|mente|cabello|dedos|pasos|respiración|labios|figura|silueta|aliento|cuerpo|piel|expresión|sonrisa|pecho|frente|pulso|alas|armadura|capa|vestido) (?:\w+ )?(?:\w{2,}[ai]?[aeá]ndo(?:se|le)?|\w+iendo(?:se|le)?|apenas|firmes?|temblorosa?s?|roncas?|suaves?|bajas?|fij[oa]s?|llen[oa]s?|clar[ao]s?|graves?|quebradas?|cargad\w+|tan|como)\b[^.,;\n]{0,30})", nb=1),), en=())

rule("usage", "calque", "NNCCNFFC",
     ("No es la forma que recomienda la norma.", "Not the recommended form."), ("Hay una mejor.", "There is a better one."), weight=0.4, es=(
         p(r"es por (?:eso|esto|ello) que", fix="por eso"), p(r"fue por (?:eso|esto|ello) que", fix="por eso"), p(r"en base a", fix="según"), p(r"en orden a", fix="para"), p(r"en orden de", fix="para"),
         r"accesar", p(r"a nivel de", fix=None), r"eventualmente", r"(?:reportar|reportó|reportaron|reportando) (?:un|el|los|que)", r"(?:correr|corriendo|corre) (?:el|un|este) (?:programa|script|comando|test)"), en=())

rule("calque-comma", "calque", "CCCCCFFC",
     ("Coma antes de la «y» final, a la inglesa.", "Comma before the last “and”, the English way."), ("Quítala.", "Take it out."), weight=0.8, es=(
         p(r"(?<=, )(?P<a>(?!que\b|pero\b|aunque\b|si\b|cuando\b|donde\b|como\b|y\b)\w+(?: \w+)?), y (?P<b>\w+(?: \w+)?[.])", nb=1, fix="$a y $b"),), en=())

rule("calque-caps", "calque", "CCCCCFFC",
     ("Mayúsculas en cada palabra, a la inglesa.", "Capitals on every word."), ("Mayúscula solo la primera y los nombres propios.", "In Spanish only the first word and proper names take one."), weight=1.8, detector=True)

rule("open-mark", "calque", "NNCCNFFN",
     ("Falta el signo de apertura.", "The opening mark is missing."), ("Ponlo donde empieza la pregunta o la exclamación.", "Put it where the question or the exclamation starts."), weight=0.3, detector=True)

# ------------------------------------------------------------------------------------------------------------------- the page itself
rule("dash", "typography", "CCCCCFFC",
     ("Raya de inciso a la inglesa.", "One more long dash."), ("Coma, dos puntos, punto o paréntesis.", "A comma, a colon, a full stop or brackets."), weight=1.4, detector=True)
rule("bold", "typography", "FCNCCCNC",
     ("Negrita de más: si todo resalta, nada resalta.", "Too much bold: if everything stands out, nothing does."), ("Deja una o ninguna.", "Leave one, or none."), weight=1.4, detector=True)
rule("bold-lead", "typography", "FCCCCFNC",
     ("Lista de «**Término:** explicación».", "A list of “**Term:** explanation”."), ("Escríbelo seguido, o quita las negritas.", "Write it as prose, or drop the bold."), weight=2, detector=True)
rule("heads", "typography", "CCNCCCNC",
     ("Más títulos de los que pide el texto.", "More headings than the text needs."), ("Junta apartados.", "Join sections."), weight=1.2, detector=True)
rule("emoji", "typography", "CNFCNFFC",
     ("Emoji de adorno.", "Emoji for show."), ("Quítalo.", "Take it out."), weight=1.6, detector=True)
rule("title-colon", "typography", "NNNCNCNN",
     ("Título de molde: «Tema: promesa».", "A stock title: “Topic: promise”."), ("Un título que solo valga para este texto.", "A title that only fits this text."), weight=1.0, detector=True)
rule("dot-join", "typography", "NNCCNFCN",
     ("Datos unidos con puntos o barras.", "Facts strung together with dots or bars."), ("Usa columnas, comas o dos líneas.", "Use columns, commas or two lines."), weight=0.6, es=(
         p(r"\w[^\n·•|]{0,40} · [^\n·]{1,40}\w", nb=1),), en="es")

# ---------------------------------------------------------------------------------------------------------------- shape and rhythm
rule("triad", "triad", "NNNNNNNN",
     ("Tres seguidos porque suenan redondos.", "Three in a row because it sounds round."), ("Quédate con el que aporta, o con dos.", "Keep the one that adds something, or two."), weight=0.8, detector=True)
rule("triad-beat", "triad", "CCCCCFCC",
     ("Tres frases cortas en fila para dar golpe.", "Three short sentences in a row for effect."), ("Una sola frase con lo que pasa.", "One sentence with what happens."), weight=1.6, detector=True)
rule("adverbs", "adverb", "CCCCCCCC",
     ("Adverbios en -mente seguidos.", "Adverbs in -ly in a row."), ("Uno como mucho; mejor un verbo que no lo necesite.", "One at most; better a verb that does not need it."), weight=1.0, detector=True)
rule("adverb", "adverb", "NNNNNNNN",
     ("Adverbio en -mente.", "Adverb in -ly."), ("¿Cambia algo si lo quitas?", "Does anything change without it?"), weight=0.3, detector=True)
rule("even", "rhythm", "CNCCCNNC",
     ("Frases casi igual de largas.", "Sentences of nearly the same length."), ("Junta dos, corta otra.", "Join two, cut another."), weight=1.2, detector=True)
rule("anaphora", "rhythm", "NNCCNNCC",
     ("Varias frases seguidas empiezan igual.", "Several sentences in a row start the same."), ("Cambia el sujeto o une las frases.", "Change the subject or join the sentences."), weight=0.9, detector=True)
rule("punchline", "rhythm", "CCCCCCCC",
     ("Los párrafos rematan con una frase corta para dar golpe.", "Paragraphs end on a short line for effect."), ("Deja una; las demás, dentro del párrafo.", "Leave one; put the rest inside the paragraph."), weight=1.6, detector=True)
rule("synonyms", "synonyms", "CCCCCCCC",
     ("Cambia de palabra para no repetirla.", "It changes the word so as not to repeat it."), ("Repite la misma: se entiende mejor.", "Repeat the same one: it reads better."), weight=1.0, detector=True)
rule("said", "synonyms", "CNNNN---",
     ("Verbos de decir rebuscados.", "Fancy verbs of saying."), ("«Dijo», o nada si se sabe quién habla.", "“Said”, or nothing if we know who is talking."), weight=0.8, detector=True)
rule("epithet", "synonyms", "CNNNN---",
     ("Un rodeo para no repetir el nombre.", "A roundabout way of not repeating the name."), ("El nombre, o «él», «ella», o nada.", "The name, or “he”, “she”."), weight=0.9, where="narration", es=(
         r"(?:el|la) (?:astro rey|felino|can|minino|galeno|letrad[oa]|ciudad condal|capital hispalense|líquido elemento|susodich[oa]|rotativo|benjamín|joven (?:detective|escritor[a]?|mujer|médic[oa]|agente|periodista|brujo|maga?|guerrer[oa])|(?:hombre|mujer|chico|chica) de (?:pelo|cabello|ojos) \w+)",), en=(
         r"the (?:feline|canine|raven-haired|dark-haired|blonde|brunette|redhead|older man|younger man|older woman|younger woman|taller man|shorter man|young detective|young mage|seasoned \w+)",))

# ------------------------------------------------------------------------------------------------------------------- worn images
rule("image", "image", "CNNCCCNC",
     ("Imagen gastada.", "Worn image."), ("La cosa, sin comparar; o una comparación que solo valga aquí.", "The thing itself; or a comparison that only works here."), weight=1.6, where="narration", es=(
         r"silencio (?:ensordecedor|sepulcral|denso|espeso|atronador|pesado|opresivo|cargado|expectante)", r"(?:el|un) silencio (?:se (?:hizo|volvió|extendió|instaló|espesó|adueñó|apoderó|cernió|prolongó)|cayó|llenó|envolvió|pesaba|lo (?:llenaba|envolvía|cubría))",
         r"(?:el|un) aire (?:se (?:volvió|hizo|espesó|cargó)|olía a (?:ozono|tierra mojada|lluvia|sal|humedad)|estaba cargado|cargado de|denso|espeso)", r"el tiempo (?:pareció|parecía|se) (?:detener|parar|congelar|detuvo|había detenido|suspender)\w*",
         r"(?:el|la|un|una)? ?(?:punta del iceberg|luz al final del túnel|espada de doble filo|arma de doble filo|gota que colmó|mar de dudas|torbellino de emociones|montaña rusa|carrera contrarreloj|tormenta perfecta|castillo de naipes|cruce de caminos|faro de esperanza|rayo de esperanza)",
         r"como un (?:cuchillo|puñal|fantasma|animal herido|animal acorralado|susurro|latido|eco lejano|río|secreto|mazazo|puñetazo|jarro de agua fría|relámpago|castillo de naipes|libro abierto|reloj suizo|velo|sudario|manto)", r"como una (?:losa|herida abierta|promesa|bofetada|marioneta|sombra|segunda piel|caricia|cicatriz|maldición|plegaria|exhalación)",
         r"(?:un|el) manto de (?:niebla|estrellas|silencio|nieve|oscuridad)", r"(?:bañad|teñid|envuelt)[oa]s? (?:por|en|de) (?:la|una|un|el) (?:luz|manto|halo|penumbra|resplandor|silencio)[^.,;\n]{0,20}", r"(?:motas|partículas) de polvo (?:bailaban|danzaban|flotaban|suspendidas|bailando|danzando)",
         r"(?:la|una) luz (?:dorada|mortecina|tenue|anaranjada|plateada|fría|cálida) (?:de|del|se|que)", r"(?:la luna|el sol) (?:se (?:colaba|filtraba)|bañaba|teñía|proyectaba)", r"(?:bailaban|danzaban) (?:en|sobre|entre) (?:la|las|el|los)", r"(?:sombras|hojas|llamas|luces) (?:que )?(?:bailaban|danzaban|danzantes|bailando|danzando)",
         r"(?:el|un) (?:peso|eco) (?:de|del) (?:los años|las palabras|la culpa|el pasado|pasado|silencio|la historia|sus palabras|la responsabilidad|la decisión|los recuerdos|mundo sobre)", r"(?:secretos|historias|recuerdos) (?:que )?(?:guardaban|guardaba|susurraban|susurraba|susurrados)", r"(?:susurraba|susurraban) (?:secretos|historias|promesas|su nombre)"), en=(
         r"(?:deafening|heavy|thick|oppressive|pregnant|suffocating|comfortable|companionable) silence", r"(?:the )?silence (?:stretched|hung|fell|settled|enveloped|descended|between them)", r"(?:the )?air (?:was|grew|felt|hung|hummed|crackled|thick|heavy)(?: \w+)? (?:thick|heavy|charged|with|electric)[^.,;\n]{0,20}",
         r"(?:hung|lingered|hanging|lingering) (?:heavy |thick )?in the air", r"time (?:seemed|appeared) to (?:stop|stand still|slow|freeze|stretch)", r"(?:smell|scent|tang|smelled|smelling) (?:of|like) (?:ozone|petrichor|rain and|old paper|old books|salt and)", r"dust motes? (?:danced|dancing|floated|floating|swirled|drifted|drifting)",
         r"(?:tip of the iceberg|light at the end of the tunnel|double-edged sword|perfect storm|emotional rollercoaster|rollercoaster of|whirlwind of|sea of (?:faces|doubt|emotions)|beacon of hope|ray of hope|glimmer of hope|house of cards|race against time)",
         r"like a (?:knife|blade|ghost|wounded animal|caged animal|whisper|heartbeat|physical blow|punch to|shroud|blanket|second skin|prayer|promise|lifeline|vice|secret|phantom)", r"(?:golden|silver|silvery|pale|amber|soft|warm) (?:light|glow) (?:of|spilled|filtered|streamed|bathed|cast|from)", r"(?:bathed|cloaked|shrouded|draped|enveloped) in (?:a |the )?(?:\w+ )?(?:light|glow|mist|darkness|shadow|shadows|silence|fog)",
         r"(?:shadows|flames|lights|leaves) (?:that )?(?:danced|dancing|flickered)", r"the weight of (?:the|his|her|their|my|years|a|it|what|everything|that|unspoken)", r"(?:whispered|whispering|whispers of) (?:secrets|promises|stories|forgotten)", r"painted the (?:sky|room|walls|world)", r"(?:hummed|thrummed|pulsed|buzzed) with"))

# ------------------------------------------------------------------------------------------------- bodies from a catalogue, for fiction
rule("breath", "body", "FNNNF--C",
     ("El aire que no sabía que contenía: gesto de catálogo.", "The breath they didn't know they were holding: a stock gesture."), ("¿Qué haría esta persona y no otra?", "What would this person do, and no one else?"), weight=4, es=(
         r"(?:el|la|un) (?:aire|aliento|respiración|suspiro) que (?:no (?:sabía|sabían|se había dado cuenta|era consciente|recordaba|había notado)[^.,;\n]{0,30}|ni siquiera sabía[^.,;\n]{0,30}|llevaba[^.,;\n]{0,20}) (?:conteniendo|contenía|reteniendo|retenía|contener|había contenido|estaba conteniendo|estar conteniendo)",
         r"(?:sin (?:saber|darse cuenta de|ser consciente de) que (?:contenía|estaba conteniendo|había contenido|retenía) (?:el aire|el aliento|la respiración))"), en=(
         r"(?:a|the) breath (?:that )?(?:i|he|she|they|we|you)(?:'d| had| didn't| hadn't| did not)[^.,;\n]{0,40}(?:holding|held)",))

rule("gesture", "body", "CNNNC--N",
     ("Gesto de catálogo.", "A stock gesture."), ("¿Qué haría esta persona y no otra?", "What would this person do, and no one else?"), weight=1.6, where="narration", es=(
         r"(?:un|el) (?:escalofrío|estremecimiento) (?:le |me |les |nos )?(?:recorrió|recorría|recorriendo|bajó|subió)", r"(?:sintió|sentía|sentí|notó|con|tenía|se le hizo|se le formó|formaba|formó) un nudo (?:en (?:la garganta|el estómago|el pecho)|frío)", r"(?:un|el) nudo en (?:la garganta|el estómago)",
         r"(?:apretó|apretaba|tensó|apretando) (?:la mandíbula|los dientes|los puños|los labios)", r"(?:la mandíbula|los nudillos) (?:apretada|tensa|blancos|blanquead\w+|le blanque\w+|se le pusieron)", r"(?:nudillos) (?:\w+ )?blancos",
         r"esboz(?:ó|aba|ando) una (?:\w+ )?sonrisa(?: \w+)?", r"(?:una )?(?:media sonrisa|sonrisa (?:torcida|triste|cansada|amarga|ladeada|melancólica|enigmática|que no (?:le )?lleg\w+ a (?:los|sus) ojos))", r"(?:que|sin que|pero) no (?:le )?lleg(?:ó|aba|ara|aban) a (?:los|sus) ojos",
         r"(?:sus|los) ojos (?:le )?(?:brillaron|brillaban|se (?:iluminaron|llenaron de lágrimas|humedecieron|entrecerraron|abrieron de par en par)|se encontraron|centellea\w+)", r"(?:arque|alz|enarc|levant)(?:ó|aba|ando) una ceja", r"(?:apenas|casi) (?:un|en un) (?:susurro|murmullo|hilo de voz)", r"(?:su|la) voz (?:era |fue |apenas |se (?:quebró|rompió|apagó))[^.,;\n]{0,24}",
         r"con (?:la )?voz (?:ronca|temblorosa|quebrada|entrecortada|grave|queda|firme|neutra)", r"tragó saliva", r"(?:el|su) corazón (?:le )?(?:dio un vuelco|latía|latió|martille\w+|se (?:detuvo|encogió|aceleró|saltó|desbocó)|golpeaba|retumbaba)[^.,;\n]{0,24}", r"se le encogió el (?:corazón|estómago|pecho)", r"(?:soltó|dejó escapar|exhaló|soltando) (?:un|el) (?:largo |profundo |leve |pequeño )?(?:suspiro|aire|aliento)",
         r"(?:respiró|inspiró|tomó aire|inhaló) (?:hondo|profundamente|profundo|con fuerza)", r"cerró los ojos (?:un|por un|durante un|y) (?:momento|instante|segundo|respiró)", r"(?:se pasó|pasándose|pasó) (?:una|la) mano por (?:el pelo|el cabello|la cara|la nuca|la frente)", r"(?:sus|las) (?:miradas) se (?:encontraron|cruzaron)", r"(?:un|el) destello de (?:\w+)(?: en (?:sus|los) ojos)?"), en=(
         r"(?:a )?(?:shiver|chill|chills|shivers) (?:ran |running |crawled |went |raced )?(?:down|up) (?:his|her|my|their|the) (?:spine|back)", r"(?:a )?(?:lump|knot) (?:in|formed in|rose in|tightened in) (?:his|her|my|their) (?:throat|stomach|chest)", r"(?:his|her|my|their) (?:jaw|jaws) (?:clenched|tightened|set|tensed)", r"(?:clenched|clenching|tightened|set) (?:his|her|my|their) (?:jaw|teeth|fists?)",
         r"(?:his |her |my |their )?knuckles (?:went |turned |were |gone |turning )?white(?:ning|ned)?", r"white-knuckled", r"(?:barely|scarcely|hardly) (?:above )?a (?:whisper|murmur)", r"(?:voice|words) (?:was |were |came out |dropped to )?(?:barely|low|a low|soft|hoarse|thick|trembling|cracking|cracked|barely above)[^.,;\n]{0,20}",
         r"(?:didn't|did not|doesn't|never|not) (?:quite )?reach(?:ing|ed)? (?:his|her|my|their|the) eyes", r"(?:raised|arched|quirked|cocked|lifted) an? (?:\w+ )?(?:eyebrow|brow)", r"(?:his|her|my|their) heart (?:pounded|pounding|hammered|hammering|raced|racing|skipped|leapt|sank|clenched|ached|swelled|fluttered|thudded)", r"(?:let out|released|exhaled|drew|took|taking|heaved) (?:a|an) (?:\w+ )?(?:breath|sigh)",
         r"(?:his|her|their|my) eyes (?:widened|narrowed|sparkled|sparkling|gleamed|gleaming|glinted|glistened|glistening|darted|met|flickered|twinkled|twinkling|softened|lit up)", r"(?:the )?(?:ghost|hint|trace|shadow|flicker) of a (?:smile|smirk|grin)", r"(?:a )?(?:small|sad|wry|faint|tight|crooked|slow|soft|tired) (?:smile|grin)[^.,;\n]{0,14}", r"swallowed (?:hard|thickly)", r"(?:ran|running|raked) (?:a|his|her) (?:hand|fingers) through (?:his|her|their) hair", r"(?:a )?(?:flicker|flash|glint|glimmer|spark) of (?:\w+)(?: in (?:his|her|their) eyes)?"))

rule("told", "told", "CNNNC--N",
     ("Pone nombre a la emoción en vez de dejar verla.", "It names the emotion instead of letting it be seen."), ("Quita la etiqueta y deja lo que hace o lo que ve.", "Drop the label and keep what they do or see."), weight=1.8, where="narration", es=(
         r"una (?:extraña |curiosa |confusa |peculiar )?(?:mezcla|combinación) de \w+(?: \w+)? y (?:\w+)", r"una (?:oleada|punzada|corriente|ráfaga|sensación|chispa) de (?!viento|aire|agua|frío|calor|que\b|un\b|una\b|fondo)(?:\w+)", r"(?:sintió|sentía|sentí|notó) (?:cómo |que )?(?:una? |el |la )?(?:\w+ )?(?:sensación|peso|vacío|calor|frío|alivio|esperanza|angustia|culpa|pánico|miedo|rabia|paz|calma)",
         r"algo (?:parecido|cercano|similar) (?:a|al) (?:la |el )?\w+", r"algo (?:dentro de|en su interior|en su pecho|en sus ojos|dentro|en ella|en él|en su voz)[^.,;\n]{0,12} (?:se (?:rompió|quebró|encendió|movió|removió|aflojó|tensó)|cambió|cedió|despertó)", r"(?:algo|una emoción|un sentimiento|una cosa) que no (?:supo|sabía|pudo|podía|lograba|conseguía|quiso|alcanzaba a) (?:nombrar|definir|descifrar|identificar|explicar|describir)",
         r"no (?:supo|sabía) (?:qué|si) (?:decir|responder|contestar|reír|sentir|era)[^.,;\n]{0,12}"), en=(
         r"a (?:strange |curious |potent |heady |complex )?(?:mix|mixture|blend|combination) of \w+(?: \w+)? and \w+", r"a (?:wave|pang|surge|rush|flood|jolt|sense|feeling|flicker|stab|twinge) of (?!the\b|his\b|her\b|humou?r|what|direction|time|smell|light\b|movement|being)\w+", r"something (?:like|akin to|close to|resembling) (?:hope|relief|fear|grief|joy|pride|recognition|regret|\w+ness)",
         r"something (?:in|inside|within|deep|about) (?:his|her|him|them|their|me|my|it|the)[^.,;\n]{0,24} (?:shifted|broke|cracked|loosened|softened|stirred|snapped|changed|tightened|flickered)", r"(?:something|an emotion|a feeling) (?:he|she|they|i|that) (?:couldn't|could not|can't)(?: quite)? (?:name|place|identify|define|read|decipher|describe)", r"(?:unspoken|unsaid|unnamed) (?:words|things|understanding|tension|question|fear)"))

rule("stock-name", "told", "NNNNN---",
     ("Nombre de molde: lo usan todos los generadores.", "A stock name: every generator uses it."), ("Uno con historia: del sitio, del año, de la familia.", "One with a history: the place, the year, the family."), weight=1.6, es=(
         p(r"(?:Elara|Lyra|Kael|Eldoria|Aeliana|Thorne|Blackwood|Aric|Seraphina|Eldrin|Zephyr|Lysandra|Elowen|Valdoria|Aethel\w*|Villa ?(?:Esperanza|Serena)|San Esperanza|Valle ?(?:Sereno|Escondido|Verde))", cs=1),), en=(
         p(r"(?:Elara|Lyra|Kael|Eldoria|Aeliana|Thorne|Blackwood|Aric|Seraphina|Eldrin|Zephyr|Lysandra|Elowen|Whispering (?:Woods|Pines)|Willow Creek|Willowbrook|Oakhaven|Havenwood|Maplewood|Sarah Chen|Marcus Chen|Elias|Silas|Aethel\w*|Finnian)", cs=1),))

rule("stock-phrase", "lexicon", "NNNNNCCN",
     ("Frase de repertorio: una sola pasa; muchas juntas suenan a máquina.", "A stock phrase: one is fine; many together sound like a machine."), ("Una palabra más corriente, o el detalle que solo tiene esta historia.", "A plainer word, or the detail only this story has."), weight=0.7, es=(
         r"(?:en|desde|hacia) el corazón (?:de|del)", r"con (?:cautela|determinación|una intensidad|una energía|un propósito)", r"(?:calles|callejuelas|calle) empedradas?", r"se adentr(?:ó|aron|aba|aban|aron) en", r"(?:el|un|al) aroma (?:a|de|del)", r"(?:un|el) laberinto de",
         r"(?:brillando|brillaban|brillaba|brillantes) (?:con|como|bajo) (?:una?|el|la|los|las)?", r"(?:resonaba|resonó|resonando|resonaban|resonaron) (?:en|con|por|como)", r"un eco (?:de|que|lejano|del)", r"(?:un|el) símbolo de", r"(?:una|la) promesa de", r"la promesa (?:de|del)",
         r"se (?:cernía|cernían|erguía|erguían) (?:sobre|como|en|ante)", r"las profundidades (?:de|del)", r"(?:en|a) lo más profundo de", r"(?:una|la) (?:joven|mujer|anciana|niña) llamad[oa]", r"(?:un|el) (?:joven|hombre|anciano|niño) llamad[oa]", r"un mundo (?:donde|en el que)",
         r"(?:cambiaría|cambiarían) (?:su|sus|el|la|para) (?:vidas?|destino|mundo|siempre|historia|curso)", r"(?:entretejid|entrelazad|tejid)[oa]s? (?:con|en|por)", r"(?:tejía|tejían|tejiendo|entrelazaban|entretejía)", r"emergi(?:ó|eron|endo) (?:de|del|entre)", r"testigos? (?:mud[oa]s?|silencios[oa]s?|de)",
         r"en ese (?:momento|instante),", r"con cada (?:paso|palabra|latido|respiración|página)", r"(?:desafiando|desafiaba) (?:a|al|la|las|el|los|toda)", r"(?:un|su) (?:propio )?viaje (?:de|hacia|interior)", r"(?:la|una) (?:delgada )?línea entre", r"(?:un|el) futuro (?:incierto|mejor|brillante|donde)",
         r"de manera (?:efectiva|eficaz|más eficiente|significativa|fluida|integral)", r"factores (?:como|clave)", r"puntos clave", r"(?:necesidades|objetivos) específic[oa]s", r"(?:una|mayor|mejor) comprensión (?:más )?(?:profunda|clara|de|del)", r"toma de decisiones informadas?", r"según sea necesario", r"es crucial", r"asegúrate de que", r"a medida que"), en=(
         r"in the heart of", r"the (?:scent|hum|clatter|whispers|echo|echoes|glow) of", r"a stark (?:contrast|reminder)", r"stark contrast to", r"cast(?:ing|s)? (?:a |an |long |deep |eerie )?(?:\w+ )?(?:shadows?|glow|light|hue) (?:over|on|across|upon)", r"(?:the )?cobblestones?(?: streets?)?",
         r"(?:eyes|mind|heart) (?:scanning|racing|reflecting|gleaming|shining|narrowing|wide with|alight with|filled with|fixed on)", r"(?:the sun )?dipped below the horizon", r"(?:a|the) (?:spark|hint|labyrinth|glimmer|surge) of", r"etched (?:with|in|into|on)", r"the very fabric of", r"amidst", r"navigat(?:ed|ing) (?:the|through|a|his|her)",
         r"(?:steeled|bracing|braced) (?:himself|herself|themselves|myself)", r"ready to face", r"echo(?:ed|ing) (?:through|off|in|across)", r"weathered (?:hands?|face|wood|stone|skin)", r"tales of", r"known (?:only )?for (?:his|her|its|their)", r"moved with (?:a|an|the)", r"sparkl(?:ed|ing) with", r"a (?:young|middle-aged) (?:woman|man) named",
         r"a place where", r"(?:his|her|their) (?:newfound|unwavering|quiet) \w+", r"the (?:relentless|distant|rhythmic|gentle|faint) \w+ of", r"with (?:practiced|renewed|newfound|quiet) \w+", r"unlike any(?:thing)? (?:he|she|they|i|other)", r"in that moment", r"each (?:one )?a testament",
         r"(?:it's|it is|it’s) (?:crucial|essential|vital) (?:to|that)", r"aligns? with", r"tailored to", r"key (?:points|takeaways|considerations|differences|aspects)", r"(?:a )?(?:deeper|better|clearer|comprehensive) understanding of", r"rooted in", r"while maintaining", r"breakdown of", r"(?:valuable|actionable|key) insights"))

# ----------------------------------------------------------------------------------------------------------------- the interface
rule("ui-cheer", "ui", "-----F--",
     ("La interfaz no saluda ni celebra.", "An interface does not greet or cheer."), ("Di qué ha pasado: «Guardado».", "Say what happened: “Saved”."), weight=2, es=(
         p(r"¡[^!\n]{1,80}!", nb=1), r"(?:ups|vaya|oh no|genial|enhorabuena|bienvenid[oa]s?(?: de nuevo)?|todo listo|hola de nuevo)"), en=(
         p(r"[^.!?\n]{1,80}!", nb=1), r"(?:oops|whoops|uh oh|awesome|congratulations|congrats|welcome(?: back)?|you're all set|all set|yay|hooray)"))
rule("ui-vague", "ui", "-----F--",
     ("No dice qué ha fallado ni qué hacer.", "It does not say what failed or what to do."), ("Qué ha pasado y la salida: «Talos está apagado. Encender».", "What happened and the way out: “Talos is off. Turn it on”."), weight=2, es=(
         r"(?:algo (?:ha ido|ha salido|fue|salió|va) mal)", r"(?:ha ocurrido|se ha producido|ocurrió|hubo) un (?:error|problema)(?: inesperado)?", r"(?:inténtalo|inténtelo|prueba|vuelve a intentarlo) (?:de nuevo |otra vez )?(?:más tarde)", r"error (?:desconocido|inesperado)", r"lo sentimos"), en=(
         r"something went wrong", r"an? (?:unexpected |unknown )?error (?:has )?occurred", r"(?:please )?try again later", r"(?:unknown|unexpected) error", r"we're sorry|we are sorry|sorry,"))
rule("ui-explain", "ui", "-----FC-",
     ("Explica la pantalla.", "It explains the screen."), ("Si hace falta explicarla, arregla la pantalla; el texto sobra.", "If it needs explaining, fix the screen; the text goes."), weight=1.6, es=(
         r"(?:aquí|desde aquí|en esta (?:sección|pantalla|página|vista|ventana)|en este (?:apartado|panel)) (?:puedes|podrás|puede|encontrarás|verás|se muestra\w*|se listan|aparecen|aparecerán|tienes)", r"(?:gestiona|administra|explora|descubre|organiza|visualiza|controla|personaliza) (?:tus|todas tus|todos tus|fácilmente|de forma|tu)",
         r"haz clic (?:aquí|en el botón|para)", r"(?:te permite|permite que|sirve para que puedas)"), en=(
         r"(?:here|in this (?:section|screen|page|view|panel)|from here),? (?:you can|you'll|you will|we)", r"(?:manage|explore|discover|organize|visualize|customize|browse) (?:your|all your|and)", r"click (?:here|the button|to)", r"(?:lets|allows|enables) you to"))
rule("ui-hype", "ui", "-NNN-FFN",
     ("Vende en vez de decir.", "It sells instead of telling."), ("Quita el adjetivo o pon la cifra.", "Drop the adjective or give the figure."), weight=1.4, es=(
         r"(?:de (?:forma|manera) (?:rápida|sencilla|fácil|sencilla y rápida|rápida y sencilla|intuitiva|automática y))", r"(?:potente|intuitiv[oa]|revolucionari[oa]|increíble|mágic[oa]|ultrarrápid[oa]) (?:herramienta|interfaz|plataforma|función|solución|motor)?", r"sin (?:esfuerzo|complicaciones|dolores de cabeza)", r"en (?:cuestión de segundos|un abrir y cerrar de ojos|un solo clic)", r"todo (?:lo que necesitas )?en un (?:solo|único) lugar", r"(?:simplemente|solo|sólo) (?:haz|tienes que|elige|escribe|arrastra|pulsa)", r"a tu medida|a otro nivel"), en=(
         r"(?:powerful|intuitive|revolutionary|blazing(?:ly)?[- ]fast|lightning[- ]fast|effortless(?:ly)?|magical|supercharged|state-of-the-art|world-class|best-in-class)", r"in (?:seconds|no time|just a few clicks|one click|a single click)", r"all in one place|all-in-one", r"(?:simply|just) (?:click|drag|type|choose|select|pick)", r"out of the box|and much more|and more!"))
rule("ui-verb", "ui", "-----C--",
     ("El botón no dice qué hace.", "The button does not say what it does."), ("El verbo de la acción: «Guardar», «Buscar en el correo».", "The verb of the action: “Save”, “Search the mail”."), weight=0.8, es=(
         p(r"(?:aceptar|enviar|ok|vale|continuar|sí|de acuerdo|entendido|procesar|ejecutar)", nb=1, at="whole"),), en=(
         p(r"(?:ok|okay|submit|yes|continue|proceed|got it|accept|process|execute)", nb=1, at="whole"),))
rule("ui-stop", "ui", "-----C--",
     ("Punto final en una etiqueta.", "A full stop on a label."), ("Quítalo.", "Take it out."), weight=0.5, detector=True)
rule("ui-word", "ui", "-----F--",
     ("Palabra que la familia no usa en la interfaz.", "A word the family does not use in its interface."), ("Mira el glosario.", "See the glossary."), weight=1.2)
rule("ui-please", "ui", "-----C--",
     ("Cortesía que alarga.", "Politeness that adds length."), ("Quítala.", "Drop it."), weight=0.6, es=(p(r"(?:por favor,? |,? por favor)", nb=1, fix=""),), en=(p(r"(?:please,? |,? please)", nb=1, fix=""),))

# ------------------------------------------------------------------------------------------------------- word sets the detectors use
SETS = {
    "es": {
        "synonyms": [
            ["empresa", "compañía", "firma", "corporación", "entidad", "organización", "sociedad"], ["libro", "obra", "volumen", "título", "ejemplar", "tomo"], ["coche", "vehículo", "automóvil", "turismo", "auto"],
            ["casa", "vivienda", "inmueble", "hogar", "residencia", "domicilio"], ["perro", "can", "animal", "mascota", "sabueso"], ["gato", "felino", "minino", "animal"], ["proyecto", "iniciativa", "propuesta", "programa"],
            ["estudio", "investigación", "trabajo", "análisis", "informe"], ["problema", "desafío", "reto", "dificultad", "obstáculo"], ["importante", "fundamental", "crucial", "esencial", "clave", "vital", "primordial", "imprescindible"],
            ["ciudad", "urbe", "metrópoli", "localidad", "municipio"], ["médico", "doctor", "facultativo", "galeno", "especialista"], ["niño", "pequeño", "chiquillo", "infante", "menor", "crío"], ["policía", "agente", "oficial", "uniformado"],
            ["herramienta", "solución", "plataforma", "sistema", "aplicación"], ["mejorar", "optimizar", "potenciar", "perfeccionar", "fortalecer"]],
        "said": ["espetó", "inquirió", "musitó", "sentenció", "masculló", "farfulló", "balbuceó", "bramó", "rugió", "siseó", "apostilló", "aseveró", "exclamó", "aseguró", "confesó", "admitió", "murmuró", "susurró", "replicó", "repuso", "soltó", "indagó", "concluyó", "aventuró", "corroboró", "afirmó", "declaró", "gruñó", "gimió", "sollozó", "increpó", "profirió", "interpeló", "terció", "matizó", "puntualizó", "zanjó"],
        "plain": ["dijo", "dice", "preguntó", "pregunta", "contestó", "contesta", "respondió", "responde", "decía", "digo", "dije"],
        "mente": ["mente", "demente", "clemente", "inclemente", "vehemente", "simiente", "aumente", "comente", "fomente", "alimente", "lamente", "experimente", "incremente", "implemente", "documente", "fundamente", "argumente", "complemente", "atormente", "fermente", "cimente", "reglamente", "ornamente", "sedimente", "segmente", "fragmente", "pigmente", "escarmente", "condimente", "cumplimente", "instrumente", "parlamente", "suplemente", "desmiente", "miente", "siente", "caliente", "diente", "gente", "presente", "actualmente", "solamente", "igualmente", "finalmente", "nuevamente", "únicamente"],
        "stop": ["el", "la", "los", "las", "un", "una", "y", "a", "en", "de", "se", "lo", "que", "no", "su", "sus", "me", "le", "pero", "al", "con", "por", "si"],
        "months": [],
    },
    "en": {
        "synonyms": [
            ["company", "firm", "corporation", "organization", "enterprise", "business"], ["book", "work", "volume", "title", "tome", "novel"], ["car", "vehicle", "automobile", "sedan"], ["house", "home", "residence", "dwelling", "property"],
            ["dog", "canine", "animal", "hound", "pet", "pup"], ["cat", "feline", "animal", "kitty"], ["project", "initiative", "proposal", "program"], ["study", "research", "work", "analysis", "report"], ["problem", "challenge", "difficulty", "obstacle", "hurdle"],
            ["important", "crucial", "essential", "vital", "key", "pivotal", "critical", "fundamental"], ["city", "metropolis", "town", "municipality"], ["doctor", "physician", "medic", "specialist"], ["child", "youngster", "kid", "infant", "tot"],
            ["tool", "solution", "platform", "system", "application"], ["improve", "enhance", "optimize", "boost", "strengthen", "elevate"]],
        "said": ["exclaimed", "murmured", "whispered", "muttered", "breathed", "hissed", "growled", "snarled", "barked", "quipped", "retorted", "mused", "intoned", "declared", "proclaimed", "chuckled", "sighed", "rasped", "stammered", "stuttered", "interjected", "opined", "queried", "inquired", "ventured", "conceded", "admitted", "confessed", "drawled", "purred", "croaked", "snapped", "countered"],
        "plain": ["said", "says", "asked", "asks", "replied", "answered", "told"],
        "mente": ["only", "family", "early", "likely", "unlikely", "friendly", "lonely", "ugly", "silly", "fly", "supply", "apply", "reply", "july", "daily", "holy", "belly", "jelly", "bully", "rely", "ally", "italy", "lovely", "elderly", "assembly", "anomaly", "homely", "lively", "deadly", "costly", "orderly", "curly", "woolly", "monthly", "weekly", "yearly", "kindly", "billy", "sally", "molly", "emily", "kelly", "lily", "polly", "butterfly", "monopoly", "multiply", "imply", "comply", "really", "actually", "finally", "nearly", "especially", "exactly", "usually", "probably", "simply", "hardly", "recently", "currently", "chilly", "hilly", "folly", "rally", "tally", "bodily", "worldly", "cowardly", "scholarly", "ghastly", "heavenly", "leisurely", "masterly", "beastly", "earthly", "sickly", "stately", "timely", "unruly", "wily", "burly", "surly", "bubbly", "crumbly", "wobbly", "cuddly", "comely", "gnarly", "prickly", "scraggly", "squiggly", "wrinkly"],
        "stop": ["the", "a", "an", "and", "to", "in", "of", "it", "he", "she", "i", "you", "we", "they", "but", "his", "her", "that", "this", "there", "if", "is", "was"],
        "months": [],
    },
}

GROUPS = {
    "chat": ("Restos del asistente", "Left by the assistant"), "opening": ("Arranques de molde", "Stock openings"), "closing": ("Cierres con moraleja", "Endings with a moral"),
    "contrast": ("«No es X, es Y»", "“It's not X, it's Y”"), "triad": ("De tres en tres", "Threes"), "empty": ("Palabras huecas", "Empty words"), "filler": ("Relleno", "Filler"),
    "adverb": ("Adverbios", "Adverbs"), "gerund": ("Gerundios de después", "Trailing participles"), "calque": ("Calcos del inglés", "Word-for-word translation"), "typography": ("Rayas, negritas y títulos", "Dashes, bold and headings"),
    "rhythm": ("Ritmo", "Rhythm"), "synonyms": ("Sinónimos por no repetir", "Synonyms for the sake of it"), "image": ("Imágenes gastadas", "Worn images"), "body": ("Gestos de catálogo", "Stock gestures"),
    "told": ("Emoción contada", "Emotion told"), "ui": ("Interfaz", "Interface"), "voice": ("Se aparta de su voz", "Away from the voice"), "lexicon": ("Palabras de máquina", "Machine words"),
}


# ------------------------------------------------------------------------------------------------------------------------- the build
def spaces(pattern: str) -> str:
    """A literal space outside a character class matches any run of spaces (``*`` after it keeps its meaning)."""
    out, i, inside = [], 0, False
    while i < len(pattern):
        c = pattern[i]
        if c == "\\":
            out.append(pattern[i:i + 2])
            i += 2
            continue
        if c == "[":
            inside = True
        elif c == "]":
            inside = False
        if c == " " and not inside:              # `` ?`` and `` *`` are «maybe a space»
            if pattern[i + 1:i + 2] in ("*", "?"):
                out.append(r"\s*")
                i += 2
                continue
            if pattern[i + 1:i + 2] == ")" and "(?<" in pattern[:i]:       # inside a lookbehind: fixed width
                out.append(r"\s")
            else:
                out.append(r"\s+")
        else:
            out.append(c)
        i += 1
    return "".join(out)


def anchors(source: str) -> list[str]:
    """Literals one of which must be in any text the pattern matches (the engine skips the pattern without them)."""
    from re import _parser as parser          # build time only

    def text_of(items: list) -> str:
        return "".join(chr(v) for v in items)

    def best(options: list[list[str]]) -> list[str]:
        options = [o for o in options if o and min(map(len, o)) >= 2 and len(o) <= 70]
        return max(options, key=lambda o: (min(map(len, o)) - 0.02 * len(o)), default=[])

    def walk(tree: Any) -> list[list[str]]:
        found: list[list[str]] = []
        run: list[int] = []

        def flush() -> None:
            if run:
                found.append([text_of(run)])
                run.clear()
        for op, value in tree:
            name = str(op)
            if name == "LITERAL":
                run.append(value)
                continue
            flush()
            if name == "SUBPATTERN":
                found.extend(walk(value[-1]))
            elif name == "BRANCH":
                branches = [best(walk(b)) for b in value[1]]
                if all(branches):
                    found.append(sorted({x for b in branches for x in b}))
            elif name in ("MAX_REPEAT", "MIN_REPEAT") and value[0] >= 1:
                found.extend(walk(value[2]))
        flush()
        return found
    return best(walk(parser.parse(source)))


#: Letters, digits and ``_`` of the Latin alphabets: ``\\p{L}\\p{N}_`` says the same for these languages and takes ten times longer to compile.
W = r"0-9A-Za-z_\u00AA\u00B5\u00BA\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F\u1E00-\u1EFF"


LETTERS = r"A-Za-z\u00AA\u00B5\u00BA\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F"


def to_js(source: str) -> str:
    """The same pattern for ``new RegExp(source, "gu")``."""
    out, i, inside = [], 0, False
    while i < len(source):
        c = source[i]
        if source.startswith("[^\\W\\d_]", i):
            out.append(f"[{LETTERS}]")
            i += 8
            continue
        if source.startswith("[^\\W_]", i):
            out.append(f"[0-9{LETTERS}]")
            i += 6
            continue
        if c == "\\":
            n = source[i + 1]
            if n == "w":
                out.append(W if inside else f"[{W}]")
            elif n == "b":
                out.append(f"(?:(?<=[{W}])(?![{W}])|(?<![{W}])(?=[{W}]))")
            else:
                out.append(c + n)
            i += 2
            continue
        if source.startswith("(?P<", i):
            out.append("(?<")
            i += 4
            continue
        if c == "[":
            inside = True
        elif c == "]":
            inside = False
        out.append(c)
        i += 1
    return "".join(out)


def glossary_words(path: Path = GLOSSARY) -> dict[str, list[tuple[str, str]]]:
    """``{lang: [(pattern, better)]}`` from the two-column tables of the family's glossary; ``*`` is any ending."""
    out: dict[str, list[tuple[str, str]]] = {"es": [], "en": []}
    if not path.is_file():
        return out
    lang = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.strip().startswith("|") else []
        if len(cells) != 2:
            lang = "" if not cells else lang
            continue
        if cells[0] in ("Palabra", "Word"):
            lang = "es" if cells[0] == "Palabra" else "en"
        elif lang and not set(cells[0]) <= set("-: "):
            words = [re.escape(w.strip().lower()).replace(r"\*", r"\w*").replace(r"\ ", " ") for w in cells[0].split(",") if w.strip()]
            if words:
                out[lang].append(("(?:" + "|".join(words) + ")", cells[1]))
    return out


def line_lists() -> dict[str, Any]:
    """The lists for ``line`` and ``gesture``, over the text without accents: ``{groups, line: {es, en}, gesture: {es, en}}``."""
    source = json.loads(LINES.read_text(encoding="utf-8"))
    out: dict[str, Any] = {"groups": source["groups"]}
    for kind in ("line", "gesture"):
        out[kind] = {"es": [], "en": []}
        for group, weight, es, en in source[kind]:
            for lang, pattern in (("es", es), ("en", en)):
                if not pattern:
                    continue
                pattern = pattern.replace(r"\p{L}", r"[^\W\d_]")
                pattern = pattern if group == "stage" else rf"(?<![^\W_])(?:{pattern})(?![^\W_])"
                re.compile(pattern)
                item: dict[str, Any] = {"g": group, "w": weight, "p": pattern}
                found = anchors(pattern)
                if found:
                    item["a"] = found
                out[kind][lang].append(item)
    return out


def compile_patterns(entries: Any, twin: Any = None) -> list[dict[str, Any]]:
    out = []
    for entry in (twin if entries == "es" else entries):
        source, opt = entry if isinstance(entry, tuple) else (entry, {})
        source = spaces(source)
        nb, bl = opt.get("nb"), opt.get("bl", 1)
        if not nb:
            source = (r"(?<!\w)" if bl else "") + "(?:" + source + r")(?!\w)"
        re.compile(source)
        item: dict[str, Any] = {"p": source}
        found = anchors(source)
        if found:
            item["a"] = found
        for key in ("fix", "at", "cs", "raw", "hint"):
            if opt.get(key) is not None:
                item[key] = opt[key]
        out.append(item)
    return out


def build(glossary: Path = GLOSSARY) -> dict[str, Any]:
    tune = json.loads(TUNE.read_text(encoding="utf-8")) if TUNE.is_file() else {}
    rules = []
    for r in RULES:
        item = {k: r[k] for k in ("id", "group", "grades", "why", "hint", "weight")}
        for key in ("where", "at", "detector"):
            if r[key]:
                item[key] = r[key]
        item["es"] = compile_patterns(r["es"])
        item["en"] = compile_patterns(r["en"], r["es"])
        if r["id"] == "ui-word":
            for lang, found in glossary_words(glossary).items():
                item[lang] = compile_patterns([p(pattern, hint=better) for pattern, better in found])
        rules.append(item)
    assert len({r["id"] for r in rules}) == len(rules)
    return {"v": 1, "genres": list(GENRES), "groups": {k: {"es": v[0], "en": v[1]} for k, v in GROUPS.items()}, "rules": rules, "sets": SETS, "lines": line_lists(), "tune": tune}


def js_text(data: dict[str, Any]) -> str:
    copy = json.loads(json.dumps(data))
    for part in [*copy["rules"], copy["lines"]["line"], copy["lines"]["gesture"]]:
        for lang in ("es", "en"):
            for item in part[lang]:
                item["p"] = to_js(item["p"])
    body = json.dumps(copy, ensure_ascii=False, separators=(",", ":"))
    return "// Generated by scripts/build_prose_data.py; the rules are written there.\nexport default " + body + ";\n"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only say whether the generated files are stale")
    parser.add_argument("--glossary", type=Path, default=GLOSSARY, help="another copy of the family's glossary")
    args = parser.parse_args(argv)
    data = build(args.glossary)
    texts = {OUT_JSON: json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", OUT_JS: js_text(data),
             OUT_WORDS: "// Generated by scripts/build_prose_data.py from hoard_link/_data/prose-words.json.\nexport default " + WORDS.read_text(encoding="utf-8").strip() + ";\n"}
    stale = [path for path, text in texts.items() if not path.is_file() or path.read_text(encoding="utf-8") != text]
    if args.check:
        kept = json.loads(OUT_JSON.read_text(encoding="utf-8")) if OUT_JSON.is_file() else {"rules": []}
        old = next((r for r in kept["rules"] if r["id"] == "ui-word"), None)
        if stale and old:                                  # the glossary has its own hands: a new word there does not break anybody's build
            for i, r in enumerate(data["rules"]):
                if r["id"] == "ui-word" and r != old:
                    print("the glossary has changed: python scripts/build_prose_data.py takes its words")
                    data["rules"][i] = {**r, "es": old["es"], "en": old["en"]}
            texts[OUT_JSON], texts[OUT_JS] = json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", js_text(data)
            stale = [path for path, text in texts.items() if not path.is_file() or path.read_text(encoding="utf-8") != text]
        for path in stale:
            print("stale:", path.relative_to(ROOT))
        return 1 if stale else 0
    for path, text in texts.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        print(path.relative_to(ROOT), len(text.encode("utf-8")) // 1024, "KB")
    print(len(data["rules"]), "rules,", sum(len(r["es"]) + len(r["en"]) for r in data["rules"]), "patterns")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
