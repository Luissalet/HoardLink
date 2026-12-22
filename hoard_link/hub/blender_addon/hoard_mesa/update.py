"""The add-on puts its own new version: it takes it from the Hub and starts again without closing Blender."""

from __future__ import annotations

import importlib
import io
import shutil
import sys
import time
import zipfile

import bpy

from . import core
from .core import tr


def on_disk():
    """The version of the files, which the Hub may have changed while this Blender was open."""
    try:
        return core.build_of(core.HERE) if (core.HERE / "link.json").is_file() else ""
    except OSError:                                              # they are being replaced right now
        return ""


def now():
    core.do(_fetch, key="update", text=tr("Poniendo la versión nueva", "Putting the new version"))


def _fetch():
    until = time.monotonic() + 3
    while time.monotonic() < until and not on_disk():
        time.sleep(0.2)
    if on_disk() not in ("", core.VERSION):                      # the files are already the new ones
        core.later(_put, None)
        return
    status, got = core.hub("GET", "/api/blender/addon.zip", timeout=60, raw=True)
    if status != 200:
        raise RuntimeError(tr("El Hub no la ha dado (%s)", "The Hub did not give it (%s)") % status)
    folder = core.HERE.with_name(core.HERE.name + ".new")
    shutil.rmtree(folder, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(got[0])) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/").split("/", 1)
            if len(name) == 2 and name[1] and ".." not in name[1] and not info.is_dir():
                target = folder / name[1]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(info))
    if not (folder / "__init__.py").is_file():
        raise RuntimeError(tr("Lo que ha llegado no es el complemento", "What arrived is not the add-on"))
    link = core.HERE / "link.json"
    if link.is_file():
        shutil.copy2(link, folder / "link.json")
    core.later(_put, folder)


def _put(folder):
    """Swap the files, when they are to be, and register again, from a timer: the button that asked for it has already returned."""
    package, here = __package__, core.HERE

    def again():
        import addon_utils
        addon_utils.disable(package)
        for name in [n for n in sys.modules if n == package or n.startswith(package + ".")]:
            del sys.modules[name]
        if folder is not None:
            for old in here.glob("*.py"):
                old.unlink()
            for new in folder.iterdir():
                shutil.move(str(new), str(here / new.name))
            shutil.rmtree(folder, ignore_errors=True)
        shutil.rmtree(here / "__pycache__", ignore_errors=True)
        importlib.invalidate_caches()
        addon_utils.enable(package)
        return None
    bpy.app.timers.register(again, first_interval=0.1)
