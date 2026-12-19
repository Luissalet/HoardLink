"""SCM operations for the one worker service, with exact command ownership."""

from __future__ import annotations

from contextlib import contextmanager
from subprocess import list2cmdline
from time import monotonic, sleep

from .protocol import ProtocolError

SERVICE_NAME = "HoardAgoraWorker"
DISPLAY_NAME = "Hoard Hub Agora Worker"


def image_path(executable, policy):
    return list2cmdline([str(executable), "service", "--config", str(policy)])


class ServiceControl:
    def __init__(self, executable, policy, account=r".\HoardAgoraWorker"):
        self.command = image_path(executable, policy)
        self.account = account

    @contextmanager
    def handles(self, access, *, absent=False):
        import pywintypes
        import win32service as api

        manager = api.OpenSCManager(None, None, api.SC_MANAGER_CONNECT)
        try:
            try:
                service = api.OpenService(manager, SERVICE_NAME, access | api.SERVICE_QUERY_CONFIG)
            except pywintypes.error as exc:
                if absent and exc.winerror == 1060:
                    yield None, api
                    return
                raise
            try:
                config = api.QueryServiceConfig(service)
                if config[3] != self.command or config[7].casefold() != self.account.casefold():
                    raise ProtocolError("unowned_scm_service")
                yield service, api
            finally:
                api.CloseServiceHandle(service)
        finally:
            api.CloseServiceHandle(manager)

    def register(self, password, hub_sid):
        import win32security
        import win32service as api

        manager = api.OpenSCManager(None, None, api.SC_MANAGER_CREATE_SERVICE)
        try:
            registered = api.CreateService(
                manager, SERVICE_NAME, DISPLAY_NAME, api.SERVICE_ALL_ACCESS,
                api.SERVICE_WIN32_OWN_PROCESS, api.SERVICE_DEMAND_START, api.SERVICE_ERROR_NORMAL,
                self.command, None, 0, None, self.account, password)
            try:
                api.ChangeServiceConfig2(registered, 6, ("SeIncreaseQuotaPrivilege",))
                sd = api.QueryServiceObjectSecurity(registered, win32security.DACL_SECURITY_INFORMATION)
                acl = sd.GetSecurityDescriptorDacl()
                if acl is None:
                    raise ProtocolError("missing_scm_dacl")
                acl.AddAccessAllowedAce(2, api.SERVICE_QUERY_STATUS,
                                        win32security.ConvertStringSidToSid(hub_sid))
                sd.SetSecurityDescriptorDacl(True, acl, False)
                api.SetServiceObjectSecurity(registered, win32security.DACL_SECURITY_INFORMATION, sd)
            finally:
                api.CloseServiceHandle(registered)
        finally:
            api.CloseServiceHandle(manager)

    def status(self):
        import win32service as api

        with self.handles(api.SERVICE_QUERY_STATUS, absent=True) as (service, _):
            return api.QueryServiceStatusEx(service) if service is not None else None

    @staticmethod
    def _wait(service, api, expected, timeout):
        deadline = monotonic() + timeout
        while (status := api.QueryServiceStatusEx(service))["CurrentState"] != expected:
            if monotonic() >= deadline:
                raise TimeoutError("worker_service_scm_state_unconfirmed")
            sleep(0.2)
        return status

    def start(self, timeout=20):
        import win32service as api

        with self.handles(api.SERVICE_START | api.SERVICE_QUERY_STATUS) as (service, _):
            if api.QueryServiceStatusEx(service)["CurrentState"] == api.SERVICE_STOPPED:
                api.StartService(service, None)
            return self._wait(service, api, api.SERVICE_RUNNING, timeout)

    def stop(self, timeout=20):
        import win32service as api

        with self.handles(api.SERVICE_STOP | api.SERVICE_QUERY_STATUS, absent=True) as (service, _):
            if service is None:
                return None
            current = api.QueryServiceStatusEx(service)["CurrentState"]
            if current == api.SERVICE_START_PENDING:
                current = self._wait(service, api, api.SERVICE_RUNNING, timeout)["CurrentState"]
            if current in (api.SERVICE_RUNNING, api.SERVICE_PAUSED):
                api.ControlService(service, api.SERVICE_CONTROL_STOP)
            return self._wait(service, api, api.SERVICE_STOPPED, timeout)

    def delete_stopped(self):
        import win32service as api

        with self.handles(0x00010000 | api.SERVICE_QUERY_STATUS, absent=True) as (service, _):
            if service is None:
                return
            if api.QueryServiceStatusEx(service)["CurrentState"] != api.SERVICE_STOPPED:
                raise ProtocolError("worker_service_not_stopped")
            api.DeleteService(service)
