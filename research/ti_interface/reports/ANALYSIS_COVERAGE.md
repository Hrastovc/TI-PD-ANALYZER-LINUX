# Analysis Coverage

| Area | Identified | Fully | Partial | Unknown/Blocked |
|---|---:|---:|---:|---:|
| Installer files | 21 | 10 relevant assessed | 3 | 0 |
| USB ops used by GUI | 6 confirmed + 1 unused const | 6 | 1 (0xFC) | — |
| Packet types 10–20 | 11 | 9 decoded | 2 (heartbeat/fwlog) | — |
| Measurement channels | 7 | 7 digital | polarity/cal | bits unknown |
| HI regs named | 15 | access known | bitfields partial | gaps |
| 4CC families | ~12 | GUI ones | SFW/TFU/GAID | — |
| Operating modes | 7 | IDs/entry | electrical lab | — |
| FW container | 1 | framing | — | plaintext ISA |
| Capture loss signals | 0 found | absence documented | capacity | — |
