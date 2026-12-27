#!/usr/bin/python3
"""Fixed, read-only audio compatibility checks for the held ARMNT 15035 image. No guest execution."""
import hashlib
from pathlib import Path
import runpy
import struct
import uuid
from zipfile import ZipFile

import capstone
import pefile

HERE = Path(__file__).resolve().parent
KIT = runpy.run_path(str(HERE.parent / 'audio-provider-audit/verify.py'))
BASE = KIT['ROOT'] / 'build/windows-avwifi-15035-r6-delta'
HDA = 'DriverStore/FileRepository/hdaudio.inf_arm_dbfbecdb8835e0bb/HdAudio.sys'
PINS = {
    'drivers/portcls.sys': 'da9a74834684aadd9e46b575cf4364278fb8b151b8cd87db529407cfbd4297ae',
    'drivers/ks.sys': '89318df02c90546d55e9cb3dc03629f053c6034f6594895ecaf0a74a2cb00b9f',
    HDA: 'd1e858c3a62929ad451e9ffaaac85e61d27e60f03cc2f971b9a6f9ed94047185',
    'AudioEndpointBuilder.dll': '0bdcec6adf59e367db2fcd578c7db91e93972cde4493b86334c798c8a8e67f48',
    'MMDevAPI.dll': 'ee1d4210077c5c624668c3902fe2ab4e407c9e450ce88cc7f6a2e67097611257',
    'ntdll.dll': 'ee643e57276488af242de4f88a5f0098f0d2ed92f27319a493af249ca912f64b',
    'KernelBase.dll': '589f5f16db4158485ac7569b5786ab27f7df2d5c5b85c1234c077760e7e0814b',
    'MochaAud.sys': '69cf582bc674a4eb300e8fc21f48067aa5fb93f8efed364f787e62a17f78d07d',
}
PIN = '8c134960-51ad-11cf-878a-94f801c10000'
INTF = '1a8766a0-62ce-11cf-a5d6-28db04c10000'
MED = '4747b320-62ce-11cf-a5d6-28db04c10000'
CATEGORY = '6994ad04-93ef-11d0-a3cc-00a0c9223196'
TRIPLE = ('73647561-0000-0010-8000-00aa00389b71', '00000001-0000-0010-8000-00aa00389b71',
          '05589f81-c356-11ce-bf01-00aa0055595a')
PRIVATE = '00bf79d8-20f2-4b3d-a648-d633308ccfe9'
FORMAT = '3cb4a69d-bb6f-4d2b-95b7-452d2c155db5'


def eq(actual, expected, at):
    if actual != expected:
        raise ValueError(f'{at}: expected {expected!r}, got {actual!r}')


class Image:
    def __init__(self, name, raw=None):
        stock = raw is None
        if stock:
            raw = KIT['wim']('extract', KIT['PE'], '/Windows/System32/' + name, '--no-globs', '--to-stdout')
        eq(hashlib.sha256(raw).hexdigest(), PINS[name], name + ' SHA256')
        with pefile.PE(data=raw) as p:
            eq((p.FILE_HEADER.Machine, p.OPTIONAL_HEADER.Magic), (0x1c4, 0x10b), name + ' ARMNT PE32')
            if stock:
                v = p.VS_FIXEDFILEINFO[0]
                eq((v.FileVersionMS, v.FileVersionLS), (10 << 16, 15035 << 16), name + ' file version')
            self.base = p.OPTIONAL_HEADER.ImageBase
            self.im = p.get_memory_mapped_image()
            self.imports = {i.address - self.base: i.name for m in getattr(p, 'DIRECTORY_ENTRY_IMPORT', []) for i in m.imports}
            self.exports = {i.name: i.address & ~1 for i in getattr(getattr(p, 'DIRECTORY_ENTRY_EXPORT', None), 'symbols', [])}
        self.thumb = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
        self.name = name

    def words(self, rva, n=1):
        return struct.unpack_from('<%dI' % n, self.im, rva)

    def pointer(self, rva):
        return self.words(rva)[0] - self.base

    def guid(self, rva):
        return str(uuid.UUID(bytes_le=self.im[rva:rva+16]))

    def seq(self, rva, text):
        expected = text.split('; ')
        ins = self.thumb.disasm_lite(self.im[rva:rva+4*len(expected)], rva, count=len(expected))
        eq([op + ' ' + args for _, _, op, args in ins], expected, f'{self.name} RVA {rva:x}')

    def literal(self, rva):
        _, _, op, args = next(self.thumb.disasm_lite(self.im[rva:rva+4], rva, count=1))
        if not op.startswith('ldr') or '[pc, #' not in args:
            raise ValueError(f'{self.name} RVA {rva:x}: expected a literal load')
        return self.words(((rva+4) & ~3) + int(args.split('#')[1].split(']')[0], 0))[0]


