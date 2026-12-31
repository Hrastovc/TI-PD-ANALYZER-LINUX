"""Follows a stream of records: what is attached, what was negotiated, what went wrong."""

from __future__ import annotations

import bisect
import time as _time
from collections import Counter
from dataclasses import dataclass, field

from . import titan
from .pd import vdm
from .pd.extended import Reassembler, epr_objects
from .pd.message import Message, describe, parse_message
from .pd.objects import Pdo, Rdo, parse_pdo, parse_rdo
from .pd.tree import Node, amps, volts, watts

ERROR, WARNING, INFO = "error", "warning", "info"

# Limits from USB PD R3.2 chapter 6.6, with a little room for how the analyzer timestamps.
T_RECEIVE = 0.0015  # GoodCRC must follow (tReceive max is 1.1 ms)
T_SENDER_RESPONSE = 0.036  # tSenderResponse max is 33 ms
T_PS_TRANSITION = 0.55  # tPSTransition max, SPR
T_PS_TRANSITION_EPR = 1.02
T_VDM_RESPONSE = 0.030  # tVDMSenderResponse max
T_DP_START = 2.0  # docks drop HPD once while they set up their DisplayPort hub
T_HPD_BACK = 3.0  # HPD low for longer than this is reported as lost
VITALS_GAP = 0.25  # vitals normally arrive every 15-25 ms
VBUS_PRESENT = 3500  # mV; vSafe5V needs at least 4.75 V at the source
VBUS_GONE = 1000


@dataclass(slots=True)
class Event:
    index: int
    t: float  # seconds since capture start
    kind: str  # titan.TYPE_NAMES value
    raw: bytes
    duration_us: float = 0
    sop: str = ""
    sender: str = ""
    name: str = ""
    summary: str = ""
    msg_id: int = -1
    level: str = ""  # error or warning when the event itself is bad
    retry: bool = False
    acked: bool | None = None  # GoodCRC seen; None when not applicable or not known yet
    message: Message | None = None
    nodes: list[Node] = field(default_factory=list)

    def as_json(self, detail: bool = False) -> dict:
        d = {
            "i": self.index,
            "t": round(self.t, 6),
            "kind": self.kind,
            "sop": self.sop,
            "from": self.sender,
            "name": self.name,
            "summary": self.summary,
            "us": round(self.duration_us, 1),
        }
        if self.msg_id >= 0:
            d["id"] = self.msg_id
        if self.level:
            d["level"] = self.level
        if self.retry:
            d["retry"] = True
        if self.acked is not None:
            d["acked"] = self.acked
        if self.message:
            d["rev"] = {1: "2.0", 2: "3.x"}.get(self.message.revision, "1.0")
        if detail:
            d["raw"] = self.raw.hex()
            d["fields"] = [n.as_json() for n in self.nodes]
        return d


@dataclass(slots=True)
class Finding:
    level: str
    code: str
    text: str
    t: float
    event: int = -1
    count: int = 1

    def as_json(self) -> dict:
        return {
            "level": self.level,
            "code": self.code,
            "text": self.text,
            "t": round(self.t, 6),
            "event": self.event,
            "count": self.count,
        }


@dataclass
class Contract:
    pdo: Pdo
    rdo: Rdo
    t: float
    ready: float | None = None

    @property
    def mv(self) -> int:
        return self.rdo.mv

    @property
    def limit_ma(self) -> int:
        return max(self.rdo.max_ma, self.rdo.ma)

    def text(self) -> str:
        return f"{volts(self.mv)} {watts(self.rdo.mw) if self.rdo.mw else amps(self.rdo.ma)}" + (
            f" ({self.pdo.kind.replace('_', ' ').upper()})" if self.pdo.kind != "fixed" else ""
        )


