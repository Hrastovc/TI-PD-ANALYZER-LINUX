"""Offline inspector for TIPDAnalyzer_AppFW_FlashImage.bin-like containers.
Does not decrypt or bypass signatures.
"""
from __future__ import annotations
import struct, hashlib, zlib

def inspect(data: bytes) -> dict:
    out = {
        'size': len(data),
        'sha256': hashlib.sha256(data).hexdigest(),
        'header_magic_u32le': hex(struct.unpack_from('<I', data, 0)[0]) if len(data)>=4 else None,
        'footer': None,
        'warnings': [],
    }
    magic = b'\xde\xc0\xad\xde'
    i = data.rfind(magic)
    if i >= 0 and i + 16 <= len(data):
        tag = data[i+4:i+8]
        out['footer'] = {
            'offset': i,
            'magic': 'DEADC0DE',
            'tag': tag.decode('ascii', errors='replace'),
            'u32_after_tag': [hex(struct.unpack_from('<I', data, i+8)[0]), hex(struct.unpack_from('<I', data, i+12)[0])],
        }
    else:
        out['warnings'].append('DEADC0DE footer not found')
    if out['header_magic_u32le'] != '0xace00001':
        out['warnings'].append('unexpected header magic')
    out['crc32'] = hex(zlib.crc32(data) & 0xffffffff)
    return out
