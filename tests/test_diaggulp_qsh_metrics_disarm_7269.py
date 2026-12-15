"""diaggulp ``--disarm-qsh-on-exit`` also undoes the 0x9002 QSH-metrics enable.

Observed on a MiFi 8800L (SDX20): a capture enabled QSH metrics (status 0); the
exit disarm cleared only the 0x9001 trace maskset, and the metrics enable stayed
latched until a power-cycle. Each arm is undone only when this run armed it.
"""

import importlib.util
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from _diaggulp_path import DIAGGULP_PY  # noqa: E402  (the tree's, else the installed one)
_SPEC = importlib.util.spec_from_file_location(
    "diaggulp_7269", DIAGGULP_PY)
diaggulp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(diaggulp)

from diagmunge.diag_cmd import build_qsh_metrics_disable, build_qsh_metrics_enable  # noqa: E402

DISABLE = build_qsh_metrics_disable()
ENABLE = build_qsh_metrics_enable()


def _reply(status: int) -> tuple:
    return (0x4B, DISABLE[1:4] + status.to_bytes(4, "little"))


class Fake:
    def __init__(self, result="reply", status=0):
        self.result, self.status, self.sent = result, status, []

    def _send_recv(self, op, payload, timeout=5.0):
        self.sent.append(bytes([op]) + payload)
        if self.result == "timeout":
            return None
        if self.result == "badcmd":
            return (0x13, b"")
        if self.result == "raise":
            raise OSError("port gone")
        return _reply(self.status)


def test_disable_sends_the_0x9002_off_frame_and_reports_ok(capsys):
    c = Fake()
    assert diaggulp._disarm_qsh_metrics(c) == "ok"
    assert c.sent == [DISABLE]
    assert "ACK only" in capsys.readouterr().err


def test_disable_failures_never_raise_and_say_left_enabled(capsys):
    for result, want in (("timeout", "no-reply"), ("badcmd", "rejected"),
                         ("raise", "raised")):
        assert diaggulp._disarm_qsh_metrics(Fake(result)) == want
        assert "LEFT ENABLED" in capsys.readouterr().err
    assert diaggulp._disarm_qsh_metrics(Fake(status=3)) == "status 3"


def test_enable_reports_whether_this_run_enabled_metrics():
    assert diaggulp._enable_qsh_metrics(Fake()) is True
    assert diaggulp._enable_qsh_metrics(Fake(status=2)) is False
    assert diaggulp._enable_qsh_metrics(Fake("badcmd")) is False
    assert diaggulp._enable_qsh_metrics(Fake("timeout")) is False
    assert diaggulp._enable_qsh_metrics(Fake("raise")) is False


def test_exit_disarm_undoes_metrics_when_only_metrics_were_armed(monkeypatch):
    trace_calls = []
    monkeypatch.setattr(diaggulp, "_disarm_qsh_trace",
                        lambda c, **k: trace_calls.append(c) or True)
    c = Fake()
    v = diaggulp._qsh_exit_disarm(c, trace_armed=False, metrics_armed=True)
    assert v == {"trace": "not-armed-here", "metrics": "ok"}
    assert c.sent == [DISABLE] and trace_calls == []


def test_exit_disarm_undoes_both_when_both_were_armed(monkeypatch):
    """The bug: trace cleared, metrics left on."""
    monkeypatch.setattr(diaggulp, "_disarm_qsh_trace", lambda c, **k: True)
    c = Fake()
    v = diaggulp._qsh_exit_disarm(c, trace_armed=True, metrics_armed=True)
    assert v == {"trace": "verified", "metrics": "ok"}
    assert DISABLE in c.sent


def test_exit_disarm_leaves_metrics_alone_when_this_run_did_not_enable_them(monkeypatch):
    monkeypatch.setattr(diaggulp, "_disarm_qsh_trace", lambda c, **k: False)
    c = Fake()
    v = diaggulp._qsh_exit_disarm(c, trace_armed=True, metrics_armed=False)
    assert v == {"trace": "unverified", "metrics": "not-armed-here"}
    assert DISABLE not in c.sent


def test_exit_disarm_with_nothing_armed_sends_nothing(capsys):
    c = Fake()
    v = diaggulp._qsh_exit_disarm(c, trace_armed=False, metrics_armed=False)
    assert v == {"trace": "not-armed-here", "metrics": "not-armed-here"}
    assert c.sent == []
    assert "armed neither" in capsys.readouterr().err


def test_trace_disarm_raising_still_disables_metrics(monkeypatch):
    def boom(c, **k):
        raise OSError("gone")
    monkeypatch.setattr(diaggulp, "_disarm_qsh_trace", boom)
    c = Fake()
    v = diaggulp._qsh_exit_disarm(c, trace_armed=True, metrics_armed=True)
    assert v == {"trace": "raised", "metrics": "ok"}
