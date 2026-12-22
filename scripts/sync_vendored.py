#!/usr/bin/env python3
"""Refresh the copy of ``hoard_link/`` (and ``hoard-link.js``) every app vendors.

The library is vendored, not pip-installed, so each app runs with whatever
copy it has — and twenty apps drift twenty ways. This script makes the
copies equal to this repository's ``hoard_link/`` again:

    python scripts/sync_vendored.py                  # every sibling app that vendors it
    python scripts/sync_vendored.py --apps funes scribe
    python scripts/sync_vendored.py --install borges argus   # vendor it where it is missing
    python scripts/sync_vendored.py --dry-run
    python scripts/sync_vendored.py --apps funes --files copilot.py --check
    python scripts/sync_vendored.py --apps hermes --book     # the book engine's templates and fonts too

A Python app vendors the package at ``<app>/<package>/hoard_link/``; a
Node app vendors ``<app>/server/hoard-link.js`` and the Node commons
(``js/hoard-commons/``) at ``<app>/server/hoard-commons/``. ``--install`` puts the
package next to the app's ``__main__.py`` (or ``main.py``) when no copy
exists yet. ``__pycache__`` is never copied, and nothing outside the
vendored folder is touched. Roots default to the folder above this
repository; ``--roots`` overrides it.
"""

from __future__ import annotations

import argparse
import filecmp
import importlib.machinery
import importlib.util
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC_PY = REPO / "hoard_link"
SRC_JS = REPO / "js" / "hoard-link.js"
SRC_JS_COMMONS = REPO / "js" / "hoard-commons"      # the Node commons, vendored as server/hoard-commons/


class _ReadOnlySourceLoader(importlib.machinery.SourceFileLoader):
    def set_data(self, path, data, **kwargs):
        # The CLI inspects two modules by path even in --check mode.
        pass


