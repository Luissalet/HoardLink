import hashlib
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from contextlib import closing, nullcontext

import pytest

from hoard_link.hub import agora_faustus, agora_lessons, faustus_endpoint_key
from hoard_link.hub.agora import Agora, AgoraFacet
from hoard_link.hub.facets import Request
from hoard_link.hub.tools import call
from tests.test_agora_console import _facet



@pytest.fixture(autouse=True)
def use_mockable_worker_launcher(monkeypatch):
    # These tests stub the portable subprocess path. Native APIs have their own tests.
    monkeypatch.setattr("hoard_link.hub.agora_worker_launch.IS_WINDOWS", False)


def test_service_follows_placement_without_probing_localhost(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    facet.hub.placement = SimpleNamespace(state=lambda: {
        "location": "sparks", "urls": {"faustus": "https://spark.example/"}})
    probes = []
    monkeypatch.setattr("hoard_link.hub.contract._get", lambda url, token, timeout: (
        probes.append(url) or (200, {"service": "faustus"})))
    facet.hub.faustus_status = lambda: pytest.fail("local service must not be probed")
    result = agora_faustus.service(facet.hub)
    assert result["reachable"] and result["remote"]
    assert result["url"] == "https://spark.example"
    assert probes == ["https://spark.example/api/health"]


@pytest.mark.parametrize("state", [
    {"location": "sparks", "job": {"running": True}},
    {"location": "sparks", "urls": {}},
])
def test_missing_or_moving_placement_does_not_use_stale_pc_service(tmp_path, state):
    facet = _facet(tmp_path)
    facet.hub.placement = SimpleNamespace(state=lambda: state)
    assert agora_faustus.service(facet.hub)["reachable"] is False


def test_pc_service_keeps_existing_health_contract(tmp_path):
    facet = _facet(tmp_path)
    assert agora_faustus.service(facet.hub) == facet.hub.faustus_status()


@pytest.mark.parametrize(("health", "code"), [
    ({"reachable": False, "manually_stopped": True}, "faustus_manually_stopped"),
    ({"reachable": False, "listening": True}, "faustus_unreachable"),
    ({"reachable": True, "body": {"service": "different"}}, "faustus_unreachable"),
    ({"reachable": True, "status": 403, "body": {"service": "faustus"}}, "faustus_unreachable"),
    ({"reachable": True, "body": {"service": "faustus"}}, None),
])
def test_worker_launch_requires_fresh_faustus_health(tmp_path, monkeypatch, health, code):
    facet = _facet(tmp_path)
    target = {"url": "http://faustus.example", **health}
    monkeypatch.setattr(facet.hub, "faustus_status", lambda: pytest.fail("cached health used"))
    monkeypatch.setattr(facet.hub, "_refresh_faustus", lambda: target, raising=False)
    if code is None:
        assert agora_faustus.launch_service(facet.hub) == target
        return
    with pytest.raises(agora_faustus.WorkerLaunchError) as rejected:
        agora_faustus.launch_service(facet.hub)
    result = rejected.value.reply(None)
    assert result["code"] == code and result["status"] == 409
    assert result["error_i18n"]["es"] in result["error"]
    assert result["error_i18n"]["en"] in result["error"]


def test_worker_launch_does_not_probe_faustus_from_an_isolated_hub(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    facet.hub.config.isolated = True
    monkeypatch.setattr(agora_faustus, "service", lambda *_a, **_kw: pytest.fail("unexpected Faustus probe"))
    with pytest.raises(agora_faustus.WorkerLaunchError) as rejected:
        agora_faustus.launch_service(facet.hub)
    assert rejected.value.code == "faustus_unreachable"


@pytest.fixture
def worker_app_catalog(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    path = src / "worker_app_scope.py"
    path.write_text(
        "raise RuntimeError('The catalog reader must not execute this module')\n"
        "_SUPPORTED = {'nightingale': {'data_ingest': ({'path'}, set()), "
        "'data_query': ({'dataset', 'sql'}, {'limit'}), 'data_export': ({'path'}, set())}, "
        "'writer': {'wh_document_save': ({'path'}, set())}}\n",
        encoding="utf-8",
    )
    return path


def test_newer_vitruvius_does_not_break_worker_grants(tmp_path, worker_app_catalog):
    worker_app_catalog.write_text(
        "_SUPPORTED = {'vitruvius': {'app_project_update': (set(), set())}}", encoding="utf-8")
    hub = SimpleNamespace(faustus_runtime=SimpleNamespace(installation=lambda: (tmp_path, None)),
                          app_tools=lambda app: {"ok": True, "tools": [{"name": "app_project_patch"}]})
    declared = {"apps": {"vitruvius": ["app_project_update"]}, "read_budget": 7}
    scope = agora_faustus.file_scope("fixture", declared)
    resolved, warning = agora_faustus.frontend_patch_scope(hub, scope, studio=True)
    assert resolved == scope and resolved["read_budget"] == 7
    assert agora_faustus.validate_worker_apps(hub, resolved) == declared["apps"]
    assert "Faustus" in warning["en"] and "app_project_patch" in warning["es"]


@pytest.mark.parametrize(("apps", "lang", "code", "details"), [
    ({"nightingale": ["data_ingest", "data_profile", "data_query", "data_transform", "data_export"],
      "writer": ["wh_document_save"]}, "es", "unsupported_worker_app_tool",
     {"app": "nightingale", "unsupported_tools": ["data_profile", "data_transform"],
      "supported_tools": ["data_export", "data_ingest", "data_query"]}),
    ({"other": ["some_tool"]}, "en", "unsupported_worker_app",
     {"app": "other", "requested_tools": ["some_tool"],
      "supported_apps": {"nightingale": ["data_export", "data_ingest", "data_query"],
                         "writer": ["wh_document_save"]}}),
    ({"nightingale": "data_ingest"}, "es", "invalid_worker_app_scope", {}),
])
def test_worker_create_mcp_rejects_bad_apps_before_worker_setup(
        tmp_path, monkeypatch, worker_app_catalog, apps, lang, code, details):
    facet = _facet(tmp_path)
    facet.hub.facets = [facet]
    monkeypatch.setattr(agora_faustus, "launch_service", lambda *_: pytest.fail("checked Faustus health"))
    monkeypatch.setattr(agora_faustus, "launch_worker", lambda *_a, **_kw: pytest.fail("launched a worker"))
    response = call(facet.hub, "hub_agora_console_worker", {
        "action": "create", "leader_id": "faustus", "task": "Synthetic assignment.", "task_id": 23,
        "actor": "codex-fixture", "lang": lang, "file_scope": {"apps": apps},
    })
    assert response["ok"] is False and response["status"] == 400 and response["code"] == code
    assert response["error"] == response["error_i18n"][lang]
    assert {key: response[key] for key in details} == details
    for message in response["error_i18n"].values():
        for field in ("unsupported_tools", "supported_tools", "requested_tools", "supported_apps"):
            assert all(name in message for name in details.get(field, ()))
    assert "worker" not in response and not (tmp_path / "agora-console" / "faustus").exists()
    with facet._db() as db:
        assert db.execute("SELECT COUNT(*) FROM workers").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM activity").fetchone()[0] == 0


def test_catalog_admits_declared_tools_and_reports_unreadable_catalog(tmp_path, worker_app_catalog):
    facet = _facet(tmp_path)
    apps = {"nightingale": ["data_query"], "writer": ["wh_document_save"]}
    assert agora_faustus.validate_worker_apps(facet.hub, {"apps": apps}) == apps

    worker_app_catalog.write_text("_SUPPORTED = load_tools()\n", encoding="utf-8")
    with pytest.raises(agora_faustus.WorkerLaunchError) as rejected:
        agora_faustus.validate_worker_apps(facet.hub, {"apps": apps})
    assert rejected.value.reply("en")["code"] == "worker_app_catalog_unavailable"
    assert agora_faustus.validate_worker_apps(facet.hub, {"apps": {}}) == {}


@pytest.mark.parametrize("diagnostic", [True, False])
def test_failed_worker_receipt_includes_only_current_startup_error(tmp_path, monkeypatch, diagnostic):
    facet = _facet(tmp_path)
    facet.hub.facets = [facet]
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "faustus_run.py").touch()
    facet._provider_cache["faustus"] = {"state": "available", "catalog": [
        {"id": "fixture-model", "model_id": "fixture", "endpoint_id": "fixture", "efforts": ["low"]},
    ]}
    error = "ValueError: Invalid startup scope. / Ámbito de arranque no válido."

    def launch(_config, _command, *, log, **_kwargs):
        stdout = log
        if diagnostic:
            stdout.write("Traceback (most recent call last):\n"
                         '  File "startup.py", line 1, in setup\n'
                         "    raise ValueError(detail)\n"
                         "    ^^^^^^^^^^^^^^^^^^^^^^^^\n"
                         f"{error}\n")
        stdout.write("\nINFO: cleanup complete\n")
        stdout.flush()
        return SimpleNamespace(pid=7, poll=lambda: 1)

    def prepare(agent, _model, _effort, **_kwargs):
        workspace = agora_faustus.new_worker_workspace(facet, agent)
        log_path = agora_faustus.worker_data(facet, agent) / "server.log"
        log_path.write_text("ValueError: previous launch\n", encoding="utf-8")
        return agora_faustus.start_pc(facet, agent, tmp_path, "python-test", "http://models.invalid",
                                     "fixture", file_scope=agora_faustus.file_scope(workspace))

    listener = SimpleNamespace(bind=lambda _: None, getsockname=lambda: ("127.0.0.1", 49152))
    monkeypatch.setattr(agora_faustus.socket, "socket", lambda: nullcontext(listener))
    monkeypatch.setattr(agora_faustus, "launch_worker", launch)
    monkeypatch.setattr("hoard_link.hub.procs.proc_info", lambda _pid: SimpleNamespace(created_at=1))
    monkeypatch.setattr("hoard_link.hub.contract._get", lambda *_: pytest.fail("polled failed child"))
    monkeypatch.setattr(facet, "_prepare_faustus_worker_session", prepare)

    response = call(facet.hub, "hub_agora_console_worker", {
        "action": "create", "leader_id": "faustus", "model": "fixture-model", "effort": "low",
        "actor": "codex-fixture", "task": "Synthetic assignment.",
    })
    assert response["ok"] and response["worker"]["state"] == "failed"
    detail = response["worker"]["detail"]
    assert "PC Faustus exited during startup (1)" in detail and "server.log" in detail
    assert (error in detail) == diagnostic
    assert all(text not in detail for text in ("previous launch", "cleanup complete", "Traceback"))
    with facet._db() as db:
        assert db.execute("SELECT detail FROM workers WHERE id=?", (response["worker"]["id"],)).fetchone()[0] == detail


def test_app_scope_requires_current_order_job_in_launch_space(tmp_path):
    apps = {"nightingale": ["data_ingest"], "writer": ["wh_document_new"]}
    with closing(Agora(tmp_path / "agora.db")) as root:
        actor = "faustus-fixture"
        root.space_create({"id": "estudio", "title": "Studio", "agent": actor})
        agora = root.for_space("estudio")
        console = SimpleNamespace(_agora=lambda: agora, space_id="estudio")
        standalone = agora.task_add({"agent": actor, "title": "Standalone"})["task"]["id"]
        scope = agora_faustus.file_scope(str(tmp_path), {"apps": apps})

        def job(space, title):
            order = space.order_create({"agent": actor, "title": title, "words": title})["order"]
            task = space.plan_set({"agent": actor, "order_id": order["id"], "jobs": [
                {"key": "piece", "title": "Piece"},
            ]})["keys"]["piece"]
            return order, task

        other_order, other_task = job(root, "Other space")
        order, task = job(agora, "Studio order")
        assert order["id"] != other_order["id"]
        for task_id in (None, standalone, other_task):
            with pytest.raises(agora_faustus.WorkerLaunchError) as rejected:
                agora_faustus.production_scope(console, actor, scope, task_id)
            assert rejected.value.code == "worker_order_job_required"
            assert all("hub_agora_plan_set" in text for text in rejected.value.messages.values())

        isolated_scope = agora_faustus.file_scope(str(tmp_path))
        assert agora_faustus.production_scope(console, actor, isolated_scope, standalone)["production"]["order_id"] is None
        production = agora_faustus.production_scope(console, actor, scope, task)["production"]
        assert production == {"space_id": "estudio", "task_id": task, "order_id": order["id"], "agent": actor}

        agora.db.execute("UPDATE agora_order_jobs SET removed=1 WHERE task_id=?", (task,))
        with pytest.raises(agora_faustus.WorkerLaunchError, match="hub_agora_plan_set"):
            agora_faustus.production_scope(console, actor, scope, task)


@pytest.mark.parametrize(("enabled", "error"), [
    (False, "está desactivado"),
    (None, "No se pudo comprobar"),
    (True, "The selected Sparks endpoint is unavailable"),
    ("writer-only", "The selected Sparks endpoint is unavailable"),
])
def test_prepare_checks_declared_modules_before_allocating_workspace(tmp_path, monkeypatch, enabled, error):
    facet = _facet(tmp_path)
    facet.space_id = "estudio"
    facet.hub.agora.for_space = lambda space_id: facet.hub.agora
    calls = []
    monkeypatch.setattr(agora_faustus, "proposed_files", lambda *_: {})
    monkeypatch.setattr(agora_faustus, "production_scope", lambda _, agent, scope, task: scope)
    monkeypatch.setattr(agora_faustus, "new_worker_workspace", lambda *_: pytest.fail("allocated workspace"))

    def call_app(app, tool, *, timeout):
        calls.append((app, tool))
        if enabled is None:
            return {"ok": False}
        return {"ok": True, "result": {"modules": [
            {"id": "data", "enabled": enabled}, {"id": "calculation", "enabled": True},
        ]}}

    facet.hub.call_app = call_app
    monkeypatch.setattr(facet, "_faustus_session_request",
                        lambda *_args, **_kwargs: (calls.append("endpoints") or 200, []))
    apps = {"nightingale": ["data_ingest", "data_export"]} if enabled != "writer-only" else {
        "writer": ["wh_document_new"],
    }

    def prepare():
        return agora_faustus.prepare(facet, "faustus-fixture", {
            "endpoint_id": "fixture", "model_id": "fixture",
        }, "", task_id=23, declared_paths={"apps": apps})

    if enabled is False or enabled is None:
        with pytest.raises(ValueError) as rejected:
            prepare()
        message = str(rejected.value)
        assert all(text in message for text in (error, "Data module", "data_ingest", "data_export"))
    else:
        session, message = prepare()
        assert session is None and error in message
    expected = [] if enabled == "writer-only" else [("nightingale", "nightingale_modules")]
    if enabled is True or enabled == "writer-only":
        expected.append("endpoints")
    assert calls == expected


def test_studio_apprentice_name_can_be_reopened_but_not_used_in_parallel(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    name = agora_faustus.APPRENTICE
    monkeypatch.setattr(facet, "_taken_names", lambda: {name, "faustus-other"})
    assert facet._worker_name_problem("faustus", name)[0] == 409
    facet.space_id = "estudio"
    assert facet._worker_name_problem("faustus", name) == (0, "")
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,agent_id,model,effort,task,state,created_at,updated_at) "
                   "VALUES('worker','faustus',?,'model','','task','starting',1,1)", (name,))
    assert facet._worker_name_problem("faustus", name)[0] == 409
    with facet._db() as db:
        db.execute("UPDATE workers SET state='completed' WHERE id='worker'")
    assert facet._worker_name_problem("faustus", name) == (0, "")
    assert facet._worker_name_problem("faustus", "faustus-other")[0] == 409


def test_tutor_instinct_remembers_own_studio_message_and_returns_undo(tmp_path):
    facet = _facet(tmp_path)
    facet.space_id = "estudio"
    messages = {42: {"author": "tutor", "kind": "comment", "body": "State the view.", "thread_id": 18},
                43: {"author": "tutor", "kind": "comment", "body": "a" * 301, "thread_id": 18}}
    db = SimpleNamespace(one=lambda sql, params: messages.get(params[0]) if "FROM messages m" in sql else None)
    agora = SimpleNamespace(db=db, person_id="person", space_id="estudio")
    agora.for_space = lambda sid: agora
    facet.hub.agora = agora
    call = {"action": "remember", "message_id": 42, "trigger": "When checking a piece"}
    handler = facet.handlers_local()[agora_faustus.TUTOR_TOOL]
    assert handler({**call, "actor": "other"})["status"] == 403
    assert handler({**call, "actor": "tutor", "message_id": 99})["status"] == 404
    assert "300" in handler({**call, "actor": "tutor", "message_id": 43})["error"]
    saved = handler({**call, "actor": "tutor"})
    assert saved["ok"] and saved["agent"] == agora_faustus.APPRENTICE
    assert handler({**call, "actor": "tutor"})["undo"] == saved["undo"]
    lesson, = handler({"action": "list", "actor": "tutor"})["lessons"]
    assert (lesson["action"], lesson["author"], lesson["thread_id"]) == ("State the view.", "tutor", 18)
    assert handler({**saved["undo"]["arguments"], "actor": "other"})["status"] == 403
    assert handler(saved["undo"]["arguments"])["status"] == "undone"
    assert not agora_lessons.list_lessons(facet.hub.config.data_dir)["lessons"]


def test_shared_lesson_routes_withdraw_and_restore_a_legacy_record(tmp_path):
    facet = _facet(tmp_path)
    agora = SimpleNamespace(hub=facet.hub)
    folder = agora_faustus.worker_data(facet, agora_faustus.APPRENTICE) / "instincts" / "agora-tutor"
    folder.mkdir(parents=True)
    lesson = {"author": "tutor", "thread_id": 18, "message_id": 42, "trigger": "When checking",
              "action": "State the view.", "created": 20}
    (folder / "42.json").write_text(json.dumps(lesson), encoding="utf-8")

    def request(operation="", body=None, caller="hub"):
        method = "GET" if body is None else "POST"
        req = Request(method, agora_lessons.ROUTE + operation, {}, body or {}, lambda: caller,
                      lambda: caller == "hub")
        return (AgoraFacet.get if body is None else AgoraFacet.post)(agora, req)

    assert request(caller=None)["status"] == 401
    assert request()["lessons"] == [lesson]
    assert request("/withdraw", {"message_id": 42}, caller=None)["status"] == 401
    withdrawal = request("/withdraw", {"message_id": 42})
    assert withdrawal["undo"] and not request()["lessons"]
    assert request("/withdraw", {"message_id": 42}) == withdrawal
    assert request("/undo", {"token": withdrawal["undo"]})["ok"]
    assert request()["lessons"] == [lesson]
    assert request("/undo", {"token": withdrawal["undo"]})["status"] == 409


def test_resuming_apprentice_reactivates_the_exact_saved_binding(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    binding = {"id": "previous", "actor": agora_faustus.APPRENTICE, "active": False, "revision": 2,
               "space_id": "estudio", "connector_id": "agora", "operations": ["poll"], "thread_ids": [1],
               "resources": [], "repos": []}
    calls = []

    def request(method, path, fields=None, *, base_url=""):
        assert path == "/api/coordination/previous-chat" and base_url == "http://127.0.0.1:58200"
        calls.append((method, fields))
        return 200, {"binding": binding if method == "GET" else {**binding, "active": True}}

    monkeypatch.setattr(facet, "_faustus_session_request", request)
    agora_faustus.reactivate_apprentice_binding(facet, "http://127.0.0.1:58200", "previous-chat")
    assert calls == [("GET", None), ("PUT", {key: value for key, value in binding.items() if key != "revision"}
                                             | {"active": True, "expected_revision": 2})]


def test_placed_session_request_uses_spark_address(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    monkeypatch.setattr(agora_faustus, "service", lambda hub: {
        "remote": True, "reachable": True, "url": "https://spark.example", "body": {"service": "faustus"}})
    requests = []
    monkeypatch.setattr("hoard_link.hub.contract._get", lambda url, token, timeout: (
        requests.append(url) or (200, {"id": "session"})))
    assert facet._faustus_session_request("GET", "/api/projects")[0] == 200
    assert requests == ["https://spark.example/api/projects"]


def test_stop_request_sends_native_run_identity_and_work_scope(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    requests = []
    def open_request(request, timeout):
        requests.append(request)
        return nullcontext(SimpleNamespace(status=200, read=lambda limit: b'{"stopped":true}'))
    monkeypatch.setattr("urllib.request.build_opener", lambda *args:
                        SimpleNamespace(open=open_request))
    result = facet._faustus_session_request("POST", "/api/chat/stop/child", {"scope": "work"},
                                           base_url="http://127.0.0.1:58200", expected_run_id="run-1")
    assert result == (200, {"stopped": True})
    assert requests[0].headers["X-odysseus-run-id"] == "run-1"
    assert requests[0].headers["Content-type"] == "application/json"
    assert requests[0].data == b'{"scope": "work"}'


@pytest.mark.parametrize("connector_id", ["agora", "existing-hub-connector"])
@pytest.mark.parametrize("key_status", ["open", "matched", "missing", "mismatched", "no-fingerprint"])
def test_pc_workspace_launches_headless_and_binds_own_identity(tmp_path, monkeypatch, connector_id, key_status):
    facet = _facet(tmp_path)
    key = "synthetic-key"
    facet.hub.placement = object()
    key_reads = []

    def read_key(root, python, endpoint_id, base_url, *, placement):
        key_reads.append((endpoint_id, base_url, placement))
        return {"missing": "", "mismatched": "old-key"}.get(key_status, key)

    monkeypatch.setattr(agora_faustus, "read_endpoint_key", read_key)
    facet.hub.agora.space_store = SimpleNamespace(get=lambda sid: {"workspace": str(tmp_path)})
    monkeypatch.setattr(agora_faustus, "service", lambda hub: {
        "remote": True, "reachable": True, "url": "https://spark.example"})
    runtime = {"url": "http://127.0.0.1:58200"}
    starts = []
    monkeypatch.setattr(agora_faustus, "start_pc",
                        lambda *args, **kwargs: starts.append((args, kwargs)) or runtime)
    calls = []

    def request(method, path, fields=None, *, base_url=""):
        calls.append((method, path, fields, base_url))
        if path == "/api/model-endpoints":
            fingerprint = None if key_status == "no-fingerprint" else hashlib.sha256(key.encode()).hexdigest()[:8]
            return 200, [
                {"id": "other", "is_enabled": True, "base_url": "http://model.example/v1", "has_key": True},
                {"id": "sparks", "is_enabled": True, "base_url": "http://model.example/v1",
                 "has_key": key_status != "open", "api_key_fingerprint": fingerprint},
            ]
        assert base_url == runtime["url"]
        if path == "/api/projects":
            return (200, []) if method == "GET" else (200, {"id": "project"})
        if path == "/api/mcp/servers":
            return 200, [{"id": connector_id, "name": "Hoard Hub", "status": "connected",
                          "args": ["-m", "hoard_link.hub.mcp"]}]
        if path == "/api/session":
            return 200, {"id": "child", "model": "deepseek-v4.1-flash"}
        if path == "/api/session/child":
            return 200, {"reasoning_effort": "high"}
        if path == "/api/coordination/child":
            return 200, {"binding": {"actor": fields["actor"], "project_id": "project"}}
        pytest.fail(path)

    monkeypatch.setattr(facet, "_faustus_session_request", request)
    result, error = agora_faustus.prepare(facet, "faustus-qa", {
        "endpoint_id": "sparks", "model_id": "deepseek-v4.1-flash"}, "high")
    assert key_reads == ([] if key_status == "open" else [
        ("sparks", "http://model.example/v1", facet.hub.placement)])
    if key_status in ("missing", "mismatched", "no-fingerprint"):
        assert result is None and "Added Models" in error and "Modelos añadidos" in error
        assert key not in error and "old-key" not in error
        assert starts == [] and len(calls) == 1
        return
    workspace = Path(result["workspace"])
    assert not error and workspace.parent == agora_faustus.worker_data(facet, "faustus-qa") / "workspaces"
    assert workspace != tmp_path and not list(workspace.iterdir())
    assert result["url"] == runtime["url"] and result["runtime"] is runtime
    args, kwargs = starts[0]
    assert args[-2:] == ("http://model.example/v1", "deepseek-v4.1-flash")
    assert kwargs == {"api_key": key if key_status == "matched" else "",
                      "file_scope": agora_faustus.file_scope(str(workspace))}
    creation = next(row for row in calls if row[1] == "/api/session")
    assert creation[2]["endpoint_id"] == "headless"
    binding = next(row[2] for row in calls if row[1] == "/api/coordination/child")
    assert binding["actor"] == "faustus-qa" and binding["space_id"] == "ecosystem"
    assert binding["connector_id"] == connector_id
    assert calls[0][3] == "https://spark.example"


@pytest.mark.parametrize("resume", [False, True])
@pytest.mark.parametrize("space", ["ecosystem", "estudio"])
def test_pc_runtime_installs_key_privately_and_preserves_it_on_resume(tmp_path, monkeypatch, resume, space):
    facet = _facet(tmp_path)
    facet.space_id = space
    key = "synthetic-key"
    launches = []
    requests = []
    process = SimpleNamespace(pid=1, poll=lambda: None)

    def popen(command, **kwargs):
        launches.append((command, kwargs["env"]))
        return process

    def request(method, path, fields=None, *, base_url=""):
        assert base_url.startswith("http://127.0.0.1:")
        requests.append((method, path, fields))
        if method == "PATCH":
            return 200, {"id": "headless", "is_enabled": True}
        return 200, [{"id": "agora", "status": "connected"}]

    monkeypatch.setattr(agora_faustus.subprocess, "Popen", popen)
    monkeypatch.setattr("hoard_link.hub.procs.proc_info", lambda pid: SimpleNamespace(created_at=1))
    monkeypatch.setattr("hoard_link.hub.contract._get", lambda *args: (200, {"service": "faustus"}))
    monkeypatch.setattr(facet, "_faustus_session_request", request)
    workspace = agora_faustus.new_worker_workspace(facet, "faustus-qa")
    custom_token = str(tmp_path / "fixture-connection.dat")
    facet.hub.apps = [SimpleNamespace(token_file=custom_token)]
    monkeypatch.setenv("FAUSTUS_AGORA_WORKER_TASK_THREAD", "999")
    monkeypatch.setenv("HOARD_WORKER_APP_SCOPE", '{"unrelated": ["do_not_inherit"]}')
    apps = {"vitruvius": ["app_project_create"]} if space == "estudio" else {}
    budget = 0 if resume else 7
    scope = agora_faustus.file_scope(workspace, {"apps": apps, "read_budget": budget})
    thread_id = None
    if space == "estudio":
        scope["production"] = {"space_id": space, "task_id": 74, "order_id": 6, "agent": "faustus-qa"}

        def task_thread(sql, params):
            assert "WHERE id=? AND space_id=?" in sql and params == (74, space)
            return {"thread_id": 120}

        monkeypatch.setattr(facet, "_agora", lambda: SimpleNamespace(db=SimpleNamespace(one=task_thread)))
        thread_id = "120"

    runtime = agora_faustus.start_pc(facet, "faustus-qa", tmp_path, "python", "http://models.example/v1",
                                     "model", file_scope=scope,
                                     api_key="" if resume else key, resume=resume)
    command, env = launches[0]
    assert env["FAUSTUS_AGORA_WORKER_SPACE"] == space
    assert json.loads(env.get("HOARD_WORKER_APP_SCOPE", "{}")) == apps
    assert ("HOARD_WORKER_APP_SCOPE" in env) == bool(apps)
    assert env["HOARD_WORKER_ORDER_TASK"] == ("74" if space == "estudio" else "0")
    assert env.get("FAUSTUS_AGORA_WORKER_TASK_THREAD") == thread_id
    assert custom_token in json.loads(env["FAUSTUS_AGORA_PROTECTED_PATHS"])
    assert ("--agora-studio" in command) == (space == "estudio")
    assert json.loads(command[command.index("--agora-file-scope") + 1]) == runtime["file_scope"]
    assert runtime["file_scope"]["read_budget"] == budget
    assert json.loads(command[command.index("--settings") + 1]) == {"tool_approval_mode": "auto"}
    assert runtime["tool_approval_mode"] == "auto"
    assert command[command.index("--endpoint-url") + 1] == ("" if resume else "http://models.example/v1")
    assert command[command.index("--api-key") + 1] == ""
    assert key not in repr(launches) and key not in repr(runtime)
    assert requests == [("GET", "/api/mcp/servers", None)] + (
        [] if resume else [("PATCH", "/api/model-endpoints/headless", {"api_key": key})])


def test_read_only_store_selects_exact_encrypted_endpoint(tmp_path):
    fernet = pytest.importorskip("cryptography.fernet").Fernet
    key_file = tmp_path / ".app_key"
    key_file.write_bytes(fernet.generate_key())
    box = fernet(key_file.read_bytes())
    database = tmp_path / "app.db"
    url = "http://models.example/v1"
    with sqlite3.connect(database) as store:
        store.execute("CREATE TABLE model_endpoints (id, base_url, is_enabled, api_key)")
        store.executemany("INSERT INTO model_endpoints VALUES (?, ?, ?, ?)", [
            ("other", url, 1, "enc:" + box.encrypt(b"other-key").decode()),
            ("selected", url, 1, "enc:" + box.encrypt(b"synthetic-key").decode()),
            ("legacy", url, 1, "unencrypted-key"),
            ("disabled", url, 0, "enc:" + box.encrypt(b"disabled-key").decode()),
        ])
    before = database.read_bytes()
    assert faustus_endpoint_key._read_key(database, key_file, "selected", url) == "synthetic-key"
    assert faustus_endpoint_key._read_key(database, key_file, "selected", url + "/changed") == ""
    for endpoint in ("missing", "legacy", "disabled"):
        assert faustus_endpoint_key._read_key(database, key_file, endpoint, url) == ""
    missing_key = tmp_path / "absent-key"
    assert faustus_endpoint_key._read_key(database, missing_key, "selected", url) == ""
    assert not missing_key.exists()
    assert database.read_bytes() == before


def test_key_reader_uses_placement_ssh_and_drops_failure_output(tmp_path):
    from hoard_link.hub.placement import PlacementError

    key = "synthetic-key"
    calls = []

    def ssh(command, *, input, timeout):
        calls.append(command)
        assert key not in command and key not in input
        assert "SELECT api_key FROM model_endpoints" in input
        if len(calls) == 1:
            return json.dumps(key)
        raise PlacementError(key)

    placement = SimpleNamespace(_ssh=ssh)
    url = "http://models.example/v1"
    assert faustus_endpoint_key.read_endpoint_key(tmp_path, "python", "selected", url, placement=placement) == key
    assert faustus_endpoint_key.read_endpoint_key(tmp_path, "python", "selected", url, placement=placement) == ""
    assert all(cmd.endswith(" - selected " + url) for cmd in calls)


def test_headless_endpoint_credential_patch_uses_json(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    requests = []

    def open_request(request, timeout):
        requests.append(request)
        return nullcontext(SimpleNamespace(status=200, read=lambda limit: b'{"id":"headless","is_enabled":true}'))

    monkeypatch.setattr("urllib.request.build_opener", lambda *args: SimpleNamespace(open=open_request))
    result = facet._faustus_session_request("PATCH", "/api/model-endpoints/headless", {"api_key": "synthetic-key"},
                                           base_url="http://127.0.0.1:58200")
    assert result == (200, {"id": "headless", "is_enabled": True})
    assert requests[0].headers["Content-type"] == "application/json"
    assert json.loads(requests[0].data) == {"api_key": "synthetic-key"}


def test_stop_targets_recorded_instance_even_after_placement_changes(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    facet._processes["worker"] = SimpleNamespace(pid=None)
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,model,effort,task,state,session_id,faustus_url,created_at,updated_at) "
                   "VALUES('worker','faustus','model','','task','running','child','http://127.0.0.1:58200',1,1)")
    calls = []
    def request(*args, **kwargs):
        calls.append((args, kwargs))
        return (200, {"runs": {"child": "run-1"}}) if args[0] == "GET" else (200, {"stopped": True})
    monkeypatch.setattr(facet, "_faustus_session_request", request)
    result = facet.worker({"action": "stop", "worker_id": "worker"})
    assert result["ok"] and result["state"] == "stopping"
    assert calls == [(("GET", "/api/chat/activity"), {"base_url": "http://127.0.0.1:58200"}),
                     (("POST", "/api/chat/stop/child", {"scope": "work"}),
                      {"base_url": "http://127.0.0.1:58200", "expected_run_id": "run-1"})]
    assert facet._worker_rows()[0]["state"] == "stopping"


def test_recovered_worker_stop_settles_without_a_runner_monitor(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,model,effort,task,state,session_id,faustus_url,created_at,updated_at) "
                   "VALUES('worker','faustus','model','','task','unknown','child','http://127.0.0.1:58200',1,1)")
    monkeypatch.setattr(facet, "_faustus_session_request", lambda *args, **kwargs:
                        (200, {"runs": {"child": "run-1"}}) if args[0] == "GET" else (200, {"stopped": True}))
    assert facet.worker({"action": "stop", "worker_id": "worker"})["state"] == "stopped"


def test_running_receipt_reports_real_tool_progress(tmp_path):
    facet = _facet(tmp_path)
    log = tmp_path / "worker.jsonl"
    log.write_text('{"type":"tool_output","tool":"agora_write","exit_code":0}\n', encoding="utf-8")
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,model,effort,task,state,log_path,created_at,updated_at) "
                   "VALUES('worker','faustus','model','','task','running',?,1,1)", (str(log),))
    row = facet._worker_rows()[0]
    assert row["tool_success_count"] == 1 and row["tool_failure_count"] == 0
    assert row["updated_at"] == log.stat().st_mtime


def test_cancelled_runner_reports_stopped_outcome(tmp_path):
    facet = _facet(tmp_path)
    log = tmp_path / "worker.jsonl"
    log.write_text('{"type":"run_summary","session":"child","stop":"cancelled","text":""}\n', encoding="utf-8")
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,model,effort,task,state,log_path,created_at,updated_at) "
                   "VALUES('worker','faustus','model','','task','stopping',?,1,1)", (str(log),))
    facet._monitor_worker("worker", SimpleNamespace(wait=lambda: 1), tmp_path / "result.txt")
    row = facet._worker_rows()[0]
    assert row["state"] == "stopped" and row["outcome"] == "cancelled"
    assert row["process_exit_code"] == 1 and "turno detenido" in row["detail"]


