"""The start VERNO anchor is sent right after the log mask is armed.

Log records flow from the moment the log mask is armed. diaggulp used to arm
F3, QSH and the event mask first and only then send the start anchor, so on a
full-mask C505 capture the first records predated the anchor by 2.6 s. A
correlator that pins the first record to that anchor reads the gap as clock
slope (+0.67%, 3.2 s at the last record).

The modem is stubbed with the setup-stop harness, which records the
order of every arming call.
"""
from __future__ import annotations

import signal
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import diaggulp as d  # noqa: E402
from test_diaggulp_setup_stop_5096 import STOPS, _stub  # noqa: E402

ARMING = ("_apply_f3_arming", "_enable_qsh_trace", "_enable_qsh_metrics",
          "_enable_events", "_arm_event_mask")


@pytest.fixture(autouse=True)
def _restore_signal_handlers():
    saved = {s: signal.getsignal(s) for s in STOPS}
    yield
    for s, h in saved.items():
        signal.signal(s, h)


def _run(monkeypatch, tmp_path, *extra):
    calls: list[str] = []
    _stub(monkeypatch, stage="", sig=None, calls=calls)
    rc = d.main(["/dev/null", "-o", str(tmp_path / "cap.bin"), "--no-nmea",
                 "--no-disk-check", "--quiet", "--qsh-trace", "--qsh-enable",
                 "--events-enable", *extra])
    return rc, calls


def test_the_pre_anchor_directly_follows_the_log_mask(monkeypatch, tmp_path):
    rc, calls = _run(monkeypatch, tmp_path)
    assert rc == 0
    i_mask = calls.index("_build_all_logs_mask")
    i_anchor = calls.index("_emit_boundary_anchor")
    assert i_anchor == i_mask + 1, calls


def test_every_other_plane_is_armed_after_the_pre_anchor(monkeypatch, tmp_path):
    rc, calls = _run(monkeypatch, tmp_path)
    i_anchor = calls.index("_emit_boundary_anchor")
    for name in ARMING:
        assert name in calls, f"{name} never ran: the order check would be vacuous"
        assert calls.index(name) > i_anchor, (name, calls)


def test_the_post_anchor_still_comes_after_the_read_loop(monkeypatch, tmp_path):
    rc, calls = _run(monkeypatch, tmp_path)
    assert calls.index("READ_LOOP") < calls.index("post_anchor")


def test_no_output_means_no_anchor_at_any_point(monkeypatch, tmp_path):
    """Moving the anchor earlier must not move it past the --output requirement."""
    calls: list[str] = []
    _stub(monkeypatch, stage="", sig=None, calls=calls)
    monkeypatch.setattr(d.sys, "stdout", type("S", (), {
        "buffer": type("B", (), {"fileno": staticmethod(lambda: 1)})()})())
    d.main(["/dev/null", "--no-nmea", "--no-disk-check", "--quiet"])
    assert "_emit_boundary_anchor" not in calls


def test_anchor_frame_none_sends_no_anchor(monkeypatch, tmp_path):
    rc, calls = _run(monkeypatch, tmp_path, "--anchor-frame", "none")
    assert "_emit_boundary_anchor" not in calls and "post_anchor" not in calls
