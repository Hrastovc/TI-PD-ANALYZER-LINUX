"""Vendor defined messages: discovery, cable e-markers and alternate modes."""

from __future__ import annotations

from .. import usbids
from .tree import Node, Word

COMMANDS = {
    1: "Discover Identity",
    2: "Discover SVIDs",
    3: "Discover Modes",
    4: "Enter Mode",
    5: "Exit Mode",
    6: "Attention",
}
CMD_TYPES = ["REQ", "ACK", "NAK", "BUSY"]
DP_COMMANDS = {0x10: "DP Status Update", 0x11: "DP Configure"}
SVID_PD, SVID_DP, SVID_TBT = 0xFF00, 0xFF01, 0x8087

USB_SPEED = [
    "USB 2.0 only",
    "USB 3.2 Gen1 (5 Gbps)",
    "USB 3.2/USB4 Gen2 (10 Gbps/lane)",
    "USB4 Gen3 (20 Gbps/lane)",
    "USB4 Gen4 (40 Gbps/lane)",
]
UFP_TYPES = [
    "not a UFP / undefined",
    "PDUSB hub",
    "PDUSB peripheral",
    "power sink device",
    None,
    "alternate mode adapter",
    "VCONN-powered device",
]
CABLE_TYPES = {0: "not a cable", 3: "passive cable", 4: "active cable", 6: "VCONN-powered device"}
DFP_TYPES = ["not a DFP / undefined", "PDUSB hub", "PDUSB host", "power brick"]
CONNECTOR = {0: "not specified", 2: "USB-C receptacle", 3: "USB-C plug"}
LATENCY = {
    1: "<10 ns (~1 m)",
    2: "10-20 ns (~2 m)",
    3: "20-30 ns (~3 m)",
    4: "30-40 ns (~4 m)",
    5: "40-50 ns (~5 m)",
    6: "50-60 ns (~6 m)",
    7: "60-70 ns (~7 m)",
    8: ">70 ns (>7 m)",
}
MAX_VBUS = ["20 V", "30 V", "40 V", "50 V"]
CABLE_CURRENT = {0: "default USB power", 1: "3 A", 2: "5 A"}
CABLE_MA = {1: 3000, 2: 5000}
VCONN_W = ["1 W", "1.5 W", "2 W", "3 W", "4 W", "5 W", "6 W"]

PINS = "ABCDEF"
PIN_USE = {
    "A": "4 DP lanes (USB Gen2 signalling, withdrawn)",
    "B": "2 DP lanes + USB 3 (withdrawn)",
    "C": "4 DP lanes, no USB 3",
    "D": "2 DP lanes + USB 3",
    "E": "4 DP lanes, no USB 3 (DP plug or adapter)",
    "F": "2 DP lanes + USB 3 (withdrawn)",
}
PIN_LANES = {"A": 4, "B": 2, "C": 4, "D": 2, "E": 4, "F": 2}


def svid_name(svid: int) -> str:
    known = {SVID_PD: "USB PD", SVID_DP: "DisplayPort", 0xFF02: "MHL", SVID_TBT: "Thunderbolt/Intel"}
    name = known.get(svid) or usbids.vendor(svid)
    return f"{name} (0x{svid:04X})" if name else f"0x{svid:04X}"


def pin_letters(mask: int) -> str:
    return "".join(p for i, p in enumerate(PINS) if mask >> i & 1)


def _dp_signalling(x: int) -> str:
    # HBR3 and UHBR10 are independent bits; both set used to mean "HBR3 + USB Gen2 signalling"
    # and means UHBR20 in DP Alt Mode 2.1. Bits alone cannot tell which revision was meant.
    return {
        0: "unspecified (up to HBR2)",
        1: "HBR3",
        2: "UHBR10 / USB Gen2",
        3: "HBR3 + USB Gen2, or UHBR20 (DP 2.1)",
    }.get(x, f"0x{x:X}")


def dp_caps_pins(vdo: int) -> tuple[str, str]:
    """(pins usable when the port is a DP sink, pins usable when it is a DP source).

    The two mask fields swap meaning between receptacles and plugs."""
    lo, hi = pin_letters(vdo >> 8 & 0xFF), pin_letters(vdo >> 16 & 0xFF)
    return (hi, lo) if vdo & 0x40 else (lo, hi)


