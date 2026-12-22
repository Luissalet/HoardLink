"""Looking at a piece of an order before showing it: does it open, is it what was asked, are the agreed details in it?

:func:`look` answers ``{ok: True | False | None, notes: [{id, ok, es, en, fix?}], measures}``. ``ok`` is None when nothing could
be measured; ``fix`` is what to tell the tool next time, in the language of the order. The measures that already existed are
used where they are: Vulcan's inspection for what is printed, :mod:`piece_checks` for presentations, documents and sheets.
What a model of vision would see is asked to it only while one is loaded; without it the detail is said to be unseen.
"""

from __future__ import annotations

import base64
import colorsys
import io
import json
import logging
import os
import re
import struct
import subprocess
import time
import zipfile
from typing import Any, Optional

from .. import fam_materials as fm
from ..proc import run as run_process
from .order_words import COLOURS, fold

logger = logging.getLogger("hoard_hub.orders")

TAKES = {
    "image": "image/png,image/jpeg,image/webp", "video": "video/mp4,video/webm,video/mov", "audio": "audio/wav,audio/mp3,audio/m4a,audio/ogg",
    "mesh": "mesh/3mf,mesh/stl,mesh/glb,mesh/obj", "print": "print/gcode,print/3mf", "deck": "deck/pptx,document/pdf", "document": "document/pdf,document/docx,document/epub,text/markdown",
    "text": "text/markdown,text/plain", "table": "table/csv,table/xlsx", "page": "page/html,text/markdown", "design": "image/png,design/png",
}
#: How long the files of something just made are waited for.
FILES_S = 40.0
#: Least share of a picture a colour has to take to say it is there, and the size its pixels are counted at.
LEAST_SHARE, LOOK_PX = 0.008, 160
NAMES = {"red": ("rojo", "red"), "orange": ("naranja", "orange"), "yellow": ("amarillo", "yellow"), "green": ("verde", "green"), "blue": ("azul", "blue"),
         "purple": ("morado", "purple"), "pink": ("rosa", "pink"), "brown": ("marrón", "brown"), "black": ("negro", "black"), "white": ("blanco", "white"),
         "grey": ("gris", "grey")}


class Notes(list):
    def say(self, id_: str, ok: Optional[bool], es: str, en: str, fix: str = "") -> None:
        self.append({"id": id_, "ok": ok, "es": es, "en": en, **({"fix": fix} if fix and ok is False else {})})


def _is(rgb: tuple[int, int, int], name: str) -> bool:
    hue, saturation, value = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    hue *= 360
    _, _, hues, least, (low, high) = next(c for c in COLOURS if c[0] == name)
    if hues is None:
        return low <= value <= high and saturation < (0.35 if name == "black" else 0.14)
    inside = hues[0] <= hue <= hues[1] if hues[0] <= hues[1] else hue >= hues[0] or hue <= hues[1]
    return inside and saturation >= least and low <= value <= high


def share(picture: Any, name: str) -> float:
    """How much of a picture is of a colour, from 0 to 1."""
    small = picture.convert("RGB")
    small.thumbnail((LOOK_PX, LOOK_PX))
    found = small.getcolors(maxcolors=LOOK_PX * LOOK_PX + 1) or []
    total = sum(n for n, _ in found) or 1
    return sum(n for n, rgb in found if _is(rgb, name)) / total


def palette(picture: Any, count: int = 6) -> list[dict[str, Any]]:
    """The main colours of a picture, the most present first."""
    small = picture.convert("RGB")
    small.thumbnail((LOOK_PX, LOOK_PX))
    reduced = small.quantize(colors=count * 2)
    values, total = reduced.getpalette() or [], small.width * small.height
    rows = sorted(reduced.getcolors() or [], reverse=True)[:count]
    return [{"value": "#{:02x}{:02x}{:02x}".format(*values[i * 3:i * 3 + 3]), "share": round(n / total, 3)} for n, i in rows if len(values) >= i * 3 + 3]


