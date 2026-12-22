"""The workshop's shell against a make-believe Spark: ``ssh`` is a script that runs the order here, in a home of its own."""

import json
import os
import subprocess

import pytest

from hoard_link.hub.workshop_shell import AUTHOR, Shell, WorkshopError, slug

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the make-believe Spark is a bash script")


def git(folder, *args):
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


def commit(folder, name, text, message):
    (folder / name).write_text(text, encoding="utf-8")
    git(folder, "add", name)
    git(folder, "-c", f"user.name={AUTHOR[0]}", "-c", f"user.email={AUTHOR[1]}", "commit", "-qm", message)


@pytest.fixture
def shell(tmp_path, monkeypatch):
    for key in ("AUTHOR_NAME", "AUTHOR_EMAIL", "COMMITTER_NAME", "COMMITTER_EMAIL"):
        monkeypatch.delenv(f"GIT_{key}", raising=False)
    there = tmp_path / "spark"
    (there / "work").mkdir(parents=True)
    fake = tmp_path / "ssh"
    fake.write_text(f"""#!/bin/bash
while [[ "$1" == -* ]]; do shift 2; done
shift
export HOME={there}; unset TALLER_ROOT; cd "$HOME"; exec bash -c "$*"
""")
    fake.chmod(0o755)
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "config").write_text("Host Spark1\n  HostName 1\nHost Spark2Asus other\n  HostName 2\nHost github.com\n", encoding="utf-8")
    pc = tmp_path / "Writer's Hoard"
    pc.mkdir()
    git(pc, "init", "-q", "-b", "main")
    commit(pc, "a.txt", "uno\ndos\ntres\n", "First")
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(pc, "remote", "add", "origin", str(origin))
    data = tmp_path / "data"
    data.mkdir()
    (data / "repos.json").write_text(json.dumps({"repos": [{"name": "Writer's Hoard", "app": "writer", "path": str(pc)}]}), encoding="utf-8")
    s = Shell(data, ssh=str(fake), home=home)
    s.pc, s.there, s.origin = pc, there, origin
    return s


def test_names():
    assert slug("Prometheus's Hoard") == "prometheus" and slug("Hoard Hub") == "hub" and slug("Mi Cosa") == "mi-cosa"


def test_sparks_come_from_the_ssh_configuration_and_are_called_in_any_way(shell):
    assert [s["id"] for s in shell.sparks()] == ["spark1", "spark2"]
    assert shell.spark("2")["ssh"] == shell.spark("Spark 2")["ssh"] == shell.spark("spark2asus")["ssh"] == "Spark2Asus"
    with pytest.raises(WorkshopError, match="Known: Spark1, Spark2"):
        shell.spark("9")
    shell.learn_sparks([{"id": "spark1", "name": "La uno", "ssh": "otro"}, {"id": "spark2", "name": "Spark2"}])
    assert shell.spark("la uno")["ssh"] == "Spark1"


def test_a_script_is_not_eaten_by_what_it_runs(shell):
    done = shell.run(1, "cat\necho sigue $1 $COSA\nexit 3\r\n", args=("a b",), env={"COSA": "x"})
    assert (done.rc, done.out.strip()) == (3, "sigue a b x")
    assert "more than" in shell.run(1, "sleep 5", timeout=0.6).out


