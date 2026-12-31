# SeePort Implementation Guide

Prioritize:

1. **CORRECTNESS_FIX** — packed vital decode + formulas (r1); keep abs() magnitude + expose signs.
2. **CORRECTNESS_FIX** — header timestamps `u16/u16/u32`; start response layout differs.
3. **CAPTURE_INTEGRITY_FIX** — busy-poll `0xFB` consume semantics; host-side drop metrics; do not assume device loss flags exist.
4. **MISSING_FEATURE** — Type-C event decode; PD HW status bits; `.pda` import/export.
5. **OPTIONAL_ADVANCED_FEATURE** — modes/4CC/simple sink (default off).
6. **UNSUPPORTED / BLOCKED** — firmware flash; hidden HI UI; inventing overflow counters.

Acceptance: pass `validation/test_reference.py` vectors; adc64→4987mV; synthetic.pda round-trip.
