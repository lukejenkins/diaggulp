"""Capture as a function: ``start_capture()`` / ``Capture`` and ``--report-json``.

A front end starts a capture with ``start_capture()`` and stops it with
``Capture.stop()``. The capture is a detached diaggulp process, so it outlives
the front end, and ``Capture.load()`` finds it again from its state file. A stop
is SIGTERM, which runs the disarming teardown; that teardown writes
``--report-json``, which ``stop()`` returns, so the caller learns what was
disarmed and verified without reading stderr. SIGKILL comes only after the
timeout, and the result says the disarms were skipped.

The handle tests run a stand-in child script (named ``fake_diaggulp.py``, so the
liveness check recognises it) that writes the report on SIGTERM. The
``--report-json`` tests drive the real ``main()`` teardown with the arming and
the read loop stubbed out. The liveness tests moved here from the front end with
the code (zombie reaping; ``ps`` where there is no ``/proc``).
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import diaggulp as d  # noqa: E402


# ── --report-json, through the real teardown ─────────────────────────────────

class _Transport:
    def fileno(self):
        return -1

    def read(self, n):
        return b""

    def close(self):
        pass


class _FakeClient:
    def __init__(self):
        self._transport = _Transport()

    def close(self):
        pass


def _stub_capture(monkeypatch):
    monkeypatch.setattr(d.DiagClient, "from_serial",
                        classmethod(lambda cls, dev, baud=None: _FakeClient()))
    for name in ("_build_all_logs_mask", "_enable_qsh_metrics", "_enable_events"):
        monkeypatch.setattr(d, name, lambda *a, **k: None)
    monkeypatch.setattr(d, "_resync_frame_boundary", lambda *a, **k: 0)
    monkeypatch.setattr(d, "_apply_f3_arming", lambda *a, **k: None)
    monkeypatch.setattr(d, "_enable_qsh_trace", lambda *a, **k: True)
    monkeypatch.setattr(d, "_arm_event_mask", lambda *a, **k: None)
    monkeypatch.setattr(d, "_request_diag_id_binding", lambda *a, **k: None)
    monkeypatch.setattr(d, "_emit_boundary_anchor", lambda *a, **k: None)

    def _first_stop(*a, **k):
        raise KeyboardInterrupt          # the read loop ends as a SIGTERM ends it
    monkeypatch.setattr(d, "slurp", _first_stop)
    monkeypatch.setattr(d, "_qsh_exit_disarm",
                        lambda *a, **k: {"trace": "verified", "metrics": "not-armed"})
    monkeypatch.setattr(d, "_disarm_logs_and_events", lambda *a, **k: {
        "log": {"verdict": "verified", "before": 40, "after": 0},
        "events": {"verdict": "unverified", "before": 0, "after": 0}})


def _main(tmp_path, *extra):
    try:
        return d.main(["/dev/null", "-o", str(tmp_path / "cap.bin"), "--no-nmea",
                       "--no-disk-check", "--quiet", *extra])
    except KeyboardInterrupt:
        return None


def test_report_json_carries_each_disarm_verdict_after_a_signal_stop(monkeypatch, tmp_path):
    _stub_capture(monkeypatch)
    rep = tmp_path / "cap.report.json"
    _main(tmp_path, *d.CAPTURE_DISARM, "--report-json", str(rep))
    r = json.loads(rep.read_text())
    assert r["requested"] == {"f3_restore": True, "qsh_disarm": True, "logs_disarm": True}
    assert r["qsh"] == {"trace": "verified", "metrics": "not-armed"}
    assert r["logs"]["log"]["verdict"] == "verified"
    assert r["logs"]["events"]["verdict"] == "unverified"
    # The arming was stubbed, so no pre-arm F3 mask was read: nothing to restore.
    assert r["f3"] == {"verdict": "nothing-to-restore"}
    assert r["stop_reason"] is None or isinstance(r["stop_reason"], str)
    assert not list(tmp_path.glob("*.tmp*"))         # written atomically


def test_report_json_records_what_was_not_requested(monkeypatch, tmp_path):
    _stub_capture(monkeypatch)
    rep = tmp_path / "r.json"
    _main(tmp_path, "--report-json", str(rep))
    r = json.loads(rep.read_text())
    assert r["requested"] == {"f3_restore": False, "qsh_disarm": False, "logs_disarm": False}
    assert (r["f3"], r["qsh"], r["logs"]) == (None, None, None)


def test_no_report_without_the_flag(monkeypatch, tmp_path):
    _stub_capture(monkeypatch)
    _main(tmp_path, *d.CAPTURE_DISARM)
    assert not list(tmp_path.glob("*.json"))


def test_an_unwritable_report_never_breaks_the_teardown(monkeypatch, tmp_path, capsys):
    _stub_capture(monkeypatch)
    _main(tmp_path, "--disarm-logs-on-exit", "--report-json",
          str(tmp_path / "no" / "such" / "dir" / "r.json"))
    assert "could not write --report-json" in capsys.readouterr().err


# ── the handle, against a stand-in child ─────────────────────────────────────

_CHILD = textwrap.dedent("""
    import json, signal, sys, time
    argv = sys.argv[1:]
    report = argv[argv.index("--report-json") + 1]
    out = argv[argv.index("-o") + 1]
    mode = sys.argv[-1]
    def stop(*_):
        with open(report, "w") as fh:
            json.dump({"version": 1, "logs": {"log": {"verdict": "verified"}}}, fh)
        sys.exit(0)
    signal.signal(signal.SIGTERM, signal.SIG_IGN if mode == "stubborn" else stop)
    with open(out, "ab") as fh:
        fh.write(b"x" * 100)
    if mode == "quick":
        sys.exit(0)
    while True:
        time.sleep(0.05)