def describe_dp_caps(vdo: int, name: str = "DisplayPort capabilities") -> Node:
    w = Word(vdo)
    w.add("DP role", 1, 0, ["reserved", "sink (UFP_D)", "source (DFP_D)", "source and sink"])
    w.add("Signalling", 5, 2, _dp_signalling)
    recep = w.flag("Connector", 6, "receptacle", "plug")
    w.flag("USB 2.0 not used", 7)
    w.add(
        "Sink pin assignments" if not recep else "Source pin assignments",
        15,
        8,
        lambda x: ", ".join(pin_letters(x)) or "none",
    )
    w.add(
        "Source pin assignments" if not recep else "Sink pin assignments",
        23,
        16,
        lambda x: ", ".join(pin_letters(x)) or "none",
    )
    if w.get(30):
        w.flag("UHBR13.5", 26)
        w.add("Cable active component", 29, 28, ["passive", "active re-timer", "active re-driver", "optical"])
    w.add("Alt Mode revision", 31, 30, {0: "2.0 or earlier", 1: "2.1"})
    sink, source = dp_caps_pins(vdo)
    text = "; ".join(t for t in (f"sink pins {sink}" if sink else "", f"source pins {source}" if source else "") if t)
    return w.node(name, text or "no pin assignments")


def describe_dp_status(vdo: int) -> Node:
    w = Word(vdo)
    w.add("Connected", 1, 0, ["nothing", "DP source", "DP sink", "both"])
    w.flag("Power low", 2)
    w.flag("DP function enabled", 3)
    w.flag("Multi-function (USB 3) preferred", 4)
    w.flag("USB configuration requested", 5)
    w.flag("Exit DP mode requested", 6)
    hpd = w.flag("HPD", 7, "high (display present)", "low")
    irq = w.flag("IRQ_HPD", 8)
    return w.node("DisplayPort status", f"HPD {'high' if hpd else 'low'}" + (", IRQ_HPD" if irq else ""))


def dp_config_pin(vdo: int) -> str:
    return pin_letters(vdo >> 8 & 0xFF)


def describe_dp_config(vdo: int) -> Node:
    w = Word(vdo)
    sel = w.add("Configuration", 1, 0, ["USB (DP off)", "the UFP sends DP", "the UFP receives DP"])
    w.add("Signalling", 5, 2, _dp_signalling)
    w.add("Pin assignment", 15, 8, lambda x: ", ".join(f"{p} - {PIN_USE[p]}" for p in pin_letters(x)) or "none")
    pin = dp_config_pin(vdo)
    text = (
        "USB" if not sel else f"pin assignment {pin or '?'}" + (f", {PIN_LANES[pin]} lanes" if pin in PIN_LANES else "")
    )
    return w.node("DisplayPort configuration", text)


def describe_tbt_mode(vdo: int, cable: bool) -> Node:
    w = Word(vdo)
    w.add("Thunderbolt mode", 15, 0, lambda x: f"0x{x:04X}")
    if cable:
        w.add("Cable speed", 18, 16, {1: "USB 3.2 Gen1", 2: "10 Gbps", 3: "10 and 20 Gbps"})
        w.add("Rounded data rates", 20, 19, ["3rd gen non-rounded", "3rd and 4th gen, rounded and non-rounded"])
        w.flag("Optical", 21)
        w.flag("Re-timer", 22)
        w.flag("Link training", 23, "unidirectional", "bidirectional")
        w.flag("Active", 25)
    else:
        w.flag("Adapter", 16, "legacy Thunderbolt 2 (TBT3 to TBT2)", "Thunderbolt 3")
        w.flag("vPro supported", 26)
        w.flag("Vendor specific B0", 30)
        w.flag("Vendor specific B1", 31)
    return w.node("Thunderbolt mode", "cable" if cable else "device")