class Session:
    """Feed it records in order; read `events`, `vitals`, `findings` and `state()` at any time."""

    def __init__(self, start_time: float | None = None, wall_start: float | None = None):
        self.start_time = start_time
        self.wall_start = wall_start if wall_start is not None else _time.time()
        self.events: list[Event] = []
        self.vit_t: list[float] = []
        self.vitals: list[titan.Vitals] = []
        self.findings: list[Finding] = []
        self.counts: Counter = Counter()
        self.pd_counts: Counter = Counter()
        self.overflowed = False
        self.end = 0.0
        self.energy_mws = 0.0
        self._last_dev_t: float | None = None
        self._offset = 0.0
        self._reset_link(forget_partner=True)

    # ---- state -------------------------------------------------------------------------------

    def _reset_link(self, forget_partner: bool):
        self.contract: Contract | None = None
        self._request: tuple[Rdo, Event] | None = None
        self._accepted: Event | None = None
        self._awaiting: tuple[Event, float, str] | None = None
        self._vdm_wait: dict[str, Event] = {}
        self._pending_ack: Event | None = None
        self._last_id: dict[tuple, tuple[int, int, Event]] = {}
        self._reasm = Reassembler()
        self._vbus_bad = self._ibus_bad = 0
        self._swap_t: float | None = None
        self._hpd_drop: Event | None = None
        self._dp_since = 0.0
        self.epr = False
        self.dp: dict = {}
        self.active_modes: set[int] = set()
        if forget_partner:
            self.attached: bool | None = None
            self.cc: tuple[str, str] | None = None
            self.source_caps: list[int] = []
            self.sink_caps: list[int] = []
            self.port_caps: dict[str, list[int]] = {}
            self.identity: dict[str, dict] = {}
            self.svids: dict[str, list[int]] = {}
            self.modes: dict[str, dict[int, list[int]]] = {}
            self.usb_mode = ""
            self.data_role: dict[str, str] = {}
            self.revision: dict[str, str] = {}

    def find(self, level: str, code: str, text: str, ev: Event | None = None, t: float | None = None):
        for f in reversed(self.findings):
            if f.code == code and f.text == text:
                f.count += 1
                return
        self.findings.append(
            Finding(level, code, text, ev.t if ev else (self.end if t is None else t), ev.index if ev else -1)
        )

    # ---- input -------------------------------------------------------------------------------

    def feed(self, records: list[titan.Record]) -> list[Event]:
        first = len(self.events)
        for r in records:
            self._one(r)
        return self.events[first:]

    def note_overflow(self):
        self.overflowed = True
        self.find(
            ERROR,
            "fifo-overflow",
            "The analyzer's buffer filled up because the host stopped reading; records are missing from this capture",
        )

    def _one(self, r: titan.Record):
        if r.type == titan.START_TIME:
            return
        self.counts[r.type_name] += 1
        if self.start_time is None:
            self.start_time = r.time
        if self._last_dev_t is not None and r.time < self._last_dev_t - 1:
            # The analyzer's clock restarted (it was replugged): continue after the last record.
            self._offset += self._last_dev_t - r.time
            self.find(WARNING, "analyzer-restart", "The analyzer lost power or was replugged during the capture")
        self._last_dev_t = r.time
        t = r.time - self.start_time + self._offset
        self.end = max(self.end, t)
        self._timeouts(t)
        if r.type == titan.VITALS:
            if len(r.payload) >= 12:
                self._vitals(t, titan.decode_vitals(r.payload))
            return
        if r.type == titan.HEARTBEAT:
            return
        ev = Event(len(self.events), t, r.type_name, r.raw, r.duration_us)
        self.events.append(ev)
        if r.type in (titan.PD, titan.BAD_CRC, titan.BAD_BIT_TIME):
            self._pd(ev, r)
        elif r.type in (titan.HARD_RESET, titan.CABLE_RESET):
            hard = r.type == titan.HARD_RESET
            ev.name = "Hard Reset" if hard else "Cable Reset"
            ev.level = ERROR if hard else WARNING
            if len(r.payload) >= 4:
                st = titan.decode_pd_status(r.payload)
                ev.nodes = [
                    Node(
                        "Receiver flags",
                        ", ".join(
                            n.replace("_", " ")
                            for n in ("preamble", "sop", "eop", "hard_reset", "cable_reset")
                            if getattr(st, n)
                        ),
                    )
                ]
            if hard:
                self.find(
                    ERROR, "hard-reset", "Hard Reset: a port gave up on the protocol and VBUS is power-cycled", ev
                )
                self._reset_link(forget_partner=False)
            else:
                self.find(WARNING, "cable-reset", "Cable Reset was signalled", ev)
        elif r.type == titan.TYPEC and len(r.payload) >= 2:
            self._typec(ev, r.payload)
        else:
            ev.name = ev.kind
            ev.summary = r.payload.hex(" ")

    # ---- Type-C and electrical ----------------------------------------------------------------

    def _typec(self, ev: Event, p: bytes):
        eid, ev.name, cc1, cc2 = titan.decode_typec(p)
        ev.summary = f"CC1 {cc1}, CC2 {cc2}"
        if eid == 0:
            vbus = self.vitals[-1].vbus_mv if self.vitals else 0
            # The same event also reports a power role swap, during which the partner stays.
            if self._swap_t is not None and ev.t - self._swap_t < 1:
                ev.name = "Source is changing sides (power role swap)"
            else:
                self._reset_link(forget_partner=True)
                self.attached = False
            ev.summary += f", VBUS {volts(vbus)}" if self.vitals else ""
        elif eid not in (8, 9):
            self.attached = True
        ev.nodes = [Node("Event", f"{eid} {ev.name}"), Node("CC1", cc1), Node("CC2", cc2)]
        self.cc = (cc1, cc2)
        # Under a PD 3.x contract the source uses Rp for collision avoidance, not to advertise current.
        if eid == 8 and "3.x" in self.revision.values():
            rp = next((c for c in (cc1, cc2) if c.startswith("Rp")), "")
            ev.summary += {
                "Rp 1.5A": " - SinkTxNG, the source is about to talk",
                "Rp 3.0A": " - SinkTxOk, the sink may talk",
            }.get(rp, "")

    def _vitals(self, t: float, v: titan.Vitals):
        if self.vit_t:
            dt = t - self.vit_t[-1]
            if dt > VITALS_GAP:
                self.find(
                    WARNING, "gap", f"No measurements for {dt:.1f} s; PD messages in that time may be missing", t=t
                )
            else:
                last = self.vitals[-1]
                self.energy_mws += last.vbus_mv * abs(last.vbus_ma) / 1000 * dt
        self.vit_t.append(t)
        self.vitals.append(v)
        c = self.contract
        if not c or c.ready is None or t - c.ready < 0.3:
            return
        lo = (c.mv * 0.95 if c.pdo.kind != "pps" else c.mv * 0.9) - 2 * titan.VBUS_LSB_MV
        hi = c.mv * 1.05 + 2 * titan.VBUS_LSB_MV
        self._vbus_bad = self._vbus_bad + 1 if not lo <= v.vbus_mv <= hi else 0
        if self._vbus_bad == 5:
            self.find(
                ERROR if v.vbus_mv > hi else WARNING,
                "vbus-range",
                f"VBUS is {volts(v.vbus_mv)} under a {c.text()} contract",
                t=t,
            )
        over = c.limit_ma and abs(v.vbus_ma) > c.limit_ma * 1.1 + 50
        self._ibus_bad = self._ibus_bad + 1 if over else 0
        if self._ibus_bad == 5:
            self.find(
                WARNING,
                "over-current",
                f"The sink draws {amps(abs(v.vbus_ma))} but negotiated at most {amps(c.limit_ma)}",
                t=t,
            )

    def vbus_at(self, t: float) -> titan.Vitals | None:
        i = bisect.bisect_right(self.vit_t, t)
        return self.vitals[i - 1] if i else None

    # ---- protocol ----------------------------------------------------------------------------

    def _timeouts(self, t: float):
        p = self._pending_ack
        if p and t - p.t - p.duration_us * 1e-6 > T_RECEIVE + 0.004:
            self._no_ack(p)
        if self._awaiting and t - self._awaiting[0].t > self._awaiting[1]:
            ev, limit, what = self._awaiting
            self._awaiting = None
            self.find(
                WARNING, "no-response", f"{ev.name} from the {ev.sender} got no {what} within {limit * 1000:.0f} ms", ev
            )
        if self._accepted and t - self._accepted.t > (T_PS_TRANSITION_EPR if self.epr else T_PS_TRANSITION):
            ev, self._accepted = self._accepted, None
            self.find(ERROR, "no-ps-rdy", "The source accepted a request but never sent PS_RDY", ev)
        if self._hpd_drop and t - self._hpd_drop.t > T_HPD_BACK:
            self._hpd_stays_low()
        for key, ev in list(self._vdm_wait.items()):
            if t - ev.t > T_VDM_RESPONSE + 0.05:
                del self._vdm_wait[key]
                who = "The cable did not answer" if key != "SOP" else "The partner did not answer"
                if ev.acked:
                    self.find(WARNING, "vdm-timeout", f"{who} {ev.summary}", ev)

    def _hpd_stays_low(self):
        ev, self._hpd_drop = self._hpd_drop, None
        self.find(WARNING, "hpd-lost", "HPD went low and stayed low: the display side dropped its connection", ev)

    def _no_ack(self, p: Event):
        self._pending_ack = None
        p.acked = False
        if p.sop == "SOP":
            p.level = p.level or WARNING
            self.find(WARNING, "no-goodcrc", f"{p.name} from the {p.sender} was not acknowledged with GoodCRC", p)
        elif p.sop in ("SOP'", "SOP''") and p.sender == "Port":
            if "SOP'" not in self.identity:
                self.find(
                    INFO,
                    "no-emarker",
                    "The cable never answers on SOP', so it has no e-marker "
                    "(fine up to 3 A and 20 V) or VCONN is missing",
                    p,
                )

    def _pd(self, ev: Event, r: titan.Record):
        p = r.payload
        if len(p) < 4:
            ev.name, ev.level = "Malformed record", ERROR
            return
        st = titan.decode_pd_status(p)
        ev.sop = st.sop_name
        ev.duration_us = r.duration_us
        m = parse_message(ev.sop, p[4:], st.bits) if st.bits else parse_message(ev.sop, p[4:])
        if r.type != titan.PD or m is None or not (st.crc_ok and m.crc_ok):
            ev.level = ERROR
            ev.name = {titan.BAD_CRC: "Bad CRC", titan.BAD_BIT_TIME: "Invalid bit timing"}.get(r.type, "Damaged packet")
            if m and m.name:
                ev.summary = f"possibly {m.name} from the {m.sender}"
            ev.nodes = [
                Node("Bits received", str(st.bits)),
                Node("SOP decoded", str(st.sop)),
                Node("End of packet seen", str(st.eop)),
                Node("Data", p[4:].hex(" ")),
            ]
            self.find(
                WARNING,
                ev.kind if r.type != titan.PD else "damaged",
                f"{ev.name} on {ev.sop}: noise, a marginal cable or a collision",
                ev,
            )
            return
        ev.message, ev.name, ev.sender, ev.msg_id = m, m.name, m.sender, m.msg_id
        self.pd_counts[m.name] += 1
        if m.is_goodcrc:
            ev.nodes = describe(m)[1]
            q = self._pending_ack
            if q and q.sop == ev.sop and q.msg_id == m.msg_id:
                q.acked = True
                self._pending_ack = None
                late = (ev.t - q.t) - q.duration_us * 1e-6
                if late > T_RECEIVE:
                    self.find(
                        WARNING, "late-goodcrc", f"GoodCRC came {late * 1000:.1f} ms after {q.name} (limit 1.1 ms)", ev
                    )
            return
        if self._pending_ack:
            self._no_ack(self._pending_ack)
        self._pending_ack = ev
        key = (ev.sop, m.sender)
        prev = self._last_id.get(key)
        self._last_id[key] = (m.msg_id, m.header, ev)
        if (
            prev
            and prev[0] == m.msg_id
            and prev[1] == m.header
            and m.name != "Soft_Reset"
            and prev[2].acked is False
            and ev.t - prev[2].t < 0.02
        ):
            ev.retry = True
        payload = None
        if m.extended and not m.chunk_request:
            payload = (
                m.data[2 : 2 + m.data_size]
                if not m.chunked
                else self._reasm.add((*key, m.mtype), m.chunk, m.data_size, m.data[2:])
            )
        ev.summary, ev.nodes = describe(m, self.source_caps, payload)
        if m.crc_ok and not ev.retry:
            self._track(ev, m, payload)

    def _expect(self, ev: Event, what: str, limit: float = T_SENDER_RESPONSE):
        self._awaiting = (ev, limit, what)

    def _track(self, ev: Event, m: Message, payload: bytes | None):
        if m.sop != "SOP":
            if m.name == "Vendor_Defined":
                self._vdm(ev, m)
            return
        self.attached = True
        self.data_role[m.sender] = "DFP" if m.dfp else "UFP"
        self.revision[m.sender] = {1: "2.0", 2: "3.x"}.get(m.revision, "1.0")
        asked = None
        if self._awaiting and self._awaiting[0].sender != m.sender:
            asked, self._awaiting = self._awaiting[0].name, None
        n = m.name
        if n in ("Source_Capabilities", "EPR_Source_Capabilities"):
            objs = m.objects if payload is None else epr_objects(payload)
            if not objs:
                return
            if m.source:
                self._check_source_caps(ev, objs)
                self.source_caps = objs
                self._expect(ev, "Request")
            else:
                self.port_caps["Sink's source capabilities"] = objs
        elif n in ("Sink_Capabilities", "EPR_Sink_Capabilities"):
            objs = m.objects if payload is None else epr_objects(payload)
            if not m.source:
                self.sink_caps = objs
            else:
                self.port_caps["Source's sink capabilities"] = objs
        elif n in ("Request", "EPR_Request") and m.objects:
            caps = self.source_caps
            pos = m.objects[0] >> 28
            if n == "EPR_Request" and len(m.objects) > 1 and pos:
                caps = [0] * (pos - 1) + [m.objects[1]]
            rdo = parse_rdo(m.objects[0], caps)
            self._request = (rdo, ev)
            self._check_request(ev, rdo)
            self._expect(ev, "answer")
        elif n == "Accept":
            if asked in ("PR_Swap", "FR_Swap"):
                # VBUS goes away and the other side becomes the source, so nothing agreed so far holds.
                self._swap_t = ev.t
                self.contract = self._request = None
                self.source_caps, self.sink_caps = [], []
            elif self._request and m.source:
                self._accepted = ev
        elif n in ("Reject", "Wait"):
            if self._request and m.source:
                self.find(
                    WARNING,
                    "request-" + n.lower(),
                    f"The source answered {n} to the request for {self._request[0].text()}",
                    ev,
                )
                self._request = None
            else:
                prev = next(
                    (
                        e
                        for e in reversed(self.events[:-1])
                        if e.message and not e.message.is_goodcrc and e.sender != ev.sender
                    ),
                    None,
                )
                self.find(
                    INFO, "rejected", f"The {m.sender.lower()} answered {n} to {prev.name if prev else 'a message'}", ev
                )
        elif n == "Not_Supported":
            prev = next(
                (
                    e
                    for e in reversed(self.events[:-1])
                    if e.message and not e.message.is_goodcrc and e.sender != ev.sender
                ),
                None,
            )
            what = "a message"
            if prev:
                what = prev.name
                if what == "Vendor_Defined":
                    what = prev.summary
                    self._vdm_wait.pop(m.sop, None)  # a PD 3.x port may answer a VDM this way
            self.find(INFO, "not-supported", f"The {m.sender.lower()} does not support {what}", ev)
        elif n == "PS_RDY":
            if self._accepted and m.source and self._request and self._request[0].pdo:
                rdo = self._request[0]
                self.contract = Contract(rdo.pdo, rdo, self._request[1].t, ev.t)
                self._vbus_bad = self._ibus_bad = 0
                self._swap_t = None
                self._check_cable(ev)
            self._accepted = self._request = None
        elif n == "Soft_Reset":
            ev.level = WARNING
            self._request = self._accepted = None
            self._last_id.clear()
            self._reasm.reset()
            self.find(
                WARNING,
                "soft-reset",
                f"Soft_Reset from the {m.sender.lower()}: the ports lost protocol synchronisation",
                ev,
            )
        elif n == "EPR_Mode" and m.objects:
            act = m.objects[0] >> 24
            if act == 3:
                self.epr = True
            elif act in (4, 5):
                self.epr = False
            if act == 4:
                self.find(WARNING, "epr-failed", f"EPR entry failed: {ev.summary}", ev)
        elif n == "Enter_USB":
            self.usb_mode = ev.summary
        elif n == "Alert":
            self.find(WARNING, "alert", f"Alert from the {m.sender.lower()}: {ev.summary}", ev)
        elif n == "Vendor_Defined":
            self._vdm(ev, m)
        if n in ("DR_Swap", "PR_Swap", "VCONN_Swap", "FR_Swap", "Get_Source_Cap", "Get_Sink_Cap", "Soft_Reset"):
            self._expect(ev, "answer")

    def _check_source_caps(self, ev: Event, objs: list[int]):
        first = parse_pdo(objs[0])
        if first.kind != "fixed" or first.max_mv != 5000:
            self.find(ERROR, "caps-vsafe5v", "The first source capability is not a fixed 5 V supply", ev)
        fixed = [p.max_mv for p in map(parse_pdo, objs[:7]) if p.kind == "fixed" and p.max_mv]
        if fixed != sorted(set(fixed)):
            self.find(ERROR, "caps-order", "Fixed source capabilities are not in ascending voltage order", ev)

    def _check_request(self, ev: Event, r: Rdo):
        if self.source_caps and (r.position == 0 or r.position > len(self.source_caps)) and r.pdo is None:
            self.find(ERROR, "request-invalid", f"The sink requested object {r.position}, which was not offered", ev)
        if r.mismatch:
            self.find(WARNING, "mismatch", f"Capability mismatch: the sink wants more than any offer ({r.text()})", ev)
        if r.pdo is None:
            return
        limit = r.pdo.max_ma
        if r.pdo.kind == "spr_avs" and r.mv > 15000:
            limit = r.pdo.ma_20v
        if limit and r.ma > limit:
            self.find(ERROR, "request-current", f"The sink requested {amps(r.ma)} from a {r.pdo.text()} supply", ev)
        if r.pdo.kind in ("pps", "spr_avs", "epr_avs") and not r.pdo.min_mv <= r.mv <= r.pdo.max_mv:
            self.find(ERROR, "request-voltage", f"The sink requested {volts(r.mv)} from a {r.pdo.text()} supply", ev)

    def _check_cable(self, ev: Event):
        c, cable = self.contract, self.identity.get("SOP'")
        if not c:
            return
        if c.limit_ma > 3000 and not (cable and cable.get("max_ma", 0) >= 5000):
            why = "the cable's e-marker allows only 3 A" if cable else "no 5 A cable e-marker was seen in this capture"
            self.find(
                ERROR if cable else INFO, "cable-current", f"The contract allows {amps(c.limit_ma)} but {why}", ev
            )
        if cable and c.mv > cable.get("max_v", 20) * 1000:
            self.find(
                ERROR, "cable-voltage", f"The {volts(c.mv)} contract exceeds the cable's {cable['max_v']} V rating", ev
            )

    def _vdm(self, ev: Event, m: Message):
        if not m.objects:
            return
        hdr, vdos = m.objects[0], m.objects[1:]
        if not hdr >> 15 & 1:
            return
        svid, ctype, cmd = hdr >> 16, hdr >> 6 & 3, hdr & 0x1F
        if ctype == 0:
            if cmd != 6:
                self._vdm_wait[m.sop] = ev
            if svid == vdm.SVID_DP and cmd == 6 and vdos:
                self._dp_status(ev, vdos[0])
            elif svid == vdm.SVID_DP and cmd == 0x11 and vdos:
                self.dp["requested"] = vdos[0]
            return
        self._vdm_wait.pop(m.sop, None)
        who = m.sop if m.sop != "SOP" else f"SOP {'DFP' if m.dfp else 'UFP'}"
        if ctype == 2:
            self.find(
                INFO,
                "vdm-nak",
                f"{'The cable' if m.sop != 'SOP' else 'The partner'} answered NAK to "
                f"{vdm.command_name(svid, cmd)}" + (f" for {vdm.svid_name(svid)}" if svid != vdm.SVID_PD else ""),
                ev,
            )
        if ctype != 1:
            return
        if cmd == 1 and vdos:
            self.identity[who] = vdm.parse_identity(vdos, m.sop != "SOP")
        elif cmd == 2:
            known = self.svids.setdefault(who, [])
            known += [s for s in vdm.parse_svids(vdos) if s not in known]
        elif cmd == 3:
            self.modes.setdefault(who, {})[svid] = vdos
        elif cmd == 4 and m.sop == "SOP":
            self.active_modes.add(svid)
        elif cmd == 5 and m.sop == "SOP":
            self.active_modes.discard(svid)
            if svid == vdm.SVID_DP:
                self.dp = {}
        elif svid == vdm.SVID_DP and cmd == 0x10 and vdos:
            self._dp_status(ev, vdos[0])
        elif svid == vdm.SVID_DP and cmd == 0x11:
            if "requested" in self.dp:
                self._dp_since = ev.t
                self.dp["config"] = self.dp["requested"]
                self.active_modes.add(vdm.SVID_DP)

    def _dp_status(self, ev: Event, vdo: int):
        """A status from the display side; it is only ever sent while DP mode is entered."""
        self.active_modes.add(vdm.SVID_DP)
        was, now = self.dp.get("status"), bool(vdo & 0x80)
        if was is not None and was & 0x80 and not now:
            self._hpd_drop = ev
        elif now and self._hpd_drop:
            drop, self._hpd_drop = self._hpd_drop, None
            if self._dp_since and drop.t - self._dp_since < T_DP_START:
                self.find(INFO, "hpd-restart", "HPD went low and came back while DisplayPort was starting", drop)
            else:
                self.find(WARNING, "hpd-lost", "HPD went low and came back: the display side reconnected", drop)
        self.dp["status"] = vdo
        self.dp["irqs"] = self.dp.get("irqs", 0) + (vdo >> 8 & 1)

    # ---- output ------------------------------------------------------------------------------

    def finish(self) -> list[Finding]:
        """Checks that only make sense once the capture is complete."""
        if self._pending_ack:
            self._no_ack(self._pending_ack)
        if self._hpd_drop:
            self._hpd_stays_low()
        pd = sum(v for k, v in self.pd_counts.items() if k != "GoodCRC")
        if self.vitals:
            v = self.vitals[-1]
            if v.vbus_mv >= VBUS_PRESENT and not self.source_caps and not self.contract and self.attached is not False:
                if v.vbus_mv > 5800 or pd:
                    text = (
                        f"VBUS is at {volts(v.vbus_mv)} under a contract negotiated before this capture began. "
                        "Replug the connector while capturing to see the negotiation, the cable and the alternate modes"
                    )
                else:
                    text = (
                        "VBUS is on but there was no PD traffic: either no PD on this connection, or it was "
                        "negotiated before this capture began"
                    )
                self.find(INFO, "late-start", text, t=0)
            elif v.vbus_mv < VBUS_GONE and not pd and not self.attached:
                self.find(
                    INFO, "nothing-attached", "No VBUS and no PD traffic: nothing is attached through the analyzer", t=0
                )
        n = self.pd_counts
        if n["Source_Capabilities"] >= 3 and not n["Request"]:
            self.find(
                ERROR,
                "no-request",
                f"{n['Source_Capabilities']} Source_Capabilities and no Request: the sink "
                "does not talk PD, or cannot hear the source",
            )
        return self.ranked()

    def ranked(self) -> list[Finding]:
        order = {ERROR: 0, WARNING: 1, INFO: 2}
        return sorted(self.findings, key=lambda f: (order[f.level], f.t))

    def flow(self) -> str:
        """Which way VBUS current runs through the analyzer, by the sign of the measurement."""
        v = self.vitals[-1] if self.vitals else None
        if not v or abs(v.vbus_ma) < 20:
            return ""
        return "forward" if v.vbus_ma > 0 else "reverse"

    def dp_state(self) -> dict | None:
        """DisplayPort Alt Mode as negotiated on the wire."""
        if not self.dp and vdm.SVID_DP not in self.active_modes:
            return None
        out: dict = {"active": vdm.SVID_DP in self.active_modes}
        cfg = self.dp.get("config")
        if cfg is not None and cfg & 3:
            pin = vdm.dp_config_pin(cfg)
            out.update(pin=pin, lanes=vdm.PIN_LANES.get(pin, 0), use=vdm.PIN_USE.get(pin, ""))
        if "status" in self.dp:
            s = self.dp["status"]
            out.update(hpd=bool(s & 0x80), irqs=self.dp["irqs"], multi_function=bool(s & 0x10))
        return out

    def state(self) -> dict:
        v = self.vitals[-1] if self.vitals else None
        c = self.contract
        return {
            "t": round(self.end, 3),
            "attached": self.attached,
            "cc": self.cc,
            "vbus_mv": v.vbus_mv if v else None,
            "vbus_ma": v.vbus_ma if v else None,
            "cc1_mv": v.cc1_mv if v else None,
            "cc2_mv": v.cc2_mv if v else None,
            "cc2_plug_mv": v.cc2_plug_mv if v else None,
            "power_mw": round(v.vbus_mv * abs(v.vbus_ma) / 1000) if v else None,
            "energy_mwh": round(self.energy_mws / 3600, 3),
            "flow": self.flow(),
            "contract": {
                "text": c.text(),
                "mv": c.mv,
                "ma": c.rdo.ma,
                "limit_ma": c.limit_ma,
                "kind": c.pdo.kind,
                "t": c.t,
            }
            if c
            else None,
            "epr": self.epr,
            "usb_mode": self.usb_mode,
            "source_caps": [parse_pdo(o).text() for o in self.source_caps if o],
            "sink_caps": [parse_pdo(o).text() for o in self.sink_caps if o],
            "data_role": self.data_role,
            "revision": self.revision,
            "identity": self.identity,
            "svids": {k: [vdm.svid_name(s) for s in v] for k, v in self.svids.items()},
            "modes": {
                k: {vdm.svid_name(s): [f"{x:08X}" for x in v] for s, v in d.items()} for k, d in self.modes.items()
            },
            "active_modes": [vdm.svid_name(s) for s in sorted(self.active_modes)],
            "dp": self.dp_state(),
            "counts": dict(self.counts),
            "pd_counts": dict(self.pd_counts),
        }
