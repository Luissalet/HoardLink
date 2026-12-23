"""scripts/hoard_palettes.py: the shared theme file is exactly what the table generates, and every app has its own accent."""
from __future__ import annotations

import importlib.util
import io
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
THEME = ROOT / "hoard_link" / "ui" / "hoard-theme.css"
#: What the apps read from the theme.
NAMES = ("deep sunken surface elevated hover border border-hover text text-muted text-dim accent accent-strong accent-dim accent-ink "
         "accent-rgb accent-soft accent-line font-serif font-sans font-mono radius-sm radius radius-lg sidebar-w header-h success "
         "warning danger info shadow focus").split()


def _palettes():
    spec = importlib.util.spec_from_file_location("hoard_palettes", ROOT / "scripts" / "hoard_palettes.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_theme_css_is_generated_from_the_table():
    mod = _palettes()
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    assert (ROOT / "hoard_link" / "ui" / "hoard-theme.css").read_text(encoding="utf-8") == buf.getvalue()


def test_cookhoard_has_its_own_tomato_palette():
    mod = _palettes()
    css = (ROOT / "hoard_link" / "ui" / "hoard-theme.css").read_text(encoding="utf-8")
    accent, _tint, _sat = mod.PALETTES["cookhoard"]
    assert 'html[data-hoard-app="cookhoard"]' in css and f"--hoard-accent: {accent};" in css
    assert 5 <= mod.hue_of(accent) <= 20                       # a warm red-orange, tomato / paprika
    others = {k: v[0] for k, v in mod.PALETTES.items() if k != "cookhoard"}
    assert accent not in others.values()
    for name, other in others.items():                          # distinct from every other app's accent
        assert abs(mod.hue_of(accent) - mod.hue_of(other)) >= 4 or abs(mod.lum(accent) - mod.lum(other)) >= 0.02, name
    pal = mod.palette(accent, None, 0.16)
    assert mod.contrast(accent, pal["deep"]) >= 4.5            # readable as text on the app's background
    assert mod.contrast(accent, pal["accent-ink"]) >= 4.5      # and carries its own ink on a primary button


def test_every_accent_is_unique():
    mod = _palettes()
    accents = [v[0] for v in mod.PALETTES.values()]
    assert len(accents) == len(set(accents))


def test_every_variable_used_exists_and_the_names_the_apps_read_stay():
    css = THEME.read_text(encoding="utf-8")
    defined = set(re.findall(r"(--hoard-[a-z0-9-]+)\s*:", css))
    assert set(re.findall(r"var\((--hoard-[a-z0-9-]+)\)", css)) <= defined
    assert {f"--hoard-{name}" for name in NAMES} <= defined


def test_the_theme_asks_nothing_of_the_internet():
    css = THEME.read_text(encoding="utf-8")
    assert not re.findall(r"url\(\s*[\"']?(?:https?:)?//", css) and "@import" not in css
    for name in re.findall(r"url\(\s*[\"']?([^\"')]+)", css):                 # what it loads is served by the app itself
        assert name.startswith("data:") or (THEME.parent / "fonts" / name.rsplit("/", 1)[-1]).is_file(), name


def test_every_app_has_its_own_block_with_its_accent():
    mod = _palettes()
    css = THEME.read_text(encoding="utf-8")
    blocks = dict(re.findall(r'html\[data-hoard-app="([^"]+)"\]\s*\{([^}]*)\}', css))
    assert set(mod.PALETTES) <= set(blocks)
    for app, (accent, _hue, _tint) in mod.PALETTES.items():
        assert re.search(rf"--hoard-accent:\s*{accent};", blocks[app]), app
