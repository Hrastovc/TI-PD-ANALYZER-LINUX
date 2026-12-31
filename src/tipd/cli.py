"""Command line interface."""

from __future__ import annotations

import argparse
import grp
import os
import signal
import sys
import threading
import time
from pathlib import Path

from . import __version__, export, host, pda, render, sim
from .device import FIFO_SIZE, PID, REGISTERS, VID, Analyzer, list_analyzers
from .libusb import UsbError
from .render import NOISE, Style
from .session import Session

# must sort before 73-seat-late.rules, which is what acts on TAG+="uaccess"
UDEV_PATH = "/etc/udev/rules.d/70-ti-pd-analyzer.rules"
UDEV_RULE = (
    f'SUBSYSTEM=="usb", ATTR{{idVendor}}=="{VID:04x}", ATTR{{idProduct}}=="{PID:04x}", '
    'MODE="0660", GROUP="plugdev", TAG+="uaccess"'
)
NO_MATCH = 3  # exit status when --until never matched


class Interrupt:
    """Turns the first Ctrl-C into a clean stop; a second one interrupts for real."""

    def __init__(self):
        self.event = threading.Event()

    def __enter__(self):
        self._old = signal.signal(signal.SIGINT, self._hit)
        self._term = signal.signal(signal.SIGTERM, self._hit)
        return self.event

    def _hit(self, *_):
        if self.event.is_set():
            raise KeyboardInterrupt
        self.event.set()

    def __exit__(self, *exc):
        signal.signal(signal.SIGINT, self._old)
        signal.signal(signal.SIGTERM, self._term)


def cmd_list(a) -> int:
    found = list_analyzers()
    for d in found:
        print(f"{d.serial or '?'}  {d.product or 'TI-PD-ANALYZER'}  {d.node}" + (f"  ({d.error})" if d.error else ""))
    if not found:
        print("No analyzer found.", file=sys.stderr)
    return 0 if found else 1


def cmd_info(a) -> int:
    with Analyzer(a.serial) as dev:
        for k, v in dev.info().items():
            print(f"{k:<9} {('yes' if v else 'NO') if isinstance(v, bool) else v}")
        if a.registers:
            print()
            for reg, (name, n) in REGISTERS.items():
                raw = dev.read_register(reg, n)
                text = "".join(chr(b) if 32 <= b < 127 else "." for b in raw)
                print(f"0x{reg:02X} {name:<20} {raw.hex(' ')}  {text}")
    return 0


def cmd_doctor(a) -> int:
    st, bad = Style(), 0

    def check(ok: bool | None, text: str, fix: str = ""):
        nonlocal bad
        bad += ok is False
        mark = st("ok  ", "green") if ok else st("note", "yellow") if ok is None else st("FAIL", "red")
        print(f"{mark}  {text}" + (f"\n      {fix}" if fix and not ok else ""))

    try:
        found = list_analyzers()
    except UsbError as e:
        check(False, "libusb-1.0 can be loaded", e.hint)
        return 1
    check(True, "libusb-1.0 can be loaded")
    check(
        bool(found),
        f"analyzer {VID:04x}:{PID:04x} is on the USB bus",
        "Connect the analyzer's own USB port to this computer.",
    )
    if not found:
        return 1
    rule_dirs = (Path("/etc/udev/rules.d"), Path("/usr/lib/udev/rules.d"))
    rule = any(any(d.glob("*ti-pd-analyzer.rules")) for d in rule_dirs)
    denied = any(d.error for d in found)
    fix = f"echo '{UDEV_RULE}' | sudo tee {UDEV_PATH}\n      sudo udevadm control --reload && sudo udevadm trigger"
    check(not denied, "this user may open it", fix)
    if denied:
        return 1
    check(True if rule or os.geteuid() == 0 else None, "a udev rule grants access permanently", fix)
    try:
        plugdev = grp.getgrnam("plugdev").gr_gid in os.getgroups() or os.geteuid() == 0
        check(
            True if plugdev else None,
            "this user is in group plugdev (needed over ssh)",
            "sudo usermod -aG plugdev $USER, then log in again",
        )
    except KeyError:
        check(None, "group plugdev does not exist, so access works only from a local login")
    try:
        with Analyzer(a.serial) as dev:
            info = dev.info()
            check(True, f"analyzer answers: firmware {info['firmware']}, serial {info['serial']}")
            check(
                info["passive"],
                f"analyzer mode: {info['mode']}",
                "Disconnect the analyzer from this computer and from the USB-C link, then reconnect it.",
            )
            s = Session(None)
            lag = []  # host clock minus analyzer clock whenever a fresh record arrives
            for batch in dev.capture(duration=4):
                if batch:
                    lag.append((batch[-1].time, time.monotonic() - batch[-1].time))
                s.feed(batch)
            check(len(s.vitals) > 100, f"measurements arrive ({len(s.vitals)} in 4 s)")
            n = len(lag) // 4
            if n > 5:
                first, last = min(lag[:n], key=lambda x: x[1]), min(lag[-n:], key=lambda x: x[1])
                rate = -100 * (last[1] - first[1]) / (last[0] - first[0])
                check(
                    True if abs(rate) < 0.2 else None,
                    f"analyzer clock against this computer's: {rate:+.1f} %",
                    "Time intervals in captures are off by this much. Harmless for protocol timing.",
                )
            check(dev.stats.skipped == 0, "the capture stream is intact")
            check(
                dev.stats.fifo_peak < FIFO_SIZE // 2,
                f"this computer reads fast enough (peak backlog {dev.stats.fifo_peak} bytes)",
            )
            if s.vitals:
                v = s.vitals[-1]
                check(
                    True if v.vbus_mv > 3500 else None,
                    f"VBUS {v.vbus_mv / 1000:.2f} V, {v.vbus_ma / 1000:+.3f} A",
                    "Nothing powered is connected through the analyzer.",
                )
    except UsbError as e:
        check(False, "analyzer can be used", str(e))
    return 1 if bad else 0


