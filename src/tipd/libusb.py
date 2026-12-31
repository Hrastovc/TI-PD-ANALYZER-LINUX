"""Minimal ctypes binding for libusb-1.0: just enough for EP0 vendor transfers.

Keeping this in-tree means the tool needs nothing but Python and the libusb-1.0
shared library, so it can be copied to an embedded target and run there.
"""

from __future__ import annotations

import ctypes as C
import ctypes.util
from dataclasses import dataclass

ERR_IO, ERR_ACCESS, ERR_NO_DEVICE, ERR_NOT_FOUND, ERR_BUSY = -1, -3, -4, -5, -6
ERR_TIMEOUT, ERR_OVERFLOW, ERR_PIPE = -7, -8, -9


class UsbError(Exception):
    def __init__(self, code: int, what: str, hint: str = ""):
        self.code, self.what, self.hint = code, what, hint
        super().__init__(f"{what}: {strerror(code)}" + (f"\n  {hint}" if hint else ""))


class _DeviceDescriptor(C.Structure):
    _fields_ = [
        ("bLength", C.c_uint8),
        ("bDescriptorType", C.c_uint8),
        ("bcdUSB", C.c_uint16),
        ("bDeviceClass", C.c_uint8),
        ("bDeviceSubClass", C.c_uint8),
        ("bDeviceProtocol", C.c_uint8),
        ("bMaxPacketSize0", C.c_uint8),
        ("idVendor", C.c_uint16),
        ("idProduct", C.c_uint16),
        ("bcdDevice", C.c_uint16),
        ("iManufacturer", C.c_uint8),
        ("iProduct", C.c_uint8),
        ("iSerialNumber", C.c_uint8),
        ("bNumConfigurations", C.c_uint8),
    ]


_lib = None


def lib():
    global _lib
    if _lib is not None:
        return _lib
    for name in ("libusb-1.0.so.0", ctypes.util.find_library("usb-1.0")):
        if not name:
            continue
        try:
            _lib = C.CDLL(name)
            break
        except OSError:
            continue
    if _lib is None:
        raise UsbError(-99, "libusb-1.0 not found", "install it with: sudo apt install libusb-1.0-0")
    vp, i = C.c_void_p, C.c_int
    protos = {
        "libusb_init": (i, [C.POINTER(vp)]),
        "libusb_exit": (None, [vp]),
        "libusb_get_device_list": (C.c_ssize_t, [vp, C.POINTER(C.POINTER(vp))]),
        "libusb_free_device_list": (None, [C.POINTER(vp), i]),
        "libusb_get_device_descriptor": (i, [vp, C.POINTER(_DeviceDescriptor)]),
        "libusb_get_bus_number": (C.c_uint8, [vp]),
        "libusb_get_device_address": (C.c_uint8, [vp]),
        "libusb_open": (i, [vp, C.POINTER(vp)]),
        "libusb_close": (None, [vp]),
        "libusb_claim_interface": (i, [vp, i]),
        "libusb_release_interface": (i, [vp, i]),
        "libusb_get_string_descriptor_ascii": (i, [vp, C.c_uint8, C.c_char_p, i]),
        "libusb_control_transfer": (
            i,
            [vp, C.c_uint8, C.c_uint8, C.c_uint16, C.c_uint16, C.c_void_p, C.c_uint16, C.c_uint],
        ),
        "libusb_strerror": (C.c_char_p, [i]),
    }
    for fn, (res, args) in protos.items():
        f = getattr(_lib, fn)
        f.restype, f.argtypes = res, args
    return _lib


def strerror(code: int) -> str:
    if code == -99:
        return "library missing"
    try:
        return lib().libusb_strerror(code).decode()
    except Exception:
        return f"libusb error {code}"


@dataclass
class DeviceInfo:
    bus: int
    address: int
    vid: int
    pid: int
    bcd: int
    serial: str = ""
    product: str = ""
    error: str = ""

    @property
    def node(self) -> str:
        return f"/dev/bus/usb/{self.bus:03d}/{self.address:03d}"


