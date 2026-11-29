"""An unsupported ``--log-code`` exits cleanly AND closes the client.

On a TCL IK41US (MDM9607, LTE-only) over libusb, ``--log-code 0xB821`` made
``_narrow_mask_bytes`` raise ``ValueError``. The mask loop only caught
``RuntimeError``, so the error escaped ``main()`` as a traceback and the client
was never closed. The libusb transport re-attaches the kernel driver it
detached only in ``close()``, so the DIAG tty stayed gone until a
manual sysfs bind.

The loud default is deliberate: a typo'd code must not capture nothing
. So the fix keeps exit 2 but makes it a clean error with a hint, and
closes the client on the way out.
"""
from __future__ import annotations

import signal
import sys
from pathlib import Path
from struct import pack, unpack_from

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import diaggulp as d  # noqa: E402

# IK41US / EG25-G-like ranges: type 0xB advertises 513 codes (0x000-0x200).
BITSIZES = tuple(513 if t == 0xB else (1200 if t == 1 else 0) for t in range(16))
STOPS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


@pytest.fixture(autouse=True)
def _restore_signal_handlers():
    saved = {s: signal.getsignal(s) for s in STOPS}
    yield
    for s, h in saved.items():
        signal.signal(s, h)


class _Transport:
    def fileno(self):
        return -1

    def read(self, n):
        return b""

    def close(self):
        pass


class _FakeLibusbClient:
    """RETRIEVE_RANGES answers BITSIZES; records SET_MASKs and close()."""

    def __init__(self):
        self._transport = _Transport()
        self.closed = 0
        self.set_types: list[int] = []

    def _send_recv(self, opcode, payload, timeout, match):
        operation = unpack_from("<3xI", payload)[0]
        hdr = pack(d.LOG_CFG_HDR_FMT, operation, d.LOG_CFG_SUCCESS)
        if operation == d.LOG_CFG_RETRIEVE_RANGES:
            return opcode, hdr + pack("<16I", *BITSIZES)
        self.set_types.append(unpack_from("<I", payload, 7)[0])
        return opcode, hdr

    def close(self):
        self.closed += 1


@pytest.fixture
def client(monkeypatch):
    c = _FakeLibusbClient()
    monkeypatch.setattr(d.DiagClient, "from_libusb",
                        classmethod(lambda cls, *a, **k: c))
    monkeypatch.setattr(d, "_resync_frame_boundary", lambda *a, **k: 0)
    return c


def _main(tmp_path, *extra):
    return d.main(["--transport", "libusb", "--usb-vid", "0x1bbb",
                   "--usb-pid", "0x00b6", "--usb-iface", "1",
                   "-o", str(tmp_path / "cap.hdlc"), "--no-nmea",
                   "--no-disk-check", "--quiet", *extra])


def test_unsupported_code_exits_2_and_closes_the_client(client, tmp_path, capsys):
    rc = _main(tmp_path, "--log-code", "0xB0C0", "--log-code", "0xB821")
    assert rc == 2
    assert client.closed == 1, "client not closed: libusb never re-attaches the driver"
    assert client.set_types == [], "a mask was sent before the refusal"
    err = capsys.readouterr().err
    assert "error: log code 0xB821" in err
    assert "--skip-unsupported-log-codes" in err
    assert "continuing without mask config" not in err
    assert not (tmp_path / "cap.hdlc").exists()


def test_the_refusal_puts_the_callers_signal_handlers_back(client, tmp_path):
    def sentinel(signum, frame):
        pass
    signal.signal(signal.SIGTERM, sentinel)
    assert _main(tmp_path, "--log-code", "0xB821") == 2
    assert signal.getsignal(signal.SIGTERM) is sentinel


def test_the_refusal_is_not_retried(client, tmp_path, monkeypatch):
    calls = []
    real = d._build_narrow_mask

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)
    monkeypatch.setattr(d, "_build_narrow_mask", counting)
    assert _main(tmp_path, "--log-code", "0xB821", "--mask-retries", "3") == 2
    assert len(calls) == 1