def test_restart_during_cancellation_reports_unknown(tmp_path):
    facet = _facet(tmp_path)
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,model,effort,task,state,created_at,updated_at) "
                   "VALUES('worker','faustus','model','','task','stopping',1,1)")
    facet._reconcile_workers()
    assert facet._worker_rows()[0]["state"] == "unknown"


def test_unconfirmed_stop_does_not_claim_cancellation(tmp_path, monkeypatch):
    facet = _facet(tmp_path)
    with facet._db() as db:
        db.execute("INSERT INTO workers(id,parent_id,model,effort,task,state,session_id,faustus_url,created_at,updated_at) "
                   "VALUES('worker','faustus','model','','task','running','child','http://127.0.0.1:58200',1,1)")
    monkeypatch.setattr(facet, "_faustus_session_request", lambda *args, **kwargs:
                        (200, {"runs": {"child": "run-1"}}) if args[0] == "GET" else (200, {"stopped": False}))
    assert facet.worker({"action": "stop", "worker_id": "worker"})["ok"] is False
    assert facet._worker_rows()[0]["state"] == "running"


def test_proposes_only_the_job_inputs_and_kept_snapshots(tmp_path):
    from hoard_link.hub.agora import Agora

    facet = _facet(tmp_path)
    facet.space_id = "estudio"
    source = tmp_path / "assets"
    source.mkdir()
    file = source / "brief.txt"
    file.write_text("a brief", encoding="utf-8")
    another = source / "another.txt"
    another.write_text("unrelated", encoding="utf-8")
    store = Agora(tmp_path / "agora.db")
    try:
        store.space_create({"agent": "codex-qa", "id": "estudio", "title": "Studio"})
        view = store.for_space("estudio")
        facet.hub.agora = view
        order = view.order_create({"agent": "codex-qa", "title": "Public QA", "words": "Read the input"})["order"]
        first = view.piece_add({"agent": "codex-qa", "order_id": order["id"], "title": "Input",
                               "kind": "text", "path": str(file)})["piece"]
        second = view.piece_add({"agent": "codex-qa", "order_id": order["id"], "title": "Unrelated",
                                "kind": "text", "path": str(another)})["piece"]
        tid = view.plan_set({"agent": "codex-qa", "order_id": order["id"], "jobs": [
            {"key": "check", "title": "Check the brief", "inputs": [first["id"]]}]})["keys"]["check"]
        reply = facet.worker({"action": "propose_files", "task_id": tid})
        assert reply["ok"]
        scope = reply["file_scope"]
        assert [Path(p).read_text(encoding="utf-8") for p in scope["read_files"]] == ["a brief"]
        assert not scope["read_paths"] and scope["asset_folders"] == [str(source)]
        assert str(another) not in scope["read_files"]
        assert facet.worker({"action": "propose_files", "task_id": tid + 100})["status"] == 400
        assert facet.worker({"action": "propose_files", "task_id": True})["status"] == 400
        assert first["id"] != second["id"]
    finally:
        store.close()


