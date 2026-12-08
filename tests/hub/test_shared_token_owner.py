"""A host and the modules it serves share one token file: who the hub says is calling."""
from types import SimpleNamespace

from hoard_link import family
from hoard_link.hub import contract


def _app(app_id, token_file, data_dir):
    return SimpleNamespace(id=app_id, token_file=str(token_file), data_dir=str(data_dir))


def test_a_shared_token_names_the_host_unless_the_caller_says_which_module(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    shared = data / "mcp-token"
    shared.write_text("shared", encoding="utf-8")
    other = tmp_path / "other"
    other.mkdir()
    (other / "mcp-token").write_text("alone", encoding="utf-8")
    apps = [_app("a-module", shared, data / "editing"), _app("host", shared, data), _app("solo", other / "mcp-token", other)]
    assert contract.token_owner("shared", apps, "hub-token") == "host"
    assert contract.token_owner("shared", apps, "hub-token", "a-module") == "a-module"
    assert contract.token_owner("shared", apps, "hub-token", "solo") == "host"      # a name never crosses tokens
    assert contract.token_owner("alone", apps, "hub-token", "host") == "solo"
    assert contract.token_owner("nobody", apps, "hub-token", "host") is None
    assert contract.token_owner("hub-token", apps, "hub-token", "host") == "hub"


def test_the_app_names_itself_beside_its_token(monkeypatch):
    monkeypatch.setattr(family, "_token", lambda: "t")
    monkeypatch.setitem(family._state, "app", "a-module")
    assert family._headers() == {"Authorization": "Bearer t", "X-Hoard-App": "a-module"}
    monkeypatch.setattr(family, "_token", lambda: "")
    assert family._headers() == {}
