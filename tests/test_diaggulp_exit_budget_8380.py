"""diaggulp's teardown has a hard wall-clock budget.

Measured on an Orbic R562L5 (if00, right after ``AT+CFUN=1,1``): the modem
stopped answering after a successful arm, and a ``--seconds 15`` capture was
still alive 4 min 51 s later in ``do_select``. The ``timeout 90`` SIGTERM had
been held by the teardown shield, a ``kill -INT`` was ignored, only SIGKILL
ended it, and no ``--report-json`` was written.

Every reply wait in the teardown is bounded. A WRITE is not: once the modem
stops draining its OUT endpoint, a serial write with no ``write_timeout`` waits
in ``select()`` for writability forever, and a raw-fd ``os.write`` blocks in the
kernel. So the teardown's DIAG steps now run under ``--exit-timeout`` (a
SIGALRM budget). On expiry the remaining DIAG steps are skipped, the tty's
pending output is discarded so ``close()`` does not wait it out, the output is
still closed, the report names the step that did not answer, and the run exits
4. The teardown shield's guarantee stays: a second stop is held. A THIRD aborts
at once.
"""
from __future__ import annotations

import fcntl
import json
import os
import pty
import select
import signal
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import diaggulp as d  # noqa: E402


class _Transport:
    def __init__(self, fd=-1):
        self._fd = fd

    def fileno(self):
        return self._fd

    def read(self, n):
        return b""

    def close(self):
        pass


class _FakeClient:
    def __init__(self, fd=-1):
        self._transport = _Transport(fd)

    def close(self):
        pass


def _stub_capture(monkeypatch, *, loop, fd=-1):
    monkeypatch.setattr(d.DiagClient, "from_serial",
                        classmethod(lambda cls, dev, baud=None: _FakeClient(fd)))
    for name in ("_build_all_logs_mask", "_enable_qsh_metrics", "_enable_events"):
        monkeypatch.setattr(d, name, lambda *a, **k: None)
    monkeypatch.setattr(d, "_resync_frame_boundary", lambda *a, **k: 0)
    monkeypatch.setattr(d, "_apply_f3_arming", lambda *a, **k: None)
    monkeypatch.setattr(d, "_enable_qsh_trace", lambda *a, **k: True)
    monkeypatch.setattr(d, "_arm_event_mask", lambda *a, **k: None)
    monkeypatch.setattr(d, "_request_diag_id_binding", lambda *a, **k: None)
    monkeypatch.setattr(d, "_emit_boundary_anchor", lambda *a, **k: None)
    monkeypatch.setattr(d, "slurp", loop)
    done = []
    monkeypatch.setattr(d, "_disarm_qsh_trace", lambda *a, **k: done.append("qsh"))
    monkeypatch.setattr(d, "_disarm_logs_and_events",
                        lambda *a, **k: done.append("logs") or {"verdict": "verified"})
    return done


def _main(tmp_path, *extra):
    return d.main(["/dev/null", "-o", str(tmp_path / "cap.bin"), "--no-nmea",
                   "--no-disk-check", "--quiet", "--disarm-qsh-on-exit",
                   "--disarm-logs-on-exit", "--report-json",
                   str(tmp_path / "report.json"), *extra])


def _report(tmp_path):
    return json.loads((tmp_path / "report.json").read_text())


def _deadline_stop(*a, stop_info=None, **k):
    # The read loop ends the way --seconds ends it.
    if stop_info is not None:
        stop_info["reason"] = "deadline"
    return 0, 0.0


def _first_stop(*a, stop_info=None, **k):
    # The read loop ends the way slurp() ends it on a first SIGTERM.
    if stop_info is not None:
        stop_info["reason"] = "signal"
    return 0, 0.0


def _block_in_select(*a, **k):
    """A teardown step that never returns: select() on a pipe nobody writes."""
    r, w = os.pipe()
    try:
        select.select([r], [], [])
    finally:
        os.close(r)
        os.close(w)


def _full_blocking_pipe():
    """A pipe whose write end is full and blocking: the stalled OUT endpoint."""
    r, w = os.pipe()
    fl = fcntl.fcntl(w, fcntl.F_GETFL)
    fcntl.fcntl(w, fcntl.F_SETFL, fl | os.O_NONBLOCK)
    try:
        while True:
            os.write(w, b"\0" * 65536)
    except BlockingIOError:
        pass
    fcntl.fcntl(w, fcntl.F_SETFL, fl)
    return r, w


def test_a_teardown_step_that_never_returns_is_cut_at_the_budget(monkeypatch, tmp_path):
    done = _stub_capture(monkeypatch, loop=_deadline_stop)
    monkeypatch.setattr(d, "_disarm_logs_and_events", _block_in_select)
    t0 = time.monotonic()
    rc = _main(tmp_path, "--exit-timeout", "1")
    took = time.monotonic() - t0
    assert took < 5, f"teardown was not bounded: {took:.1f} s"
    assert rc == d.EXIT_PATH_TIMEOUT_CODE == 4
    rep = _report(tmp_path)
    assert rep["stop_reason"] == "exit-path-timeout"
    assert rep["capture_stop_reason"] == "deadline"
    assert rep["exit_path"]["step"] == "logs-disarm"
    assert rep["exit_path"]["reason"] == "exit-path-timeout"
    assert rep["exit_path"]["budget_s"] == 1.0
    assert done == ["qsh"]   # the step before the hung one still ran


