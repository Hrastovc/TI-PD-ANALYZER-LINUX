"""Payloads of extended messages (after chunk reassembly)."""

from __future__ import annotations

import struct

from .. import usbids
from .objects import describe_pdo, parse_pdo
from .tree import Node, amps, volts

TEMP_STATUS = ["not supported", "normal", "warning", "over-temperature"]
POWER_STATES = ["not supported", "S0", "Modern Standby", "S3", "S4", "S5", "G3"]
EXT_CONTROL = {1: "EPR_Get_Source_Cap", 2: "EPR_Get_Sink_Cap", 3: "EPR_KeepAlive", 4: "EPR_KeepAlive_Ack"}


def _flags(value: int, names: dict[int, str]) -> str:
    return ", ".join(n for b, n in names.items() if value >> b & 1) or "none"


def _vidpid(vid: int, pid: int) -> list[Node]:
    return [
        Node("Vendor", f"0x{vid:04X} {usbids.vendor(vid)}".strip()),
        Node("Product", f"0x{pid:04X} {usbids.product(vid, pid)}".strip()),
    ]


def _source_caps_ext(d: bytes):
    vid, pid, xid, fw, hw, vreg, hold, comp, touch, p1, p2, p3, ttemp, inputs, batt, spr = struct.unpack_from(
        "<HHIBBBBBBHHHBBBB", d
    )
    epr = d[24] if len(d) > 24 else 0
    nodes = _vidpid(vid, pid) + [
        Node("XID", f"0x{xid:08X}"),
        Node("FW / HW version", f"{fw} / {hw}"),
        Node("Voltage regulation", f"0x{vreg:02X}"),
        Node("Holdup time", f"{hold} ms" if hold else "not supported"),
        Node("Compliance", _flags(comp, {0: "LPS", 1: "PS1", 2: "PS2"})),
        Node("Touch current", f"0x{touch:02X}"),
        Node("Peak current 1/2/3", f"0x{p1:04X} / 0x{p2:04X} / 0x{p3:04X}"),
        Node("Touch temperature", str(ttemp)),
        Node(
            "Source inputs",
            _flags(inputs, {0: "external supply", 1: "external supply unconstrained", 2: "internal battery"}),
        ),
        Node("Batteries", f"{batt & 15} fixed, {batt >> 4} hot-swappable"),
        Node("Source PDP rating", f"{spr} W" + (f", EPR {epr} W" if epr else "")),
    ]
    return f"{vid:04X}:{pid:04X} {usbids.vendor(vid)}, {epr or spr} W", nodes


def _sink_caps_ext(d: bytes):
    vid, pid, xid, fw, hw, ver, step, load, comp, ttemp, batt, modes, pmin, pop, pmax = struct.unpack_from(
        "<HHIBBBBHBBBBBBB", d
    )
    nodes = _vidpid(vid, pid) + [
        Node("XID", f"0x{xid:08X}"),
        Node("FW / HW version", f"{fw} / {hw}"),
        Node("SKEDB version", str(ver)),
        Node("Load step", f"0x{step:02X}"),
        Node("Load characteristics", f"0x{load:04X}"),
        Node("Compliance", _flags(comp, {0: "LPS", 1: "PS1", 2: "PS2"})),
        Node("Touch temperature", str(ttemp)),
        Node("Batteries", f"{batt & 15} fixed, {batt >> 4} hot-swappable"),
        Node(
            "Sink modes",
            _flags(
                modes,
                {
                    0: "PPS charging",
                    1: "VBUS powered",
                    2: "mains powered",
                    3: "battery powered",
                    4: "battery essentially unlimited",
                    5: "AVS",
                },
            ),
        ),
        Node("Sink PDP min/operational/max", f"{pmin} / {pop} / {pmax} W"),
    ]
    if len(d) >= 24:
        nodes.append(Node("EPR sink PDP min/operational/max", f"{d[21]} / {d[22]} / {d[23]} W"))
    return f"{vid:04X}:{pid:04X} {usbids.vendor(vid)}, {pmin}/{pop}/{pmax} W", nodes


def _status(d: bytes, sop: str):
    temp = "not supported" if not d[0] else "below 2 C" if d[0] == 1 else f"{d[0]} C"
    if sop != "SOP":
        shut = bool(len(d) > 1 and d[1] & 1)
        return f"cable {temp}" + (", THERMAL SHUTDOWN" if shut else ""), [
            Node("Internal temperature", temp),
            Node("Thermal shutdown", "yes" if shut else "no"),
        ]
    d = d.ljust(7, b"\0")
    events = _flags(d[3], {1: "over-current", 2: "over-temperature", 3: "over-voltage", 4: "current limit mode"})
    nodes = [
        Node("Internal temperature", temp),
        Node(
            "Present input",
            _flags(d[1], {1: "external power", 2: "external AC", 3: "internal battery", 4: "internal non-battery"}),
        ),
        Node("Present battery input", f"0x{d[2]:02X}"),
        Node("Event flags", events),
        Node("Temperature status", TEMP_STATUS[d[4] >> 1 & 3]),
        Node(
            "Power limited by",
            _flags(d[5], {1: "cable", 2: "other ports", 3: "external power", 4: "event flags", 5: "temperature"}),
        ),
        Node("Power state", POWER_STATES[d[6] & 7] if d[6] & 7 < len(POWER_STATES) else str(d[6] & 7)),
    ]
    return f"{temp}, events: {events}", nodes


