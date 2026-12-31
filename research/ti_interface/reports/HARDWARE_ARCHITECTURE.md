# Hardware Architecture (functional)

## Verified / strongly supported
- USB LS device 0451:ACE9, EP0 vendor protocol only.
- Passive CC monitoring with **separate CC2 plug & receptacle** voltage channels (GUI + UG).
- VBUS V/I and CC1/CC2 currents in vital stream.
- PD sniffer with HW status flags (preamble/SOP/CRC/EOP/resets/SOP type/bit length).

## Inferred
- Dual measurement taps explain CC2P vs CC2R.
- Current sense gains differ (VBUS `/3`, CC `/6` digital).

## Unknown
- Exact MCU / ADC / AFE part numbers from this software pass.
- Schematic-level topology.

Do not treat ADC full-scale math as rated electrical limits.
