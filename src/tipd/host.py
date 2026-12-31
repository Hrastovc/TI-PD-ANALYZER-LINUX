"""What the operating system on either end of the link believes about it.

A single read-only POSIX shell script gathers sysfs and debugfs; it runs locally or over ssh, so
nothing has to be installed on the device under test. Reading debugfs needs root there.
"""

from __future__ import annotations

import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field

from .pd import vdm
from .pd.tree import amps, volts
from .session import Session

SCRIPT = r"""
emit() { [ -r "$1" ] && [ -f "$1" ] && printf '@@%s\n' "$1" && head -c "${2:-4096}" "$1" 2>/dev/null && echo; }
echo "@@kernel"; uname -srm
echo "@@model"; tr -d '\0' < /proc/device-tree/model 2>/dev/null || cat /sys/class/dmi/id/product_name 2>/dev/null; echo
for p in /sys/class/typec/port*; do
  [ -d "$p" ] || continue
  for f in "$p"/*; do case "${f##*/}" in uevent) ;; *) emit "$f" ;; esac; done
  for f in "$p"/identity/* "$p"/*/svid "$p"/*/vdo "$p"/*/active "$p"/*/displayport/*; do emit "$f"; done
done
for f in /sys/class/usb_power_delivery/*/revision /sys/class/usb_power_delivery/*/*/*/*; do
  case "${f##*/}" in uevent|control|runtime*|async|autosuspend*) ;; *) emit "$f" ;; esac
done
for f in /sys/class/power_supply/*/uevent; do emit "$f"; done
for c in /sys/class/drm/card*-*; do
  [ -d "$c" ] || continue
  emit "$c/status"; emit "$c/enabled"; emit "$c/path"
  if [ -r "$c/modes" ]; then printf '@@%s\n' "$c/modes"; head -n 1 "$c/modes"; fi
done
for f in /sys/kernel/debug/dri/*/*/dp_mst_info /sys/kernel/debug/dri/*/i915_dp_mst_info \
         /sys/kernel/debug/dri/*/amdgpu_mst_topology; do emit "$f" 16384; done
for f in /sys/kernel/debug/dri/*/*/dp_status; do emit "$f" 1500; done
for d in /sys/bus/usb/devices/*; do
  [ -r "$d/idVendor" ] || continue
  printf '@@usb %s\n' "${d##*/}"
  echo "$(cat "$d/idVendor"):$(cat "$d/idProduct")|$(cat "$d/speed" 2>/dev/null)|$(cat "$d/product" 2>/dev/null)"
done
if [ -n "$TIPD_TCPM_LOG" ]; then
  for f in /sys/kernel/debug/usb/tcpm*/log /sys/kernel/debug/usb/tcpm-*; do emit "$f" 200000; done
fi
echo "@@end"
"""


@dataclass
class Port:
    name: str
    attrs: dict[str, str] = field(default_factory=dict)
    partner: dict[str, str] = field(default_factory=dict)
    cable: dict[str, str] = field(default_factory=dict)
    identity: dict[str, dict[str, int]] = field(default_factory=dict)
    modes: list[dict] = field(default_factory=list)

    def role(self, key: str) -> str:
        """sysfs lists all supported roles and brackets the active one."""
        v = self.attrs.get(key, "")
        m = re.search(r"\[(\w+)\]", v)
        return m.group(1) if m else v


@dataclass
class Host:
    target: str
    raw: dict[str, str]
    kernel: str = ""
    model: str = ""
    ports: list[Port] = field(default_factory=list)
    supplies: dict[str, dict[str, str]] = field(default_factory=dict)
    connectors: dict[str, dict[str, str]] = field(default_factory=dict)
    usb: list[dict] = field(default_factory=list)
    pd: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    mst: dict = field(default_factory=dict)
    link: dict = field(default_factory=dict)
    tcpm_log: str = ""

    def contract(self) -> tuple[int, int] | None:
        """(mV, mA) of the PD contract the kernel reports, for a port that is a sink."""
        for name, s in self.supplies.items():
            if ("tcpm" in name or "ucsi" in name) and s.get("ONLINE", "0") != "0" and "VOLTAGE_NOW" in s:
                return int(s["VOLTAGE_NOW"]) // 1000, int(s.get("CURRENT_MAX", s.get("CURRENT_NOW", "0"))) // 1000
        return None


