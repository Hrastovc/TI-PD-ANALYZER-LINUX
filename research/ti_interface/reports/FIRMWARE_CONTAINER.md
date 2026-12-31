# Firmware Container

- Magic `0xACE00001`
- Trailer `DEADC0DE` + `ACE1` + two u32 fields
- GUI reads version at `length-8` (4 bytes)
- SFW: key size field 4, signature 384 bytes
- High-entropy leading region; no Cortex-M vectors at 0
- Mid-image contains embedded ASCII (`TFU*`,`GAID`) suggesting packed firmware, but clean loadable segment recovery is **BLOCKED** without signature/crypto bypass (not pursued)
