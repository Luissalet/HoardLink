"""Check «Pantallas» on this computer. By itself it only reads: which monitors there are and whether each one can be told
from the others, the windows a scene could place, and what the running Hub would do now. ``--move`` asks first, and then
moves a small window of its own through every monitor and closes it: no other window is touched.

    python scripts/check_screens.py [--move] [--url http://127.0.0.1:8810]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
OWN = "Prueba de Pantallas"
WINDOW = f"import tkinter as t; r = t.Tk(); r.title({OWN!r}); r.geometry('420x260+80+80'); r.after(60000, r.destroy); r.mainloop()"


def say(ok: bool | None, text: str) -> bool:
    print({True: "bien   ", False: "FALLA  ", None: "       "}[ok] + text)
    return ok is not False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--move", action="store_true", help="move a window of its own through the monitors (asks first)")
    parser.add_argument("--url", default="http://127.0.0.1:8810")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from hoard_link.hub import desktop, screens_plan as sp
    from hoard_link.hub.screens_layer import system_layer

    layer = system_layer({})
    if not layer.available:
        say(None, "Este ordenador no tiene una capa de ventanas: aquí solo se pueden editar las pantallas.")
        return 0
    start = time.perf_counter()
    monitors = layer.monitors()
    took = (time.perf_counter() - start) * 1000
    ids = sp.identify(monitors, {})
    rows = [{"id": ids[m.handle], "rect": m.rect, "label": m.label, "primary": m.primary, "mm": m.mm} for m in monitors]
    names = sp.places(rows)
    good = say(bool(monitors), f"{len(monitors)} monitores leídos en {took:.0f} ms")
    same = Counter((m.edid, m.port) for m in monitors)
    for m in sorted(monitors, key=lambda m: m.rect):
        known = bool(m.edid) and same[(m.edid, m.port)] == 1
        good &= say(known, f"{names[ids[m.handle]]['es']}{' (principal)' if m.primary else ''}: {m.label}, {m.rect[2]}×{m.rect[3]}, escala {m.scale:g}, "
                           f"{m.mm[0]}×{m.mm[1]} mm, letra normal a 2 m {20 * sp.minute_of_arc({'rect': m.rect, 'mm': m.mm}, 200):.0f} px" + ("" if known else ": no se distingue de otro"))
    windows = layer.windows()
    good &= say(bool(windows), f"{len(windows)} ventanas a la vista; ninguna se toca")
    good &= say(desktop.find_shell() is not None, "la ventana de escritorio del Hub está instalada (shell)")
    try:
        token = (REPO / "data" / "mcp-token").read_text(encoding="utf-8").strip()
        request = urllib.request.Request(args.url + "/api/screens/plan", headers={"Authorization": "Bearer " + token})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as answer:
            plan = json.load(answer)
        say(True, f"el Hub en marcha haría {len(plan['steps'])} cosas en el modo {plan['mode']}")
        for step in plan["steps"]:
            say(None, f"  {step['name']} en {names.get(step['monitor'], {}).get('es', step['monitor'])}: {step['do']} {step.get('why', '')}")
    except (OSError, ValueError, KeyError) as exc:
        say(None, f"el Hub en marcha no lo dice ({exc}): hay que reiniciarlo para que cargue «Pantallas»")
    if args.move and input("¿Muevo una ventana pequeña mía por todos los monitores? [s/N] ").strip().lower() in ("s", "si", "sí", "y", "yes"):
        own = subprocess.Popen([sys.executable, "-c", WINDOW])
        try:
            window = None
            for _ in range(60):
                window = next((w for w in layer.windows() if w.title == OWN), None)
                if window:
                    break
                time.sleep(.1)
            good &= say(window is not None, "se ve la ventana de prueba")
            for m in monitors if window else ():
                for area in ("left", "full"):
                    want = sp.area_rect(m.work, area)
                    layer.place(window.handle, want)
                    time.sleep(.35)
                    now = next((w.rect for w in layer.windows() if w.handle == window.handle), None)
                    good &= say(now is not None and sp.near(now, want, 2), f"{names[ids[m.handle]]['es']}, {area}: pedido {want}, está en {now}")
        finally:
            own.kill()
    print("Todo bien." if good else "Hay algo que mirar.")
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