def collect(target: str | None = None, tcpm_log: bool = False, timeout: float = 25) -> Host:
    """target is an ssh destination, or None for this machine."""
    script = ("TIPD_TCPM_LOG=1\n" if tcpm_log else "") + SCRIPT
    if target:
        if target.startswith("-") or any(c.isspace() for c in target):
            raise ValueError(f"not a valid ssh destination: {target!r}")
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "--", target, "sh -s"]
    else:
        cmd = ["sh", "-s"]
    try:
        r = subprocess.run(cmd, input=script.encode(), capture_output=True, timeout=timeout)
    except FileNotFoundError as e:
        raise RuntimeError(f"{e.filename} is not installed") from e
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"{target or 'local'}: no answer within {timeout:.0f} s") from e
    text = r.stdout.decode("utf-8", "replace")
    if "@@end" not in text:
        err = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(
            f"cannot collect from {target or 'this machine'}: {err[-1] if err else f'exit {r.returncode}'}"
        )
    return parse(text, target or "this computer")


def _u32(s: str) -> int:
    try:
        return int(s, 0)
    except ValueError:
        return 0


def parse(text: str, target: str = "local") -> Host:
    raw: dict[str, str] = {}
    for block in re.split(r"^@@", text, flags=re.M)[1:]:
        key, _, body = block.partition("\n")
        raw[key] = body.strip("\n")
    h = Host(target, raw, raw.get("kernel", "").strip(), raw.get("model", "").strip())
    ports: dict[str, Port] = {}
    modes: dict[str, dict] = {}
    for key, val in raw.items():
        val = val.strip()
        parts = key.split("/")
        if key.startswith("/sys/class/typec/"):
            _typec(ports, modes, parts[4:], val)
        elif key.startswith("/sys/class/power_supply/"):
            h.supplies[parts[4]] = dict(
                (a.removeprefix("POWER_SUPPLY_"), b)
                for a, _, b in (ln.partition("=") for ln in val.splitlines())
                if a.startswith("POWER_SUPPLY_")
            )
        elif key.startswith("/sys/class/drm/"):
            h.connectors.setdefault(parts[4].split("-", 1)[1], {})[parts[5]] = val
        elif key.startswith("usb "):
            ident, speed, product = (val.split("|", 2) + ["", ""])[:3]
            h.usb.append({"path": key[4:], "id": ident, "speed": speed, "product": product})
        elif "mst" in key:
            h.mst = parse_mst(val) or h.mst
        elif key.endswith("/dp_status"):
            h.link = _dp_status(val) or h.link
        elif "tcpm" in key:
            h.tcpm_log += val
    for m in modes.values():
        owner = ports.get(m.pop("port"))
        if owner and "svid" in m:
            owner.modes.append(m)
    h.ports = [ports[k] for k in sorted(ports)]
    h.pd = _usb_pd(raw)
    h.usb.sort(key=lambda d: d["path"])
    return h


def _typec(ports: dict[str, Port], modes: dict[str, dict], p: list[str], val: str):
    name = p[0]
    base = name.split("-")[0]
    port = ports.setdefault(base, Port(base))
    side = name[len(base) + 1 :]
    if len(p) == 2:
        (port.partner if side == "partner" else port.cable if side == "cable" else port.attrs)[p[1]] = val
    elif p[1] == "identity":
        port.identity.setdefault(side or "port", {})[p[2]] = _u32(val)
    else:
        # .../port0-partner.0/svid and .../port0-partner/port0-partner.0/displayport/pin_assignment
        m = next((x for x in p if re.fullmatch(r"port\d+(-\w+)?\.\d+", x)), None)
        if m:
            d = modes.setdefault(m, {"port": base, "name": m, "side": re.sub(r"port\d+-?|\.\d+$", "", m) or "port"})
            d[p[-1]] = _u32("0x" + val.removeprefix("0x")) if p[-1] in ("svid", "vdo") else val


