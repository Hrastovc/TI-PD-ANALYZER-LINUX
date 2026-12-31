# TI Titan Interface Spec (r2)

Clean interoperability handoff for SeePort / independent drivers.

## Validate
```bash
PYTHONPATH=reference python3 validation/test_reference.py
```

## Layout
- `interface-spec/` machine-readable definitions
- `reference/titan_iface/` independent Python reference
- `fixtures/` golden vectors incl. exhaustive VBUS ADC table
- `reports/` human documentation
- `validation/` tests

## Exclusions
No TI installer, binaries, firmware images, decompiled sources, or Ghidra DBs.
