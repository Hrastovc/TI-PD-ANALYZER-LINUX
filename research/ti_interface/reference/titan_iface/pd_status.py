SOP=['SOP','SOPp','SOPpp','SOPpd','SOPppd']

def decode_pd_hw_status(four: bytes) -> dict:
    if len(four) < 4:
        raise ValueError('hw status needs 4 bytes')
    b0,b1,b2,b3 = four
    return {
        'preamble_decoded': bool(b0 & 0x10),
        'sop_decoded': bool(b0 & 0x20),
        'crc_ok': bool(b0 & 0x40),
        'eop_received': bool(b0 & 0x80),
        'byte16_low_nibble': b0 & 0x0F,
        'data_bitstream': bool(b1 & 0x01),
        'invalid_bit_time': bool(b1 & 0x02),
        'hard_reset': bool(b1 & 0x04),
        'cable_reset': bool(b1 & 0x08),
        'sop_type_id': (b1 >> 4) & 0x7,
        'sop_type': SOP[((b1 >> 4) & 0x7)] if ((b1 >> 4) & 0x7) < len(SOP) else 'UNKNOWN',
        'message_length_bits': (b3 << 8) | b2,
    }
