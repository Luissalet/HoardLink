"""Future pilot coordinator. Each controller call runs in a private, bounded Job."""
from contextlib import ExitStack
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from hoard_link.hub import windows_job as win
from hoard_link.hub.worker_service.acceptance_evidence import positive, valid_hub_identity, verify_step
from desktop_probe import effective_user_sid

BUDGETS = {
    "preflight": 60, "create": 300, "session0": 45, "new-console": 45,
    "effective-acl": 150, "revoke-stopped": 120, "synthetic-provider": 480,
    "quiesce": 30, "remove": 480, "verify-removed": 60, "abort-uncreated": 30,
}


class JobStillRunning(RuntimeError):
    pass


def api(name, result, *args):
    return win._api(name, result, *args)


wait = api("WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
get_exit = api("GetExitCodeProcess", w.BOOL, w.HANDLE, c.POINTER(w.DWORD))
create_mutex = api("CreateMutexW", w.HANDLE, c.c_void_p, w.BOOL, w.LPCWSTR)
release_mutex = api("ReleaseMutex", w.BOOL, w.HANDLE)
open_process = api("OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
resume = api("ResumeThread", w.DWORD, w.HANDLE)
get_times = api("GetProcessTimes", w.BOOL, w.HANDLE, *(c.POINTER(w.FILETIME),) * 4)
query_image = api("QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD))
open_job = api("OpenJobObjectW", w.HANDLE, w.DWORD, w.BOOL, w.LPCWSTR)
ticks = api("GetTickCount64", c.c_uint64)
is_in_job = api("IsProcessInJob", w.BOOL, w.HANDLE, w.HANDLE, c.POINTER(w.BOOL))
PHASE_ID = re.compile(r"[0-9a-f]{32}")


def creation_time(process):
    times = [w.FILETIME() for _ in range(4)]
    win._check(get_times(process, *(c.byref(value) for value in times)))
    return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime


def verify_live_hub(ready, spec, controller):
    require(valid_hub_identity(ready, spec), "Invalid isolated Hub readiness receipt")
    handle = win._check(open_process(0x101000, False, ready["pid"]))  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE
    try:
        require(wait(handle, 0) == 258 and creation_time(handle) == ready["created_filetime"],
                "Isolated Hub process identity changed")
        image = c.create_unicode_buffer(32768)
        length = w.DWORD(len(image))
        win._check(query_image(handle, 0, image, c.byref(length)))
        require(Path(image.value) == Path(controller) and effective_user_sid(handle) == spec["hub_sid"],
                "Isolated Hub executable or effective SID differs from the plan")
    finally:
        win._close(handle)


def save_json(path, value):
    staging = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with staging.open("w", encoding="utf-8") as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    staging.replace(path)


def self_identity():
    return {"pid": os.getpid(), "created_filetime": creation_time(win._current())}


def matching_process(identity):
    require(positive(identity.get("pid")) and positive(identity.get("created_filetime")), "Invalid process identity")
    handle = open_process(0x101000, False, identity["pid"])
    if not handle and c.get_last_error() == 87:
        return None
    win._check(handle)
    try:
        if creation_time(handle) == identity["created_filetime"]:
            return handle
    except OSError:
        win._close(handle)
        raise
    win._close(handle)
    return None


def verify_process_gone(previous, label):
    handle = matching_process(previous)
    if handle:
        try:
            require(wait(handle, 5000) == 0, f"{label}: recorded process is still active")
        finally:
            win._close(handle)


def read_json(path):
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    require(isinstance(value, dict), f"Expected a JSON object: {path.name}")
    return value


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def start_phase(job, argv, log):
    command = c.create_unicode_buffer(subprocess.list2cmdline(argv))
    with ExitStack() as resources:
        null = resources.enter_context(open(os.devnull, "rb"))
        stdin, output = win._inherit(null, resources), win._inherit(log, resources)
        handles = (w.HANDLE * 2)(stdin, output)
        job_handles = (w.HANDLE * 1)(job.handle)
        size = c.c_size_t()
        win._init_attrs(None, 2, 0, c.byref(size))
        attributes = c.create_string_buffer(size.value)
        win._check(win._init_attrs(attributes, 2, 0, c.byref(size)))
        resources.callback(win._delete_attrs, attributes)
        win._check(win._update_attrs(attributes, 0, win._HANDLE_LIST, handles, c.sizeof(handles), None, None))
        win._check(win._update_attrs(attributes, 0, win._JOB_LIST, job_handles, c.sizeof(job_handles), None, None))
        start = win._StartupEx()
        start.info.size = c.sizeof(start)
        start.info.flags = 0x100  # STARTF_USESTDHANDLES
        start.info.stdin, start.info.stdout, start.info.stderr = stdin, output, output
        start.attributes = c.cast(attributes, c.c_void_p)
        process = win._ProcessInfo()
        flags = (win._EXTENDED_STARTUPINFO | 0x4 | subprocess.CREATE_NO_WINDOW
                 | subprocess.BELOW_NORMAL_PRIORITY_CLASS)  # CREATE_SUSPENDED
        win._check(win._create_process(argv[0], command, None, None, True, flags, None,
                                       None, c.byref(start), c.byref(process)))
        return process


class PhaseJob(win._Job):
    def __init__(self, name):
        c.set_last_error(0)
        self.handle = win._check(win._create_job(None, name))
        if c.get_last_error() == 183:
            self.close()
            raise RuntimeError("Phase Job name already exists")
        limits = win._ExtendedLimits()
        limits.basic.flags = win._KILL_ON_CLOSE
        try:
            win._check(win._set_job(self.handle, 9, c.byref(limits), c.sizeof(limits)))
        except OSError:
            self.close()
            raise


def job_name(install_id, phase_id):
    return f"Global\\HoardAgoraPhase-{install_id}-{phase_id}"


def stop_phase(job):
    if job.running():
        win._check(win._terminate_job(job.handle, 1))
        deadline = monotonic() + 5
        while job.running():
            if monotonic() >= deadline:
                raise JobStillRunning("Phase Job did not drain. No concurrent rollback is safe.")
            sleep(0.05)


class Custody:
    def __init__(self, root, install_id):
        self.root = root
        self.install_id = install_id
        self.phase = root / f"{install_id}.phase-owner.json"
        self.ready = root / f"{install_id}.guard-ready.json"
        self.stop = root / f"{install_id}.guard-stop"
        self.exited = root / f"{install_id}.guard-exit.json"

    def receipt(self, ticket, stage):
        return self.root / f"{self.install_id}.{ticket['phase_id']}.{stage}.json"

    def check_ticket(self, ticket):
        phase_id = ticket.get("phase_id")
        require(ticket.get("installation_id") == self.install_id and isinstance(phase_id, str)
                and PHASE_ID.fullmatch(phase_id) and ticket.get("job") == job_name(self.install_id, phase_id),
                "Phase ticket does not identify this pilot's Job")

    def drained(self, ticket):
        self.check_ticket(ticket)
        path = self.receipt(ticket, "drained")
        if not path.exists():
            return False
        receipt = read_json(path)
        return receipt.get("phase") == ticket and type(receipt.get("active_processes")) is int and receipt["active_processes"] == 0

    def record_drain(self, ticket):
        save_json(self.receipt(ticket, "drained"), {"phase": ticket, "active_processes": 0})

    def open_keeper(self):
        ready = read_json(self.ready)
        require(ready.get("installation_id") == self.install_id, "Wrong Job custodian")
        handle = matching_process(ready["process"])
        require(handle, "Job custodian is absent")
        return ready["process"], handle

    def wait_for_ack(self, ticket, keeper, handle, watch):
        ack = self.receipt(ticket, "held")
        deadline = monotonic() + 5
        while not ack.exists():
            if watch:
                watch.check()
            require(wait(handle, 0) == 258 and monotonic() < deadline, "Job custody not acknowledged")
            sleep(0.05)
        require(wait(handle, 0) == 258 and read_json(ack) == {"phase": ticket, "keeper": keeper},
                "Wrong Job custody acknowledgement")

    def wait_for_drain(self, ticket):
        deadline = monotonic() + 10
        while not self.drained(ticket):
            if monotonic() >= deadline:
                raise JobStillRunning("No confirmed drain of the previous phase Job; rollback pending")
            sleep(0.05)

    def confirm_exit(self):
        deadline = monotonic() + 10
        ready = read_json(self.ready)
        require(ready.get("installation_id") == self.install_id, "Wrong Job custodian")
        while monotonic() < deadline:
            if self.exited.exists():
                evidence = read_json(self.exited)
                require(evidence.get("installation_id") == self.install_id, "Invalid Job custodian exit receipt")
                if evidence.get("process") == ready["process"] and evidence.get("reason") == "guard_stop":
                    verify_process_gone(evidence["process"], "Job custodian")
                    return
            sleep(0.05)
        raise RuntimeError("Matching Job custodian exit receipt missing")

    def hold_phase(self, ticket, keeper):
        self.check_ticket(ticket)
        job = win._Job.__new__(win._Job)
        job.handle = open_job(0x000C, False, ticket["job"])  # QUERY | TERMINATE
        if not job.handle:
            if self.drained(ticket):
                return
            raise JobStillRunning("Exact phase Job unavailable without a drain receipt")
        owner = None
        try:
            owner = matching_process(ticket["supervisor"])
            if owner and wait(owner, 0) == 258:
                controller = matching_process(ticket["controller"])
                if controller:
                    try:
                        member = w.BOOL()
                        win._check(is_in_job(controller, job.handle, c.byref(member)))
                        require(member.value, "Controller is outside the named phase Job")
                        save_json(self.receipt(ticket, "held"), {"phase": ticket, "keeper": keeper})
                    finally:
                        win._close(controller)
            while owner and not self.drained(ticket):
                result = wait(owner, 200)
                if result == 0:
                    break
                require(result == 258, "Could not observe the phase supervisor")
            if not self.drained(ticket):
                stop_phase(job)
                self.record_drain(ticket)
            require(not job.running(), "Phase Job still has members after its drain receipt")
        finally:
            if owner:
                win._close(owner)
            job.close()

    def keep(self):
        mutex = win._check(create_mutex(None, False, "Global\\HoardAgoraCustody-" + self.install_id))
        try:
            require(wait(mutex, 0) in (0, 128), "A Job custodian already owns this pilot")
            try:
                require(not self.stop.exists(), "Pilot custody is already closed")
                keeper = self_identity()
                save_json(self.ready, {"installation_id": self.install_id, "process": keeper})
                idle = monotonic() + 3600
                while True:
                    if self.phase.exists():
                        ticket = read_json(self.phase)
                        if not self.drained(ticket):
                            self.hold_phase(ticket, keeper)
                            idle = monotonic() + 3600
                            continue
                    if self.stop.exists() or monotonic() >= idle:
                        reason = "guard_stop" if self.stop.exists() else "idle_deadline"
                        save_json(self.exited, {"installation_id": self.install_id, "process": keeper, "reason": reason})
                        return
                    sleep(0.2)
            finally:
                win._check(release_mutex(mutex))
        finally:
            win._close(mutex)


class Watch:
    def __init__(self, abort, heartbeat, identity):
        self.abort = abort
        self.heartbeat = heartbeat
        self.watcher = identity
        self.log = heartbeat.with_suffix(".log")
        before = self.log.stat()
        self.identity = (before.st_dev, before.st_ino)
        self.offset = before.st_size
        self.process = matching_process(identity)
        require(self.process, "The registered window watcher is absent")

    def close(self):
        win._close(self.process)

    def check(self):
        require(not self.abort.exists(), "Operator requested rollback")
        require(wait(self.process, 0) == 258, "The registered window watcher stopped")
        sample = read_json(self.heartbeat)
        tick = sample.get("completed_tick_ms")
        require(sample.get("pid") == self.watcher["pid"]
                and sample.get("created_filetime") == self.watcher["created_filetime"]
                and type(tick) is int and 0 <= ticks() - tick <= 2000,
                "Window watcher heartbeat is missing, stale, or from another process")
        with self.log.open("rb") as log:
            info = self.log.stat()
            require((info.st_dev, info.st_ino) == self.identity and os.fstat(log.fileno()).st_size >= self.offset,
                    "Window watcher log changed identity or was truncated")
            log.seek(self.offset)
            tail = log.read(1048577)
        require(len(tail) <= 1048576 and b"VENTANA" not in tail.replace(b"\x00", b""),
                "Window watcher reported an incident or its trace cannot be read safely")


def run_phase(controller, plan, step, receipts, watch, custody, prior_drain=None):
    receipt_path = receipts / f"{step}.json"
    budget = BUDGETS[step]
    print(f"{step}: {budget}s external deadline", flush=True)
    argv = [controller, "acceptance", step, "--plan", str(plan), "--receipt", str(receipt_path),
            "--timeout-seconds", str(budget)]
    if prior_drain is not None:
        argv.extend(("--prior-drain", str(prior_drain)))
    phase_id = uuid4().hex
    job = PhaseJob(job_name(custody.install_id, phase_id))
    keeper_handle = None
    ticket = None
    try:
        keeper, keeper_handle = custody.open_keeper()
        with (receipts / f"{step}.log").open("xb") as log:
            if watch:
                watch.check()
            process = start_phase(job, argv, log)
            try:
                ticket = {
                    "installation_id": custody.install_id, "phase_id": phase_id,
                    "job": job_name(custody.install_id, phase_id), "step": step,
                    "supervisor": self_identity(),
                    "controller": {"pid": process.pid, "created_filetime": creation_time(process.process)},
                }
                save_json(custody.phase, ticket)
                custody.wait_for_ack(ticket, keeper, keeper_handle, watch)
                if watch:
                    watch.check()
                require(resume(process.thread) == 1, "Could not resume the contained controller")
                deadline = monotonic() + budget
                while True:
                    if watch:
                        watch.check()
                    require(wait(keeper_handle, 0) == 258, "Job custodian stopped during the phase")
                    require(monotonic() < deadline, f"{step}: external deadline expired")
                    state = wait(process.process, 200)
                    if state == 0:
                        if watch:
                            watch.check()
                        require(monotonic() < deadline, f"{step}: external deadline expired")
                        break
                    require(state == 258, f"{step}: unexpected process wait result {state}")
                code = w.DWORD()
                win._check(get_exit(process.process, c.byref(code)))
                require(code.value == 0 and not job.running(), f"{step}: exit {code.value} with Job state checked")
            finally:
                win._close(process.thread)
                win._close(process.process)
    finally:
        try:
            stop_phase(job)
            if ticket is not None:
                custody.record_drain(ticket)
        except OSError as exc:
            raise JobStillRunning("Could not confirm and record the phase Job drain") from exc
        finally:
            if keeper_handle:
                win._close(keeper_handle)
            job.close()
    return read_json(receipt_path)


def check_receipt(receipt, step, install_id):
    require(receipt.get("step") == step and receipt.get("installation_id") == install_id and receipt.get("ok") is True,
            f"{step}: invalid receipt or installation ID")
    evidence = receipt.get("evidence")
    require(isinstance(evidence, dict), f"{step}: missing evidence")
    return evidence


def coordinate(mode, controller, plan, receipts, pilot_root):
    spec = read_json(plan)
    install_id = spec["installation_id"]
    require(re.fullmatch(r"[0-9a-f]{32}", install_id), "Invalid installation ID")
    custody = Custody(pilot_root, install_id)
    if mode == "Custodia":
        custody.keep()
        return
    abort = pilot_root / f"{install_id}.abort"
    mutex = win._check(create_mutex(None, False, "Global\\HoardAgoraPilot-" + install_id))
    try:
        lock = wait(mutex, 0)
        if lock == 258 and mode == "Quitar":
            abort.touch(exist_ok=True)
            print("Rollback requested. The active supervisor owns the phase Job and will perform rollback.")
            return
        require(lock in (0, 128), "Pilot supervisor lock unavailable")
        try:
            state = {}
            if custody.phase.exists():
                custody.wait_for_drain(read_json(custody.phase))
            ready_path = pilot_root / "hub-handoff" / f"{install_id}.hub-ready.json"
            if ready_path.exists():
                state["hub"] = check_receipt(read_json(ready_path), "isolated-hub", install_id)
                require(valid_hub_identity(state["hub"], spec), "Invalid isolated Hub readiness receipt")

            def check_hub_closed():
                if "hub" in state:
                    verify_process_gone(state["hub"], "Isolated Hub")

            if custody.stop.exists():
                require(mode == "Quitar", "This pilot has already been removed")
                closed = read_json(custody.stop)
                require(closed.get("installation_id") == install_id, "Wrong closed pilot receipt")
                receipt = Path(closed["receipt"])
                require(receipt.name in ("abort-uncreated.json", "verify-removed.json")
                        and receipt.parent.parent == pilot_root, "Closed pilot receipt outside the evidence root")
                verify_step(receipt.stem, check_receipt(read_json(receipt), receipt.stem, install_id), spec, state)
                check_hub_closed()
                custody.confirm_exit()
                print(f"Rollback already verified for {install_id}. Evidence: {receipt}", flush=True)
                return

            _, keeper_handle = custody.open_keeper()
            try:
                require(wait(keeper_handle, 0) == 258, "Job custodian is not running")
            finally:
                win._close(keeper_handle)

            def step(name, watch=None, prior_drain=None):
                receipt = run_phase(controller, plan, name, receipts, watch, custody, prior_drain)
                manifest = (read_json(Path(os.environ["ProgramData"]) / "HoardAgoraWorkerInstaller" / "install-state.json")
                            if name == "create" else None)
                verify_step(name, check_receipt(receipt, name, install_id), spec, state, manifest=manifest)

            def close_pilot(final_step):
                check_hub_closed()
                save_json(custody.stop, {"installation_id": install_id, "receipt": str(receipts / (final_step + ".json"))})
                custody.confirm_exit()
                print(f"Pilot closed for {install_id}. Evidence: {receipts}", flush=True)

            def remove():
                prior_drain = None
                state["prior_phase_id"] = None
                if custody.phase.exists():
                    previous = read_json(custody.phase)
                    custody.wait_for_drain(previous)
                    prior_drain = custody.receipt(previous, "drained")
                    state["prior_phase_id"] = previous["phase_id"]
                step("quiesce", prior_drain=prior_drain)
                step("remove")
                step("verify-removed")
                close_pilot("verify-removed")

            if mode == "Quitar":
                remove()
                return
            require("hub" in state, "Isolated Hub readiness receipt missing")
            verify_live_hub(state["hub"], spec, controller)
            watch = None
            creating = False
            try:
                watch = Watch(abort, pilot_root / "watch-handoff" / f"{install_id}.watch.json", spec["watcher"])
                step("preflight", watch)
                creating = True
                for name in ("create", "session0", "new-console", "effective-acl", "revoke-stopped", "synthetic-provider"):
                    step(name, watch)
            except JobStillRunning:
                raise
            except Exception:
                if creating:
                    remove()
                else:
                    step("abort-uncreated")
                    close_pilot("abort-uncreated")
                raise
            else:
                remove()
                watch.check()
            finally:
                if watch:
                    watch.close()
        finally:
            win._check(release_mutex(mutex))
    finally:
        win._close(mutex)


if __name__ == "__main__":
    mode, controller, plan, receipts, pilot_root = sys.argv[1:]
    coordinate(mode, controller, Path(plan), Path(receipts), Path(pilot_root))
