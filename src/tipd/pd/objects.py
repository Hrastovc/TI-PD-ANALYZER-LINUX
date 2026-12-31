"""Power data objects (PDO) and request data objects (RDO)."""

from __future__ import annotations

from dataclasses import dataclass

from .tree import Node, Word, amps, volts, watts

PEAK = ["100% (no overload)", "overload class 1", "overload class 2", "overload class 3"]
FRS = ["not supported", "default USB power", "1.5 A at 5 V", "3 A at 5 V"]


@dataclass(slots=True)
class Pdo:
    raw: int
    kind: str  # fixed, battery, variable, pps, spr_avs, epr_avs, empty, reserved
    min_mv: int = 0
    max_mv: int = 0
    max_ma: int = 0  # for spr_avs: the 15 V limit
    max_mw: int = 0  # battery and epr_avs
    ma_20v: int = 0  # spr_avs only

    def text(self) -> str:
        if self.kind == "fixed":
            return f"{volts(self.max_mv)} {amps(self.max_ma)}"
        rng = f"{volts(self.min_mv)[:-2]}-{volts(self.max_mv)}"
        if self.kind == "variable":
            return f"{rng} {amps(self.max_ma)} variable"
        if self.kind == "battery":
            return f"{rng} {watts(self.max_mw)} battery"
        if self.kind == "pps":
            return f"{rng} {amps(self.max_ma)} PPS"
        if self.kind == "epr_avs":
            return f"{rng} {watts(self.max_mw)} AVS"
        if self.kind == "spr_avs":
            hi = f", {amps(self.ma_20v)} to 20 V" if self.ma_20v else ""
            return f"9-15 V {amps(self.max_ma)}{hi} AVS"
        return self.kind

    def power_mw(self) -> int:
        if self.kind in ("battery", "epr_avs"):
            return self.max_mw
        if self.kind == "spr_avs":
            return max(15 * self.max_ma, 20 * self.ma_20v)
        return self.max_mv * self.max_ma // 1000


def parse_pdo(v: int) -> Pdo:
    w = Word(v)
    if v == 0:
        return Pdo(v, "empty")
    top = w.get(31, 30)
    if top == 0:
        mv = w.get(19, 10) * 50
        return Pdo(v, "fixed", mv, mv, w.get(9, 0) * 10)
    if top == 1:
        return Pdo(v, "battery", w.get(19, 10) * 50, w.get(29, 20) * 50, max_mw=w.get(9, 0) * 250)
    if top == 2:
        return Pdo(v, "variable", w.get(19, 10) * 50, w.get(29, 20) * 50, w.get(9, 0) * 10)
    sub = w.get(29, 28)
    if sub == 0:
        return Pdo(v, "pps", w.get(15, 8) * 100, w.get(24, 17) * 100, w.get(6, 0) * 50)
    if sub == 1:
        return Pdo(v, "epr_avs", w.get(15, 8) * 100, w.get(25, 17) * 100, max_mw=w.get(7, 0) * 1000)
    if sub == 2:
        ma20 = w.get(9, 0) * 10
        return Pdo(v, "spr_avs", 9000, 20000 if ma20 else 15000, w.get(19, 10) * 10, ma_20v=ma20)
    return Pdo(v, "reserved")


def describe_pdo(v: int, position: int, source: bool) -> Node:
    p, w = parse_pdo(v), Word(v)
    if p.kind == "fixed":
        w.add("Type", 31, 30, ["fixed supply"])
        # Only the first (vSafe5V) object carries the capability flags.
        if position == 1:
            w.flag("Dual-role power", 29)
            w.flag("USB suspend supported" if source else "Higher capability", 28)
            w.flag("Unconstrained power", 27)
            w.flag("USB communications capable", 26)
            w.flag("Dual-role data", 25)
            if source:
                w.flag("Unchunked extended messages", 24)
                w.flag("EPR capable", 23)
            else:
                w.add("Fast role swap current", 24, 23, FRS)
        if source:
            w.add("Peak current", 21, 20, PEAK)
        w.add("Voltage", 19, 10, lambda x: volts(x * 50))
        w.add("Maximum current" if source else "Operational current", 9, 0, lambda x: amps(x * 10))
    elif p.kind == "battery":
        w.add("Type", 31, 30, {1: "battery supply"})
        w.add("Maximum voltage", 29, 20, lambda x: volts(x * 50))
        w.add("Minimum voltage", 19, 10, lambda x: volts(x * 50))
        w.add("Maximum power" if source else "Operational power", 9, 0, lambda x: watts(x * 250))
    elif p.kind == "variable":
        w.add("Type", 31, 30, {2: "variable supply"})
        w.add("Maximum voltage", 29, 20, lambda x: volts(x * 50))
        w.add("Minimum voltage", 19, 10, lambda x: volts(x * 50))
        w.add("Maximum current" if source else "Operational current", 9, 0, lambda x: amps(x * 10))
    elif p.kind == "pps":
        w.add("Type", 31, 28, {12: "SPR programmable power supply"})
        if source:
            w.flag("Power limited", 27)
        w.add("Maximum voltage", 24, 17, lambda x: volts(x * 100))
        w.add("Minimum voltage", 15, 8, lambda x: volts(x * 100))
        w.add("Maximum current", 6, 0, lambda x: amps(x * 50))
    elif p.kind == "epr_avs":
        w.add("Type", 31, 28, {13: "EPR adjustable voltage supply"})
        if source:
            w.add("Peak current", 27, 26, PEAK)
        w.add("Maximum voltage", 25, 17, lambda x: volts(x * 100))
        w.add("Minimum voltage", 15, 8, lambda x: volts(x * 100))
        w.add("PD power", 7, 0, lambda x: f"{x} W")
    elif p.kind == "spr_avs":
        w.add("Type", 31, 28, {14: "SPR adjustable voltage supply"})
        if source:
            w.add("Peak current", 27, 26, PEAK)
        w.add("Maximum current 9-15 V", 19, 10, lambda x: amps(x * 10))
        w.add("Maximum current 15-20 V", 9, 0, lambda x: amps(x * 10) if x else "not offered")
    return w.node(f"PDO {position}", p.text())


