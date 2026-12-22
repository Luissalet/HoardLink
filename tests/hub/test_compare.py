"""Two versions of a thing, one against the other, asked to the Hub: from the app that keeps them or from what the Hub kept."""

from __future__ import annotations

import io
import shutil
import subprocess
import urllib.request
import zipfile
from urllib.parse import quote

import pytest
from PIL import Image

from hoard_link import fam_materials as fm
from hoard_link.hub import tools
from hoard_link.hub.facets import Reply

from ._hub_fakes import http, serve, ui_headers
from .test_materials import READER, family  # noqa: F401 - the fixture

URI = "hoard://reader/article/1"
FIRST = "Marta llegó al faro cuando ya era de noche. La puerta estaba abierta.\n\nNadie contestó."
SECOND = "Marta llegó al faro de noche. La puerta estaba abierta.\n\nNadie contestó."


def test_the_hub_keeps_the_versions_it_has_shown(family):  # noqa: F811
    add, new_hub = family
    reader = add("reader", READER)
    reader.put("article", "1", "El faro", FIRST)
    old = reader.things[("article", "1")]["revision"]
    hub = new_hub()
    facet = hub.facet("materials")
    facet.refresh_all()
    server = serve(hub)
    try:
        headers, base = ui_headers(hub), hub.config.url
        uri = quote(URI, safe="")

        def raw(path):
            with urllib.request.urlopen(urllib.request.Request(base + path, headers=headers)) as r:
                return r.read()
        view = http(base + f"/api/things/preview?uri={uri}", headers=headers)[1]
        picture = raw(view["blocks"][0]["src"])                                                   # someone looked at it
        reader.put("article", "1", "El faro de noche", SECOND, updated="2026-12-21T12:00:00Z")
        Image.new("RGB", (80, 40), "blue").save(reader.folder / "p.png")
        facet.refresh_all()
        assert http(base + f"/api/things/preview?uri={uri}", headers=headers)[1]["title"] == "El faro de noche"

        status, before = http(base + f"/api/things/preview?uri={uri}&revision={old}", headers=headers)
        assert status == 200 and before["asked"] == old and before["saved"] is True and before["blocks"][1]["text"] == FIRST
        assert raw(before["blocks"][0]["src"]) == picture != raw(view["blocks"][0]["src"])          # its picture, not today's
        status, gone = http(base + f"/api/things/preview?uri={uri}&revision=nope", headers=headers)
        assert status == 404 and gone["reason"] == "no_version"
        listed = tools.call(hub, "hub_thing_versions", {"uri": URI})["versions"]
        assert [(v["now"], v["title"]) for v in listed] == [(True, "El faro de noche"), (False, "El faro")] and listed[1]["revision"] == old

        got = tools.call(hub, "hub_compare", {"before": f"{URI}?revision={old}", "after": URI})
        assert got["ok"] and got["summary"]["es"] == "Una frase más corta, se llama ahora «El faro de noche», imagen más oscura y más fría"
        assert {c["how"] for c in got["changes"]} >= {"title", "shorter"} and "parts" not in got["changes"][0]
        status, got = http(base + "/api/compare", {"before": {"edad": 34}, "after": {"edad": 35}}, headers=headers)
        assert status == 200 and got["summary"]["es"] == "Edad: 34 → 35"
        assert http(base + "/api/compare", {}, headers=headers)[0] == 400
        assert http(base + f"/api/compare?before={quote(URI + '?revision=nope', safe='')}&after={uri}", headers=headers)[0] == 404
        assert http(base + "/api/compare", {"before": "a", "after": "b"})[0] == 401
    finally:
        server.shutdown()


def test_the_app_that_keeps_versions_answers_first_and_long_texts_come_whole(family):  # noqa: F811
    add, new_hub = family
    reader = add("reader", READER)
    long = "\n\n".join(f"Este es el párrafo número {n}, y dice algo que no se repite en los demás." for n in range(400))
    reader.put("article", "1", "Largo", long.replace("número 390,", "número trescientos noventa,"))
    asked = []

    def past(ref, revision, at):
        asked.append((ref.id, revision, at))
        return {"title": "Largo", "revision": "r1", "blocks": [fm.text(long)]} if revision == "r1" or at == "2026-12-20T18:00:00Z" else None
    reader.provider.past_fn = past
    hub = new_hub()
    hub.facet("materials").refresh_all()
    for version in ("revision=r1", "at=2026-12-20T18:00:00Z"):
        got = tools.call(hub, "hub_compare", {"before": f"{URI}?{version}", "after": URI, "limit": 10})
        texts = [c for c in got["changes"] if c["how"] not in ("region", "tone")]
        assert [(c["op"], c["path"]) for c in texts if c["part"] >= 0 and c["how"] != "block"] == [("change", "p391/s1")]     # beyond what a preview shows
    assert asked[:2] == [("1", "r1", ""), ("1", "", "2026-12-20T18:00:00Z")]
    short = hub.facet("materials").preview(URI)
    assert short["blocks"][1]["truncated"] is True and "_whole" not in short["blocks"][1] and len(short["blocks"][1]["text"]) == 6000


