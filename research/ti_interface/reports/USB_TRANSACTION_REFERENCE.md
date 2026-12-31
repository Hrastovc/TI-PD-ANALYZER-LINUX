# USB Transaction Reference

See `interface-spec/usb_transactions.json` for sequences and examples.

| Op | Type | Example |
|---|---|---|
| Version | IN FE reg=0x0F len=5 | connect |
| Start+meas | IN FA addr=1 len=6 | capture |
| Poll | IN FB addr=1 len=16[+rest] | drain |
| Stop | IN F9 addr=1 len=4 | stop |
