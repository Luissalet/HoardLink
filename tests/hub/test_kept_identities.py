"""The identities an app keeps for the ones it took in are found next to it, with no folder to write down."""
import json

from hoard_link.hub import contract, registry


def manifest(folder, app_id, **more):
    folder.mkdir(parents=True, exist_ok=True)
    body = {"schema": 1, "id": app_id, "name": app_id.title(), "app": {"url_default": "http://127.0.0.1:5999"}, **more}
    (folder / "faustus-plugin.json").write_text(json.dumps(body), encoding="utf-8")
    return folder


def family(root):
    host = manifest(root / "Host", "host")
    kept = manifest(host / "compatibility" / "elder", "elder", placeholders=["TOKEN_FILE"],
                    defaults={"TOKEN_FILE": "{COMPAT_DIR}/../../data/elder/mcp-token"},
                    **{"x-family": {"absorbed_by": {"id": "host", "module": "elder"}, "standalone": False, "compatibility": True}})
    token = host / "data" / "elder" / "mcp-token"
    token.parent.mkdir(parents=True)
    token.write_text("module-token", encoding="utf-8")
    return host, kept


def test_the_call_of_a_module_is_known_in_a_clean_install(tmp_path):
    family(tmp_path)
    apps = registry.scan([str(tmp_path)])
    assert [a.id for a in apps] == ["elder", "host"]
    assert contract.token_owner("module-token", apps, "hub-token") == "elder"
    assert contract.token_owner("other", apps, "hub-token") is None


def test_the_app_itself_wins_over_the_identity_another_keeps_for_it(tmp_path):
    _, kept = family(tmp_path)
    alone = manifest(tmp_path / "Zeta", "elder")
    found = {a.id: a for a in registry.scan([str(tmp_path)])}
    assert found["elder"].folder == str(alone)
    # written down by hand, as some machines have it, nothing is listed twice
    written = {a.id: a for a in registry.scan([str(kept.parent), str(tmp_path)])}
    assert written["elder"].folder == str(kept) and sorted(written) == ["elder", "host"]


def test_a_root_that_is_the_app_itself_brings_them_too(tmp_path):
    host, _ = family(tmp_path)
    assert [a.id for a in registry.scan([str(host)])] == ["elder", "host"]
