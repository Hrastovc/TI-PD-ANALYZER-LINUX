# Capture Packet Formats

## Common 16-byte header
| Off | Size | Field |
|---|---|---|
| 0 | 4 | Magic `DEADCAFE` |
| 4 | 2 | `ts_cnt` (fine) |
| 6 | 2 | `ts_delta` (duration ticks) |
| 8 | 4 | `ts_msb_5ms` (coarse) |
| 12 | 2 | total length (incl header) |
| 14 | 2 | type (low 8 bits used) |

## Types 10–20
See `interface-spec/titan_packet_types.json`.

## PD payload (types 12/16)
- +0..3 HW status (see bitfields in JSON)
- +4..5 PD header
- payload at +6 (+8 if extended)
- trailing 4-byte CRC

## Type-C event (type 17)
2 bytes: event enum + CC1/CC2 state nibbles.

## Reference fixture
`fixtures/pd_rx_valid_fixture.json` (upstream live PD_RX_VALID).
