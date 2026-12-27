#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0+
"""Check linked ARM firmware and each new runtime object's allocatable references."""
import argparse
from pathlib import Path
from elftools.elf.elffile import ELFFile
from elftools.elf.relocation import RelocationSection

# Ordinary direct call, branch, local absolute or PC-relative reference only.
# GOT-relative/global-address indirections can lead back into boot memory.
ALLOWED = {1, 2, 3, 10, 28, 29, 30, 42}


def audit(out):
    def require(test, text):
        if not test:
            raise ValueError(text)

    with (out / 'u-boot').open('rb') as file:
        elf = ELFFile(file)
        require(elf.elfclass == 32 and elf.little_endian and elf['e_machine'] == 'EM_ARM', 'requires LE ARM32 ELF')
        linked = {s.name: s['st_value'] for s in elf.get_section_by_name('.symtab').iter_symbols()}
        start, end = linked['__efi_runtime_start'], linked['__efi_runtime_stop']
        resident = lambda addr: start <= addr < end
        hooks = ['mocha_touch_lookup', 'mocha_touch_get', 'mocha_touch_virtual_map', 'mocha_touch_poll',
                 'efi_get_variable_runtime', 'winprobe_set_virtual_address_map']
        board = 'CONFIG_MOCHA_TOUCH_BOARD=y' in (out / '.config').read_text().splitlines()
        if board:
            hooks += ['mocha_touch_xfer', 'mocha_touch_irq']
        for name in hooks:
            require(resident(linked[name]), f'{name} is outside the resident image')
        rels = elf.get_section_by_name('.efi_runtime_rel')
        require(rels is not None and 0 < rels.num_relocations() <= 256,
                'ARM REL target upper bound exceeds the overlay collection limit')
        seen = set()
        for rel in rels.iter_relocations():
            addr = rel['r_offset']
            require(rel['r_info_type'] == 23 and start <= addr <= end - 4 and addr % 4 == 0 and addr not in seen,
                    f'unexpected or duplicate R_ARM_RELATIVE target {addr:#x}')
            seen.add(addr)

    count = 0
    objs = [out / 'lib/efi_loader' / f'{name}.o' for name in ('mocha_touch', 'mocha_touch_map')]
    objs += [out / 'lib/efi_loader' / f'mocha_touch_{name}.o'
             for name in (('decoder', 'packet', 'platform') if board else ('fixture',))]
    for obj in objs:
        with obj.open('rb') as file:
            elf = ELFFile(file)
            for rels in elf.iter_sections():
                if not isinstance(rels, RelocationSection):
                    continue
                origin = elf.get_section(rels['sh_info']).name
                if not origin.endswith('.efi_runtime'):
                    continue
                symbols = elf.get_section(rels['sh_link'])
                for rel in rels.iter_relocations():
                    sym = symbols.get_symbol(rel['r_info_sym'])
                    idx = sym['st_shndx']
                    label = f"{obj.name} {origin}+{rel['r_offset']:#x} -> {sym.name}"
                    require(rel['r_info_type'] in ALLOWED, f"{label}: unsupported reloc {rel['r_info_type']}")
                    if idx == 'SHN_UNDEF':
                        require(sym.name in linked and resident(linked[sym.name]), label + ' outside final runtime image')
                    else:
                        require(isinstance(idx, int) and elf.get_section(idx).name.endswith('.efi_runtime'),
                                label + ' references non-runtime object storage or code')
                    count += 1
    print(f'PASS ARM32 resident references={count} REL targets={len(seen)}/256 image=0x{start:08x}..0x{end:08x}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path, help='kbuild O= directory containing ELF and original objects')
    args = parser.parse_args()
    audit(args.out)