def _module_text(filename: str, attribute: str) -> str:
    """``attribute`` of ``hoard_link/<filename>``, loaded by path (standard library modules, no package import)."""
    loader = _ReadOnlySourceLoader("_generated_" + Path(filename).stem, str(SRC_PY / filename))
    spec = importlib.util.spec_from_file_location(loader.name, loader.path, loader=loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module          # dataclasses look their module up while it loads
    try:
        spec.loader.exec_module(module)
        return getattr(module, attribute)
    finally:
        sys.modules.pop(spec.name, None)


def launcher_text() -> str:
    """The copilot launcher as the Node commons serve it: the Python ``LAUNCHER_JS`` is canonical."""
    return _module_text("copilot_launcher.py", "LAUNCHER_JS")


#: Node commons written from a Python string, which is canonical: ``js/hoard-commons/<name>`` <- ``hoard_link/<module>``
#: ``<attribute>``. Each is regenerated before the commons are copied, and ``--check`` reports a stale one.
GENERATED_JS = (
    ("copilot-launcher.js", "copilot_launcher.py", "LAUNCHER_JS"),
    ("related.js", "related_element.py", "RELATED_JS"),          # the <hoard-related> element
    ("known.js", "known_element.py", "KNOWN_JS"),                # the <hoard-known> element
    ("uri-links.js", "uri_links_element.py", "URI_LINKS_JS"),    # «family links»: hoardLinks.enhance and <hoard-links>
    ("family-materials.json", "fam_materials.py", "VOCABULARY_JSON"),   # the vocabulary of materials
    ("proposals.js", "proposals_element.py", "PROPOSALS_JS"),    # <hoard-proposal> and the marks of proposed changes
    ("proposal-tools.json", "proposals_element.py", "PROPOSAL_TOOLS_JSON"),   # the common proposal_* tools
    ("embed-tools.json", "embed_tools.py", "EMBED_TOOLS_JSON"),   # the common embed_* tools
)
#: Node commons that are plain copies of files of the Python package: ``js/hoard-commons/<name>`` <- ``hoard_link/<path>``.
COPIED_JS = {
    "gestures.js": "ui/gestures.js",
    "place.js": "ui/place.js",                                   # where each thing was left
    "modelq.js": "ui/modelq.js",                                 # who waits for the model, and how long
    "offline.js": "ui/offline.js",                               # window.hoardOffline and the service worker of an app
    "compare.js": "ui/compare.js",                               # what changed between two versions, as data
    "compare-view.js": "ui/compare-view.js",                     # <hoard-compare>, and below what it loads for solids
    "compare-mesh.js": "ui/compare-mesh.js",
    "compare-solid.js": "ui/compare-solid.js",
    "compare-slides.js": "ui/compare-slides.js",                 # decks and albums
    "compare-sound.js": "ui/compare-sound.js",
    "compare-wave.js": "ui/compare-wave.js",
    "compare-pages.js": "ui/compare-pages.js",                   # documents, with their pages
    "compare-film.js": "ui/compare-film.js",                     # videos, shot by shot
    "world.js": "ui/world.js",                                   # <hoard-made-from> and hoardWorld.pick
    "fast.js": "ui/fast.js",
    "motion.js": "ui/motion.js",                                 # how things move; gestures.js loads it
    "faults.js": "ui/faults.js",                                 # «this is wrong»
    "faults-watch.js": "ui/faults-watch.js",
    "player.js": "ui/player.js",                                 # <hoard-player>: long listening
    "embed.js": "ui/embed.js",
    "voice.js": "ui/voice.js",                                   # hold and talk
    "voice-mic.js": "ui/voice-mic.js",                           # its part in the audio thread
    "hoard-theme.css": "ui/hoard-theme.css",
    "fonts/radio-canada.woff2": "ui/fonts/radio-canada.woff2",
    "fonts/literata.woff2": "ui/fonts/literata.woff2",
    "fonts/literata-italic.woff2": "ui/fonts/literata-italic.woff2",
    "fonts/OFL.txt": "ui/fonts/OFL.txt",
}
#: Everything the gestures, the theme and the fonts need, on both sides.
GESTURES = ("fam_gestures.py", "modelq.py", "fam-modelq.js", "fam-gestures.js", "fam_faults.py", "fam-faults.js", "service.py", "fast.py", "shrink.js", "copilot.py", "copilot_launcher.py", "express.js", "copilot.js",
            "copilot-launcher.js", *COPIED_JS, *COPIED_JS.values())
#: The checker of prose and the voices, on both sides (the data is written by build_prose_data.py).
PROSE = ("fam_prose.py", "fam_voice.py", "text.py", "_data/prose.json", "_data/prose-words.json", "prose.js", "prose-data.js", "prose-voice.js", "prose-words.js")
#: Only the checker: what an app with proposals needs to look over what an agent writes.
PROSE_CHECK = ("fam_prose.py", "text.py", "_data/prose.json", "prose.js", "prose-data.js")
#: Files that only work with others beside them: ``--files`` with the key refreshes the rest too (``fam-related.js``,
#: the Node twin of ``fam_related.py``, serves ``related.js`` and asks ``fam-services.js``; a Python source of a
#: generated file brings that file along).
JS_COMPANIONS = {
    "fam-related.js": ("related.js", "fam-services.js", "fam-known.js", "known.js"),
    "related.js": ("fam-related.js", "fam-known.js", "known.js"),
    "related_element.py": ("related.js", "fam-related.js", "fam_known.py", "known_element.py", "fam-known.js", "known.js"),
    "fam_related.py": ("fam-related.js", "related.js", "fam_open.py", "fam_known.py", "known_element.py", "fam-known.js", "known.js"),
    "fam-known.js": ("known.js",),
    "known.js": ("fam-known.js",),
    "known_element.py": ("known.js", "fam-known.js", "fam_known.py"),
    "fam_known.py": ("known_element.py", "fam-known.js", "known.js"),
    "fam-open.js": ("uri-links.js", "fam-services.js"),
    "uri-links.js": ("fam-open.js",),
    "uri_links_element.py": ("uri-links.js", "fam-open.js"),
    "fam_open.py": ("fam-open.js", "uri-links.js", "uri_links_element.py"),
    "fam-proposals.js": ("proposals.js", "proposal-tools.json", "fam-taste.js", "fam-undo.js", *PROSE_CHECK),
    "fam-undo.js": ("fam-proposals.js", "proposals.js", "proposal-tools.json", "fam-taste.js"),
    "express.js": ("fam-undo.js", "fam-proposals.js", "proposals.js", "proposal-tools.json", "fam-taste.js"),
    "proposals.js": ("fam-proposals.js", "proposal-tools.json", "fam-taste.js", "fam-undo.js"),
    "proposals_element.py": ("fam_proposals.py", "fam_taste.py", "fam_undo.py", "proposals.js", "proposal-tools.json", "fam-proposals.js", "fam-taste.js", "fam-undo.js", *PROSE_CHECK),
    "fam_proposals.py": ("proposals_element.py", "fam_taste.py", "fam_undo.py", "proposals.js", "proposal-tools.json", "fam-proposals.js", "fam-taste.js", "fam-undo.js", *PROSE_CHECK),
    "copilot_launcher.py": ("copilot-launcher.js",),
    "fam_world.py": ("world.js", "ui/world.js"),
    "fam_gestures.py": GESTURES,
    "fam-gestures.js": GESTURES,
    "gestures.js": GESTURES,
    "ui/gestures.js": GESTURES,
    "place.js": GESTURES,
    "ui/place.js": GESTURES,
    "modelq.js": GESTURES,
    "ui/modelq.js": GESTURES,
    "modelq.py": GESTURES,
    **{name: GESTURES for name in ("fam_faults.py", "fam-faults.js", "faults.js", "faults-watch.js", "ui/faults.js", "ui/faults-watch.js")},
    "ui/hoard-theme.css": ("hoard-theme.css",),
    "hoard-theme.css": ("ui/hoard-theme.css",),
    "fam_offline.py": ("fam-offline.js", "offline.js", "ui/offline.js", "fam_gestures.py", "service.py"),
    "fam-offline.js": ("offline.js",),
    "offline.js": ("fam-offline.js", "ui/offline.js", "fam_offline.py"),
    "ui/offline.js": ("offline.js", "fam-offline.js", "fam_offline.py"),
    "ui/compare.js": GESTURES,
    "ui/compare-view.js": GESTURES,
    "ui/voice.js": GESTURES,
    "ui/voice-mic.js": GESTURES,
    "voice.js": GESTURES,
    "voice-mic.js": GESTURES,
    "compare.js": GESTURES,
    "compare-view.js": GESTURES,
    "fam_compare.py": GESTURES,
    "fam_inlays.py": ("ui/embed.js", "embed.js", "fam-inlays.js", "embed-tools.json", "fam_materials.py", "atomic.py", *GESTURES),
    "fam-inlays.js": ("embed.js", "embed-tools.json", *GESTURES),
    "ui/embed.js": ("embed.js",),
    "embed.js": ("ui/embed.js",),
    "fam_materials.py": ("materials.js", "family-materials.json"),
    "dates.py": ("tz.py", "_data/zones.json"),
    "tz.py": ("_data/zones.json",),
    "materials.js": ("family-materials.json",),
    "family-materials.json": ("materials.js",),
    "fam_milestones.py": ("fam_materials.py", "milestones.js", "materials.js", "family-materials.json"),
    "milestones.js": ("materials.js", "family-materials.json"),
    "fam_prose.py": PROSE,
    "fam_voice.py": PROSE,
    "prose.js": PROSE,
    "prose-data.js": PROSE,
    "prose-voice.js": PROSE,
}


def with_companions(selected: set[str] | None) -> set[str] | None:
    """``selected`` plus the companions of the Node commons it names (``None`` stays ``None``: everything)."""
    if selected is None:
        return None
    out = set(selected)
    for name in selected:
        out.update(JS_COMPANIONS.get(name, ()))
    return out


def regenerate_js(selected: set[str] | None, dry: bool) -> int:
    """Write every stale :data:`GENERATED_JS` file from its Python source (only report it when ``dry``); returns how
    many were stale. A source module that is not there (a partial checkout) is skipped."""
    stale = 0
    for name, filename, attribute in GENERATED_JS:
        if selected is not None and name not in selected:
            continue
        if not (SRC_PY / filename).is_file():
            continue
        dst = SRC_JS_COMMONS / name
        text = _module_text(filename, attribute).encode("utf-8")
        if dst.is_file() and dst.read_bytes() == text:
            continue
        stale += 1
        if dry:
            print(f"Node {name} needs regeneration [dry run]")
        else:
            dst.write_bytes(text)
    for name, source in COPIED_JS.items():
        src, dst = SRC_PY / source, SRC_JS_COMMONS / name
        if (selected is not None and name not in selected) or not src.is_file():
            continue
        if dst.is_file() and dst.read_bytes() == src.read_bytes():
            continue
        stale += 1
        if dry:
            print(f"Node {name} needs regeneration [dry run]")
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
    return stale


def _load_drift():
    """The comparison logic lives in hoard_link/hub/drift.py, shared with the hub's Repos facet (which only
    reports what this script fixes). Loaded by path: it is standard library only and the package import
    would need httpx."""
    loader = _ReadOnlySourceLoader("hoard_link_drift", str(SRC_PY / "hub" / "drift.py"))
    spec = importlib.util.spec_from_file_location(loader.name, loader.path, loader=loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


drift = _load_drift()


def find_vendored(app: Path, max_depth: int = drift.VENDOR_MAX_DEPTH) -> list[Path]:
    return drift.find_vendored(app, SRC_PY, max_depth)


def package_dir(app: Path) -> Path | None:
    # Some services use a namespace package named src and a root app.py.
    src = app / "src"
    if (app / "app.py").is_file() and not drift.is_directory_link(src) and src.is_dir():
        return src
    for cand in sorted(app.iterdir()):
        if (not drift.skip_vendored_dir(cand.name) and not drift.is_directory_link(cand)
                and cand.is_dir() and any((cand / name).is_file() for name in ("__main__.py", "main.py", "api.py"))):
            return cand
    return None


KEEP_IN_DST = drift.KEEP_IN_DST
#: The hub runs from this repository only; apps never need its subpackage.
SKIP_IN_SRC = drift.SKIP_IN_SRC


def _version() -> str:
    import re
    m = re.search(r'__version__\s*=\s*"([^"]+)"', (SRC_PY / "__init__.py").read_text(encoding="utf-8"))
    return m.group(1) if m else "?"


def copy_tree(src: Path, dst: Path, dry: bool, files: set[str] | None = None) -> tuple[int, int]:
    """Copy canonical paths over dst; selected files keep unrelated code and stamps."""
    if drift.is_directory_link(src) or drift.is_directory_link(dst):
        return 0, 0
    changed, removed = drift.plan_tree(src, dst)
    if files is not None:
        changed = [rel for rel in changed if rel in files]
        removed = [rel for rel in removed if rel in files]
    if not dry:
        for rel in changed:
            d = dst / rel
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / rel, d)
        for rel in removed:  # files that no longer exist upstream (a vendored hub/ subpackage goes too)
            (dst / rel).unlink()
        # empty folders left behind
        if files is None:
            for root in reversed([root for root, _dirs, _names in drift.walk_directories(dst) if root != dst]):
                try:
                    if not any(root.iterdir()):
                        root.rmdir()
                except OSError:
                    pass
    if not dry and files is None:
        note = dst / "VENDORED.txt"
        text = (f"Vendored from HoardLink (https://github.com/Luissalet/HoardLink), version {_version()}\n\n"
                "Byte-identical copy of the upstream hoard_link/ package (every .py file except the\n"
                "hub/ subpackage, which only the hub itself runs) plus its LICENSE. Do not edit these\n"
                "files; run scripts/sync_vendored.py in the HoardLink repository to update every copy.\n")
        if not note.is_file() or note.read_text(encoding="utf-8") != text:
            note.write_text(text, encoding="utf-8")
        lic = REPO / "LICENSE"
        if lic.is_file() and not (dst / "LICENSE").is_file():
            shutil.copy2(lic, dst / "LICENSE")
    return len(changed), len(removed)


def _sync_js_commons(folder: Path, dry: bool, files: set[str] | None = None) -> int:
    """Copy ``js/hoard-commons/`` over ``<app>/server/hoard-commons/`` (Node apps only); returns the changes."""
    if not SRC_JS_COMMONS.is_dir():
        return 0
    if not dry and not (folder / "server" / "hoard-link.js").is_file():
        return 0
    dst = folder / "server" / "hoard-commons"
    changed, removed = drift.plan_tree(SRC_JS_COMMONS, dst)
    if files is not None:
        changed = [rel for rel in changed if rel in files]
        removed = [rel for rel in removed if rel in files]
    if not dry:
        for rel in changed:
            d = dst / rel
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SRC_JS_COMMONS / rel, d)
        for rel in removed:
            (dst / rel).unlink()
    n = len(changed) + len(removed)
    print(f"  {folder.name}: server/hoard-commons  {len(changed)} file(s) updated, {len(removed)} removed"
          + (" [dry run]" if dry else ""))
    return n


