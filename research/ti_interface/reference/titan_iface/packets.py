from __future__ import annotations
import struct
from .timestamps import decode_packet_timestamp

MAGIC=b'\xde\xad\xca\xfe'

def parse_sniffer_header(header: bytes) -> dict:
    if len(header) < 16:
        raise ValueError('header too short')
    if header[:4] != MAGIC:
        raise ValueError('bad magic')
    total = struct.unpack_from('<H', header, 12)[0]
    typ = struct.unpack_from('<H', header, 14)[0] & 0xFF
    ts = decode_packet_timestamp(header)
    return {'total_length': total, 'packet_type': typ, **ts}

def iter_pda_packets(blob: bytes):
    i = 0
    n = len(blob)
    while i + 16 <= n:
        if blob[i:i+4] != MAGIC:
            i += 1
            continue
        hdr = parse_sniffer_header(blob[i:i+16])
        total = hdr['total_length']
        if total < 16 or i + total > n:
            i += 1
            continue
        pkt = blob[i:i+total]
        yield {'offset': i, 'header': hdr, 'raw': pkt}
        i += total
