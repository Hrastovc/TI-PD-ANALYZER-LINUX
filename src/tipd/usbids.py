"""Vendor and product names from the system's usb.ids, with a few built in for bare targets."""

from __future__ import annotations

import functools
from pathlib import Path

PATHS = ("/usr/share/hwdata/usb.ids", "/usr/share/misc/usb.ids", "/var/lib/usbutils/usb.ids")
BUILTIN = {
    0x03F0: "HP, Inc",
    0x0451: "Texas Instruments",
    0x05AC: "Apple",
    0x17EF: "Lenovo",
    0x18D1: "Google",
    0x04E8: "Samsung",
    0x413C: "Dell",
    0x8087: "Intel",
    0x2109: "VIA Labs",
    0x0BDA: "Realtek",
    0x291A: "Anker",
    0x04B4: "Cypress/Infineon",
    0x05E3: "Genesys Logic",
    0x057E: "Nintendo",
    0x28DE: "Valve",
    0x2207: "Rockchip",
    0x1D6B: "Linux Foundation",
}


@functools.lru_cache(maxsize=1)
def _table() -> dict[int, tuple[str, dict[int, str]]]:
    out: dict[int, tuple[str, dict[int, str]]] = {}
    for path in PATHS:
        try:
            text = Path(path).read_text("utf-8", "replace")
        except OSError:
            continue
        products: dict[int, str] | None = None
        for line in text.splitlines():
            if not line or line[0] == "#":
                continue
            try:
                if line[0] != "\t":
                    vid, _, name = line.partition("  ")
                    if len(vid) != 4:  # past the vendor list: class and HID sections follow
                        products = None
                        continue
                    products = {}
                    out[int(vid, 16)] = (name.strip(), products)
                elif products is not None and line[1] != "\t":
                    pid, _, name = line[1:].partition("  ")
                    products[int(pid, 16)] = name.strip()
            except ValueError:
                products = None
        break
    return out


def vendor(vid: int) -> str:
    entry = _table().get(vid)
    return entry[0] if entry else BUILTIN.get(vid, "")


def product(vid: int, pid: int) -> str:
    entry = _table().get(vid)
    return entry[1].get(pid, "") if entry else ""
