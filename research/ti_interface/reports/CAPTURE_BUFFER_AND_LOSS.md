# Capture Buffer and Loss

## Confirmed
- `0xFB` returns/consumes up to `wLength` bytes from device queue.
- Empty buffer: transfer length ≤ 0.
- Host drops: bad magic, short remainder, oversize first read.
- USB error (`<0`): communication failure handler stops capture.
- No managed lost-packet / overflow register/packet found.

## Unknown
- Firmware queue depth (bytes/records).
- Device-side overwrite policy.

## Bandwidth note
LS control transfers cannot move large PD bursts infinitely fast. Sustained ~57 Hz vitals is necessary but not sufficient proof of lossless PD capture under traffic spikes.
