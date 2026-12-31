# Evidence Index

| Finding | Source |
|---|---|
| Vital formulas | Titan_gui VitalMeasDecoder |
| Timestamps | PacketHeaderDecoder / MainForm.startRecording |
| usbep_xfer 0xC0/0x40/2000/64 | TitanWrapper disassembly @ usbep_xfer |
| .pda format | MainForm OpenTempLogFile/save/load |
| Unlock codes | MainForm featureUnlockCodes |
| FW footer | image bytes DEADC0DE ACE1 |
| SFW sizes | FormTitanFWUpdate constants |
| Capture busy poll | MainForm.ProducerThreadHandler |
| Public channel names | SLVUD76A UG |
