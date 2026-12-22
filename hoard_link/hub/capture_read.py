"""Reading what arrives at the capture door: its words, its title and the few facts that tell one thing from another.

:class:`Reader` gets the slow or remote parts as functions, so the same code runs in the Hub and in a test:

* ``ocr(path) -> {ok, text}``: the words of a picture (the family's engine, Kafka's ``ocr_image``);
* ``extract(path) -> {ok, text}``: the words of a scanned PDF;
* ``hear(path) -> {ok, text, seconds}``: what a recording says;
* ``fetch(url) -> str``: the HTML of a page.

Any of them may be missing or fail: the reading says so in ``missing`` and goes on with what it has.
"""

from __future__ import annotations

import html as _html
import io
import re
import struct
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import unquote, urlsplit

from .. import fam_materials as fm
from .. import ics
from ..text import fold
from ..web import meta

MAX_TEXT = 60_000
_HEIC = (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1")
_URL = re.compile(r"https?://[^\s<>\"'»)]+", re.I)
_SHOT_NAME = re.compile(r"(?i)screen ?-?_?shot|captura|pantallazo|snip|^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d")
#: Sides of common screens (the long one, in pixels), to know a screenshot without a name.
_SCREENS = {1280, 1366, 1440, 1536, 1600, 1680, 1920, 2048, 2160, 2280, 2340, 2388, 2400, 2408, 2532, 2556, 2560, 2622, 2688, 2732, 2778, 2796, 2868, 2880, 2960, 3024, 3088, 3120, 3440, 3840, 5120}


@dataclass
class Reading:
    form: str                                    # text, url, image, document, audio, video, file
    type: str = ""                               # its material: document/pdf, image/jpeg, link/url…
    text: str = ""
    title: str = ""
    name: str = ""
    path: str = ""
    url: str = ""
    note: str = ""                               # what the person wrote beside an address
    page: dict[str, Any] = field(default_factory=dict)
    facts: dict[str, Any] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)      # ocr, hear, web, extract: could not be used

    def as_dict(self) -> dict[str, Any]:
        return {"form": self.form, "type": self.type, "text": self.text[:MAX_TEXT], "title": self.title, "name": self.name, "url": self.url, "note": self.note,
                "page": self.page, "facts": self.facts, "missing": self.missing}


def readable_name(name: str) -> str:
    """A file's name as a title; empty when a camera or a phone made it up."""
    stem = re.sub(r"\.\w{1,5}$", "", name)
    if re.fullmatch(r"(?i)(img|dsc|pxl|mvimg|dscn|scan|image|imagen|photo|foto|documento?|file|whatsapp image|audio|voice|nota de voz|grabaci[oó]n|screenshot|captura de pantalla|captura)?[\s_()\-.\d]*(at [\d.\s]+)?", stem) or _SHOT_NAME.search(stem):
        return ""
    clean = re.sub(r"[_\s]+", " ", stem).strip()
    if " " not in clean and clean.count("-") >= 2:                       # el-ultimo-farero
        clean = clean.replace("-", " ")
    return clean[:1].upper() + clean[1:]


def single_url(text: str) -> tuple[str, str]:
    """``(address, the rest)`` when a text is one address, alone or with a short comment."""
    found = _URL.findall(text)
    if len(set(found)) != 1:
        return "", ""
    rest = " ".join(text.replace(found[0], " ").split()).strip(" :-–—")
    return (found[0].rstrip(".,;"), rest) if len(rest.split()) <= 25 else ("", "")


