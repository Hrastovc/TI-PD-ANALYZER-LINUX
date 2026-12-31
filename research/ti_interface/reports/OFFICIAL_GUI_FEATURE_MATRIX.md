# Official GUI Feature Matrix

| Feature | Visible default | HW impact |
|---|---|---|
| Connect / record / stop | Yes | Passive capture |
| Collect V/I measurements | Yes | START_W_MEAS vs WO |
| Show measurements chart | Yes | Host only |
| Hide GoodCRC/Ping/EPRKeepAlive | Yes | Display filter |
| Save/Load .pda | Yes | Host only |
| FW update (SFW UI) | Yes | FW modifying |
| Simple Sink / SRDO / EPRm / XRDO | Unlock | Electrically active |
| TFU update menu | Unlock | FW modifying |
| Change Analyzer Mode | Hidden permanently | Electrically active |
| HI Register Access | Hidden+disabled permanently | Register R/W |
| CLI `app.exe file.pda` | Yes | Offline |

Unlock codes (GUI strings): `enablesimplesink`, `enabletfuupdate`, `enabletifeatures`.
