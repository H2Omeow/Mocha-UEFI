#!/usr/bin/python3 -B
"""Run the packed A32 ACPI removal routine with modeled EFI return codes."""
import itertools
import json
import struct
from uuid import UUID

import unicorn as uc
from unicorn import arm_const as arm
import check

TABLE, BOX = 0x20006000, 0x20007000
RAM, DONE = 0x10000000, 0x10002000
GUID = UUID('8868e871-e4f1-11d3-bc22-0080c73c8881').bytes_le


def run(code, syms, detach, parking, table):
    m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    base = syms['_start']
    m.mem_map(base, (len(code)+4095) & -4096, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
    m.mem_write(base, code)
    m.mem_map(RAM, 0x3000)
    m.mem_write(RAM, struct.pack('<QQ', TABLE, BOX))
    m.reg_write(arm.UC_ARM_REG_R0, RAM)
    m.reg_write(arm.UC_ARM_REG_SP, DONE-16)
    m.reg_write(arm.UC_ARM_REG_LR, DONE)
    calls = []

    def service(machine, addr, size, data):
        a, b, count = [machine.reg_read(r) for r in (arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R1, arm.UC_ARM_REG_R2)]
        if addr == syms['efi_install_configuration_table']:
            check.need(bytes(machine.mem_read(a, 16)) == GUID and b == 0, 'wrong ACPI detach')
            calls.append('detach')
            rc = detach
        else:
            calls.append((a | b << 32, count))
            rc = parking if a == BOX else table
        machine.reg_write(arm.UC_ARM_REG_R0, rc)
        machine.reg_write(arm.UC_ARM_REG_PC, machine.reg_read(arm.UC_ARM_REG_LR))

    for name in ('efi_install_configuration_table', 'efi_free_pages'):
        m.hook_add(uc.UC_HOOK_CODE, service, begin=syms[name], end=syms[name])
    m.emu_start(syms['winprobe_remove_acpi'], DONE, count=256)
    check.need(m.reg_read(arm.UC_ARM_REG_PC) == DONE, 'did not return')
    expected = ['detach'] if detach else ['detach', (BOX, 4), (TABLE, 1)]
    check.need(calls == expected, f'unexpected EFI calls: {calls}')
    check.need(m.reg_read(arm.UC_ARM_REG_R0) == (detach or parking or table), 'wrong EFI status')


if __name__ == '__main__':
    prefix = check.read_prefix(check.IMAGE, json.loads(check.VERIF.read_text()))
    check.need(check.hashlib.sha256(prefix).hexdigest() == 'd2698b7d0660bb3ec0320ac26da61ec792af2c1cf4b7d467f5ff7d260a5cf6d7', 'unexpected candidate prefix')
    syms = check.parse_nm(check.NM)
    cases = [(0x80000007, 0, 0)] + [(0, p, t) for p, t in itertools.product((0, 0x80000002), (0, 0x80000009))]
    for case in cases:
        run(prefix[check.PAGE:], syms, *case)
    print('PASS: 5 packed ARM removal cases; detach order, free arguments and return status verified')