class Context:
    """Owns a libusb context; close() only after every handle opened from it is closed."""

    def __init__(self):
        self._ctx = C.c_void_p()
        rc = lib().libusb_init(C.byref(self._ctx))
        if rc < 0:
            raise UsbError(rc, "libusb_init")

    def close(self):
        if self._ctx:
            lib().libusb_exit(self._ctx)
            self._ctx = C.c_void_p()

    def _walk(self, vid: int, pid: int):
        """Yield (device pointer, descriptor); the pointer is only valid during iteration."""
        lst = C.POINTER(C.c_void_p)()
        n = lib().libusb_get_device_list(self._ctx, C.byref(lst))
        if n < 0:
            raise UsbError(int(n), "listing USB devices")
        try:
            for k in range(n):
                dd = _DeviceDescriptor()
                if lib().libusb_get_device_descriptor(lst[k], C.byref(dd)) == 0 and (dd.idVendor, dd.idProduct) == (
                    vid,
                    pid,
                ):
                    yield lst[k], dd
        finally:
            lib().libusb_free_device_list(lst, 1)

    def find(self, vid: int, pid: int) -> list[DeviceInfo]:
        out = []
        for dev, dd in self._walk(vid, pid):
            info = DeviceInfo(
                lib().libusb_get_bus_number(dev),
                lib().libusb_get_device_address(dev),
                dd.idVendor,
                dd.idProduct,
                dd.bcdDevice,
            )
            h = C.c_void_p()
            rc = lib().libusb_open(dev, C.byref(h))
            if rc == 0:
                info.serial = _string(h, dd.iSerialNumber)
                info.product = _string(h, dd.iProduct)
                lib().libusb_close(h)
            else:
                info.error = strerror(rc)
            out.append(info)
        return out

    def open(self, vid: int, pid: int, serial: str | None = None) -> Handle:
        seen = 0
        for dev, dd in self._walk(vid, pid):
            seen += 1
            h = C.c_void_p()
            rc = lib().libusb_open(dev, C.byref(h))
            if rc < 0:
                if serial:
                    continue
                hint = (
                    "no permission on the USB device node; run `tipd doctor` for the udev rule"
                    if rc == ERR_ACCESS
                    else ""
                )
                raise UsbError(rc, "opening the analyzer", hint)
            sn = _string(h, dd.iSerialNumber)
            if serial and not sn.lower().startswith(serial.lower()):
                lib().libusb_close(h)
                continue
            rc = lib().libusb_claim_interface(h, 0)
            if rc < 0:
                lib().libusb_close(h)
                hint = "another program (a second tipd, or the web GUI) is using the analyzer" if rc == ERR_BUSY else ""
                raise UsbError(rc, "claiming the analyzer", hint)
            info = DeviceInfo(
                lib().libusb_get_bus_number(dev),
                lib().libusb_get_device_address(dev),
                dd.idVendor,
                dd.idProduct,
                dd.bcdDevice,
                sn,
                _string(h, dd.iProduct),
            )
            return Handle(h, info)
        if seen and serial:
            raise UsbError(ERR_NOT_FOUND, f"no accessible analyzer with serial {serial}")
        raise UsbError(
            ERR_NO_DEVICE,
            "no TI-PD-ANALYZER found",
            f"expected USB ID {vid:04x}:{pid:04x}; check the cable on its USB port",
        )


def _string(h, idx: int) -> str:
    if not idx:
        return ""
    buf = C.create_string_buffer(256)
    n = lib().libusb_get_string_descriptor_ascii(h, idx, buf, 256)
    return buf.raw[:n].decode("ascii", "replace") if n > 0 else ""


class Handle:
    """An opened, claimed device."""

    def __init__(self, h, info: DeviceInfo):
        self._h, self.info = h, info
        self._buf = C.create_string_buffer(4096)

    def control_in(self, request: int, value: int, length: int, timeout_ms: int = 2000) -> bytes:
        if not self._h:
            raise UsbError(ERR_NO_DEVICE, "analyzer is closed")
        n = lib().libusb_control_transfer(self._h, 0xC0, request, value, 0, self._buf, length, timeout_ms)
        if n < 0:
            raise UsbError(n, f"vendor request 0x{request:02X}")
        return self._buf.raw[:n]

    def close(self):
        if self._h:
            lib().libusb_release_interface(self._h, 0)
            lib().libusb_close(self._h)
            self._h = None
