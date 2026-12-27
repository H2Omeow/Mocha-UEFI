"""Check the normal Add/Start/device-info argument flow in the pinned 15035 ARM32 drivers."""
import runpy
from pathlib import Path

import capstone
import pefile


INBOX = Path(__file__).resolve().parents[1] / 'gpu-inbox-scope' / 'check.py'


def verify():
    stock = runpy.run_path(str(INBOX))
    need = stock['need']
    decode = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB)

    def instructions(pe, rva, *expected):
        observed = [f'{mnemonic} {operands}' for _, _, mnemonic, operands in
                    decode.disasm_lite(pe.get_data(rva, 4 * len(expected)), rva, count=len(expected))]
        need(observed == list(expected), f'ARM32 instruction mismatch at RVA {rva:#x}: {observed}')

    def driver(name):
        data, identity = stock['extract']('/Windows/System32/drivers/' + name + '.sys')
        pe = pefile.PE(data=data)
        version, = pe.VS_FIXEDFILEINFO
        need(pe.FILE_HEADER.Machine == 0x1c4 and (version.FileVersionMS, version.FileVersionLS) ==
             (10 << 16, 15035 << 16), 'Expected ARMNT 10.0.15035.0')
        return pe, identity['sha256']

    kernel, kernel_sha = driver('dxgkrnl')
    with kernel as k:
        # Registration copies the WDK Add and Start slots to the internal dispatch table.
        instructions(k, 0xb87ac, 'ldr r2, [r6]', 'ldr r3, [sp, #8]', 'str r2, [r3, #0x14]')
        instructions(k, 0xb87b8, 'ldr r2, [r6, #4]', 'ldr r3, [sp, #8]', 'str r2, [r3, #0x58]',
                     'ldr r2, [r6, #8]', 'ldr r3, [sp, #8]', 'str r2, [r3, #0x5c]')
        # Add's PDO and output slot, then publication in the new device extension.
        instructions(k, 0xa3aa8, 'mov r7, r1')
        instructions(k, 0xa3aca, 'str r7, [sp, #0x18]')
        instructions(k, 0xa3bb2, 'add r2, sp, #0x28', 'mov r1, r7', 'bl #0xa48e4')
        instructions(k, 0xa48f2, 'mov r8, r2')
        instructions(k, 0xa4900, 'mov r5, r1', 'mov sb, r0')
        instructions(k, 0xa4908, 'ldr.w r3, [sb, #0x58]', 'mov r1, r8', 'mov r0, r5', 'blx r3')
        instructions(k, 0xa3cfa, 'ldr r2, [sp, #0x10]')
        instructions(k, 0xa3d04, 'ldr r6, [r2, #0x28]')
        instructions(k, 0xa3d20, 'ldr r3, [sp, #0x28]', 'str r1, [sp, #0x20]',
                     'movs r2, #1', 'str r3, [r6, #0x1c]')
        instructions(k, 0xa3d42, 'ldr r3, [sp, #0x18]', 'str r3, [r6, #0x58]')
        # The 0x300e registration path rejoins the common handle and callback initialization.
        instructions(k, 0xa5444, 'mov r8, r0')
        instructions(k, 0xa548c, 'ldr.w r7, [r8, #0x28]')
        instructions(k, 0xa5492, 'ldr.w sl, [r7, #0x18]')
        instructions(k, 0xa556e, 'ldr.w r3, [sl, #0x14]', 'movw r2, #0x4003', 'cmp r3, r2', 'bls.w #0xcff82')
        instructions(k, 0xcff82, 'movw r1, #0x300e', 'cmp r3, r1', 'bls #0xcff8e')
        instructions(k, 0xcff8e, 'movw r2, #0x2005', 'cmp r3, r2', 'bls #0xcff9c',
                     'movs r3, #0x84', 'str r1, [sp, #0x5c]', 'b #0xcffa0')
        instructions(k, 0xcffa0, 'str r3, [sp, #0x58]', 'b.w #0xa5586')
        instructions(k, 0xa558a, 'strd r8, r3, [sp, #0x60]', 'ldr.w r3, [pc, #0x684]', 'str r3, [sp, #0x68]')
        pool = ((0xa558e + 4) & ~3) + 0x684
        info_entry = k.get_dword_at_rva(pool) - k.OPTIONAL_HEADER.ImageBase
        need(info_entry == 0xb84e5, 'Unexpected GetDeviceInformation Thumb target')
        # At Start: context, 28-byte start info, interface, source count, child count.
        instructions(k, 0xa5694, 'ldr.w r3, [r7, #0x78c]', 'str r3, [sp, #0x174]',
                     'ldr.w r3, [r7, #0x790]', 'str r3, [sp, #0x178]')
        instructions(k, 0xa56a8, 'addw r3, r7, #0x794', 'str r3, [sp, #4]', 'strd r0, r8, [sb, #0x208]',
                     'ldr r1, [r7, #0x1c]', 'add.w r3, r7, #0x798', 'str r3, [sp]',
                     'add r3, sp, #0x58', 'add r2, sp, #0x160', 'mov r0, sl', 'bl #0xbaa28')
        instructions(k, 0xbaa32, 'strd r0, r3, [sp, #0x10]')
        instructions(k, 0xbaa3e, 'mov r8, r2', 'mov r7, r1')
        instructions(k, 0xbaa48, 'ldrd r4, r2, [sp, #0x10]', 'ldr.w sl, [sp, #0x40]',
                     'ldr.w sb, [sp, #0x44]', 'ldr r4, [r4, #0x5c]', 'mov r3, sl',
                     'mov r1, r8', 'mov r0, r7', 'str.w sb, [sp]', 'blx r4')
        # The info callback resolves the caller's handle. Its output fields are independent stores.
        instructions(k, 0xb84f2, 'mov r6, r1')
        instructions(k, 0xb84fe, 'ldr r4, [r0, #0x28]')
        instructions(k, 0xb8524, 'movs r2, #0x38', 'movs r1, #0', 'mov r0, r6', 'bl #0x1940',
                     'ldr r3, [r4, #0x1c]', 'ldr r2, [pc, #0x94]', 'str r3, [r6]',
                     'ldr r3, [r4, #0x58]', 'str r3, [r6, #4]', 'ldr.w r3, [r4, #0x2a4]',
                     'str r3, [r6, #0x10]')

    # An independent inbox caller uses the interface's handle and callback, not its Add pointer.
    display, display_sha = driver('BasicDisplay')
    with display as d:
        stock['LAYOUT'][stock['DOD']][1].update(DxgkDdiAddDevice=4, DxgkDdiStartDevice=8)
        slots = stock['entry_table'](d, True)['checked_fields']
        need(slots['DxgkDdiAddDevice']['target_code_rva'] == '0x8360' and
             slots['DxgkDdiStartDevice']['target_code_rva'] == '0x8418', 'Unexpected BasicDisplay callbacks')
        instructions(d, 0x83a2, 'str r0, [r4]')
        instructions(d, 0x8426, 'b.w #0x60d0')
        instructions(d, 0x61a4, 'adds r0, r6, #4', 'movs r2, #0xb8', 'mov r1, sb', 'bl #0x15e0')
        instructions(d, 0x61be, 'ldr r0, [r6, #0xc]', 'str.w r3, [r6, #0x178]',
                     'ldr r3, [r6, #0x14]', 'add.w r1, r6, #0x1f8', 'blx r3')
    return {'dxgkrnl_sha256': kernel_sha, 'basic_display_sha256': display_sha,
            'get_device_information_code_rva': hex(info_entry & ~1)}


if __name__ == '__main__':
    print(verify())
