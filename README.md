# diaggulp

> Part of the **[cellular `diag*` toolkit](https://github.com/lukejenkins/cellular#the-diag-toolkit)**: start there for how the capture/decode pieces fit together.

Low-CPU, host-side **Qualcomm DIAG capture**. diaggulp arms the DIAG log
mask and streams the raw HDLC bytes the modem emits straight to a file or
stdout, over USB serial, TCP, or UDP, with minimal host CPU.

diaggulp deliberately does one small thing, the *capture* step, with a
low-CPU implementation and an Apache-2.0 license that makes it easy to embed
in permissively-licensed pipelines. Its output is the plain HDLC-framed DIAG
stream, so it composes with existing host-side decoders.

## Install

From [PyPI](https://pypi.org/project/diaggulp/):

```
pip install diaggulp
pip install "diaggulp[serial]"   # + live USB-serial capture
pip install "diaggulp[decode]"   # + --decode, --pcap-out, --pcap replay
```

The base install needs `diagmunge` (the DIAG transport) and `zstandard`, both
pulled from PyPI. The `serial` and `decode` extras add `pyserial` and
`diaggrok`, imported only when used. `--pcap` replay of a capture file needs
the `decode` extra, for diaggrok's HDLC framer. Each PyPI version is the same
code as the GitHub tag of the same number (`diaggulp==2026.11.28` is tag
`v2026.11.28`).

## Usage

```
# Capture from a USB-serial DIAG port to a file
diaggulp /dev/ttyUSB0 -o capture.dlf

# Capture to stdout, to pipe into a downstream decoder
diaggulp /dev/ttyUSB0 -o -

# Capture over the network from a device that listens for DIAG
diaggulp --transport tcp-connect --host 192.168.1.1 --port 43555 -o capture.dlf

# Capture raw DIAG and also write a live Wireshark pcap (needs the decode extra)
diaggulp /dev/ttyUSB0 -o capture.dlf --pcap-out live.pcap
```

Run `diaggulp --help` for the full option set (transport selection, mask
scope, inline decode, live pcap, NMEA sidecar, and more).

When a capture arms things on the modem (the log mask, event reporting, F3
messages, QSH trace), you can have diaggulp turn them off again on exit and
check that the stream really went quiet. `--report-json PATH` writes the
result of those checks as JSON for a program that does not read stderr:

```
diaggulp /dev/ttyUSB0 -o capture.dlf --disarm-logs-on-exit --report-json report.json
```

## Use from Python

A program (a script, a screen, a GUI) can start a capture, watch it and stop
it without running the command line itself:

```python
from diaggulp import Capture, start_capture

cap = start_capture("/dev/ttyUSB0", "capture.dlf", state_path="capture.state.json")
st = cap.status()          # running, bytes, rate (bytes/s), last_data_s
print(st.running, st.bytes)

# Later, even from another process:
cap = Capture.load("capture.state.json")
result = cap.stop(timeout=30, on_progress=lambda done, total, line: print(line))
print(result["stopped"], result["killed"], result["report"])
```

`start_capture()` runs diaggulp as its own process, so the capture keeps
going if your program exits. `Capture.load()` finds it again from the state
file. `preset=` names a capture preset from `diagmunge.presets`, and `args=`
takes any other diaggulp options. By default (`disarm=True`) the capture
turns off on exit what it turned on, and checks that it did.

`stop()` sends SIGTERM and waits for that cleanup. If the capture has not
exited after `timeout` seconds it is killed, `killed` is `True`, `report` is
`None`, and the modem may still be logging. Otherwise `report` is the
`--report-json` content.

The log mask and event reporting are checked on the stream, under
`report["logs"]["log"]` and `report["logs"]["events"]`, each with a
`verdict`:

| verdict | meaning |
|---|---|
| `verified` | frames were flowing before the disarm and none after it |
| `unverified` | the disarm was sent, but nothing was flowing before it, so the check could not prove anything |
| `still-flowing` | frames still arrive after the disarm: the modem is left armed, and every later reader of the port gets them |
| `unknown` | the port closed before the check could finish |

On a network transport that only listens, `report["logs"]` is
`{"verdict": "passive-transport"}`: nothing was armed, so nothing is checked.
The QSH trace (`report["qsh"]["trace"]`) uses `verified` and `unverified` in
the same sense. The F3 restore (`report["f3"]["verdict"]`) is `verified`,
`not-verified` or `nothing-to-restore`. `report["requested"]` records which
cleanups were asked for, so a missing section means it was not requested.

A modem that stops answering can leave a cleanup command unsent forever, so
the cleanups run under a time limit, `--exit-timeout` (default 60 seconds; 0
turns it off). A third stop signal (SIGINT, SIGTERM or SIGHUP) ends them at
once. Either way diaggulp skips the cleanups that are left, so the modem may
stay armed, still closes the output, and exits with status 4. The report then
has `report["stop_reason"]` = `exit-path-timeout` and
`report["exit_path"]` = `{"reason", "step", "budget_s"}`, where `step` is the
cleanup that did not finish (`post-anchor`, `f3-restore`, `qsh-disarm` or
`logs-disarm`) and `reason` is `exit-path-timeout` or `repeated-stop`.
`report["capture_stop_reason"]` always says why the capture itself ended
(`deadline`, `signal`, `eof` or `broken_pipe`). Otherwise `exit_path` is
`null` and `stop_reason` is the same as `capture_stop_reason`.

## Output & interoperability

The output is the raw, `0x7E`-delimited HDLC frame stream exactly as the
modem emits it, not a re-framed record format. Point any DIAG consumer that
accepts a raw HDLC byte stream at it (for example the `diaggrok` decoders or
another existing host-side decoder).

For a Wireshark-ready view, `--pcap-out PATH` writes a GSMTAP pcap (LTE
RRC/NAS on UDP/4729) live while capturing, alongside a sibling `.nr.pcap`
for NR signalling (Exported-PDU). It runs on a side thread and leaves the
raw `-o` capture untouched; it needs the `decode` extra.

## License

Apache-2.0. See `LICENSE` and `NOTICE`.
