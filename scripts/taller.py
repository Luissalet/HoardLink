"""El Taller desde la terminal: las Sparks para compilar, probar y mandar trabajo. / The workshop from the terminal.

  taller ficha                                   todo lo que hay que saber, al día
  taller estado                                  qué hace cada Spark, encargos y trabajos

Tu copia de un repositorio
  taller lleva REPO [COPIA] [--en N]             la crea en una Spark; repetida, trae lo último del PC a su rama pc
  taller @COPIA corre guion.sh [args]            ejecuta un guion bash de este PC en la copia
  taller @COPIA orden "git status -s"            una orden
  taller @COPIA cambia cambios.txt               aplica cambios de texto, todos o ninguno
  taller @COPIA sube FICHEROS DESTINO            lleva ficheros o carpetas
  taller @COPIA baja RUTAS CARPETA               los trae
  taller @COPIA lanza web "ORDEN" [--puerto P]   lo deja en marcha con nombre;  mira web,  para web
  taller @COPIA foto URL [--movil] [--claro]     fotografía una página que corre allí
  taller @COPIA alinea                           lo último del PC debajo de tus commits
  taller @COPIA integra [--prueba "ORDEN"] [--dist client/dist]   alinea, prueba, lleva a la rama principal del PC y sube
  taller @COPIA borra [--aunque]                 borra la copia
  taller copias                                  las que hay

Encargos y trabajos
  taller encargo "QUÉ" --repos writer,hub [--agentes 3] [--con claude] [--modelo M] [--esfuerzo high] [--hasta 6:30] [--prueba "ORDEN"]
  taller encargos [ID];  taller conserva ID;  taller descarta ID
  taller @COPIA avance 40 "Qué estás haciendo";  taller @COPIA entrega entrega.md [--capturas a.png b.png]
  taller tipos;  taller trabajo mesh pieza.png [-p resolution=1024];  taller trabajos;  taller trabajo --ver ID [--a CARPETA];  taller cancela ID

Las máquinas
  taller abre [spark1 spark2] [--hasta 7:00] [--inactivo 15] [--demanda] [--mira]   descarga el modelo y las prepara
  taller cierra [--receta R] [--gracia 120] [--mira]                                 vuelve a cargar el modelo
  taller cierra spark2 [--gracia 120] [--mira]                                       cierra solo ese taller, sin cargar nada

Sin @COPIA vale la variable TALLER_COPIA; sin copia, --en N ejecuta en esa Spark. Lo que no cabe en la pantalla queda entero en un fichero."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

REPO = Path(__file__).resolve().parents[1]
MODES = {"model": "con el modelo", "loading": "cargando el modelo", "unloading": "descargando el modelo", "workshop": "taller", "preparing": "preparándose", "closing": "volviendo al modelo", "free": "sin modelo", "offline": "no contesta"}
sys.path.insert(0, str(REPO))
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001 - a stream that is not text
        pass

from hoard_link.hub.cli import Client  # noqa: E402
from hoard_link.hub.workshop_shell import Shell, WorkshopError  # noqa: E402

SHOWN = 14000
ALIASES = {"status": "estado", "sheet": "ficha", "brief": "ficha", "carry": "lleva", "run": "corre", "do": "orden", "change": "cambia", "put": "sube", "get": "baja", "start": "lanza", "look": "mira", "stop": "para",
           "shot": "foto", "align": "alinea", "integrate": "integra", "trae": "integra", "drop": "borra", "copies": "copias", "order": "encargo", "orders": "encargos", "keep": "conserva", "discard": "descarta",
           "progress": "avance", "deliver": "entrega", "kinds": "tipos", "job": "trabajo", "jobs": "trabajos", "cancel": "cancela", "open": "abre", "close": "cierra", "puertos": "copias"}


def data_dir() -> Path:
    return Path(os.environ.get("HOARD_HUB_DATA_DIR") or REPO / "data")


def without_hub(tool: str) -> Optional[Any]:
    """The machines and the heavy jobs are Prometheus': with the Hub closed they are asked to it directly."""
    if tool not in ("status", "brief", "open", "close", "job"):
        return None
    from hoard_link import workshop as family
    from hoard_link.hub.workshop import WorkshopFacet

    base = family.base_url()
    here = SimpleNamespace(config=SimpleNamespace(data_dir=str(data_dir()), isolated=True, language="es", url=""), events=SimpleNamespace(emit=lambda *a: None), facet=lambda i: None,
                           get=lambda i: SimpleNamespace(url=base), reachable=lambda app: app)
    return WorkshopFacet(here, launcher=object()).handlers()[f"hub_workshop_{tool}"]


