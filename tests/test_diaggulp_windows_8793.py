"""diaggulp imports and runs where POSIX-only modules and signals are missing.

diagtui imports diaggulp as a library. On Windows ``import diaggulp`` failed
before anything ran: ``fcntl`` and ``termios`` were top-level imports, the stop
handlers named ``signal.SIGHUP``, and the teardown's ``--exit-timeout`` budget
was a ``SIGALRM`` / ``setitimer`` timer. None of those exist there.

These tests take the Windows-shaped pieces away on Linux and check that:

- the module imports with ``fcntl`` / ``termios`` unimportable and no
  ``SIGHUP`` / ``SIGALRM`` / ``setitimer`` (in a subprocess, so the hiding is
  real at import time), installs its stop handlers, claims an output file with
  a warning instead of a lock, and runs ``slurp`` over a no-fd transport to its
  ``max_seconds`` deadline;
- without ``SIGALRM`` the exit budget is a watchdog thread that still cuts a
  hung teardown step at the budget, calls ``on_expire`` (which closes the port),
  and reports the step, through ``main()``;
- a budget left before it expires leaves nothing behind to fire later.

What a real Windows console does (Ctrl+Break, a blocked ``WriteFile`` woken by
the port close) is checked live on a Windows host.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _diaggulp_path import DIAGGULP_PY  # noqa: E402

import diaggulp as d  # noqa: E402
from test_diaggulp_exit_budget_8380 import (  # noqa: E402
    _deadline_stop, _main, _report, _stub_capture)


_WINDOWS_SHAPED = textwrap.dedent('''
    import importlib.util, json, os, signal, sys, tempfile, time
    sys.modules["fcntl"] = None       # import fcntl -> ImportError, as on Windows
    sys.modules["termios"] = None
    for name in ("SIGHUP", "SIGALRM", "setitimer", "ITIMER_REAL"):
        if hasattr(signal, name):
            delattr(signal, name)
    spec = importlib.util.spec_from_file_location("diaggulp_win", sys.argv[1])
    d = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(d)
    out = {"fcntl": d.fcntl, "termios": d.termios,
           "stop_signals": sorted(int(s) for s in d._STOP_SIGNALS)}

    old = d._install_stop_handlers(lambda *a: None)
    out["installed"] = sorted(int(s) for s in old)
    for s, h in old.items():
        signal.signal(s, h)

    fd, path = tempfile.mkstemp()
    out["claimed"] = d._claim_output_fd(fd, path) == fd

    class NoFd:                       # a Windows serial port: no usable fileno()
        def fileno(self):
            raise OSError("no fd on this platform")
        def wait_readable(self, timeout):
            time.sleep(min(timeout, 0.05))
            return False
        def read(self, n):
            return b""
    class Client:
        _transport = NoFd()
    t0 = time.monotonic()
    stop = {}
    d.slurp(Client(), fd, max_seconds=0.3, stop_info=stop)
    out["slurp_s"] = time.monotonic() - t0
    out["slurp_reason"] = stop.get("reason")
    os.close(fd); os.unlink(path)
    print(json.dumps(out))
''')


def test_imports_and_captures_without_posix_modules_or_signals(tmp_path):
    script = tmp_path / "win_shaped.py"
    script.write_text(_WINDOWS_SHAPED)
    r = subprocess.run([sys.executable, str(script), str(DIAGGULP_PY)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["fcntl"] is None and out["termios"] is None
    expected = sorted(int(s) for s in (signal.SIGTERM, signal.SIGINT))
    assert out["stop_signals"] == expected      # no SIGHUP where there is none
    assert out["installed"] == expected
    assert out["claimed"] is True
    assert "no flock on this platform" in r.stderr
    assert out["slurp_reason"] == "deadline"
    assert out["slurp_s"] < 3


def test_stop_signals_include_sighup_where_it_exists():
    assert signal.SIGHUP in d._STOP_SIGNALS
    assert {signal.SIGTERM, signal.SIGINT} <= set(d._STOP_SIGNALS)


def _hide_alarm(monkeypatch):
    for name in ("SIGALRM", "setitimer"):
        monkeypatch.delattr(signal, name)


def test_watchdog_budget_cuts_a_python_level_hang(monkeypatch):
    _hide_alarm(monkeypatch)
    closed = []
    budget = d._ExitBudget(0.3, on_expire=lambda: closed.append(True))
    t0 = time.monotonic()
    with budget:
        budget.step = "logs-disarm"
        while time.monotonic() - t0 < 10:
            time.sleep(0.02)
    assert time.monotonic() - t0 < 3
    assert budget.expired == "exit-path-timeout"
    assert closed == [True]
    assert budget.report() == {"reason": "exit-path-timeout", "step": "logs-disarm",
                               "budget_s": 0.3}


def test_watchdog_budget_left_in_time_fires_nothing_later(monkeypatch):
    _hide_alarm(monkeypatch)
    closed = []
    budget = d._ExitBudget(0.2, on_expire=lambda: closed.append(True))
    with budget:
        pass
    # The watchdog is cancelled on the way out, not left to run out on its own.
    time.sleep(0.05)
    assert not [t for t in threading.enumerate() if isinstance(t, threading.Timer)
                and t.is_alive()]
    # Well past the budget: neither an exception nor the close may arrive now.
    t0 = time.monotonic()
    while time.monotonic() - t0 < 0.6:
        time.sleep(0.02)
    assert budget.expired is None and closed == []


def test_main_teardown_is_bounded_without_sigalrm(monkeypatch, tmp_path):
    _hide_alarm(monkeypatch)
    done = _stub_capture(monkeypatch, loop=_deadline_stop)
    closes = []
    monkeypatch.setattr(d, "_close_transport_quietly", lambda c: closes.append(c))

    def _hung_logs(*a, **k):              # a disarm that never answers
        t0 = time.monotonic()
        while time.monotonic() - t0 < 15:  # bounded, so a broken budget fails, not hangs
            time.sleep(0.02)
        return {"verdict": "verified"}
    monkeypatch.setattr(d, "_disarm_logs_and_events", _hung_logs)
    t0 = time.monotonic()
    rc = _main(tmp_path, "--exit-timeout", "1")
    assert time.monotonic() - t0 < 6
    assert rc == d.EXIT_PATH_TIMEOUT_CODE == 4
    rep = _report(tmp_path)
    assert rep["exit_path"]["step"] == "logs-disarm"
    assert rep["exit_path"]["reason"] == "exit-path-timeout"
    assert done == ["qsh"]
    assert len(closes) == 1               # on_expire closed the port


def test_capture_stop_sends_the_platform_soft_stop(monkeypatch, tmp_path):
    """On POSIX the first stop is SIGTERM; Windows gets CTRL_BREAK_EVENT."""
    assert d._SOFT_STOP == (signal.SIGTERM if os.name != "nt"
                            else signal.CTRL_BREAK_EVENT)
