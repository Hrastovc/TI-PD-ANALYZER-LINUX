# Changelog

## Unreleased

- Diagnosis checked against a real attach. No longer reported as faults: VBUS collapsing during a power role swap, HPD
  restarting while a dock starts DisplayPort, and "did not answer" for a port that answered Not_Supported.
- A power role swap is no longer listed as a possible detach, and HPD that stays low is told apart from HPD that returns.

## 1.0.0 - 2026-12-31

First release: capture, PD decoding, diagnosis, inspection of the device under test, terminal and graphical interface,
`.pda` files, exports and a simulator.
