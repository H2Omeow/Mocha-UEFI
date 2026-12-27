#!/usr/bin/python3
"""Verify the native ARM32 CPU-level/revision path in the final passive 15035 image."""
import argparse
import hashlib
import json
import runpy
import struct
import sys

sys.dont_write_bytecode = True
from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
from providers import field, IMG_SHA, PHOTO, ROOT, require
from replay import export, kernel_reply, NATIVE, slot, win32

# RVAs, not runtime VAs; a low Thumb tag is omitted from instruction addresses.
SITES = {
    'kernel32.dll': [(0x1246a, 'b.w #0x5a0a8'), (0x5a0a8, 'movw ip, #0x2c98'),
                     (0x5a0ac, 'movt ip, #0x6897'), (0x5a0b0, 'ldr.w pc, [ip]')],
    'kernelbase.dll': [(0xf5ad6, 'movs r2, #0x2c'), (0xf5ada, 'movs r0, #0'), (0xf5adc, 'blx r4'),
                       (0xf5ae6, 'movs r2, #0xc'), (0xf5aec, 'movs r0, #1'), (0xf5aee, 'blx r4'),
                       (0xf5afa, 'bl #0xe2b1c'), (0xe2b52, 'ldrh r3, [r5, #2]'),
                       (0xe2b54, 'strh r3, [r4, #0x20]'), (0xe2b56, 'ldrh r3, [r5, #4]'),
                       (0xe2b58, 'strh r3, [r4, #0x22]'), (0xe2b70, 'bl #0xe2b90'),
                       (0xe2b76, 'cmp r0, r3'), (0xe2b78, 'blo #0xe2b7e'),
                       (0xe2b7e, 'strh r7, [r4, #0x20]'), (0xe2b80, 'strh r7, [r4, #0x22]')],
    'ntdll.dll': [(0x212d0, 'mov.w ip, #0x36'), (0x212d4, 'svc #1'), (0x212d6, 'bx lr')],
    'ntoskrnl.exe': [
        (0x27d00a, 'ldr r5, [r4, #0x4c]'), (0x27d00c, 'sub.w r0, r5, #0x580'),
        (0x27d010, 'mcr p15, #0, r0, c13, c0, #4'), (0x27d058, 'bl #0x27e27c'),
        (0x27e28e, 'mrc p15, #0, r3, c13, c0, #4'), (0x27e292, 'bfc r3, #0, #0xc'),
        (0x27e296, 'add.w r5, r3, #0x580'), (0x27e36e, 'mov r0, r5'), (0x27e370, 'bl #0x27e98c'),
        (0x27e99c, 'mov r6, r0'), (0x27e9a2, 'mrc p15, #0, sb, c0, c0, #0'),
        (0x27e9aa, 'mov.w r1, #0xf0000'), (0x27e9b2, 'cmp r3, r1'),
        (0x27ed04, 'ubfx r3, sb, #4, #0xc'), (0x27ed08, 'strh.w r3, [r6, #0x3c0]'),
        (0x27ed0c, 'ubfx r2, sb, #0x14, #4'), (0x27ed10, 'and r3, sb, #0xf'),
        (0x27ed14, 'orr.w r3, r3, r2, lsl #8'), (0x27ed18, 'strh.w r3, [r6, #0x3c2]'),
        (0x27d096, 'ldr r0, [r5, #0x14]'), (0x27d098, 'str r0, [sp]'),
        (0x27d0a4, 'mov r3, r5'), (0x27d0a6, 'bl #0x27d940'), (0x27d950, 'mov r4, r3'),
        (0x27d97a, 'ldr r5, [r7, #0x50]'), (0x27d9e2, 'cmp r5, #0'), (0x27d9e4, 'bne #0x27daa6'),
        (0x27d9f0, 'ldrh.w r3, [r4, #0x3c0]'), (0x27d9f4, 'strh.w r3, [sb, #0x98]'),
        (0x27d9f8, 'ldrh.w r3, [r4, #0x3c2]'), (0x27d9fc, 'strh.w r3, [sb, #0x24c]'),
        (0x23f3c, 'mov.w ip, #0x36'), (0x29ca7a, 'bl #0x29cab8'), (0x29cfc4, 'tbh [pc, r4, lsl #1]'),
        (0x29d188, 'cmp.w lr, #0xc'), (0x29d1a2, 'bl #0xa9df0'),
        (0xa9e06, 'ldrh r3, [r4]'), (0xa9e08, 'strh r3, [r6, #2]'),
        (0xa9e0a, 'ldrh.w r3, [r4, #0x1b4]'), (0xa9e0e, 'strh r3, [r6, #4]')],
}


