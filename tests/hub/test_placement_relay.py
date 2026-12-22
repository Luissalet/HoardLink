"""The Hub asks who is in charge before touching the apps of a Spark: another one may have gone on with them."""

import json
import subprocess
from types import SimpleNamespace

import pytest

from hoard_link.hub import placement as mod


def hub_with(tmp_path, holder, asked):
    def runner(args, **kwargs):
        asked.append(args[-1])
        said = {"me": "Spark3", "term": {"n": 2, "holder": holder, "since": 1797900000}} if holder else ""
        return subprocess.CompletedProcess(args, 0, (json.dumps(said) if said else "").encode(), b"")
    hub = SimpleNamespace(config=SimpleNamespace(data_dir=tmp_path, port=8810), get=lambda app: None, facet=lambda name: None, apps=[], token="t",
                          invalidate_snapshot=lambda: None, emit=lambda *a, **k: None)
    (tmp_path / "placement.json").write_text(json.dumps({"location": "sparks", "node": {"name": "Spark3", "ssh": "Spark3"}, "job": {"running": False}}), encoding="utf-8")
    place = mod.Placement(hub, runner=runner)
    place.local_dirs = lambda: {}
    return place


@pytest.mark.parametrize("step", ["_to_pc", "_refresh_sparks", "_to_sparks"])
def test_nothing_is_touched_while_another_spark_has_the_last_word(tmp_path, step):
    asked = []
    place = hub_with(tmp_path, "Spark1", asked)
    with pytest.raises(mod.PlacementError) as exc:
        getattr(place, step)()
    assert "Spark1" in str(exc.value) and len(asked) == 1 and "post.py status" in asked[0]


@pytest.mark.parametrize("holder", ["Spark3", "-", ""])
def test_it_goes_on_when_the_spark_has_its_own_apps_or_there_is_no_relay(tmp_path, holder):
    asked = []
    hub_with(tmp_path, holder, asked)._check_relay()
    assert len(asked) == 1
