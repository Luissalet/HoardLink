"""The tray: what the person carries between apps, kept by the Hub."""
from __future__ import annotations

import base64
from types import SimpleNamespace

import pytest

from hoard_link.hub.facets import Reply, Request
from hoard_link.hub.tray import TrayFacet, material_of


@pytest.fixture
def tray(tmp_path):
    sent = []
    hub = SimpleNamespace(config=SimpleNamespace(data_dir=str(tmp_path)), events=SimpleNamespace(emit=lambda kind, data, source: sent.append((kind, data))),
                          facet=lambda name: SimpleNamespace(one=lambda uri: {"thing": {"title": "Consejo", "type": "deck"}}) if name == "materials" else None)
    facet = TrayFacet(hub)
    facet.sent = sent
    yield facet
    facet.close()


def _request(path, method="GET", body=None, caller="kafka", headers=None, **query):
    return Request(method, path, {k: [v] for k, v in query.items()}, body or {}, lambda: caller, lambda: False, headers or {})


def test_things_texts_and_links_stay_until_they_leave_and_can_come_back(tray, tmp_path):
    got = tray.post(_request("/api/tray/add", "POST", {"items": [{"uri": "hoard://cicero/deck/7"}, {"text": "Una frase suelta"}, {"url": "https://www.example.org/a"}]}))
    assert [(i.get("title"), i["type"]) for i in got["items"]] == [("Consejo", "deck"), ("Una frase suelta", "text/plain"), ("www.example.org", "link/url")]
    assert got["items"][2]["preview"]["blocks"][0]["site"] == "example.org" and "preview" not in got["items"][0]
    again = tray.add({"items": [{"uri": "hoard://cicero/deck/7", "title": "Consejo de enero"}]})["items"]
    assert len(again) == 3 and again[-1]["title"] == "Consejo de enero"          # once, and now the last
    assert len(tray.remove({"uri": "hoard://cicero/deck/7"})["items"]) == 2
    rev = tray.get(_request("/api/tray"))["rev"]
    assert tray.get(_request("/api/tray", rev=rev)) == {"ok": True, "rev": rev, "same": True}
    assert tray.clear()["items"] == [] and len(tray.undo()["items"]) == 2
    assert tray.sent[-1] == ("tray.changed", {"count": 2})


def test_a_file_is_kept_and_served_with_ranges(tray):
    data = base64.b64encode(b"solid x" * 20).decode()
    item = tray.add_file({"name": "../pieza.stl", "type": "model/stl", "data": data})["items"][0]
    assert (item["title"], item["type"], item["preview"]["blocks"][0]["as"]) == (".._pieza.stl", "mesh/stl", "mesh")
    src = item["preview"]["blocks"][0]["src"]
    whole = tray.get(_request(src))
    part = tray.get(_request(src, headers={"Range": "bytes=2-4"}))
    assert isinstance(whole, Reply) and len(whole.body) == 140
    assert (part.status, part.body, part.headers["Content-Range"]) == (206, b"lid", "bytes 2-4/140")


def test_a_text_and_an_address_leave_the_window_as_files_and_a_folder_is_told_apart(tray, tmp_path):
    items = tray.add({"items": [{"text": "La marea dejó el muelle"}, {"url": "https://example.org/a"}]})["items"]
    text, link = (tray.get(_request(f"/api/tray/file/{i['id']}")) for i in items)
    assert text.body.decode() == "La marea dejó el muelle" and link.body == b"[InternetShortcut]\r\nURL=https://example.org/a\r\n"
    assert "carpeta" in tray.add({"items": [{"path": str(tmp_path)}]})["error"]


def test_what_is_not_valid_is_refused(tray):
    for bad in ({"uri": "file:///etc/passwd"}, {"url": "javascript:alert(1)"}, {"path": "relative.txt"}, {"text": "  "}):
        assert tray.add({"items": [bad]})["ok"] is False
    assert tray.get(_request("/api/tray", caller=None))["status"] == 401
    assert tray.items()["items"] == []


@pytest.mark.parametrize("name,mime,kind", [("a.STL", "", "mesh/stl"), ("nota.md", "", "text/markdown"), ("foto.jpg", "image/jpeg", "image/jpeg"),
                                            ("voz.ogg", "audio/ogg", "audio/ogg"), ("cosa.raro", "", "data/raro")])
def test_a_file_name_tells_the_material(name, mime, kind):
    assert material_of(name, mime) == kind
