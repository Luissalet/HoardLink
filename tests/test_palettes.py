"""scripts/hoard_palettes.py: the shared theme file is exactly what the sources generate, keeps the names of the earlier
theme, and gives every app its own tone."""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
THEME = ROOT / "hoard_link" / "ui" / "hoard-theme.css"
#: What the apps written for the earlier theme read.
EARLIER = ("deep sunken surface elevated hover border border-hover text text-muted text-dim accent accent-strong accent-dim accent-ink "
           "accent-rgb accent-soft accent-line font-serif font-sans font-mono radius-sm radius radius-lg sidebar-w header-h success "
           "warning danger info shadow focus").split()


def _palettes():
    spec = importlib.util.spec_from_file_location("hoard_palettes", ROOT / "scripts" / "hoard_palettes.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_theme_css_is_generated_from_its_sources():
    assert THEME.read_text(encoding="utf-8") == _palettes().css()


def test_every_variable_used_exists_and_the_earlier_names_stay():
    css = THEME.read_text(encoding="utf-8")
    defined = set(re.findall(r"(--hoard-[a-z0-9-]+)\s*:", css))
    assert set(re.findall(r"var\((--hoard-[a-z0-9-]+)\)", css)) <= defined
    assert {f"--hoard-{name}" for name in EARLIER} <= defined


def test_the_theme_asks_nothing_of_the_internet():
    css = THEME.read_text(encoding="utf-8")
    assert not re.findall(r"url\(\"?https?:", css) and "@import" not in css
    fonts = re.findall(r'url\("/api/family/fonts/([^"]+)"\)', css)
    assert len(fonts) == 3 and all((THEME.parent / "fonts" / name).is_file() for name in fonts)


def test_every_app_has_its_own_tone_and_only_a_tone():
    mod = _palettes()
    css = THEME.read_text(encoding="utf-8")
    for app, tone in mod.TONES.items():
        assert f'html[data-hoard-app="{app}"]{{--hoard-tono:{tone}}}' in css
        assert f"--hoard-tono-{app}:{tone};" in css      # for a page that names several apps
    assert set(mod.SAME.values()) <= set(mod.TONES) and not set(mod.SAME) & set(mod.TONES)
    shared = {hue for hue in mod.HUES.values() if list(mod.HUES.values()).count(hue) > 1}
    assert shared <= {mod.HUES["boltagon"]}              # boltagon is the same app as cyrano
