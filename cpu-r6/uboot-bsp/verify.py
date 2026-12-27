#!/usr/bin/python3 -B
"""Offline gate for the post-display U-Boot BSP proposal. Never builds or boots firmware."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[2]
STORAGE = 'build/mocha15035-storage/'
R6 = 'build/windows-touch-15035-0.2.1.0-r6/'
REPORT = ROOT / 'build/windows-cpu-gpu-15035-r6/bsp/pre-main-audit.json'
HEADER = 'desktop-boot/mocha-fastboot-v0.header'
BASE = STORAGE + 'mocha15035-sd-windows-ramboot.img'
CODE = STORAGE + 'objects/sd-windows.bin'
ELF = STORAGE + 'objects/sd-windows.elf'
IMAGE = R6 + 'desktop/mocha-tf-r6.img'
NM = R6 + 'desktop/firmware.nm'
ACCEPT = R6 + 'physical-acceptance.json'
PINS = {
    HEADER: '8f48fa625ad8652f3f83469b9c6f15e75f2c11b9f9de246578d3d69d7032ddec',
    BASE: 'ecc9dc4c8ef6af751612bf0568542bde62b19e2fe4b9447a96460b76aaca9f09',
    CODE: '79d41bf900d19b77ad01afdce801c4263d41b5331cc2f446ed80c520523c803e',
    ELF: '293a46fa7bbdadbbb7699da6bd3131498fe4133da0067336602bac18bbd66edc',
    IMAGE: 'c56fa2f65b9c1478d840f90a4bb10f1b0240c88857c381c0bfdfe4e0a8d9947c',
    NM: 'a03de8430e772dd4134a69377b3d338a5d13c06abc5de809035f2de8ea4ddb18',
    ACCEPT: 'dc95f177ac23b1ecd108c6ab68a78d0b8fda0637be9b2ed85657511e89299c5f',
}
ELF_NM = 'c24cf31222cbde5260c00eee588aaf6b6d2e55309c4b9c346e656c3e1b9a3103'
ENTRY = 0x80a00000
PAGE = 2048
NOP_RET = bytes.fromhex('0000a0e31eff2fe1')


def require(test, msg):
    if not test:
        raise ValueError(msg)


def u32(data, off):
    return struct.unpack_from('<I', data, off)[0]


def pinned(path):
    f = ROOT / path
    require(f.is_file() and not f.is_symlink(), path + ': expected a regular file')
    data = f.read_bytes()
    require(sha256(data).hexdigest() == PINS[path], path + ': SHA-256 mismatch')
    return data


def kernel(image, header):
    size = u32(image, 8)
    require(header[:8] == b'ANDROID!' and len(header) == PAGE and u32(header, 36) == PAGE,
            'v0 page format')
    expected = header[:8] + struct.pack('<I', size) + header[12:]
    require(image[:PAGE] == expected and not any(image[PAGE + size:]) and
            len(image) == PAGE + size + (-size % PAGE), 'kernel extent/header/padding')
    return image[PAGE:PAGE + size]


def symbol_names(nm):
    symbols = {}
    for row in nm.decode('ascii').splitlines():
        parts = row.split()
        if len(parts) == 3:
            addr, kind, name = parts
            if kind in 'tTwW':
                symbols.setdefault(name, set()).add(int(addr, 16))
    return {name: next(iter(values)) for name, values in symbols.items() if len(values) == 1}


def bl_destination(pc, word):
    require(word >> 24 == 0xeb, 'expected an unconditional A32 BL at ' + hex(pc))
    displacement = word & 0xffffff
    if displacement & 0x800000:
        displacement -= 0x1000000
    return (pc + 8 + 4 * displacement) & 0xffffffff


def analyze(blob, nm):
    sym = symbol_names(nm)
    require(sym['_start'] == ENTRY, 'unexpected link base')
    def pos(addr):
        off = addr - ENTRY
        require(0 <= off <= len(blob) - 4 and off % 4 == 0, 'unmapped A32 code')
        return off
    def bytes_at(name, n=0, size=4):
        k = pos(sym[name] + n)
        return blob[k:k + size]
    def calls(source, pairs):
        rows = []
        for delta, name in pairs:
            pc = sym[source] + delta
            word = u32(blob, pos(pc))
            dest = bl_destination(pc, word)
            require(dest == sym[name], f'{source}+0x{delta:x} does not call {name}')
            rows.append({'pc': hex(pc), 'kernel_file_offset_in_image': hex(PAGE + pos(pc)),
                         'a32_le': word.to_bytes(4, 'little').hex(), 'callee': name, 'target': hex(dest)})
        return rows
    order = calls('board_init_r', ((0xb8, 'board_init'), (0xd8, 'efi_memory_init'),
                  (0x198, 'efi_init_early'), (0x1b4, '__wrap_mmc_initialize'),
                  (0x1f4, 'cpu_secondary_init_r'), (0x25c, 'console_init_r'),
                  (0x294, 'eth_initialize'), (0x2d4, '__wrap_main_loop')))
    board = calls('board_init', ((0x10, 'pin_mux_mmc'), (0x14, 'pin_mux_display')))
    pmic = calls('pin_mux_mmc', ((0x14, 'i2c_get_chip_for_busnum'), (0x30, 'dm_i2c_reg_clrset'),
                                (0x44, 'dm_i2c_reg_clrset')))
    # The board code does not check for media. It branches around both updates on chip lookup failure.
    args = {4:'0120a0e3', 8:'5810a0e3', 12:'0000a0e3', 24:'004050e2', 28:'0900001a',
            32:'0430a0e1', 36:'0120a0e3', 40:'fb10a0e3', 44:'04009de5',
            52:'0430a0e1', 56:'0320a0e3', 60:'fe10a0e3', 64:'04009de5'}
    require(all(bytes_at('pin_mux_mmc', off).hex() == insn for off, insn in args.items()), 'PMIC operands')
    efi = calls('efi_init_early', ((0x14, 'efi_console_register'), (0x20, 'efi_driver_init')))
    net = calls('eth_initialize', ((0x10, 'uclass_first_device_check'),))
    stubs = {}
    for name in ('__wrap_mmc_initialize', 'cpu_secondary_init_r', 'power_init_board'):
        require(bytes_at(name, 0, 8) == NOP_RET, name + ': no longer a return-zero stub')
        stubs[name] = {'pc': hex(sym[name]), 'a32_le': NOP_RET.hex(), 'instructions': 'mov r0, #0; bx lr'}
    return {'board_init_r': order, 'board_init': board, 'pin_mux_mmc': pmic,
            'pmic_calls': {'on_chip_lookup_success': True, 'bus': 0, 'chip': '0x58',
                           'reg_clear_set': [['0xfb', '0x1', '0x0'], ['0xfe', '0x3', '0x0']]},
            'efi_init_early': efi, 'eth_initialize': net, 'no_op_functions': stubs}


def audit():
    data = {n: pinned(n) for n in PINS}
    s1, s2 = (kernel(data[n], data[HEADER]) for n in (BASE, IMAGE))
    require(s1.startswith(data[CODE]), 'reference raw A32 code differs from packaged kernel')
    require(s1[len(data[CODE]):][:4] == s2[1289480:1289484] == bytes.fromhex('d00dfeed'), 'appended FDT')
    accept = json.loads(data[ACCEPT])['original_tf_desktop']
    require(accept['sha256'] == PINS[IMAGE] and accept['firmware_boot']['exit_code'] == 0 and
            accept['bytes'] == len(data[IMAGE]), 'R6 receipt does not match the audited artifact')
    usr = ROOT / '.deps/sysroot/usr'
    env = dict(os.environ, LC_ALL='C', LD_LIBRARY_PATH=f'{usr}/lib/x86_64-linux-gnu:{usr}/lib')
    nm = subprocess.check_output([usr/'bin/arm-linux-gnueabihf-nm', '-n', ROOT/ELF], env=env)
    require(sha256(nm).hexdigest() == ELF_NM, 'reference ELF symbol table mismatch')
    first = analyze(s1, nm)
    second = analyze(s2, data[NM])
    for blob, symbols in ((s1, nm), (s2, data[NM])):
        swapped = bytearray(blob)
        pc = symbol_names(symbols)['board_init_r'] + 0xd8
        struct.pack_into('<I', swapped, pc - ENTRY, 0xe1a00000)
        try:
            analyze(swapped, symbols)
        except ValueError as e:
            require('expected an unconditional A32 BL' in str(e), 'unexpected negative control error')
        else:
            raise ValueError('removing the EFI call was not detected')
    return {'schema': 'mocha-uboot-bsp/pre-main-audit/v1', 'decision': 'withhold-bootable-image',
        'scope': 'Replace only the main loop, preserve the previously exercised whole startup chain, and exclude EFI, network or card/power initialization before the diagnostic. Static code audit, not a new board run.',
        'reason': 'Both final kernels reach EFI registration and Ethernet class enumeration before the proposed main loop. Board init calls a card-independent PMIC pin setup that can update two registers. The MMC init wrapper alone is a no-op. Removing earlier initialization would be a different boot chain, not verified here.',
        'limits': 'No evidence of an actual card command, transmitted packet, AP reset, GIC write or successful PMIC transfer in this audit. No CPU identification readings were taken. No new boot image, install or flash script is released.',
        'inputs_sha256': PINS, 'android_header_template_matching': 'complete 2048 bytes except kernel size; zero padding checked',
        'negative_controls': 'each reference rejected after replacing only the pre-main efi_memory_init BL with NOP in a private in-memory copy',
        'reference_sd_windows': first, 'accepted_r6_tf': second}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--record', action='store_true', help='create the fixed JSON if absent; never overwrite')
    args = parser.parse_args()
    text = json.dumps(audit(), indent=2).encode('utf-8') + bytes([10])
    if args.record and not REPORT.exists():
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        with REPORT.open('xb') as output:
            output.write(text)
    require(REPORT.is_file() and REPORT.read_bytes() == text, 'report absent or mismatched')
    print(f'{sha256(text).hexdigest()}  {REPORT.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