def mesh_colours(path: str) -> list[tuple[int, int, int]]:
    """The colours written in a 3MF or a GLB (of its parts, and of the pictures inside)."""
    out: list[tuple[int, int, int]] = []

    def pixels(raw: bytes) -> None:
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as picture:
            out.extend(tuple(int(row["value"][i:i + 2], 16) for i in (1, 3, 5)) for row in palette(picture, 10) if row["share"] >= 0.01)
    if path.lower().endswith(".3mf"):
        with zipfile.ZipFile(path) as box:
            for name in box.namelist():
                if name.lower().endswith((".model", ".config")):
                    text = box.read(name).decode("utf-8", "replace")
                    out += [tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) for h in re.findall(r'(?:displaycolor|color|colour)="#([0-9A-Fa-f]{6})', text)[:4000]]
                    for listed in re.findall(r'filament_colou?r"?\s*[=:]\s*"?([#0-9A-Fa-f;, "]+)', text):
                        out += [tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) for h in re.findall(r"#([0-9A-Fa-f]{6})", listed)]
                elif name.lower().endswith((".png", ".jpg", ".jpeg")) and "thumb" not in name.lower() and "/plate" not in name.lower():
                    pixels(box.read(name))
    elif path.lower().endswith(".glb"):
        with open(path, "rb") as fh:
            head = fh.read(20)
            length = struct.unpack("<I", head[12:16])[0]
            scene = json.loads(fh.read(length))
            chunk = fh.read(8)
            blob = fh.read(struct.unpack("<I", chunk[:4])[0]) if len(chunk) == 8 else b""
        for material in scene.get("materials") or []:
            factor = (material.get("pbrMetallicRoughness") or {}).get("baseColorFactor")
            if factor:
                out.append(tuple(round(255 * (c ** (1 / 2.2))) for c in factor[:3]))
        for listed in {prim["attributes"]["COLOR_0"] for m in scene.get("meshes") or [] for prim in m["primitives"] if "COLOR_0" in prim["attributes"]}:
            out += _vertex_colours(scene, blob, scene["accessors"][listed])
        for image in scene.get("images") or []:
            if "bufferView" in image:
                view = scene["bufferViews"][image["bufferView"]]
                pixels(blob[view.get("byteOffset", 0):view.get("byteOffset", 0) + view["byteLength"]])
    return list(dict.fromkeys(out))


