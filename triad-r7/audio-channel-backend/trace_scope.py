#!/usr/bin/python3 -B
"""Bound 15035 audio telemetry to the photographed RAM image. Host files only."""
import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import struct
import sys
from uuid import UUID

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
PINS = {
    'audio-channel-backend/audit.py': 'c25122326ccd4653b5bc800b1bddcc804ec0ee3d2104c35fe4d07c7a58c86263',
    'audio-state-origin/events15035.py': '9973c775f384545d3155aa24b4d0c662b0d453e0c7d75e7a9dc327bcf0449bcc',
}
BUILDER_SHA = '0bdcec6adf59e367db2fcd578c7db91e93972cde4493b86334c798c8a8e67f48'


def eq(a, b, where):
    if a != b:
        raise ValueError(f'{where}: got {a!r}, expected {b!r}')


def load(name):
    p = TRIAD / name
    eq(hashlib.sha256(p.read_bytes()).hexdigest(), PINS[name], 'source ' + name)
    return runpy.run_path(str(p))


def text(data, start, limit):
    end = data.index(b'\0', start, limit)
    return data[start:end].decode('ascii'), end + 1


def provider(module, handle, guid, name):
    start = module.ptr(handle + 4)
    size, = struct.unpack_from('<H', module.im, start)
    label, end = text(module.im, start + 2, start + size)
    actual_guid = str(UUID(bytes_le=module.im[start-16:start]))
    eq((actual_guid, label), (guid, name), 'provider metadata')
    return dict(guid=guid, name=name, handle_rva=hex(handle), metadata_rva=hex(start))


def event(module, at, name, fields, level, keyword):
    d = module.im
    eq(d[at:at+4], bytes((3, 11, level, 0)), 'TraceLogging event header')
    eq(struct.unpack_from('<Q', d, at+4)[0], keyword, 'event keyword')
    size, = struct.unpack_from('<H', d, at+12)
    end = at + 12 + size
    eq(d[at+14], 0, 'zero event tags')
    label, cursor = text(d, at+15, end)
    got = []
    while cursor < end:
        field, cursor = text(d, cursor, end)
        ty = d[cursor]; cursor += 1
        out = 0
        if ty & 0x80:
            out = d[cursor]; cursor += 1
        got.append((field, ty & 0x7f, out))
    eq((cursor, label, got), (end, name, fields), 'bounded event schema')
    return dict(name=name, metadata_rva=hex(at), level=level, keyword=f'0x{keyword:016x}',
                fields=[dict(name=n, in_type=i, out_type=o) for n,i,o in got])


def settings(s, files):
    with s['hive'](files['config/SYSTEM']) as hive:
        value, node = s['hive_value'], s['hive_node']
        cs = 'ControlSet%03d' % value(hive, 'Select', 'Current')
        path = cs + r'\Control\WMI\Autologger\Audio'
        root = node(hive, path)
        if not root:
            raise ValueError('Missing Audio autologger key')
        def values(key):
            out = {}
            for v in hive.node_values(key):
                name = hive.value_key(v)
                ty, raw = hive.value_value(v)
                if ty in (4, 11):
                    eq(len(raw), 4 if ty == 4 else 8, 'registry integer length')
                    out[name] = int.from_bytes(raw, 'little')
                elif ty in (1, 2):
                    out[name] = raw.decode('utf-16-le').rstrip('\0')
                else:
                    raise ValueError('Unexpected logger value type')
            return out
        providers = {hive.node_name(n).strip('{}').lower(): values(n) for n in hive.node_children(root)}
        return dict(control_set=cs, values=values(root), providers=providers)


