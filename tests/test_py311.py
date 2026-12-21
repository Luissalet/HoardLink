"""The apps ask for Python 3.11: nothing in the shared package may need a newer one."""
import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("py311", REPO / "scripts" / "py311.py")
py311 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(py311)


def test_the_repository_can_be_read_by_python_311():
    assert py311.check([REPO / "hoard_link", REPO / "scripts"]) == []


@pytest.mark.parametrize("source", [
    r"""f"{re.sub(r'\d+', '', x)}" """,
    'f"{d["key"]}"',
    "f'{x!r:>{len(d['a'])}}'",
    'f"{(a,\n b)}"',
    'f"""{x  # why\n}"""',
    r"""f"{', '.join(f'{k}\n' for k in x)}" """,
])
def test_what_only_newer_versions_read_is_found(source):
    assert py311.problems(source)


@pytest.mark.parametrize("source", [
    r"""f"{x}\n{y!r}" """,
    "f\"{d['key']}\" f'{d[\"key\"]}'",
    'f"""{d["key"]}\n{a,\n b}"""',
    "f\"{x:%Y-%m-%d}\" \"\\n\"",
    "f\"{', '.join(f'{k}={v}' for k, v in x)}\"",
    "x = {'a': '\\n'}\nf'{x}'",
])
def test_what_python_311_reads_is_left_alone(source):
    compile(source, "ok", "exec")
    assert py311.problems(source) == []