def _matches(s: Session, new, seen: int, pattern: str) -> bool:
    p = pattern.lower().replace("_", " ")
    texts = [f"{e.name} {e.summary} {e.kind}" for e in new] + [f"{f.code} {f.text}" for f in s.findings[seen:]]
    return any(p in t.lower().replace("_", " ") for t in texts)


def run_capture(a, out: str | None, quiet: bool, until: str | None = None) -> tuple[Session, bool]:
    """Capture with live output. Returns the finished session and whether --until matched."""
    st, status = Style(), sys.stdout.isatty() and not quiet
    writer, hit_at = None, None
    with Analyzer(a.serial) as dev, Interrupt() as stop:
        info = dev.info()
        if not info["passive"]:
            print(f"warning: the analyzer is not in passive mode but: {info['mode']}", file=sys.stderr)
        s = Session(None)
        drawn = 0.0
        try:
            for batch in dev.capture(stop, a.duration, measure=not a.no_measure):
                if s.start_time is None:
                    s.start_time, s.wall_start = dev.start_time, time.time()
                    if out:
                        writer = pda.Writer(out, dev.start_time, s.wall_start)
                if writer:
                    writer.write(batch)
                known = len(s.findings)
                new = s.feed(batch)
                if dev.stats.overflows and not s.overflowed:
                    s.note_overflow()
                if status and (new or time.monotonic() - drawn > 0.1):
                    print("\r\x1b[K", end="")
                if not quiet:
                    for e in new:
                        if a.all or e.name not in NOISE:
                            print(render.event_line(e, st))
                            if a.verbose:
                                for n in e.nodes:
                                    print("\n".join("              " + ln for ln in n.lines()))
                if status and (new or time.monotonic() - drawn > 0.1):
                    drawn = time.monotonic()
                    cols = os.get_terminal_size().columns - 1
                    print(st(render.status_line(s)[:cols], "bold"), end="", flush=True)
                elif new and not quiet:
                    sys.stdout.flush()
                if until and hit_at is None and _matches(s, new, known, until):
                    hit_at = time.monotonic()
                if hit_at is not None and time.monotonic() - hit_at >= a.after:
                    stop.set()
        finally:
            if status:
                print("\r\x1b[K", end="")
            if writer:
                writer.close()
        s.finish()
        if dev.stats.truncated or dev.stats.skipped:
            s.find("warning", "stream-damage", f"{dev.stats.skipped} bytes of the stream were damaged", t=s.end)
    return s, hit_at is not None


