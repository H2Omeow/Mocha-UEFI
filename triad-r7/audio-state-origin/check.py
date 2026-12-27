#!/usr/bin/python3
"""Check the 15035 state writer, event metadata, payloads and linked history reader offline."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
sys.path.insert(0, str(TRIAD / 'audio-jack-state'))
from field_inputs import read_field
from builder_jack import eq
import emitter15035
import events15035
import state15035
import test_history as native

PRESENCE = TRIAD / '2026-12-03-passive-audio-presence.json'
PRESENCE_SHA = 'a8facf9a579288199fe34521a1eeb56a89f3030bc468b246b3e775e4df370539'
RECEIPT = HERE / 'receipt.json'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def observed(packed_field):
    data = PRESENCE.read_bytes()
    eq(digest(data), PRESENCE_SHA, 'dated field photograph transcription')
    presence = json.loads(data)['presence']
    public, raw = presence['get_state'], presence['raw_state']
    eq((presence['target']['instance'], presence['render_row']['topology_verified_media']),
       (packed_field['field_instance'], packed_field['field_instance']), 'both sessions attributed to board adapter')
    eq((public, raw['type'], raw['value'], presence['pcm_local']['vt'], presence['pcm_device']['vt'],
        presence['system_render']['active']), ('0x00000004','DWORD','0x00000004',0,0,0), 'December 3 field rows')
    eq([(r['bytes'], r['hr'], r['supported']) for r in packed_field['field_format_pair']],
       [(64,'0x00000000',False),(104,'0x00000000',True)], 'December 4 field format answers')
    return dict(presence_transcript_sha256=PRESENCE_SHA, presence_photo_sha256=presence['photo_sha256'],
                board=presence['target'], public=public, raw=raw, active_count=0,
                pcm_local=presence['pcm_local'], pcm_device=presence['pcm_device'], later_field=packed_field,
                field_event_history=None, audible_stereo=None)


def join_reader(binary, writer, schema):
    descriptor = struct.unpack('<HBBBBHQ', bytes.fromhex(writer['descriptor_hex']))
    eq(descriptor, (schema['id'],schema['version'],schema['channel_id'],schema['level'],schema['opcode'],
                    schema['task'],int(schema['keyword_mask'],16)), 'emitter descriptor = packaged manifest')
    eq([(f['name'], f['in_type']) for f in schema['fields']],
       list(zip(writer['field_order'], ['UnicodeString','UnicodeString','UInt32','UInt32'])), 'typed event field order')
    rows = {r['case']: r for r in writer['cases']}
    target, = rows['render_changed']['events']
    eq(target['DeviceId'], native.ENDPOINT, 'full writer-supplied synthetic render ID')
    fixtures, which = [], []
    for name in ['changed_raw_same_public','capture_no_notify_name_fallback','active','render_changed']:
        case = rows[name]
        eq(case['event_write_status'], 0, 'only marshal successful EventWrite fixtures')
        payload, = case['events']
        i = len(fixtures)
        fixtures.append(native.Row(endpoint=payload['DeviceId'], flow=payload['flow'], state=payload['NewState'],
                                   device_name=payload['DeviceName'], number=0x100000030-i, timestamp=0x01d93b0000000020-i))
        which.append(name)
    m = native.HistoryMachine(binary, fixtures)
    ident = native.wide(target['DeviceId'])
    counts = m.alloc(12)
    rc = m.call('ae_history', m.alloc(len(ident),ident), counts)
    want = [0,2,3]
    eq((rc,struct.unpack('<3I',m.read(counts,12)),m.live), (native.COMPLETE,(4,3,3),{}), 'linked event reader result')
    eq(m.report(), [fixtures[i].line() for i in want], 'actual report bytes in supplied newest-first order')
    eq([fixtures[i].state for i in want], [4,1,4], 'retained normalized states')
    return dict(supplied_order=which, matched=[which[i] for i in want], native_rows=m.report(), scanned=4, matched_count=3,
                boundary='Four separate writer experiments supplied as typed records. Order, record IDs, times, storage and query delivery are fixtures.')


def measure():
    bins, field = read_field()
    mm = bins['MMDevAPI.dll']
    manager = state15035.measure(mm)
    builder = state15035.measure_builder(bins['AudioEndpointBuilder.dll'], mm)
    emitter = emitter15035.measure(mm)
    metadata = events15035.audit()
    packed = metadata['field']
    provider = metadata['providers']['Microsoft-Windows-Audio']
    schema, = [e for e in provider['events'] if e['id']==65]
    eq((provider['guid'],schema['channel']), (emitter['provider'],native.CHANNEL), 'same event provider and channel')
    eq(packed['wim_sha256'], field['boot_wim_sha256'], 'same bounded 15035 WIM')
    eq((manager['sha256'],builder['mmdevapi_sha256'],emitter['sha256']), (digest(mm),)*3, 'same MMDevAPI')
    eq(packed['system32_member_sha256']['AudioEndpointBuilder.dll'],builder['sha256'],'same endpoint builder')
    eq((packed['staged_evtx_or_etl'],metadata['pe1_comparison']['staged_evtx_or_etl']), ([],[]), 'pre-boot log inventory')
    build_data = (HERE/'build.json').read_bytes()
    build = json.loads(build_data)
    eq(build['wim_sha256'],field['boot_wim_sha256'],'reader import provider WIM')
    exe = (HERE/build['image']).read_bytes()
    binary = native.Binary(exe,build)
    joined = join_reader(binary,emitter,schema)
    regressions = native.run(exe,build)
    eq((len(manager['cases']),len(builder['cases']),len(emitter['cases']),len(set(regressions)),len(regressions)),
       (22,10,11,49,49),'complete scenario matrix')
    return dict(schema='mocha-15035-audio-state-origin-v1', observed=observed(field), manager=manager,
                builder=builder, emitter=emitter, event_metadata=metadata,
                reader=dict(sha256=binary.sha, build_receipt_sha256=digest(build_data), regressions=regressions,
                            marshaled_writer_events=joined),
                limits='Host-only instruction replay. OS services, COM, registry and event storage are modeled. No new field observation.')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--record-new', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    result = measure()
    data = (json.dumps(result, sort_keys=True, indent=2)+'\n').encode()
    if args.record_new:
        with RECEIPT.open('xb') as out:
            out.write(data)
    else:
        eq(data, RECEIPT.read_bytes(), 'independent state-origin reproduction')
    print('22 manager, 10 Builder, 11 emitter, 49 reader cases; 3/4 supplied event payloads matched. SHA-256',digest(data))


if __name__ == '__main__':
    main()
