#!/usr/bin/env python3
"""Check specific ARM branch targets in the published R7 host artifacts. No I/O to devices."""
from hashlib import sha256
from pathlib import Path
from struct import unpack_from
import sys


BOARD = Path(__file__).resolve().parents[2] / 'build/windows-triad-r7/board'
PINS = {
    'firmware-prefix.bin': '823f70a2f49b2e5795fbd1c22a217670f4d06c8f665919cecb0bfd2e3c7d0205',
    'firmware.nm': '10691b58cd724f034d0c3953da5629c39b32d50215f7176fb9faee2d5b640482',
    'gpu.aml': 'b1eb27d826af58bc55201a698061c3aab806900ac4be76798ea5cf82a9c084fc',
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    data = {name: (BOARD / name).read_bytes() for name in PINS}
    for name, blob in data.items():
        require(sha256(blob).hexdigest() == PINS[name], f'unrecognized {name}; re-audit this build')
    sym = {n: int(v, 16) for v, _, n in (l.split() for l in data['firmware.nm'].decode().splitlines())}
    image = data['firmware-prefix.bin']
    page, = unpack_from('<I', image, 36)
    require(image[:8] == b'ANDROID!' and page == 2048, 'unexpected Android v0 prefix')
    offset = lambda va: page + va - sym['_start']
    at = offset(sym['gpu_ssdt'])
    aml = data['gpu.aml']
    require(image[at:at+len(aml)] == aml and not (sum(aml) % 256), 'SSDT does not match linked bytes')
    lo, hi = sym['__efi_runtime_start'], sym['__efi_runtime_stop']
    print(f'Linked GPU SSDT: {len(aml)} bytes; EFI runtime section: [{lo:#x}, {hi:#x}).')
    for name in ('tegra_gpu_config', 'tegra_gpu_enable_node', 'tegra_powergate_power_on',
                 'tegra_powergate_power_off', 'tegra_powergate_sequence_power_up'):
        require(not lo <= sym[name] < hi, f'{name} unexpectedly in EFI runtime')
    require('pmic_enable_cpu_vdd' not in sym, 'unexpected SPL board symbol in R7 link')
    # These are exact call sites for this hash, not a scan of data for branch-looking words.
    for caller, delta, op, callee, runtime in (
        ('board_init', 0x0c, 0xeb, 'tegra_gpu_config', False),
        ('ft_system_setup', 0x04, 0xea, 'tegra_gpu_enable_node', False),
        ('efi_get_variable_runtime', 0x18, 0xeb, 'mocha_touch_lookup', True),
        ('efi_get_variable_runtime', 0x38, 0xea, 'mocha_touch_get', True),
        ('efi_get_variable_runtime', 0x58, 0xeb, 'efi_get_variable_mem', True),
    ):
        pc = sym[caller] + delta
        insn, = unpack_from('<I', image, offset(pc))
        # ARM A32 unconditional B/BL: PC+8 plus sign-extended imm24 scaled by four.
        imm = insn & 0xffffff
        disp = (imm ^ 0x800000) - 0x800000
        target = pc + 8 + 4 * disp
        require(insn >> 24 == op and target == sym[callee], f'branch mismatch at {pc:#x}')
        require((lo <= pc < hi) == runtime and (lo <= target < hi) == runtime, 'wrong execution region')
        print(f'{caller}+{delta:#x} -> {callee} ({"EFI runtime" if runtime else "preboot"})')
    print('Static evidence only: no rail/clock or DMA provider is demonstrated by those routines.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, KeyError, ValueError) as error:
        sys.exit(f'FAIL: {error}')