@dataclass(slots=True)
class Rdo:
    """What a sink asks for, resolved against the capabilities it refers to when known."""

    raw: int
    position: int
    mismatch: bool
    epr: bool
    pdo: Pdo | None
    mv: int = 0  # 0: unknown, the PDO was not captured
    ma: int = 0
    max_ma: int = 0
    mw: int = 0  # battery supplies are requested in watts

    def text(self) -> str:
        if self.pdo is None:
            return f"PDO {self.position} (capabilities not captured)"
        amount = watts(self.mw) if self.mw else amps(self.ma)
        extra = f" {self.pdo.kind.split('_')[-1].upper()}" if "avs" in self.pdo.kind or self.pdo.kind == "pps" else ""
        return f"PDO {self.position}: {volts(self.mv)} {amount}{extra}" + (" MISMATCH" if self.mismatch else "")


def parse_rdo(v: int, caps: list[int] | None) -> Rdo:
    w = Word(v)
    pos = w.get(31, 28)
    pdo = None
    if caps and 1 <= pos <= len(caps):
        pdo = parse_pdo(caps[pos - 1])
        if pdo.kind in ("empty", "reserved"):
            pdo = None
    r = Rdo(v, pos, bool(w.get(26)), bool(w.get(22)), pdo)
    if pdo is None:
        return r
    if pdo.kind in ("fixed", "variable"):
        r.mv, r.ma, r.max_ma = pdo.max_mv, w.get(19, 10) * 10, w.get(9, 0) * 10
    elif pdo.kind == "battery":
        r.mv, r.mw = pdo.max_mv, w.get(19, 10) * 250
    elif pdo.kind == "pps":
        r.mv, r.ma = w.get(20, 9) * 20, w.get(6, 0) * 50
        r.max_ma = r.ma
    else:
        r.mv, r.ma = w.get(20, 9) * 25, w.get(6, 0) * 50
        r.max_ma = r.ma
    return r


def describe_rdo(v: int, caps: list[int] | None) -> Node:
    r, w = parse_rdo(v, caps), Word(v)
    w.add("Object position", 31, 28)
    kind = r.pdo.kind if r.pdo else None
    if kind in (None, "fixed", "variable", "battery"):
        w.flag("GiveBack", 27)
    w.flag("Capability mismatch", 26, "yes - the sink wants more than was offered")
    w.flag("USB communications capable", 25)
    w.flag("No USB suspend", 24)
    w.flag("Unchunked extended messages", 23)
    w.flag("EPR capable", 22)
    if kind in ("fixed", "variable"):
        w.add("Operating current", 19, 10, lambda x: amps(x * 10))
        w.add("Maximum operating current", 9, 0, lambda x: amps(x * 10))
    elif kind == "battery":
        w.add("Operating power", 19, 10, lambda x: watts(x * 250))
        w.add("Maximum operating power", 9, 0, lambda x: watts(x * 250))
    elif kind == "pps":
        w.add("Output voltage", 20, 9, lambda x: volts(x * 20))
        w.add("Operating current", 6, 0, lambda x: amps(x * 50))
    elif kind in ("spr_avs", "epr_avs"):
        w.add("Output voltage", 20, 9, lambda x: volts(x * 25))
        w.add("Operating current", 6, 0, lambda x: amps(x * 50))
    else:
        w.add("Request details (need the source capabilities)", 21, 0, lambda x: f"0x{x:06X}")
    return w.node("Request", r.text())