def _usb_pd(raw: dict[str, str]) -> dict[str, dict[str, list[str]]]:
    out: dict[str, dict[str, dict[int, dict]]] = {}
    for key, val in raw.items():
        m = re.match(r"/sys/class/usb_power_delivery/(\w+)/(source|sink)-capabilities/(\d+):(\w+)/(\w+)$", key)
        if m:
            dev, side, n, kind, attr = m.groups()
            out.setdefault(dev, {}).setdefault(side, {}).setdefault(int(n), {"kind": kind})[attr] = val.strip()

    def num(s: str) -> int:
        d = re.match(r"\d+", s or "")
        return int(d.group()) if d else 0

    def text(o: dict) -> str:
        ma = amps(num(o.get("maximum_current") or o.get("operational_current") or ""))
        if "voltage" in o:
            return f"{volts(num(o['voltage']))} {ma}"
        rng = f"{volts(num(o.get('minimum_voltage', '')))[:-2]}-{volts(num(o.get('maximum_voltage', '')))}"
        return f"{rng} {ma} {o['kind'].replace('_supply', '')}"

    return {d: {s: [text(o[n]) for n in sorted(o)] for s, o in sides.items()} for d, sides in out.items()}


def _dp_status(text: str) -> dict:
    out: dict = {}
    for key, pat in (("lanes", r"link lanes:\s*(\d+)"), ("rate_mbps", r"link rate:\s*(\d+)")):
        m = re.search(pat, text)
        if m:
            out[key] = int(m.group(1))
    m = re.search(r"DP mode:\s*(\w+)", text)
    if m:
        out["mode"] = m.group(1)
    m = re.search(r"cr done:\s*(\w+).*?eq done:\s*(\w+)", text, re.S)
    if m:
        out["trained"] = m.groups() == ("yes", "yes")
    m = re.search(r"hpd status:\s*(\w+)", text)
    if m:
        out["hpd"] = m.group(1)
    return out


def parse_mst(text: str) -> dict:
    """The kernel's drm_dp_mst_dump_topology() output."""
    out: dict = {"ports": [], "payloads": []}
    for m in re.finditer(r"port (\d+) - \[\w+\] \((\w+) - ([^)]*)\): ddps: (\d), ldps: (\d)", text):
        out["ports"].append(
            {"port": int(m[1]), "dir": m[2], "type": m[3], "connected": m[4] == "1", "legacy": m[5] == "1"}
        )
    for m in re.finditer(r"^\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+) - (\d+)\s+(\d+)\s+([YN])\s+(.*)$", text, re.M):
        out["payloads"].append(
            {
                "port": int(m[2]),
                "vcpi": int(m[3]),
                "slots": int(m[5]) - int(m[4]) + 1,
                "pbn": int(m[6]),
                "dsc": m[7] == "Y",
                "sink": m[8].strip(),
            }
        )
    m = re.search(r"pbn_div: (\d+)", text)
    if m:
        out["pbn_div"] = int(m[1])
    m = re.search(r"^payload table: ([0-9a-f ]+)$", text, re.M)
    if m:
        # DPCD 0x2C0: one status byte, then the stream that owns each of the time slots 1-63.
        owners = Counter(b for b in bytes.fromhex(m[1].replace(" ", ""))[1:64] if b)
        out["slots_used"], out["streams"] = sum(owners.values()), len(owners)
        # Some kernels leave out streams whose sink name they cannot read.
        listed = {x["vcpi"] for x in out["payloads"]}
        out["payloads"] += [
            {"port": None, "vcpi": v, "slots": n, "pbn": None, "dsc": None, "sink": ""}
            for v, n in owners.items()
            if v not in listed
        ]
        out["payloads"].sort(key=lambda x: x["vcpi"])
    m = re.search(r"^dpcd: ([0-9a-f ]+)$", text, re.M)
    if m:
        d = bytes.fromhex(m[1].replace(" ", ""))
        if len(d) >= 3:
            out["sink_rate_mbps"], out["sink_lanes"] = d[1] * 270, d[2] & 0x1F
            out["dpcd_rev"] = f"{d[0] >> 4}.{d[0] & 15}"
    m = re.search(r"^branch oui: (\w+) devid: (.*?) revision: hw: (\S+) sw: (\S+)", text, re.M)
    if m:
        out["branch"] = f"{m[2].strip()} (OUI {m[1]}, HW {m[3]}, SW {m[4]})"
    return out if out["ports"] or "slots_used" in out else {}