def hub(tool: str, arguments: Optional[dict[str, Any]] = None, timeout: float = 120.0) -> dict[str, Any]:
    """A tool of the Hub. Only orders need it: copies and commands work with the Hub closed, and the machines and jobs go straight to Prometheus."""
    arguments = {k: v for k, v in (arguments or {}).items() if v not in (None, "", [])}
    env = os.environ.get("HOARD_HUB_DATA_DIR") or os.environ.get("HOARD_HUB_URL") or os.environ.get("HOARD_AGORA_WORKER_TOKEN")
    try:
        status, body = Client(**({} if env else {"data_dir": data_dir()})).tool(f"hub_workshop_{tool}", arguments, timeout=timeout)
    except ValueError as exc:                                # no Hub ever ran here, or an agent without its credential
        status, body = None, {"error": str(exc)}
    result = body.get("result") if isinstance(body.get("result"), dict) else body
    if status is None or "unknown tool" in str(result.get("error")):
        direct = without_hub(tool)
        if direct is None:
            raise WorkshopError("El Hub no contesta: ábrelo. Lo demás funciona sin él." if status is None else "Este Hub es de antes del taller: ciérralo y ábrelo.", "hub")
        result = direct(arguments)
    if result.get("ok") is False or result.get("error"):
        raise WorkshopError(str(result.get("error") or body.get("error") or f"HTTP {status}"), str(result.get("code") or "hub"), **{k: v for k, v in result.items() if k not in ("ok", "error", "code")})
    return result


def say(text: str, name: str = "salida") -> None:
    """What fits, and the whole of it in a file when it does not."""
    text = text.rstrip("\n")
    if len(text) > SHOWN:
        path = Path(tempfile.gettempdir()) / "taller" / f"{name}-{time.strftime('%H%M%S')}.txt"
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
        text = f"{text[:SHOWN // 3]}\n[... {len(text) - SHOWN} caracteres más: {path}]\n{text[-SHOWN * 2 // 3:]}"
    print(text)


def wait_for(path: str, seconds: float = 20.0) -> Path:
    """An agent often writes the script and runs it in the same breath: a file that is still on its way is waited for."""
    p, end = Path(path), time.time() + seconds
    while not p.is_file() and time.time() < end:
        time.sleep(0.25)
    if not p.is_file():
        raise WorkshopError(f"No existe {path}", "not_found")
    size = -1
    while size != p.stat().st_size:
        size = p.stat().st_size
        time.sleep(0.1)
    return p