def _pps_status(d: bytes):
    mv, ma, flags = struct.unpack_from("<HBB", d)
    v = "not supported" if mv == 0xFFFF else volts(mv * 20)
    i = "not supported" if ma == 0xFF else amps(ma * 50)
    mode = "current limit" if flags & 8 else "constant voltage"
    return f"{v} {i}, {mode}", [
        Node("Output voltage", v),
        Node("Output current", i),
        Node("Temperature", TEMP_STATUS[flags >> 1 & 3]),
        Node("Operating mode", mode),
    ]


def _battery_caps(d: bytes):
    vid, pid, design, full, info = struct.unpack_from("<HHHHB", d)

    def wh(x):
        return "no battery" if x == 0 else "unknown" if x == 0xFFFF else f"{x / 10:g} Wh"

    return f"design {wh(design)}, last full {wh(full)}", _vidpid(vid, pid) + [
        Node("Design capacity", wh(design)),
        Node("Last full charge", wh(full)),
        Node("Reference", "invalid" if info & 1 else "valid"),
    ]


def _manufacturer(d: bytes):
    vid, pid = struct.unpack_from("<HH", d)
    text = d[4:].split(b"\0")[0].decode("ascii", "replace")
    return f'{vid:04X}:{pid:04X} "{text}"', _vidpid(vid, pid) + [Node("String", text)]


def _get_battery(d: bytes):
    return f"battery {d[0]}", [Node("Battery reference", str(d[0]))]


def _get_manufacturer(d: bytes):
    target = {0: "port or cable plug", 1: "battery"}.get(d[0], str(d[0]))
    return target, [Node("Target", target), Node("Reference", str(d[1]))]


def _ext_control(d: bytes):
    name = EXT_CONTROL.get(d[0], f"type {d[0]}")
    return name, [Node("Type", name), Node("Data", f"0x{d[1]:02X}" if len(d) > 1 else "")]


def _country_codes(d: bytes):
    codes = [d[i : i + 2].decode("ascii", "replace") for i in range(2, min(len(d), 2 + 2 * d[0]), 2)]
    return " ".join(codes), [Node("Codes", " ".join(codes))]


def _country_info(d: bytes):
    cc = d[:2].decode("ascii", "replace")
    return cc, [Node("Country", cc), Node("Data", d[4:].hex(" "))]


def epr_objects(d: bytes) -> list[int]:
    return [struct.unpack_from("<I", d, i)[0] for i in range(0, len(d) - 3, 4)]


def _epr_caps(d: bytes, source: bool):
    objs = epr_objects(d)
    return ", ".join(parse_pdo(v).text() for v in objs if v), [
        describe_pdo(v, i + 1, source) for i, v in enumerate(objs) if v
    ]


# message type -> (name, smallest valid payload, decoder)
EXTENDED = {
    1: ("Source_Capabilities_Extended", 24, _source_caps_ext),
    2: ("Status", 1, _status),
    3: ("Get_Battery_Cap", 1, _get_battery),
    4: ("Get_Battery_Status", 1, _get_battery),
    5: ("Battery_Capabilities", 9, _battery_caps),
    6: ("Get_Manufacturer_Info", 2, _get_manufacturer),
    7: ("Manufacturer_Info", 4, _manufacturer),
    8: ("Security_Request", 0, None),
    9: ("Security_Response", 0, None),
    10: ("Firmware_Update_Request", 0, None),
    11: ("Firmware_Update_Response", 0, None),
    12: ("PPS_Status", 4, _pps_status),
    13: ("Country_Info", 4, _country_info),
    14: ("Country_Codes", 2, _country_codes),
    15: ("Sink_Capabilities_Extended", 21, _sink_caps_ext),
    16: ("Extended_Control", 1, _ext_control),
    17: ("EPR_Source_Capabilities", 4, lambda d: _epr_caps(d, True)),
    18: ("EPR_Sink_Capabilities", 4, lambda d: _epr_caps(d, False)),
    30: ("Vendor_Defined_Extended", 0, None),
}


def describe_extended(mtype: int, data: bytes, sop: str) -> tuple[str, list[Node]]:
    _, need, fn = EXTENDED.get(mtype, ("", 0, None))
    if fn is None:
        return f"{len(data)} bytes", [Node("Data", data.hex(" "))]
    if len(data) < need:
        return f"too short: {len(data)} of {need} bytes", [Node("Data", data.hex(" "))]
    return fn(data, sop) if fn is _status else fn(data)


class Reassembler:
    """Joins chunked extended messages, one stream per sender and message type."""

    def __init__(self):
        self._parts: dict[tuple, tuple[int, bytes]] = {}

    def add(self, key: tuple, chunk: int, size: int, data: bytes) -> bytes | None:
        """The complete payload once the last chunk arrived, otherwise None."""
        have = b""
        if chunk:
            nxt, have = self._parts.pop(key, (0, b""))
            if nxt != chunk:
                return None  # an earlier chunk was missed
        have += data
        if len(have) >= size:
            return have[:size]
        self._parts[key] = (chunk + 1, have)
        return None

    def reset(self):
        self._parts.clear()
