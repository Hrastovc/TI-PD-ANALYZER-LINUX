"""PD message header parsing and the one-line summary and detail tree for every message type."""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field

from .extended import EXTENDED, describe_extended
from .objects import Pdo, describe_pdo, describe_rdo, parse_pdo, parse_rdo
from .tree import Node, Word
from .vdm import USB_SPEED, describe_vdm

CONTROL = {
    1: "GoodCRC",
    2: "GotoMin",
    3: "Accept",
    4: "Reject",
    5: "Ping",
    6: "PS_RDY",
    7: "Get_Source_Cap",
    8: "Get_Sink_Cap",
    9: "DR_Swap",
    10: "PR_Swap",
    11: "VCONN_Swap",
    12: "Wait",
    13: "Soft_Reset",
    14: "Data_Reset",
    15: "Data_Reset_Complete",
    16: "Not_Supported",
    17: "Get_Source_Cap_Extended",
    18: "Get_Status",
    19: "FR_Swap",
    20: "Get_PPS_Status",
    21: "Get_Country_Codes",
    22: "Get_Sink_Cap_Extended",
    23: "Get_Source_Info",
    24: "Get_Revision",
}
DATA = {
    1: "Source_Capabilities",
    2: "Request",
    3: "BIST",
    4: "Sink_Capabilities",
    5: "Battery_Status",
    6: "Alert",
    7: "Get_Country_Info",
    8: "Enter_USB",
    9: "EPR_Request",
    10: "EPR_Mode",
    11: "Source_Info",
    12: "Revision",
    15: "Vendor_Defined",
}
REVISIONS = ["1.0", "2.0", "3.x", "reserved"]
EPR_ACTIONS = {1: "Enter", 2: "Enter Acknowledged", 3: "Enter Succeeded", 4: "Enter Failed", 5: "Exit"}
EPR_FAIL = [
    "unknown cause",
    "cable not EPR capable",
    "source failed to become VCONN source",
    "EPR bit not set in RDO",
    "source cannot enter EPR now",
    "EPR bit not set in PDO",
]


def crc32(data: bytes) -> int:
    return zlib.crc32(data)


@dataclass(slots=True)
class Message:
    sop: str
    header: int
    data: bytes  # objects, or extended header plus chunk
    crc_ok: bool = True
    ext_header: int = 0
    objects: list[int] = field(default_factory=list)

    @property
    def mtype(self) -> int:
        return self.header & 0x1F

    @property
    def ndo(self) -> int:
        return self.header >> 12 & 7

    @property
    def extended(self) -> bool:
        return bool(self.header >> 15)

    @property
    def msg_id(self) -> int:
        return self.header >> 9 & 7

    @property
    def revision(self) -> int:
        return self.header >> 6 & 3

    @property
    def source(self) -> bool:
        """Sender's power role; only meaningful on SOP."""
        return self.sop == "SOP" and bool(self.header >> 8 & 1)

    @property
    def dfp(self) -> bool:
        return self.sop == "SOP" and bool(self.header >> 5 & 1)

    @property
    def from_cable(self) -> bool:
        return self.sop != "SOP" and bool(self.header >> 8 & 1)

    @property
    def sender(self) -> str:
        if self.sop != "SOP":
            return "Cable" if self.from_cable else "Port"
        return "Source" if self.source else "Sink"

    @property
    def is_goodcrc(self) -> bool:
        return self.header & 0xF01F == 1

    @property
    def name(self) -> str:
        if self.extended:
            table: dict = {k: v[0] for k, v in EXTENDED.items()}
        else:
            table = DATA if self.ndo else CONTROL
        return table.get(self.mtype, f"Reserved_{self.mtype}")

    # Extended message header
    @property
    def chunked(self) -> bool:
        return bool(self.ext_header >> 15)

    @property
    def chunk(self) -> int:
        return self.ext_header >> 11 & 15

    @property
    def chunk_request(self) -> bool:
        return self.chunked and bool(self.ext_header >> 10 & 1)

    @property
    def data_size(self) -> int:
        return self.ext_header & 0x1FF


