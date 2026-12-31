# ESP32 Implementation Guide

## Requirements
- USB host with **low-speed** support and control transfers.
- Timers/queues for busy-ish polling of `0xFB` (consider yield to avoid starving Wi-Fi).
- Buffer ≥ several max PD packets (hundreds of bytes+) + measurement stream.

## Feasible on MCU
Passive sniffer, vital decode, timestamp math, Type-C events, PD header/HW status, `.pda`-like raw logging to SD.

## Harder / OS-like
Full USB-PD GUI decode, charting, secure FW update, concurrent TCP UI.

## Resources (order-of-magnitude)
- Code: tens of KB for passive stack.
- RAM: 8–32 KB queues depending on burst goals.
- CPU: LS USB + parse is light; polling cadence dominates.