RATES = {1620: "RBR", 2700: "HBR", 5400: "HBR2", 8100: "HBR3", 10000: "UHBR10", 13500: "UHBR13.5", 20000: "UHBR20"}


def groups(h: Host) -> list[tuple[str, list[tuple[str, str]]]]:
    """The snapshot as titled groups of (label, value), like render.facts()."""
    out = [(f"Device: {h.target}", [("System", " / ".join(x for x in (h.model, h.kernel) if x))])]
    for p in h.ports:
        rows = [
            (
                "Roles",
                f"power {p.role('power_role')}, data {p.role('data_role')}, VCONN source {p.role('vconn_source')}",
            ),
            ("Mode", p.attrs.get("power_operation_mode", "?") + f", orientation {p.attrs.get('orientation', '?')}"),
        ]
        if not p.partner:
            rows.append(("Partner", "none attached"))
        for side, ident in p.identity.items():
            words = [
                ident.get(k, 0)
                for k in (
                    "id_header",
                    "cert_stat",
                    "product",
                    "product_type_vdo1",
                    "product_type_vdo2",
                    "product_type_vdo3",
                )
            ]
            if words[0]:
                d = vdm.parse_identity(words, side == "cable")
                rows.append(
                    (
                        side.capitalize(),
                        f"{d['vid']:04X}:{d['pid']:04X} {d['vendor']} {d['product']}".rstrip()
                        + (f" - {d['type']}" if d["type"] != "undefined" else ""),
                    )
                )
        for m in p.modes:
            if m["side"] == "port":
                continue
            text = f"{vdm.svid_name(m['svid'])} VDO 0x{m.get('vdo', 0):08X}, {'active' if m.get('active') == 'yes' else 'not active'}"
            pin = re.search(r"\[(\w)\]", m.get("pin_assignment", ""))
            if pin:
                text += f", pin assignment {pin[1]}"
            rows.append((f"Alt mode ({m['side']})", text))
        out.append((f"Type-C {p.name}", rows))
    power = []
    for name, s in h.supplies.items():
        bits = []
        if "VOLTAGE_NOW" in s:
            bits.append(volts(int(s["VOLTAGE_NOW"]) / 1000))
        if "CURRENT_NOW" in s:
            bits.append(f"{int(s['CURRENT_NOW']) / 1000:.0f} mA")
        bits += [s[k] for k in ("STATUS", "USB_TYPE") if k in s]
        if "CAPACITY" in s:
            bits.append(f"{s['CAPACITY']}%")
        power.append((name, ", ".join(bits)))
    for dev, sides in h.pd.items():
        power += [(f"{dev} {side}", "; ".join(v)) for side, v in sides.items()]
    out.append(("Device power", power))
    disp = [
        (n, f"{c.get('status', '?')}, {c.get('enabled', '?')}" + (f", {c['modes']}" if c.get("modes") else ""))
        for n, c in h.connectors.items()
        if c.get("status") == "connected" or c.get("path")
    ]
    if h.link.get("lanes"):
        r = h.link["rate_mbps"]
        disp.append(
            (
                "DP link",
                f"{h.link['lanes']} lanes {RATES.get(r, r)} {h.link.get('mode', '')}, "
                + ("trained" if h.link.get("trained") else "NOT trained"),
            )
        )
    if h.mst:
        if "branch" in h.mst:
            disp.append(("MST hub", h.mst["branch"]))
        for x in h.mst["payloads"]:
            known = f", PBN {x['pbn']}, port {x['port']}, {x['sink']}{', DSC' if x['dsc'] else ''}" if x["pbn"] else ""
            disp.append((f"MST stream {x['vcpi']}", f"{x['slots']} slots{known}"))
        if "slots_used" in h.mst:
            disp.append(("MST slots", f"{h.mst['slots_used']} of 63 used by {h.mst['streams']} streams"))
    out.append(("Displays", disp))
    out.append(
        (
            "USB devices",
            [
                (d["path"], f"{d['id']} {d['product']} ({d['speed']} Mbps)")
                for d in h.usb
                if not d["path"].startswith("usb")
            ],
        )
    )
    return [g for g in out if g[1]]


