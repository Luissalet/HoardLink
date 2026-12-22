"""``hoard_link/fam_milestones.py`` and its Node twin answer the same question the same way."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from hoard_link import fam_milestones as ms

ROOT = Path(__file__).resolve().parents[2]
YEAR = {"from": "2026-01-01", "to": "2026-12-31"}


def answer(rows, params=YEAR, **kw):
    return asyncio.run(ms.Provider("demo", lambda q: rows, **kw).answer(params))


def rows():
    return [
        ms.thread("book", 3, "El desván", unit="words", months=ms.by_month([("2025-12-30", 10), ("2026-03-02", 1200), ("2026-03-20", 800)]),
                  started="2025-11-02", first=ms.version("2025-11-02", text="Una noche"), where=("capítulo 2", "chapter 2"), type="document"),
        ms.thread("book", 4, "Otro año", unit="words", months={"2024-03": 10}, started="2024-01-01"),
        ms.milestone("finished", "chapter", "a/7", "Los relojes", at="2026-03-14", of=("book", 3), note=("a la tercera", "on the third try"), quote="Fin.", rank=9),
        ms.milestone("made", "photo", 8, "Fuera", at="2024-03-14"),
        ms.milestone("went", "trip", 9, "Lisboa", at="2025-12-30", until="2026-01-03"),
        ms.milestone("made", "bill", 9, "Factura", at="2026-03-14", about="money"),
        ms.milestone("invented", "bill", 9, "Nada", at="2026-03-14"),
        ms.milestone("made", "photo", 10, "Sin fecha", at=None),
        ms.milestone("made", "photo", 11, "  ", at="2026-03-14"),
    ]


def test_only_what_is_dated_named_and_inside():
    status, body = answer(rows())
    assert status == 200 and body["left"] == 0
    assert [t["title"] for t in body["threads"]] == ["El desván"]
    assert body["threads"][0]["months"] == {"2025-12": 10, "2026-03": 2000}
    assert body["threads"][0]["unit"]["es"] == ["palabra", "palabras"]
    assert [(m["title"], m["what"], m["rank"]) for m in body["milestones"]] == [("Lisboa", "went", 3), ("Los relojes", "finished", 5)]
    chapter = body["milestones"][1]
    assert chapter["uri"] == "hoard://demo/chapter/a%2F7" and chapter["of"] == "hoard://demo/book/3" and chapter["note"]["en"] == "on the third try"


def test_private_matters_only_when_named():
    assert [m["title"] for m in answer(rows(), {**YEAR, "about": "money,nonsense"})[1]["milestones"]][-1] == "Factura"


def test_the_day_is_the_one_of_this_clock_and_the_ends_are_in():
    span = ms.Span.of("2026-01-01", "2026-01-31")
    assert span.has("2026-01-01") and span.has("2026-01-31") and not span.has("2026-02-01") and (span.first_day, span.last_day) == (date(2026, 1, 1), date(2026, 1, 31))
    assert answer([], {"from": "2026-02-01", "to": "2026-01-01"})[0] == 400


def test_pictures_are_served_by_a_key_and_the_checker_reads_the_answer(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    shot = tmp_path / "uno.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n")
    app = FastAPI()

    @app.get("/{rest:path}")
    def page(rest: str):
        return "page"
    ms.install_fastapi(app, "demo", lambda q: [ms.milestone("made", "photo", 1, "Uno", at="2026-02-03", picture=shot, type="image"),
                                              ms.milestone("made", "photo", 2, "Sin título 3", at="2026-02-03", picture=tmp_path / "no.png")])
    client = TestClient(app)
    body = client.get(ms.PATH, params=YEAR).json()
    one, two = body["milestones"]
    assert client.get(one["picture"]).content == shot.read_bytes() and two["picture"] is None
    assert client.get(ms.PICTURE_PATH + "?k=../../etc").status_code == 404
    assert len(ms.check_answer(body)) == 2                      # no type, and a title nobody wrote


@pytest.mark.skipif(not shutil.which("node"), reason="node is not here")
def test_node_answers_the_same(tmp_path):
    script = tmp_path / "ask.mjs"
    script.write_text(f"""
import {{ provider }} from {json.dumps((ROOT / 'js/hoard-commons/milestones.js').as_uri())};
const p = provider({{ app: "demo", milestones: () => JSON.parse({json.dumps(json.dumps(rows()))}) }});
console.log(JSON.stringify(await p.answer({json.dumps(YEAR)})));
""", encoding="utf-8")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    assert json.loads(out) == json.loads(json.dumps(list(answer(rows()))))
