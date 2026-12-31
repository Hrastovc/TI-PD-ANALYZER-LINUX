# USB Protocol

## Device
- VID:PID `0451:ACE9`, low-speed, control endpoint only
- Interface 0 claimed
- Selection key: 32-byte ASCII serial/UUID (up to 8 devices)

## Control transfer mapping
Managed `usbep_xfer(cmd, operation, address, length, data)`:
- `cmd` 0x00 OUT / 0x80 IN (direction only)
- Native wrapper forms vendor request types **0x40 / 0xC0**
- Writes: `wIndex = chunk length`, max chunk 64

## Requests (confirmed)
| bRequest | Name | Notes |
|---|---|---|
| 0xFE | HI register read | wValue=reg |
| 0xFD | HI register write | wValue=reg |
| 0xFB | Sniffer buffer read | wValue=1 |
| 0xFA | Start sniffer + measurements | wValue=1, len=6 |
| 0xF6 | Start sniffer no measurements | wValue=1, len=6 |
| 0xF9 | Stop sniffer | wValue=1, len=4 |
| 0xFC | USB_READ_SIZE | constant only; unused in examined GUI paths |

## Connect sequence
1. openLibUsb / enumerate / connectTitan(UUID)
2. claim interface 0
3. HI read VERSION 0x0F len 5 (byte0 length==4)

## Capture drain
Busy-loop producer:
1. IN 0xFB addr=1 len=16
2. verify `DE AD CA FE`
3. total length from bytes 12–13
4. if needed, second IN 0xFB for remainder
5. empty/short transfer ⇒ no packet

No explicit software sleep between polls.


## r2 native confirmation
`usbep_xfer`: IN sets DL=`0xC0`, OUT ORs `0x40`, timeout `0x7D0` (2000ms), writes chunked at 64 with `wIndex=chunk`.
