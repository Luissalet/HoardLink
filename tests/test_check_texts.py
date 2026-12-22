"""scripts/check_texts.py reads every way the apps write a text and says what the glossary would change."""
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_texts", ROOT / "scripts" / "check_texts.py")
texts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(texts)
sys.setrecursionlimit(20000)
LABELS, WORDS = texts.glossary(ROOT / "docs" / "commons" / "glossary.md")


def app(tmp_path, **files):
    for name, body in files.items():
        path = tmp_path / name.replace("__", "/").replace("_DOT_", ".")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    book = texts.read_app(tmp_path)
    return book, texts.check(book, LABELS, WORDS)


def rules(found):
    return {f["rule"] for f in found}


def test_every_way_of_writing_a_pair_is_read(tmp_path):
    book, _ = app(tmp_path, client__a_DOT_jsx="""
const T = { es: { save: 'Guardar cambios', gone: 'Ya no está {n}' }, en: { save: 'Save changes', gone: 'No longer there {n}' } };
const words = { "No results": "Sin resultados" };
const kinds = [["Carpeta nueva", "New folder"]];
export const A = ({ en, name }) => <button title={en ? `Open ${name}` : `Abrir ${name}`}>{L('Descargar todo', 'Download all')}</button>;
""", ui__index_DOT_html='<button data-en="Close the panel">Cerrar el panel</button>',
                 api_DOT_py="def f(t):\n    return t('No existe la carpeta', 'There is no such folder')\n")
    pairs = {p["es"]: p["en"] for p in book.pairs}
    texts.check(book, LABELS, WORDS)
    pairs.update({p["es"]: p["en"] for p in book.pairs})
    assert pairs["Guardar cambios"] == "Save changes" and pairs["Abrir {}"] == "Open {}"
    assert pairs["Sin resultados"] == "No results" and pairs["Carpeta nueva"] == "New folder"
    assert pairs["Descargar todo"] == "Download all" and pairs["Cerrar el panel"] == "Close the panel"
    assert pairs["No existe la carpeta"] == "There is no such folder"
    assert not book.lone


def test_a_missing_translation_a_missing_key_and_a_lost_hole_fail(tmp_path):
    _, found = app(tmp_path, client__b_DOT_jsx="""
const T = { es: { one: 'Hay {n} papeles nuevos', two: 'Volver a la lista' }, en: { one: 'There are new papers' } };
export const B = () => <p className="flex gap-2">Todavía no hay papeles</p>;
""")
    assert {"missing-key", "one-language", "holes"} <= rules(found)
    assert not [f for f in found if "flex" in f["text"]]


def test_words_labels_and_writing(tmp_path):
    _, found = app(tmp_path, client__c_DOT_js="""
note(L('Guardado con éxito', 'Saved successfully'));
button(L('Refrescar', 'Refresh'));
note(L('Se han borrado 3 archivo(s)...', 'Deleted 3 file(s)...'));
note(L('Abre "Ajustes" y pulsa ahí', 'Open Settings and press there'));
note(L('¡Listo para usar!', 'Ready to use!')); // texts: ignore
""")
    assert {"word", "label", "plural", "three-dots", "straight-quotes"} <= rules(found)
    assert "exclamation" not in rules(found)
    assert [f["why"] for f in found if f["rule"] == "label" and f["lang"] == "es"] == ["→ Guardado", "→ Actualizar"]


def test_the_glossary_does_not_contradict_itself():
    for lang, avoid in (("es", "no_es"), ("en", "no_en")):
        good = {g[lang].lower() for g in LABELS}
        assert not [w for g in LABELS for w in g[avoid] if w.lower() in good]


def test_the_command_fails_only_when_there_is_something_to_fix(tmp_path):
    (tmp_path / "ui").mkdir()
    page = tmp_path / "ui" / "x.js"
    run = lambda: subprocess.run([sys.executable, str(ROOT / "scripts" / "check_texts.py"), str(tmp_path)], capture_output=True, text=True, encoding="utf-8")
    page.write_text("say(L('Sin papeles todavía', 'No papers yet'));", encoding="utf-8")
    assert run().returncode == 0
    page.write_text("say(L('Por favor, espera', 'Hold on'));", encoding="utf-8")
    done = run()
    assert done.returncode == 1 and "Por favor" in done.stdout