def span(s: Optional[float]) -> str:
    return "" if s is None else f"{s:.0f} s" if s < 90 else f"{s / 60:.0f} min"


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="taller", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, usage="taller [@COPIA] ORDEN ...", add_help=True)
    p.add_argument("--json", action="store_true", help="la respuesta tal cual")
    sub = p.add_subparsers(dest="do", metavar="ORDEN")

    def verb(name: str, *args: str, **kw: Any) -> argparse.ArgumentParser:
        v = sub.add_parser(name, **kw)
        for a in args:
            v.add_argument(a)
        return v

    for name in ("ficha", "estado", "copias", "trabajos", "tipos", "alinea"):
        verb(name)
    v = verb("lleva", "repo")
    v.add_argument("copia", nargs="?", default="")
    v.add_argument("--quien", default=os.environ.get("AGORA_AGENT") or "")
    v = verb("corre", "guion")
    v.add_argument("args", nargs=argparse.REMAINDER)
    v = verb("orden")
    v.add_argument("orden", nargs="+")
    verb("cambia", "fichero")
    v = verb("sube")
    v.add_argument("rutas", nargs="+")
    v = verb("baja")
    v.add_argument("rutas", nargs="+")
    v = verb("lanza", "nombre", "orden")
    v.add_argument("--puerto", type=int)
    v = verb("mira", "nombre")
    v.add_argument("--lineas", type=int, default=40)
    v = verb("para")
    v.add_argument("nombre", nargs="?", default="")
    v = verb("foto", "url")
    for flag in ("--movil", "--claro", "--entera"):
        v.add_argument(flag, action="store_true")
    v.add_argument("--tam", default="", help="1440x900")
    v.add_argument("--pasos", default="", help="JavaScript antes de la foto")
    v.add_argument("--espera", type=float, default=1.0)
    v.add_argument("--a", default="", help="fichero PNG del PC")
    v = verb("integra")
    v.add_argument("--prueba", default="")
    v.add_argument("--dist", default="")
    v = verb("borra")
    v.add_argument("--aunque", action="store_true", help="aunque tenga commits sin integrar")
    v = verb("encargo", "que")
    v.add_argument("--repos", required=True)
    v.add_argument("--agentes", type=int, default=1)
    v.add_argument("--con", default="")
    v.add_argument("--modelo", default="")
    v.add_argument("--esfuerzo", default="")
    v.add_argument("--hasta", default="")
    v.add_argument("--prueba", default="")
    v.add_argument("--titulo", default="")
    v = verb("encargos")
    v.add_argument("id", nargs="?", default="")
    for name in ("conserva", "descarta"):
        v = verb(name, "id")
        v.add_argument("--solo", default="", help="un agente del encargo")
    v = verb("avance")
    v.add_argument("tanto")
    v.add_argument("que", nargs="?", default="")
    v = verb("entrega", "fichero")
    v.add_argument("--capturas", nargs="*", default=[])
    v.add_argument("--pruebas", default="", help="qué dijeron las pruebas")
    v = verb("trabajo")
    v.add_argument("tipo", nargs="?", default="")
    v.add_argument("entradas", nargs="*")
    v.add_argument("-p", action="append", default=[], metavar="nombre=valor")
    v.add_argument("--titulo", default="")
    v.add_argument("--ver", default="")
    v.add_argument("--a", default="")
    verb("cancela", "id")
    v = verb("abre")
    v.add_argument("sparks", nargs="*")
    v.add_argument("--hasta", default="")
    v.add_argument("--inactivo", type=float, metavar="MIN")
    v.add_argument("--demanda", action="store_true")
    v.add_argument("--resto", default="", help="receta para las demás")
    v.add_argument("--mira", action="store_true", help="solo dice qué pasaría")
    v = verb("cierra")
    v.add_argument("sparks", nargs="*")
    v.add_argument("--receta", default="")
    v.add_argument("--gracia", type=float, metavar="S")
    v.add_argument("--mira", action="store_true")
    for v in sub.choices.values():
        v.add_argument("--en", default="", metavar="N", help="qué Spark")
        v.add_argument("-t", type=float, default=0.0, metavar="S", help="límite en segundos")
        v.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    return p


def show_status(r: dict[str, Any]) -> str:
    out = []
    for s in r["sparks"]:
        doing = ", ".join(d["name"] + (f" {d['progress'] * 100:.0f} %" if d.get("progress") is not None else "") for d in s["doing"][:6])
        out.append(f"{s['name']}: {MODES.get(s['mode'], s['mode'])}" + (f", {s['agents']} agentes" if s.get("agents") else "") + (f", {s['free_gb']} GB libres" if s.get("free_gb") else "") + (", no se usa: " + s["reserved"] if s.get("reserved") else "") + (f". {doing}" if doing else ""))
    back = r.get("returns") or {}
    if back.get("at"):
        out.append("El modelo vuelve a las " + time.strftime("%H:%M", time.localtime(back["at"])))
    op = r.get("operation") or {}
    if op.get("state") == "running":
        out.append(f"{op['kind']}: {(op.get('progress') or 0) * 100:.0f} %" + (f", quedan {span(op['left_s'])}" if op.get("left_s") else ""))
    out += [f"Trabajo {t['id']}: {t['title']}, {t['state']}" + (f" {t['progress'] * 100:.0f} %" if t.get("progress") else "") for t in r.get("jobs") or []]
    out += [f"Encargo {o['id']}: {o['title']}, {o['state']}, {len(o['agents'])} agentes" for o in r.get("orders") or []]
    return "\n".join(out)


