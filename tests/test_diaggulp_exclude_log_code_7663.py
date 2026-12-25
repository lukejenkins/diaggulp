"""``--exclude-log-code``: the all-logs mask minus named codes.

A TCL MW513U (SDX62) crashes when log code 0x1D48 is armed, so the bit
must be off on every path that arms the full mask, and the flag must be refused
wherever diaggulp would not set the mask.
"""
from __future__ import annotations

import sys
from pathlib import Path
from struct import pack, unpack_from

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import diaggulp as d  # noqa: E402

# RETRIEVE_RANGES reports inclusive last items: type 1 up to 0x1FFF, 0xB to 0xB9FF.
LAST_ITEMS = [0] * 16
LAST_ITEMS[1], LAST_ITEMS[0xB] = 0xFFF, 0x9FF


class _FakeClient:
    """Answers RETRIEVE_RANGES and records every SET_MASK payload by log type."""

    def __init__(self):
        self.masks = {}

    def _send_recv(self, opcode, payload, timeout, match):
        operation = unpack_from("<3xI", payload)[0]
        hdr = pack(d.LOG_CFG_HDR_FMT, operation, d.LOG_CFG_SUCCESS)
        if operation == d.LOG_CFG_RETRIEVE_RANGES:
            return opcode, hdr + pack("<16I", *LAST_ITEMS)
        log_type, _items = unpack_from("<II", payload, 7)
        self.masks[log_type] = payload[15:]
        return opcode, hdr


def _is_set(masks, code):
    item = code & 0xFFF
    return bool(masks[code >> 12][item // 8] & (1 << (item % 8)))


def test_only_the_excluded_bit_is_cleared(capsys):
    full, cut = _FakeClient(), _FakeClient()
    d._build_all_logs_mask(full)
    d._build_all_logs_mask(cut, frozenset({0x1D48}))
    assert _is_set(full.masks, 0x1D48) and not _is_set(cut.masks, 0x1D48)
    differing = [(t, i) for t in full.masks for i in range(len(full.masks[t]))
                 if full.masks[t][i] != cut.masks[t][i]]
    assert differing == [(1, 0xD48 // 8)]
    assert _is_set(cut.masks, 0x1D47) and _is_set(cut.masks, 0x1D49)
    assert "excluded: 0x1D48" in capsys.readouterr().err


def test_telit_quirk_path_clears_it_too(monkeypatch):
    sent = {}
    monkeypatch.setattr(d, "_telit_retrieve_ranges",
                        lambda c: tuple(n + 1 if n else 0 for n in LAST_ITEMS))
    monkeypatch.setattr(d, "_telit_set_mask",
                        lambda c, t, n, mask: sent.__setitem__(t, mask))
    d._build_all_logs_mask_telit(object(), frozenset({0x1D48}))
    assert not _is_set(sent, 0x1D48) and _is_set(sent, 0x1D47)


def test_code_the_modem_does_not_advertise_is_a_no_op():
    mask = d._all_logs_mask_bytes(0x100)
    assert d._clear_excluded_codes(mask, 1, frozenset({0x1D48, 0xB0C0})) == (mask, [])


@pytest.mark.parametrize("extra", [
    ["--no-mask"], ["--passive"], ["--log-code", "0xB0C0"],
    ["--transport", "tcp-connect", "--tcp-host", "127.0.0.1"],
])
def test_refused_where_it_could_not_apply(extra, capsys):
    with pytest.raises(SystemExit) as exc:
        d.main(["--exclude-log-code", "0x1D48", *extra])
    assert exc.value.code == 2
    assert "--exclude-log-code" in capsys.readouterr().err


def test_every_all_logs_call_in_main_passes_the_exclusion():
    """The serial reconnect re-arms the mask; it must not re-arm 0x1D48."""
    import inspect
    src = inspect.getsource(d.main)
    assert src.count("_build_all_logs_mask") == 4
    assert src.count("exclude_codes)") >= 3
