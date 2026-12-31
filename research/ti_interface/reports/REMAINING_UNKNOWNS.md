# Unknown / Residual Uncertainty

| Item | Status |
|---|---|
| Bits 30–31 of measurement u32 | Unused by GUI decoder |
| Bits 10–15 of measurement u16@4 | Unused by GUI decoder |
| Current sign electrical meaning | Present in raw i16; GUI displays magnitude only |
| USB request 0xFC behavior | Constant only; no GUI call site found |
| Device-side buffer capacity / overflow flag | Not recovered from managed code |
| Fine/coarse clock exact hardware origin | Inferred from names/constants (5 ms / ~83.3 ns) |
| Firmware container full parse / plaintext image | Not recovered; signed TFU-like |
| Complete bitfield map of HI_TITAN_MODE_REG beyond GUI write path | Partially known |
| GAID / LOCKDSRD firmware tokens | Seen as fragments; behavior not fully mapped |
| Physical calibration accuracy vs digital formula | Formula is exact to GUI; board calibration tolerance unknown |


## r2 additions
- FW_LOG payload
- Device queue capacity
- HI Access enable path (appears absent)
- Exact PHY timestamp edge
- Plaintext firmware map (BLOCKED)
