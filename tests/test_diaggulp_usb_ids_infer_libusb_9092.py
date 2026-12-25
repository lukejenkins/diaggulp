"""diaggulp: ``--usb-vid``/``--usb-pid`` alone select the libusb transport.

``--transport`` defaults to ``serial``. Given only the USB ids, diaggulp used to
resolve to serial, find no device path, and exit 2 ("no running qcseriald-darwin
DIAG port found on macOS"). Backgrounded on an unattended survey, that is a run
that exits at once with no capture.
``diag_ts_f_anchor.py`` already infers libusb from the same flags.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import diaggulp as d  # noqa: E402

UML290 = ["--usb-vid", "0x106c", "--usb-pid", "0x3718"]


def _infer(*argv: str):
    args = d.build_arg_parser().parse_args(list(argv))
    msg = d._infer_libusb_transport(args, list(argv))
    return args, msg


def test_usb_ids_alone_select_libusb():
    args, msg = _infer(*UML290, "--usb-iface", "2", "-o", "x.dlf")
    assert args.transport == "libusb"
    assert msg and "106c:3718" in msg


@pytest.mark.parametrize("argv", [
    ["--transport", "serial", *UML290],
    ["--transport=serial", *UML290],
])
def test_explicit_transport_wins(argv):
    args, msg = _infer(*argv)
    assert args.transport == "serial"
    assert msg is None


def test_positional_device_keeps_serial():
    args, msg = _infer("/dev/ttyUSB0", *UML290)
    assert args.transport == "serial"
    assert msg is None


@pytest.mark.parametrize("argv", [["--usb-vid", "0x106c"], ["--usb-pid", "0x3718"], []])
def test_partial_or_no_ids_keep_the_serial_default(argv):
    args, msg = _infer(*argv)
    assert args.transport == "serial"
    assert msg is None


class _Opened(Exception):
    pass


def test_main_dispatches_to_from_libusb(monkeypatch, capsys, tmp_path):
    """End to end through ``main``: the ids alone reach ``DiagClient.from_libusb``."""
    seen = {}

    def fake_from_libusb(vid, pid, **kw):
        seen.update(vid=vid, pid=pid, **kw)
        raise _Opened

    monkeypatch.setattr(d.DiagClient, "from_libusb", staticmethod(fake_from_libusb))
    with pytest.raises(_Opened):
        d.main([*UML290, "--usb-iface", "2", "--no-disk-check",
                "-o", str(tmp_path / "c.dlf")])
    assert (seen["vid"], seen["pid"], seen["iface"]) == (0x106C, 0x3718, 2)
    err = capsys.readouterr().err
    assert "using --transport libusb" in err
    assert "requires a device path" not in err
