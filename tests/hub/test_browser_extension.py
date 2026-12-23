"""The browser extension's side of the Hub: what is known of a page, highlights kept with Links, pictures signed."""
from __future__ import annotations

import base64
import io
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from hoard_link.hub import browser_extension as ext      # noqa: E402
from hoard_link.hub.materials import address_key, site_keys, web_pages      # noqa: E402

import sync_extension      # noqa: E402


def test_the_copies_in_the_extension_are_the_shared_files():
    assert [str(p) for p in sync_extension.behind()] == [], "run scripts/sync_extension.py"


def test_its_pages_wear_the_colours_of_the_hub():
    look = (ext.FOLDER / "ui" / "look.css").read_text(encoding="utf-8")
    hub = (ext.FOLDER.parent / "ui" / "design-system.css").read_text(encoding="utf-8")
    block = lambda css, start: dict(re.findall(r"(--[a-z0-9-]+):\s*([^;]+);", css.split(start, 1)[1].split("\n}", 1)[0]))      # noqa: E731
    ours, theirs = block(look, 'html[data-theme="light"] {'), block(hub, 'html[data-hub-theme="light"] {')
    assert len(ours) > 18 and ours == {name: theirs[name] for name in ours}
    theme = (ext.FOLDER / "common" / "theme.css").read_text(encoding="utf-8")
    known = set(re.findall(r"(--[a-z0-9-]+)\s*:", theme + look))
    for page in ("panel", "options", "palette"):
        html = (ext.FOLDER / "ui" / f"{page}.html").read_text(encoding="utf-8")
        assert 'data-hoard-app="hub"' in html and html.index("common/theme.css") < html.index("look.css") < html.index(f"{page}.css")
        css = (ext.FOLDER / "ui" / f"{page}.css").read_text(encoding="utf-8")
        assert set(re.findall(r"var\((--[a-z0-9-]+)\)", css + look)) <= known | {"--c"}
        assert not re.search(r"#[0-9a-f]{3,8}\b", css, re.I), "a colour of its own"


def test_the_pages_outside_the_hub_have_its_colours_and_its_letter():
    """A shortcut on the phone, Blender, the map on a screen, the stand-in and the yearbook: with the shared sheet and no colour of another look."""
    ui = ext.FOLDER.parent / "ui"
    for page in ("shortcut_page", "blender", "map", "travel_away"):
        html = (ui / f"{page}.html").read_text(encoding="utf-8")
        assert 0 < html.index("/ui/hoard-theme.css") < html.index("/ui/look.css"), page
    known = set(re.findall(r"(--[a-z0-9-]+)\s*:", "".join(p.read_text(encoding="utf-8") for p in (ui.parent.parent / "ui" / "hoard-theme.css", ui / "look.css"))))
    for name in ("blender.css", "map.css", "shortcut_page.html"):
        text = (ui / name).read_text(encoding="utf-8")
        assert set(re.findall(r"var\((--hoard-[a-z0-9-]+)\)", text)) <= known | set(re.findall(r"(--[a-z0-9-]+)\s*:", text)), name
    old = re.compile(r"#(?:212120|191918|2a2a29|3a3a39|ecebe8|ecb84f|f0c672)\b|Radio Canada|Literata", re.I)
    for path in (*(ui / n for n in ("map.css", "map_time.js", "screens.css", "yearbook.css", "yearbook_book.css", "shortcut_page.html", "travel_away.html")), *(ui / "ambient").iterdir(),
                 *(ui.parent / n for n in ("travel_front.py", "travel_screen.html", "table_chart.py", "yearbook_print.py", "shortcuts.py"))):
        assert not old.search(path.read_text(encoding="utf-8")), path.name


def test_the_id_is_the_one_of_the_key_in_the_manifest():
    import hashlib
    manifest = json.loads((ext.FOLDER / "manifest.json").read_text(encoding="utf-8"))
    digest = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
    assert "".join(chr(ord("a") + int(c, 16)) for c in digest) == ext.EXTENSION_ID
    assert manifest["incognito"] == "not_allowed"
    assert manifest["host_permissions"] == ["http://127.0.0.1/*", "http://localhost/*"]


@pytest.mark.parametrize("a,b", [
    ("https://www.example.com/a/?utm_source=x&b=2&a=1#top", "http://example.com/a?a=1&b=2"),
    ("https://es.m.wikipedia.org/wiki/Caf%C3%A9", "https://es.wikipedia.org/wiki/Caf%C3%A9"),
    ("https://m.youtube.com/watch?v=abc123def45", "https://www.youtube.com/watch?v=abc123def45"),
])
def test_the_same_page_written_in_two_ways(a, b):
    assert address_key(a) == address_key(b) != ""


def test_a_person_with_a_site_is_known_on_every_page_of_it():
    assert ("site:marta.example", "about") in web_pages("https://marta.example/", "contact")
    assert site_keys("https://www.marta.example/blog/1") == ["site:marta.example"]
    assert web_pages({"url": "https://github.com/marta", "how": "about"}) == [("github.com/marta", "about")]


@pytest.mark.parametrize("form", ["JPEG", "PNG", "WEBP"])
def test_a_picture_carries_who_made_it(form):
    from PIL import Image
    raw = io.BytesIO()
    Image.effect_noise((64, 48), 60).convert("RGB").save(raw, form, **({"lossless": True} if form == "WEBP" else {}))
    body, kind, ending = ext.sign_picture(raw.getvalue(), {"title": "La plaza", "author": "Inés Prado", "license": "CC BY 4.0", "page": "https://example.com/plaza", "caption": "La plaza al alba"})
    with Image.open(io.BytesIO(body)) as signed, Image.open(io.BytesIO(raw.getvalue())) as before:
        assert signed.getexif()[0x013B].encode("latin-1").decode("utf-8") == "Inés Prado"
        assert signed.getexif()[0x8298] == "CC BY 4.0"
        assert "https://example.com/plaza" in signed.getexif()[0x010E]
        assert signed.convert("RGB").tobytes() == before.convert("RGB").tobytes()
    assert b"photoshop:Credit" in body and "Inés Prado".encode() in body
    assert ending == {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[form] and kind.startswith("image/")


def test_what_is_not_a_picture_is_refused():
    assert ext.sign_picture(b"<html>no</html>", {})[1] == ""


def test_the_address_opens_at_the_words():
    assert ext.exact_address("https://example.com/a#x", "una frase corta") == "https://example.com/a#:~:text=una%20frase%20corta"
    assert ext.exact_address("https://example.com/a", " ".join(f"p{i}" for i in range(30))).endswith("p5,p24%20p25%20p26%20p27%20p28%20p29")
