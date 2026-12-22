"""A line between a browser and an app that a test can cut."""
from __future__ import annotations

import socket
import threading


class Line:
    """What stands between the browser and the app: it can be down, or cut after some bytes of an answer."""

    def __init__(self, to: int, port: int = 0):
        self.to, self.up, self.cut_after = to, True, 0
        self.sock = socket.create_server(("127.0.0.1", port))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                near, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._talk, args=(near,), daemon=True).start()

    def _talk(self, near):
        if not self.up:
            near.close()
            return
        far = socket.create_connection(("127.0.0.1", self.to))

        def there():
            try:
                while data := near.recv(65536):
                    if not self.up:
                        break
                    far.sendall(data)
            except OSError:
                pass
            for s in (near, far):
                s.close()

        threading.Thread(target=there, daemon=True).start()
        sent = 0
        try:
            while data := far.recv(65536):
                if not self.up:
                    break
                near.sendall(data)
                sent += len(data)
                if self.cut_after and sent > self.cut_after:
                    break
        except OSError:
            pass
        for s in (near, far):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()