def test_validates_separate_file_grants(tmp_path):
    read = tmp_path / "assets"
    write = tmp_path / "output"
    scope = agora_faustus.file_scope(str(tmp_path), {"read_paths": [str(read), str(read)],
                                                     "write_paths": [str(write)]})
    assert scope == {"workspace": str(tmp_path), "read_paths": [str(read)], "write_paths": [str(write)], "read_files": []}
    for invalid in ({"read_paths": "assets"}, {"write_paths": ["relative"]},
                    {"workspace": str(tmp_path)}, {"write_paths": [str(tmp_path.anchor)]}):
        with pytest.raises(ValueError):
            agora_faustus.file_scope(str(tmp_path), invalid)


@pytest.mark.parametrize("invalid", [False, -1, "15", None])
def test_invalid_worker_read_budget_is_rejected_at_launch(tmp_path, invalid):
    with pytest.raises(ValueError, match="read_budget"):
        agora_faustus.file_scope(str(tmp_path), {"read_budget": invalid})


def test_dedicated_workspaces_are_empty_and_distinct_for_the_same_agent(tmp_path):
    facet = _facet(tmp_path)
    agent = agora_faustus.APPRENTICE
    first = Path(agora_faustus.new_worker_workspace(facet, agent))
    (first / "note.txt").write_text("fixture", encoding="utf-8")
    second = Path(agora_faustus.new_worker_workspace(facet, agent))
    assert first != second and not list(second.iterdir())
    assert agora_faustus.owns_worker_workspace(facet, agent, str(first))
    assert not agora_faustus.owns_worker_workspace(facet, "other", str(first))
    assert not agora_faustus.owns_worker_workspace(facet, agent, str(tmp_path))
