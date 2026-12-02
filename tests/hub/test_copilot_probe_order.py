from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Event

from tests.hub.test_copilot_settings import CAPABILITIES, SELECT, SETTINGS, Upstream, address, serve_hub, settings_url
from tests.test_copilot_stdlib import serve


def test_slow_superseded_hub_probe_cannot_replace_newer_success(tmp_path):
    with serve(Upstream) as upstream, serve_hub(tmp_path, address(upstream)) as (hub, server):
        current = address(upstream)
        obsolete = "http://127.0.0.1:1"
        expected = current + SETTINGS
        assert settings_url(server, SELECT) == expected

        entered, release, started_or_cached = Event(), Event(), Event()

        class Response(BytesIO):
            status = 200

        def open_probe(request, *, timeout):
            if request.full_url == obsolete + CAPABILITIES:
                entered.set()
                started_or_cached.set()
                assert release.wait(5)
            else:
                assert request.full_url == current + CAPABILITIES
            return Response(b'{"contract_version":"fixture"}')

        # On the older host a warm GET reuses the publication instead of starting another probe.
        if hasattr(hub, "copilot_host"):
            hub.copilot_host._opener.open = open_probe
        hub.copilot.urls = [obsolete]
        with ThreadPoolExecutor(1) as pool:
            slow = pool.submit(settings_url, server, SELECT)
            slow.add_done_callback(lambda _: started_or_cached.set())
            try:
                assert started_or_cached.wait(3)
                if entered.is_set():
                    hub.copilot.urls = [current]
                    assert settings_url(server, SELECT) == expected
            finally:
                release.set()
            slow.result(timeout=3)

        assert settings_url(server) == expected