def signed():
    rawmap = (BASE / 'signed-replay/companions/MochaAud.map').read_bytes()
    eq(hashlib.sha256(rawmap).hexdigest(), 'ef0164fc182f95382217f6844c22687f183ddb8c97ac3d111e18409d9e565671', 'map')
    syms = {bits[1]: int(bits[2], 16) for row in rawmap.decode('ascii').splitlines() if
            len(bits := row.split()) >= 4 and bits[1] in ('?WaveFilter@@3UPCFILTER_DESCRIPTOR@@A', '?ProposeFormat@@YAJPAU_PCPROPERTY_REQUEST@@@Z')}
    with ZipFile(BASE / 'r6-avwifi-8e2ed51f-r1/Mocha-R6-AVWiFi-Update.zip') as z:
        d = Image('MochaAud.sys', z.read('drivers/audio/MochaAud.sys'))
    f = d.words(syms['?WaveFilter@@3UPCFILTER_DESCRIPTOR@@A'] - d.base, 12)
    eq(f[2:4], (64, 2), 'PCPIN_DESCRIPTOR stride and pin count')
    host = d.words(f[4] - d.base, 16)
    eq(host[:9], (1, 1, 0, 0, 0, 0, 0, 0, 1), 'pin 0 instances, automation, interfaces/mediums, range count')
    eq((host[10:12], d.guid(host[12]-d.base)), ((1, 1), CATEGORY), 'IN, SINK, KSCATEGORY_AUDIO')
    r = d.pointer(host[9]-d.base)
    eq(d.words(r, 4), (88, 0, 0, 0), 'KSDATARANGE_AUDIO header')
    triple = tuple(d.guid(r+i) for i in (16, 32, 48))
    eq(triple, TRIPLE, 'single declared AUDIO/PCM/WAVEFORMATEX range')
    t = d.words(f[1]-d.base, 3)
    eq(t[:2], (16, 1), 'WaveFilter property items')
    prop, num, flags, func = d.words(t[2]-d.base, 4)
    eq((d.guid(prop-d.base), num, flags, func & ~1), (PIN, 14, 0x202, syms['?ProposeFormat@@YAJPAU_PCPROPERTY_REQUEST@@@Z']), 'signed SET registration')
    d.seq(0x22be, 'cbnz r3, #0x22e4; ldr r2, [r0, #0x20]; cbz r2, #0x22e0; ldr r1, [r0, #0x1c]; cmp r1, #0x40')
    d.seq(0x22ca, 'ldr r3, [r2]; cmp r3, r1; bhi #0x22e0; mov r0, r2; bl #0x2348; cbz r0, #0x22dc')
    d.seq(0x2350, 'ldr r3, [r4]; cmp r3, #0x50; blo #0x23f2')
    d.seq(0x23f2, 'movs r0, #0; pop {r4, pc}')
    eq(d.literal(0x22dc), 0xc0000272, 'host 64-byte proposal NO_MATCH')
    print('Signed render 0: IN/SINK, empty Interface/Medium pairs; AUDIO/PCM/WAVEFORMATEX. Pin-set SET 14, FormatSize 64 < 80 -> STATUS_NO_MATCH.')
    return triple


