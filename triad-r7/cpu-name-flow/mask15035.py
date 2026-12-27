#!/usr/bin/python3 -B
"""Verify the order and guard of the 15035 ARM CPU-name mask. No target execution or hive writes."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile

import capstone
from capstone.arm import ARM_OP_MEM, ARM_REG_PC
import pefile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'windows-desktop/touch-pe'))
import media
from deploy_media import hive_node, hivex_module

KERNEL_SHA = '4d543dcdce34d2dbc110e7d9e3c579d19574b2c68bdc75a205df3c9e0f8756d1'
SYSTEM_SHA = 'de48d8407daeff55e7faeccf2e3694df47d089d73ca463d708e2c68f4341dd0d'
CPU = r'\Registry\Machine\Hardware\Description\System\CentralProcessor'
RESTRICTIONS = r'\Registry\Machine\SYSTEM\CurrentControlSet\Control\WMI\Restrictions'
IMAGES = {
    'pe1': ('718ad9c168f1756993665a41f25f6f14e1b4e21549359e0e13427976a63031cb',
            '51d4b423ac29b2a128248dee001813e587df6607d237d3339d335934d679e561'),
    'audio-host-path-2': ('79aba4c268166f93c5be8091edf71b562d126641827d1041c29a4df8a653e3ff',
                          '2d438ddbc45588db811ded12252c5c5f40806c37a7ed8ce62e6b422304388d48'),
    'cpu-identity-console-1': ('8bef76116173e3aa9d299a98ed89c033dc58455de6b1f9449a2b71264bca66df',
                               '232b9a306415782877a68587a90c09b11e34cdecf4aaa8256963202a7b184604'),
}


def require(condition, why):
    if not condition:
        raise ValueError(why)


class Kernel:
    def __init__(self, data):
        require(hashlib.sha256(data).hexdigest() == KERNEL_SHA, 'Unexpected 15035 field kernel')
        self.pe = pefile.PE(data=data, fast_load=True)
        self.pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_EXPORT']])
        require(self.pe.FILE_HEADER.Machine == 0x1c4 and self.pe.OPTIONAL_HEADER.Magic == 0x10b,
                'Expected ARMNT PE32')
        self.base = self.pe.OPTIONAL_HEADER.ImageBase
        self.exports = {e.address & ~1: e.name.decode('ascii') for e in self.pe.DIRECTORY_ENTRY_EXPORT.symbols if e.name}
        self.cs = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)
        self.cs.detail = True

    def span(self, at, ops):
        """Match every instruction, resolving exported call destinations from this PE, not a symbol guess."""
        expected = ops.split('; ')
        ins = list(self.cs.disasm(self.pe.get_data(at, len(expected) * 4), at, count=len(expected)))
        actual = []
        for i in ins:
            arg = i.op_str
            if i.mnemonic == 'bl' and arg.startswith('#'):
                arg = self.exports.get(int(arg[1:], 0), arg)
            actual.append(i.mnemonic + ' ' + arg)
        require(actual == expected, f'Unexpected Thumb sequence at {at:#x}: {actual!r}')
        return f'{at:#x}: ' + '; '.join(actual)

    def literal(self, at, reg, expected):
        i = next(self.cs.disasm(self.pe.get_data(at, 4), at, count=1))
        a, b = i.operands
        require(i.mnemonic == 'ldr' and i.reg_name(a.reg) == reg and b.type == ARM_OP_MEM and
                b.mem.base == ARM_REG_PC, f'Not a PC literal at {at:#x}')
        ptr, = struct.unpack('<I', self.pe.get_data(((at + 4) & ~3) + b.mem.disp, 4))
        if isinstance(expected, int):
            require(ptr == expected, f'Wrong constant at {at:#x}')
            return f'{at:#x}: {reg} = {ptr:#x}'
        rva = ptr - self.base
        data = (expected + chr(0)).encode('utf-16le')
        require(self.pe.get_data(rva, len(data)) == data, f'Wrong UTF-16 literal at {at:#x}')
        return f'{at:#x} -> {rva:#x}: {expected}'


def code_evidence(data):
    nt = Kernel(data)
    s, lit = nt.span, nt.literal
    order = [
        s(0x358852, 'mov r0, r4; bl #0x52b5b8; cmp r0, #0; beq.w #0x3d1ae0; mov r1, r5; mov r0, r4; bl #0x52b4c8'),
        s(0x52b5be, 'bl #0x52cec8'),
        s(0x52d2c6, 'mov r1, r6; movs r0, #0; bl #0x52c588'),
        s(0x52c592, 'mov r4, r1; cbnz r0, #0x52c5de'),
        s(0x52c5a6, 'bl IoCreateDriver; cmp r0, #0; blt #0x52c5e4; mov r0, r4; bl #0x542f4c; bl #0x386808'),
        s(0x52b554, 'bl #0x53f528'),
        s(0x53f532, 'bl #0x53f7d0; cmp r0, #0; bne.w #0x54b7c0'),
        s(0x54b7c0, 'bl #0x54d9b4; b.w #0x53f53c'),
    ]
    guard = [
        lit(0x53f7da, 'r1', RESTRICTIONS), s(0x53f7e0, 'movs r5, #0; str r3, [sp, #8]; bl RtlInitUnicodeString'),
        s(0x53f816, 'bl ZwOpenKey; cmp r0, #0; bge.w #0x54b860'),
        lit(0x54b860, 'r1', 'HideMachine'), s(0x54b862, 'add r0, sp, #0x10; bl RtlInitUnicodeString'),
        s(0x54b86e, 'movs r3, #0; add r1, sp, #0x10; movs r2, #2; str r3, [sp]; bl ZwQueryValueKey'),
        lit(0x54b87a, 'r3', 0xc0000023), s(0x54b87c, 'cmp r0, r3; bne.w #0x53f820'),
        s(0x54b884, 'ldr r1, [sp, #0xc]; movs r0, #1; bl ExAllocatePoolWithTag; mov r4, r0; cmp r4, #0; beq.w #0x53f820'),
        s(0x54b894, 'add r3, sp, #0xc; str r3, [sp, #4]; ldr r3, [sp, #0xc]; add r1, sp, #0x10; '
          'movs r2, #2; str r3, [sp]; mov r3, r0; ldr r0, [sp, #8]; bl ZwQueryValueKey'),
        s(0x54b8a8, 'cmp r0, #0; blt #0x54b8ba; ldr r3, [r4, #4]; cmp r3, #4; bne #0x54b8ba; '
          'ldr r3, [r4, #8]; cmp r3, #4; bne #0x54b8ba; ldr r5, [r4, #0xc]'),
        s(0x54b8ba, 'movs r1, #0; mov r0, r4; bl ExFreePoolWithTag; b.w #0x53f820'),
        s(0x53f820, 'ldr r0, [sp, #8]; cbnz r0, #0x53f82e; cbnz r5, #0x53f834; movs r0, #0'),
        s(0x53f82e, 'bl ZwClose; b #0x53f824; movs r0, #1; b #0x53f828'),
    ]
    root = [
        lit(0x54d9c2, 'r1', CPU), s(0x54d9e4, 'movs r1, #8; strd r3, r3, [sp, #0x28]; str.w r8, [sp, #0x24]; bl ZwOpenKey'),
        s(0x54da02, 'add r3, sp, #0x50; movs r2, #0; movs r1, #0; movs r7, #0; str.w sb, [sp]; bl ZwEnumerateKey'),
        s(0x54da1a, 'adds r7, r7, #1; cmp r4, #0; blt #0x54dab6; ldr r3, [sp, #0x5c]; add r1, sp, #0x60; add r0, sp, #0x48; '
          'lsrs r2, r3, #1; add r3, sp, #0x50; add.w r3, r3, r2, lsl #1; movs r2, #0; strh r2, [r3, #0x10]; bl RtlInitUnicodeString'),
        s(0x54da3a, 'ldr r3, [sp, #8]'), lit(0x54da3c, 'r1', 0xf003f),
        s(0x54da3e, 'add r2, sp, #0x18; str r3, [sp, #0x1c]; add r3, sp, #0x48; strd r3, r8, [sp, #0x20]; '
          'movs r3, #0; add r0, sp, #0xc; strd r3, r3, [sp, #0x28]; bl ZwOpenKey; cmp r0, #0; blt #0x54dab6'),
        s(0x54dac0, 'mov r1, r7; str.w sb, [sp]; bl ZwEnumerateKey; mov r4, r0; cmp r4, r6; bne #0x54da1a'),
    ]
    # r4/r5 are the single literal's Buffer / Length+2 through all three writes.
    masked = [lit(0x54da58, 'r1', 'Not Available'), s(0x54da5a, 'add r0, sp, #0x38; bl RtlInitUnicodeString'),
              lit(0x54da60, 'r1', 'VendorIdentifier'), s(0x54da62, 'add r0, sp, #0x10; bl RtlInitUnicodeString'),
              s(0x54da68, 'ldrh.w r3, [sp, #0x38]; ldr r4, [sp, #0x3c]; ldr r0, [sp, #0xc]; adds r5, r3, #2; '
                'movs r3, #1; add r1, sp, #0x10; movs r2, #0; str r5, [sp, #4]; str r4, [sp]; bl ZwSetValueKey')]
    for at, name in ((0x54da80, 'ProcessorNameString'), (0x54da98, 'Identifier')):
        masked.extend([lit(at, 'r1', name), s(at + 2, 'add r0, sp, #0x10; bl RtlInitUnicodeString; ldr r0, [sp, #0xc]; '
                       'add r1, sp, #0x10; movs r3, #1; movs r2, #0; str r5, [sp, #4]; str r4, [sp]; bl ZwSetValueKey')])
    return dict(success_path_order=order, guard=guard, enumerated_child=root, replace_values=masked)


def hive_evidence(blob):
    require(len(blob) >= 4096 and blob[:4] == b'regf', 'Not a base SYSTEM hive')
    a, b = struct.unpack_from('<II', blob, 4)
    require(a == b, 'Dirty base hive; transaction logs would be needed')
    with tempfile.NamedTemporaryFile(dir='/tmp', prefix='mocha-name-mask-') as tmp:
        tmp.write(blob)
        tmp.flush()
        h = hivex_module().Hivex(tmp.name, write=False)
        def raw(node, name):
            if node:
                for v in h.node_values(node):
                    if h.value_key(v).casefold() == name.casefold():
                        return h.value_value(v)
            return None, b''
        selectors = {}
        for name in ('Current', 'Default', 'LastKnownGood'):
            typ, data = raw(hive_node(h, 'Select'), name)
            require(typ == 4 and len(data) == 4, 'Missing Select DWORD: ' + name)
            selectors[name] = int.from_bytes(data, 'little')
        cs = 'ControlSet%03d' % selectors['Current']
        wmi = hive_node(h, cs + r'\Control\WMI')
        require(bool(wmi), 'Expected selected WMI parent as positive control')
        children = sorted(h.node_name(n) for n in h.node_children(wmi))
        node = h.node_get_child(wmi, 'Restrictions')
        typ, data = raw(node, 'HideMachine')
        dword = int.from_bytes(data, 'little') if typ == 4 and len(data) == 4 else None
        del h
    return dict(system_sha256=hashlib.sha256(blob).hexdigest(), size=len(blob), hive_sequences=[a, b],
                select=selectors, active_set=cs, wmi_children=children, restrictions_present=bool(node),
                hide_machine_type=typ, hide_machine_size=len(data) if typ is not None else None,
                hide_machine_dword=dword, mask_if_unchanged=bool(dword))


def inspect_mask(kernel_bytes, system_hives):
    """Accept one decompressed field kernel and {label: packed SYSTEM bytes}, return JSON-ready evidence."""
    require(bool(system_hives), 'Supply at least one packed SYSTEM hive')
    return dict(kernel_sha256=KERNEL_SHA, code=code_evidence(kernel_bytes),
                packed_hives={label: hive_evidence(data) for label, data in system_hives.items()},
                interpretation='The SMBIOS writer precedes the conditional mask on this successful boot path. '
                'Not Available is a later three-value overwrite, not a missing-name fallback. '
                'The packed SYSTEM hive is not the live registry; these checks do not witness either call or write.')


def packed():
    """Read the precise three host releases; extract index 1 to private temporary storage only."""
    sources, systems, nt = {}, {}, None
    for label, (image_pin, wim_pin) in IMAGES.items():
        stem = 'ram-passive-' + label
        path = ROOT / 'build/windows-triad-r7' / stem / ('mocha-triad-passive-' + label + '.img')
        require(media.sha(path) == image_pin, 'Unexpected host image: ' + label)
        with tempfile.TemporaryDirectory(dir='/tmp', prefix='mocha-name-wim-') as work:
            wim = Path(work) / 'boot.wim'
            media.copy_wim(media.fat_volume(path, 968704), wim)
            require(media.sha(wim) == wim_pin, 'Unexpected embedded WIM: ' + label)
            info = media.wim_index(wim)
            require((info['index'], info['architecture'], info['build']) == (1, 'ARM', '15035'), 'Wrong WIM index')
            nt = media.wim_file(wim, 'Windows/System32/ntoskrnl.exe')
            systems[label] = media.wim_file(wim, 'Windows/System32/config/SYSTEM')
            require(media.digest(nt) == KERNEL_SHA and media.digest(systems[label]) == SYSTEM_SHA, 'Wrong kernel/hive: ' + label)
            sources[label] = dict(image_sha256=image_pin, wim_sha256=wim_pin, wim_index=info['index'])
    return dict(sources=sources, **inspect_mask(nt, systems))


if __name__ == '__main__':
    print(json.dumps(packed(), indent=2))
