"""A URL in diaggulp's positional ``device`` is a usage error, not a traceback.

The README once showed ``diaggulp tcp://192.168.1.1:43555 -o capture.dlf``. The
positional is a serial path only, so the string reached ``os.open()`` and died
with ``FileNotFoundError`` before any network I/O. ``main`` now refuses a
``scheme://`` positional with exit 2 and names the transport flags to use.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import diaggulp as d  # noqa: E402


@pytest.mark.parametrize("device", [None, "", "/dev/ttyUSB0", "COM3", "/dev/cu.usbmodem1"])
def test_a_serial_path_is_not_a_url_error(device):
    assert d._device_url_error(device) is None


def test_tcp_url_names_both_tcp_transports_with_its_host_and_port():
    msg = d._device_url_error("tcp://192.0.2.1:43555")
    assert msg is not None
    assert "--transport tcp-connect --host 192.0.2.1 --port 43555" in msg
    assert "--transport tcp --port 43555" in msg


def test_udp_url_names_the_udp_listen_transport():
    msg = d._device_url_error("udp://0.0.0.0:12399")
    assert "--transport udp-listen --port 12399" in msg


def test_unknown_scheme_still_refused_with_generic_hint():
    msg = d._device_url_error("ssh://modem")
    assert msg is not None and "--transport" in msg


def test_main_exits_2_before_opening_anything(monkeypatch, capsys):
    # Any transport open would be a regression: the guard runs right after parse.
    def boom(*a, **k):
        raise AssertionError("main opened something for a URL device")

    monkeypatch.setattr(d.os, "open", boom)
    with pytest.raises(SystemExit) as exc:
        d.main(["tcp://192.0.2.1:43555", "-o", "/dev/null"])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "not a URL" in err and "tcp-connect" in err
    assert "Traceback" not in err


def test_help_has_no_hard_coded_dot_py_prog():
    # prog follows argv[0]; it must not be pinned to "diaggulp.py".
    # Compare with argparse's own default, not basename(argv[0]): on Python
    # 3.14 a run under `python -m pytest` defaults prog to "python -m pytest",
    # while argv[0] is pytest's __main__.py.
    prog = d.build_arg_parser().prog
    assert prog == argparse.ArgumentParser().prog
    assert prog != "diaggulp.py" or Path(sys.argv[0]).name == "diaggulp.py"