""")


@pytest.fixture
def child(tmp_path):
    p = tmp_path / "fake_diaggulp.py"
    p.write_text(_CHILD)
    return [sys.executable, str(p)]


def _start(tmp_path, child, mode="normal", **kw):
    return d.start_capture("/dev/fake-diag", tmp_path / "cap.hdlc",
                           state_path=tmp_path / "capture.json",
                           args=[mode], cmd=child, **kw)


def _wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not pred():
        time.sleep(0.02)
    return pred()


def test_start_capture_arms_the_disarms_and_the_report_and_names_the_preset(tmp_path, child):
    cap = _start(tmp_path, child, preset="signalling", meta={"label": "Signalling"})
    try:
        argv = cap.record["argv"]
        assert argv[len(child)] == "/dev/fake-diag"
        for flag in d.CAPTURE_DISARM:
            assert flag in argv
        assert argv[argv.index("--report-json") + 1] == str(tmp_path / "cap.report.json")
        assert argv[argv.index("--capture-preset") + 1] == "signalling"
        saved = json.loads((tmp_path / "capture.json").read_text())
        assert saved["pid"] == cap.pid and saved["label"] == "Signalling"
    finally:
        cap.stop(timeout=5)


def test_no_disarm_means_no_disarm_flags(tmp_path, child):
    cap = _start(tmp_path, child, disarm=False)
    try:
        assert not set(d.CAPTURE_DISARM) & set(cap.record["argv"])
    finally:
        cap.stop(timeout=5)


def test_stop_returns_the_teardown_report_and_records_the_stop(tmp_path, child):
    cap = _start(tmp_path, child)
    assert _wait_for(lambda: cap.status().bytes == 100)
    lines = []
    got = cap.stop(timeout=5, on_progress=lambda done, total, line: lines.append(line))
    assert got["stopped"] and not got["killed"]
    assert got["report"]["logs"]["log"]["verdict"] == "verified"
    assert not cap.alive()
    saved = json.loads((tmp_path / "capture.json").read_text())
    assert saved["killed"] is False and "stopped_at" in saved
    assert lines[0].startswith("Stopping")


def test_another_process_can_load_and_stop_the_capture(tmp_path, child):
    first = _start(tmp_path, child)
    assert _wait_for(lambda: first.status().bytes == 100)   # its SIGTERM handler is in
    again = d.Capture.load(tmp_path / "capture.json")   # e.g. a restarted front end
    assert again is not None and again.alive()
    assert again.stop(timeout=5)["report"] is not None


def test_a_child_that_ignores_sigterm_is_killed_and_has_no_report(tmp_path, child):
    cap = _start(tmp_path, child, mode="stubborn")
    assert _wait_for(lambda: cap.status().bytes == 100)
    got = cap.stop(timeout=1.0)
    assert got["killed"] and got["report"] is None
    assert _wait_for(lambda: not cap.alive())


def test_stop_when_nothing_runs(tmp_path, child):
    cap = _start(tmp_path, child, mode="quick")
    assert _wait_for(lambda: not cap.alive())
    assert cap.stop(timeout=1)["stopped"] is False


def test_status_reports_growth_and_liveness(tmp_path, child):
    cap = _start(tmp_path, child)
    try:
        assert _wait_for(lambda: cap.status().bytes == 100)
        st = cap.status()
        assert st.running and st.rate == 0.0 and st.last_data_s is not None
    finally:
        cap.stop(timeout=5)


def test_load_of_a_missing_state_file_is_none(tmp_path):
    assert d.Capture.load(tmp_path / "nope.json") is None


# ── liveness and reaping (moved with the code from the front end) ────────────

def _state(pid: int) -> "str | None":
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except OSError:
        return None


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs /proc")
def test_a_capture_that_exits_is_reaped_not_left_a_zombie(tmp_path, child):
    # Popen's object is dropped with the child alive, as with a real capture.
    cap = _start(tmp_path, child, mode="quick")
    assert _wait_for(lambda: _state(cap.pid) is None), \
        f"pid {cap.pid} still in /proc as {_state(cap.pid)!r}: never reaped"


def test_alive_for_a_capture_this_process_did_not_start():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)", "diaggulp"])
    try:
        assert d.capture_alive(p.pid)
    finally:
        p.kill()
        p.wait()
    assert not d.capture_alive(p.pid)


def test_alive_right_after_popen_every_time():
    # Straight after Popen, /proc/<pid>/cmdline is often still empty though the
    # child runs (287/300 on Linux 7.1 / Python 3.14).
    misses = 0
    for _ in range(30):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)", "diaggulp"])
        try:
            misses += not d.capture_alive(p.pid)
        finally:
            p.kill()
            p.wait()
    assert misses == 0, f"{misses}/30 fresh captures read as dead"


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs /proc")
def test_a_zombie_diaggulp_is_not_alive():
    p = subprocess.Popen([sys.executable, "-c", "pass", "diaggulp"])
    try:
        assert _wait_for(lambda: d._proc_state(p.pid) == "Z")
        assert not d.capture_alive(p.pid)
    finally:
        p.wait()


_PAD = "x" * 300       # pushes "diaggulp" past any terminal width


@pytest.fixture
def no_procfs(monkeypatch):
    monkeypatch.setattr(d, "_have_procfs", lambda: False)
    monkeypatch.setenv("COLUMNS", "40")


def test_without_procfs_liveness_comes_from_ps(no_procfs):
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)", _PAD, "diaggulp"])
    try:
        assert d.capture_alive(p.pid)
        assert d._proc_state(p.pid) in ("R", "S")
        got = d._ps(p.pid)
        assert got is not None and got[1].endswith(b"diaggulp")   # -ww: not truncated
    finally:
        p.kill()
        p.wait()
    assert not d.capture_alive(p.pid)
    assert d._proc_state(p.pid) == ""


def test_without_procfs_a_non_diaggulp_process_is_not_alive(no_procfs):
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
    try:
        assert not d.capture_alive(p.pid)
    finally:
        p.kill()
        p.wait()


def test_without_procfs_a_zombie_diaggulp_is_not_alive(no_procfs):
    p = subprocess.Popen([sys.executable, "-c", "pass", _PAD, "diaggulp"])
    try:
        assert _wait_for(lambda: d._proc_state(p.pid) == "Z")
        assert not d.capture_alive(p.pid)
    finally:
        p.wait()


def test_have_procfs_follows_the_filesystem(monkeypatch):
    import os.path
    real = os.path.exists
    monkeypatch.setattr(os.path, "exists",
                        lambda p: False if str(p).startswith("/proc") else real(p))
    assert d._have_procfs() is False


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="procfs is Linux-only")
def test_procfs_is_used_where_it_exists(monkeypatch):
    # /proc is cheaper and is what the settle retry was tuned against. Gated on
    # the PLATFORM, not on _have_procfs(): a detection bug must fail here, not skip.
    assert d._have_procfs() is True
    monkeypatch.setattr(d, "_ps", lambda pid: pytest.fail("ps used on a procfs host"))
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)", "diaggulp"])
    try:
        assert d.capture_alive(p.pid)
    finally:
        p.kill()
        p.wait()
