"""``--skip-unsupported-log-codes``: drop codes the modem does not advertise.

diagtui's Signalling preset lists NR5G RRC (0xB821). A Quectel EG25-G (LTE-only
MDM9607) advertises 513 type-0xB codes, so the narrow mask refused the whole
capture. The loud default stays (a typo'd ``--log-code`` must not silently
capture nothing); the flag is opt-in for callers with a cross-modem list.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import diaggulp as d  # noqa: E402

# EG25-G-like ranges: type 0xB advertises 513 codes (items 0x000-0x200).
BITSIZES = tuple(513 if t == 0xB else (1200 if t == 1 else 0) for t in range(16))


def test_drop_splits_supported_from_unsupported():
    kept, dropped = d._drop_unsupported_codes(
        BITSIZES, [0xB0C0, 0xB821, 0x713A, 0x1476, 0xB193])
    assert kept == [0xB0C0, 0x1476, 0xB193]
    # 0xB821: item past the type's range; 0x713A: type 7 advertises nothing
    assert dropped == [0xB821, 0x713A]


def test_item_at_the_last_advertised_index_is_kept():
    kept, dropped = d._drop_unsupported_codes(BITSIZES, [0xB200, 0xB201])
    assert kept == [0xB200] and dropped == [0xB201]


def test_type_past_the_table_is_dropped():
    kept, dropped = d._drop_unsupported_codes(BITSIZES[:12], [0xC001, 0xB0C0])
    assert kept == [0xB0C0] and dropped == [0xC001]


def test_default_still_refuses_an_unsupported_code():
    with pytest.raises(ValueError, match="0xB821"):
        d._narrow_mask_bytes(BITSIZES, [0xB0C0, 0xB821])


class _FakeClient:
    """Answers RETRIEVE_RANGES with BITSIZES and every SET_MASK with success."""

    def __init__(self):
        self.set_types = []

    def _send_recv(self, opcode, payload, timeout, match):
        from struct import pack, unpack_from
        operation = unpack_from("<3xI", payload)[0] if len(payload) >= 7 else None
        hdr = pack(d.LOG_CFG_HDR_FMT, operation, d.LOG_CFG_SUCCESS)
        if operation == d.LOG_CFG_RETRIEVE_RANGES:
            return opcode, hdr + pack("<16I", *BITSIZES)
        self.set_types.append(unpack_from("<I", payload, 7)[0])
        return opcode, hdr


def test_build_narrow_mask_skips_and_warns(capsys):
    c = _FakeClient()
    d._build_narrow_mask(c, [0xB0C0, 0xB821], skip_unsupported=True)
    err = capsys.readouterr().err
    assert "skipped 1 log code(s) this modem does not advertise: 0xB821" in err
    assert "subscribed to 1 log code(s)" in err
    assert sorted(c.set_types) == [1, 0xB]       # every advertised type still written


def test_build_narrow_mask_refuses_when_nothing_is_left():
    with pytest.raises(ValueError, match="none of the requested log codes"):
        d._build_narrow_mask(_FakeClient(), [0xB821], skip_unsupported=True)


def test_build_narrow_mask_default_still_raises():
    with pytest.raises(ValueError, match="0xB821"):
        d._build_narrow_mask(_FakeClient(), [0xB0C0, 0xB821])


def test_flag_parses():
    p = d.build_arg_parser()
    assert p.parse_args(["/dev/null"]).skip_unsupported_log_codes is False
    assert p.parse_args(["/dev/null", "--skip-unsupported-log-codes"]
                        ).skip_unsupported_log_codes is True
