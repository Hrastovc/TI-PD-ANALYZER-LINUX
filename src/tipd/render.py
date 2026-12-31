"""Terminal and text output."""

from __future__ import annotations

import os
import sys
import time

from .pd.tree import volts, watts
from .session import Event, Finding, Session

COLORS = {"red": 31, "green": 32, "yellow": 33, "blue": 34, "magenta": 35, "cyan": 36, "bold": 1, "dim": 2}
NOISE = ("GoodCRC", "Ping")


class Style:
    def __init__(self, enabled: bool | None = None, stream=None):
        stream = stream or sys.stdout
        self.on = enabled if enabled is not None else stream.isatty() and not os.environ.get("NO_COLOR")

    def __call__(self, text: str, *names: str) -> str:
        if not self.on or not names or not text:
            return text
        return f"\x1b[{';'.join(str(COLORS[n]) for n in names)}m{text}\x1b[0m"


LEVEL_STYLE = {"error": ("red", "bold"), "warning": ("yellow",), "info": ("cyan",)}


def event_line(e: Event, st: Style) -> str:
    who = {"Source": "SRC>", "Sink": "SNK<", "Cable": "CBL ", "Port": "PORT"}.get(e.sender, "")
    color = (
        LEVEL_STYLE[e.level]
        if e.level
        else {"Source": ("green",), "Sink": ("blue",), "Cable": ("magenta",), "Port": ("magenta",)}.get(
            e.sender, ("cyan",)
        )
    )
    if e.name in NOISE:
        color = ("dim",)
    marks = (" (retry)" if e.retry else "") + (" (no GoodCRC)" if e.acked is False else "")
    mid = f"#{e.msg_id}" if e.msg_id >= 0 else "  "
    line = f"{e.t:11.6f}  {e.sop:<5} {who:<4} {mid} " + st(e.name, *color)
    if e.summary:
        line += "  " + (st(e.summary, "dim") if e.name in NOISE else e.summary)
    return line + st(marks, "yellow")


def finding_line(f: Finding, st: Style) -> str:
    times = f" (x{f.count})" if f.count > 1 else ""
    where = f" [at {f.t:.3f} s]" if f.event >= 0 else ""
    return f"{st(f.level.upper(), *LEVEL_STYLE[f.level]):<7} {f.text}{times}{st(where, 'dim')}"


def status_line(s: Session) -> str:
    x = s.state()
    parts = []
    if x["vbus_mv"] is not None:
        parts.append(f"VBUS {x['vbus_mv'] / 1000:6.2f} V  {x['vbus_ma'] / 1000:+6.3f} A  {x['power_mw'] / 1000:6.2f} W")
        parts.append(f"CC1 {x['cc1_mv'] / 1000:.2f} CC2 {x['cc2_mv'] / 1000:.2f}")
    if x["contract"]:
        parts.append(f"contract {x['contract']['text']}")
    dp = x["dp"]
    if dp and "pin" in dp:
        parts.append(f"DP pin {dp['pin']}, {dp['lanes']} lanes")
    parts.append(f"{sum(s.pd_counts.values())} PD")
    return " | ".join(parts)


def electrical(s: Session) -> list[tuple[str, str]]:
    if not s.vitals:
        return []
    vb = [v.vbus_mv for v in s.vitals]
    ib = [v.vbus_ma for v in s.vitals]
    pw = [a * abs(b) / 1000 for a, b in zip(vb, ib)]
    n = len(vb)
    last = s.vitals[-1]
    return [
        ("VBUS", f"{volts(vb[-1])} (min {volts(min(vb))}, max {volts(max(vb))}, mean {volts(sum(vb) / n)})"),
        ("IBUS", f"{ib[-1]:+d} mA (min {min(ib):+d}, max {max(ib):+d}, mean {sum(ib) / n:+.0f})"),
        ("Power", f"{watts(pw[-1])} (max {watts(max(pw))}, mean {watts(sum(pw) / n)}), {s.energy_mws / 3600:.2f} mWh"),
        ("CC", f"CC1 {volts(last.cc1_mv)}, CC2 {volts(last.cc2_mv)} receptacle / {volts(last.cc2_plug_mv)} plug"),
    ]


def identity_text(d: dict) -> str:
    text = f"{d['vid']:04X}:{d['pid']:04X} {d['vendor']} {d['product']}".rstrip() + f" - {d['type']}"
    if d.get("max_ma"):
        text += f", {d['max_ma'] // 1000} A, {d['max_v']} V, {d['speed']}, {d['length']}"
    return text


def facts(s: Session) -> list[tuple[str, list[tuple[str, str]]]]:
    """Everything known about the connection, as titled groups of label and value."""
    x = s.state()
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s.wall_start)) if s.wall_start else "unknown"
    pd = sum(v for k, v in s.pd_counts.items() if k != "GoodCRC")
    cap = [
        ("Start", when),
        ("Length", f"{s.end:.1f} s"),
        ("Records", f"{pd} PD messages, {s.counts['vitals']} measurements, {s.counts['typec']} Type-C events"),
    ]
    power = []
    if x["contract"]:
        power.append(("Contract", x["contract"]["text"] + (" (EPR)" if x["epr"] else "")))
    if x["source_caps"]:
        power.append(("Source offers", "; ".join(x["source_caps"])))
    if x["sink_caps"]:
        power.append(("Sink accepts", "; ".join(x["sink_caps"])))
    roles = [(f"{k}", f"{v}, PD {x['revision'].get(k, '?')}") for k, v in x["data_role"].items()]
    ident = [("Cable" if k.startswith("SOP'") else f"{k[4:]} port", identity_text(v)) for k, v in x["identity"].items()]
    modes = []
    for who, svids in x["svids"].items():
        modes.append((f"{who} supports", ", ".join(svids)))
    if x["active_modes"]:
        modes.append(("Entered", ", ".join(x["active_modes"])))
    if x["usb_mode"]:
        modes.append(("USB mode", x["usb_mode"]))
    dp = x["dp"]
    if dp and "pin" in dp:
        modes.append(("DisplayPort", f"pin assignment {dp['pin']}: {dp['use']}"))
    if dp and "hpd" in dp:
        modes.append(("HPD", ("high" if dp["hpd"] else "low") + (f", {dp['irqs']} IRQ_HPD" if dp["irqs"] else "")))
    groups = [
        ("Capture", cap),
        ("Measurements", electrical(s)),
        ("Power contract", power),
        ("Roles", roles),
        ("Identity", ident),
        ("Alternate modes", modes),
    ]
    return [g for g in groups if g[1]]


def report_text(s: Session, st: Style, host_groups=None) -> str:
    out = []
    found = s.ranked()
    out.append(st("Findings", "bold"))
    out += [f"  {finding_line(f, st)}" for f in found] or ["  " + st("No problems found", "green")]
    for title, rows in facts(s) + (host_groups or []):
        out += ["", st(title, "bold")]
        w = max(len(a) for a, _ in rows)
        out += [f"  {a:<{w}}  {b}" for a, b in rows]
    return "\n".join(out)
