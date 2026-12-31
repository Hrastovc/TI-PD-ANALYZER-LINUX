# Component Inventory

Installer yields **21 files**. Hardware-relevant:

| Component | Status |
|---|---|
| Titan_gui.dll | FULLY_ANALYZED for HW interface paths (ilspy) |
| TitanWrapper.dll | PARTIALLY_ANALYZED (exports, usbep_xfer body, FW strings); Ghidra import done |
| TIPDAnalyzer_AppFW_FlashImage.bin | PARTIALLY_ANALYZED container; deep FW BLOCKED |
| Titan_gui.exe | PARTIALLY_ANALYZED (.NET host; CLI opens .pda) |
| libusb-1.0.dll | THIRD_PARTY_STANDARD_COMPONENT |
| WinForms.DataVisualization* | THIRD_PARTY_STANDARD_COMPONENT |
| PNG/ICO/HTML/config/json | NOT_RELEVANT_TO_HARDWARE_INTERFACE / runtime config |

Dependency graph (HW path):
`GUI(MainForm) -> TitanUSB P/Invoke -> TitanWrapper.usbep_xfer -> libusb_control_transfer -> device EP0`

See private `indexes/component_inventory.json` on Orion for hashes.