def cmd_live(a) -> int:
    s, hit = run_capture(a, a.output, a.quiet, a.until)
    st = Style()
    print(render.report_text(s, st))
    if a.output:
        print(f"\nSaved to {a.output}")
    if a.until and not hit:
        print(f"\nNothing matched {a.until!r}.", file=sys.stderr)
        return NO_MATCH
    return 0


def cmd_show(a) -> int:
    s, st = pda.load(a.file), Style()
    for e in s.events:
        if a.event is not None and e.index != a.event:
            continue
        if not a.all and a.event is None and e.name in NOISE:
            continue
        print(render.event_line(e, st))
        if a.verbose or a.event is not None:
            for n in e.nodes:
                print("\n".join("              " + ln for ln in n.lines()))
            print("              " + st(e.raw.hex(" "), "dim"))
    return 0


def cmd_report(a) -> int:
    if a.file:
        s = pda.load(a.file)
    else:
        a.duration, a.no_measure, a.all, a.verbose = a.duration or 5.0, False, False, False
        print(f"Capturing for {a.duration:g} s ...", file=sys.stderr)
        s, _ = run_capture(a, None, quiet=True)
    groups = None
    if a.dut or a.local:
        h = host.collect(None if a.local else a.dut)
        host.correlate(s, h)
        groups = host.groups(h)
    text = {
        "text": lambda: render.report_text(s, Style(False if a.output else None), groups) + "\n",
        "json": lambda: export.report_json(s, groups) + "\n",
        "md": lambda: export.report_markdown(s, groups),
        "html": lambda: export.report_html(s, groups),
    }[a.format]()
    _output(a.output, text)
    return 1 if a.check and any(f.level == "error" for f in s.findings) else 0


def _output(path: str | None, text: str):
    if path and path != "-":
        Path(path).write_text(text, "utf-8")
        print(f"Wrote {path}", file=sys.stderr)
    else:
        sys.stdout.write(text)


def cmd_export(a) -> int:
    s = pda.load(a.file)
    _output(
        a.output,
        {
            "jsonl": export.jsonl,
            "csv": export.measurements_csv,
            "html": export.report_html,
            "md": export.report_markdown,
        }[a.format](s),
    )
    return 0


def cmd_meter(a) -> int:
    tty = sys.stdout.isatty() and not a.csv
    if a.csv:
        print("time_s,vbus_v,ibus_a,power_w,cc1_v,cc2_v")
    with Analyzer(a.serial) as dev, Interrupt() as stop:
        s, seen, drawn = Session(None), 0, 0.0
        for batch in dev.capture(stop, a.duration):
            s.start_time = s.start_time if s.start_time is not None else dev.start_time
            s.feed(batch)
            if a.csv:
                for t, v in zip(s.vit_t[seen:], s.vitals[seen:]):
                    print(
                        f"{t:.4f},{v.vbus_mv / 1000},{v.vbus_ma / 1000},{v.vbus_mv * abs(v.vbus_ma) / 1e6:.4f},"
                        f"{v.cc1_mv / 1000},{v.cc2_mv / 1000}"
                    )
                seen = len(s.vitals)
                sys.stdout.flush()
            elif s.vitals and time.monotonic() - drawn > (0.1 if tty else 1.0):
                drawn = time.monotonic()
                print(
                    ("\r\x1b[K" if tty else "") + render.status_line(s) + f" | {s.energy_mws / 3600:.1f} mWh",
                    end="" if tty else "\n",
                    flush=True,
                )
    if tty:
        print()
    if not a.csv:
        for k, v in render.electrical(s):
            print(f"{k:<6} {v}")
    return 0


def cmd_host(a) -> int:
    h = host.collect(a.target, a.tcpm_log)
    st = Style()
    for title, rows in host.groups(h):
        print(st(title, "bold"))
        w = max(len(k) for k, _ in rows)
        for k, v in rows:
            print(f"  {k:<{w}}  {v}")
        print()
    if a.tcpm_log:
        print(st("TCPM log", "bold"))
        print(h.tcpm_log or "  empty, or not readable (needs root and debugfs)")
    return 0


def cmd_web(a) -> int:
    from .web.server import serve

    return serve(a)


