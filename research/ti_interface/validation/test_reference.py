#!/usr/bin/env python3
import json, sys, struct
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'reference'))
from titan_iface.measurements import decode_vital_payload
from titan_iface.timestamps import decode_packet_timestamp, decode_start_response
from titan_iface.packets import iter_pda_packets
from titan_iface.typec import decode_typec_event
from titan_iface.pd_status import decode_pd_hw_status
from titan_iface.firmware_container import inspect

fail=0

def check(cond, msg):
    global fail
    if not cond:
        print('FAIL', msg); fail += 1
    else:
        print('OK', msg)

# exhaustive ADC subset / known point
ex=json.loads((ROOT/'fixtures'/'vital_exhaustive_adc.json').read_text())
check(ex['vbus_all_adc'][64]['VBUS_mV']==4987, 'adc64->4987mV')
# vector file
vecs=json.loads((ROOT/'fixtures'/'vital_measurement_vectors.json').read_text())['vectors']
for v in vecs:
    if 'converted' in v:
        got=decode_vital_payload(bytes.fromhex(v['payload_hex']))
        check(got['VBUS_mV']==v['converted']['VBUS_mV'], f"vector {v['name']} VBUS")

# pd fixture status
pd=json.loads((ROOT/'fixtures'/'pd_rx_valid_fixture.json').read_text())
raw=bytes.fromhex(pd['packet_hex'])
st=decode_pd_hw_status(raw[16:20])
check(st['crc_ok'] and st['sop_decoded'], 'pd hw status flags')
check(st['message_length_bits']==pd['pd']['message_length_bits'], 'pd length bits')

# pda
pda=(ROOT/'fixtures'/'synthetic.pda').read_bytes()
pkts=list(iter_pda_packets(pda))
check(len(pkts)==2 and pkts[0]['header']['packet_type']==19 and pkts[1]['header']['packet_type']==11, 'pda iter')

# typec
d=decode_typec_event(bytes.fromhex('0104'))
check(d['event']=='CONNECT_CC1' and d['cc1']=='TYPEC_RD', 'typec decode')  # 0x04 low nibble = TYPEC_RD index 4? wait 0x04 is TYPEC_RD yes; event 1 CONNECT_CC1

# timestamp
h=bytes.fromhex('deadcafe64001e000a0000001c000b00')
ts=decode_packet_timestamp(h)
check(abs(ts['duration_us']-10.0)<1e-9, 'duration')
sr=decode_start_response(bytes.fromhex('0a0000006400'))
check(sr['coarse']==10 and sr['fine']==100, 'start response')

# firmware inspector smoke on random bytes with magic
blob=b'\x01\x00\xe0\xac'+b'\x00'*100+b'\xde\xc0\xad\xdeACE1\x00\x00\x17\x00F7(\x19'
info=inspect(blob)
check(info['header_magic_u32le']=='0xace00001' and info['footer']['tag']=='ACE1', 'fw inspect')

print('failures', fail)
sys.exit(1 if fail else 0)