def as_jpeg(path: str, folder: Path, name: str) -> Optional[Path]:
    """The photo of a phone that keeps them as HEIC, as a JPEG in ``folder`` with its date and its place: hardly anything else
    draws or reads the other. None when it is not one, or this computer cannot open it (``pillow-heif`` is optional)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(12)
        if head[4:8] != b"ftyp" or head[8:12] not in _HEIC:
            return None
        import pillow_heif
        from PIL import Image
        pillow_heif.register_heif_opener()
        out = folder / f"{Path(name).stem or 'foto'}.jpg"
        with Image.open(path) as img:
            keep = {k: img.info[k] for k in ("exif", "icc_profile") if img.info.get(k)}
            folder.mkdir(parents=True, exist_ok=True)
            img.convert("RGB").save(out, "JPEG", quality=92, **keep)
        return out
    except ImportError:
        return None
    except Exception:  # noqa: BLE001 - a broken photo is read as it came
        return None


def page_mark(text: str) -> tuple[int, int]:
    """``(2, 3)`` for a paper that says «Página 2 de 3»; ``(0, 0)`` when it does not."""
    found = re.search(r"\bpag(?:ina|e|\.)?\s*(\d{1,2})\s*(?:de|of|/)\s*(\d{1,2})\b", fold(text))
    n, total = (int(found[1]), int(found[2])) if found else (0, 0)
    return (n, total) if 1 <= n <= total and total > 1 else (0, 0)


def one_pdf(paths: list[str]) -> bytes:
    """The photos of the pages of one paper as a PDF, upright and at the size of a scan."""
    from PIL import Image, ImageOps
    pages = []
    for path in paths:
        with Image.open(path) as img:
            page = ImageOps.exif_transpose(img).convert("RGB")
            page.thumbnail((2480, 2480))
            pages.append(page)
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=max(72, round(max(pages[0].size) / 11.7)), quality=88)
    return out.getvalue()


def image_facts(path: str, name: str) -> dict[str, Any]:
    """Size, camera, place and whether it is a screenshot, a landscape or a flat drawing."""
    out: dict[str, Any] = {}
    try:
        from PIL import Image, ImageStat
        with Image.open(path) as img:
            w, h = img.size
            out.update(width=w, height=h, size=f"{w}x{h}")
            exif = img.getexif()
            if exif.get(0x0110) or exif.get(0x010F):
                out["camera"] = str(exif.get(0x0110) or exif.get(0x010F)).strip("\x00 ")
            if exif.get(0x0132):
                out["taken"] = str(exif.get(0x0132))[:19].replace(":", "-", 2)
            try:
                gps = exif.get_ifd(0x8825)
            except Exception:  # noqa: BLE001 - a broken block of a camera
                gps = {}
            if gps.get(2) and gps.get(4):
                deg = lambda v: float(v[0]) + float(v[1]) / 60 + float(v[2]) / 3600
                out["gps"] = [round(deg(gps[2]) * (-1 if gps.get(1) == "S" else 1), 6), round(deg(gps[4]) * (-1 if gps.get(3) == "W" else 1), 6)]
            software = str(exif.get(0x0131) or "")
            small = img.convert("RGB").resize((24, 24))
            top, low = small.crop((0, 0, 24, 8)), small.crop((0, 16, 24, 24))
            r, g, b = ImageStat.Stat(top).mean
            r2, g2, b2 = ImageStat.Stat(low).mean
            out["landscape"] = bool(w > h and b > r * 1.12 and b > 110 and (g2 >= b2 * .95 or b2 < b * .8))
            if not out.get("camera"):
                out["screenshot"] = bool(_SHOT_NAME.search(name) or re.search(r"(?i)screenshot|greenshot|sharex", software) or
                                         (path.lower().endswith((".png", ".webp")) and max(w, h) in _SCREENS and min(w, h) >= 600))
    except ImportError:
        if _SHOT_NAME.search(name):
            out["screenshot"] = True
    except Exception:  # noqa: BLE001 - not an image, or one this machine cannot open
        out["unreadable"] = True
    return out


def tidy(text: str) -> str:
    return "\n".join(line.rstrip() for line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ").split("\n")).strip()[:MAX_TEXT]


def page_of(source: str, url: str) -> tuple[dict[str, Any], str]:
    """``(what a page says it is, its words)`` from its HTML."""
    about = meta.page_meta(source, url)
    blocks, _ = meta.jsonld_blocks(source)
    nodes = list(meta.jsonld_nodes(blocks))
    types: list[str] = []
    for node in nodes:
        raw = node.get("@type")
        types += [str(t).rsplit("/", 1)[-1].lower() for t in (raw if isinstance(raw, list) else [raw]) if t]
    props = about.get("properties") or {}
    out = {"title": _html.unescape(str(about.get("title") or "")).strip()[:200], "site": about.get("site_name") or (urlsplit(url).hostname or "").removeprefix("www."),
           "og_type": str((about.get("og") or {}).get("type") or props.get("og:type") or ""), "types": list(dict.fromkeys(types)), "description": str(about.get("description") or "")[:400],
           "image": about.get("image") or "", "published": about.get("published") or ""}
    first = lambda *names: next((n for n in nodes if {str(t).rsplit("/", 1)[-1].lower() for t in (n["@type"] if isinstance(n.get("@type"), list) else [n.get("@type")])} & set(names)), None)
    product = first("product", "productgroup")
    if product:
        offers = product.get("offers")
        offer = (offers[0] if isinstance(offers, list) and offers else offers) or {}
        out.update(name=product.get("name"), price=_num(offer.get("price") or offer.get("lowPrice")), currency=offer.get("priceCurrency"))
    if out.get("price") is None:
        price = _num(props.get("product:price:amount") or props.get("og:price:amount"))
        if price is not None:
            out.update(price=price, currency=props.get("product:price:currency") or props.get("og:price:currency"))
    recipe = first("recipe")
    if recipe:
        whole = {"@context": "https://schema.org", "url": url, **recipe}
        if len(str(whole)) < 60_000:
            out["recipe"] = whole
    event = next((n for n in nodes if str(n.get("startDate") or "") and any("event" in str(t).lower() for t in (n["@type"] if isinstance(n.get("@type"), list) else [n.get("@type")]))), None)
    if event:
        place = event.get("location")
        place = place[0] if isinstance(place, list) and place else place
        out.update(name=event.get("name"), starts=str(event["startDate"]), place=(place.get("name") if isinstance(place, dict) else str(place or "")) or "")
    game = first("videogame")
    if game:
        out["name"] = game.get("name")
    from ..docs.readers_lite import html_to_text
    try:
        words = html_to_text(source)
    except Exception:  # noqa: BLE001 - a page that is not quite HTML
        words = ""
    return {k: v for k, v in out.items() if v not in (None, "", [])}, tidy(words)[:20_000]


def _num(value: Any) -> Optional[float]:
    from ..money import parse_amount
    try:
        got = parse_amount(str(value), decimal="." if re.fullmatch(r"\d+(\.\d+)?", str(value)) else None) if value not in (None, "") else None
    except Exception:  # noqa: BLE001
        return None
    return float(got) if got is not None else None


#: Sites whose address already says what they hold, for when the page does not answer.
_HOSTS = (("game", r"(^|\.)(store\.steampowered|gog|itch|epicgames)\.\w+$"), ("video", r"(^|\.)(youtube|youtu|vimeo|twitch|tiktok)\.\w+$"))


def seconds_of(path: str) -> Optional[float]:
    if path.lower().endswith(".wav"):
        try:
            with wave.open(path) as w:
                return w.getnframes() / float(w.getframerate() or 1)
        except (wave.Error, OSError, EOFError):
            return None
    try:
        got = fm.audio(path)
        return float(got.get("seconds") or 0) or None
    except Exception:  # noqa: BLE001 - without ffmpeg the length is not known
        return None


class Reader:
    def __init__(self, *, ocr: Optional[Callable[[str], dict[str, Any]]] = None, extract: Optional[Callable[[str], dict[str, Any]]] = None,
                 hear: Optional[Callable[[str], dict[str, Any]]] = None, fetch: Optional[Callable[[str], str]] = None):
        self.ocr, self.extract, self.hear, self.fetch = ocr, extract, hear, fetch

    def read(self, *, text: str = "", url: str = "", path: str = "", name: str = "", title: str = "", type_: str = "") -> Reading:
        if path:
            return self._file(path, name or Path(path).name, title, type_, tidy(text))
        body = tidy(text)
        if not url and body:
            url, note = single_url(body)
            body = note if url else body
        if url:
            return self._url(url, body, title)
        kind = "text/markdown" if re.search(r"^(#{1,6} |[-*] |\d+\. )|\*\*|\[.+\]\(", body, re.M) else "text/plain"
        return Reading("text", kind, body, title)

    # -- an address -----------------------------------------------------------------------------------------------------------
    def _url(self, url: str, note: str, title: str) -> Reading:
        out = Reading("url", "link/url", url=url, note=note, title=title)
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        for kind, pattern in _HOSTS:
            if re.search(pattern, host):
                out.page["kind"] = kind
        ext = Path(unquote(parts.path)).suffix.lower()
        if ext in (".pdf", ".epub", ".docx", ".zip", ".stl", ".3mf"):
            out.page.update(title=title or unquote(Path(parts.path).stem).replace("-", " ").replace("_", " "), file=ext[1:], site=host.removeprefix("www."))
            out.title = out.page["title"]
            return out
        source = ""
        if self.fetch is not None:
            try:
                source = self.fetch(url) or ""
            except Exception:  # noqa: BLE001 - offline, blocked, gone
                source = ""
        if source:
            page, out.text = page_of(source, url)
            out.page.update(page)
        else:
            out.missing.append("web")
            tail = unquote(Path(parts.path).name).replace("-", " ").replace("_", " ").strip()
            out.page.setdefault("title", re.sub(r"\.\w{2,5}$", "", tail) if len(re.sub(r"[^A-Za-z]", "", tail)) > 5 else host.removeprefix("www."))
            out.page.setdefault("site", host.removeprefix("www."))
        out.title = title or out.page.get("title") or url
        return out

    # -- a file ----------------------------------------------------------------------------------------------------------------
    def _file(self, path: str, name: str, title: str, type_: str, note: str) -> Reading:
        kind = type_ if type_ and "/" in type_ and fm.is_type(type_) else fm.type_of_file(name) if Path(name).suffix else "data"
        if kind == "data" or kind.startswith("data/"):
            kind = _sniffed(path, name) or kind
        base = kind.partition("/")[0]
        out = Reading("file", kind, name=name, path=path, title=title or readable_name(name), note=note)
        if base == "image":
            out.form = "image"
            out.facts = image_facts(path, name)
            got = self._try("ocr", self.ocr, path, out)
            out.text = tidy(got.get("text") or "")
            if out.facts.get("screenshot"):                              # the clock and the battery of the phone are not part of what it shows
                out.text = re.sub(r"^\s*\d{1,2}[:.]\d{2}(?![:.]?\d)(?:[ \t]+(?:\d{1,3} ?%?|[245]G\+?|LTE|VoLTE|wi-?fi|[^\w\n]{1,6}))*[ \t]*\n", "", out.text, flags=re.I)
        elif base in ("audio", "video"):
            out.form = base
            out.facts["seconds"] = seconds_of(path)
            if base == "audio":
                got = self._try("hear", self.hear, path, out)
                out.text = tidy(got.get("text") or "")
                out.facts["seconds"] = got.get("seconds") or out.facts["seconds"]
        elif base == "document" or kind in ("text/plain", "text/markdown", "text/html", "page/html", "page/markdown", "deck/pptx"):
            self._document(path, name, out)
        elif base == "deadline":
            self._calendar(path, out)
        elif base == "contact":
            self._card(path, out)
        elif base == "table":
            self._table(path, out)
        if note:
            out.text = f"{note}\n{out.text}".strip()
        return out

    @staticmethod
    def _try(what: str, fn: Optional[Callable[[str], dict[str, Any]]], path: str, out: Reading) -> dict[str, Any]:
        if fn is None:
            out.missing.append(what)
            return {}
        try:
            got = fn(path)
        except Exception as exc:  # noqa: BLE001 - the engine is another app
            got = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        if not isinstance(got, dict) or got.get("ok") is False:
            out.missing.append(what)
            out.facts[f"{what}_error"] = str((got or {}).get("error") or "")[:200]
            return {}
        return got

    def _document(self, path: str, name: str, out: Reading) -> None:
        from ..docs.readers_lite import read_any
        out.form = "document"
        with open(path, "rb") as fh:
            data = fh.read(80 * 1024 * 1024)
        try:
            got = read_any(name, data, max_pages=60)
        except Exception as exc:  # noqa: BLE001 - damaged, protected or too large
            got = {"units": [], "needs_ocr": out.type == "document/pdf", "notes": [str(exc)[:200]]}
        out.text = tidy("\n".join(str(u.get("text") or "") for u in got.get("units") or []))
        own = str(got.get("title") or "").strip()[:200]
        out.title = own if own and out.type == "document/epub" else out.title or own
        if out.type in ("text/plain", "text/markdown") and len(out.text) < 6000:
            out.form = "text"
        if out.type == "document/pdf" and (got.get("needs_ocr") or len(re.sub(r"\W", "", out.text)) < 25):
            read = self._try("extract", self.extract, path, out)
            out.text = tidy(read.get("text") or "") or out.text
            out.facts["scanned"] = True

    @staticmethod
    def _calendar(path: str, out: Reading) -> None:
        try:
            events = ics.parse_ics(Path(path).read_text(encoding="utf-8-sig", errors="replace"))
        except (OSError, ValueError):
            events = []
        if events:
            start = str(events[0].get("start") or "")
            out.facts.update(title=events[0].get("title") or "", due=start[:10], time=start[11:16], events=len(events))
            out.title = events[0].get("title") or out.title

    @staticmethod
    def _card(path: str, out: Reading) -> None:
        body = Path(path).read_text(encoding="utf-8-sig", errors="replace")
        names = re.findall(r"^FN[^:\n]*:(.+)$", body, re.M)
        out.facts.update(name=names[0].strip() if names else "", people=len(names))
        out.title = out.facts["name"] or out.title

    @staticmethod
    def _table(path: str, out: Reading) -> None:
        if not out.type.endswith(("/csv", "/tsv")):
            return
        body = Path(path).read_text(encoding="utf-8-sig", errors="replace")[:MAX_TEXT]
        first = body.split("\n")[0]
        mark = max(("\t", ";", ","), key=first.count)
        out.text = body
        out.facts.update(columns=first.count(mark) + 1, rows=max(0, len([x for x in body.split("\n") if x.strip()]) - 1))


def _sniffed(path: str, name: str) -> str:
    """The material of a file whose name does not say it (what a phone shares often has none)."""
    with open(path, "rb") as fh:
        head = fh.read(4096)
    for magic, kind in ((b"%PDF", "document/pdf"), (b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG", "image/png"), (b"GIF8", "image/gif"), (b"OggS", "audio/ogg"), (b"ID3", "audio/mp3"),
                        (b"fLaC", "audio/flac"), (b"BEGIN:VCALENDAR", "deadline/ics"), (b"BEGIN:VCARD", "contact/vcf"), (b"solid ", "mesh/stl")):
        if head.startswith(magic):
            return kind
    if head[:4] == b"RIFF":
        return {b"WAVE": "audio/wav", b"WEBP": "image/webp"}.get(head[8:12], "")
    if head[4:8] == b"ftyp":
        return "image/heic" if head[8:12] in _HEIC else "audio/m4a" if head[8:12] == b"M4A " else "video/mp4"
    if head[:4] == b"\x1aE\xdf\xa3":
        return "video/webm"
    if head and b"\x00" not in head:
        try:
            head[:3000].decode("utf-8")
            return "text/plain"
        except UnicodeDecodeError:
            return ""
    return ""


__all__ = ["Reader", "Reading", "single_url", "readable_name", "image_facts", "page_of"]
