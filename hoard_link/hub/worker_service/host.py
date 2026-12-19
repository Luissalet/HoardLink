"""SCM entry point and the same server in an explicit ordinary-process fixture."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
from functools import partial
import logging
from threading import Event

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import pipe_windows as pipe
from .delegation_store import DelegationStore, UserDPAPI
from .protocol import ProtocolError, serve_request
from .runtime import WorkerService, checked_path, load_policy
from .windows_launch import ADVAPI, identity, launch, require_service_identity

SERVICE_NAME = "HoardAgoraWorker"
log = logging.getLogger(__name__)


@contextmanager
def service(config, *, fixture=False):
    policy = load_policy(config)
    if policy.get("fixture", False) is not fixture:
        raise ProtocolError("incorrect_service_mode")
    if fixture:
        observed = identity()
        if observed["user_sid"] != policy["service_sid"] or policy["hub_sid"] != observed["user_sid"]:
            raise ProtocolError("fixture_sid_mismatch")
    else:
        observed = require_service_identity(policy["service_sid"])
    key_file = checked_path(policy["public_key"], directory=False)
    key = Ed25519PublicKey.from_public_bytes(key_file.read_bytes())
    delegation = None
    probes = {}
    install_id = policy.get("pilot_installation_id")
    if install_id is not None:
        if fixture:
            raise ProtocolError("pilot_grant_channel_requires_scm")
        from .acl_check import access_receipt
        from .console_check import invoke
        from .provider_check import provider_receipt

        delegation = DelegationStore(policy["control"], install_id, policy["service_sid"], observed, UserDPAPI())
        probes = {"console_canary": partial(invoke, policy, observed),
                  "acl_canary": partial(access_receipt, policy, observed),
                  "provider_canary": partial(provider_receipt, policy, observed)}
    with pipe.server(policy["pipe"], policy["service_sid"], policy["hub_sid"], fixture=fixture) as listener:
        reactor = WorkerService(policy, partial(launch, policy=policy, fixture=fixture), identity=observed,
                                delegation=delegation, probes=probes)
        try:
            def serve(stopping):
                while not stopping.is_set():
                    try:
                        with pipe.connection(listener) as channel:
                            serve_request(channel, key, reactor.dispatch)
                            channel.receive()  # Client acknowledges the receipt before pipe reuse.
                    except TimeoutError:
                        pass
                    except OSError as exc:
                        if getattr(exc, "winerror", None) not in (109, 232, 233, 234, 995, 536):
                            log.warning("worker service pipe request failed (%s)", type(exc).__name__)

            yield observed, serve
        finally:
            reactor.close()


SERVICE_MAIN = c.WINFUNCTYPE(None, w.DWORD, c.POINTER(w.LPWSTR))
HANDLER = c.WINFUNCTYPE(w.DWORD, w.DWORD, w.DWORD, c.c_void_p, c.c_void_p)


class ServiceTableEntry(c.Structure):
    _fields_ = [("name", w.LPWSTR), ("entry", SERVICE_MAIN)]


class ServiceStatus(c.Structure):
    _fields_ = [("type", w.DWORD), ("state", w.DWORD), ("controls", w.DWORD), ("exit", w.DWORD),
                ("specific", w.DWORD), ("checkpoint", w.DWORD), ("wait_hint", w.DWORD)]


register_handler = pipe.api("RegisterServiceCtrlHandlerExW", w.HANDLE, w.LPCWSTR, HANDLER, c.c_void_p,
                            library=ADVAPI)
report = pipe.api("SetServiceStatus", w.BOOL, w.HANDLE, c.POINTER(ServiceStatus), library=ADVAPI)
dispatcher = pipe.api("StartServiceCtrlDispatcherW", w.BOOL, c.POINTER(ServiceTableEntry), library=ADVAPI)


def run_scm(config):
    """Only SCM can enter the service callback; there is no console fallback."""
    stopping = Event()
    failure = []

    @HANDLER
    def on_control(control, _event_type, _event_data, _context):
        if control in (1, 5):  # STOP, SHUTDOWN
            stopping.set()
        return 0 if control in (1, 4, 5) else 120

    @SERVICE_MAIN
    def main(_argc, _argv):
        status_handle = register_handler(SERVICE_NAME, on_control, None)
        if not status_handle:
            failure.append(OSError("could_not_register_worker_service"))
            return

        def state(value, *, error=0, pending=False, controls=0):
            status = ServiceStatus(16, value, controls, error, 0, int(pending), 8000 if pending else 0)
            pipe.check(report(status_handle, c.byref(status)))

        try:
            state(2, pending=True)
            with service(config) as (_, serve):
                state(4, controls=5)
                serve(stopping)
                state(3, pending=True)
            state(1)
        except Exception as exc:
            failure.append(exc)
            report(status_handle, c.byref(ServiceStatus(16, 1, 0, 1064, 0, 0, 0)))

    table = (ServiceTableEntry * 2)(ServiceTableEntry(SERVICE_NAME, main), ServiceTableEntry())
    pipe.check(dispatcher(table))
    if failure:
        raise RuntimeError("worker_service_failed") from failure[0]
