"""The two doors a phone uses, with a stand-in for the private-network client and a real listener."""
import json
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler

from hoard_link import phone


class Client:
    def __init__(self, state="Running", refuse=""):
        self.state, self.refuse, self.web, self.funnel, self.calls = state, refuse, {}, {}, []

    def __call__(self, args, timeout):
        self.calls.append(args)
        if args == ["status", "--json"]:
            return 0, "# note\n" + json.dumps({"BackendState": self.state, "Self": {"DNSName": "PC.tail1.ts.net."}})
        if args == ["serve", "status", "--json"]:
            return 0, json.dumps({"Web": self.web, "AllowFunnel": self.funnel})
        port = next(a for a in args if a.startswith("--https=")).split("=")[1]
        if args[-1] == "off":
            self.web.pop(f"pc.tail1.ts.net:{port}")
        elif self.refuse:
            return 1, self.refuse
        else:
            self.web[f"pc.tail1.ts.net:{port}"] = {"Handlers": {"/": {"Proxy": args[-1]}}}
        return 0, ""


def test_publish_and_withdraw_touch_only_this_app():
    client = Client()
    client.web["pc.tail1.ts.net:443"] = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:7000"}}}
    assert phone.private_network(5196, run=client)["published"] is False
    opened = phone.publish(5196, run=client)
    assert (opened["published"], opened["url"], opened["public"]) == (True, "https://pc.tail1.ts.net:5196", False)
    assert not any("funnel" in part for call in client.calls for part in call)
    client.funnel["pc.tail1.ts.net:5196"] = True
    assert phone.private_network(5196, run=client)["public"] is True
    assert phone.withdraw(5196, run=client)["published"] is False
    assert list(client.web) == ["pc.tail1.ts.net:443"]


def test_the_door_of_the_hub_is_already_the_address_of_the_app():
    client = Client()
    client.web["pc.tail1.ts.net:5196"] = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:25196"}}}      # the whole computer, open to the phone
    found = phone.publish(5196, run=client)
    assert (found["published"], found["url"], found["door"]) == (True, "https://pc.tail1.ts.net:5196", True)
    assert phone.withdraw(5196, run=client)["published"] is True and list(client.web) == ["pc.tail1.ts.net:5196"]
    assert not any(call[0] == "serve" and call[1] != "status" for call in client.calls)


def test_what_is_missing_is_said():
    assert phone.private_network(5196, run=lambda args, timeout: (127, ""))["state"] == "missing"
    assert phone.publish(5196, run=Client(state="Stopped"))["state"] == "off"
    refused = phone.publish(5196, run=Client(refuse="HTTPS is off. Enable it at https://login.tailscale.com/f/serve?node=1"))
    assert refused["published"] is False and refused["enable_url"].endswith("node=1") and refused["error"]


def test_home_listener_opens_moves_and_closes():
    class Page(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"here")

        def log_message(self, *args):
            pass

    listener = phone.HomeListener(Page, host="127.0.0.1")
    assert listener.start(0) and listener.running
    url = f"http://127.0.0.1:{listener.port}/"
    assert urllib.request.urlopen(url, timeout=5).read() == b"here"
    other = phone.HomeListener(Page, host="127.0.0.1")
    if not other.start(listener.port):                       # some systems let two sockets share a port
        assert other.error and not other.running
    other.stop()
    listener.stop()
    try:
        urllib.request.urlopen(url, timeout=2)
        raise AssertionError("still open")
    except urllib.error.URLError:
        pass


def test_only_devices_at_home():
    assert all(map(phone.is_home_peer, ("127.0.0.1", "192.168.1.9", "10.0.0.2", "100.100.3.4", "fe80::1%3", "::ffff:192.168.1.9")))
    assert not any(map(phone.is_home_peer, ("8.8.8.8", "::ffff:8.8.8.8", "2a00::1", "", "x")))