def defaults():
    p, k = Image('drivers/portcls.sys'), Image('drivers/ks.sys')
    eq(p.guid(p.literal(0x23b38)-p.base), '0f9fc4d6-6061-4f3c-b1fc-075e35f7960a', 'IMiniportWaveRT')
    p.seq(0x23bb6, 'ldr r3, [r5, #0x70]; add.w r1, r5, #0x90; mov r0, r3; ldr r3, [r3]; ldr r3, [r3, #0xc]; blx r3')
    p.seq(0x23be0, 'ldr.w r0, [r5, #0x90]')
    i = p.literal(0x23bf6)-p.base
    p.seq(0x23bfc, 'str r3, [sp]; movs r3, #1; bl #0x23de0')
    p.seq(0x23de0, 'push.w {r4, r5, r6, r7, r8, sb, sl, fp, lr}; add.w fp, sp, #0x1c; sub sp, #0x1c; mov r7, r0; ldr r0, [r7, #0xc]; str r3, [sp, #0x14]')
    p.seq(0x2411e, 'add.w r4, sb, #0x10; ldm r4!, {r0, r1, r2, r3}; stm.w r8, {r0, r1, r2, r3}')
    p.seq(0x24134, 'ldr.w r2, [r8, #0xc]; cbnz r2, #0x2414c; movs r3, #1; str.w r3, [r8, #8]; movw r3, #0x9958; movt r3, #2; str.w r3, [r8, #0xc]')
    p.seq(0x2415c, 'ldr.w r3, [r8, #0x1c]; tst.w r3, #3; bne #0x241ec')
    p.seq(0x241ec, 'ldr.w r3, [r8, #4]; cmp r3, #0; bne #0x24166; ldr r3, [sp, #0x14]; str.w r3, [r8]; ldr r3, [sp, #0x40]; str.w r3, [r8, #4]')
    eq((p.guid(i), p.words(i+16, 2), p.guid(0x29958-p.base), p.words(0x29968-p.base, 2)), (INTF, (1, 0), MED, (0, 0)), 'WaveRT default KSIDENTIFIERs')
    eq(p.guid(p.pointer(0x19264)), PIN, 'WaveRT standard pin property table')
    for prop, field, target in ((5, 0, 0x16b90), (6, 8, 0x16b9e)):
        item = p.pointer(0x1926c) + prop*40
        eq(p.words(item, 4), (prop, p.base+0x1dad9, 32, 0), 'standard pin property entry')
        eq(struct.unpack_from('<H', p.im, 0x1db1e + 2*prop)[0]*2+0x1db1e, 0x1db38, 'PortCls delegate')
        eq(struct.unpack_from('<H', k.im, 0x16800 + 2*(prop-1))[0]*2+0x16800, target, 'KS switch')
        k.seq(target, 'ldr r1, [r5%s]; mov r0, r8; cmp r1, #0' % (', #8' if field else ''))
    p.seq(0x1dae2, 'b.w #0x1dae8')
    eq(p.imports[0x1537c], b'KsPinPropertyHandler', 'KS import')
    p.seq(0x1db3a, 'movw r4, #0x537c; movt r4, #2')
    eq(k.exports[b'KsPinPropertyHandler'], 0x16798, 'KS export')
    k.seq(0x1b40e, 'ldr r3, [r5, #4]; movs r2, #0x18; bl #0x211e8')
    k.seq(0x1b432, 'ldr r3, [r5, #0xc]; movs r2, #0x18; bl #0x211e8')
    k.seq(0x2123a, 'add.w r6, r4, #8; cmp r0, r6; strd r6, r1, [r3]')
    eq((k.guid(0x44580), k.words(0x44590, 2)), (INTF, (0, 0)), 'generic KS zero-count fallback (not taken)')
    print('WaveRT property GETs 5/6: one Standard LOOPED_STREAMING (1), one Standard DEVIO (0), flags 0, 32-byte list each. Not ordinary STREAMING (0).')
    h = Image(HDA)
    eq(h.guid(h.literal(0x247e2)-h.base), 'cc9be57a-eb9e-42b4-94fc-0cad3dbce7fa', 'inbox CLSID_PortWaveRT')
    eq(h.imports[h.literal(0x247e0)-h.base], b'PcNewPort', 'inbox audio port creation')
    h.seq(0x134a8, 'movs r0, #1; movs r1, #0; strd r0, r0, [r4]; strd r0, r1, [r4, #8]; strd r1, r1, [r4, #0x10]; strd r1, r1, [r4, #0x18]')
    h.seq(0x134fe, 'str r0, [r4, #0x28]; strd r0, r3, [r4, #0x2c]')
    eq(h.guid(h.literal(0x134fc)-h.base), CATEGORY, 'inbox IN/SINK pin category')
    print('Comparison: held Microsoft HDAudio WaveRT driver constructs an IN/SINK/AUDIO pin with the same 0/NULL pairs.')


