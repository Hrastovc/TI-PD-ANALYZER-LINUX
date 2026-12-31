from __future__ import annotations
import struct

def decode_packet_timestamp(header16: bytes) -> dict:
    cnt = struct.unpack_from('<H', header16, 4)[0]
    delta = struct.unpack_from('<H', header16, 6)[0]
    msb = struct.unpack_from('<I', header16, 8)[0]
    return {
        'ts_cnt': cnt, 'ts_delta': delta, 'ts_msb_5ms': msb,
        'ts_100ns': int(msb * 50000 + cnt * 0.8333),
        'duration_us': delta / 3.0,
    }

def decode_start_response(six: bytes) -> dict:
    if len(six) < 6:
        raise ValueError('start response needs 6 bytes')
    coarse = struct.unpack_from('<I', six, 0)[0]
    fine = struct.unpack_from('<H', six, 4)[0]
    return {'coarse': coarse, 'fine': fine, 'ts_100ns': int(coarse * 50000 + fine * 0.8333)}

def duration_us(delta: int) -> float:
    return delta / 3.0
