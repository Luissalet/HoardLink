"""The capture door: what arrives is read, sorted, taken to the apps that declare they take it, learnt and taken back."""

from __future__ import annotations

import importlib.util
import json
import time
import socket
import threading
import urllib.request
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from hoard_link.hub import capture_read, capture_sort, capture_ways, tools
from hoard_link.hub.forms import read_form

from ._hub_fakes import http, serve, ui_headers, wait_for
from .test_materials import _label, family  # noqa: F401 - the fixture that runs small apps

HERE = Path(__file__).parent
DOES = _label("Lo guarda")


def _module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bank = _module("capture_bank")
TODAY = date.fromisoformat(bank.TODAY)

PAPERS = {"things": [{"kind": "document", "type": "document", "label": _label("Papel"), "formats": ["document/pdf"]}],
          "accepts": [{"type": ["document/pdf", "image/jpeg", "image/png"], "tool": "doc_add_file", "args": {"path": "$path"}, "gives": {"kind": "document", "id": "documents.0.id", "title": "documents.0.title"}, "does": DOES}]}
HOUSE = {"things": [{"kind": "item", "type": "item", "label": _label("Objeto"), "formats": ["item/json"]}],
         "accepts": [{"type": "product", "tool": "item_add_from_purchase", "args": {"name": "$title", "source_ref": "$uri?"}, "gives": {"kind": "item", "uri": "uri"}, "does": DOES},
                     {"type": ["image/jpeg", "image/png"], "into": "item", "tool": "home_item_photo", "args": {"item": "$into", "path": "$path"}, "does": DOES}]}
MONEY = {"things": [{"kind": "tx", "type": "expense", "label": _label("Movimiento"), "formats": ["expense/json"]}, {"kind": "account", "type": "table", "label": _label("Cuenta"), "formats": ["table/csv"]}],
         "accepts": [{"type": "expense/json", "tool": "expense_record", "args": {"expense": "$json", "source": "$uri?"}, "gives": {"kind": "tx", "id": "tx_id"}, "does": DOES,
                      "asks": [{"arg": "account", "label": _label("Cuenta"), "required": False}]},
                     {"type": "table/csv", "into": "account", "tool": "import_csv_commit", "args": {"csv": "$text", "account": "$into"}, "does": DOES}]}
READING = {"things": [{"kind": "link", "type": "page", "label": _label("Página"), "formats": ["link/url"]}],
           "accepts": [{"type": "link", "tool": "save_link", "args": {"url": "$url"}, "gives": {"kind": "link", "id": "id"}, "does": DOES}]}
MIND = {"things": [{"kind": "note", "type": "text", "label": _label("Nota"), "formats": ["text/plain"]}],
        "accepts": [{"type": ["text/plain", "text/markdown"], "tool": "mopple_keep", "args": {"text": "$text", "title": "$title?"}, "gives": {"uri": "kept.uri", "kind": "note"}, "does": DOES}]}
NOVEL = {"things": [{"kind": "note", "type": "text", "label": _label("Nota"), "formats": ["text/plain"]}, {"kind": "character", "type": "character", "label": _label("Personaje"), "formats": ["character/json"]}],
         "accepts": [{"type": ["text/plain", "text/markdown"], "tool": "wh_create_note", "args": {"inbox": True, "title": "$title?", "text": "$text"}, "gives": {"kind": "note", "id": "id"}, "does": DOES}]}


