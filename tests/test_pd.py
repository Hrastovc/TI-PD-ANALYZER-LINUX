"""Message decoding against real captures and hand-checked words."""

import json
import struct
from pathlib import Path

import pytest

from tipd import titan
from tipd.pd import vdm
from tipd.pd.extended import EXTENDED, Reassembler, describe_extended
from tipd.pd.message import build, crc32, describe, parse_message
from tipd.pd.objects import parse_pdo, parse_rdo

FIX = Path(__file__).resolve().parents[1] / "research/ti_interface/fixtures"


def decode(body, sop="SOP", caps=None):
    m = parse_message(sop, body)
    return m, describe(m, caps)[0]


def names(nodes):
    return {n.name: n.value for top in nodes for n in (top, *top.children)}


def test_message_captured_from_hardware():
    raw = bytes.fromhex(json.loads((FIX / "pd_rx_valid_fixture.json").read_text())["packet_hex"])
    st = titan.decode_pd_status(raw[16:])
    m = parse_message(st.sop_name, raw[20:], st.bits)
    assert st.crc_ok and m.crc_ok and m.name == "Source_Capabilities" and m.sender == "Source"
    assert describe(m)[0] == "5 V 3 A, 9 V 2 A, 12 V 1.5 A"


def test_crc_detects_a_flipped_bit():
    body = bytearray(build(3))
    body[1] ^= 1
    assert not parse_message("SOP", bytes(body)).crc_ok
    assert crc32(b"123456789") == 0xCBF43926


@pytest.mark.parametrize(
    "word,text",
    [
        (0x0001912C, "5 V 3 A"),
        (0x000641F4, "20 V 5 A"),
        (0xC9A42164, "3.3-21 V 5 A PPS"),
        (0xD3C096F0 & ~(3 << 26), "15-48 V 240 W AVS"),
        (0x9904B12C, "15-20 V 3 A variable"),
        (0xE00641F4 & ~0xFFFFF | 300 << 10 | 225, "9-15 V 3 A, 2.25 A to 20 V AVS"),
    ],
)
def test_power_objects(word, text):
    assert parse_pdo(word).text() == text


def test_requests_resolve_against_the_offer():
    caps = [0x0001912C, 0x0002D12C, 0xC9A42164]
    fixed = parse_rdo(2 << 28 | 200 << 10 | 300, caps)
    assert (fixed.mv, fixed.ma, fixed.max_ma) == (9000, 2000, 3000)
    pps = parse_rdo(3 << 28 | (8400 // 20) << 9 | 60, caps)
    assert (pps.mv, pps.ma) == (8400, 3000)
    assert parse_rdo(5 << 28, caps).pdo is None
    assert "not captured" in parse_rdo(2 << 28, None).text()


def test_epr_request_uses_its_own_copy_of_the_pdo():
    _, text = decode(build(9, objects=[8 << 28 | 1 << 22 | 500 << 10 | 500, 28000 // 50 << 10 | 500], source=False))
    assert text == "PDO 8: 28 V 5 A"


def test_discover_identity_of_a_cable():
    objs = [0xFF00A041, 0x18002109, 0x1234, 0x01020100, 0x00082042]
    m, text = decode(build(15, sop="SOP'", objects=objs, cable=True), "SOP'")
    assert m.sender == "Cable" and "passive cable, 5 A, USB 3.2/USB4 Gen2" in text
    ident = vdm.parse_identity(objs[1:], True)
    assert (ident["max_ma"], ident["max_v"], ident["vid"], ident["pid"]) == (5000, 20, 0x2109, 0x0102)


def test_displayport_words_seen_on_a_real_dock():
    assert vdm.dp_caps_pins(0x000C004D) == ("CD", "")  # HP G5, confirmed by the DUT's kernel
    assert vdm.dp_caps_pins(0x00000C05 & ~0x40) == ("CD", "")  # a plug swaps the two masks
    n = names([vdm.describe_dp_status(0x19A)])
    assert n["HPD"].startswith("high") and n["IRQ_HPD"] == "yes" and n["Connected"] == "DP sink"
    assert vdm.dp_config_pin(0x0806) == "D"


def test_svid_list_stops_at_zero():
    assert vdm.parse_svids([0xFF018087, 0x03F00000, 0x12345678]) == [0xFF01, 0x8087, 0x03F0]


def test_chunks_are_joined_in_order_only():
    r = Reassembler()
    assert r.add("k", 0, 40, b"a" * 26) is None
    assert r.add("k", 1, 40, b"b" * 16) == b"a" * 26 + b"b" * 14
    assert r.add("k", 0, 60, b"a" * 26) is None
    assert r.add("k", 2, 60, b"c" * 26) is None
    assert r.add("k", 1, 60, b"b" * 26) is None


def test_extended_payloads():
    assert describe_extended(12, struct.pack("<HBB", 460, 58, 0x0A), "SOP")[0] == "9.2 V 2.9 A, current limit"
    caps = struct.pack("<HHIBBBBBBHHHBBBBB", 0x03F0, 1, 0, 1, 2, 0, 3, 0, 0, 0, 0, 0, 0, 1, 0, 100, 140)
    assert describe_extended(1, caps, "SOP")[0].endswith("140 W")
    assert describe_extended(7, struct.pack("<HH", 0x03F0, 1) + b"HP Inc\0", "SOP")[0].endswith('"HP Inc"')


@pytest.mark.parametrize("mtype", list(EXTENDED) + [29])
def test_short_extended_payloads_do_not_raise(mtype):
    for n in range(30):
        for sop in ("SOP", "SOP'"):
            describe_extended(mtype, bytes(range(n)), sop)


def test_every_data_message_type_decodes_any_content():
    for mtype in range(32):
        for word in (0, 0xFFFFFFFF, 0x12345678, 0xFF018110):
            for n in (1, 2, 7):
                for sop in ("SOP", "SOP'"):
                    m = parse_message(sop, build(mtype, sop=sop, objects=[word] * n))
                    summary, nodes = describe(m, [word] * 7)
                    assert isinstance(summary, str) and all(node.lines() for node in nodes)
