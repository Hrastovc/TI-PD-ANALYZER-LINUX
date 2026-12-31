"""State tracking, diagnosis, exports, the DUT snapshot, the web API and the command line."""

import json
import threading
import urllib.error
import urllib.request

import pytest
from conftest import DATA

from tipd import cli, export, host, pda, render, sim, titan
from tipd.web.server import Engine, Server


def load(name):
    return pda.load_bytes(sim.capture(name))


def codes(s):
    return {f.code for f in s.findings}


@pytest.mark.parametrize("name", ["charger", "pps", "dock"])
def test_healthy_links_have_no_findings(name):
    assert load(name).findings == []


def test_charger_contract_and_cable():
    x = load("charger").state()
    assert x["contract"]["mv"] == 20000 and x["contract"]["ma"] == 3250 and x["contract"]["limit_ma"] == 5000
    assert x["identity"]["SOP'"]["max_ma"] == 5000


def test_pps_contract_follows_every_request():
    x = load("pps").state()
    assert x["contract"]["mv"] == 9200 and x["contract"]["kind"] == "pps"


def test_dock_enters_displayport():
    s = load("dock")
    dp = s.dp_state()
    assert (dp["pin"], dp["lanes"], dp["hpd"], dp["irqs"]) == ("D", 2, True, 1)
    assert s.data_role == {"Source": "UFP", "Sink": "DFP"}


def test_faults_are_all_found():
    s = load("faults")
    assert codes(s) == {
        "hard-reset",
        "no-goodcrc",
        "no-response",
        "bad_crc",
        "cable-current",
        "mismatch",
        "vbus-range",
        "over-current",
    }
    assert s.ranked()[0].level == "error"
    assert [e.retry for e in s.events if e.name == "Source_Capabilities"][:2] == [False, True]


def test_silent_sink():
    k = sim.Link()
    k.attach()
    for _ in range(4):
        k.send(1, *sim.CAPS_100W[:1], ack=False, gap=0.15)
        k.ids.clear()
    s = pda.load_bytes(pda.start_record(0, 100) + b"".join(k.records))
    assert "no-request" in codes(s)


def test_hpd_drop_and_missing_ps_rdy():
    k = sim.Link()
    k.attach()
    k.send(1, *sim.CAPS_100W[:2])
    k.send(2, sim.rdo(2, 2000), source=False)
    k.send(3)
    k.wait(0.7)
    for vdo in (0x9A, 0x1A):
        k.send(15, sim.vdm_header(0xFF01, 6, pos=1), vdo)
    s = pda.load_bytes(pda.start_record(0, 100) + b"".join(k.records))
    assert {"no-ps-rdy", "hpd-lost"} <= codes(s) and s.contract is None


def test_gap_and_analyzer_restart():
    def vit(t):
        return titan.encode_record(titan.VITALS, t, sim.encode_vitals(5000, 0, 0, 0))

    s = pda.load_bytes(pda.start_record(0, 100) + vit(100) + vit(103) + vit(1) + vit(1.02))
    assert {"gap", "analyzer-restart"} <= codes(s)
    assert s.vit_t == sorted(s.vit_t)


def test_real_vconn_swap():
    """Recorded between an RG Vita Pro and an HP dock; the DUT's kernel logged the same exchange."""
    s = pda.load(DATA / "hp-g5-vconn-swap.pda")
    want = [
        (0x0EAB, "Sink"),
        (0x0783, "Source"),
        (0x00A6, "Sink"),
        (0x02AB, "Sink"),
        (0x0983, "Source"),
        (0x0B86, "Source"),
    ]
    got = [(e.message.header, e.sender) for e in s.events if e.message and e.name != "GoodCRC"]
    assert got == want
    assert all(e.acked for e in s.events if e.message and e.name != "GoodCRC")
    assert not [f for f in s.findings if f.level != "info"]