@pytest.fixture
def house(family, tmp_path):  # noqa: F811
    """Six small apps on the contract and a Hub; pictures «say» what ``read`` holds."""
    add, new_hub = family
    apps = {}

    def app(app_id, materials, **handlers):
        apps[app_id] = add(app_id, materials)

        def keep(kind, name):
            def run(args):
                n = str(len(apps[app_id].things) + 1)
                apps[app_id].put(kind, n, name(args), json.dumps(args))
                return {"documents": [{"id": n, "title": name(args)}], "uri": f"hoard://{app_id}/{kind}/{n}", "tx_id": n, "id": n, "kept": {"uri": f"hoard://{app_id}/{kind}/{n}"}}
            return run
        apps[app_id].handlers = {tool: keep(*how) if isinstance(how, tuple) else how for tool, how in handlers.items()}
    app("kafka", PAPERS, doc_add_file=("document", lambda a: Path(a["path"]).stem))
    app("homehoard", HOUSE, item_add_from_purchase=("item", lambda a: a["name"]), home_item_photo=lambda a: {"ok": True})
    app("ledger", MONEY, expense_record=("tx", lambda a: a["expense"]["merchant"]), import_csv_commit=lambda a: {"ok": True})
    app("links", READING, save_link=("link", lambda a: a["url"]))
    app("mopple", MIND, mopple_keep=("note", lambda a: a.get("title") or a["text"][:40]))
    app("writer", NOVEL, wh_create_note=("note", lambda a: a.get("title") or a["text"][:40]))
    hub = new_hub()
    hub.facet("materials").refresh_all()
    hub.facet("flows").properties = lambda app_id, tool: dict.fromkeys(("price", "merchant", "date", "place", "warranty_ref"), {}) if tool == "item_add_from_purchase" else {}
    facet = hub.facet("capture")
    facet.today = lambda: TODAY
    said = {}
    see = lambda path: {"ok": True, "text": said.get(Path(path).name, "")}
    facet.reader = capture_read.Reader(ocr=see, extract=see, fetch=lambda u: bank.PAGES.get(u, ""))
    facet.said, facet.apps = said, apps
    yield hub, facet


def _args(facet, app, tool):
    return [a for n, a in facet.apps[app].calls if n == tool]


def _photo(tmp_path, facet, name="IMG_1.jpg", text=bank.RECEIPT_WASHER, seed=1):
    facet.said[name] = text.replace("\t", "\n").replace("# ", "")
    return str(bank.paper(tmp_path / name, "papel", width=300, size=12, seed=seed))


def test_one_receipt_is_a_paper_an_expense_and_an_object_with_its_warranty(house, tmp_path):
    hub, facet = house
    entry = facet.add({"path": _photo(tmp_path, facet), "source": "share", "wait": 20})["entries"][0]
    assert (entry["state"], entry["what"], entry["label"]["es"], entry["ask"]) == ("waiting", "paper", "Recibo", None)
    assert entry["places"][0]["id"] == "paper>kafka/document" and entry["places"][0]["label"]["es"] == "Guardar en Kafka"
    assert [(a["what"], a["picked"]) for a in entry["also"]] == [("expense", True), ("item", True)]
    assert entry["title"] == "Electro Salinas S.L." and entry["also"][1]["title"].startswith("Lavadora Norvik") and entry["facts"][0]["value"]["es"].startswith("478")
    done = facet.place({"id": entry["id"], "wait": 60})["entry"]
    assert done["state"] == "placed" and [p["app"] for p in done["placed"]] == ["kafka", "ledger", "homehoard"], done
    paper = done["placed"][0]["uri"]
    bought = _args(facet, "homehoard", "item_add_from_purchase")[0]
    assert (bought["name"][:8], bought["price"], bought["date"], bought["source_ref"], bought["warranty_ref"]) == ("Lavadora", 449.0, "2026-12-19", paper, paper)
    spent = _args(facet, "ledger", "expense_record")[0]
    assert (spent["expense"]["amount"], spent["expense"]["date"], spent["expense"]["document"]["uri"], spent["source"]) == (478.0, "2026-12-19", paper, paper)
    assert {e["to"] if e["from"] == done["placed"][2]["uri"] else "" for e in hub.facet("refs").around(done["placed"][2]["uri"])["edges"]} >= {paper}


def test_the_photo_of_a_phone_that_keeps_heic_is_read_and_kept_as_a_jpeg(house, tmp_path):
    heif = pytest.importorskip("pillow_heif")
    from PIL import Image
    _hub, facet = house
    heif.register_heif_opener()
    img, exif = Image.new("RGB", (320, 200), "white"), Image.Exif()
    exif[0x0110], exif[0x0132] = "Phone 9", "2026:12:20 18:03:11"
    photo = tmp_path / "IMG_7001.HEIC"
    img.save(photo, "HEIF", exif=exif.tobytes())
    facet.said["IMG_7001.jpg"] = bank.RECEIPT_WASHER.replace("\t", "\n").replace("# ", "")
    entry = facet.add({"files": [{"name": photo.name, "type": "image/heic", "data": photo.read_bytes()}], "wait": 10})["entries"][0]
    row = facet._row(entry["id"])
    assert (entry["what"], entry["type"]) == ("paper", "image/jpeg") and row["name"] == "IMG_7001.jpg" and (facet.folder / entry["id"] / "IMG_7001.HEIC").is_file()
    assert capture_read.image_facts(row["path"], row["name"])["taken"] == "2026-12-20 18:03:11"
    assert facet.add({"path": str(photo), "wait": 10})["entries"][0]["type"] == "image/jpeg" and photo.is_file()
    voice = facet.add({"files": [{"name": "Nota de voz 03.12.weba", "type": "audio/webm", "data": b"\x1aE\xdf\xa3 nothing"}], "wait": 10})["entries"][0]
    assert voice["title"].startswith("Nota de voz, ") and "weba" not in voice["title"]


