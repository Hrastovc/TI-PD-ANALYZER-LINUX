"""The analyzer itself: registers, capture control and the FIFO drain loop.

Only passive operations are implemented. The firmware also has active modes (cable e-marker,
sink, accessory and CC noise emulation) and an update protocol; those are deliberately absent.
"""

from __future__ import annotations

import struct
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

from . import libusb
from .titan import Record, StreamParser, parse_start

VID, PID = 0x0451, 0xACE9

REQ_REG_READ = 0xFE
REQ_FIFO_DEPTH = 0xFC  # u32: bytes waiting in the FIFO (not used by TI's software)
REQ_FIFO_READ = 0xFB  # consumes up to wLength bytes; a plain byte stream, not one record
REQ_START_MEASURE = 0xFA
REQ_STOP = 0xF9
REQ_START = 0xF6

# Measured: with no reads the depth climbs to about 10240 bytes and stays there. The device then
# drops new records until it is drained, i.e. it keeps the oldest data.
FIFO_SIZE = 10240
FIFO_FULL = FIFO_SIZE - 300

# The firmware answers a FIFO read from a 300 byte buffer but copies as many bytes as were asked for,
# so a longer request overwrites its RAM: a 1024 byte read was seen to destroy the mode and identity
# registers, and they stayed that way. Every FIFO read goes through read_fifo(), which refuses.
MAX_READ = 300
READ_SIZE = 256

MODES = [
    "passive sniffer",
    "cable e-marker emulation",
    "audio accessory",
    "debug accessory source",
    "debug accessory sink",
    "CC noise generator",
    "sink device",
]

REGISTERS = {
    0x03: ("MODE", 4),
    0x05: ("UID", 16),
    0x08: ("CMD1", 4),
    0x09: ("DATA1", 32),
    0x0F: ("VERSION", 4),
    0x1A: ("STATUS", 8),
    0x2D: ("BOOT_FLAGS", 12),
    0x2E: ("BUILD_DESC", 62),
    0x2F: ("DEVICE_INFO", 48),
    0x30: ("RX_SOURCE_CAPS", 62),
    0x33: ("TX_SINK_CAPS", 62),
    0x34: ("ACTIVE_PDO", 6),
    0x35: ("ACTIVE_RDO", 6),
    0x37: ("AUTO_NEGOTIATE_SINK", 24),
    0xF7: ("TITAN_MODE", 4),
}


def list_analyzers() -> list[libusb.DeviceInfo]:
    ctx = libusb.Context()
    try:
        return ctx.find(VID, PID)
    finally:
        ctx.close()


@dataclass
class CaptureStats:
    records: int = 0
    bytes: int = 0
    transfers: int = 0
    fifo_peak: int = 0
    overflows: int = 0  # times the device FIFO was found full, so records were lost
    skipped: int = 0
    truncated: int = 0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class Analyzer:
    serial: str | None = None
    stats: CaptureStats = field(default_factory=CaptureStats)

    def __post_init__(self):
        self._ctx = libusb.Context()
        try:
            self._h = self._ctx.open(VID, PID, self.serial)
        except Exception:
            self._ctx.close()
            raise
        self.start_time = 0.0
        self.measure = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self._h.close()
        self._ctx.close()

    @property
    def usb(self) -> libusb.DeviceInfo:
        return self._h.info

    def read_register(self, reg: int, length: int) -> bytes:
        """Register contents. The device prefixes them with a length byte, which is removed."""
        if not 1 <= length <= 62:
            raise ValueError("register length must be 1..62")
        raw = self._h.control_in(REQ_REG_READ, reg, length + 1)
        return raw[1 : 1 + min(raw[0], length)] if raw else b""

    def info(self) -> dict:
        ver = self.read_register(0x0F, 4)
        dev = self.read_register(0x2F, 48).split(b"\0")[0].decode("ascii", "replace")
        mode = self.read_register(0xF7, 4)
        mode_id = mode[0] & 0xF if mode else -1
        return {
            "product": self.usb.product,
            "serial": self.usb.serial,
            "usb": self.usb.node,
            "firmware": ".".join(f"{b:02X}" for b in reversed(ver)),
            "device": " ".join(dev.split()),
            "build": self.read_register(0x2E, 62).split(b"\0")[0].decode("ascii", "replace"),
            "mode": MODES[mode_id] if 0 <= mode_id < len(MODES) else f"invalid ({mode.hex()}), its memory is corrupted",
            "passive": mode_id == 0,
        }

    def queued(self) -> int:
        return struct.unpack("<I", self._h.control_in(REQ_FIFO_DEPTH, 1, 4))[0]

    def read_fifo(self, length: int = READ_SIZE) -> bytes:
        if not 0 < length <= MAX_READ:
            raise ValueError(f"FIFO reads over {MAX_READ} bytes corrupt the analyzer's memory")
        return self._h.control_in(REQ_FIFO_READ, 1, length)

    def start(self, measure: bool = True) -> float:
        self.measure = measure
        self._h.control_in(REQ_STOP, 1, 4)  # a crashed session may have left it running
        while self.read_fifo():
            pass
        resp = self._h.control_in(REQ_START_MEASURE if measure else REQ_START, 1, 6)
        if len(resp) != 6:
            raise libusb.UsbError(libusb.ERR_IO, "the analyzer refused to start capturing")
        self.start_time = parse_start(resp)
        return self.start_time

    def stop(self):
        self._h.control_in(REQ_STOP, 1, 4)

    def capture(
        self,
        stop: threading.Event | None = None,
        duration: float | None = None,
        measure: bool = True,
        idle: float = 0.004,
    ) -> Iterator[list[Record]]:
        """Yield batches of records until stopped; an empty batch is a chance to refresh a UI.

        The device timestamps records and buffers several seconds of them, so the host may be
        slow for a while without losing or distorting anything.
        """
        stop = stop or threading.Event()
        self.stats = st = CaptureStats()
        parser = StreamParser()
        self.start(measure)
        begin = last_check = last_yield = time.monotonic()
        clean = False
        try:
            while not stop.is_set() and (duration is None or time.monotonic() - begin < duration):
                now = time.monotonic()
                if now - last_check > 0.5:
                    last_check = now
                    depth = self.queued()
                    st.fifo_peak = max(st.fifo_peak, depth)
                    if depth >= FIFO_FULL:
                        st.overflows += 1
                data = self.read_fifo()
                st.transfers += 1
                if data:
                    recs = self._account(parser, parser.feed(data), len(data))
                    if recs:
                        last_yield = now
                        yield recs
                if len(data) < READ_SIZE:
                    if now - last_yield > 0.1:
                        last_yield = now
                        yield []
                    stop.wait(idle)
            clean = True
        finally:
            tail: list[Record] = []
            try:
                for _ in range(2 * FIFO_SIZE // READ_SIZE):
                    data = self.read_fifo()
                    if not data:
                        break
                    tail += self._account(parser, parser.feed(data), len(data))
                self.stop()
            except libusb.UsbError:
                if clean:
                    raise
            tail += self._account(parser, parser.finish(), 0)
        if tail:
            yield tail

    def _account(self, parser: StreamParser, recs: list[Record], nbytes: int) -> list[Record]:
        self.stats.records += len(recs)
        self.stats.bytes += nbytes
        self.stats.skipped, self.stats.truncated = parser.skipped, parser.truncated
        return recs