def test_code_goes_and_comes_back(shell):
    copy = shell.carry("writer", "writer-notas", 1, by="notas")
    assert copy["new"] and copy["branch"] == "main" and copy["ports"][1] - copy["ports"][0] == 99 and copy["ahead"] == 0
    other = shell.carry("writer", "writer-dos", 1)
    assert other["ports"][0] != copy["ports"][0]
    row = shell.copy("@writer-notas")
    out = shell.run(row["spark"], "echo $COPIA $PUERTO $DATOS; pwd", copy=row).out.split()
    assert out[0] == "writer-notas" and int(out[1]) == copy["ports"][0] and out[2].endswith("/work/tmp/writer-notas") and out[3].endswith("/work/src/writer-notas")
    there = shell.there / "work/src/writer-notas"
    commit(there, "b.txt", "nuevo\n", "Add b")
    commit(shell.pc, "c.txt", "del pc\n", "Add c")                      # meanwhile the PC moved on
    with pytest.raises(WorkshopError) as err:
        shell.bring("writer-notas")
    assert err.value.code == "behind"
    assert shell.catch_up("writer-notas")["ok"]
    hand = shell.ask(1, "handover", copy="writer-notas")
    assert [c["subject"] for c in hand["commits"]] == ["Add b"] and "b.txt" in hand["stat"]
    (there / "dist").mkdir()
    (there / "dist" / "app.js").write_text("1", encoding="utf-8")
    res = shell.bring("writer-notas", dist=["dist"])
    assert res["commits"][0].endswith("Add b") and (shell.pc / "b.txt").exists() and (shell.pc / "dist" / "app.js").read_text() == "1"
    assert git(shell.origin, "log", "--format=%s", "-1", "main") == "Add b"
    assert shell.bring("writer-notas", push=False)["commits"] == []


def test_another_fetch_in_between_does_not_change_what_enters(shell, monkeypatch):
    shell.carry("writer", "w", 1)
    commit(shell.there / "work/src/w", "mine.txt", "x\n", "Mine")
    elsewhere = shell.pc.parent / "elsewhere"
    git(shell.pc.parent, "clone", "-q", str(shell.pc), str(elsewhere))
    commit(elsewhere, "theirs.txt", "x\n", "Theirs")
    real, pushes = shell._git, []

    def meanwhile(folder, *args, **kw):
        if args[0] == "push" and args[1:] == ("origin", "main") and not pushes:
            pushes.append(1)
            return "1 ! [remote rejected] main -> main (cannot lock ref)"
        res = real(folder, *args, **kw)
        if args[0] == "fetch" and "work/src/w" in " ".join(args):
            git(folder, "fetch", "-q", str(elsewhere), "main")                 # another program, in the same repository
        return res

    monkeypatch.setattr(shell, "_git", meanwhile)
    monkeypatch.setattr("hoard_link.hub.workshop_shell.time.sleep", lambda s: None)
    assert [c.split(" ", 1)[1] for c in shell.bring("w")["commits"]] == ["Mine"]
    assert git(shell.pc, "log", "-1", "--format=%s") == "Mine" == git(shell.origin, "log", "-1", "--format=%s", "main") and "refs/workshop" not in git(shell.pc, "for-each-ref")


def test_commits_of_somebody_else_do_not_enter(shell):
    shell.carry("writer", "w", 1)
    there = shell.there / "work/src/w"
    (there / "x").write_text("x")
    git(there, "add", "x")
    git(there, "-c", "user.name=Otro", "-c", "user.email=otro@x", "commit", "-qm", "x")
    with pytest.raises(WorkshopError) as err:
        shell.bring("w")
    assert err.value.code == "author" and "Otro" in str(err.value)


def test_a_rebase_with_conflicts_leaves_the_copy_as_it_was(shell):
    shell.carry("writer", "w", 1)
    there = shell.there / "work/src/w"
    commit(there, "a.txt", "uno\nmio\ntres\n", "Mine")
    commit(shell.pc, "a.txt", "uno\nsuyo\ntres\n", "Theirs")
    res = shell.catch_up("w")
    assert not res["ok"] and res["code"] == "conflict" and res["files"] == ["a.txt"]
    assert (there / "a.txt").read_text() == "uno\nmio\ntres\n" and git(there, "status", "--short") == ""


CHANGES = """@@@@ a.txt
<<<<<<< BUSCAR
dos
=======
DOS
>>>>>>> CAMBIAR
@@@@ dir/n.txt NUEVO
hola
"""