def test_the_photos_of_the_pages_of_a_paper_become_one(house, tmp_path):
    hub, facet = house
    letter = {"b.jpg": "Pagina 2 de 3\nLa cuota mensual de enero sera de 41,20 EUR", "a.jpg": "SEGUROS EL CABO S.A.\nPoliza de hogar 778812\nTomador\nPágina 1 de 3", "c.jpg": "Página 3 de 3\nFirma del tomador en Villamar"}
    ids = []
    for n, (name, text) in enumerate(letter.items()):
        ids += facet.add({"path": _photo(tmp_path, facet, name, text, seed=n + 3), "wait": 10})["ids"]
    b, a, c = ids
    assert facet.view(b)["pages"] == facet.view(c)["pages"] == {"ids": [a, b, c], "sure": True}
    server = serve(hub)
    status, got = http(hub.config.url + "/api/capture/join", {"ids": ids, "wait": 10}, headers=ui_headers(hub))
    paper = got["entry"]
    assert status == 200 and got["pages"] == 3 and (paper["type"], paper["what"], paper["joined"]) == ("document/pdf", "paper", 3) and paper["title"].startswith("Seguros el Cabo")
    assert [facet._row(i)["state"] for i in ids] == ["discarded"] * 3 and got["counts"]["waiting"] == 1
    row = facet._row(paper["id"])
    assert row["text"].index("Poliza") < row["text"].index("cuota") < row["text"].index("Firma") and Path(row["path"]).read_bytes()[:4] == b"%PDF"
    assert facet.join({"id": paper["id"], "apart": True})["ok"] and [facet._row(i)["state"] for i in ids] == ["waiting"] * 3 and facet._row(paper["id"])["state"] == "discarded"
    two = facet.join({"ids": [a, b], "wait": 10})["entry"]                                                    # two, and then the third one
    assert facet.join({"ids": [two["id"], c], "wait": 10})["entry"]["id"] == paper["id"] and [e["id"] for e in facet.list()["entries"]] == [paper["id"]]
    assert facet.join({"ids": [a]})["status"] == 409 and facet.place({"id": paper["id"], "wait": 20})["entry"]["state"] == "placed"
    server.shutdown()


