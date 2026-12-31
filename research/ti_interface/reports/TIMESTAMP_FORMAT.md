# Timestamp Format

## Packet timestamp (100 ns units)
```
ts_100ns = ts_msb_5ms * 50000 + ts_cnt * 0.8333
duration_us = ts_delta / 3.0
```
Confirmed in `PacketHeaderDecoder`.

## Start-sniffer response (6 bytes)
```
coarse = u32 @0
fine   = u16 @4
start_100ns = coarse * 50000 + fine * 0.8333
```
Layout differs from on-wire packet headers.

## Upstream hypothesis
`coarse * 50000 + fine * 0.8333` is **confirmed** for both start response and packet combination (with different field placement).

## Semantics
GUI uses combined value as the packet/measurement timestamp basis relative to sniffer start; duration is separate.
