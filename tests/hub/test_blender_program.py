"""The add-on inside the real Blender, without a window. It needs the program: ``HOARD_BLENDER_PATHS`` or one in the PATH.

Each version named there runs the same script: a file of every format in and out at its size, the print check on shapes with
a known answer, a branch, a newer revision in place and the way back."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from hoard_link.hub import blender

PROGRAMS = blender.blenders()
SCRIPT = Path(__file__).with_name("blender_script.py")


@pytest.mark.skipif(not PROGRAMS, reason="no Blender here")
@pytest.mark.parametrize("program", PROGRAMS, ids=[p["version"] for p in PROGRAMS] or None)
def test_the_add_on_in_the_real_program(program, tmp_path):
    env = {**os.environ, "HOARD_BLENDER_DATA_DIR": str(tmp_path / "data"), "HOARD_HUB_URL": "http://127.0.0.1:9", "BLENDER_USER_RESOURCES": str(tmp_path / "user")}
    done = subprocess.run([program["path"], "-b", "--factory-startup", "-noaudio", "-P", str(SCRIPT), "--", str(blender.SOURCE.parent), str(tmp_path)],
                          capture_output=True, text=True, timeout=600, env=env, encoding="utf-8", errors="replace")
    line = next((x for x in reversed(done.stdout.splitlines()) if x.startswith("@DONE ")), "")
    assert line, done.stdout[-3000:] + done.stderr[-3000:]
    failed = {k: v for k, v in json.loads(line[6:]).items() if v != "ok"}
    assert not failed, json.dumps(failed, indent=1, ensure_ascii=False)