def test_real_attach():
    """Unplugged and replugged: contract, power role swap, cable identity and DP entry on real hardware.

    The handheld's kernel logged the same 45 SOP messages. It cannot see the four between dock and cable.
    """
    s = pda.load(DATA / "hp-g5-attach.pda")
    pd = [e for e in s.events if e.message and e.name != "GoodCRC"]
    assert all(e.acked for e in pd)
    assert [(e.sender, e.name) for e in pd if e.sop == "SOP'"] == [
        ("Port", "Soft_Reset"),
        ("Cable", "Accept"),
        ("Port", "Vendor_Defined"),
        ("Cable", "Vendor_Defined"),
    ]
    assert s.contract.text() == "9 V 2 A" and len(s.source_caps) == 5
    assert s.data_role == {"Source": "UFP", "Sink": "DFP"}
    st = s.dp_state()
    assert (st["pin"], st["lanes"], st["hpd"]) == ("D", 2, True)
    # Normal start-up: VBUS collapsing in the role swap and the dock's HPD restart are not faults.
    assert codes(s) == {"not-supported", "hpd-restart"} and all(f.level == "info" for f in s.findings)
    kinds = [e.name for e in s.events if e.kind == "typec"]
    assert kinds.count("Detach") == 1 and kinds.count("Source is changing sides (power role swap)") == 1


def test_hpd_that_stays_low_is_a_fault():
    raw = (DATA / "hp-g5-attach.pda").read_bytes()
    records = titan.StreamParser().feed(raw)
    full = pda.load_bytes(raw)
    low = next(e for e in full.events if e.summary.endswith("HPD low") and "Attention" in e.summary)
    cut = [r for r in records if r.type == titan.START_TIME or r.time - full.start_time <= low.t + 0.01]
    s = pda.load_bytes(b"".join(r.raw for r in cut))
    assert "hpd-lost" in codes(s)


def test_real_dp_attention():
    s = pda.load(DATA / "hp-g5-dp-attention.pda")
    pd = [e for e in s.events if e.message and e.name != "GoodCRC"]
    assert len(pd) == 12 and {e.message.objects[0] for e in pd} == {0xFF01A106}
    assert s.dp_state()["hpd"] and s.dp_state()["irqs"] == 12
    assert codes(s) == {"late-start"}


def test_exports():
    s = load("faults")
    s.events[1].summary = "<script>alert(1)</script>"
    rows = [json.loads(x) for x in export.jsonl(s).splitlines()]
    assert len(rows) == len(s.events) + len(s.vitals) and [r["t"] for r in rows] == sorted(r["t"] for r in rows)
    assert export.measurements_csv(s).count("\n") == len(s.vitals) + 1
    page = export.report_html(s)
    assert "<script>" not in page and "Hard Reset" in page
    assert export.report_markdown(s).startswith("# ")
    assert json.loads(export.report_json(s))["findings"]


SNAPSHOT = """@@kernel
Linux 6.1 aarch64
@@model
Board
@@/sys/class/typec/port0/power_role
source [sink]
@@/sys/class/typec/port0/data_role
[host] device
@@/sys/class/typec/port0-partner/identity/id_header
0x440003f0
@@/sys/class/typec/port0-partner/identity/product
0x036b0000
@@/sys/class/typec/port0-partner/port0-partner.0/svid
ff01
@@/sys/class/typec/port0-partner/port0-partner.0/vdo
0x000c004d
@@/sys/class/typec/port0-partner/port0-partner.0/active
yes
@@/sys/class/typec/port0-partner/port0-partner.0/displayport/pin_assignment
C [D]
@@/sys/class/power_supply/tcpm-source-psy-6-004e/uevent
POWER_SUPPLY_ONLINE=1
POWER_SUPPLY_VOLTAGE_NOW=9000000
POWER_SUPPLY_CURRENT_MAX=2000000
@@/sys/kernel/debug/dri/0/dw-dp0/dp_mst_info
	port 3 - [00000000a] (output - SST SINK): ddps: 1, ldps: 0, sdp: 1/1, fec: false, conn: 0
payload_mask: 7, max_payloads: 3, start_slot: 1, pbn_div: 30
     1      3      1 45 - 59   448     N          DELL P2213
     2      2      2 30 - 44   448     N          DELL P2213
dpcd: 14 1e c2 81 01 11 01 83 2a 3f 04 00 00 00 84
branch oui: 90cc24 devid: SYNAS revision: hw: 1.0 sw: 5.7
payload table: 03 TABLE
@@/sys/kernel/debug/dri/0/dw-dp0/dp_status
	hpd status: plug
	link lanes: LANES
	link rate: 8100 MHz
	cr done:yes
	eq done:yes
DP mode: MST
@@end
"""


def snapshot(lanes=2):
    table = " ".join(["03"] * 29 + ["02"] * 15 + ["01"] * 15 + ["00"] * 4)
    return host.parse(SNAPSHOT.replace("TABLE", table).replace("LANES", str(lanes)), "dut")