def test_the_same_entry_said_yes_to_several_times_at_once_is_placed_once(house):
    _hub, facet = house

    def at_once(fn, n=6):
        gate, out = threading.Barrier(n), []

        def run():
            gate.wait()
            out.append(fn())
        threads = [threading.Thread(target=run) for _ in range(n)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        return out
    for i in range(4):
        entry = facet.add({"text": f"Una idea suelta sobre el jardín, la número {i}", "wait": 20})["entries"][0]
        seen = at_once(lambda: facet.place({"id": entry["id"], "wait": 60})["entry"])
        assert {e["state"] for e in seen} == {"placed"} and all(len(e["placed"]) == 1 for e in seen), seen
        assert len(_args(facet, "mopple", "mopple_keep")) == i + 1
        calls = []
        facet._take_back = lambda p, calls=calls: calls.append(p["id"]) or ""
        at_once(lambda: facet.undo({"id": entry["id"]}))
        assert len(calls) == 1 and facet.view(entry["id"])["state"] == "waiting"


def test_two_receipts_of_the_same_shop_are_not_taken_for_one_paper(house, tmp_path):
    _hub, facet = house
    ids = [facet.add({"path": _photo(tmp_path, facet, f"r{n}.jpg", bank.RECEIPT_WASHER + f"\nTicket {n}", seed=n), "wait": 10})["ids"][0] for n in (1, 2)]
    assert facet.view(ids[0])["pages"] == {"ids": ids, "sure": False} and capture_read.page_mark("Pagina 1 de 1") == capture_read.page_mark("pag. 7 de 3") == (0, 0)


def test_the_same_yes_three_times_goes_alone_and_undo_asks_again(house, tmp_path):
    hub, facet = house
    pages = [u for u in bank.PAGES if "diariodelnorte" in u]
    urls = [f"https://diariodelnorte.example/cultura/{n}" for n in range(5)]
    bank.PAGES.update({u: bank.PAGES[pages[0]] for u in urls})
    heard = []
    hub.events.subscribe(lambda e: heard.append((e["type"], (e.get("data") or {}).get("auto"))) if str(e.get("type")).startswith("capture.") else None)
    for u in urls[:3]:
        got = facet.add({"url": u, "wait": 20})["entries"][0]
        assert got["state"] == "waiting" and got["places"][0]["to"] == "links/link"
        assert facet.place({"id": got["id"], "wait": 30})["entry"]["state"] == "placed"
    alone = facet.add({"url": urls[3], "wait": 20})["entries"][0]
    facet._wait([alone["id"]], ("placing", "reading"), 30)
    alone = facet.view(alone["id"])
    assert alone["state"] == "placed" and alone["placed"][0]["auto"] is True and wait_for(lambda: ("capture.placed", True) in heard)
    assert next(h for h in facet.habits()["habits"] if h["who"] == "diariodelnorte.example")["alone"] is True
    back = facet.undo({"id": alone["id"]})
    assert back["entry"]["state"] == "waiting" and back["left"][0]["app"] == "links"        # this app keeps no journal: it says so
    assert facet.add({"url": urls[4], "wait": 20})["entries"][0]["state"] == "waiting"
    again = facet.add({"url": urls[0], "wait": 20})["entries"][0]
    assert again["same"]["placed"][0]["app"] == "links"                                     # it was already kept


def test_a_question_is_answered_and_a_correction_is_remembered(house):
    hub, facet = house
    facet.apps["writer"].put("character", "1", "Bruna", "{}")
    hub.facet("materials").refresh("writer", full=True)
    entry = facet.add({"text": "azul petróleo", "wait": 20})["entries"][0]
    assert "azul petróleo" in entry["ask"]["text"]["es"] and {o["what"] for o in entry["ask"]["options"]} >= {"note", "idea"}
    assert facet.place({"id": entry["id"], "choice": "idea>writer/note", "wait": 30})["entry"]["placed"][0]["app"] == "writer"
    assert _args(facet, "writer", "wh_create_note")[0]["text"] == "azul petróleo"
    first = facet.add({"text": "las gaviotas del puerto viejo gritan de noche", "wait": 20})["entries"][0]
    assert first["places"][0]["what"] == "note"
    facet.place({"id": first["id"], "choice": "idea>writer/note", "wait": 30})
    alike = facet.add({"text": "de noche las gaviotas callan en el puerto viejo", "wait": 20})["entries"][0]
    assert alike["what"] == "idea" and alike["why"] == ["como la otra vez"]
    assert facet.add({"text": "Bruna no soporta el ruido de los platos en la cena", "wait": 20})["entries"][0]["what"] == "idea"      # a character of hers


def test_what_only_the_person_knows_is_asked_with_the_apps_own_things(house, tmp_path):
    hub, facet = house
    for n, name in (("1", "Corriente"), ("2", "Ahorro")):
        facet.apps["ledger"].put("account", n, name, "")
    hub.facet("materials").refresh("ledger", full=True)
    (tmp_path / "mov.csv").write_text(bank.BANK, encoding="utf-8")
    entry = facet.add({"path": str(tmp_path / "mov.csv"), "wait": 20})["entries"][0]
    assert entry["what"] == "statement"
    asked = facet.place({"id": entry["id"], "wait": 30})["entry"]
    assert asked["state"] == "waiting" and {o["label"]["es"] for o in asked["ask"]["options"]} == {"Corriente", "Ahorro"}
    pick = next(o for o in asked["ask"]["options"] if o["label"]["es"] == "Ahorro")
    done = facet.place({"id": entry["id"], "choice": pick["id"], pick["arg"]: pick["value"], "wait": 30})["entry"]
    assert done["state"] == "placed" and _args(facet, "ledger", "import_csv_commit")[0]["account"] == "2"


def test_what_an_extra_lacks_is_asked_and_the_usual_answer_is_remembered(house, tmp_path):
    hub, facet = house
    for n, name in (("1", "Corriente"), ("2", "Tarjeta azul")):
        facet.apps["ledger"].put("account", n, name, "")
    hub.facet("materials").refresh("ledger", full=True)
    record = facet.apps["ledger"].handlers["expense_record"]

    def strict(args):
        if not args.get("account"):
            return {"status": "failed", "error": "Indica la cuenta", "retryable": False}
        return record(args)
    facet.apps["ledger"].handlers["expense_record"] = strict
    for n in range(3):
        entry = facet.add({"path": _photo(tmp_path, facet, f"IMG_{n}.jpg", seed=n + 1), "wait": 20})["entries"][0]
        done = facet.place({"id": entry["id"], "wait": 60})["entry"]
        if n == 2:                                                       # twice the same: now it knows
            break
        assert done["state"] == "waiting" and done["ask"]["rest"] and [p["app"] for p in done["placed"] if p["state"] == "done"] == ["kafka", "homehoard"]
        assert [o["label"]["es"] for o in done["ask"]["options"]] == ["Corriente", "Tarjeta azul"]
        assert wait_for(lambda: hub.facet("waiting").rows(kind="capture", fresh=True)[0]["actions"][1]["body"].get("args")) == {"account": "2"}      # read in the background
        assert facet.place({"id": entry["id"]})["reason"] == "needs_answer"
        done = facet.place({"id": entry["id"], "args": {"account": "2"}, "wait": 30})["entry"]
        assert done["state"] == "placed" and done["placed"][-1]["app"] == "ledger"
        assert all(c["state"] == "done" for c in hub.facet("materials").runner.conversions(9)["conversions"])      # the errand that asked went on: none is left as failed
    assert done["state"] == "placed" and _args(facet, "ledger", "expense_record")[-1]["account"] == "2" and len(_args(facet, "kafka", "doc_add_file")) == 3
    known = next(h for h in facet.habits()["habits"] if h["sig"].startswith("answer:"))
    assert known["who"] == "Tarjeta azul" and known["alone"] and not any(h["sig"].startswith("answer:") for h in facet.habits({"forget": known["sig"]})["habits"])
    entry = facet.add({"path": _photo(tmp_path, facet, "IMG_9.jpg", seed=9), "wait": 20})["entries"][0]
    assert facet.place({"id": entry["id"], "wait": 60})["entry"]["ask"]["rest"]
    assert facet.discard({"id": entry["id"]})["entry"]["state"] == "placed"                  # the paper stays; only the expense is left out


def test_facts_can_be_corrected_and_any_other_place_chosen(house):
    hub, facet = house
    entry = facet.add({"text": "he pagado 23,50 del taxi al aeropuerto", "wait": 20})["entries"][0]
    facet.place({"id": entry["id"], "set": {"amount": "25,10"}, "wait": 30})
    assert _args(facet, "ledger", "expense_record")[0]["expense"]["amount"] == 25.1
    other = facet.add({"text": "la llave de paso está detrás del cuadro de la entrada", "wait": 20})["entries"][0]
    assert facet.place({"id": other["id"], "to": "writer/note", "wait": 30})["entry"]["placed"][0]["app"] == "writer"


def test_a_piece_of_the_tray_says_where_it_goes_and_becomes_the_thing(house):
    hub, facet = house
    tray = hub.facet("tray")
    key = tray.add({"items": [{"url": next(iter(bank.PAGES)), "title": "Faros"}]})["added"][0]
    entry = facet.db.one("SELECT id FROM entries WHERE tray=?", (key,))["id"]
    facet._wait([entry], ("reading",), 20)
    goes = tray.items()["items"][0]["goes"]
    assert goes["app"] == "links" and facet.list()["entries"] == []                          # carried, not waiting for a place
    facet.place({"id": goes["entry"], "wait": 30})
    item = tray.items()["items"][0]
    assert item["uri"] == "hoard://links/link/1" and "goes" not in item


def test_over_http_a_shared_file_a_form_and_the_same_key_once(house):
    hub, facet = house
    server = serve(hub)
    try:
        base, headers = hub.config.url, ui_headers(hub)
        body = (b'--x\r\nContent-Disposition: form-data; name="title"\r\n\r\nMovimientos\r\n--x\r\nContent-Disposition: form-data; name="files"; filename="a\xc3\xb1o.csv"\r\n'
                b"Content-Type: text/csv\r\n\r\nfecha,importe,saldo\r\n1,2,3\r\n\r\n--x--\r\n")

        class Stay(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a):
                return None

        def send(path, more, once=""):
            req = urllib.request.Request(base + path, data=body, headers={**more, "Content-Type": "multipart/form-data; boundary=x", **({"X-Hoard-Once": once} if once else {})})
            try:
                with urllib.request.build_opener(Stay).open(req, timeout=20) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as exc:
                return exc.code, exc.headers.get("Location")
        phone = {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate"}
        status, where = send("/capture/share", phone)
        assert status == 303 and where.startswith("/capture?id=")
        assert send("/capture/share", {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"})[0] == 403
        assert send("/api/capture/add", phone)[0] == 403
        first, second = (send("/api/capture/add", headers, once="k1")[1] for _ in range(2))
        assert first["ids"] == second["ids"] and first["entries"][0]["title"] == "Movimientos"
        place, kept = urlsplit(base), http(base + "/api/capture/count", headers=headers)[1]["waiting"]          # a phone goes into a tunnel half way up
        with socket.create_connection((place.hostname, place.port), timeout=10) as line:
            sent = {"Host": place.netloc, **headers, "X-Hoard-Once": "tunnel", "Content-Type": "multipart/form-data; boundary=x", "Content-Length": str(len(body))}
            line.sendall(("POST /api/capture/add HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in sent.items()) + "\r\n").encode() + body[:-40])
        time.sleep(0.4)
        assert http(base + "/api/capture/count", headers=headers)[1]["waiting"] == kept                         # half a file is no file
        status, whole = send("/api/capture/add", headers, once="tunnel")
        assert status == 200 and Path(facet._row(whole["ids"][0])["path"]).read_bytes() == b"fecha,importe,saldo\r\n1,2,3\r\n"
        assert http(base + "/api/capture/count")[0] == 401 and http(base + "/api/capture/count", headers=headers)[1]["waiting"] >= 1
        late = {**headers, "X-Hoard-Did-At": "2026-12-20T21:00:00Z", "X-Hoard-Once": "kept-on-the-road"}      # said on Sunday, sent on Tuesday
        call = http(base + "/api/capture/add?source=share", {"text": "llamar mañana al fontanero a las 10", "wait": 20}, late)[1]["entries"][0]
        assert call["source"] == "share" and next(f["raw"] for f in call["facts"] if f["key"] == "due") == "2026-12-21"
        row = facet._row(first["ids"][0])
        assert row["name"] == "año.csv" and Path(row["path"]).read_bytes() == b"fecha,importe,saldo\r\n1,2,3\r\n"
        page = urllib.request.urlopen(base + "/capture", timeout=10).read().decode()
        assert "/ui/capture_page.js" in page
    finally:
        server.shutdown()


def test_agents_have_the_same_door(house):
    hub, facet = house
    got = tools.call(hub, "hub_capture", {"text": "Escena: el farero apaga la luz a propósito", "place": True})
    assert got["entries"][0]["state"] == "placed" and got["entries"][0]["placed"][0]["app"] == "writer" and "preview" not in got["entries"][0]
    assert tools.call(hub, "hub_captures", {"state": "placed"})["entries"][0]["id"] == got["ids"][0]
    assert tools.call(hub, "hub_capture_undo", {"id": got["ids"][0]})["entry"]["state"] == "waiting"
    assert facet.learned()[0]["text"]["es"].startswith("Idea para escribir")


@pytest.mark.parametrize("said,what,title,data", [
    ("dentista el jueves a las cinco y media", "reminder", "Dentista", {"due": "2026-12-24", "time": "17:30"}),
    ("taxi 14,20", "expense", "Taxi", {"amount": 14.2}), ("Pagado 12 euros por el aparcamiento.", "expense", "Aparcamiento", {"amount": 12.0}), ("me ha costado 8 € el parking del puerto", "expense", "Parking del puerto", {"amount": 8.0}),
    ("ayer pagué 46 € en la cena con Lucía", "expense", "Cena con Lucía", {"amount": 46.0}), ("la ventana mide 1,20", "note", "la ventana mide 1,20", {}),
    ("título para el cap 4: La luz que nadie pidió", "idea", "título para el cap 4: La luz que nadie pidió", {})])
def test_a_short_sentence_is_what_it_says(said, what, title, data):
    top = capture_sort.sort(capture_read.Reader().read(text=said), today=TODAY)[0]
    assert (top.what, top.title) == (what, title) and {k: top.data.get(k) for k in data} == data


def test_a_loaded_model_is_asked_only_when_the_rules_are_not_enough_and_never_over_a_person(house, tmp_path):
    hub, facet = house
    asked, hold = [], threading.Event()

    class Model:
        said = {"what": "idea", "name": "Color de la portada", "why": "un color"}

        def status(self):
            return {"llm": {"available": True}, "vision": {"available": True}}

        def chat(self, app, body):
            asked.append(body)
            hold.wait(10)
            return 200, {"ok": True, "json": self.said}
    hub.link, model = Model(), Model
    hold.set()
    clear = facet.add({"text": "taxi 14,20", "wait": 20})["entries"][0]
    entry = facet.add({"text": "azul petróleo", "wait": 20})["entries"][0]
    assert entry["ask"] and wait_for(lambda: facet.view(entry["id"])["what"] == "idea")
    now = facet.view(entry["id"])
    assert now["ask"] is None and now["title"] == "Color de la portada" and now["places"][0]["app"] == "writer" and clear["what"] == "expense" and len(asked) == 1
    model.said = {"what": "item", "name": "Cafetera italiana", "why": "un aparato"}
    photo = facet.add({"path": _photo(tmp_path, facet, "IMG_70.jpg", text="", seed=7), "wait": 20})["entries"][0]
    assert wait_for(lambda: facet.view(photo["id"])["title"] == "Cafetera italiana")
    assert asked[-1]["capability"] == "vision" and asked[-1]["images"] and facet.view(photo["id"])["places"][0]["app"] == "homehoard"
    hold.clear()                                                         # the person is quicker than the model: what they chose stays
    slow = facet.add({"text": "verde botella", "wait": 20})["entries"][0]
    facet.place({"id": slow["id"], "choice": "note>mopple/note", "wait": 20})
    hold.set()
    facet._model.submit(lambda: None).result(10)
    assert facet.view(slow["id"])["state"] == "placed" and facet.view(slow["id"])["placed"][0]["app"] == "mopple"


def test_what_a_till_shouts_is_kept_as_people_write_it():
    said = {"ELECTRO SALINAS S.L.": "Electro Salinas S.L.", "AGUAS DE LA RIBERA, S.A.": "Aguas de la Ribera, S.A.", "ESTACIÓN DE SERVICIO KM 12": "Estación de Servicio Km 12", "CAJA3": "CAJA3",
            "Farmacia Otero": "Farmacia Otero", "BLQ": "BLQ"}
    assert {k: capture_sort.calm(k) for k in said} == said
    assert capture_sort.calm("HERVIDOR ELECTRICO BRISA 1,7L", name=False) == "Hervidor electrico brisa 1,7L"


def test_the_form_reader_keeps_bytes_as_they_are():
    raw = b'--b\r\nContent-Disposition: form-data; name="files"; filename="x.bin"\r\n\r\n\r\n--c\r\n\x00\xff\r\n--b--'
    assert read_form("multipart/form-data; boundary=b", raw)["files"][0]["data"] == b"\r\n--c\r\n\x00\xff"
    assert read_form("multipart/form-data", raw) == {"files": []}


@pytest.mark.parametrize("name,least", [("capture_bank", 58), ("capture_bank_second", 38), ("capture_bank_third", 29)])
def test_the_banks_of_invented_entries(name, least, tmp_path):
    """The proposal is a right place, or the question offers one; and nothing is ever sure and wrong."""
    module, seen = _module(name), json.loads((HERE / "capture_seen.json").read_text(encoding="utf-8"))
    see = lambda path: {"ok": True, "text": seen[name].get(Path(path).name, "")}
    reader, right, wrong = capture_read.Reader(ocr=see, extract=see, fetch=lambda u: module.PAGES.get(u, "")), 0, []
    for row in module.build(tmp_path):
        r = reader.read(**row["given"])
        got = capture_sort.sort(r, today=TODAY, names=getattr(module, "NAMES", ["Inés"]))
        asked = capture_sort.question(got, r)
        first = capture_ways.targets(got[0].what, r)[:1]
        offered = [t for w in asked["options"] for t in capture_ways.targets(w, r)[:1]] if asked else first
        right += bool(set(offered if row["ask"] else first) & set(row["to"]))
        if capture_sort.certain(got) and not set(first) & set(row["to"]):
            wrong.append(row["id"])
    assert right >= least and wrong == []
