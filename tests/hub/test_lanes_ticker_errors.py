import logging

from hoard_link.lanes import LaneScheduler


def test_ticker_logs_distinct_errors_and_keeps_running(caplog, monkeypatch):
    scheduler = LaneScheduler({"io": 1})
    errors = iter((OSError("read failed"), OSError("write failed"), ValueError("invalid schedule"), None))
    calls = []

    class StepStop:
        def is_set(self):
            return False

        def wait(self, _seconds):
            return len(calls) == 4

    def enqueue(_now):
        calls.append(True)
        error = next(errors)
        if error is not None:
            raise error

    monkeypatch.setattr(scheduler, "_stop", StepStop())
    monkeypatch.setattr(scheduler, "enqueue_due", enqueue)
    with caplog.at_level(logging.ERROR):
        scheduler._ticker()

    emitted = [record.exc_info[1] for record in caplog.records
               if record.getMessage() == "scheduler tick failed"]
    assert len(calls) == 4
    assert [(type(error), str(error)) for error in emitted] == [
        (OSError, "read failed"), (OSError, "write failed"), (ValueError, "invalid schedule"),
    ]