def test_changes_are_all_or_nothing_and_say_what_is_there(shell):
    shell.carry("writer", "w", 1)
    there = shell.there / "work/src/w"
    ask = lambda text: shell.ask(1, "apply", copy="w", changes=text)  # noqa: E731
    assert ask(CHANGES)["ok"] and (there / "a.txt").read_text() == "uno\nDOS\ntres\n" and (there / "dir/n.txt").read_text() == "hola\n"
    again = ask(CHANGES)
    assert again["ok"] and again["files"][0]["already"] == 1
    bad = ask("@@@@ b.txt NUEVO\nx\n@@@@ a.txt\n<<<<<<< BUSCAR\nDOSS\n=======\nx\n>>>>>>> CAMBIAR\n")
    assert not bad["ok"] and "closest line is 2: 'DOS'" in bad["problems"][0] and not (there / "b.txt").exists()
    assert ask("@@@@ a.txt\n<<<<<<< BUSCAR x3\no\n=======\n0\n>>>>>>> CAMBIAR\n")["ok"] is False
    (there / "a.txt").write_text("a = 1   \nb = a\n")
    assert ask("@@@@ a.txt\n<<<<<<< BUSCAR\na = 1\nb = a\n=======\na = 2\nb = a\n>>>>>>> CAMBIAR\n")["ok"]             # blanks at the end do not matter
    assert ask("@@@@ a.txt\n<<<<<<< BUSCAR\n = 2\n=======\n = 3\n>>>>>>> CAMBIAR\n")["ok"] and (there / "a.txt").read_text() == "a = 3\nb = a\n"
    assert "outside" in ask("@@@@ ../../x NUEVO\nx\n")["problems"][0]


def test_what_is_left_running_has_a_name(shell):
    shell.carry("writer", "w", 1)
    up = shell.ask(1, "start", copy="w", name="web", command="echo listo; exec sleep 60", wait_s=0.6)
    assert up["running"] and "listo" in up["log"]
    assert [p["name"] for p in shell.ask(1, "info", copy="w")["copies"][0]["running"]] == ["web"]
    assert shell.ask(1, "look", copy="w", name="web")["running"]
    assert shell.ask(1, "stop", copy="w")["stopped"] == ["web"]
    gone = shell.ask(1, "start", copy="w", name="mal", command="echo no puedo; exit 4", wait_s=2)
    assert not gone["running"] and gone["rc"] == 4


def test_files_go_and_come(shell, tmp_path):
    shell.carry("writer", "w", 1)
    row = shell.copy("w")
    (tmp_path / "uno.txt").write_text("1")
    (tmp_path / "carpeta").mkdir()
    (tmp_path / "carpeta" / "dos.txt").write_text("2")
    shell.put(1, [str(tmp_path / "uno.txt"), str(tmp_path / "carpeta")], "llega", copy=row)
    shell.put(1, [str(tmp_path / "uno.txt")], "otro nombre.txt", copy=row)
    there = shell.there / "work/src/w"
    assert (there / "llega/uno.txt").read_text() == "1" and (there / "llega/carpeta/dos.txt").exists() and (there / "otro nombre.txt").read_text() == "1"
    got = shell.get(1, ["llega/*.txt", "otro nombre.txt"], str(tmp_path / "vuelta"), copy=row)
    assert sorted(os.path.basename(g) for g in got) == ["otro nombre.txt", "uno.txt"]
    assert shell.get(1, ["llega/uno.txt"], str(tmp_path / "suelto.txt"), copy=row) == [str(tmp_path / "suelto.txt")]
    with pytest.raises(WorkshopError, match="does not exist"):
        shell.get(1, ["nada.txt"], str(tmp_path / "v"), copy=row)


def test_a_copy_with_unsaved_work_is_not_deleted_by_accident(shell):
    shell.carry("writer", "w", 1)
    there = shell.there / "work/src/w"
    commit(there, "b.txt", "x", "Mine")
    assert shell.drop("w")["code"] == "unsaved" and there.exists()
    assert shell.drop("w", force=True)["ok"] and not there.exists() and "w" not in shell.copies()