def show_order(o: dict[str, Any]) -> str:
    out = [f"{o['title']} ({', '.join(o['repos'])}), {o['state']}"]
    for w in o["workers"]:
        n = len(w["commits"]) if isinstance(w["commits"], list) else w["commits"]
        why = (w.get("why") or {}).get("es") or w.get("error") or w.get("doing") or ""
        out.append(f"  {w['key']}: {w['state']}, {w.get('node_name') or 'sin máquina'}, {n} commits" + (f". {why}" if why else ""))
        if isinstance(w["commits"], list):
            out += [f"    {c['short']} {c['subject']}" for c in w["commits"]]
        if w.get("delivery"):
            out += ["", w["delivery"], ""]
    return "\n".join(out)


def show_job(t: dict[str, Any]) -> str:
    text = lambda x: (x or {}).get("es") if isinstance(x, dict) else x  # noqa: E731
    more = text(t.get("error")) or text((t.get("result") or {}).get("summary")) or text(t.get("waiting")) or text(t.get("step")) or ""
    return f"{t['id']}: {t.get('title') or t.get('kind')}, {t['state']}" + (f" {t['progress'] * 100:.0f} %" if t.get("progress") and t["state"] == "running" else "") + (f", {t['node_name']}" if t.get("node_name") else "") + (f". {more}" if more else "")