def _cable_vdo(v: int, active: bool) -> Node:
    w = Word(v)
    w.add("HW version", 31, 28)
    w.add("FW version", 27, 24)
    w.add("VDO version", 23, 21, lambda x: f"1.{x}")
    w.add("Plug", 19, 18, ["USB-A", "USB-B", "USB-C", "captive"])
    w.flag("EPR capable", 17)
    w.add("Latency", 16, 13, LATENCY)
    w.add("Termination", 12, 11, ["VCONN not required", "VCONN required", "one end active", "both ends active"])
    vb = w.add("Maximum VBUS", 10, 9, MAX_VBUS)
    if active:
        w.flag("SBU supported", 8, "no", "yes")
        w.flag("SBU type", 7, "active", "passive")
    cur = w.add("VBUS current", 6, 5, CABLE_CURRENT)
    if active:
        w.flag("VBUS through cable", 4)
        w.flag("SOP'' controller", 3)
    spd = w.add("Highest speed", 2, 0, USB_SPEED)
    speed = USB_SPEED[spd] if spd < len(USB_SPEED) else "unknown speed"
    return w.node(
        "Active cable VDO 1" if active else "Passive cable VDO",
        f"{CABLE_CURRENT.get(cur, '?')}, {MAX_VBUS[vb]}, {speed}",
    )


def _active_vdo2(v: int) -> Node:
    w = Word(v)
    w.add("Maximum operating temperature", 31, 24, lambda x: f"{x} C")
    w.add("Shutdown temperature", 23, 16, lambda x: f"{x} C")
    w.add("U3/CLd power", 14, 12, [">10 mW", "5-10 mW", "1-5 mW", "0.5-1 mW", "0.2-0.5 mW", "50-200 uW", "<50 uW"])
    w.flag("U3 to U0", 11, "through U3S", "direct")
    w.flag("Physical connection", 10, "optical", "copper")
    w.flag("Active element", 9, "re-timer", "re-driver")
    w.flag("USB4 supported", 8, "no", "yes")
    w.add("USB 2.0 hub hops", 7, 6)
    w.flag("USB 2.0 supported", 5, "no", "yes")
    w.flag("USB 3.2 supported", 4, "no", "yes")
    w.flag("USB lanes", 3, "two", "one")
    w.flag("Optically isolated", 2)
    w.flag("USB generation", 0, "Gen2 or higher", "Gen1")
    return w.node("Active cable VDO 2")


def _ufp_vdo(v: int) -> Node:
    w = Word(v)
    w.add("VDO version", 31, 29, lambda x: f"1.{x}")
    caps = ["USB 2.0", "USB 2.0 billboard", "USB 3.2", "USB4"]
    w.add("Device capability", 27, 24, lambda x: ", ".join(c for i, c in enumerate(caps) if x >> i & 1) or "none")
    w.add("Connector (legacy)", 23, 22, CONNECTOR)
    if w.get(7):
        w.add("VCONN power", 10, 8, VCONN_W)
    w.flag("VCONN required", 7)
    w.flag("VBUS required", 6, "no", "yes")
    alts = ["Thunderbolt 3", "reconfigures pins", "does not reconfigure pins"]
    w.add("Alternate modes", 5, 3, lambda x: ", ".join(c for i, c in enumerate(alts) if x >> i & 1) or "none")
    w.add("Highest speed", 2, 0, USB_SPEED)
    return w.node("UFP VDO")


def _dfp_vdo(v: int) -> Node:
    w = Word(v)
    w.add("VDO version", 31, 29, lambda x: f"1.{x}")
    caps = ["USB 2.0", "USB 3.2", "USB4"]
    w.add("Host capability", 26, 24, lambda x: ", ".join(c for i, c in enumerate(caps) if x >> i & 1) or "none")
    w.add("Connector (legacy)", 23, 22, CONNECTOR)
    w.add("Port number", 4, 0)
    return w.node("DFP VDO")


def _ama_vdo(v: int) -> Node:
    w = Word(v)
    w.add("HW version", 31, 28)
    w.add("FW version", 27, 24)
    w.add("VCONN power", 7, 5, VCONN_W)
    w.flag("VCONN required", 4)
    w.flag("VBUS required", 3)
    w.add("USB signalling", 2, 0, ["USB 2.0 only", "USB 3.1 Gen1", "USB 3.1 Gen2", "USB 2.0 billboard only"])
    return w.node("Alternate mode adapter VDO")