def static(p, trace):
    d = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    for name, sites in SITES.items():
        for rva, expected in sites:
            op = next(d.disasm(p[name].get_data(rva, 4), rva, count=1))
            asm = op.mnemonic + ' ' + op.op_str
            require(asm == expected, f'{name}+{rva:x}: {asm} != {expected}')
            if trace:
                print(f'{name:14s} +{rva:06x} {op.bytes.hex():8s} {asm}')
    nt, kb = p['ntoskrnl.exe'], p['kernelbase.dll']
    slot(p['mochacompute.exe'], 'GetNativeSystemInfo', 'kernel32.dll', 0x392c)
    export(p['kernel32.dll'], 'GetNativeSystemInfo', 0x12460)
    export(p['ntdll.dll'], 'NtQuerySystemInformation', 0x212d0)
    export(nt, 'NtQuerySystemInformation', 0x29ca44)
    export(nt, 'ZwQuerySystemInformation', 0x23f3c)
    export(kb, 'GetProcessVersion', 0xe2b90)
    api = runpy.run_path(str(ROOT / 'cpu-gpu-check/build.py'))['schema_v6'](p['apisetschema.dll'])
    require(api['api-ms-win-core-sysinfo-l1-2'] == api['api-ms-win-core-sysinfo-l1-2-3'] == {'': 'kernelbase.dll'},
            'different staged sysinfo API-set contract host')
    base = nt.OPTIONAL_HEADER.ImageBase
    require(nt.get_dword_at_rva(0x27198 + 0x36 * 4) == export(nt, 'NtQuerySystemInformation', 0x29ca44),
            'different service-table input slot')
    require(0x29cfc8 + 2 * nt.get_word_at_rva(0x29cfca) == 0x29d188, 'class-1 dispatch mismatch')
    pub = nt.get_dword_at_rva(0x27db60) - base  # literal used by ldr.w sb at 0x27d9ec
    read = nt.get_dword_at_rva(0xa9e30) - base
    require((pub + 0x98, pub + 0x24c) == (read, read + 0x1b4) == (0x26ad18, 0x26aecc),
            'kernel publisher/reader do not address the same two halfwords')
    require(kb.get_dword_at_rva(0xf5b08) == 0x1017e920 and kb.get_dword_at_rva(0xe2b84) == 0x30033,
            'different native query import or compatibility threshold')


def verify(trace=False):
    p = field()
    static(p, trace)
    raw = PHOTO.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == '97d61e4538049911a25232efc8938f8260a0b3d3ffee4e93e8297ea9025a58f4',
            'different field transcription')
    screen = json.loads(raw)
    photo = screen['cpu_inventory']
    photo_pair = photo['native_level'], int(photo['native_revision'], 16)
    require(screen['transport']['host_image_sha256'] == IMG_SHA and photo_pair == (3087, 0x0303), 'field pairing')
    nt = p['ntoskrnl.exe']
    header = p['mochacompute.exe'].OPTIONAL_HEADER
    v = (header.MajorSubsystemVersion << 16) | header.MinorSubsystemVersion
    require(v == 0x60002, 'different reader PE subsystem version')
    cases = [('photo-compatible', 0x413fc0f3, photo_pair), ('unmodified emulator MIDR', NATIVE, (3087, 0x0201)),
             ('part changed', 0x413fc093, (3081, 0x0303)), ('variant changed', 0x414fc0f3, (3087, 0x0403)),
             ('revision changed', 0x413fc0f7, (3087, 0x0307)), ('implementer changed', 0x513fc0f3, photo_pair)]
    first = None
    for name, midr, expected in cases:
        query, derived = kernel_reply(nt, midr)
        out = win32(p, query, process_version=v)
        require(out == derived == expected, name)
        if first is None:
            first = query
        print(f'{name:24s} MIDR=0x{midr:08x} -> level={out[0]} revision=0x{out[1]:04x}')
    old = 0x1234, 0x5678
    cached, _ = kernel_reply(nt, 0x413fc0f3, preexisting=old, nonzero_index=True)
    require(win32(p, cached, process_version=v) == old, 'nonzero-index branch must leave the cached pair alone')
    require(win32(p, first, process_version=0x30032) == (0, 0) and
            win32(p, first, process_version=0x30033) == photo_pair, 'compatibility boundary')
    kernel_reply(nt, 0x413fc0f3, short=True)
    for cls in (0, 1):
        win32(p, first, process_version=v, fail_class=cls)
    print('PASS: final ARM 15035 WIM; 6 MIDRs, cached-value control, version cutoff, short class 1, two query failures.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trace', action='store_true', help='print bytes, RVAs and disassembly of checked sites')
    verify(parser.parse_args().trace)