def test_a_file_nobody_looked_at_is_not_taken_for_the_one_of_now(family):  # noqa: F811
    add, new_hub = family
    reader = add("reader", READER)
    reader.put("article", "1", "El faro", FIRST)
    old = reader.things[("article", "1")]["revision"]
    hub = new_hub()
    facet = hub.facet("materials")
    facet.refresh_all()
    tools.call(hub, "hub_thing_preview", {"uri": URI})                                   # its text was shown, its picture was not
    reader.put("article", "1", "El faro", SECOND, updated="2026-12-21T12:00:00Z")
    facet.refresh_all()
    tools.call(hub, "hub_thing_preview", {"uri": URI})
    before = facet.preview(URI, old)
    assert before["blocks"][0]["lost"] is True and before["blocks"][1]["text"] == FIRST
    got = tools.call(hub, "hub_compare", {"before": f"{URI}?revision={old}", "after": URI})
    assert got["unknown"] is True and [c["how"] for c in got["changes"]] == ["shorter"] and got["summary"]["es"] == "Una frase más corta"


def test_a_sound_is_kept_when_someone_hears_it(family):  # noqa: F811
    add, new_hub = family
    add("reader", READER)
    facet = new_hub().facet("materials")
    facet.fetch = lambda app, src, headers=None: (206, {"content-type": "audio/wav", "content-range": "bytes 0-9/10"}, b"0123456789")
    facet.status = lambda app: {"running": True}
    facet.asset("reader", "/x?n=0", "bytes=0-")
    facet.fetch = lambda app, src, headers=None: (206, {"content-type": "audio/wav", "content-range": "bytes 0-9/99"}, b"0123456789")
    facet.asset("reader", "/x?n=1", "bytes=0-")                                          # a piece of it is not the whole
    facet.status = lambda app: {"running": False}
    assert facet.asset("reader", "/x?n=0").body == b"0123456789" and facet.asset("reader", "/x?n=1")["status"] == 404


def _pdf(pymupdf, paragraphs, tail):
    """A4 pages with a running head and a number, and a word cut at the end of a line."""
    doc, y, page = pymupdf.open(), 0, None
    for paragraph in paragraphs:
        for line in paragraph.split("\n"):
            if page is None or y > 740:
                page, y = doc.new_page(width=595, height=842), 90
                page.insert_text((60, 40), "Memoria del faro", fontsize=9)
                page.insert_text((290, 815), f"Página {len(doc)}", fontsize=9)
            page.insert_text((60, y), line, fontsize=11)
            y += 15
        y += 14
    page.draw_rect(pymupdf.Rect(60, 760, 60 + tail, 780), fill=(0, 0, 0))
    data = doc.tobytes()
    doc.close()
    return data


