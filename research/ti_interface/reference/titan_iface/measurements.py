from __future__ import annotations
import struct
R_SERIES, R_PARALLEL = 77, 45
COMP_MUL, COMP_OFF = 1.311, 700.0

def decode_vital_payload(payload: bytes) -> dict:
    if len(payload) != 12:
        raise ValueError('vital payload must be 12 bytes')
    u32 = struct.unpack_from('<I', payload, 0)[0]
    vbus_adc = u32 & 0x3FF
    cc1_adc = (u32 >> 10) & 0x3FF
    cc2r_adc = (u32 >> 20) & 0x3FF
    unk_hi = (u32 >> 30) & 0x3
    u16 = struct.unpack_from('<H', payload, 4)[0]
    cc2p_adc = u16 & 0x3FF
    unk_u16 = (u16 >> 10) & 0x3F
    vbus_i, cc1_i, cc2_i = struct.unpack_from('<hhh', payload, 6)
    vbus_mv = (vbus_adc * 25.0 * (R_SERIES + R_PARALLEL) / R_PARALLEL) * COMP_MUL - COMP_OFF
    if vbus_mv < 0:
        vbus_mv = 0.0
    return {
        'adc': {'VBUS': vbus_adc, 'CC1': cc1_adc, 'CC2R': cc2r_adc, 'CC2P': cc2p_adc},
        'unknown_bits': {'u32_30_31': unk_hi, 'u16_10_15': unk_u16},
        'raw_i16': {'VBUS': vbus_i, 'CC1': cc1_i, 'CC2': cc2_i},
        'VBUS_mV': round(vbus_mv),
        'CC1_mV': round(cc1_adc * 5.0),
        'CC2R_mV': round(cc2r_adc * 5.0),
        'CC2P_mV': round(cc2p_adc * 25.0),
        'VBUS_mA': round(abs(vbus_i) / 3.0),
        'CC1_mA': round(abs(cc1_i) / 6.0),
        'CC2_mA': round(abs(cc2_i) / 6.0),
        'signs': {'VBUS': 1 if vbus_i >= 0 else -1, 'CC1': 1 if cc1_i >= 0 else -1, 'CC2': 1 if cc2_i >= 0 else -1},
    }

def decode_vital_packet(packet: bytes) -> dict:
    if len(packet) < 28 or packet[:4] != b'\xde\xad\xca\xfe':
        raise ValueError('not a vital sniffer packet')
    typ = struct.unpack_from('<H', packet, 14)[0] & 0xFF
    if typ != 11:
        raise ValueError(f'expected type 11, got {typ}')
    return decode_vital_payload(packet[16:28])