def consumer(triple):
    a, m = Image('AudioEndpointBuilder.dll'), Image('MMDevAPI.dll')
    eq((a.guid(0x2ea4), m.guid(0x3030)), (PRIVATE, PRIVATE), 'builder to MMDevAPI interface')
    a.seq(0x1b7c0, 'movw r1, #0x2ea4; movt r1, #0x1000; mov r0, r6; movs r2, #1; movs r3, #0; blx r5')
    a.seq(0x1b818, 'ldr r1, [r7, #0x38]; str.w sl, [sp]; bl #0x19abc')
    a.seq(0x19bda, 'adds.w r1, r7, #0x38; movs r2, #0x40; movs r3, #0; blx r5')
    eq(a.words(0xe47c)[0] & 0xffff, 1, 'first wave tag')
    pcm = struct.pack('<I', 1) + a.im[0xe0ec:0xe0f8]
    eq((a.guid(0xe558), str(uuid.UUID(bytes_le=pcm)), a.guid(0xe548)), triple, 'builder PCM triple == signed host range')
    eq((m.literal(0xfff0)-m.base, m.literal(0x10056)-m.base, m.pointer(0x1244+12)), (0x3030, 0x1244, 0x148d1), 'private method link')
    m.seq(0x14912, 'bl #0x14930'); m.seq(0x149b4, 'cmp r3, #1; bne.w #0x2c908')
    m.seq(0x14a36, 'bl #0x10520'); m.seq(0x14a82, 'bl #0x11b34')
    eq((m.literal(0x10528)-m.base, m.pointer(0x1294), m.pointer(0x1298)), (0x1294, 0x106b1, 0x256b1), 'route predicate and result vtable')
    m.seq(0x10712, 'bl #0x10564'); m.seq(0x256b6, 'ldr r0, [r0, #8]')
    m.seq(0x121f8, 'ldr r4, [r3, #4]; mov r0, r4; blx r2; mov r0, r5; blx r4; cmp r0, #0; bne.w #0x127f8')
    m.seq(0x1f506, 'movs r3, #7; mov r1, sb; str r4, [sp, #4]; bl #0x202f0')
    m.seq(0x1f52a, 'movs r3, #2; mov r1, sb; str r4, [sp, #4]; bl #0x202f0')
    m.seq(0x1f606, 'adds.w r0, r7, #0x18; str.w r3, [r6, #0x88]; bl #0x22fd4')
    m.seq(0x22fe4, 'ldr r3, [r5, #0x1c]; cmp r3, #1; beq #0x23000; cmp r3, #2; beq #0x23000; cmp r3, #3; beq #0x23000')
    m.seq(0x23000, 'movs r3, #3; b #0x22ff8')
    eq(m.guid(m.literal(0x10594)-m.base), '9c2c4058-23f5-41de-877a-df3af236a09e', 'IConnector')
    m.seq(0x105be, 'ldr r3, [r7, #8]; cmp r3, #3; beq #0x105ca')
    eq(m.guid(m.literal(0x105d6)-m.base), FORMAT, 'IPart::Activate(IKsFormatSupport)')
    m.seq(0x105fc, 'ldr r5, [r3, #0xc]'); m.seq(0x10608, 'mov r1, r8; mov r2, r6; add.w r3, sl, #8; blx r5')
    eq((m.literal(0x22f7c)-m.base, m.pointer(0x1690+12)), (0x1690, 0x22861), 'local IKsFormatSupport::IsFormatSupported')
    print('Connector test: COMMUNICATION 1/2/3 -> Software_IO (3); IConnector::GetType must be 3, then IKsFormatSupport::IsFormatSupported.')
    m.seq(0x2288c, 'bl #0x22c30; mov r4, r0; cmp r4, #0; beq #0x22928')
    eq(m.guid(m.literal(0x22c3a)-m.base), PIN, 'proposal property set')
    m.seq(0x22c4a, 'movs r3, #0xe; str r3, [sp, #0x28]; movs r3, #2; str r3, [sp, #0x2c]')
    m.seq(0x22c62, 'movs r3, #0x20; add r2, sp, #0x18; str r1, [sp]; bl #0x1fdcc')
    eq((m.literal(0x1fdea), m.imports[0x4d0cc], m.imports[0x4d090], m.literal(0x209e4)), (0x2f0003, b'DeviceIoControl', b'GetLastError', 0x80070000), 'normal Win32 KS status path')
    m.seq(0x209e6, 'uxth r2, r0; orr.w r5, r2, r3')
    eq((m.literal(0x22896), m.literal(0x2289e)), (0x80070491, 0x800705aa), 'terminal FALSE HRESULTs')
    m.seq(0x2289a, 'cmp r4, r8; beq #0x22936; ldr r3, [pc, #0xb0]; cmp r4, r3; beq #0x22936; movs r3, #0; mov r2, r6; mov r1, r7; sub.w r0, sb, #0x14; str r5, [sp]; bl #0x229f8')
    m.seq(0x22936, 'str.w sl, [r5]; movs r4, #0; b #0x2290e')
    m.seq(0x2287e, 'mov sl, r0; str r0, [r5]'); m.seq(0x2286c, 'movs r0, #0')
    m.seq(0x22a12, 'bl #0x22958'); m.seq(0x22974, 'movs r3, #3; str r3, [sp, #0x28]; movs r3, #1; str r3, [sp, #0x2c]')
    for q in (0x22996, 0x229c6): m.seq(q, 'bl #0x1fdcc')
    for q in (0x22a3c, 0x22a4e, 0x22ab0): m.seq(q, 'bl #0x2837c')  # three GUID comparisons
    m.seq(0x22aba, 'ldr r3, [sp, #0xc]; cmp r3, #0x40; beq #0x22af8')
    m.seq(0x22af8, 'movs r3, #1; str r3, [r6]; b #0x22a7c')
    m.seq(0x228b6, 'cbnz r4, #0x228be; ldr r3, [r5]; cmp r3, #1; beq #0x2290e')
    m.seq(0x228d2, 'bl #0x23f08'); m.seq(0x23f1c, 'movs r3, #4; str r3, [r7, #0x10]; movs r2, #1')


