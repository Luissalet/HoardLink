"""Two versions of a thing, one against the other, asked to the Hub: from the app that keeps them or from what the Hub kept."""

from __future__ import annotations

import urllib.request
from urllib.parse import quote

from PIL import Image

from hoard_link import fam_materials as fm
from hoard_link.hub import tools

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
