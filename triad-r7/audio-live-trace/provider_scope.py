#!/usr/bin/python3 -B
"""Check the two EndpointBuilder event gates in the December 9 field image. Host files only."""
import hashlib
import json
from pathlib import Path
import runpy
import struct
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
TRI = Path(__file__).resolve().parent.parent
ROOT = TRI.parent
FIELD = TRI / '2026-12-09-audio-live-1-field.json'
IMAGE_SHA = '95a10beb0191a88a612728b3847c22c90784f9a116efc8ad4de3fa10cf305d89'
WIM_SHA = '2c1094ebb5de29f41d0a6f1c9472d25c914c5819ba89236897bf7b7aab768100'
DLL_SHA = '0bdcec6adf59e367db2fcd578c7db91e93972cde4493b86334c798c8a8e67f48'
MEMBER = 'Windows/System32/AudioEndpointBuilder.dll'
PROVIDER = '0e7e8596-d648-5c94-adbd-3d780faa58e8'


def field_dll():
    media = runpy.run_path(str(ROOT / 'windows-desktop/touch-pe/media.py'))
    field = json.loads(FIELD.read_bytes())
    session = field['same_session']
    boot = TRI / session['boot_receipt']
    host = json.loads(boot.read_bytes())['host_image']
    image = (TRI / host['path']).resolve(strict=True)
    receipt = (TRI / host['media_audit']).resolve(strict=True)
    report = json.loads(receipt.read_bytes())
    media['require'](media['sha'](boot) == session['boot_receipt_sha256'] and
                     media['sha'](receipt) == host['media_audit_sha256'] and
                     media['sha'](image) == session['host_image_sha256'] == host['sha256'] == report['sha256'] == IMAGE_SHA and
                     session['wim_sha256'] == report['wim_sha256'] == WIM_SHA and
                     field['preboot_readback']['member_sha256'][MEMBER] == DLL_SHA, 'Wrong field image or receipt chain')
    with TemporaryDirectory(prefix='mocha-field-event-scope-', dir='/var/tmp') as tmp:
        wim = Path(tmp) / 'field.wim'
        media['copy_wim'](media['fat_volume'](image, report['layout']['disk_offset']), wim)
        media['require'](media['sha'](wim) == WIM_SHA, 'Wrong extracted field WIM')
        raw = media['wim_file'](wim, MEMBER)
    media['require'](hashlib.sha256(raw).hexdigest() == DLL_SHA, 'Wrong packed EndpointBuilder')
    return raw


def measure():
    audit = runpy.run_path(str(TRI / 'audio-channel-backend/audit.py'))
    scope = runpy.run_path(str(TRI / 'audio-channel-backend/trace_scope.py'))
    m = audit['Module'](field_dll())
    eq = audit['eq']
    provider = scope['provider'](m, 0x633c0, PROVIDER, 'Microsoft.Windows.Audio.EndpointBuilder')
    failure = scope['event'](m, 0xf04e, 'DeviceCreationFailure', [
        ('HResult', 7, 15), ('endpointInstanceId', 1, 0), ('endpointId', 1, 0), ('HWID', 1, 0)
    ], 3, 0x0000400000000000)
    identity = ['endpointInstanceId', 'HWID', 'DeviceInstanceId', 'BusEnumeratorName', 'EndpointDevnodeId',
                'DeviceFormFactor', 'JackSubType', 'endpointID']
    info = scope['event'](m, 0xef96, 'DeviceInfo', [(name, 1, 0) for name in identity] + [
        ('IsBluetooth', 4, 3), ('ContainerId', 15, 0), ('Flow', 4, 0)
    ], 4, 0x0000800000000000)

    # The fifth through eighth arguments to SwDeviceCreate are on the stack.
    # The sixth is this Thumb callback. r1 is its creation-result HRESULT.
    eq(m.base, 0x10000000, 'image base for MOV32T literals')
    eq(m.imports[0x693cc], b'SwDeviceCreate', 'callback registration import')
    m.check('''
        1e4a2 movw r2, #0x7881
        1e4a6 movt r2, #0x1001
        1e4b6 str r2, [sp, #4]
        1e4be bl #0x2ada0
        2ada0 movw ip, #0x93cc
        2ada4 movt ip, #0x1006
        2ada8 ldr.w pc, [ip]
        17894 mov r4, r1
        1789e cmp r4, #0
        178a0 bne.w #0x179de
        17966 bl #0x1de08
        17976 mov r4, r0
        179c4 cbz r4, #0x17a34
        179d0 mov r2, r4
        179d4 bl #0x3ad70
        17a12 mov r2, r4
        17a16 bl #0x3ad70
        1e0b6 ldr r3, [pc, #0xd0]
        1e0b8 cmp r6, r3
        1e0ba bne #0x1e0c0
        1e0bc movs r6, #0
        1e0be b #0x1e0c4
        1e0c0 cmp r6, #0
        1e0c2 blt #0x1e0d0
        1e0cc bl #0x17a64''')
    eq(struct.unpack_from('<I', m.im, ((0x1e0b6 + 4) & ~3) + 0xd0)[0], 0x80070490,
       'locally normalized status at the DeviceInfo gate')

    # Both writers select their own keyword and pass their metadata to the
    # same EtwEventWriteTransfer wrapper with the very same provider handle.
    eq((m.literal(0x3adea), m.literal(0x3ae4e)), (0x633c0, 0xf04e), 'failure writer literals')
    eq(m.imports[m.literal(0x350c4)], b'EtwEventWriteTransfer', 'common event sink')
    m.check('''
        3adea ldr r4, [pc, #0xc4]
        3adec ldr r3, [r4]
        3adee cmp r3, #3
        3adf0 bls #0x3ae58
        3adf2 mov.w r3, #0x4000
        3adf6 movs r2, #0
        3adf8 mov r0, r4
        3adfa bl #0x35034
        3adfe cbz r0, #0x3ae58
        3ae4e ldr r3, [pc, #0x58]
        3ae50 mov r0, r4
        3ae52 adds r1, r3, #1
        3ae54 bl #0x3506c
        17c40 movw r4, #0x33c0
        17c44 movt r4, #0x1006
        17c48 ldr r3, [r4]
        17c4a cmp r3, #4
        17c4c bls.w #0x17d5c
        17c50 mov.w r3, #0x8000
        17c54 movs r2, #0
        17c56 mov r0, r4
        17c58 bl #0x35034
        17c5c cmp r0, #0
        17c5e beq #0x17d5c
        17d4c movw r3, #0xef96
        17d50 movt r3, #0x1000
        17d54 mov r0, r4
        17d56 adds r1, r3, #1
        17d58 bl #0x3506c
        350c0 ldrd r0, r1, [r4, #0x18]
        350c8 ldr r4, [r4]
        350d0 blx r4''')
    return dict(image_sha256=IMAGE_SHA, wim_sha256=WIM_SHA, builder_sha256=DLL_SHA, provider=provider['guid'],
                events=[dict(name=e['name'], level=e['level'], keyword=e['keyword'], fields=[f['name'] for f in e['fields']])
                        for e in (failure, info)], callback='0x17880', failure_calls=['0x179d4', '0x17a16'],
                device_info_helper_call='0x1e0cc', device_info_write='0x17d58', locally_normalized='0x80070490',
                device_info_path='Zero callback result and nonnegative local status on the checked path.',
                scope='Static gates only. The DeviceInfo payload carries identity. Raw DeviceState and its first writer are outside the payload.')


if __name__ == '__main__':
    print(json.dumps(measure(), ensure_ascii=True))
