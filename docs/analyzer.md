# How the analyzer works

The interface was first documented from TI's Windows software (see `research/ti_interface/`). This page describes it as
implemented here, and marks what was **measured** on hardware with firmware 00.00.07.12. Where the two differ, this page
is right.

## USB

`0451:ace9` is a low-speed device with only the control endpoint. Everything is a vendor request (`bmRequestType` 0xC0,
`wIndex` 0).

| Request | `wValue` | Length | Meaning |
|---|---|---|---|
| 0xFA | 1 | 6 | start capturing with measurements; returns the start time |
| 0xF6 | 1 | 6 | start capturing without measurements |
| 0xF9 | 1 | 4 | stop; discards what is still queued |
| 0xFB | 1 | up to 300 | read and consume capture data |
| 0xFC | 1 | 4 | bytes waiting in the FIFO, u32 (**measured**; TI's software never uses it) |
| 0xFE | register | up to 63 | read a register; the first byte returned is the length |

### The capture FIFO (all measured)

- 0xFB is a **byte stream**. One read may return several records and end in the middle of one. TI's software reads
  each record in two transfers and polls without pause; reading 256 bytes at a time moves about 40 KiB/s.
- **Never request more than 300 bytes.** The reply is cut to 300, but the firmware copies as much as was asked for. A
  1024 byte request overwrote the RAM behind the buffer, including the identity and mode registers, with capture data.
  `Analyzer.read_fifo()` refuses such requests. `tipd info` shows the damage as an invalid mode; reconnecting the
  analyzer clears it.
- It holds 10240 bytes, about 6 seconds of measurements. When full, the device **drops new records** and keeps the old
  ones, and the last record may be cut short. Nothing in the stream says so. `tipd` watches the fill level and reports
  an overflow; in recordings, a gap in the measurements shows it.

## Records

A 16 byte little-endian header, then the payload:

| Offset | Size | Field |
|---|---|---|
| 0 | 4 | `DE AD CA FE` |
| 4 | 2 | fine time, 1/12 µs, wraps every 5 ms |
| 6 | 2 | duration on the wire, 1/3 µs |
| 8 | 4 | coarse time, 5 ms units since power-up |
| 12 | 2 | total length with header |
| 14 | 2 | type, low byte only |

The time is the **start** of a message (measured: a GoodCRC starts 140 µs after message start plus duration). The clock
of the development unit runs 0.8 to 0.9 % slow, both against the host and against the kernel log of a device under test.

| Type | Payload |
|---|---|
| 10 | heartbeat |
| 11 | measurements, 12 bytes, every 15 to 25 ms |
| 12 | PD packet: 4 status bytes, header, data, CRC-32 |
| 13, 14 | Hard Reset, Cable Reset |
| 15, 16 | packet with invalid bit timing, with a bad CRC |
| 17 | Type-C event: event number, then CC1 (low) and CC2 (high) state |
| 18 | firmware log |
| 19 | only in `.pda` files, first record: .NET `DateTime` and the start time in 100 ns units |

Type-C events follow the source's Rp. Under a PD 3.x contract Rp switches between 3.0 A (SinkTxOk) and 1.5 A (SinkTxNG)
around every message sequence the source starts, which is collision avoidance and not a change of the offered current.

### Measurements

```
u32  bits 0-9 VBUS, 10-19 CC1, 20-29 CC2 (receptacle side)
u16  bits 0-9 CC2 (plug side)
i16  VBUS current   i16  CC1 current   i16  CC2 current

VBUS mV = code * 25 * 122/45 * 1.311 - 700      CC mV = code * 5  (plug side: code * 25)
VBUS mA = value / 3                             CC mA = value / 6
```

## Registers

Useful ones are 0x05 (unique ID), 0x0F (firmware version, least significant byte first), 0x2E (build), 0x2F (device
description) and 0xF7 (mode, low four bits of the first byte; 0 is the passive sniffer). Remember the length byte: read
one more byte than the register has.

The firmware also emulates a cable e-marker, accessories, a sink and CC noise, and can be updated over USB. These drive
the CC lines or rewrite flash, so `tipd` implements none of them.

## Checked against a second observer

The captures in `tests/data/` were recorded between a Linux handheld and an HP USB-C Dock G5, and compared with the
handheld's kernel (TCPM) log.

- **Attach** (`hp-g5-attach.pda`): unplug, replug, first contract, DisplayPort entry, power role swap, VCONN swap, cable
  identity and final contract. In the full recording all 143 messages the kernel logged are on the wire with the same
  header, direction and order, and nothing was missed. Every VDM header the kernel logged (109) is identical. The wire
  shows four more messages, between dock and cable, which the handheld cannot see.
- **VCONN swaps** (`hp-g5-vconn-swap.pda`) and **DisplayPort Attention** (`hp-g5-dp-attention.pda`): identical as well.

Not yet exercised on hardware, only with simulated and hand-made data: PPS, EPR, hard resets, Thunderbolt and USB4 entry,
and chunked messages.
