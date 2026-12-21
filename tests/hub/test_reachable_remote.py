"""Tool calls and catalogues reach an app where it runs: on a Spark (Â«Ejecutar enÂ») that is its published address."""
from types import SimpleNamespace

from hoard_link.hub.core import Hub
from hoard_link.hub.registry import App


class _Placement:
    def __init__(self, remote):
        self.remote = remote

    def remote_app(self, app_id):
        return self.remote.get(app_id)


def _hub(placement):
    hub = SimpleNamespace(placement=placement)
    hub._on_spark = lambda app: Hub._on_spark(hub, app)
    return hub


def _app(app_id="prometheus", url="http://127.0.0.1:5205"):
    return App(id=app_id, name=app_id, purpose="", folder=".", url=url, health_path="/api/health", expect_service=None)


def test_remote_app_uses_its_published_address():
    hub = _hub(_Placement({"prometheus": {"url": "https://spark3.example.ts.net:5205/", "state": "running"}}))
    moved = Hub.reachable(hub, _app())
    assert moved.url == "https://spark3.example.ts.net:5205"
    assert moved.id == "prometheus"


def test_local_app_keeps_its_own_address():
    hub = _hub(_Placement({}))
    app = _app("coase", "http://127.0.0.1:5219")
    assert Hub.reachable(hub, app) is app


def test_placement_errors_leave_the_app_alone():
    class Broken:
        def remote_app(self, app_id):
            raise RuntimeError("state unreadable")
    app = _app()
    assert Hub.reachable(_hub(Broken()), app) is app