def _load_script(name: str):
    loader = _ReadOnlySourceLoader("_script_" + name, str(REPO / "scripts" / f"{name}.py"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_file_location(loader.name, loader.path, loader=loader))
    loader.exec_module(module)
    return module


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--roots", nargs="*", default=[str(REPO.parent)])
    ap.add_argument("--apps", nargs="*", help="only these app ids (folder names or manifest ids)")
    ap.add_argument("--install", nargs="*", help="vendor the package into these apps where missing")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--check", action="store_true", help="read-only verification; exit 1 when copies differ")
    ap.add_argument("--book", action="store_true", help="bring the book templates and fonts (hoard_link/book/) to --apps too")
    ap.add_argument("--files", nargs="+", help="refresh only these canonical relative paths in existing copies")
    args = ap.parse_args()
    args.dry_run = args.dry_run or args.check
    selected = with_companions({value.replace('\\', '/') for value in args.files} if args.files else None)
    # Every app asks for Python 3.11: a file it cannot read would stop them all from starting.
    handed_out = [path for path in SRC_PY.rglob("*.py") if path.relative_to(SRC_PY).parts[0] not in drift.SKIP_IN_SRC
                  and (selected is None or path.relative_to(SRC_PY).as_posix() in selected)]
    unreadable = _load_script("py311").check(handed_out)
    if unreadable:
        print("Python 3.11 cannot read:\n  " + "\n  ".join(unreadable), file=sys.stderr)
        return 2
    # The Python contract is canonical. Mirror it before copying Node commons;
    # dry runs report drift but never write the source or destination.
    contract_src = SRC_PY / "_data" / "family-services.json"
    contract_dst = SRC_JS_COMMONS / "family-services.json"
    contract_stale = (selected is None or 'family-services.json' in selected) and (not contract_dst.is_file() or contract_src.read_bytes() != contract_dst.read_bytes())
    if contract_stale:
        if not args.dry_run:
            shutil.copy2(contract_src, contract_dst)
        else:
            print("Node family-services.json needs regeneration [dry run]")
    generated_stale = regenerate_js(selected, args.dry_run)
    wanted = {a.lower() for a in (args.apps or [])}
    install = {a.lower() for a in (args.install or [])}
    total = int(contract_stale) + generated_stale
    for root in args.roots:
        for folder in sorted(Path(root).iterdir()):
            if drift.is_directory_link(folder) or not folder.is_dir() or folder.resolve() == REPO.resolve():
                continue
            if folder.name.startswith(("_", ".")):  # _archivo, _tmp, .cache: archived or scratch, never an app
                continue
            manifest = folder / "faustus-plugin.json"
            if not manifest.is_file() and folder.name.lower() in {"tmp", "temp", "scratch", "discontinued"}:
                continue  # a temporary checkout is never an installed app
            app_id = folder.name.lower()
            if manifest.is_file():
                try:
                    import json
                    app_id = str(json.loads(manifest.read_text(encoding="utf-8-sig")).get("id") or app_id).lower()
                except Exception:  # noqa: BLE001
                    pass
            keys = {app_id, folder.name.lower(), folder.name.lower().replace("'s hoard", "").replace(" hoard", "").strip()}
            if wanted and not (keys & wanted):
                continue
            targets = find_vendored(folder)
            server = folder / "server"
            js = None if drift.is_directory_link(server) else server / "hoard-link.js"
            if not targets and keys & install:
                pkg = package_dir(folder)
                if pkg is None:
                    print(f"  {folder.name}: no package folder found to vendor into")
                    continue
                targets = [pkg / "hoard_link"]
                print(f"  {folder.name}: installing at {targets[0].relative_to(folder)}")
            elif not targets and js is not None and not js.is_file() and server.is_dir() and keys & install:
                if not args.dry_run:
                    shutil.copy2(SRC_JS, js)
                print(f"  {folder.name}: installed server/hoard-link.js")
                total += 1 + _sync_js_commons(folder, args.dry_run)
                continue
            for t in targets:
                if args.book and wanted and not args.dry_run and t.is_dir():
                    (t / "book").mkdir(exist_ok=True)      # an empty folder is enough: the copy below fills it
                ch, rm = copy_tree(SRC_PY, t, args.dry_run, selected if t.is_dir() else None)
                total += ch + rm
                print(f"  {folder.name}: {t.relative_to(folder)}  {ch} file(s) updated, {rm} removed" + (" [dry run]" if args.dry_run else ""))
            if js is not None and js.is_file():
                if selected is not None and 'hoard-link.js' not in selected:
                    pass
                elif filecmp.cmp(SRC_JS, js, shallow=False):
                    print(f"  {folder.name}: server/hoard-link.js up to date")
                else:
                    if not args.dry_run:
                        shutil.copy2(SRC_JS, js)
                    total += 1
                    print(f"  {folder.name}: server/hoard-link.js updated" + (" [dry run]" if args.dry_run else ""))
                total += _sync_js_commons(folder, args.dry_run, selected)
    print(f"{total} change(s)" + (" (dry run)" if args.dry_run else ""))
    return int(args.check and total > 0)


if __name__ == "__main__":
    sys.exit(main())
