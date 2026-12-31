EVENTS=[
 'DISCONNECT_OR_PRSWAP','CONNECT_CC1','CONNECT_CC2','CONNECT_AUDIO_ACC','CONNECT_DEBUG_ACC',
 'CONNECT_DEBUG_CC1','CONNECT_DEBUG_CC2','CONNECT_SRC','CONNECT_CC_CHANGE',
 'CONNECT_CABLE_RA_OR_SINK_NO_VBUS','CONNECT_SINK_NO_VBUS'
]
CC_STATES=['NC','TYPEC_STD','TYPEC_1p5A','TYPEC_3p0A','TYPEC_RD','TYPEC_RA','TYPEC_UNATTACHED_SRC','TYPEC_VCONN','TYPEC_UNKNOWN']

def decode_typec_event(payload: bytes) -> dict:
    if len(payload) < 2:
        raise ValueError('typec payload needs 2 bytes')
    ev = payload[0]
    cc1 = payload[1] & 0xF
    cc2 = (payload[1] >> 4) & 0xF
    return {
        'event_id': ev,
        'event': EVENTS[ev] if ev < len(EVENTS) else f'UNKNOWN_{ev}',
        'cc1': CC_STATES[cc1] if cc1 < len(CC_STATES) else f'UNK_{cc1}',
        'cc2': CC_STATES[cc2] if cc2 < len(CC_STATES) else f'UNK_{cc2}',
    }
