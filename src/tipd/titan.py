"""Titan wire format: the byte stream the analyzer's capture FIFO delivers.

Every record is a 16 byte little-endian header followed by a type specific payload:

    0  4  magic DE AD CA FE
    4  2  fine timestamp   (1/12 us ticks, wraps every 5 ms)
    6  2  duration         (1/3 us ticks)
    8  4  coarse timestamp (5 ms ticks since the analyzer powered up)
    12 2  total length including this header
    14 2  record type (low byte)
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

MAGIC = b"\xde\xad\xca\xfe"
HEADER = 16
MAX_RECORD = 1024  # far above the largest real record (a 260 byte unchunked extended message)

HEARTBEAT, VITALS, PD, HARD_RESET, CABLE_RESET = 10, 11, 12, 13, 14
BAD_BIT_TIME, BAD_CRC, TYPEC, FW_LOG, START_TIME, INVALID = 15, 16, 17, 18, 19, 20

TYPE_NAMES = {
    HEARTBEAT: "heartbeat",
    VITALS: "vitals",
    PD: "pd",
    HARD_RESET: "hard_reset",
    CABLE_RESET: "cable_reset",
    BAD_BIT_TIME: "bad_bit_time",
    BAD_CRC: "bad_crc",
    TYPEC: "typec",
    FW_LOG: "fw_log",
    START_TIME: "start_time",
    INVALID: "invalid",
}

# One count of the VBUS ADC is this many millivolts, so VBUS cannot be known any finer.
VBUS_LSB_MV = 25 * (77 + 45) / 45 * 1.311

SOP_NAMES = ["SOP", "SOP'", "SOP''", "SOP'-Debug", "SOP''-Debug"]

TYPEC_EVENTS = [
    "Detach (or PR_Swap/FR_Swap)",
    "Attach on CC1",
    "Attach on CC2",
    "Audio accessory attached",
    "Debug accessory attached",
    "Debug accessory attached (CC1)",
    "Debug accessory attached (CC2)",
    "Source attached",
    "CC state changed",
    "Cable (Ra) only, or sink without VBUS",
    "Sink attached, no VBUS",
]
CC_STATES = ["open", "Rp default USB", "Rp 1.5A", "Rp 3.0A", "Rd", "Ra", "unattached source", "VCONN", "unknown"]


def timestamp(coarse: int, fine: int) -> float:
    """Seconds since the analyzer powered up (0.8333 is the vendor's literal for 10/12)."""
    return (coarse * 50000 + fine * 0.8333) * 1e-7


def parse_start(resp: bytes) -> float:
    """Timestamp in the 6 byte reply to a start-capture request (coarse first, unlike records)."""
    coarse, fine = struct.unpack_from("<IH", resp)
    return timestamp(coarse, fine)


@dataclass(slots=True)
class Record:
    type: int
    time: float  # seconds since analyzer power-up
    duration_us: float
    raw: bytes  # complete record including the header

    @property
    def payload(self) -> bytes:
        return self.raw[HEADER:]

    @property
    def type_name(self) -> str:
        return TYPE_NAMES.get(self.type, f"type_{self.type}")


class StreamParser:
    """Reassembles records from arbitrary chunks of the FIFO byte stream.

    When the device FIFO overflows the firmware can cut a record short, so the bytes after a
    record are checked for the next magic before the declared length is trusted.
    """

    def __init__(self):
        self._buf = bytearray()
        self.skipped = 0  # bytes thrown away while resynchronising
        self.truncated = 0  # records the device cut short

    def feed(self, data: bytes) -> list[Record]:
        self._buf += data
        return self._parse(final=False)

    def finish(self) -> list[Record]:
        """Parse what is left when no more data will come."""
        out = self._parse(final=True)
        self.skipped += len(self._buf)
        self._buf.clear()
        return out

    def _parse(self, final: bool) -> list[Record]:
        out, buf, i = [], self._buf, 0
        while len(buf) - i >= HEADER:
            if buf[i : i + 4] != MAGIC:
                j = buf.find(MAGIC, i + 1)
                if j < 0:
                    j = len(buf) - 3  # keep a possible partial magic
                self.skipped += j - i
                i = j
                continue
            fine, dur, coarse, length, rtype = struct.unpack_from("<HHIHH", buf, i + 4)
            if not HEADER <= length <= MAX_RECORD:
                self.skipped += 4
                i += 4
                continue
            end = i + length
            nested = buf.find(MAGIC, i + 4, min(end + 3, len(buf)))
            if 0 <= nested < end:
                self.truncated += 1
                self.skipped += nested - i
                i = nested
                continue
            if len(buf) < end:
                break
            follow = buf[end : end + 4]
            if follow != MAGIC[: len(follow)]:
                # Not followed by a record: the header itself is unreliable, so hunt again.
                self.skipped += 4
                i += 4
                continue
            if len(follow) < 4 and follow and not final:
                break
            out.append(Record(rtype & 0xFF, timestamp(coarse, fine), dur / 3.0, bytes(buf[i:end])))
            i = end
        del buf[:i]
        return out


@dataclass(slots=True)
class Vitals:
    vbus_mv: int
    vbus_ma: int  # signed; the sign tells which way current flows through the analyzer
    cc1_mv: int
    cc2_mv: int  # receptacle side of CC2
    cc2_plug_mv: int  # plug side of CC2
    cc1_ma: int
    cc2_ma: int


def _signed_div(v: int, d: float) -> int:
    return round(v / d)


def decode_vitals(p: bytes) -> Vitals:
    """12 bytes: 10-bit ADC codes packed in a u32 and a u16, then three signed currents."""
    packed, cc2p, ibus, icc1, icc2 = struct.unpack_from("<IHhhh", p)
    # In TI's order of evaluation: some codes land exactly on half a millivolt.
    vbus = max(0.0, (packed & 0x3FF) * 25.0 * (77 + 45) / 45 * 1.311 - 700.0)
    return Vitals(
        round(vbus),
        _signed_div(ibus, 3),
        (packed >> 10 & 0x3FF) * 5,
        (packed >> 20 & 0x3FF) * 5,
        (cc2p & 0x3FF) * 25,
        _signed_div(icc1, 6),
        _signed_div(icc2, 6),
    )


@dataclass(slots=True)
class PdStatus:
    """The receiver's verdict on one packet (first 4 payload bytes of PD and reset records)."""

    preamble: bool
    sop: bool
    crc_ok: bool
    eop: bool
    data: bool
    bad_bit_time: bool
    hard_reset: bool
    cable_reset: bool
    sop_type: int
    bits: int
    low_nibble: int

    @property
    def sop_name(self) -> str:
        return SOP_NAMES[self.sop_type] if self.sop_type < len(SOP_NAMES) else f"SOP?{self.sop_type}"


def decode_pd_status(p: bytes) -> PdStatus:
    a, b, bits = struct.unpack_from("<BBH", p)
    return PdStatus(
        bool(a & 0x10),
        bool(a & 0x20),
        bool(a & 0x40),
        bool(a & 0x80),
        bool(b & 1),
        bool(b & 2),
        bool(b & 4),
        bool(b & 8),
        b >> 4 & 7,
        bits,
        a & 0xF,
    )


def decode_typec(p: bytes) -> tuple[int, str, str, str]:
    """(event id, event name, CC1 state, CC2 state)"""
    ev, cc = p[0], p[1]

    def state(n: int) -> str:
        return CC_STATES[n] if n < len(CC_STATES) else f"?{n}"

    name = TYPEC_EVENTS[ev] if ev < len(TYPEC_EVENTS) else f"event {ev}"
    return ev, name, state(cc & 0xF), state(cc >> 4)


def encode_record(rtype: int, time_s: float, payload: bytes, duration_us: float = 0) -> bytes:
    """Build a record. Used by the simulator and the tests."""
    ticks = round(time_s * 1e7)
    coarse, rest = divmod(ticks, 50000)
    return (
        MAGIC
        + struct.pack(
            "<HHIHH",
            min(round(rest / 0.8333), 65535),
            min(round(duration_us * 3), 65535),
            coarse,
            HEADER + len(payload),
            rtype,
        )
        + payload
    )
