"""Capture files. The format is TI's own .pda, so both programs can open each other's files:
the raw record stream, preceded by one synthetic record holding the wall clock at the start."""

from __future__ import annotations

import struct
import time
from datetime import datetime, timedelta
from pathlib import Path

from .session import Session
from .titan import START_TIME, StreamParser, encode_record

_EPOCH_TICKS = 621355968000000000  # .NET ticks (100 ns since year 1) at the Unix epoch
_KIND_LOCAL = 1 << 63  # DateTime.ToBinary: a local time, stored as UTC ticks


def start_record(wall: float, device_time: float) -> bytes:
    ticks = _EPOCH_TICKS + round(wall * 1e7)
    return encode_record(START_TIME, 0, struct.pack("<QQ", ticks | _KIND_LOCAL, round(device_time * 1e7)))


def parse_start_record(payload: bytes) -> tuple[float | None, float]:
    """(wall clock as Unix time, analyzer clock) at the start of the capture."""
    stamp, dev = struct.unpack_from("<QQ", payload)
    ticks = stamp & (1 << 62) - 1
    wall = (ticks - _EPOCH_TICKS) / 1e7 if ticks > _EPOCH_TICKS else None
    if wall is not None and not stamp >> 62:  # no time zone recorded: take it as local time
        wall = (datetime(1970, 1, 1) + timedelta(seconds=wall)).timestamp()
    return wall, dev * 1e-7


class Writer:
    def __init__(self, path: str | Path, device_time: float, wall: float | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(self.path, "wb")
        self._f.write(start_record(time.time() if wall is None else wall, device_time))
        self._flushed = time.monotonic()

    def write(self, records):
        for r in records:
            self._f.write(r.raw)
        if time.monotonic() - self._flushed > 1:  # a crash loses at most a second
            self._f.flush()
            self._flushed = time.monotonic()

    def close(self):
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def load_bytes(data: bytes) -> Session:
    parser = StreamParser()
    records = parser.feed(data) + parser.finish()
    if not records:
        raise ValueError("no analyzer records in this file")
    wall = dev = None
    if records[0].type == START_TIME and len(records[0].payload) >= 16:
        wall, dev = parse_start_record(records.pop(0).payload)
    s = Session(dev, wall if wall is not None else 0.0)
    s.feed(records)
    if parser.skipped:
        s.find("warning", "damaged-file", f"{parser.skipped} bytes of the capture could not be parsed", t=0)
    s.finish()
    return s


def load(path: str | Path) -> Session:
    return load_bytes(Path(path).read_bytes())