def cmd_sim(a) -> int:
    Path(a.output).write_bytes(sim.capture(a.scenario))
    print(f"Wrote {a.output}")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="tipd", description="USB-C and USB Power Delivery analyzer for the TI-PD-ANALYZER."
    )
    p.add_argument("--version", action="version", version=f"tipd {__version__}")
    p.add_argument("-s", "--serial", help="which analyzer to use, by the start of its serial number")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def add(name: str, fn, text: str):
        q = sub.add_parser(name, help=text, description=text[0].upper() + text[1:] + ".")
        q.set_defaults(fn=fn)
        return q

    def seconds(q):
        q.add_argument("-d", "--duration", type=float, metavar="S", help="stop after S seconds")

    q = add("live", cmd_live, "show decoded traffic as it happens, optionally recording it")
    seconds(q)
    q.add_argument("-o", "--output", metavar="FILE.pda", help="record to a capture file")
    q.add_argument("-a", "--all", action="store_true", help="include GoodCRC and Ping")
    q.add_argument("-v", "--verbose", action="store_true", help="show every field of every message")
    q.add_argument("-q", "--quiet", action="store_true", help="only print the report at the end")
    q.add_argument("--no-measure", action="store_true", help="capture without voltage and current")
    q.add_argument("--until", metavar="TEXT", help="stop once an event or finding contains TEXT, e.g. 'hard reset'")
    q.add_argument(
        "--after", type=float, default=1.0, metavar="S", help="keep going S seconds after --until matched (1)"
    )
    q = add("report", cmd_report, "diagnose the connection from a capture file, or from a fresh capture")
    q.add_argument("file", nargs="?", help="capture file; without it, capture now")
    seconds(q)
    q.add_argument("--dut", metavar="HOST", help="also inspect the device under test over ssh and compare")
    q.add_argument("--local", action="store_true", help="also inspect this computer and compare")
    q.add_argument("-f", "--format", choices=["text", "json", "md", "html"], default="text")
    q.add_argument("-o", "--output", metavar="FILE")
    q.add_argument("--check", action="store_true", help="exit with status 1 when there are errors")
    q = add("meter", cmd_meter, "voltage, current, power and energy")
    seconds(q)
    q.add_argument("--csv", action="store_true", help="print every sample as CSV")
    q = add("web", cmd_web, "open the graphical interface in a browser")
    q.add_argument("file", nargs="?", help="capture file to open")
    q.add_argument("--port", type=int, default=8451)
    q.add_argument("--listen", default="127.0.0.1", metavar="ADDR", help="address to serve on (127.0.0.1)")
    q.add_argument("--dut", metavar="HOST", help="device under test, inspected over ssh")
    q.add_argument("--no-browser", action="store_true")
    q = add("show", cmd_show, "print the messages of a capture file")
    q.add_argument("file")
    q.add_argument("-a", "--all", action="store_true", help="include GoodCRC and Ping")
    q.add_argument("-v", "--verbose", action="store_true", help="show every field of every message")
    q.add_argument("-n", "--event", type=int, metavar="N", help="only event number N, in full")
    q = add("export", cmd_export, "convert a capture file")
    q.add_argument("file")
    q.add_argument("-f", "--format", choices=["jsonl", "csv", "html", "md"], default="jsonl")
    q.add_argument("-o", "--output", metavar="FILE")
    q = add("host", cmd_host, "show what a Linux device knows about its USB-C ports, displays and USB devices")
    q.add_argument("target", nargs="?", help="ssh destination; without it, this computer")
    q.add_argument(
        "--tcpm-log",
        action="store_true",
        help="include the kernel's port manager log; reading EMPTIES it on many kernels",
    )
    add("list", cmd_list, "list connected analyzers")
    q = add("info", cmd_info, "identify the analyzer")
    q.add_argument("-r", "--registers", action="store_true", help="dump the known registers")
    add("doctor", cmd_doctor, "check the installation, permissions and the analyzer")
    q = add("sim", cmd_sim, "write a simulated capture, for trying the tool without hardware")
    q.add_argument("scenario", choices=list(sim.SCENARIOS))
    q.add_argument("-o", "--output", required=True, metavar="FILE.pda")
    return p


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    try:
        return a.fn(a)
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except KeyboardInterrupt:
        return 130
    except (UsbError, RuntimeError, ValueError, OSError) as e:
        print(f"tipd: {e}", file=sys.stderr)
        return 1
