"""A ``DIAG_BAD_CMD_F`` reply to the log-mask handshake is a named, retryable
failure, not a bare ``AssertionError``.

On a MikroTik R11e-LTE-US (MDM9207) ``diaggulp --log-code 0xB0C0`` died with::

    Modem returned DIAG_BAD_CMD_F (0x13) for opcode 0x73; echoed payload = 600d0a5e...
    AssertionError   (assert operation == LOG_CFG_RETRIEVE_RANGES)

Two defects, one of them in the issue's own diagnosis:

* The echo starts with ``0x60``, not ``0x73``. ``600d0a5e409e`` is the stale-prefix
  signature later documented on an EG25-G: leftover bytes in the modem's
  RX buffer glued in front of the request. The modem did NOT reject the
  range-retrieve opcode — the full-mask run that "worked" sent the very same
  request, on a buffer the failed run had already drained.
* ``_, resp = result`` discarded the reply opcode, so the BAD_CMD echo was
  unpacked as a LOG_CONFIG header and a bare ``assert`` fired. ``AssertionError``
  is not ``RuntimeError``, so it also escaped the ``--mask-retries`` loop — the
  mechanism that would have recovered on the second attempt.

The open-time resync removes the usual source of the stale prefix; this
makes the handshake survive one anyway, and makes a genuine rejection say so.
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

BITSIZES = tuple(513 if t == 0xB else (1200 if t == 1 else 0) for t in range(16))
STALE_PREFIX = bytes.fromhex("600d0a5e409e")     # the stale-prefix echo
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


class _Client:
    """Answers the first ``bad_replies`` LOG_CONFIG requests with BAD_CMD whose
    echo is ``echo_prefix + <opcode> + <request>``, then answers normally."""

    def __init__(self, bad_replies=1, echo_prefix=STALE_PREFIX, bad_on=None):
        self._transport = _Transport()
        self.bad_left = bad_replies
        self.echo_prefix = echo_prefix
        self.bad_on = bad_on            # None = any sub-op; else only this one
        self.set_types: list[int] = []
        self.closed = 0

    def _send_recv(self, opcode, payload, timeout, match):
        operation = unpack_from("<3xI", payload)[0]
        if self.bad_left and (self.bad_on is None or self.bad_on == operation):
            self.bad_left -= 1
            return d.DIAG_BAD_CMD_F, self.echo_prefix + bytes([opcode]) + payload
        hdr = pack(d.LOG_CFG_HDR_FMT, operation, d.LOG_CFG_SUCCESS)
        if operation == d.LOG_CFG_RETRIEVE_RANGES:
            return opcode, hdr + pack("<16I", *BITSIZES)
        self.set_types.append(unpack_from("<I", payload, 7)[0])
        return opcode, hdr

    def close(self):
        self.closed += 1


# --- unit level: every handshake step names a BAD_CMD instead of asserting ---

@pytest.mark.parametrize("build", [
    lambda c: d._build_narrow_mask(c, [0xB0C0]),
    lambda c: d._build_all_logs_mask(c),
], ids=["narrow", "all_logs"])
def test_stale_prefix_bad_cmd_on_retrieve_is_a_runtime_error(build):
    with pytest.raises(RuntimeError) as ei:
        build(_Client())
    msg = str(ei.value)
    assert "DIAG_BAD_CMD_F" in msg
    assert "RETRIEVE_RANGES" in msg
    assert "stale bytes" in msg, "the stale-prefix cause must be named"


@pytest.mark.parametrize("build", [
    lambda c: d._build_narrow_mask(c, [0xB0C0]),
    lambda c: d._build_all_logs_mask(c),
], ids=["narrow", "all_logs"])
def test_genuine_rejection_names_the_firmware_not_stale_bytes(build):
    with pytest.raises(RuntimeError) as ei:
        build(_Client(echo_prefix=b""))       # echo starts with 0x73 itself
    msg = str(ei.value)
    assert "DIAG_BAD_CMD_F" in msg
    assert "unsupported" in msg
    assert "stale bytes" not in msg


@pytest.mark.parametrize("build", [
    lambda c: d._build_narrow_mask(c, [0xB0C0]),
    lambda c: d._build_all_logs_mask(c),
], ids=["narrow", "all_logs"])
def test_bad_cmd_on_set_mask_is_named_too(build):
    c = _Client(bad_on=d.LOG_CFG_SET_MASK)
    with pytest.raises(RuntimeError) as ei:
        build(c)
    msg = str(ei.value)
    assert "DIAG_BAD_CMD_F" in msg and "SET_MASK" in msg
    # Not the old misleading "Unexpected SET_MASK response opcode <garbage>".
    assert "Unexpected SET_MASK response opcode" not in msg


# --- main() level: the retry loop now sees it, and recovers ---

@pytest.fixture
def patched(monkeypatch):
    holder = {}

    def make(**kw):
        c = _Client(**kw)
        holder["c"] = c
        monkeypatch.setattr(d.DiagClient, "from_libusb",
                            classmethod(lambda cls, *a, **k: c))
        return c
    monkeypatch.setattr(d, "_resync_frame_boundary", lambda *a, **k: 0)
    return make


class _StopAfterMask(Exception):
    pass


def _main_until_mask(monkeypatch, tmp_path, *extra):
    """Drive main() through the log-mask step and stop at the next one (the
    same pattern as the client-arms-mask tests), so the capture loop
    never selects on the fake fd."""
    def _stop(*a, **k):
        raise _StopAfterMask()
    monkeypatch.setattr(d, "_apply_f3_arming", _stop)
    with pytest.raises(_StopAfterMask):
        d.main(["--transport", "libusb", "--usb-vid", "0x2cd2",
                "--usb-pid", "0x0002", "--usb-iface", "0",
                "-o", str(tmp_path / "cap.hdlc"), "--no-nmea",
                "--no-disk-check", "--quiet",
                "--mask-retry-delay", "0", *extra])


def test_narrow_mask_recovers_on_retry_after_a_stale_prefix(
        patched, monkeypatch, tmp_path, capsys):
    c = patched(bad_replies=1)
    _main_until_mask(monkeypatch, tmp_path,
                     "--log-code", "0xB0C0", "--mask-retries", "1")
    err = capsys.readouterr().err
    assert "attempt 1/2" in err and "DIAG_BAD_CMD_F" in err
    assert "stale bytes" in err, "the warning must name the stale-prefix cause"
    assert 0xB in c.set_types, "the retry never armed the narrow mask"
    assert "continuing without mask config" not in err


def test_a_persistent_rejection_ends_in_the_existing_no_mask_fallback(
        patched, monkeypatch, tmp_path, capsys):
    patched(bad_replies=99, echo_prefix=b"")
    _main_until_mask(monkeypatch, tmp_path,
                     "--log-code", "0xB0C0", "--mask-retries", "1")
    err = capsys.readouterr().err
    assert "attempt 2/2" in err and "unsupported" in err
    assert "continuing without mask config" in err


def test_a_reply_for_the_wrong_sub_operation_is_named_not_unpacked():
    """Defence behind the transport's ``match=`` filter: a client whose
    ``_send_recv`` ignores ``match`` must not get a SET_MASK reply read as
    RETRIEVE_RANGES bitsizes."""
    class _Aliasing(_Client):
        def _send_recv(self, opcode, payload, timeout, match):
            return opcode, pack(d.LOG_CFG_HDR_FMT, d.LOG_CFG_SET_MASK,
                                d.LOG_CFG_SUCCESS) + pack("<16I", *BITSIZES)
    with pytest.raises(RuntimeError, match=r"sub-operation 3, expected 1"):
        d._build_narrow_mask(_Aliasing(bad_replies=0), [0xB0C0])