def test_a_document_is_read_as_it_was_written(family):  # noqa: F811
    pymupdf = pytest.importorskip("pymupdf")
    from hoard_link.hub import compare_pages
    long = [f"El párrafo {n} cuenta algo del faro y de la gente que vive en él; se corta a mi-\ntad de palabra, como en los libros, y luego sigue en otra línea del todo normal." for n in range(40)]
    first, second = _pdf(pymupdf, long, 10), _pdf(pymupdf, [*long[:30], "Uno nuevo, que no estaba.", *long[30:]], 10)
    sheet = compare_pages.read_pages(first)
    assert len(sheet["pages"]) == 3 and "Memoria" not in sheet["text"] and "Página" not in sheet["text"] and "a mitad de palabra" in sheet["text"]
    assert all(sheet["text"][w[0]:w[1]].strip() for w in sheet["words"]) and sheet["text"].count("\n\n") == 39
    add, new_hub = family
    add("reader", READER)
    hub = new_hub()
    files = {"/a": first, "/b": second, "/c": bytes(range(256)) * 4}
    hub.facet("materials").asset = lambda app, src, range_="": Reply(body=files[src], content_type="application/pdf") if src in files else {"ok": False, "status": 404}
    server = serve(hub)
    try:
        headers, base = ui_headers(hub), hub.config.url
        src = {k: quote(f"/api/things/asset?app=reader&src={quote(k, safe='')}", safe="") for k in ("/a", "/b", "/c", "/d")}
        status, got = http(base + f"/api/compare/sheets?src={src['/a']}", headers=headers)
        assert status == 200 and got["text"] == sheet["text"]
        with urllib.request.urlopen(urllib.request.Request(base + f"/api/compare/page?src={src['/a']}&n=1&w=400", headers=headers)) as r:
            assert r.headers["Content-Type"] in ("image/webp", "image/png") and Image.open(io.BytesIO(r.read())).width == 400
        assert http(base + f"/api/compare/page?src={src['/a']}&n=9", headers=headers)[0] == 415 and http(base + f"/api/compare/sheets?src={src['/c']}", headers=headers)[0] == 415
        assert http(base + f"/api/compare/sheets?src={src['/d']}", headers=headers)[0] == 404 and http(base + f"/api/compare/sheets?src={src['/a']}")[0] == 401
        view = {k: {"as": "document", "src": f"/api/things/asset?app=reader&src=%2F{k}"} for k in "ab"}
        facet = hub.facet("compare")
        result = facet.compare(*({"type": "document", "blocks": [facet._with_file(hub.facet("materials"), view[k])]} for k in "ab"))
        assert result["summary"]["es"] == "Un párrafo nuevo en la página 3" and result["changes"][0]["pages"] == [0, 3]
    finally:
        server.shutdown()


