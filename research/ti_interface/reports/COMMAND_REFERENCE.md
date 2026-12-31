# 4CC Command Reference

## Transport
1. Read CMD1 (0x08) len 5 unless command is ABRT
2. Accept idle `00 00 00 00` or `!CMD`
3. Optional write to DATA1 (0x09)
4. Write 4CC to CMD1 (0x08)

## Commands confirmed in GUI
| 4CC | Purpose | Electrical risk |
|---|---|---|
| DISC | Apply mode change | Mode-dependent |
| ABRT | Clear queue | Low |
| SRDO | Manual request/RDO | **Active CC negotiation** |
| XRDO | Exit manual nego | Active |
| EPRm | EPR mode enter/exit | Active |
| TFUR/TFUS/TFUD/TFUE/TFUX | Firmware update | **Disruptive** |

Native wrapper also references secure SFW* update 4CCs.

**Do not run undocumented/update commands on live hardware without intent.**


## r2
- GAID referenced as reset in native wrapper.
- SFW/TFU command families documented; not for execution.