def measure():
    b, s = load('audio-channel-backend/audit.py'), load('audio-state-origin/events15035.py')
    media = runpy.run_path(str(ROOT / 'windows-desktop/touch-pe/media.py'))
    with contextlib.redirect_stdout(io.StringIO()):
        volume = b['field_volume'](media)  # Rechecks photo -> boot -> entire combined RAM.
    with os.fdopen(os.memfd_create('field-audio-trace'), 'w+b') as wim:
        media['run']('mcopy', '-i', volume, '::/sources/boot.wim', '-', stdout=wim)
        inventory, files = s['held_members'](wim, b['WIM_SHA'])
    raw = files['AudioEndpointBuilder.dll']
    eq(hashlib.sha256(raw).hexdigest(), BUILDER_SHA, 'packed builder SHA256')
    eq(raw, media['wim_file'](b['STOCK'], 'Windows/System32/AudioEndpointBuilder.dll'), 'stock builder byte comparison')
    m = b['Module'](raw)
    config = settings(s, files)
    eq((config['control_set'], config['values']['Start'], config['values']['FileName'],
        config['values']['LogFileMode']), ('ControlSet001', 1, '', 0x10008400), 'packed logger configuration')

    creation = event(m, 0xf04e, 'DeviceCreationFailure',
                     [('HResult',7,15), ('endpointInstanceId',1,0), ('endpointId',1,0), ('HWID',1,0)],
                     3, 0x0000400000000000)
    creation['provider'] = provider(m, 0x633c0, '0e7e8596-d648-5c94-adbd-3d780faa58e8',
                                    'Microsoft.Windows.Audio.EndpointBuilder')
    discovery = event(m, 0xf0cc, 'EndpointFormatDiscoveryCompleted',
                      [('EndpointId',1,0), ('HResult',7,15), ('DiscoveryTimeInSec',12,0)],
                      4, 0x0000200000000000)
    discovery['provider'] = provider(m, 0x632f8, 'ec6ede49-f40f-5f93-8651-a4edc18afe06',
                                     'Microsoft.Windows.Audio.EndpointCharacteristics')
    for row in (creation, discovery):
        p = config['providers'].get(row['provider']['guid'])
        row['configured_provider'] = p
        row['configured_provider_and_level_select_event'] = bool(p and p.get('Enabled') == 1 and
            (p.get('EnableLevel') == 0 or p.get('EnableLevel', -1) >= row['level']))
    eq((creation['configured_provider_and_level_select_event'], discovery['configured_provider_and_level_select_event']),
       (True, False), 'configuration-level selection only')

    # Literal references bind metadata to the real writer calls, rather than merely locating strings.
    for rva, want in [(0x3adea,0x633c0), (0x3ae4e,0xf04e), (0x3f942,0x632f8),
                      (0x3f9ce,0xf0cc), (0x350c4,0x69490)]:
        eq(m.literal(rva), want, 'writer literal ' + hex(rva))
    eq(m.imports[0x69490], b'EtwEventWriteTransfer', 'TraceLogging sink')
    eq(m.imports[0x694ac], b'EtwTraceMessage', 'failure-suffix WPP sink')
    m.check('''
        179d4 bl #0x3ad70
        17a16 bl #0x3ad70
        3adee cmp r3, #3
        3adf0 bls #0x3ae58
        3adfa bl #0x35034
        3adfe cbz r0, #0x3ae58
        3ae52 adds r1, r3, #1
        3ae54 bl #0x3506c
        350c0 ldrd r0, r1, [r4, #0x18]
        350d0 blx r4
        209f4 blx r5
        209f8 cmp r0, #0
        209fa blt.w #0x20c9c
        20c18 cmp.w sl, #0
        20c1c beq #0x20c2c
        20c22 bl #0x3f77c
        3f946 cmp r3, #4
        3f948 bls #0x3f9d8
        3f9d2 adds r1, r3, #1
        3f9d4 bl #0x3506c
        1ae22 mov r6, r0
        1ae24 cmp r6, #0
        1ae28 bge.w #0x1a470
        1a4ba ldr.w r2, [sb]
        1a4be b.w #0x1ae4c
        1ae4e beq #0x1ae70
        1ae56 beq #0x1ae70
        1ae5a cmp r3, #4
        1ae5c blo #0x1ae70
        1ae62 movw r3, #0x40fc
        1ae66 movt r3, #0x1000
        1ae6a movs r2, #0x4b
        1ae6c bl #0x3084c
        30854 movs r4, #0
        30856 str r2, [sp]
        30858 movs r2, #0x2b
        3085a str r4, [sp, #4]
        3085c bl #0x2acac
        2acac movw ip, #0x94ac
        2acb0 movt ip, #0x1006
        2acb4 ldr.w pc, [ip]
        1ae88 movs r2, #4
        1ae8a blx r4
        1ae8c mov r6, r0
        1ae8e b #0x1af7c''')
    creation['checked_direct_call_rvas'] = ['0x179d4','0x17a16']
    creation['writer_rva'] = '0x3ae54'
    discovery['checked_direct_call_rvas'] = ['0x20c22']
    discovery['writer_rva'] = '0x3f9d4'
    return dict(kind='mocha-15035-field-telemetry-scope-v1', sources_sha256=PINS,
                image_sha256=b['IMAGE_SHA'], wim_sha256=b['WIM_SHA'], photo_ref=b['PHOTO_REF'],
                boot_receipt_sha256=b['BOOT_SHA'], builder_sha256=BUILDER_SHA,
                staged_evtx_or_etl=inventory['staged_evtx_or_etl'], config=config,
                events=[creation, discovery],
                early_failure_suffix=dict(call_rva='0x1ae6c', message_number=75,
                    message_guid=str(UUID(bytes_le=m.im[0x40fc:0x410c])), sink='EtwTraceMessage',
                    payload_arguments='NULL first variadic data pointer; no endpoint ID or HRESULT fields',
                    following_state_call_rva='0x1ae8a', following_state_argument=4),
                limits=[
                    'Static ARMNT code, schema and offline configuration checks; no live service trace, new boot or device operation.',
                    'The existing early-failure replay ends at the common caller boundary. It does not establish whether an enclosing creation wrapper later logs DeviceCreationFailure.',
                    'DeviceCreationFailure has cause-bearing fields, but only provider/level eligibility is established. No matching board event, active session, keyword admission or retained record is supplied.',
                    'EndpointFormatDiscoveryCompleted belongs to a different provider absent from this Audio autologger. Its checked invocation is later in the helper than GetDevice; it is not evidence of a completed early host selection.',
                    'No staged ETL/EVTX does not mean Windows created no runtime records. The photographed named query failed before enumeration.',
                    'WPP message 75 on the checked early-failure suffix supplies no endpoint or HRESULT payload. A message alone does not identify the board endpoint or the failing stage.',
                    'None of these observations demonstrates endpoint ACTIVE, CPU0-3 scheduling, a GK20A draw, or audible output.'
                ])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--verify', type=Path, help='Compare a saved host-only receipt')
    args = ap.parse_args()
    result = measure()
    if args.verify:
        eq(result, json.loads(args.verify.read_text()), 'repeated telemetry-scope measurement')
        print('PASS: packed stock DLL, exact field hives, two event schemas/writers and early failure WPP; no board trace.')
    else:
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
