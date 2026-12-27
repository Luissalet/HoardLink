"""What somebody who arrives needs to know to work in the workshop, written with what there is right now: the general sheet
(``hub_workshop_brief``, ``taller ficha``) and the one of each agent of an order. Pure text from plain data, so nobody has to explain it."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

REPO = Path(__file__).resolve().parents[2]
HOUSE = (REPO.parents[2:3] or (REPO.parent,))[0]          # the folder that holds the family's rules, over the one with its apps
CHANGES = """@@@@ path/file.py
<<<<<<< BUSCAR
exact text
=======
new text
>>>>>>> CAMBIAR
@@@@ path/new.py NUEVO
the whole file"""


def hour(at: Optional[float]) -> str:
    return time.strftime("%H:%M", time.localtime(at)) if at else ""


def command() -> str:
    path = HOUSE / "taller.cmd"
    return str(path) if path.exists() else f"python \"{REPO / 'scripts' / 'taller.py'}\""


def rules(lang: str) -> str:
    names = [str(HOUSE / n) for n in ("AGENTS.md", "CRITERIOS.md") if (HOUSE / n).is_file()]
    if not names:
        return ""
    return (f"Antes de tocar nada, lee {' y '.join(names)}: mandan sobre lo demás. Y el AGENTS.md del repositorio, si lo tiene." if lang == "es"
            else f"Before touching anything read {' and '.join(names)}: they come first. And the repository's own AGENTS.md if it has one.")


def machines(status: Optional[dict[str, Any]], lang: str) -> list[str]:
    es = lang == "es"
    if not status or not status.get("sparks"):
        return ["Prometheus no contesta: no se sabe cómo están las Sparks." if es else "Prometheus does not answer: the state of the Sparks is unknown."]
    words = {"model": ("tiene el modelo cargado", "has the model loaded"), "loading": ("está cargando el modelo", "is loading the model"), "unloading": ("está descargando el modelo", "is unloading the model"),
             "workshop": ("es taller", "is a workshop"), "preparing": ("se está preparando", "is getting ready"), "closing": ("vuelve al modelo", "is going back to the model"),
             "free": ("no tiene modelo ni está abierta como taller", "has no model and is not opened as a workshop"), "offline": ("no contesta", "does not answer")}
    most = (status.get("limits") or {}).get("agents")
    out = []
    for s in status["sparks"]:
        line = f"{s['name']} {words.get(s['mode'], (s['mode'], s['mode']))[0 if es else 1]}"
        if s.get("reserved"):
            line += f"; {'no se usa' if es else 'not used'}: {s['reserved']['es' if es else 'en']}"
        elif s["mode"] == "workshop":
            free = ((s.get("memory") or {}).get("available") or 0) / 1e9
            line += f", {s.get('agents') or 0}{f' de {most}' if es else f' of {most}'} {'agentes' if es else 'agents'}, {free:.0f} GB {'libres' if es else 'free'}"
            if (s.get("working") or 0) > (s.get("agents") or 0):
                line += f", {s['working']} cosas en marcha" if es else f", {s['working']} things running"
            if (s.get("guard") or {}).get("gpu_busy"):
                line += ", GPU en marcha" if es else ", GPU working"
        elif s["mode"] == "free" and s.get("working"):
            line += f", y se está trabajando en ella ({s['working']} en marcha)" if es else f", and work is going on there ({s['working']} running)"
        elif s["mode"] == "free":
            line += ": un encargo la abre solo" if es else ": an order opens it by itself"
        out.append(line + ".")
    back = status.get("returns") or {}
    if back.get("at"):
        out.append(f"El modelo vuelve a las {hour(back['at'])}: antes, commit y entrega; lo que siga en marcha se para." if es else f"The model comes back at {hour(back['at'])}: commit and hand in before; whatever still runs is stopped.")
    elif back.get("idle"):
        out.append("El modelo vuelve cuando no quede trabajo." if es else "The model comes back when there is no work left.")
    return out


def how(copy: str, lang: str, *, order: bool) -> str:
    c, at = "taller", f"@{copy}" if copy else ("@COPIA" if lang == "es" else "@COPY")
    if lang == "es":
        rows = [(f"{c} lleva REPO {at[1:]} [--en N]", "crea tu copia en una Spark, con cien puertos y carpeta de datos propios. Repetida, deja lo último del PC en la rama `pc`")] if not copy else []
        rows += [
            (f"{c} {at} corre guion.sh [args]", "ejecuta en tu copia un guion bash que escribes aquí. Agrupa: diez comprobaciones cuestan lo mismo que una"),
            (f'{c} {at} orden "git log --oneline | head"', "una orden suelta"),
            (f"{c} {at} cambia cambios.txt", "aplica cambios de texto, todos o ninguno (formato abajo)"),
            (f"{c} {at} sube FICHEROS DESTINO   |   baja RUTAS CARPETA", "lleva y trae ficheros"),
            (f'{c} {at} lanza web "ORDEN" --puerto P   |   mira web   |   para web', "deja algo en marcha con nombre, mira su salida, lo para"),
            (f"{c} {at} foto URL [--movil] [--claro]", "captura una página que corre en la Spark, mide si se desborda y la trae al PC"),
            (f"{c} {at} alinea", "pone lo último del PC debajo de tus commits; si choca, lo dice y no toca nada"),
        ]
        rows += [(f'{c} {at} avance 40 "Qué estás haciendo"', "lo ve el dueño en la pantalla Taller: actualízalo al cambiar de fase"),
                 (f"{c} {at} entrega entrega.md [--capturas a.png b.png]", "al terminar. Con esto acaba tu trabajo: el dueño conserva o descarta; no integres tú")] if order else [
                 (f'{c} {at} integra --prueba "ORDEN" [--dist client/dist]', "alinea, prueba y, si pasa, lleva los commits a la rama principal del PC y los sube")]
        table = "\n".join(f"- `{a}`: {b}." for a, b in rows)
        return (f"La orden es `{command()}`; abajo, `taller`.\n\n{table}\n\nEn tus guiones tienes `$COPIA`, `$PUERTO` (el primero de tus cien) y `$DATOS`. Las herramientas están puestas: uv, Python 3.13, node, npm, rg, ffmpeg y Playwright con "
                f"Chromium (`$W/tools/qa/bin/python`).\nFormato de los cambios (cada bloque, una sola vez en el fichero; `BUSCAR x3` si son tres):\n```\n{CHANGES}\n```")
    rows = [(f"{c} lleva REPO {at[1:]} [--en N]", "creates your copy on a Spark, with a hundred ports and a data folder of its own. Again, it leaves the newest code of the PC in the branch `pc`")] if not copy else []
    rows += [
        (f"{c} {at} corre script.sh [args]", "runs in your copy a bash script you write here. Group things: ten checks cost the same as one"),
        (f'{c} {at} orden "git log --oneline | head"', "one command"),
        (f"{c} {at} cambia changes.txt", "applies text changes, all or none (format below)"),
        (f"{c} {at} sube FILES DEST   |   baja PATHS FOLDER", "sends and brings files"),
        (f'{c} {at} lanza web "COMMAND" --puerto P   |   mira web   |   para web', "leaves something running with a name, shows its output, stops it"),
        (f"{c} {at} foto URL [--movil] [--claro]", "takes a picture of a page that runs on the Spark, says whether it overflows and brings it to the PC"),
        (f"{c} {at} alinea", "puts the newest code of the PC under your commits; on a conflict it says so and touches nothing"),
    ]
    rows += [(f'{c} {at} avance 40 "What you are doing"', "the owner sees it on the Workshop page: update it when you change phase"),
             (f"{c} {at} entrega handover.md [--capturas a.png b.png]", "when you finish. Your work ends here: the owner keeps or discards; do not integrate yourself")] if order else [
             (f'{c} {at} integra --prueba "COMMAND" [--dist client/dist]', "aligns, tests and, if it passes, takes the commits to the PC's main branch and pushes them")]
    table = "\n".join(f"- `{a}`: {b}." for a, b in rows)
    return (f"The command is `{command()}`; below, `taller`.\n\n{table}\n\nYour scripts have `$COPIA`, `$PUERTO` (the first of your hundred ports) and `$DATOS`. The tools are there: uv, Python 3.13, node, npm, rg, ffmpeg and Playwright with "
            f"Chromium (`$W/tools/qa/bin/python`).\nFormat of the changes (each block once in the file; `BUSCAR x3` when it is three times):\n```\n{CHANGES}\n```")


def limits(status: Optional[dict[str, Any]], lang: str) -> str:
    li = (status or {}).get("limits") or {}
    cores, with_gpu, most = li.get("cores", 9), li.get("cores_gpu", 4), li.get("agents", 16)
    if lang == "es":
        return "\n".join(f"- {x}" for x in (
            f"Una Spark se apaga entera con un pico de consumo de la GPU o con la GPU y los núcleos a tope. El reloj de la GPU tiene un tope: nadie lo quita. Hay {cores} núcleos para todos, {with_gpu} con la GPU en marcha, y {most} agentes por máquina.",
            "Lo pesado de procesador (compilar, `npm ci`, muchas pruebas) va detrás de `pesado`, que hace cola: `pesado npm ci`.",
            "Lo que use la GPU va por la cola del taller, no a mano: `taller trabajo` o `hub_workshop_job`.",
            "Titula los trabajos «proyecto | pieza | paso»: la página enseña en qué pieza está cada Spark.",
            "Para solo lo que hayas arrancado tú, por su nombre o su PID. Nunca `pkill` ni procesos de otros.",
            "En las Sparks no se ponen claves ni se inicia sesión en nada. GitHub solo se toca desde el PC, y lo hace la orden.",
            "Una app de prueba no habla con el Hub ni con el Faustus de verdad: ya apuntan a ninguna parte. Si necesitas uno, arranca el tuyo en tus puertos.",
            "Commits pequeños, en inglés y en imperativo, con el autor que ya está puesto y sin coletillas. `git add` por ruta. Ni capturas, ni registros, ni datos en los repositorios."))
    return "\n".join(f"- {x}" for x in (
        f"A Spark switches itself off with a peak of power of its GPU, or with the GPU and the cores both at full. The GPU clock has a ceiling: nobody takes it away. There are {cores} cores for everybody, {with_gpu} while the GPU works, and {most} agents per machine.",
        "Whatever is heavy on the processor (builds, `npm ci`, long test runs) goes behind `pesado`, which queues it: `pesado npm ci`.",
        "Whatever uses the GPU goes through the queue of the workshop, not by hand: `taller trabajo` or `hub_workshop_job`.",
        "Title the jobs “project | piece | step”: the page shows which piece each Spark is on.",
        "Stop only what you started, by its name or its PID. Never `pkill`, never processes of others.",
        "No keys are put on the Sparks and nobody signs in there. GitHub is only touched from the PC, and the command does it.",
        "An app under test does not talk to the real Hub nor the real Faustus: they already point nowhere. If you need one, start your own on your ports.",
        "Small commits, in English and in the imperative, with the author already set and no trailers. `git add` by path. No pictures, logs nor data in the repositories."))


def general(status: Optional[dict[str, Any]], *, copy: Optional[dict[str, Any]] = None, repos: Optional[list[str]] = None, lang: str = "es", now: Optional[float] = None) -> str:
    """Everything needed to start working in the workshop without anybody explaining it."""
    es, now = lang == "es", now or time.time()
    parts = [f"# {'Taller de las Sparks' if es else 'Workshop of the Sparks'} ({hour(now)})", "\n".join(machines(status, lang)),
             ("## Cómo se trabaja\nTú sigues en el PC; el código se compila y se prueba en una Spark (Linux ARM64), no aquí." if es
              else "## How to work\nYou stay on the PC; the code is built and tested on a Spark (Linux ARM64), not here."),
             how(copy["copy"] if copy else "", lang, order=False)]
    if copy:
        parts.insert(2, where(copy, lang))
    elif repos:
        parts.append(("Repositorios: " if es else "Repositories: ") + ", ".join(repos) + ".")
    parts += [("## Límites\n" if es else "## Limits\n") + limits(status, lang), rules(lang),
              ("Sin consola, lo mismo por el Hub: `hub_workshop_copy`, `_run`, `_bring`, `_job`, `_send`." if es else "Without a console, the same through the Hub: `hub_workshop_copy`, `_run`, `_bring`, `_job`, `_send`.")]
    return "\n\n".join(p for p in parts if p)


def where(copy: dict[str, Any], lang: str) -> str:
    ports = copy.get("ports") or [0, 0]
    if lang == "es":
        return (f"Tu copia de {copy['repo']} es `{copy['copy']}`, en la {copy.get('spark_name') or copy['spark']}: `~/work/src/{copy['copy']}`, rama {copy.get('branch') or 'main'}, "
                f"puertos {ports[0]}-{ports[1]}, datos en `~/work/tmp/{copy['copy']}`.")
    return (f"Your copy of {copy['repo']} is `{copy['copy']}`, on {copy.get('spark_name') or copy['spark']}: `~/work/src/{copy['copy']}`, branch {copy.get('branch') or 'main'}, "
            f"ports {ports[0]}-{ports[1]}, data in `~/work/tmp/{copy['copy']}`.")


def assignment(order: dict[str, Any], worker: dict[str, Any], copies: list[dict[str, Any]], status: Optional[dict[str, Any]], *, lang: str = "es") -> str:
    """What one agent of an order is given: what is wanted, where it works, how, and how it hands in."""
    es = lang == "es"
    others = [w for w in order["workers"] if w["key"] != worker["key"]]
    mine = worker.get("part") or ""
    head = ["# " + order["title"], order["goal"].strip()]
    if mine:
        head.append(("**Tu parte**: " if es else "**Your part**: ") + mine)
        if others:
            head.append(("De lo demás se ocupan otros agentes, cada uno en su copia: " if es else "Other agents have the rest, each in its own copy: ") + "; ".join(w.get("part") or w["name"] for w in others)
                        + (". No lo hagas tú." if es else ". Do not do it."))
    elif others:
        head.append(f"Otros {len(others)} agentes hacen este mismo encargo por su cuenta para elegir el mejor: no te coordines con ellos." if es
                    else f"{len(others)} more agents do this same assignment on their own so the best one is chosen: do not coordinate with them.")
    if order.get("until"):
        head.append(f"Tiene que estar entregado a las {hour(order['until'])}. Integra en tu copia cada pieza que funcione: si se acaba el tiempo o la cuota, cuenta lo que esté en commits." if es
                    else f"It has to be handed in by {hour(order['until'])}. Commit every piece that works: if time or quota runs out, what counts is what is committed.")
    if order.get("tests"):
        head.append((f"Se da por bueno si pasa: `{order['tests']}`." if es else f"It is good when this passes: `{order['tests']}`."))
    place = "\n".join(where(c, lang) for c in copies)
    first = copies[0]["copy"] if copies else ""
    end = ("## Al terminar\nEscribe `entrega.md` en el PC: qué has hecho, en una frase por cosa; qué has probado y cómo; qué falta y por qué. Luego `entrega`. Sin entrega, el encargo no cuenta." if es
           else "## When you finish\nWrite `entrega.md` on the PC: what you did, one sentence each; what you tested and how; what is missing and why. Then `entrega`. Without it the assignment does not count.")
    text = "\n\n".join(p for p in ["\n\n".join(head), ("## Dónde\n" if es else "## Where\n") + place + "\n" + "\n".join(machines(status, lang)[-1:]),
                                   ("## Cómo\nTú corres en el PC; el código se prueba en la Spark, con esta orden:" if es else "## How\nYou run on the PC; the code is tested on the Spark, with this command:"),
                                   how(first, lang, order=True), ("## Límites\n" if es else "## Limits\n") + limits(status, lang), rules(lang), end] if p)
    return text[:11900]


__all__ = ["assignment", "command", "general", "hour", "machines"]
