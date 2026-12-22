"""The command ``taller``: the same work an agent does with it, over a make-believe Spark."""

import importlib.util
import json
from pathlib import Path

import pytest

from tests.test_workshop_hub import prometheus  # noqa: F401
from tests.test_workshop_shell import commit, git, pytestmark, shell  # noqa: F401

spec = importlib.util.spec_from_file_location("taller_command", Path(__file__).resolve().parents[1] / "scripts" / "taller.py")
taller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(taller)


@pytest.fixture
def run(shell, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(taller, "Shell", lambda data: shell)
    monkeypatch.delenv("TALLER_COPIA", raising=False)
    asked = []

    def hub(tool, arguments=None, timeout=0):
        asked.append((tool, {k: v for k, v in (arguments or {}).items() if v not in (None, "", [])}))
        if tool in run.answers:
            return run.answers[tool]
        raise taller.WorkshopError("El Hub no contesta", "hub")

    def run(*args, rc=0):
        got = taller.main(list(args))
        out = capsys.readouterr()
        assert got == rc, out.out + out.err
        return out.out + out.err

    run.asked, run.answers = asked, {}
    monkeypatch.setattr(taller, "hub", hub)
    return run


def test_from_a_copy_to_the_pc_with_the_hub_closed(run, shell, tmp_path):  # noqa: F811
    assert "Creada @writer-x en Spark1" in run("lleva", "writer", "writer-x", "--en", "1")
    script = tmp_path / "g.sh"
    script.write_bytes(b"\xef\xbb\xbfecho $1 $COPIA $PUERTO\r\nls\r\n")
    assert "hola writer-x 23000\na.txt" in run("@writer-x", "corre", str(script), "hola")
    assert "[salida 4]" in run("@writer-x", "orden", "exit 4", rc=4)
    changes = tmp_path / "c.txt"
    changes.write_text("@@@@ a.txt\n<<<<<<< BUSCAR\ndos\n=======\nDOS\n>>>>>>> CAMBIAR\n@@@@ b.txt NUEVO\nnuevo\n", encoding="utf-8")
    assert "cambiado a.txt, 1 bloques\nescrito b.txt" in run("cambia", "@writer-x", str(changes))
    assert "ya estaban" in run("@writer-x", "cambia", str(changes))
    assert "Sin commit" in run("@writer-x", "integra", rc=1) and "Sin commit" in run("@writer-x", "integra", rc=1)
    run("@writer-x", "orden", "git add a.txt b.txt && git -c user.name=Luissalet -c user.email=luissalet@users.noreply.github.com commit -qm 'Change it'")
    assert "Las pruebas no pasan" in run("@writer-x", "integra", "--prueba", "echo malo; false", rc=1) and git(shell.pc, "log", "--format=%s") == "First"
    assert "Change it" in run("@writer-x", "integra", "--prueba", "grep -q DOS a.txt") and git(shell.pc, "log", "-1", "--format=%s") == "Change it"
    assert "No había commits" in run("@writer-x", "integra")
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f.txt").write_text("f")
    run("@writer-x", "sube", str(tmp_path / "d"), "datos")
    assert "f.txt" in run("@writer-x", "baja", "datos/d/f.txt", str(tmp_path / "vuelta"))
    assert "En marcha" in run("@writer-x", "lanza", "web", "echo listo; sleep 30") and "listo" in run("@writer-x", "mira", "web")
    assert "Parado: web" in run("@writer-x", "para", "web")
    assert "@writer-x: writer en Spark1" in run("copias")
    assert "1 ficheros sin commit" in run("@writer-x", "borra", rc=1) and "Borrada" in run("@writer-x", "borra", "--aunque")
    assert "no contesta" in run("estado", rc=1)


def test_the_pc_moves_on_while_the_tests_run(run, shell, monkeypatch):  # noqa: F811
    run("lleva", "writer", "writer-x")
    commit(shell.there / "work/src/writer-x", "n.txt", "nota\n", "Add notes")
    bring, times = shell.bring, []

    def slow(copy, **kw):
        if not times:
            commit(shell.pc, "other.txt", "x\n", "Meanwhile")
        times.append(copy)
        return bring(copy, **kw)

    monkeypatch.setattr(shell, "bring", slow)
    assert "aligning again" in run("@writer-x", "integra", "--prueba", "echo una >> $DATOS/veces; test -f n.txt")
    assert git(shell.pc, "log", "--format=%s", "-2").split("\n") == ["Add notes", "Meanwhile"] and len(times) == 2
    assert (shell.there / "work/tmp/writer-x/veces").read_text() == "una\n"                      # what came in did not touch its files: the tests were good


def test_what_needs_the_hub_asks_it(run, shell, tmp_path):  # noqa: F811
    run.answers = {"send": {"order": "wo_1", "title": "Pule", "agents": [1, 2]}, "report": {"until": None, "commits": 2, "dirty": 0, "shots": 1}, "job": {"id": "wt_1", "state": "queued", "title": "Malla"},
                   "open": {"unloads": [{"title": "M"}], "warnings": [{"es": "lo usa Faustus"}], "blockers": [], "seconds": 40}, "copy": {"copy": "w", "new": True, "spark_name": "Spark1", "branch": "main", "ports": [1, 2], "pc_tip": "x"}}
    assert "2 agentes" in run("encargo", "Pule\n- a cosa\n- b cosa", "--repos", "writer,hub", "--hasta", "6:30", "--prueba", "true")
    assert run.asked[-1] == ("send", {"goal": "Pule\n- a cosa\n- b cosa", "repos": ["writer", "hub"], "agents": 1, "until": "6:30", "tests": "true"})
    goal = tmp_path / "g.txt"
    goal.write_text("Del fichero", encoding="utf-8")
    run("encargo", f"@{goal}", "--repos", "writer")
    assert run.asked[-1][1]["goal"] == "Del fichero"
    shell.carry("writer", "writer-x", 1)
    run("@writer-x", "avance", "40", "Pintando la portada")
    assert run.asked[-1] == ("report", {"copy": "writer-x", "percent": 40.0, "doing": "Pintando la portada"})
    run("@writer-x", "avance", "Mirando el código")
    assert run.asked[-1][1] == {"copy": "writer-x", "doing": "Mirando el código"}
    assert "2 commits, 1 capturas" in run("@writer-x", "entrega", str(goal), "--capturas", "a.png")
    run("trabajo", "mesh", str(goal), "-p", "resolution=1024", "-p", "name=caballo", "--en", "2")
    assert run.asked[-1] == ("job", {"action": "start", "kind": "mesh", "inputs": [str(goal)], "params": {"resolution": 1024, "name": "caballo"}, "node": "spark2"})
    text = run("abre", "1", "spark2", "--hasta", "7:00", "--mira")
    assert "Descarga M" in text and "lo usa Faustus" in text and run.asked[-1][1] == {"preview": True, "nodes": ["spark1", "spark2"], "at": "7:00", "idle": False, "demand": False}
    assert json.loads(run("--json", "trabajo", "--ver", "wt_1"))["id"] == "wt_1"


def test_a_long_output_is_kept_whole_in_a_file(run, shell):  # noqa: F811
    run("lleva", "writer", "writer-x")
    out = run("@writer-x", "orden", "seq 9000")
    path = out.split("más: ")[1].split("]")[0]
    assert len(out) < 16000 and Path(path).read_text(encoding="utf-8").split("\n")[5000] == "5001" and out.rstrip().endswith("9000")


def test_what_is_not_understood_is_said(run):
    assert "Di qué copia" in run("alinea", rc=1) and "nada" in run("@nada", "alinea", rc=1) and "taller lleva" in run("ayuda")


def test_with_the_hub_closed_the_machines_are_asked_to_prometheus(prometheus, shell, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("HOARD_WORKSHOP_URL", prometheus)
    monkeypatch.setenv("HOARD_HUB_DATA_DIR", str(shell.data))                 # no Hub ran here
    monkeypatch.setattr(taller, "Shell", lambda data: shell)
    assert taller.main(["estado"]) == 0 and "Spark1: workshop, 90 GB libres" in capsys.readouterr().out
    (shell.data / "url").write_text("http://127.0.0.1:9")                     # it ran, and is closed now
    assert taller.main(["ficha"]) == 0 and "Spark1 es taller" in capsys.readouterr().out
    assert taller.main(["encargos"]) == 1 and "El Hub no contesta" in capsys.readouterr().err