def _vpd_vdo(v: int) -> Node:
    w = Word(v)
    w.add("HW version", 31, 28)
    w.add("FW version", 27, 24)
    w.add("Maximum VBUS", 16, 15, MAX_VBUS)
    if w.get(0):
        w.flag("Charge-through current", 14, "5 A", "3 A")
        w.add("VBUS impedance", 12, 7, lambda x: f"{x * 2} mOhm")
        w.add("Ground impedance", 6, 1, lambda x: f"{x} mOhm")
    w.flag("Charge-through", 0)
    return w.node("VCONN-powered device VDO")


def parse_identity(vdos: list[int], from_cable: bool) -> dict:
    """The facts of a Discover Identity ACK (VDOs after the VDM header)."""
    idh = vdos[0]
    out = {
        "vid": idh & 0xFFFF,
        "vendor": usbids.vendor(idh & 0xFFFF),
        "modal": bool(idh >> 26 & 1),
        "usb_host": bool(idh >> 31),
        "usb_device": bool(idh >> 30 & 1),
        "xid": vdos[1] if len(vdos) > 1 else 0,
        "pid": vdos[2] >> 16 if len(vdos) > 2 else 0,
        "bcd": vdos[2] & 0xFFFF if len(vdos) > 2 else 0,
        "vdos": [f"{v:08X}" for v in vdos],
    }
    ptype = idh >> 27 & 7
    out["product"] = usbids.product(out["vid"], out["pid"])
    if from_cable:
        out["type"] = CABLE_TYPES.get(ptype, f"type {ptype}")
        if ptype in (3, 4) and len(vdos) > 3:
            v = vdos[3]
            out.update(
                max_ma=CABLE_MA.get(v >> 5 & 3, 0),
                max_v=20 + 10 * (v >> 9 & 3),
                speed=USB_SPEED[v & 7] if v & 7 < len(USB_SPEED) else "unknown",
                length=LATENCY.get(v >> 13 & 15, "unknown"),
                epr=bool(v >> 17 & 1),
            )
    else:
        dfp = idh >> 23 & 7
        ufp_t = UFP_TYPES[ptype] if ptype < len(UFP_TYPES) and UFP_TYPES[ptype] else f"type {ptype}"
        dfp_t = DFP_TYPES[dfp] if dfp < len(DFP_TYPES) else f"type {dfp}"
        out["type"] = " / ".join(t for t, n in ((ufp_t, ptype), (dfp_t, dfp)) if n) or "undefined"
    return out


def _identity_nodes(vdos: list[int], from_cable: bool, svdm2: bool) -> list[Node]:
    out = []
    w = Word(vdos[0])
    w.flag("USB host capable", 31)
    w.flag("USB device capable", 30)
    ptype = w.add("Product type", 29, 27, CABLE_TYPES if from_cable else {i: t for i, t in enumerate(UFP_TYPES) if t})
    w.flag("Supports alternate modes", 26)
    dfp = 0
    if svdm2:
        dfp = 0 if from_cable else w.add("Product type (DFP)", 25, 23, DFP_TYPES)
        w.add("Connector", 22, 21, CONNECTOR)
    w.add("Vendor ID", 15, 0, lambda x: f"0x{x:04X} {usbids.vendor(x)}".strip())
    out.append(w.node("ID header"))
    if len(vdos) > 1:
        out.append(Node("USB-IF certification (XID)", f"0x{vdos[1]:08X}" if vdos[1] else "none"))
    if len(vdos) > 2:
        pid, name = vdos[2] >> 16, usbids.product(vdos[0] & 0xFFFF, vdos[2] >> 16)
        out.append(Node("Product", f"PID 0x{pid:04X} {name}".strip() + f", bcdDevice {vdos[2] & 0xFFFF:04X}"))
    rest = vdos[3:]
    if from_cable:
        kinds = {
            3: [lambda v: _cable_vdo(v, False)],
            4: [lambda v: _cable_vdo(v, True), _active_vdo2],
            6: [_vpd_vdo],
        }.get(ptype, [])
    elif not svdm2:
        kinds = [_ama_vdo] if ptype == 5 else []
    else:
        kinds = [_ufp_vdo] if ptype else []
        if dfp:
            # A port that is both gets a UFP VDO, a padding object and then the DFP VDO.
            kinds += ([lambda v: Node("Padding", f"0x{v:08X}")] if ptype else []) + [_dfp_vdo]
    for i, v in enumerate(rest):
        out.append(kinds[i](v) if i < len(kinds) else Node(f"VDO {i + 4}", f"0x{v:08X}"))
    return out


