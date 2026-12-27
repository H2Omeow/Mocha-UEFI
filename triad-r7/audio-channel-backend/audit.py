"""Verify this field candidate's named Event Log query path offline. No disk extraction."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
from uuid import UUID

sys.dont_write_bytecode = True
import capstone
import pefile

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / 'build/windows-triad-r7'
TRIAD = ROOT / 'triad-r7'
IMAGE = BUILD / 'ram-passive-cpu-mp-channel-1/mocha-triad-passive-cpu-mp-channel-1.img'
STOCK = BUILD / 'media/pe1/boot.wim'
IMAGE_SHA = '07d8a7bbfd6de3d1ec0172dac561866150d31f88289d7c2ffa73091859238f5b'
BOOT = TRIAD / '2026-12-05-passive-cpu-mp-channel-boot.json'
PHOTO = TRIAD / '2026-12-05-passive-cpu-mp-channel-history.json'
BOOT_SHA = 'a907a29fffe73e8282d6455de30af1d3d90e5b0e5b3f3b2c70e33ae21df4cc5d'
PHOTO_REF = '3dcf7adb818e4d4d4d253ac84f1b230c52177628211dbf1a08646384b94e9802'
WIM_SHA = '7b0ca63fdc05a3a7f91bb403c755189a7085f9fd543aa84a05da69e5010241a9'
MEMBERS = {
    'MochaTriad/AUSTATE.EXE': 'cb5b67f07d323a8384b13b87e037c2d094105c1fef1b46f9569fbdca22a2b3ce',
    'Windows/System32/wevtapi.dll': '07312104f4c2e238fcda8530a1bcc5327004392caaa64e1a9d83922813773b04',
    'Windows/System32/wevtsvc.dll': '4e7c1d750f76dc6ac07349e2e52f6e2e14d85297754798c864592b1a8ef7219e',
}
MININT = r'SYSTEM\CurrentControlSet\Control\MiniNT'
CHANNEL = 'Microsoft-Windows-Audio/Operational'
XPATH = "*[System[Provider[@Name='Microsoft-Windows-Audio'] and EventID=65 and Version=0]]"
EVEN6 = UUID('f6beaff7-1e19-4fbb-9f8f-b89e2018337c').bytes_le + struct.pack('<HH', 1, 0)


def eq(actual, expected, where):
    if actual != expected:
        raise ValueError(f'{where}: got {actual!r}, expected {expected!r}')


def field_volume(media):
    boot = json.loads(BOOT.read_bytes())
    photo = json.loads(PHOTO.read_bytes())
    same, host = photo['same_session'], boot['host_image']
    eq((same['boot_receipt'], same['boot_receipt_sha256'], media['sha'](BOOT)),
       (BOOT.name, BOOT_SHA, BOOT_SHA), 'photo receipt -> boot receipt')
    eq(photo['photo_refs'], [PHOTO_REF], 'field photo reference (receipt, not a second observation)')
    observed = photo['observed']
    keys = ('EventLog_service_state', 'channel_enabled', 'channel_file', 'channel_file_win32', 'EvtQuery_error',
            'event65', 'scanned', 'matched', 'shown', 'native_exit')
    eq(tuple(observed[k] for k in keys), (4, 1, 'ABSENT', 2, 50, 'QUERY_FAILED', 0, 0, 0, 21), 'field rows')
    eq(photo['reader_interpretation']['binary_sha256'], MEMBERS['MochaTriad/AUSTATE.EXE'], 'receipt reader pin')
    eq((TRIAD / host['path']).resolve(), IMAGE, 'boot receipt -> combined RAM path')
    eq((same['host_image_sha256'], host['sha256'], media['sha'](IMAGE)), (IMAGE_SHA,)*3, 'combined RAM SHA256')
    eq((host['bytes'], IMAGE.stat().st_size, boot['action']['exit_code']), (269520896, 269520896, 0), 'boot receipt')
    proof = IMAGE.with_name('verification.json')
    eq((TRIAD / host['media_audit']).resolve(), proof, 'boot receipt -> combined media receipt path')
    eq(media['sha'](proof), host['media_audit_sha256'], 'boot receipt -> combined media receipt SHA256')
    meta = json.loads(proof.read_bytes())
    offset = meta['layout']['disk_offset']
    eq((meta['image'], meta['sha256'], offset, meta['inherited_wim_sha256']),
       (IMAGE.name, IMAGE_SHA, 972800, WIM_SHA), 'combined media identity and GPT offset')
    print(f'23:22 field receipt: photo {PHOTO_REF} -> boot {BOOT_SHA} -> combined RAM; GPT offset {offset}.')
    return media['fat_volume'](IMAGE, offset)


def modules():
    if not STOCK.is_file():
        raise FileNotFoundError(f'Required stock PE1 reference WIM is missing: {STOCK}')
    media = runpy.run_path(str(ROOT / 'windows-desktop/touch-pe/media.py'))
    vol = field_volume(media)
    with os.fdopen(os.memfd_create('field-wim'), 'w+b') as wim:
        media['run']('mcopy', '-i', vol, '::/sources/boot.wim', '-', stdout=wim)
        wim.seek(0)
        eq(hashlib.file_digest(wim, 'sha256').hexdigest(), WIM_SHA, 'packed WIM SHA256')
        print(f'RAM {IMAGE_SHA}')
        print(f'WIM {WIM_SHA}')
        for name, digest in MEMBERS.items():
            data = subprocess.run(['7z', 'x', '-twim', '-so', f'/proc/self/fd/{wim.fileno()}', name],
                                  pass_fds=(wim.fileno(),), check=True, stdout=subprocess.PIPE).stdout
            eq(hashlib.sha256(data).hexdigest(), digest, name)
            print(f'{name} {digest}')
            if name.endswith('.dll'):
                eq(media['wim_file'](STOCK, name), data, 'stock PE1 byte comparison: ' + name)
                print('  retained stock PE1 member: identical')
            yield Module(data)


class Module:
    def __init__(self, raw):
        self.pe = pefile.PE(data=raw)
        eq(self.pe.FILE_HEADER.Machine, 0x1c4, 'ARMNT machine')
        self.base = self.pe.OPTIONAL_HEADER.ImageBase
        self.im = self.pe.get_memory_mapped_image()
        self.cs = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
        self.cs.detail = True
        tables = self.pe.DIRECTORY_ENTRY_IMPORT + getattr(self.pe, 'DIRECTORY_ENTRY_DELAY_IMPORT', [])
        self.imports = {i.address - self.base: i.name for d in tables for i in d.imports}

    def ptr(self, rva):
        return struct.unpack_from('<I', self.im, rva)[0] - self.base

    def ins(self, rva):
        return next(self.cs.disasm(self.im[rva:rva+4], rva, count=1))

    def literal(self, rva):
        i = self.ins(rva)
        eq(i.reg_name(i.operands[-1].mem.base), 'pc', f'literal at {rva:#x}')
        return self.ptr(((rva + 4) & ~3) + i.operands[-1].mem.disp)

    def check(self, entries):
        for row in entries.strip().splitlines():
            a, expected = row.strip().split(' ', 1)
            ins = self.ins(int(a, 16))
            eq(f'{ins.mnemonic} {ins.op_str}', expected, 'instruction RVA ' + a)

    def wide(self, rva, text):
        data = (text + '\0').encode('utf-16-le')
        eq(self.im[rva:rva+len(data)], data, f'UTF-16 at {rva:#x}')


def main():
    reader, api, svc = modules()
    reader.wide(0x425a, MININT)
    reader.wide(0x4dac, CHANNEL)
    reader.wide(0x4f04, XPATH)
    for rva, name in [(0x524c, b'RegOpenKeyExW'), (0x5324, b'EvtQuery'), (0x5294, b'GetLastError')]:
        eq(reader.imports[rva], name, 'reader import')
    reader.check('''
        2c90 movw r2, #0x524c
        2ca8 movw r1, #0x425a
        2cb0 blx ip
        2cb2 cmp r0, #0
        2cb4 bne #0x2c78
        15ba movs r0, #0
        15bc movw r3, #0x201
        15c0 movw r1, #0x4dac
        15c8 movw r2, #0x4f04
        15d0 bl #0x3470
        3470 movw ip, #0x5324
        15d6 beq.w #0x1810
        1810 movw r0, #0x5294
        181a blx r0''')
    print('Reader: MiniNT open guard; named EvtQuery(NULL, channel, Event65 XPath, 0x201); NULL -> GetLastError.')

    exports = {e.name: e.address & ~1 for e in api.pe.DIRECTORY_ENTRY_EXPORT.symbols}
    eq(exports[b'EvtQuery'], 0x19e10, 'EvtQuery export')
    api.check('''
        19e1e mov r5, r3
        19f1c str r5, [sp]
        19f1e bl #0x10318
        103cc add.w r1, r3, #0x18a
        103d2 bl #0x3362c
        3362c movw ip, #0xe024
        33630 movt ip, #0x1003
        33634 ldr.w pc, [ip]
        19fd6 blx r3''')
    eq(api.imports[0x3e024], b'NdrClientCall2', 'RPC thunk')
    eq(api.imports[api.literal(0x19fd0)], b'SetLastError', 'client error reporting')
    client_iface = api.ptr(api.literal(0x103c2))
    client_fmt = api.literal(0x103c6) + 0x18a
    for mod, iface in [(api, client_iface), (svc, 0x1c48)]:
        eq(mod.im[iface+4:iface+24], EVEN6, 'RPC interface UUID and version')
    info = svc.ptr(0x1c48 + 0x3c)
    op = struct.unpack_from('<H', api.im, client_fmt + 6)[0]
    eq(op, 5, 'client register-log-query opnum')
    off = struct.unpack_from('<H', svc.im, svc.ptr(info+12) + 2*op)[0]
    server_fmt = svc.ptr(info+8) + off
    eq(svc.im[server_fmt:server_fmt+22], api.im[client_fmt:client_fmt+22], 'client/service RPC procedure header')
    eq(svc.ptr(svc.ptr(info+4) + 4*op) & ~1, 0xa3af0, 'service opnum 5 routine')
    print('Client EvtQuery 0x19e10 -> NdrClientCall2; EVEN6 opnum 5 -> service 0xa3af0.')

    # Construction, startup and named query must refer to the same service instance.
    eq([svc.literal(x) for x in (0x980a8, 0x7bee6, 0xa3ba6)], [0x1225a4]*3, 'global service instance slot')
    svc.wide(svc.literal(0x987e4), MININT.replace('MiniNT', 'MiniNt'))
    eq(svc.imports[svc.literal(0x987e2)], b'RegOpenKeyExW', 'MiniNT probe')
    svc.check('''
        980a0 bl #0x983ac
        980aa str r0, [r3]
        983bc mov r5, r0
        983d8 movs r6, #0
        983e0 str r6, [r5, #0x28]
        7bee8 ldr r0, [r3]
        7beea bl #0x98610
        98640 mov r8, r0
        987f4 blx r4
        987fa mov r6, r0
        98848 cmp r6, #0
        9884a beq #0x988d6
        98864 bl #0x7f0cc
        9886e add.w r0, r8, #0x28
        98872 bl #0x81904
        81942 str r5, [r6]
        9890c ldr.w r0, [r8, #0x28]
        98910 cbz r0, #0x98916
        9891a movs r3, #1
        9891c str.w r3, [r8, #0x1c]''')
    print('Startup: backend +0x28 starts NULL; successful MiniNT probe skips 0x9884c..0x988d5; ready state still set.')

    svc.check('''
        a3ba8 ldr r0, [r3]
        a3bc0 bl #0x9a8bc
        9a948 mov r0, r6
        9a952 bl #0x99d20
        99d42 strd r0, r3, [r7, #0x1c]
        99e22 tst.w sb, #1
        99e26 bne #0x99e90
        99ec2 ldr r0, [r7, #0x1c]
        99ec4 bl #0x7ccfc
        99ed2 bl #0x80504
        7cd04 ldr r3, [r0, #0x28]
        7cd06 cbnz r3, #0x7cd20
        7cd20 ldr r0, [r0, #0x28]
        7cd3c movw r3, #0x12f
        7cd40 movs r1, #0x32
        7cd42 bl #0x7ab00
        7ab0e str r1, [r0, #8]
        7cd4a bl #0xfa2c8
        fa2c8 movw ip, #0x8568
        fa2cc movt ip, #0x1012
        fa2d0 ldr.w pc, [ip]''')
    eq(svc.imports[0x128568], b'_CxxThrowException', 'service throw thunk')
    eq(svc.pe.get_string_at_rva(svc.literal(0x7cd38)), br'onecore\admin\wmi\events\service\service.h', 'source marker')
    print('Named branch: 0x99ec4 requires +0x28 before lookup 0x99ed2. NULL -> service.h:303, error 50 -> throw.')
    print('PASS: exact packed-build static path, not an on-device execution trace or an endpoint cause.')


if __name__ == '__main__':
    main()
