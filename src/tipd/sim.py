"""Synthetic captures: repeatable negotiations for tests, demos and trying the tool without hardware."""

from __future__ import annotations

import struct
from collections.abc import Callable

from . import titan
from .pd.message import build

GOODCRC_DELAY = 0.00015


def fixed(mv: int, ma: int, flags: int = 0) -> int:
    return flags << 24 | (mv // 50) << 10 | ma // 10


def rdo(pos: int, ma: int, max_ma: int | None = None, mismatch: bool = False) -> int:
    return pos << 28 | mismatch << 26 | 1 << 25 | (ma // 10) << 10 | (ma if max_ma is None else max_ma) // 10


def vdm_header(svid: int, cmd: int, ctype: int = 0, pos: int = 0) -> int:
    return svid << 16 | 1 << 15 | 1 << 13 | pos << 8 | ctype << 6 | cmd


def encode_vitals(vbus_mv: float, vbus_ma: float, cc1_mv: float, cc2_mv: float) -> bytes:
    adc = 0 if vbus_mv < 1 else min(1023, round((vbus_mv + 700) / titan.VBUS_LSB_MV))
    packed = adc | min(1023, round(cc1_mv / 5)) << 10 | min(1023, round(cc2_mv / 5)) << 20
    return struct.pack("<IHhhh", packed, min(1023, round(cc2_mv / 25)), round(vbus_ma * 3), 0, 0)


class Link:
    """A scripted Type-C connection that produces analyzer records."""

    def __init__(self):
        self.t = 100.0
        self.records: list[bytes] = []
        self.ids: dict[tuple, int] = {}
        self.vbus = self.ibus = 0.0
        self.cc = (0.0, 0.0)
        self._next_vital = self.t

    def _put(self, rtype: int, payload: bytes, us: float = 0):
        self.records.append(titan.encode_record(rtype, self.t, payload, us))

    def wait(self, seconds: float):
        end = self.t + seconds
        while self._next_vital <= end:
            self.t = max(self.t, self._next_vital)
            self._put(titan.VITALS, encode_vitals(self.vbus, self.ibus, *self.cc))
            self._next_vital += 0.0175
        self.t = end

    def typec(self, event: int, cc1: int, cc2: int):
        self._put(titan.TYPEC, bytes((event, cc2 << 4 | cc1)))

    def packet(self, body: bytes, sop: int = 0, rtype: int = titan.PD, crc_ok: bool = True):
        us = (64 + 20 + len(body) * 10 + 5) / 0.3  # preamble, SOP, 4b5b data, EOP at 300 kbps
        status = bytes((0xB1 | crc_ok << 6, 1 | sop << 4)) + struct.pack("<H", len(body) * 8)
        self._put(rtype, status + body, us)
        self.wait(us * 1e-6)

    def send(
        self,
        mtype: int,
        *objects: int,
        source: bool = True,
        sop: int = 0,
        ack: bool = True,
        cable: bool = False,
        ext: bytes | None = None,
        chunk: int = 0,
        size: int | None = None,
        gap: float = 0.002,
        dfp: bool | None = None,
    ):
        name = titan.SOP_NAMES[sop]
        key = (sop, source if sop == 0 else cable)
        mid = self.ids.get(key, 0)
        dfp = source if dfp is None else dfp
        self.packet(
            build(
                mtype,
                sop=name,
                objects=list(objects),
                ext=ext,
                chunk=chunk,
                size=size,
                msg_id=mid,
                source=source,
                dfp=dfp,
                cable=cable,
            ),
            sop,
        )
        self.ids[key] = (mid + 1) % 8
        if ack:
            self.wait(GOODCRC_DELAY)
            self.packet(build(1, sop=name, msg_id=mid, source=not source, dfp=not dfp, cable=not cable), sop)
        self.wait(gap)

    def hard_reset(self):
        self._put(titan.HARD_RESET, bytes((0x30, 0x04, 0, 0)), 280)
        self.ids.clear()
        self.wait(0.03)

    def attach(self):
        self.wait(0.2)
        self.cc = (1680, 0)
        self.typec(1, 3, 0)
        self.vbus = 5000
        self.wait(0.15)

    def contract(self, caps: list[int], request: int, mv: float, ma: float):
        self.send(1, *caps)
        self.send(2, request, source=False)
        self.send(3)
        self.vbus = mv
        self.wait(0.06)
        self.send(6)
        self.ibus = ma
        self.wait(0.3)


CAPS_100W = [
    fixed(5000, 3000, 0x2E),
    fixed(9000, 3000),
    fixed(15000, 3000),
    fixed(20000, 5000),
    0xC0000000 | 210 << 17 | 33 << 8 | 100,
]
CABLE_5A = [0x18002109, 0x00001234, 0x01020100, 0x00082042]


def cable_identity(link: Link, vdos: list[int]):
    link.send(15, vdm_header(0xFF00, 1), sop=1)
    link.send(15, vdm_header(0xFF00, 1, 1), *vdos, sop=1, cable=True)


def charger() -> Link:
    """A 100 W charger with a 5 A cable: 20 V contract."""
    k = Link()
    k.attach()
    cable_identity(k, CABLE_5A)
    k.contract(CAPS_100W, rdo(4, 3250, 5000), 20000, 3100)
    k.wait(1.0)
    return k


def pps() -> Link:
    """Programmable supply: the sink steps the voltage every half second."""
    k = Link()
    k.attach()
    cable_identity(k, CABLE_5A)
    k.contract(CAPS_100W, rdo(1, 3000), 5000, 500)
    for mv in (8000, 8400, 8800, 9200):
        k.send(2, 5 << 28 | 1 << 25 | (mv // 20) << 9 | 3000 // 50, source=False)
        k.send(3)
        k.vbus = mv
        k.wait(0.02)
        k.send(6)
        k.ibus = 2900
        k.wait(0.5)
    k.send(20, source=False)
    k.send(12, ext=struct.pack("<HBB", 9200 // 20, 2900 // 50, 0x02))
    k.wait(0.3)
    return k


def dock() -> Link:
    """A USB-C dock powering a host and entering DisplayPort Alt Mode, pin assignment D."""
    k = Link()
    k.attach()
    k.contract([fixed(5000, 3000, 0x2E), fixed(9000, 3000), fixed(20000, 3000)], rdo(2, 2000), 9000, 550)
    # After a data role swap the host (sink) is the DFP and runs discovery.
    k.send(9, dfp=True)
    k.send(3, source=False, dfp=False)
    host = {"source": False, "dfp": True}
    dev = {"source": True, "dfp": False}
    for req, ack in (
        ([vdm_header(0xFF00, 1)], [vdm_header(0xFF00, 1, 1), 0x4C0003F0, 0, 0x036B0000, 0x45000000]),
        ([vdm_header(0xFF00, 2)], [vdm_header(0xFF00, 2, 1), 0xFF0103F0, 0]),
        ([vdm_header(0xFF01, 3)], [vdm_header(0xFF01, 3, 1), 0x000C004D]),
        ([vdm_header(0xFF01, 4, pos=1)], [vdm_header(0xFF01, 4, 1, 1)]),
        ([vdm_header(0xFF01, 0x10, pos=1), 1], [vdm_header(0xFF01, 0x10, 1, 1), 0x9A]),
        ([vdm_header(0xFF01, 0x11, pos=1), 0x0806], [vdm_header(0xFF01, 0x11, 1, 1)]),
    ):
        k.send(15, *req, **host)
        k.send(15, *ack, **dev)
    k.wait(0.3)
    k.send(15, vdm_header(0xFF01, 6, pos=1), 0x19A, **dev)
    k.wait(1.0)
    return k


def faults() -> Link:
    """Things going wrong: a missing GoodCRC with retries, a bad CRC, a hard reset, then a weak cable."""
    k = Link()
    k.attach()
    k.send(1, *CAPS_100W[:4], ack=False, gap=0.0009)
    k.ids[(0, True)] = 0
    k.send(1, *CAPS_100W[:4], ack=False, gap=0.03)
    bad = bytearray(build(2, objects=[rdo(4, 3000)], source=False, dfp=False))
    bad[4] ^= 0x10
    k.packet(bytes(bad), rtype=titan.BAD_CRC, crc_ok=False)
    k.wait(0.04)
    k.hard_reset()
    k.vbus = 0
    k.wait(0.7)
    k.vbus = 5000
    k.wait(0.2)
    cable_identity(k, [0x18002109, 0, 0x01020100, 0x00082020])
    k.contract(CAPS_100W, rdo(4, 4000, 5000, mismatch=True), 18200, 5700)
    k.wait(0.5)
    return k


SCENARIOS: dict[str, Callable[[], Link]] = {"charger": charger, "pps": pps, "dock": dock, "faults": faults}


def capture(name: str, wall: float = 1_767_225_600.0) -> bytes:
    """A complete .pda file of the named scenario."""
    from .pda import start_record

    return start_record(wall, 100.0) + b"".join(SCENARIOS[name]().records)
