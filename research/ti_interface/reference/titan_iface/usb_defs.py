VID=0x0451
PID=0xACE9
REQUESTS={
  0xFE:'HI_READ',0xFD:'HI_WRITE',0xFC:'USB_READ_SIZE',0xFB:'SNIFFER_BUFFER',
  0xFA:'START_W_MEAS',0xF9:'STOP',0xF6:'START_WO_MEAS'
}
TIMEOUT_MS=2000
SNIFFER_ADDR=1
WRITE_CHUNK=64
# Electrically active / FW-modifying command IDs are listed for documentation only.
ACTIVE_4CC=frozenset({'SRDO','XRDO','EPRm','DISC','TFUS','TFUD','TFUE','TFUX','SFWi','SFWd','SFWs','SFWu','GAID'})
PASSIVE_OK_4CC=frozenset({'ABRT','TFUR'})  # still host-commanding; not for casual use