def test_dut_snapshot():
    h = snapshot()
    assert h.contract() == (9000, 2000) and h.ports[0].role("power_role") == "sink"
    assert (
        h.mst["slots_used"] == 59 and h.mst["streams"] == 3 and [p["slots"] for p in h.mst["payloads"]] == [15, 15, 29]
    )
    assert h.link == {"lanes": 2, "rate_mbps": 8100, "mode": "MST", "trained": True, "hpd": "plug"}
    text = json.dumps(host.groups(h))
    assert "pin assignment D" in text and "03F0:036B" in text


def test_dut_comparison():
    s = pda.load(DATA / "hp-g5-dp-attention.pda")
    host.correlate(s, snapshot())
    assert {"host-vbus-ok", "host-mst"} <= codes(s) and not [f for f in s.findings if f.level != "info"]
    for name, lanes, code in (("dock", 1, "host-dp-lanes"), ("dock", 4, "host-dp-lanes"), ("charger", 2, "host-vbus")):
        s = load(name)
        host.correlate(s, snapshot(lanes))
        assert code in codes(s)


@pytest.mark.parametrize("target", ["-oProxyCommand=x", "a b"])
def test_ssh_target_cannot_be_an_option(target):
    with pytest.raises(ValueError):
        host.collect(target)


@pytest.fixture
def web():
    eng = Engine()
    srv = Server("127.0.0.1", 0, eng)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield eng, srv.url.rstrip("/")
    srv.closing.set()
    srv.shutdown()
    srv.server_close()


def request(url, data=None, **headers):
    req = urllib.request.Request(url, data=data, headers={k.replace("_", "-"): v for k, v in headers.items()})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_web_open_inspect_and_save(web):
    eng, url = web
    data = sim.capture("dock")
    assert request(url + "/api/open?name=x.pda", data, X_Tipd="1")[0] == 200
    with urllib.request.urlopen(url + "/api/stream", timeout=5) as r:
        d = json.loads(r.readline().decode().removeprefix("data: "))
    assert len(d["events"]) == len(eng.session.events) and len(d["vitals"]) == len(eng.session.vitals)
    assert json.loads(request(url + "/api/event?i=1")[1])["fields"]
    assert request(url + "/api/save?format=pda")[1] == data
    for fmt in ("html", "md", "csv", "jsonl"):
        assert request(url + "/api/save?format=" + fmt)[0] == 200
    for path in ("/", "/app.js", "/style.css"):
        assert request(url + path)[0] == 200


def test_web_refuses_foreign_requests(web):
    _, url = web
    assert request(url + "/", Host="evil.example")[0] == 403
    assert request(url + "/api/stop", b"")[0] == 403
    assert request(url + "/../cli.py")[0] == 404
    assert request(url + "/api/event?i=99")[0] == 400
    assert request(url + "/api/open", b"garbage", X_Tipd="1")[0] == 409


def test_web_needs_a_token_beyond_loopback():
    srv = Server("0.0.0.0", 0, Engine())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/"
    try:
        assert request(base)[0] == 403
        assert request(base + "?token=wrong")[0] == 403
        assert request(base + "?token=" + srv.token)[0] == 200
        assert request(base, Cookie="tipd=" + srv.token)[0] == 200
    finally:
        srv.closing.set()
        srv.shutdown()
        srv.server_close()


def test_command_line(tmp_path, capsys):
    f = str(tmp_path / "x.pda")
    assert cli.main(["sim", "faults", "-o", f]) == 0
    assert cli.main(["show", f, "-a", "-v"]) == 0
    assert "Hard Reset" in capsys.readouterr().out
    assert cli.main(["report", f, "--check"]) == 1
    for fmt in ("text", "json", "md", "html"):
        assert cli.main(["report", f, "-f", fmt, "-o", str(tmp_path / fmt)]) == 0
    assert cli.main(["export", f, "-f", "csv", "-o", str(tmp_path / "csv")]) == 0
    assert cli.main(["show", str(tmp_path / "missing.pda")]) == 1


def test_until_matching():
    s = load("faults")
    assert cli._matches(s, s.events, 0, "hard_reset") and cli._matches(s, [], 0, "over-current")
    assert not cli._matches(s, s.events, 0, "enter usb")


def test_plain_output_has_no_escape_codes():
    s = load("faults")
    st = render.Style(False)
    assert "\x1b" not in render.report_text(s, st) + "".join(render.event_line(e, st) for e in s.events)