def _word(paragraphs):
    """A Word document with nothing but its paragraphs."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>')
        body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
        z.writestr("word/document.xml", f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')
    return out.getvalue()


def test_a_word_document_is_compared_by_its_words_also_with_its_pdf(family):  # noqa: F811
    pymupdf = pytest.importorskip("pymupdf")
    from hoard_link.hub import compare_pages
    was = ["Contrato de alquiler de la casa del faro.", "La renta mensual es de 740 euros, que se pagan por transferencia.", "La fianza se entrega hoy."]
    now = [s.replace("740", "820") for s in was]
    sheet = compare_pages.read_document(_word(was))
    assert sheet["text"] == "\n\n".join(was) and sheet["pages"] == []
    with pytest.raises(compare_pages.Unreadable):
        compare_pages.read_document(b"PK\x03\x04 broken")
    add, new_hub = family
    add("reader", READER)
    hub = new_hub()
    files = {"/a": _word(was), "/b": _word(now), "/p": _pdf(pymupdf, now, 11)}
    materials = hub.facet("materials")
    materials.asset = lambda app, src, range_="": Reply(body=files[src])
    facet = hub.facet("compare")
    view = lambda k: {"type": "document", "blocks": [facet._with_file(materials, {"as": "document", "src": f"/api/things/asset?app=reader&src=%2F{k}"}), {"as": "text", "text": "\n".join(now if k != "a" else was)}]}  # noqa: E731
    for other in "bp":                                                                # and nothing is told twice
        got = facet.compare(view("a"), view(other))
        assert got["summary"]["es"].startswith("Una frase cambiada") and [p["as"] for p in got["parts"]] == ["text"]       # the PDF has a heading of its own
        (rent,) = [c for c in got["changes"] if c["op"] == "change"]
        assert ["-", "740"] in rent["parts"] and ["+", "820"] in rent["parts"] and got["counts"]["total"] == (1 if other == "b" else 2)


def _film(np, shots, fps=5.0, sound=None):
    """What ``read_film`` gives of a video whose shots are ``(which, first frame, last frame, light)``: a square that crosses a scene."""
    from hoard_link.hub import compare_film

    frames = []
    for n, first, last, light in shots:
        rnd = np.random.default_rng(n)
        sky, ground, thing = rnd.integers(30, 210, (3, 3))
        for t in range(first, last):
            f = np.zeros((36, 64, 3), np.float32) + sky
            f[24:] = ground
            f[8 + n % 9:18 + n % 9, 4 + t:16 + t] = thing
            frames.append(np.clip(f + light, 0, 255).astype(np.uint8))
    frames = np.stack(frames)
    small = np.stack([np.asarray(Image.fromarray(f).resize(compare_film.SMALL, Image.Resampling.BOX), np.float32) for f in frames])
    return {"fps": fps, "seconds": len(frames) / fps, "frames": frames, "small": small, "shots": compare_film._shots(small, fps), "samples": np.zeros(0, np.float32) if sound is None else sound}


def test_two_videos_shot_by_shot():
    np = pytest.importorskip("numpy")
    from hoard_link import fam_compare
    from hoard_link.hub import compare_film
    a = _film(np, [(1, 0, 15, 0), (2, 0, 20, 0), (3, 0, 12, 0), (4, 0, 15, 0), (5, 0, 17, 0), (6, 0, 15, 0)])
    b = _film(np, [(1, 0, 15, 0), (2, 3, 13, 0), (4, 0, 15, 0), (9, 0, 10, 0), (3, 0, 12, 0), (6, 0, 15, 30)])
    assert [len(f["shots"]) for f in (a, b)] == [6, 6]
    got = compare_film.compare_films(a, b)
    assert [(c["op"], c["how"], c["pair"]) for c in got["changes"]] == [("change", "length", [1, 1]), ("add", "shot", [-1, 3]), ("move", "shot", [2, 4]), ("remove", "shot", [4, -1]), ("change", "tone", [5, 5])]
    assert next(p["off"] for p in got["pairs"] if p["i"] == 1) == 0.6                     # it begins three frames later: the same moment is found
    view = [{"type": "video", "blocks": [{"as": "video", "src": s, **more}]} for s, more in (("a", {}), ("b", {"against": got}))]
    told = fam_compare.compare(*view)
    assert told["summary"]["es"] == "El plano 6 es más claro, fuera el plano 5, nuevo el plano 4" and [c["id"] for c in told["changes"]] == ["c1", "c2", "c3", "c4", "c5"]
    assert compare_film.compare_films(a, a)["changes"] == []


def test_ffmpeg_reads_a_video_and_the_hub_answers(family, tmp_path):  # noqa: F811
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    from hoard_link.hub import compare_film
    files = {}
    for name, colours in (("/a", ("red", "navy", "green")), ("/b", ("red", "green"))):
        parts = "".join(f"color=c={c}:s=96x64:r=10:d=1.6[{n}];" for n, c in enumerate(colours))
        out = tmp_path / f"{name[1:]}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex", parts + "".join(f"[{n}]" for n in range(len(colours))) + f"concat=n={len(colours)}", str(out)], check=True, stdin=subprocess.DEVNULL)
        files[name] = out.read_bytes()
    film = compare_film.read_film(files["/a"])
    assert film["shots"] == [[0, 8], [8, 16], [16, 24]] and film["fps"] == 5 and film["frames"].shape[1:] == (106, 160, 3) and len(film["samples"]) == 0
    with pytest.raises(compare_film.Unreadable):
        compare_film.read_film(b"nothing")
    add, new_hub = family
    add("reader", READER)
    hub = new_hub()
    hub.facet("materials").asset = lambda app, src, range_="": Reply(body=files[src], content_type="video/mp4") if src in files else {"ok": False, "status": 404}
    server = serve(hub)
    try:
        headers, base = ui_headers(hub), hub.config.url
        src = {k: quote(f"/api/things/asset?app=reader&src={quote(k, safe='')}", safe="") for k in ("/a", "/b", "/c")}
        status, got = http(base + f"/api/compare/film?before={src['/a']}&after={src['/b']}", headers=headers)
        assert status == 200 and [(c["op"], c["pair"]) for c in got["changes"]] == [("remove", [1, -1])] and got["shots"][1][0]["picture"].startswith("data:image/webp")
        assert http(base + f"/api/compare/film?before={src['/a']}&after={src['/c']}", headers=headers)[0] == 404 and http(base + f"/api/compare/film?before={src['/a']}&after={src['/b']}")[0] == 401
    finally:
        server.shutdown()


def test_a_kept_file_is_given_by_pieces(family):  # noqa: F811
    _add, new_hub = family
    facet = new_hub().facet("materials")
    whole = facet._saved(b"0123456789", "video/mp4", "")
    piece = facet._saved(b"0123456789", "video/mp4", "bytes=4-6")
    assert whole.status == 200 and whole.headers["Accept-Ranges"] == "bytes" and (piece.status, piece.body, piece.headers["Content-Range"]) == (206, b"456", "bytes 4-6/10")
