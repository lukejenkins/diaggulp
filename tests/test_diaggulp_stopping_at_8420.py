"""Capture.stop() records ``stopping_at`` BEFORE it signals the capture.

diagtui flagged a user Stop as "Capture ended by itself": diaggulp exited on the
SIGTERM before ``stop()`` wrote ``stopped_at``, and a redraw in that gap saw a
dead pid with no stop recorded. The fix writes ``stopping_at`` first. The
stand-in child (named ``fake_diaggulp.py`` so the liveness check accepts it)
reads the state file from inside its SIGTERM handler, so the test sees the file
exactly as any other reader could at the moment the process starts to exit.
"""
from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import diaggulp as d  # noqa: E402

_CHILD = textwrap.dedent("""
    import json, os, signal, sys, time
    argv = sys.argv[1:]
    out = argv[argv.index("-o") + 1]
    state = os.path.join(os.path.dirname(out), "capture.json")
    def stop(*_):
        with open(state) as fh:
            seen = json.load(fh)
        with open(out + ".seen", "w") as fh:
            json.dump(seen, fh)
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    open(out + ".ready", "w").close()
    while True:
        time.sleep(0.02)
""")


def test_the_stop_is_on_record_when_the_capture_receives_sigterm(tmp_path):
    child = tmp_path / "fake_diaggulp.py"
    child.write_text(_CHILD)
    out = tmp_path / "cap.hdlc"
    cap = d.start_capture("/dev/fake-diag", out, state_path=tmp_path / "capture.json",
                          cmd=[sys.executable, str(child)])
    import time
    end = time.monotonic() + 5
    while time.monotonic() < end and not Path(str(out) + ".ready").exists():
        time.sleep(0.02)
    got = cap.stop(timeout=5)
    assert got["stopped"] and not got["killed"]
    seen = json.loads(Path(str(out) + ".seen").read_text())
    assert "stopping_at" in seen, "SIGTERM arrived before the stop was recorded"
    assert "stopped_at" not in seen
    final = json.loads((tmp_path / "capture.json").read_text())
    assert "stopping_at" in final and "stopped_at" in final
