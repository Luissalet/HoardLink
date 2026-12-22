"""Bring into the browser extension (``hoard_link/hub/extension``) the files it shares with others.

* ``common/``: the gestures with what they load, the look and its fonts, from ``hoard_link/ui`` of this repository;
* ``agent/``: how Faustus uses the tabs, from ``browser-extension`` of Faustus (``--faustus``, a folder).

``--check`` changes nothing and says what is behind (exit 1). Without ``--faustus`` only ``common`` is looked at. The
copies are committed and never edited by hand: the extension is loaded from its folder as it is.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "hoard_link" / "hub" / "extension"
UI = ROOT / "hoard_link" / "ui"
AGENT = ("controller.js", "journeys.js", "capture.js", "relay.js")
SHARED = ("gestures.js", "motion.js", "compare.js", "compare-view.js", "compare-mesh.js", "compare-solid.js")
FONTS = ("radio-canada.woff2", "literata.woff2", "literata-italic.woff2", "OFL.txt")


def wanted(faustus: Path | None = None) -> dict[Path, bytes]:
    """Each file of the extension that comes from elsewhere, with what it must hold."""
    lf = lambda path: path.read_bytes().replace(b"\r\n", b"\n")      # noqa: E731
    out = {**{HERE / "common" / name: lf(UI / name) for name in SHARED},
           HERE / "common" / "theme.css": lf(UI / "hoard-theme.css").replace(b"/api/family/fonts/", b"/common/fonts/")}
    out.update({HERE / "common" / "fonts" / name: (UI / "fonts" / name).read_bytes() for name in FONTS if (UI / "fonts" / name).is_file()})
    if faustus:
        out.update({HERE / "agent" / name: lf(faustus / "browser-extension" / name) for name in AGENT})
    return out


def behind(faustus: Path | None = None) -> list[Path]:
    return [path for path, body in wanted(faustus).items() if not path.is_file() or (path.read_bytes().replace(b"\r\n", b"\n") if path.suffix in (".js", ".css") else path.read_bytes()) != body]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--faustus", type=Path)
    args = parser.parse_args()
    late = behind(args.faustus)
    if args.check:
        print("\n".join(str(p.relative_to(ROOT)) for p in late) or "ok")
        return 1 if late else 0
    body = wanted(args.faustus)
    for path in late:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body[path])
        print("copied", path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