def correlate(s: Session, h: Host):
    """Compare what the wire shows with what the device's kernel believes; adds findings to s."""
    v = s.vitals[-1] if s.vitals else None
    c = h.contract()
    if v and c and v.vbus_mv > 1000:
        mv, ma = c
        if abs(v.vbus_mv - mv) > max(400, mv * 0.07):
            s.find(
                "warning",
                "host-vbus",
                f"{h.target} believes VBUS is {volts(mv)} but the analyzer measures "
                f"{volts(v.vbus_mv)}: is the analyzer on this port?",
            )
        else:
            s.find(
                "info",
                "host-vbus-ok",
                f"{h.target} reports a {volts(mv)} {amps(ma)} contract, and the analyzer "
                f"measures {volts(v.vbus_mv)}, {amps(abs(v.vbus_ma))}",
            )
    if s.contract and c and abs(s.contract.mv - c[0]) > 50:
        s.find(
            "warning",
            "host-contract",
            f"The wire shows a {s.contract.text()} contract but {h.target} reports {volts(c[0])}",
        )
    dp = s.dp_state()
    pins = {m[1] for p in h.ports for x in p.modes if (m := re.search(r"\[(\w)\]", x.get("pin_assignment", "")))}
    if dp and dp.get("pin") and pins and dp["pin"] not in pins:
        s.find(
            "error",
            "host-dp-pin",
            f"Pin assignment {dp['pin']} was configured on the wire but {h.target} uses {'/'.join(sorted(pins))}",
        )
    lanes = h.link.get("lanes")
    for pin in pins:
        if lanes and lanes > vdm.PIN_LANES.get(pin, 4):
            s.find(
                "error",
                "host-dp-lanes",
                f"{h.target} trained {lanes} DP lanes, but pin assignment {pin} has only {vdm.PIN_LANES[pin]}",
            )
        elif lanes and lanes < vdm.PIN_LANES.get(pin, 0):
            s.find(
                "warning",
                "host-dp-lanes",
                f"The DP link uses {lanes} of the {vdm.PIN_LANES[pin]} lanes that pin "
                f"assignment {pin} provides: a fallback after failed link training, or a limit set by the driver",
            )
    if h.link.get("trained") is False and h.link.get("hpd") == "plug":
        s.find(
            "error", "host-dp-untrained", f"DisplayPort is plugged but link training has not succeeded on {h.target}"
        )
    if h.mst.get("sink_rate_mbps") and h.link.get("rate_mbps", 0) and h.link["rate_mbps"] < h.mst["sink_rate_mbps"]:
        s.find(
            "warning",
            "host-dp-rate",
            f"The DP link runs at {RATES.get(h.link['rate_mbps'], h.link['rate_mbps'])} although "
            f"the sink supports {RATES.get(h.mst['sink_rate_mbps'], h.mst['sink_rate_mbps'])}",
        )
    used = h.mst.get("slots_used", 0)
    if used:
        s.find(
            "info",
            "host-mst",
            f"MST: {h.mst['streams']} streams use {used} of 63 time slots ({used * 100 // 63}% of the link)",
        )
    for p in h.ports:
        for side, ident in p.identity.items():
            wire = s.identity.get("SOP UFP") if side == "partner" else s.identity.get("SOP'")
            if wire and ident.get("id_header") and wire["vid"] != ident["id_header"] & 0xFFFF:
                s.find(
                    "warning",
                    "host-identity",
                    f"The {side} identified itself as {wire['vid']:04X} on the wire but "
                    f"{h.target} has {ident['id_header'] & 0xFFFF:04X}",
                )
