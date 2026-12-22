"""The words every Hub screen uses for kinds, places and events (ui/words.js), in both languages."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

WORDS = Path(__file__).parents[2] / "hoard_link" / "hub" / "ui" / "words.js"


def say(*calls):
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    script = f"const w = require({json.dumps(str(WORDS))}); process.stdout.write(JSON.stringify({json.dumps(calls)}.map(([f, ...a]) => w[f](...a))));"
    return json.loads(subprocess.run(["node", "-e", script], capture_output=True, check=True, timeout=30).stdout.decode("utf-8"))


def test_kinds_agree_in_number_and_language():
    assert say(["kind", "document"], ["kind", "document", 2, 0], ["kind", "exam", 2, 0], ["kind", "version", 3, 0], ["kind", "person", 2, 1],
               ["kind", "model-listing", 2, 0], ["kind", "category", 2, 1], ["kind", "document", 1, 0]) == [
        "documento", "2 documentos", "2 exámenes", "3 versiones", "2 people", "2 fichas de modelo", "2 categories", "1 documento"]
    assert say(["kind", "odd-thing"], ["kind", "odd-thing", 2, 0], ["kind", "constructor"]) == ["odd thing", "2 odd thing", "constructor"]


def test_what_a_memory_brings_has_words_and_a_compound_without_them_says_what_it_is():
    assert say(["kind", "guided-rehearsal", 2, 0], ["kind", "capture source", 1, 0], ["kind", "capture_source", None, 1], ["kind", "night-run", 3, 0]) == [
        "2 ensayos guiados", "1 fuente de captura", "capture source", "3 ejecuciones"]


def test_places_read_as_a_person_would_say_them():
    assert say(["where", "page:3", 0], ["where", "l:3-9", 1], ["where", "t:75", 0], ["where", "v2", 0], ["where", "item:7f", 0], ["where", None]) == [
        "página 3", "lines 3 to 9", "minuto 1:15", "versión 2", "item:7f", ""]


def test_events_say_what_happened_or_nothing():
    assert say(["event", "kafka.document.added", 3, 0], ["event", "cicero.deck.exported", 1, 0], ["event", "homehoard.maintenance.due", 2, 0],
               ["event", "kafka.document.added", 1, 1], ["event", "hub.app.started", 4, 0], ["event", "x.y", 1, 0]) == [
        "3 documentos añadidos", "1 presentación exportada", "2 mantenimientos para hoy", "1 document added", "4 aplicaciones arrancadas", ""]
    assert say(["event", "mail.received", 2, 0], ["event", "run.lost", 1, 0], ["event", "hub.service.stopped", 1, 1], ["event", "hub.backup.done", 1, 0]) == [
        "2 correos recibidos", "1 partida perdida", "1 service stopped", "1 copia terminada"]
