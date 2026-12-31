"""Decoded values as a small tree: every node is (name, value, bits, children)."""

from __future__ import annotations

from typing import NamedTuple


class Node(NamedTuple):
    name: str
    value: str = ""
    bits: str = ""
    children: tuple = ()

    def as_json(self) -> dict:
        d: dict = {"name": self.name, "value": self.value}
        if self.bits:
            d["bits"] = self.bits
        if self.children:
            d["children"] = [c.as_json() for c in self.children]
        return d

    def lines(self, depth: int = 0) -> list[str]:
        bits = f"  [{self.bits}]" if self.bits else ""
        sep = ": " if self.value else ""
        out = ["  " * depth + self.name + sep + self.value + bits]
        for c in self.children:
            out += c.lines(depth + 1)
        return out


class Word:
    """A 32-bit object being taken apart bit field by bit field."""

    def __init__(self, value: int):
        self.v = value
        self.nodes: list[Node] = []

    def get(self, hi: int, lo: int | None = None) -> int:
        lo = hi if lo is None else lo
        return self.v >> lo & (1 << hi - lo + 1) - 1

    def add(self, name: str, hi: int, lo: int | None = None, fmt=None) -> int:
        """Decode a field. fmt is a list or dict of names, a callable, or None for a number."""
        x = self.get(hi, lo)
        if fmt is None:
            text = str(x)
        elif callable(fmt):
            text = fmt(x)
        else:
            table = dict(enumerate(fmt)) if isinstance(fmt, (list, tuple)) else fmt
            text = table.get(x, f"reserved ({x})")
        self.nodes.append(Node(name, text, str(hi) if lo in (None, hi) else f"{hi}:{lo}"))
        return x

    def flag(self, name: str, bit: int, yes: str = "yes", no: str = "no") -> bool:
        x = bool(self.get(bit))
        self.nodes.append(Node(name, yes if x else no, str(bit)))
        return x

    def node(self, name: str, value: str = "") -> Node:
        return Node(name, f"{value} (0x{self.v:08X})" if value else f"0x{self.v:08X}", "", tuple(self.nodes))


def volts(mv: float) -> str:
    return f"{mv / 1000:.2f}".rstrip("0").rstrip(".") + " V"


def amps(ma: float) -> str:
    return f"{ma / 1000:.2f}".rstrip("0").rstrip(".") + " A"


def watts(mw: float) -> str:
    return f"{mw / 1000:.1f}".rstrip("0").rstrip(".") + " W"