def value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def act(a: argparse.Namespace, copy_name: str) -> int:
    shell = Shell(data_dir())
    do, raw = a.do, getattr(a, "json", False)

    def show(result: dict[str, Any], text: str) -> int:
        say(json.dumps(result, ensure_ascii=False, indent=1) if raw else text, do)
        return 0

    def mine() -> dict[str, Any]:
        if not copy_name:
            raise WorkshopError("Di qué copia: taller @COPIA " + do + " ...", "invalid")
        return shell.copy(copy_name)

    if do == "ficha":
        r = hub("brief", {"copy": copy_name})
        return show(r, r["brief"])
    if do == "estado":
        r = hub("status")
        return show(r, show_status(r))
    if do == "copias":
        rows = shell.copies()
        return show(rows, "\n".join(f"@{c['copy']}: {c['repo']} en {c.get('spark_name') or c['spark']}, puertos {c['ports'][0]}-{c['ports'][1]}" + (f", de {c['by']}" if c.get("by") else "") for c in rows.values()) or "No hay copias.")
    if do == "lleva":
        name = a.copia or copy_name
        who = a.quien or name
        try:                                                 # with the Hub up the page of the workshop shows who is there
            r = hub("copy", {"repo": a.repo, "copy": name, "node": a.en, "who": who}, timeout=1900)
        except WorkshopError as exc:
            if exc.code != "hub":
                raise
            r = shell.carry(a.repo, name, a.en or None, by=who)
        warn = f"\nOJO: en el PC hay cambios sin commit, no viajan:\n  " + "\n  ".join(r["pc_dirty"]) if r.get("pc_dirty") else ""
        return show(r, f"{'Creada' if r.get('new') else 'Al día'} @{r['copy']} en {r['spark_name']}: ~/work/src/{r['copy']}, rama {r['branch']}, puertos {r['ports'][0]}-{r['ports'][1]}\nPC: {r['pc_tip']}"
                    + ("" if r.get("new") else f"\nTu rama va {r.get('ahead', 0)} por delante y {r.get('behind', 0)} por detrás: taller @{r['copy']} alinea") + warn)
    if do in ("corre", "orden"):
        row = shell.copy(copy_name) if copy_name and not a.en else None
        if row is None and not a.en:
            raise WorkshopError(f"Di dónde: taller @COPIA {do} ... o taller {do} --en N ...", "invalid")
        script = wait_for(a.guion).read_bytes() if do == "corre" else " ".join(a.orden)
        res = shell.run(row["spark"] if row else a.en, script, copy=row, args=tuple(a.args) if do == "corre" else (), timeout=a.t or 900)
        say(res.out + ("" if res.ok else f"\n[salida {res.rc}]"), f"{copy_name or 'spark' + str(a.en)}-{do}")
        return res.rc
    if do == "cambia":
        row = mine()
        r = shell.ask(row["spark"], "apply", copy=row["copy"], changes=(sys.stdin.read() if a.fichero == "-" else wait_for(a.fichero).read_text(encoding="utf-8-sig")))
        if not r["ok"]:
            say("No se ha cambiado nada:\n  " + "\n  ".join(r["problems"]))
            return 1
        words = {"deleted": "borrado", "written": "escrito", "changed": "cambiado"}
        return show(r, "\n".join(f"{words[f['did']]} {f['file']}" + (f", {f['blocks']} bloques" if f.get("blocks") else "") + (f", {f['already']} ya estaban" if f.get("already") else "") for f in r["files"]))
    if do in ("sube", "baja"):
        row = shell.copy(copy_name) if copy_name else None
        spark = row["spark"] if row else a.en
        if not spark:
            raise WorkshopError(f"Di dónde: taller @COPIA {do} ... o --en N", "invalid")
        if len(a.rutas) < 2 and do == "sube":
            raise WorkshopError("taller @COPIA sube FICHEROS DESTINO", "invalid")
        if do == "sube":
            n = shell.put(spark, a.rutas[:-1], a.rutas[-1], copy=row)
            return show({"bytes": n}, f"Subido: {n / 1e6:.1f} MB")
        got = shell.get(spark, a.rutas[:-1] or a.rutas, a.rutas[-1] if len(a.rutas) > 1 else ".", copy=row)
        return show({"files": got}, "\n".join(got))
    if do in ("lanza", "mira", "para"):
        row = mine()
        if do == "para":
            r = shell.ask(row["spark"], "stop", copy=row["copy"], name=a.nombre)
            return show(r, "Parado: " + (", ".join(r["stopped"]) or "nada"))
        r = shell.ask(row["spark"], "start", copy=row["copy"], name=a.nombre, command=a.orden, port=a.puerto, wait_s=a.t or (30 if a.puerto else 3)) if do == "lanza" else shell.ask(row["spark"], "look", copy=row["copy"], name=a.nombre, lines=a.lineas)
        show(r, ("En marcha" if r["running"] else f"Terminado, salida {r.get('rc')}") + f", PID {r['pid']}\n{r['log']}")
        return 0 if r["running"] or do == "mira" else 1
    if do == "foto":
        row = shell.copy(copy_name) if copy_name else None
        target = a.a or str(Path(tempfile.gettempdir()) / "taller" / f"{copy_name or 'foto'}-{time.strftime('%H%M%S')}.png")
        url = a.url if "://" in a.url else f"http://127.0.0.1:{a.url.lstrip(':')}" if a.url.lstrip(":")[:1].isdigit() else f"http://{a.url}"
        r = shell.shoot(row["spark"] if row else a.en, url, target, copy=row, phone=a.movil, light=a.claro, size=a.tam, steps=a.pasos, wait_s=a.espera, whole=a.entera)
        return show(r, r["file"] + (f"\nSe desborda {r['overflow']} px a lo ancho" if (r.get("overflow") or 0) > 0 else "") + ("\nErrores de la página:\n  " + "\n  ".join(r["errors"]) if r.get("errors") else "") + (f"\n{json.dumps(r['result'], ensure_ascii=False)}" if r.get("result") is not None else ""))
    if do == "alinea":
        row = mine()
        r = shell.catch_up(row["copy"])
        if not r["ok"]:
            say(("Choca, y se ha dejado como estaba: " + ", ".join(r["files"])) if r["code"] == "conflict" else "Antes haz commit de: " + ", ".join(r["dirty_files"]))
            return 1
        return show(r, f"Al día: {r['tip']}, {r['ahead']} commits tuyos por delante")
    if do == "integra":
        row = mine()
        r = shell.integrate(row["copy"], tests=a.prueba, dist=[d for d in a.dist.split(",") if d] or None, tell=lambda t: print(f"[{t}]", flush=True))
        if not r["ok"]:
            say("No se ha integrado nada. " + (f"Las pruebas no pasan:\n{r['output']}" if r["step"] == "tests" else "Choca con lo nuevo del PC en: " + ", ".join(r["files"]) if r["code"] == "conflict" else "Sin commit: " + ", ".join(r["dirty_files"])), "integra")
            return 1
        return show(r, ("En el PC y en GitHub:\n  " + "\n  ".join(r["commits"]) if r["commits"] else "No había commits nuevos.") + (f"\nCompilado: {', '.join(r['dist'])}" if r["dist"] else ""))
    if do == "borra":
        row = mine()
        r = shell.drop(row["copy"], force=a.aunque)
        if not r["ok"]:
            say(f"No se borra: tiene {r['ahead']} commits sin integrar y {r['dirty']} ficheros sin commit. Con --aunque se borra igual.")
            return 1
        try:
            from hoard_link import workshop as family

            family.call("workshop_release", {"key": row["copy"]})
        except Exception:  # noqa: BLE001 - it runs out by itself
            pass
        return show(r, f"Borrada @{row['copy']}")
    if do == "encargo":
        goal = wait_for(a.que[1:]).read_text(encoding="utf-8-sig") if a.que.startswith("@") else a.que
        r = hub("send", {"goal": goal, "repos": [x.strip() for x in a.repos.split(",") if x.strip()], "agents": a.agentes, "provider": a.con, "model": a.modelo, "effort": a.esfuerzo, "until": a.hasta, "tests": a.prueba, "title": a.titulo, "node": a.en})
        return show(r, f"Mandado {r['order']}: {r['title']}, {len(r['agents'])} agentes")
    if do == "encargos":
        r = hub("orders", {"id": a.id})
        return show(r, show_order(r["order"]) if a.id else "\n".join(f"{o['id']}: {o['title']}, {o['state']}, {len(o['workers'])} agentes" for o in r["orders"]) or "No hay encargos.")
    if do in ("conserva", "descarta"):
        r = hub("decide", {"id": a.id, "decision": "keep" if do == "conserva" else "discard", "worker": a.solo, "wait": True}, timeout=1900)
        return show(r, show_order(r["order"]))
    if do == "avance":
        tanto = a.tanto.rstrip("%")
        number = tanto.replace(",", ".").replace(".", "", 1).isdigit()
        r = hub("report", {"copy": mine()["copy"], "percent": float(tanto.replace(",", ".")) if number else None, "doing": a.que if number else " ".join([a.tanto, a.que]).strip()})
        left = (r["until"] - time.time()) if r.get("until") else None
        return show(r, "Apuntado" + (f". Quedan {span(left)}" if left and left > 0 else ". Se ha acabado el plazo: entrega ya" if left else ""))
    if do == "entrega":
        r = hub("report", {"copy": mine()["copy"], "delivery": wait_for(a.fichero).read_text(encoding="utf-8-sig"), "shots": [str(Path(s).resolve()) for s in a.capturas], "tests": a.pruebas}, timeout=300)
        return show(r, f"Entregado: {r['commits']} commits" + (f", {r['shots']} capturas" if r.get("shots") else "") + (f"\nOJO: {r['dirty']} ficheros sin commit, no cuentan. Haz commit y entrega otra vez." if r.get("dirty") else ""))
    if do == "tipos":
        r = hub("job", {"action": "kinds"})
        return show(r, "\n".join(f"{k['id']}: {k['name']['es']}. {(k.get('why_not') or k['gives'])['es']}" + ("" if k.get("status") == "no" or not k.get("params") else "\n    -p " + ", ".join(p["id"] for p in k["params"])) for k in r["kinds"]))
    if do == "trabajos":
        r = hub("job", {"action": "list"})
        return show(r, "\n".join(show_job(t) for t in r.get("tasks") or [*r.get("active", []), *r.get("recent", [])]) or "No hay trabajos.")
    if do == "cancela":
        r = hub("job", {"action": "cancel", "id": a.id})
        return show(r, show_job(r))
    if do == "trabajo":
        if a.ver or not a.tipo:
            if not a.ver:
                raise WorkshopError("taller trabajo TIPO [ficheros], o --ver ID. Los tipos: taller tipos", "invalid")
            r = hub("job", {"action": "get", "id": a.ver, "save_to": str(Path(a.a).resolve()) if a.a else ""}, timeout=1900)
            return show(r, show_job(r) + "".join(f"\n  {f}" for f in r.get("saved") or [o["name"] for o in r.get("outputs") or []]))
        inputs = [str(Path(x).resolve()) if Path(x).exists() else x for x in a.entradas]
        r = hub("job", {"action": "start", "kind": a.tipo, "inputs": inputs, "params": {k: value(v) for k, _, v in (x.partition("=") for x in a.p)}, "title": a.titulo, "node": f"spark{a.en}" if a.en.isdigit() else a.en}, timeout=1900)
        return show(r, show_job(r) + f"\nSigue con: taller trabajo --ver {r['id']}")
    if do in ("abre", "cierra"):
        nodes = [f"spark{s}" if s.isdigit() else s.lower() for s in a.sparks]
        args = {"preview": a.mira} | ({"nodes": nodes, "at": a.hasta, "idle": a.inactivo is not None, "idle_min": a.inactivo, "demand": a.demanda, "rest": a.resto} if do == "abre" else {"recipe": a.receta, "grace_s": a.gracia, **({"nodes": nodes} if nodes else {})})
        r = hub("open" if do == "abre" else "close", args)
        if a.mira:
            es = lambda rows: [f"  {x['es']}" for x in rows or []]  # noqa: E731
            stops = [f"  {s['name']}: {', '.join(d['name'] for d in s['working'])}" for s in r.get("stops") or [] if s["working"]]
            return show(r, "\n".join([*(f"Descarga {u['title']}" for u in r.get("unloads") or []), *(["Para:"] + stops if stops else []), *es(r.get("warnings")), *(["No se puede:"] + es(r.get("blockers")) if r.get("blockers") else []), f"Tarda unos {span(r.get('seconds')) or '(no se sabe aún)'}"]))
        return show(r, "En marcha. Síguelo con: taller estado")
    raise WorkshopError(f"No sé qué es {do!r}", "invalid")


def main(argv: Optional[list[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    copy = os.environ.get("TALLER_COPIA", "").lstrip("@")
    at = next((i for i, x in enumerate(args[:2]) if x.startswith("@") and len(x) > 1 and "encargo" not in args[:i]), None)
    if at is not None:
        copy = args.pop(at)[1:]
    first = next((i for i, x in enumerate(args) if not x.startswith("-")), None)
    if first is not None:
        args[first] = ALIASES.get(args[first], args[first])
    if not args or args[0] in ("-h", "--help", "help", "ayuda"):
        print(__doc__)
        return 0 if args else 2
    a = parser().parse_args(args)
    if not a.do:
        print(__doc__)
        return 2
    try:
        return act(a, copy)
    except WorkshopError as exc:
        first, _, rest = str(exc).partition("\n")             # said in both languages, English first
        print("\n".join(x for x in (first.split(" / ")[-1] if first.count(" / ") == 1 else first, rest) if x), file=sys.stderr)
        return 1
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