def _vertex_colours(scene: dict[str, Any], blob: bytes, accessor: dict[str, Any], most: int = 400) -> list[tuple[int, int, int]]:
    """The colours painted on the points of a GLB, a sample of them, as every preview of the family shows them."""
    code, size, top = {5126: ("f", 4, 1.0), 5121: ("B", 1, 255.0), 5123: ("H", 2, 65535.0)}[accessor["componentType"]]
    view, wide = scene["bufferViews"][accessor["bufferView"]], 4 if accessor["type"] == "VEC4" else 3
    start, stride, count = view.get("byteOffset", 0) + accessor.get("byteOffset", 0), view.get("byteStride") or size * wide, accessor["count"]
    out = []
    for i in range(0, count, max(1, count // most)):
        out.append(tuple(max(0, min(255, round(255 * v / top))) for v in struct.unpack_from(f"<3{code}", blob, start + i * stride)))
    return out


def _frames(path: str, seconds: float, count: int = 5) -> list[Any]:
    from PIL import Image
    out = []
    for i in range(count):
        done = run_process(["ffmpeg", "-v", "error", "-ss", f"{seconds * (i + 0.5) / count:.2f}", "-i", path, "-frames:v", "1", "-vf", "scale=320:-2", "-f", "image2pipe",
                            "-c:v", "png", "-"], timeout=40, text=False)
        if done.stdout:
            out.append(Image.open(io.BytesIO(done.stdout)).convert("RGB"))
    return out


def _probe(path: str) -> dict[str, Any]:
    done = run_process(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", path], timeout=40)
    found = json.loads(done.stdout or "{}")
    shown = next((s for s in found.get("streams") or [] if s.get("codec_type") == "video"), {})
    return {"seconds": float((found.get("format") or {}).get("duration") or 0), "width": shown.get("width"), "height": shown.get("height"),
            "sound": any(s.get("codec_type") == "audio" for s in found.get("streams") or [])}


def _flat(picture: Any) -> bool:
    small = picture.convert("L")
    small.thumbnail((64, 64))
    low, high = small.getextrema()
    return high - low < 10


def held_file(hub: Any, result: dict[str, Any], kind: str) -> dict[str, Any]:
    """``{path}`` or ``{text}`` of a result, taken out of its app in the format its checks read best."""
    if result.get("path") and os.path.isfile(result["path"]):
        return {"path": result["path"], "type": result.get("type") or fm.type_of_file(result["path"])}
    if result.get("uri") and kind in TAKES:
        got, until = hub.facet("materials").take(result["uri"], TAKES[kind]), time.monotonic() + FILES_S
        while got.get("reason") == "not_found" and time.monotonic() < until:           # an app may name what it made a moment before its files are written
            time.sleep(1.0)
            got = hub.facet("materials").take(result["uri"], TAKES[kind])
        if got.get("ok"):
            return {k: got[k] for k in ("path", "text", "type") if got.get(k)}
        return {"error": got.get("error") or got.get("reason")}
    return {"text": result["text"]} if result.get("text") else {}


def look(hub: Any, piece: dict[str, Any], result: dict[str, Any], details: list[dict[str, Any]], *, params: Optional[dict[str, Any]] = None, lang: str = "es",
         eyes: bool = True) -> dict[str, Any]:
    kind, notes, measures, params = fm.split_type(piece["type"])[0] if fm.is_type(piece["type"]) else "data", Notes(), {}, params or {}
    seen: dict[str, Any] = {}
    try:
        seen = held_file(hub, result, kind)
        if seen.get("error"):
            notes.say("opens", False, f"No se puede abrir: {seen['error']}", f"It cannot be opened: {seen['error']}")
        elif seen.get("path") and os.path.getsize(seen["path"]) == 0:
            notes.say("opens", False, "El archivo está vacío", "The file is empty")
        elif seen:
            if kind == "mesh" and piece.get("printable") and result.get("uri"):                # its colours are in parts that touch; to print, it is measured in one piece
                seen["whole"] = hub.facet("materials").take(result["uri"], "mesh/stl").get("path")
            check = {"image": _image, "design": _image, "video": _video, "audio": _audio, "mesh": _mesh, "deck": _deck, "document": _document, "text": _text, "table": _table}.get(kind)
            if check:
                check(hub, piece, seen, details, params, lang, notes, measures)
    except (OSError, ValueError, KeyError, TypeError, ImportError, RuntimeError, IndexError, struct.error, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        logger.info("the check of %s could not be finished: %s", piece.get("id"), exc)
        broken = isinstance(exc, (zipfile.BadZipFile, struct.error)) or type(exc).__name__ == "UnidentifiedImageError"
        notes.say("opens", False if broken else None, "El archivo no se deja abrir" if broken else "No se ha podido comprobar entera",
                  "The file does not open" if broken else "It could not be checked in full")
    if eyes and measures.get("picture") is not None:
        _with_eyes(hub, measures["picture"], [d for d in details if not any(n["id"] == f"detail:{fold(d['text'])}" for n in notes)], notes)
    measures.pop("picture", None)
    states = [n["ok"] for n in notes]
    return {"ok": False if False in states else True if True in states else None, "notes": list(notes), "measures": measures}


def _colours(details: list[dict[str, Any]], pictures: list[Any], notes: Notes, measures: dict[str, Any]) -> None:
    for d in [d for d in details if d.get("colour")]:
        most = max((share(p, d["colour"]) for p in pictures), default=0.0)
        es, en = NAMES[d["colour"]]
        measures.setdefault("colours", {})[d["colour"]] = round(most, 4)
        ok = most >= LEAST_SHARE
        notes.say(f"detail:{fold(d['text'])}", ok, f"{d['text']}: {'está' if ok else f'no hay {es}'}", f"{d['text']}: {'it is there' if ok else f'there is no {en}'}", d["text"])


def _image(hub, piece, seen, details, params, lang, notes, measures) -> None:
    from PIL import Image
    with Image.open(seen["path"]) as opened:
        picture = opened.convert("RGBA")
    ground = Image.new("RGBA", picture.size, (255, 255, 255, 255))
    picture = Image.alpha_composite(ground, picture).convert("RGB")
    measures.update(width=picture.width, height=picture.height, palette=palette(picture), picture=picture)
    if max(picture.size) < 256:
        notes.say("size", False, f"Es muy pequeña: {picture.width} × {picture.height}", f"It is very small: {picture.width} × {picture.height}")
    if _flat(picture):
        notes.say("blank", False, "Ha salido en blanco", "It came out blank")
    else:
        notes.say("opens", True, f"{picture.width} × {picture.height}", f"{picture.width} × {picture.height}")
        _colours(details, [picture], notes, measures)


def _video(hub, piece, seen, details, params, lang, notes, measures) -> None:
    found = _probe(seen["path"])
    measures.update(found)
    if found["seconds"] < 0.4 or not found["width"]:
        return notes.say("opens", False, "El vídeo no tiene imagen", "The video has no picture")
    notes.say("opens", True, f"{found['seconds']:.0f} s, {found['width']} × {found['height']}", f"{found['seconds']:.0f} s, {found['width']} × {found['height']}")
    asked = params.get("duration_s")
    if asked and abs(found["seconds"] - asked) > max(1.5, 0.25 * asked):
        notes.say("duration", False, f"Dura {found['seconds']:.0f} s y pediste {asked:.0f}", f"It lasts {found['seconds']:.0f} s and you asked for {asked:.0f}",
                  f"{asked:.0f} segundos" if lang == "es" else f"{asked:.0f} seconds")
    frames = _frames(seen["path"], found["seconds"])
    if frames and all(_flat(f) for f in frames):
        notes.say("blank", False, "Ha salido en blanco", "It came out blank")
    elif frames:
        measures["picture"] = frames[len(frames) // 2]
        _colours(details, frames, notes, measures)


def _audio(hub, piece, seen, details, params, lang, notes, measures) -> None:
    seconds, peaks = fm.waveform(seen["path"])
    measures["seconds"] = seconds
    if not seconds:
        return notes.say("opens", None, "No se ha podido medir", "It could not be measured")
    silent = bool(peaks) and max(peaks) < 0.02
    notes.say("silent" if silent else "opens", not silent, "No se oye nada" if silent else f"{seconds:.0f} s", "Nothing is heard" if silent else f"{seconds:.0f} s")


def _mesh(hub, piece, seen, details, params, lang, notes, measures) -> None:
    path = seen["path"]
    if piece.get("printable"):
        _prints(hub, seen.get("whole") or path, params, notes, measures)
    else:
        facet = hub.facet("piece_checks")
        found = facet.validate({"path": path, "profile": "print-mesh", "requirements": {}}) if facet is not None and path.lower().endswith((".3mf", ".stl", ".obj", ".glb")) else {}
        size = (found.get("measures") or {}).get("bbox_mm") or fm.stl_size(path)
        measures.update({k: v for k, v in (found.get("measures") or {}).items() if k in ("triangles", "watertight", "bbox_mm")})
        if size:
            ok = min(size) > 0
            shown = " × ".join(f"{s:.0f}" for s in size)
            notes.say("opens", ok, f"{shown} mm" if ok else "No tiene volumen", f"{shown} mm" if ok else "It has no volume")
    wanted = [d for d in details if d.get("colour")]
    colours = mesh_colours(path) if wanted else []
    for d in wanted if colours else ():
        es, en = NAMES[d["colour"]]
        ok = any(_is(c, d["colour"]) for c in colours)
        notes.say(f"detail:{fold(d['text'])}", ok, f"{d['text']}: {'está' if ok else f'no hay {es}'}", f"{d['text']}: {'it is there' if ok else f'there is no {en}'}", d["text"])


def _prints(hub, path, params, notes, measures) -> None:
    """Whether a model can be printed, measured by the app that prints (its check in words, else its inspection by rules)."""
    said = _asked(hub, "product_check", {"path": path})
    size = closed = None
    if said is not None:
        size = said.get("size_mm")
        closed = not said.get("open_edges") if said.get("open_edges") is not None else None
        for row in said.get("findings") or ():
            if row.get("id") == "open" or not row.get("es"):
                continue
            notes.say(f"print:{row.get('id')}", False if row.get("level") == "stop" else None, str(row["es"])[:200], str(row.get("en") or row["es"])[:200])
    else:
        said = _asked(hub, "asset_inspect", {"path": path, "target": "fdm-print"})
        rules = {row.get("measurement"): row for row in (said or {}).get("checks") or () if isinstance(row, dict)}
        size = (rules.get("geometry.bbox_mm") or {}).get("observed")
        closed = _closed((rules.get("geometry.watertight") or {}).get("observed"))
    if size is None and closed is None:
        facet = hub.facet("piece_checks")
        found = facet.validate({"path": path, "profile": "print-mesh", "requirements": {}}) if facet is not None else {}
        size, closed = (found.get("measures") or {}).get("bbox_mm"), _closed(found.get("measures"))
    if closed is not None:
        measures["watertight"] = bool(closed)
        notes.say("closed", bool(closed), "La malla está cerrada" if closed else "La malla tiene agujeros: no se puede laminar",
                  "The mesh is closed" if closed else "The mesh has holes: it cannot be sliced", "malla cerrada y sin agujeros")
    size = size if isinstance(size, (list, tuple)) and len(size) == 3 else fm.stl_size(path) if path.lower().endswith(".stl") else None
    if size:
        measures["size_mm"] = [round(float(s), 1) for s in size]
        shown, asked = " × ".join(f"{float(s):.0f}" for s in size), params.get("size_mm")
        if asked and abs(max(map(float, size)) - asked) > 0.1 * asked:
            notes.say("size", False, f"Mide {shown} mm y pediste {asked:.0f}", f"It measures {shown} mm and you asked for {asked:.0f}")
        else:
            notes.say("size", True, f"{shown} mm", f"{shown} mm")
    elif closed is None:
        notes.say("prints", None, "No se ha podido medir si se imprime", "Whether it prints could not be measured")


def _closed(found: Any) -> Optional[bool]:
    """Whether nothing is left open. Edges shared by the parts of a coloured model, which touch, are not holes."""
    edges = found.get("open_edges") if isinstance(found, dict) else None
    return found.get("watertight") if edges is None and isinstance(found, dict) else None if edges is None else not edges


def _asked(hub: Any, tool: str, args: dict[str, Any]) -> Optional[dict[str, Any]]:
    """What the app that prints answers of a file, or None when it is not there or does not know the tool."""
    if hub.get("vulcan") is None:
        return None
    said = hub.call_app("vulcan", tool, args, timeout=180.0, reason="Comprobar una pieza / Check a piece")
    answer = said.get("result") if said.get("ok") else None
    for _ in range(2):
        answer = answer.get("result") if isinstance(answer, dict) and isinstance(answer.get("result"), dict) else answer
    return answer if isinstance(answer, dict) and answer.get("ok") is not False and (answer.get("size_mm") or answer.get("checks")) else None


def _deck(hub, piece, seen, details, params, lang, notes, measures) -> None:
    if not zipfile.is_zipfile(seen["path"]):
        return _document(hub, piece, seen, details, params, lang, notes, measures)
    with zipfile.ZipFile(seen["path"]) as box:
        slides = [n for n in box.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        words = [len(re.findall(r"\w+", " ".join(re.findall(r"<a:t>([^<]*)</a:t>", box.read(n).decode("utf-8", "replace"))))) for n in slides]
    measures.update(slides=len(slides), words=sum(words))
    if not slides or not sum(words):
        return notes.say("empty", False, "No tiene contenido", "It has no content")
    notes.say("opens", True, f"{len(slides)} diapositivas" if len(slides) != 1 else "1 diapositiva", f"{len(slides)} slides" if len(slides) != 1 else "1 slide")
    crowded = [i for i, n in enumerate(words, 1) if n > 130]
    if crowded:
        notes.say("crowded", None, f"Mucho texto en la {', '.join(map(str, crowded[:5]))}", f"A lot of text on {', '.join(map(str, crowded[:5]))}")
    asked = params.get("slides")
    if asked and abs(len(slides) - asked) > max(1, asked // 5):
        notes.say("slides", False, f"Tiene {len(slides)} diapositivas y pediste {asked}", f"It has {len(slides)} slides and you asked for {asked}",
                  f"exactamente {asked} diapositivas" if lang == "es" else f"exactly {asked} slides")


def _document(hub, piece, seen, details, params, lang, notes, measures) -> None:
    if seen.get("text") is not None or fm.is_textual(seen.get("type") or "data"):
        return _text(hub, piece, seen, details, params, lang, notes, measures)
    path = seen["path"]
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as box:
            names = box.namelist()
            texts = [n for n in names if n.endswith((".xhtml", ".html", ".htm")) or n in ("word/document.xml", "content.xml")]
            words = sum(len(re.findall(r"\w+", re.sub(r"<[^>]+>", " ", box.read(n).decode("utf-8", "replace")))) for n in texts[:400])
        measures["words"] = words
        return notes.say("opens" if words else "empty", bool(words), f"{words} palabras" if words else "No tiene contenido", f"{words} words" if words else "It has no content")
    with open(path, "rb") as fh:
        raw = fh.read()
    if not raw.startswith(b"%PDF"):
        return notes.say("opens", None, "No se ha podido comprobar entera", "It could not be checked in full")
    pages, words = len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", raw)), None
    try:
        import fitz
        with fitz.open(path) as document:
            pages, words = document.page_count, sum(len(page.get_text().split()) for page in document)
    except ImportError:
        counts = [int(n) for n in re.findall(rb"/Count\s+(\d+)", raw)]
        pages = pages or max(counts, default=0)
    measures.update(pages=pages, **({"words": words} if words is not None else {}))
    if words == 0 and b"/Image" not in raw:
        return notes.say("empty", False, "No tiene contenido", "It has no content")
    if pages:
        notes.say("opens", True, f"{pages} páginas" if pages != 1 else "1 página", f"{pages} pages" if pages != 1 else "1 page")
    asked = params.get("pages")
    if asked and pages and abs(pages - asked) > max(1, asked // 5):
        notes.say("pages", False, f"Tiene {pages} páginas y pediste {asked}", f"It has {pages} pages and you asked for {asked}")


def _text(hub, piece, seen, details, params, lang, notes, measures) -> None:
    text = seen.get("text")
    if text is None:
        with open(seen["path"], encoding="utf-8-sig", errors="replace") as fh:
            text = fh.read(2_000_000)
    words = len(re.findall(r"\w+", text))
    measures["words"] = words
    left = re.search(r"\b(lorem ipsum|TODO|TBD|XXX|por completar|\[\.\.\.\]|to be written)\b", text)
    if words < 5:
        notes.say("empty", False, "No tiene contenido", "It has no content")
    elif left:
        notes.say("holes", False, f"Ha dejado un hueco: «{left.group()}»", f"It left a gap: “{left.group()}”", "sin huecos por rellenar" if lang == "es" else "with nothing left to fill in")
    else:
        notes.say("opens", True, f"{words} palabras", f"{words} words")


def _table(hub, piece, seen, details, params, lang, notes, measures) -> None:
    if seen.get("path", "").lower().endswith((".xlsx", ".ods")):
        ok = zipfile.is_zipfile(seen["path"])
        return notes.say("opens", ok, "Se abre" if ok else "El archivo no se deja abrir", "It opens" if ok else "The file does not open")
    text = seen.get("text")
    if text is None:
        with open(seen["path"], encoding="utf-8-sig", errors="replace") as fh:
            text = fh.read(2_000_000)
    rows = max(0, len([line for line in text.splitlines() if line.strip()]) - 1)
    measures["rows"] = rows
    notes.say("opens" if rows else "empty", bool(rows), f"{rows} filas" if rows else "No tiene filas", f"{rows} rows" if rows else "It has no rows")


def _with_eyes(hub: Any, picture: Any, details: list[dict[str, Any]], notes: Notes) -> None:
    """Ask the vision model that is loaded, if there is one, for the details nothing here can measure."""
    if not details:
        return
    try:
        if not ((hub.link.status() or {}).get("vision") or {}).get("available"):
            return
        raw = io.BytesIO()
        small = picture.copy()
        small.thumbnail((768, 768))
        small.save(raw, "JPEG", quality=85)
        listed = "\n".join(f"{i}. {d['text']}" for i, d in enumerate(details, 1))
        code, said = hub.link.chat("hoard-hub", {
            "capability": "vision", "images": [base64.b64encode(raw.getvalue()).decode()], "timeout_s": 90, "max_tokens": 500, "temperature": 0,
            "json": {"type": "object", "properties": {"details": {"type": "array", "items": {"type": "object", "properties": {
                "n": {"type": "integer"}, "state": {"type": "string", "enum": ["yes", "no", "not_visible"]}}, "required": ["n", "state"]}}}, "required": ["details"]},
            "messages": [{"role": "user", "content": "For each detail, say whether the picture shows it: yes, no, or not_visible when that part is not in the picture.\n" + listed}]})
        rows = (said.get("json") or {}).get("details") if code == 200 and isinstance(said.get("json"), dict) else []
        for row in rows or []:
            d = details[int(row["n"]) - 1]
            ok = {"yes": True, "no": False}.get(row["state"])
            notes.say(f"detail:{fold(d['text'])}", ok, d["text"] + {True: ": está", False: ": no está", None: ": no se ve aquí"}[ok],
                      d["text"] + {True: ": it is there", False: ": it is not there", None: ": not visible here"}[ok], d["text"])
    except Exception as exc:  # noqa: BLE001 - a piece is not held back because nobody could look at it
        logger.info("the vision model could not look: %s", exc)


__all__ = ["held_file", "look", "mesh_colours", "palette", "share"]