def test_a_write_blocked_on_a_full_out_endpoint_is_cut(monkeypatch, tmp_path):
    """The R562L5 shape: a write, not a read, is what never returns."""
    r, w = _full_blocking_pipe()
    _stub_capture(monkeypatch, loop=_deadline_stop)

    def _anchor_writes(*a, which=None, **k):
        if which == "post":   # the modem stalled after the arm, as on the R562L5
            os.write(w, b"\x7e\x00\x78\xf0\x7e")   # DIAG_VERNO_F onto a stalled endpoint
    monkeypatch.setattr(d, "_emit_boundary_anchor", _anchor_writes)
    try:
        t0 = time.monotonic()
        rc = _main(tmp_path, "--exit-timeout", "1")
        assert time.monotonic() - t0 < 5
    finally:
        os.close(r)
        os.close(w)
    assert rc == 4
    rep = _report(tmp_path)
    assert rep["exit_path"]["step"] == "post-anchor"
    assert rep["logs"] is None and rep["qsh"] is None   # skipped after expiry


def test_a_teardown_within_budget_reports_the_capture_reason(monkeypatch, tmp_path):
    done = _stub_capture(monkeypatch, loop=_deadline_stop)
    rc = _main(tmp_path, "--exit-timeout", "5")
    assert rc == 0
    assert done == ["qsh", "logs"]
    rep = _report(tmp_path)
    assert rep["stop_reason"] == "deadline"
    assert rep["exit_path"] is None


def test_the_budget_timer_and_handler_are_put_back(monkeypatch, tmp_path):
    _stub_capture(monkeypatch, loop=_deadline_stop)
    seen = {}

    def _logs(*a, **k):
        seen["timer"] = signal.getitimer(signal.ITIMER_REAL)[0]
        return {"verdict": "verified"}
    monkeypatch.setattr(d, "_disarm_logs_and_events", _logs)
    before = signal.getsignal(signal.SIGALRM)
    _main(tmp_path, "--exit-timeout", "30")
    assert 0 < seen["timer"] <= 30            # armed while the DIAG steps ran
    assert signal.getitimer(signal.ITIMER_REAL)[0] == 0
    assert signal.getsignal(signal.SIGALRM) is before


def test_exit_timeout_zero_disables_the_budget(monkeypatch, tmp_path):
    _stub_capture(monkeypatch, loop=_deadline_stop)
    seen = {}

    def _logs(*a, **k):
        seen["timer"] = signal.getitimer(signal.ITIMER_REAL)[0]
        return {"verdict": "verified"}
    monkeypatch.setattr(d, "_disarm_logs_and_events", _logs)
    assert _main(tmp_path, "--exit-timeout", "0") == 0
    assert seen["timer"] == 0


def test_one_held_stop_still_lets_the_disarms_finish(monkeypatch, tmp_path):
    """Unchanged: the supervisor's impatient re-send does not abort."""
    done = _stub_capture(monkeypatch, loop=_first_stop)

    def _qsh_then_signalled(*a, **k):
        os.kill(os.getpid(), signal.SIGTERM)
        done.append("qsh")
    monkeypatch.setattr(d, "_disarm_qsh_trace", _qsh_then_signalled)
    assert _main(tmp_path) == 0
    assert done == ["qsh", "logs"]
    rep = _report(tmp_path)
    assert rep["exit_path"] is None
    assert rep["deferred_signals"] == 1
    assert rep["stop_reason"] == "signal"


def test_a_third_stop_aborts_the_teardown_at_once(monkeypatch, tmp_path):
    done = _stub_capture(monkeypatch, loop=_first_stop)

    def _qsh_signalled_twice(*a, **k):
        os.kill(os.getpid(), signal.SIGTERM)   # held by the teardown shield
        os.kill(os.getpid(), signal.SIGINT)    # the operator means it
        done.append("qsh")
    monkeypatch.setattr(d, "_disarm_qsh_trace", _qsh_signalled_twice)
    rc = _main(tmp_path, "--exit-timeout", "0")   # no clock: only the stops can end it
    assert rc == 4
    assert done == []
    rep = _report(tmp_path)
    assert rep["exit_path"]["reason"] == "repeated-stop"
    assert rep["exit_path"]["step"] == "qsh-disarm"
    assert rep["deferred_signals"] == 2


def test_expiry_discards_pending_tty_output_before_close(monkeypatch, tmp_path):
    """A tty close waits out pending output (closing_wait, 30 s on usb-serial)."""
    master, slave = pty.openpty()
    flushed = []
    real = d.termios.tcflush
    monkeypatch.setattr(d.termios, "tcflush",
                        lambda fd, q: (flushed.append((fd, q)), real(fd, q)))
    _stub_capture(monkeypatch, loop=_deadline_stop, fd=slave)
    monkeypatch.setattr(d, "_disarm_logs_and_events", _block_in_select)
    try:
        assert _main(tmp_path, "--exit-timeout", "1") == 4
    finally:
        os.close(master)
        os.close(slave)
    assert (slave, d.termios.TCOFLUSH) in flushed


def test_no_flush_when_the_teardown_finished_in_time(monkeypatch, tmp_path):
    master, slave = pty.openpty()
    flushed = []
    monkeypatch.setattr(d.termios, "tcflush", lambda fd, q: flushed.append((fd, q)))
    _stub_capture(monkeypatch, loop=_deadline_stop, fd=slave)
    try:
        assert _main(tmp_path, "--exit-timeout", "5") == 0
    finally:
        os.close(master)
        os.close(slave)
    assert flushed == []
