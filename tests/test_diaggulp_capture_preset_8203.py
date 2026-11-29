"""``--capture-preset NAME``: the shared capture presets as diaggulp options.

The presets are data in ``diagmunge.presets.CAPTURE_PRESETS`` (which log codes;
F3, QSH trace and QSH enable on or off). ``capture_preset_argv`` is where that
data meets diaggulp's own options, and ``main()`` expands ``--capture-preset``
in place before parsing, so a front end passes a name, not a flag table.

The expected option lists below are the table a front end used to carry itself.
Pinning them byte for byte means moving the table into shared data changed
nothing a capture arms.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import diaggulp as d  # noqa: E402
from diagmunge.presets import CAPTURE_PRESETS  # noqa: E402

_SIGNALLING = ["--log-code", "0xB0C0", "--log-code", "0xB821",
               "--log-code", "0xB0EC", "--log-code", "0xB0ED",
               "--log-code", "0xB0E2", "--log-code", "0xB0E3",
               "--log-code", "0x713A", "--log-code", "0xB193",
               "--skip-unsupported-log-codes"]   # a shared list is portable (see
               # test_diaggulp_preset_portable_codes.py): the one intended change
EXPECTED = {
    "everything": [],
    "signalling": ["--no-qsh-trace", "--no-qsh-enable", "--no-ext-msg-f3", *_SIGNALLING],
    "signalling_f3": ["--no-qsh-trace", "--no-qsh-enable", *_SIGNALLING],
    "debug": ["--no-mask"],
    "gnss": ["--no-qsh-trace",
             "--log-code", "0x1476", "--log-code", "0x1477", "--log-code", "0x1478",
             "--log-code", "0x1480", "--log-code", "0x1756", "--log-code", "0x1886",
             "--log-code", "0x1C8F", "--skip-unsupported-log-codes"],
}


def test_every_preset_is_pinned():
    assert set(CAPTURE_PRESETS) == set(EXPECTED)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_each_preset_maps_to_the_options_it_always_had(name):
    assert d.capture_preset_argv(name) == EXPECTED[name]


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_each_preset_parses_with_the_real_parser(name):
    args, unknown = d.build_arg_parser().parse_known_args(d.capture_preset_argv(name))
    assert unknown == []
    p = CAPTURE_PRESETS[name]
    assert args.ext_msg_f3 is p.f3
    assert args.qsh_trace is p.qsh_trace
    assert args.qsh_enable is p.qsh_enable
    assert args.no_mask is (p.log_codes == ())


def test_expansion_is_in_place_so_later_options_still_apply():
    got = d.expand_capture_preset(["/dev/ttyUSB0", "--capture-preset", "debug", "-o", "x.hdlc"])
    assert got == ["/dev/ttyUSB0", "--no-mask", "-o", "x.hdlc"]
    assert d.expand_capture_preset(["--capture-preset=debug"]) == ["--no-mask"]


def test_an_unknown_name_is_left_for_argparse_to_refuse():
    assert d.expand_capture_preset(["--capture-preset", "nope"]) == ["--capture-preset", "nope"]
    with pytest.raises(SystemExit):
        d.build_arg_parser().parse_args(["--capture-preset", "nope"])
    with pytest.raises(KeyError):
        d.capture_preset_argv("nope")


def test_main_expands_the_preset_before_parsing(monkeypatch):
    seen = {}

    class Stop(Exception):
        pass

    class Parser:
        def parse_args(self, argv):
            seen["argv"] = argv
            raise Stop

    monkeypatch.setattr(d, "build_arg_parser", lambda: Parser())
    with pytest.raises(Stop):
        d.main(["/dev/null", "--capture-preset", "signalling", "--skip-unsupported-log-codes"])
    assert seen["argv"] == ["/dev/null", *EXPECTED["signalling"], "--skip-unsupported-log-codes"]
