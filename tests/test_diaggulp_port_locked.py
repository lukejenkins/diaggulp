"""diaggulp on a serial port another program has locked: one line, exit 1."""
import fcntl
import importlib.metadata
import os
import subprocess
import sys
import termios

import pytest

from _diaggulp_path import DIAGGULP_PY

try:        # not importorskip: another test file can leave a stub in sys.modules
    importlib.metadata.version("pyserial")
except importlib.metadata.PackageNotFoundError:
    pytest.skip("pyserial is not installed", allow_module_level=True)


def test_a_locked_port_is_one_error_line(tmp_path):
    master, slave = os.openpty()
    try:
        fcntl.flock(slave, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = termios.tcgetattr(slave)
        r = subprocess.run([sys.executable, DIAGGULP_PY, os.ttyname(slave),
                            "-o", str(tmp_path / "x.dlf")],
                           capture_output=True, text=True, timeout=60)
        assert termios.tcgetattr(slave) == before
    finally:
        os.close(master)
        os.close(slave)
    assert r.returncode == 1, r.stderr
    assert "locked by another program" in r.stderr
    assert "Traceback" not in r.stderr