def status():
    k = Image('KernelBase.dll')
    eq(k.exports[b'DeviceIoControl'], 0xe1a80, 'Win32 DeviceIoControl')
    k.seq(0xe1aa4, 'ldr r5, [r7, #0x34]; cmp r5, #0; beq #0xe1b38')  # synchronous call
    k.seq(0xe1b4c, 'movw r4, #0xe350; movt r4, #0x1017; b #0xe1b5e')
    eq(k.imports[0x17e350], b'NtDeviceIoControlFile', 'Win32 ordinary IOCTL path')
    k.seq(0xe1b8c, 'cmp r0, #0; blt #0xe1b9c')
    k.seq(0xe1bb0, 'bl #0xe1d48; movs r0, #0')
    k.seq(0xe1d50, 'movw r3, #0xe130; movt r3, #0x1017; ldr r2, [r3]; blx r2; movw r3, #0xe0cc; movt r3, #0x1017')
    eq((k.imports[0x17e130], k.imports[0x17e0cc]), (b'RtlNtStatusToDosError', b'RtlSetLastWin32Error'), 'Win32 failed property status')
    n = Image('ntdll.dll')
    eq(n.exports[b'RtlNtStatusToDosError'], 0x247b0, 'normal status translation export')
    n.seq(0x24810, 'movw r4, #0x11b; movw r5, #0x7d80; movt r5, #0x6a20')
    n.seq(0x24880, 'adds r2, r3, r6; movw r3, #0x8668; movt r3, #0x6a20; ldrh.w r1, [r3, r2, lsl #1]')
    for nt, wanted in ((0xc0000272, 0x491), (0xc00000bb, 0x32)):
        rows = [(base, width, off) for base, count, width, off in struct.iter_unpack('<IBBH', n.im[0x7d80:0x7d80+8*0x11c]) if base <= nt < base+count]
        eq(len(rows), 1, 'single matching status row')
        base, width, off = rows[0]
        eq(width, 1, 'one 16-bit translation unit')
        dos, = struct.unpack_from('<H', n.im, 0x8668+2*(off+nt-base))
        eq(dos, wanted, f'RtlNtStatusToDosError({nt:#x})')
        print(f'NTSTATUS {nt:#010x} -> Win32 {dos} -> HRESULT {0x80070000|dos:#010x}.')


if __name__ == '__main__':
    triple = signed()
    defaults()
    consumer(triple)
    status()
    print('Signed proposal NO_MATCH -> S_OK/FALSE, no range or intersection fallback. NOT_SUPPORTED -> range GET; given linked range and 64-byte PCM header -> S_OK/TRUE.')
    print('PASS: hash-pinned file/branch facts and conditional implications only. No live request, hardware test, media or driver write.')
