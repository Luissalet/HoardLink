"""A serving test Hub for the restore end-to-end test (tests/hub/test_app_restore_e2e.py).

Run as ``python restore_e2e_hub.py <port> <data dir> <apps root>``. It builds the Hub the way the tests do (its own
port, data folder and app folder, no Faustus, no jobs, no background facets) and then serves it the way
``python -m hoard_link.hub`` does: the HTTP server plus the keep-alive watch, whose boot pass seeds the remembered
apps and runs the restore. It is not the live Hub and never touches the live Hub's data.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def main(argv: list[str]) -> int:
    port, data_dir, root = int(argv[0]), argv[1], argv[2]
    os.environ.setdefault("HOARD_HUB_AUTO_RULES", "0")
    os.environ.setdefault("HOARD_AGENT_WATCH_HOME", os.path.join(data_dir, "no-home"))
    from hoard_link.hub import facets
    from hoard_link.hub.config import HubConfig
    from hoard_link.hub.core import Hub
    from hoard_link.hub.server import make_server

    facets.start_all = lambda *_: None          # mail, Agora, jobs...: nothing of the live family is started
    cfg = HubConfig(port=port, data_dir=data_dir, roots=[root], icon_dirs=[], faustus_urls=[], jobs_enabled=False)
    # The settings the page saves (hub.json "apps"), read back as HubConfig.load does for the real Hub.
    saved = Path(data_dir) / "hub.json"
    if saved.is_file():
        import json

        apps = json.loads(saved.read_text(encoding="utf-8-sig")).get("apps")
        cfg.apps = apps if isinstance(apps, dict) else {}
    hub = Hub(cfg, gpu_fn=lambda: [])
    server = make_server(hub)
    threading.Thread(target=server.serve_forever, name="restore-e2e-http", daemon=True).start()
    keepalive = hub.facet("keepalive")
    if keepalive is None or not keepalive.serve():
        print("keep-alive watch did not start", file=sys.stderr)
        return 2
    print(f"test hub at {cfg.url}", flush=True)
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