def command_name(svid: int, cmd: int) -> str:
    if cmd in COMMANDS:
        return COMMANDS[cmd]
    if svid == SVID_DP and cmd in DP_COMMANDS:
        return DP_COMMANDS[cmd]
    return f"command 0x{cmd:02X}"


def describe_vdm(objs: list[int], sop: str) -> tuple[str, list[Node]]:
    """(one-line summary, detail nodes)"""
    if not objs:
        return "VDM without a header", []
    hdr, vdos = objs[0], objs[1:]
    w = Word(hdr)
    svid = hdr >> 16
    if not w.get(15):
        w.add("Vendor ID", 31, 16, svid_name)
        w.flag("Structured", 15)
        w.add("Vendor use", 14, 0, lambda x: f"0x{x:04X}")
        return (
            f"unstructured {svid_name(svid)} 0x{hdr & 0x7FFF:04X}",
            [w.node("VDM header")] + [Node(f"VDO {i + 1}", f"0x{v:08X}") for i, v in enumerate(vdos)],
        )
    cable = sop != "SOP"
    w.add("SVID", 31, 16, svid_name)
    w.flag("Structured", 15)
    major = w.add("SVDM version", 14, 13, ["1.0", "2.x"])
    if major:
        w.add("SVDM minor version", 12, 11, ["2.0", "2.1"])
    pos = w.add("Object position", 10, 8)
    ctype = w.add("Command type", 7, 6, CMD_TYPES)
    cmd = w.get(4, 0)
    name = command_name(svid, cmd)
    w.add("Command", 4, 0, lambda x: name)
    nodes = [w.node("VDM header")]
    summary = f"{name} {CMD_TYPES[ctype]}"
    if svid != SVID_PD:
        summary = f"{svid_name(svid).split(' (')[0]}: {summary}" if not name.startswith("DP ") else summary
    if cmd == 1 and ctype == 1 and vdos:
        ident = parse_identity(vdos, cable)
        nodes += _identity_nodes(vdos, cable, major > 0)
        who = ident["product"] or ident["vendor"] or ""
        summary += f": {ident['vid']:04X}:{ident['pid']:04X} {who}".rstrip()
        summary += f", {ident['type']}" if ident["type"] != "undefined" else ""
        if ident.get("max_ma"):
            summary += f", {ident['max_ma'] // 1000} A, {ident['speed']}"
    elif cmd == 2 and ctype == 1:
        svids = parse_svids(vdos)
        nodes += [Node(f"SVID {i + 1}", svid_name(s)) for i, s in enumerate(svids)]
        summary += ": " + (", ".join(svid_name(s).split(" (0x")[0] for s in svids) or "none")
    elif cmd == 3 and ctype == 1:
        for i, v in enumerate(vdos):
            if svid == SVID_DP:
                nodes.append(describe_dp_caps(v, f"Mode {i + 1}: DisplayPort capabilities"))
            elif svid == SVID_TBT:
                nodes.append(describe_tbt_mode(v, cable))
            else:
                nodes.append(Node(f"Mode {i + 1}", f"0x{v:08X}"))
        summary += f": {len(vdos)} mode" + ("s" if len(vdos) != 1 else "")
        if svid == SVID_DP and vdos:
            summary += f", {nodes[1].value.split(' (0x')[0]}"
    elif svid == SVID_DP and cmd in (6, 0x10) and vdos:
        nodes.append(describe_dp_status(vdos[0]))
        summary += f": {nodes[-1].value.split(' (0x')[0]}"
    elif svid == SVID_DP and cmd == 0x11 and vdos:
        nodes.append(describe_dp_config(vdos[0]))
        summary += f": {nodes[-1].value.split(' (0x')[0]}"
    else:
        nodes += [Node(f"VDO {i + 1}", f"0x{v:08X}") for i, v in enumerate(vdos)]
        if cmd in (4, 5):
            summary += f", mode {pos}"
    return summary, nodes


def parse_svids(vdos: list[int]) -> list[int]:
    out = []
    for v in vdos:
        for s in (v >> 16, v & 0xFFFF):
            if s == 0:
                return out
            out.append(s)
    return out
