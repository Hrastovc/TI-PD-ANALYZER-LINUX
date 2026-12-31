# Measurement Format (Priority #1)

## Evidence
- Source type: `Titan_gui.VitalMeasDecoder`
- Binary: `Titan_gui.dll` SHA256 `afbcdab57fcc815d93518a9119ce0267e2c697fed18de9b49001deb5025a6ab3`
- Confidence: **confirmed_official_implementation**

## Framing
Sniffer packet type **11**, payload exactly **12 bytes** at offset 16.

## Structure (little-endian)
```
u32 @0:
  [9:0]   VBUS ADC
  [19:10] CC1 ADC
  [29:20] CC2 receptacle ADC
  [31:30] unknown (unused by decoder)

u16 @4:
  [9:0]   CC2 plug ADC
  [15:10] unknown (unused by decoder)

i16 @6:  VBUS current raw
i16 @8:  CC1 current raw
i16 @10: CC2 current raw
```

## Constants
| Name | Value |
|---|---|
| ADC_STEP_SIZE | 1.0 |
| R_SERIES | 77 |
| R_PARALLEL | 45 |
| COMPENSATION_MULTIPLIER | 1.311 |
| COMPENSATION_OFFSET | 700.0 mV |

## Formulas
```
divider = (R_SERIES + R_PARALLEL) / R_PARALLEL = 122/45

VBUS_mV = round(max(0, (VBUS_ADC * 25 * divider * 1.311) - 700))
CC1_mV  = round(CC1_ADC * 5)
CC2R_mV = round(CC2R_ADC * 5)
CC2P_mV = round(CC2P_ADC * 25)
VBUS_mA = round(abs(VBUS_i16) / 3)
CC1_mA  = round(abs(CC1_i16) / 6)
CC2_mA  = round(abs(CC2_i16) / 6)
```

GUI chart series store volts/amps as these mV/mA values **/ 1000**.

## Polarity
Raw currents are signed. Official GUI conversion uses **absolute value** for displayed magnitude. Sign is preserved in raw fields and may indicate direction, but is not labeled in the chart conversion path.

## Why 20848 / 53632 appear
Those values are consistent with tools that treat the first bytes as independent u16 fields instead of packed 10-bit ADCs. Official decode masks `& 0x3FF` after shifts.

## Rejected hypotheses
- `raw/1000`
- `raw*2/1000` as complete VBUS conversion

## Test vectors
See `fixtures/vital_measurement_vectors.json` and `scripts/titan_vital_decode.py`.


## r2 additions
- No further GUI compensation after VitalMeasDecoder (only /1000 for charts).
- Exhaustive ADC 0..1023 fixtures in `fixtures/vital_exhaustive_adc.json`.
- Unknown high bits remain UNKNOWN.
- Polarity: signs exist; GUI magnitude uses abs(); electrical direction convention UNKNOWN.
