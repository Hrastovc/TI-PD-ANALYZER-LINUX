"""Record framing, measurements and capture files."""

import json
import random
import struct
from pathlib import Path

import pytest

from tipd import pda, sim, titan
from tipd.device import MAX_READ, READ_SIZE, Analyzer

FIX = Path(__file__).resolve().parents[1] / "research/ti_interface/fixtures"


def records(data):
    p = titan.StreamParser()
    return p.feed(data) + p.finish(), p


def test_vendor_measurement_vectors():
    """The formulas must agree with the vectors derived from TI's own decoder."""
    n = 0
    for v in json.loads((FIX / "vital_measurement_vectors.json").read_text())["vectors"]:
        if "converted" in v:
            got, want = titan.decode_vitals(bytes.fromhex(v["payload_hex"])), v["converted"]
            assert (got.vbus_mv, got.cc1_mv, got.cc2_mv, got.cc2_plug_mv) == (
                want["VBUS_mV"],
                want["CC1_mV"],
                want["CC2_recep_mV"],
                want["CC2_plug_mV"],
            ), v["name"]
            assert abs(got.vbus_ma) == want["VBUS_mA_magnitude"], v["name"]
            assert got.vbus_ma * want["VBUS_current_sign"] >= 0, v["name"]
            n += 1
    assert n


def test_every_vbus_code():
    for row in json.loads((FIX / "vital_exhaustive_adc.json").read_text())["vbus_all_adc"]:
        adc = row.get("adc", row.get("vbus_adc"))
        assert titan.decode_vitals(struct.pack("<IHhhh", adc, 0, 0, 0, 0)).vbus_mv == row["VBUS_mV"]


def test_current_keeps_its_sign():
    assert titan.decode_vitals(struct.pack("<IHhhh", 0, 0, -1552, 6, -6)).vbus_ma == -517


def test_timestamps():
    fix = json.loads((FIX / "timestamp_fixtures.json").read_text())
    for r in fix["packet_headers"]:
        fine, _, coarse = struct.unpack_from("<HHI", bytes.fromhex(r["header_hex"]), 4)
        assert titan.timestamp(coarse, fine) == pytest.approx(r["expect_ts_100ns"] * 1e-7, abs=1e-7)
    for r in fix["start_responses"]:
        assert titan.parse_start(bytes.fromhex(r["hex"])) == pytest.approx(r["expect_ts_100ns"] * 1e-7, abs=1e-7)


@pytest.mark.parametrize("size", [1, 3, 16, 17, 255, 4096])
def test_any_chunking_gives_the_same_records(size):
    data = sim.capture("faults")
    want, _ = records(data)
    p, got = titan.StreamParser(), []
    for i in range(0, len(data), size):
        got += p.feed(data[i : i + size])
    got += p.finish()
    assert [r.raw for r in got] == [r.raw for r in want]
    assert p.skipped == 0 and b"".join(r.raw for r in got) == data


def test_resync_after_a_truncated_record():
    a, b, c = (titan.encode_record(titan.VITALS, t, bytes(12)) for t in (1, 2, 3))
    got, p = records(a + b[:20] + c)
    assert [r.raw for r in got] == [a, c]
    assert p.truncated == 1 and p.skipped == 20


def test_resync_after_garbage():
    a = titan.encode_record(titan.TYPEC, 1, b"\x01\x40")
    got, p = records(b"\x00\xde\xad" + a + b"junk" + a)
    # The first record is followed by junk, so its length cannot be trusted.
    assert got[-1].raw == a and p.skipped > 0


def test_random_input_never_raises():
    rnd = random.Random(1)
    base = sim.capture("dock")
    for _ in range(150):
        data = bytearray(base[:6000])
        for _ in range(rnd.randrange(1, 60)):
            data[rnd.randrange(len(data))] = rnd.randrange(256)
        cut = rnd.randrange(len(data))
        del data[cut : cut + rnd.randrange(40)]
        try:
            s = pda.load_bytes(bytes(data))
        except ValueError:
            continue
        json.dumps([e.as_json(detail=True) for e in s.events])
        json.dumps(s.state())


def test_pda_start_record_round_trip():
    wall = 1798724103.25
    rec, _ = records(pda.start_record(wall, 1234.5))
    assert rec[0].type == titan.START_TIME and len(rec[0].raw) == 32
    assert pda.parse_start_record(rec[0].payload) == (pytest.approx(wall, abs=1e-6), pytest.approx(1234.5))


def test_reads_vendor_layout_pda():
    s = pda.load(FIX / "synthetic.pda")
    assert len(s.vitals) == 1


def test_empty_file_is_refused():
    with pytest.raises(ValueError):
        pda.load_bytes(b"not a capture")


class FakeHandle:
    """An analyzer that serves a prepared FIFO and refuses the reads that corrupt the real one."""

    def __init__(self, data):
        self.fifo, self.data, self.log = bytearray(), data, []

    def control_in(self, request, value, length, timeout_ms=2000):
        self.log.append((request, length))
        if request == 0xFB:
            assert length <= MAX_READ
            out, self.fifo = bytes(self.fifo[:length]), self.fifo[length:]
            return out
        if request == 0xFC:
            return struct.pack("<I", len(self.fifo))
        if request in (0xFA, 0xF6):
            self.fifo += self.data
            return struct.pack("<IH", 20000, 0)
        return b"\xaa\xbb\xcc\xdd"

    def close(self):
        pass


def fake_analyzer(data):
    dev = Analyzer.__new__(Analyzer)
    dev._h, dev.start_time, dev.measure = FakeHandle(data), 0.0, True
    return dev


def test_capture_delivers_everything_and_stops_the_device():
    data = b"".join(sim.SCENARIOS["charger"]().records)
    dev = fake_analyzer(data)
    got = b"".join(r.raw for batch in dev.capture(duration=0.05) for r in batch)
    assert got == data and dev.start_time == pytest.approx(100.0)
    assert dev._h.log[-1][0] == 0xF9
    assert dev.stats.overflows == 0


def test_long_fifo_reads_are_impossible():
    dev = fake_analyzer(b"")
    assert READ_SIZE <= MAX_READ
    with pytest.raises(ValueError):
        dev.read_fifo(MAX_READ + 1)


def test_capture_reports_a_full_fifo(monkeypatch):
    dev = fake_analyzer(b"")
    now = iter(x * 0.6 for x in range(10000))
    monkeypatch.setattr("tipd.device.time.monotonic", lambda: next(now))
    monkeypatch.setattr(dev, "queued", lambda: 10218)
    for _ in dev.capture(duration=5, idle=0):
        pass
    assert dev.stats.overflows > 0 and dev.stats.fifo_peak == 10218