def parse_message(sop: str, body: bytes, bits: int | None = None) -> Message | None:
    """body is header, data and the 4 byte CRC as captured. None when it is too short to be one."""
    if bits and bits // 8 < len(body):
        body = body[: bits // 8]
    if len(body) < 6:
        return None
    crc_ok = crc32(body[:-4]) == struct.unpack("<I", body[-4:])[0]
    m = Message(sop, struct.unpack_from("<H", body)[0], body[2:-4], crc_ok)
    if m.extended:
        if len(m.data) >= 2:
            m.ext_header = struct.unpack_from("<H", m.data)[0]
    else:
        n = min(m.ndo, len(m.data) // 4)
        m.objects = list(struct.unpack_from(f"<{n}I", m.data))
    return m


def header_node(m: Message) -> Node:
    w = Word(m.header)
    w.flag("Extended", 15)
    w.add("Data objects", 14, 12)
    w.add("Message ID", 11, 9)
    if m.sop == "SOP":
        w.flag("Power role", 8, "source", "sink")
    else:
        w.flag("Sent by", 8, "cable plug", "port")
    w.add("Spec revision", 7, 6, REVISIONS)
    if m.sop == "SOP":
        w.flag("Data role", 5, "DFP (host)", "UFP (device)")
    w.add("Message type", 4, 0, lambda x: f"{x} {m.name}")
    return Node("Header", f"0x{m.header:04X}", "", tuple(w.nodes))


def _alert(v: int) -> Node:
    w = Word(v)
    kinds = {
        25: "battery status change",
        26: "over-current",
        27: "over-temperature",
        28: "operating condition change",
        29: "source input change",
        30: "over-voltage",
        31: "extended",
    }
    text = ", ".join(n for b, n in kinds.items() if v >> b & 1) or "none"
    w.add("Type", 31, 24, lambda x: text)
    w.add("Fixed batteries", 23, 20, lambda x: f"0b{x:04b}")
    w.add("Hot-swappable batteries", 19, 16, lambda x: f"0b{x:04b}")
    if w.get(31):
        w.add(
            "Extended event",
            3,
            0,
            {
                1: "power state change",
                2: "power button pressed",
                3: "power button released",
                4: "controller initiated wake",
            },
        )
    return w.node("Alert", text)


def _battery_status(v: int) -> Node:
    w = Word(v)
    cap = w.add("Present capacity", 31, 16, lambda x: "unknown" if x == 0xFFFF else f"{x / 10:g} Wh")
    w.flag("Invalid battery reference", 8)
    present = w.flag("Battery present", 9)
    st = w.add("State", 11, 10, ["charging", "discharging", "idle"]) if present else 0
    text = (
        "not present"
        if not present
        else f"{'unknown' if cap == 0xFFFF else f'{cap / 10:g} Wh'}, {['charging', 'discharging', 'idle', '?'][st]}"
    )
    return w.node("Battery status", text)


def _enter_usb(v: int) -> Node:
    w = Word(v)
    mode = w.add("USB mode", 30, 28, ["USB 2.0", "USB 3.2", "USB4"])
    w.flag("USB4 dual-role data", 26)
    w.flag("USB 3.2 dual-role data", 25)
    w.add("Cable speed", 23, 21, USB_SPEED)
    w.add("Cable type", 20, 19, ["passive", "active re-timer", "active re-driver", "optically isolated"])
    w.add("Cable current", 18, 17, {0: "VBUS not supported", 2: "3 A", 3: "5 A"})
    w.flag("PCIe tunnelling", 16)
    w.flag("DisplayPort tunnelling", 15)
    w.flag("Thunderbolt 3 compatible", 14)
    w.flag("Host present", 13)
    return w.node("Enter USB", ["USB 2.0", "USB 3.2", "USB4"][mode] if mode < 3 else f"mode {mode}")


def _epr_mode(v: int) -> Node:
    w = Word(v)
    act = w.add("Action", 31, 24, EPR_ACTIONS)
    text = EPR_ACTIONS.get(act, f"action {act}")
    if act == 1:
        w.add("Sink operational power", 23, 16, lambda x: f"{x} W")
        text += f", {w.get(23, 16)} W"
    elif act == 4:
        why = w.add("Reason", 23, 16, EPR_FAIL)
        text += f": {EPR_FAIL[why] if why < len(EPR_FAIL) else why}"
    return w.node("EPR mode", text)


def _source_info(v: int) -> Node:
    w = Word(v)
    w.flag("Port type", 31, "guaranteed capability", "managed capability")
    w.add("Port maximum PDP", 23, 16, lambda x: f"{x} W")
    w.add("Port present PDP", 15, 8, lambda x: f"{x} W")
    w.add("Port reported PDP", 7, 0, lambda x: f"{x} W")
    return w.node("Source info", f"max {w.get(23, 16)} W, present {w.get(15, 8)} W, reported {w.get(7, 0)} W")


def _revision(v: int) -> Node:
    w = Word(v)
    return w.node("Revision", f"{w.get(31, 28)}.{w.get(27, 24)} version {w.get(23, 20)}.{w.get(19, 16)}")


def _bist(v: int) -> Node:
    w = Word(v)
    mode = w.add(
        "Mode", 31, 28, {5: "carrier mode", 8: "test data", 9: "shared test mode entry", 10: "shared test mode exit"}
    )
    return w.node(
        "BIST",
        {5: "carrier mode", 8: "test data", 9: "shared test entry", 10: "shared test exit"}.get(mode, f"mode {mode}"),
    )


_SINGLE = {3: _bist, 5: _battery_status, 6: _alert, 8: _enter_usb, 10: _epr_mode, 11: _source_info, 12: _revision}


def pdo_list(objs: list[int]) -> str:
    shown: list[Pdo] = [parse_pdo(v) for v in objs if v]
    return ", ".join(p.text() for p in shown)


def describe(m: Message, caps: list[int] | None = None, payload: bytes | None = None) -> tuple[str, list[Node]]:
    """(one-line summary, detail nodes). caps are the source capabilities a request refers to;
    payload is the reassembled body of an extended message, when complete."""
    head = [header_node(m)]
    if m.extended:
        w = Word(m.ext_header)
        w.flag("Chunked", 15)
        w.add("Chunk number", 14, 11)
        w.flag("Chunk request", 10)
        w.add("Data size", 8, 0)
        head.append(Node("Extended header", f"0x{m.ext_header:04X}", "", tuple(w.nodes)))
        if m.chunk_request:
            return f"requests chunk {m.chunk}", head
        if payload is None:
            return f"chunk {m.chunk} of a {m.data_size} byte message", head + [Node("Data", m.data[2:].hex(" "))]
        summary, nodes = describe_extended(m.mtype, payload, m.sop)
        return summary, head + nodes
    if not m.ndo:
        return "", head
    objs = m.objects
    if len(objs) < m.ndo:
        return f"truncated: {len(objs)} of {m.ndo} objects", head
    if m.mtype in (1, 4):
        return pdo_list(objs), head + [describe_pdo(v, i + 1, m.mtype == 1) for i, v in enumerate(objs)]
    if m.mtype == 2:
        return parse_rdo(objs[0], caps).text(), head + [describe_rdo(objs[0], caps)]
    if m.mtype == 9:
        # An EPR request carries a copy of the PDO it selects, so it can always be resolved.
        pos = objs[0] >> 28
        own = [0] * (pos - 1) + [objs[1]] if pos and len(objs) > 1 else caps
        nodes = [describe_rdo(objs[0], own)] + [describe_pdo(v, pos, True) for v in objs[1:2]]
        return parse_rdo(objs[0], own).text(), head + nodes
    if m.mtype == 15:
        summary, nodes = describe_vdm(objs, m.sop)
        return summary, head + nodes
    if m.mtype == 7:
        cc = bytes((objs[0] >> 24, objs[0] >> 16 & 0xFF)).decode("ascii", "replace")
        return cc, head + [Node("Country", cc)]
    if m.mtype in _SINGLE:
        n = _SINGLE[m.mtype](objs[0])
        return n.value.split(" (0x")[0], head + [n]
    return " ".join(f"{v:08X}" for v in objs), head + [
        Node(f"Object {i + 1}", f"0x{v:08X}") for i, v in enumerate(objs)
    ]


def build(
    mtype: int,
    *,
    sop: str = "SOP",
    objects: list[int] | None = None,
    ext: bytes | None = None,
    chunk: int = 0,
    size: int | None = None,
    msg_id: int = 0,
    source: bool = True,
    dfp: bool = True,
    revision: int = 2,
    cable: bool = False,
) -> bytes:
    """Header, data and CRC of a message. Used by the simulator and the tests."""
    hdr = mtype | revision << 6 | msg_id << 9 | (cable if sop != "SOP" else source) << 8
    if sop == "SOP":
        hdr |= dfp << 5
    if ext is not None:
        body = struct.pack("<H", 0x8000 | chunk << 11 | (len(ext) if size is None else size)) + ext
        body += b"\0" * (-len(body) % 4)
        hdr |= 0x8000 | (len(body) // 4) << 12
    else:
        body = struct.pack(f"<{len(objects or [])}I", *(objects or []))
        hdr |= len(objects or []) << 12
    raw = struct.pack("<H", hdr) + body
    return raw + struct.pack("<I", crc32(raw))
