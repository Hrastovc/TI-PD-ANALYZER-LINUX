"""Exports for other programs and for people without the tool."""

from __future__ import annotations

import csv
import html
import io
import json

from .render import Style, facts, finding_line
from .session import Session


def jsonl(s: Session) -> str:
    """Every event and measurement as one JSON object per line, in time order."""
    rows = [(e.t, e.as_json(detail=True)) for e in s.events]
    rows += [
        (
            t,
            {
                "t": round(t, 6),
                "kind": "vitals",
                "vbus_mv": v.vbus_mv,
                "vbus_ma": v.vbus_ma,
                "cc1_mv": v.cc1_mv,
                "cc2_mv": v.cc2_mv,
                "cc2_plug_mv": v.cc2_plug_mv,
                "cc1_ma": v.cc1_ma,
                "cc2_ma": v.cc2_ma,
            },
        )
        for t, v in zip(s.vit_t, s.vitals)
    ]
    rows.sort(key=lambda r: r[0])
    return "".join(json.dumps(d, separators=(",", ":")) + "\n" for _, d in rows)


def measurements_csv(s: Session) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["time_s", "vbus_v", "ibus_a", "power_w", "cc1_v", "cc2_v", "cc2_plug_v"])
    for t, v in zip(s.vit_t, s.vitals):
        w.writerow(
            [
                f"{t:.6f}",
                v.vbus_mv / 1000,
                v.vbus_ma / 1000,
                round(v.vbus_mv * abs(v.vbus_ma) / 1e6, 4),
                v.cc1_mv / 1000,
                v.cc2_mv / 1000,
                v.cc2_plug_mv / 1000,
            ]
        )
    return out.getvalue()


def report_json(s: Session, host_groups=None) -> str:
    d = {"state": s.state(), "findings": [f.as_json() for f in s.ranked()], "wall_start": s.wall_start}
    if host_groups:
        d["device"] = {t: dict(rows) for t, rows in host_groups}
    return json.dumps(d, indent=2)


def report_markdown(s: Session, host_groups=None) -> str:
    st = Style(False)
    out = ["# USB-C capture report", "", "## Findings", ""]
    out += [f"- {finding_line(f, st)}" for f in s.ranked()] or ["No problems found."]
    for title, rows in facts(s) + (host_groups or []):
        out += ["", f"## {title}", "", "| | |", "|---|---|"]
        out += ["| " + a.replace("|", "\\|") + " | " + b.replace("|", "\\|") + " |" for a, b in rows]
    return "\n".join(out) + "\n"


def _plot(s: Session) -> str:
    """VBUS and IBUS over time as two stacked inline SVG strips."""
    if len(s.vitals) < 2:
        return ""
    w, h, t0, span = 900, 110, s.vit_t[0], max(s.vit_t[-1] - s.vit_t[0], 1e-6)
    out = []
    step = max(1, len(s.vitals) // 1800)
    for label, unit, vals in (
        ("VBUS", "V", [v.vbus_mv / 1000 for v in s.vitals]),
        ("IBUS", "A", [v.vbus_ma / 1000 for v in s.vitals]),
    ):
        lo, hi = min(0.0, min(vals)), max(max(vals), 0.0)
        rng = (hi - lo) or 1.0
        # Keep the extremes of every bucket, so short dips survive the decimation.
        pts = []
        for i in range(0, len(vals), step):
            part = vals[i : i + step]
            for y in {min(part), max(part)} if step > 1 else part:
                pts.append(f"{(s.vit_t[i] - t0) / span * w:.1f},{h - (y - lo) / rng * h:.1f}")
        out.append(
            f"<figure><figcaption>{label}: {min(vals):.2f} to {max(vals):.2f} {unit} over {span:.1f} s</figcaption>"
            f'<svg viewBox="0 -2 {w} {h + 4}" preserveAspectRatio="none" role="img" aria-label="{label}">'
            f'<polyline points="{" ".join(pts)}"/></svg></figure>'
        )
    return "".join(out)


_CSS = """:root{color-scheme:light dark}body{font:15px/1.5 system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem}
h2{font-size:1.1rem;margin:2rem 0 .5rem}table{border-collapse:collapse;width:100%}td,th{text-align:left;vertical-align:top;
padding:.2rem .8rem .2rem 0;border-bottom:1px solid #8883}.m td{font:13px/1.45 ui-monospace,monospace}.error{color:#c62828}
.warning{color:#a15c00}@media(prefers-color-scheme:dark){.error{color:#ff8a80}.warning{color:#ffc46b}}svg{width:100%;height:110px}
polyline{fill:none;stroke:currentColor;stroke-width:1.5;vector-effect:non-scaling-stroke}figure{margin:1rem 0}figcaption{opacity:.7}
summary{cursor:pointer}pre{white-space:pre-wrap;margin:.3rem 0}"""


def report_html(s: Session, host_groups=None) -> str:
    """A single self-contained page."""
    e = html.escape
    out = [
        "<!DOCTYPE html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>",
        f"<title>USB-C capture report</title><style>{_CSS}</style><h1>USB-C capture report</h1><h2>Findings</h2>",
    ]
    found = s.ranked()
    out.append(
        "<ul>"
        + "".join(
            f"<li class={f.level}><b>{f.level}</b> {e(f.text)}"
            + (f" (x{f.count})" if f.count > 1 else "")
            + f" <small>at {f.t:.3f} s</small>"
            for f in found
        )
        + "</ul>"
        if found
        else "<p>No problems found."
    )
    out.append(_plot(s))
    for title, rows in facts(s) + (host_groups or []):
        out.append(f"<h2>{e(title)}</h2><table>" + "".join(f"<tr><th>{e(a)}<td>{e(b)}" for a, b in rows) + "</table>")
    out.append("<h2>Messages</h2><table class=m><tr><th>Time<th>SOP<th>From<th>Message")
    for ev in s.events:
        if ev.name == "GoodCRC":
            continue
        tree = "\n".join(line for n in ev.nodes for line in n.lines())
        out.append(
            f"<tr class='{ev.level}'><td>{ev.t:.6f}<td>{e(ev.sop)}<td>{e(ev.sender)}<td><details><summary>"
            f"{e(ev.name)} {e(ev.summary)}</summary><pre>{e(tree)}\n{ev.raw.hex(' ')}</pre></details>"
        )
    out.append("</table></html>")
    return "".join(out)
