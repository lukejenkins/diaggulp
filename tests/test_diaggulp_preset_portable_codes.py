"""A capture preset's code list is portable: it skips codes a modem does not advertise.

A preset is one code list shared by every front end and every modem. The
Signalling list carries the NR5G RRC code 0xB821, which LTE-only chipsets do not
advertise, so ``diaggulp --capture-preset signalling`` (and
``start_capture(preset="signalling")``) refused to start on them:

    error: log code 0xB821: item 0x821 is out of range for log type 0xB
    (modem advertises 513 codes there)

Measured live on a TCL IK41US (MDM9207): the capture exited
at once, ``Capture.stop()`` said "nothing running" and ``report()`` was None.
With ``--skip-unsupported-log-codes`` the same call armed 7 of 8 codes and both
disarms verified. diagtui already added the flag itself; every other
caller of the shared preset did not. The preset now carries it.

A hand-typed ``--log-code`` list is NOT changed: there the operator named the
codes, and a refused code is a finding they asked for.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import diaggulp as d  # noqa: E402
from diagmunge.presets import CAPTURE_PRESETS  # noqa: E402

SKIP = "--skip-unsupported-log-codes"
WITH_CODES = [n for n, p in CAPTURE_PRESETS.items() if p.log_codes]


def test_there_are_presets_with_code_lists():
    assert "signalling" in WITH_CODES and "gnss" in WITH_CODES


@pytest.mark.parametrize("name", WITH_CODES)
def test_a_preset_with_a_code_list_skips_unadvertised_codes(name):
    argv = d.capture_preset_argv(name)
    assert argv.count(SKIP) == 1
    assert d.build_arg_parser().parse_known_args(["/dev/null", *argv])[0].skip_unsupported_log_codes


@pytest.mark.parametrize("name", [n for n, p in CAPTURE_PRESETS.items() if not p.log_codes])
def test_a_preset_without_a_code_list_does_not_add_it(name):
    assert SKIP not in d.capture_preset_argv(name)


def test_a_hand_typed_code_list_still_refuses_unadvertised_codes():
    args = d.build_arg_parser().parse_args(["/dev/null", "--log-code", "0xB821"])
    assert not args.skip_unsupported_log_codes
