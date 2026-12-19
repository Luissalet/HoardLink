"""Build the pilot controller and its passive Hub resources outside the checkout."""

from __future__ import annotations

import argparse
from pathlib import Path

from PyInstaller.__main__ import run


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--output", type=Path, required=True)
    output = cli.parse_args().output.resolve()
    source = Path(__file__).resolve().parent
    checkout = source.parents[1]
    if output.is_relative_to(checkout) or "_qa" not in output.parts:
        cli.error("the pilot build must stay under a QA directory outside the checkout")
    output.mkdir(parents=True, exist_ok=True)
    run([
        "--onedir", "--console", "--name", "HoardAgoraPilotCtl", "--paths", str(checkout),
        "--add-data", f"{checkout / 'hoard_link' / '_data'}:hoard_link/_data",
        "--add-data", f"{checkout / 'hoard_link' / 'hub' / 'ui'}:hoard_link/hub/ui",
        "--hidden-import", "hoard_link.hub.agora",
        "--distpath", str(output / "dist"), "--workpath", str(output / "build"),
        "--specpath", str(output), str(source / "HoardAgoraPilotCtl.py"),
    ])


if __name__ == "__main__":
    main()
