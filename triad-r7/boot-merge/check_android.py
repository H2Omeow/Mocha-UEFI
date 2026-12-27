#!/usr/bin/python3 -B
"""Run the real start path of Android in emulation: this firmware from its first instruction, its jump, and the tablet's own
Android kernel unpacking itself from its new place behind the firmware, up to the first instruction of the unpacked kernel.

The control is the start as it is today: the same kernel section content the boot partition has now, at the same address.
Both runs must reach the kernel's first instruction with the same registers and the same memory:
  * the unpacked kernel equals the one unpacked here on the PC from the same file
  * the RAM disk and the device tree are untouched
  * where the two memories differ at all is listed
With the tablet's own device tree the decision is also run for every reason to start Android, and for none.

Reads the copy of the boot partition (layout.py), which is outside the project. Only sizes and hashes get into the receipt.

  check_android.py             print the receipt
  check_android.py --write     write android.json (must not exist)
  check_android.py --verify    run again and compare
  --link DIR                   debugging aid: firmware.bin and firmware.elf of a kept link instead of build.py's output

Host only. Nothing is packed, nothing runs on a device.
"""
import argparse, json, lzma, struct, sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build as b                                # noqa: E402  (our build.py; checks its pinned files when loaded)

RECEIPT = HERE / 'android.json'
layout, require, digest, M32 = b.layout, b.require, b.digest, b.M32
RAM, RAM_SIZE = 0x80000000, 0x6000000
KERNEL_AT, VIRTUAL = 0x80008000, 0xc0008000        # where the kernel is unpacked to, and the address it is linked for
ABOVE = 0x81700000                               # the unpacker moves itself above the kernel; its work space ends below this
HARDBOOT = 0xfd300000                            # the kernel's kexec-hardboot page: it looks for one word there
# device pages the unpacker may look at for its messages; what is read there is zero
PAGES = (0x40000000, 0x40003000, 0x60006000, 0x6000d000, 0x70000000, 0x70006000, 0x7000e000)


def unpacked(zimage):
    """The kernel inside the zImage, unpacked on the PC."""
    at = zimage.find(b'\x5d\0\0')
    while at >= 0:
        try:
            d = lzma.LZMADecompressor(lzma.FORMAT_ALONE)
            out = d.decompress(zimage[at:])
            if len(out) > 0x800000:
                return out, at
        except lzma.LZMAError:
            pass
        at = zimage.find(b'\x5d\0\0', at + 1)
    require(False, 'no kernel found in the zImage')


def cleared(kernel):
    """The memory the unpacked kernel clears itself before any of its C code runs (.bss), read from the code that does it."""
    loop = struct.pack('<4I', 0xe3a0b000, 0xe1560007, 0x3486b004, 0x3afffffc)     # mov fp, #0; cmp r6, r7; strcc fp, [r6], #4; bcc
    at = kernel.find(loop)
    require(at > 0 and kernel.find(loop, at + 4) < 0, 'the loop that clears .bss')
    load = kernel.rfind(struct.pack('<I', 0xe8b300f0), at - 64, at)                 # ldmia r3!, {r4-r7}
    adr = struct.unpack_from('<I', kernel, load - 4)[0]                             # add r3, pc, #...
    require(load > 0 and adr & 0xfffff000 == 0xe28f3000, f'the numbers for that loop: {adr:#x}')
    turn = (adr >> 8 & 15) * 2
    far = ((adr & 255) >> turn | (adr & 255) << 32 - turn) & M32 if turn else adr & 255
    start, end = struct.unpack_from('<2I', kernel, load - 4 + 8 + far + 8)          # behind __data_loc and _sdata
    return start - VIRTUAL + KERNEL_AT, end - VIRTUAL + KERNEL_AT


def filled(tree, mode):
    """Android's device tree as the boot loader hands it over: a command line and the RAM disk in /chosen."""
    args = (b'tegraid=40.1.1.0.0 vmalloc=256M androidboot.serialno=XXXXXXXX console=none androidboot.mode=' + mode +
            b' lp0_vec=2064@0xf46ff000 vpr_resize androidboot.selinux=permissive buildvariant=userdebug\0')
    for name, value in (('bootargs', args), ('linux,initrd-start', struct.pack('>I', layout.RAMDISK_AT)),
                        ('linux,initrd-end', struct.pack('>I', layout.RAMDISK_AT + 0x1f261f))):
        tree = b.hp.set_prop(tree, '/chosen', name, value)
    return tree


def machine(section, ramdisk, tree, note=(0, 0), held=()):
    """(unicorn, device accesses): RAM as the boot loader leaves it, device pages that read zero, volume keys and the note."""
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM
    from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP,
                                   UC_CPU_ARM_CORTEX_A15)
    uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
    uc.mem_map(RAM, RAM_SIZE)
    uc.mem_map(HARDBOOT, 0x1000)
    for at, data in ((layout.FIRMWARE_AT, section), (layout.RAMDISK_AT, ramdisk), (layout.TREE_AT, tree)):
        uc.mem_write(at, data)
    uc.mem_write(HARDBOOT, bytes(range(256)) * 16)
    reg = {b.CLK: 0x80000130, b.RST: 0x200, b.NOTE: note[0], b.NOTE_NOT: note[1], b.CNF: 0, b.OE: 0}
    ops = []

    def read(_, offset, size, page):
        a = page + offset
        v = sum(1 << i for i in range(8) if reg[b.CNF] >> i & 1 and i not in held) if a == b.IN else reg.get(a, 0)
        ops.append(('r', hex(a), size))
        return v

    def write(_, offset, size, value, page):
        a = page + offset
        ops.append(('w', hex(a), value))
        if a == b.MASKED_CNF:
            m = value >> 8 & 0xff
            reg[b.CNF] = reg[b.CNF] & ~m | value & m
        else:
            reg[a] = value
    for page in PAGES:
        uc.mmio_map(page, 0x1000, read, page, write, page)
    uc.reg_write(UC_ARM_REG_CPSR, b.CPSR)
    for r, v in ((UC_ARM_REG_R0, 0), (UC_ARM_REG_R1, b.R1), (UC_ARM_REG_R2, layout.TREE_AT), (UC_ARM_REG_SP, b.SP0), (UC_ARM_REG_LR, b.LR0)):
        uc.reg_write(r, v)
    return uc, ops


def state(uc):
    from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_CP_REG
    sctlr = uc.reg_read(UC_ARM_REG_CP_REG, (15, 0, 0, 1, 0, 0, 0, 0))       # cp, 64 bit, secure, crn, crm, opc1, opc2
    return dict(r0=hex(uc.reg_read(UC_ARM_REG_R0)), r1=hex(uc.reg_read(UC_ARM_REG_R1)), r2=hex(uc.reg_read(UC_ARM_REG_R2)),
                mode_and_masks=hex(uc.reg_read(UC_ARM_REG_CPSR) & 0x1ff), mmu=sctlr & 1, data_cache=sctlr >> 2 & 1,
                instruction_cache=sctlr >> 12 & 1)


def boot(section, first, ramdisk, tree, seconds=300, **kw):
    """Run from the first instruction of the kernel section to the first instruction of the unpacked kernel."""
    from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UcError
    from unicorn.arm_const import UC_ARM_REG_PC
    uc, ops = machine(section, ramdisk, tree, **kw)
    passed, reached, high = [], [], []

    def at_zimage(*_):
        if not passed:
            passed.append((state(uc), len(ops)))

    def at_kernel(*_):
        if passed:                               # the same address may be passed earlier as the firmware's own RAM
            reached.append(1)
            uc.emu_stop()
    uc.hook_add(UC_HOOK_CODE, at_zimage, begin=first, end=first)
    uc.hook_add(UC_HOOK_CODE, at_kernel, begin=KERNEL_AT, end=KERNEL_AT)
    uc.hook_add(UC_HOOK_MEM_WRITE, lambda u, op, a, *_: high.append(hex(a)), begin=ABOVE, end=RAM + RAM_SIZE - 1)
    try:
        uc.emu_start(layout.FIRMWARE_AT, 0, timeout=seconds * 1000000)
    except UcError as e:
        require(False, f'{e} at {uc.reg_read(UC_ARM_REG_PC):#x}, last device accesses {ops[-4:]}')
    require(reached, f'the kernel was not reached: at {uc.reg_read(UC_ARM_REG_PC):#x}')
    require(not high, f'written above the work space: {high[:4]}')
    require(bytes(uc.mem_read(layout.RAMDISK_AT, len(ramdisk))) == ramdisk and bytes(uc.mem_read(layout.TREE_AT, len(tree))) == tree,
            'RAM disk or device tree changed')
    return dict(at_zimage=passed[0][0], at_kernel=state(uc), memory=bytes(uc.mem_read(RAM, RAM_SIZE)),
                devices=ops[passed[0][1]:])


def decide(section, first, menu, ramdisk, tree, **kw):
    """Run only to the decision: where it goes, how many instructions and memory accesses it took."""
    from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UcError
    from unicorn.arm_const import UC_ARM_REG_PC
    uc, ops = machine(section, ramdisk, tree, **kw)
    seen, count = [], [0, 0, 0]

    def stop(_, a, *__):
        seen.append(a)
        uc.emu_stop()

    def access(_, op, a, size, *__):
        count[1] += 1
        count[2] += bool(a & (size - 1))
    uc.hook_add(UC_HOOK_CODE, lambda *_: count.__setitem__(0, count[0] + 1))
    uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access)
    for a in (first, menu):
        uc.hook_add(UC_HOOK_CODE, stop, begin=a, end=a)
    try:
        uc.emu_start(layout.FIRMWARE_AT, 0, count=50_000_000)
    except UcError as e:
        require(False, f'{e} at {uc.reg_read(UC_ARM_REG_PC):#x}')
    require(len(seen) == 1 and not count[2], f'decision: reached {seen}, unaligned accesses {count[2]}')
    return dict(goes_to='android' if seen[0] == first else 'menu', instructions=count[0], memory_accesses=count[1],
                registers=state(uc), device_writes=[o[1:] for o in ops if o[0] == 'w'])


def ranges(x, y):
    """Where two memories differ, to the byte; pages that differ and touch are joined."""
    out = []
    for i in range(0, len(x), 0x1000):
        if x[i:i + 0x1000] != y[i:i + 0x1000]:
            bad = [j for j in range(i, i + 0x1000) if x[j] != y[j]]
            if out and out[-1][1] > i - 0x1000:
                out[-1][1] = bad[-1] + 1
            else:
                out.append([bad[0], bad[-1] + 1])
    return [[RAM + lo, RAM + hi] for lo, hi in out]


def check(firmware, symbols, own_tree):
    parts = layout.android()
    zimage, ramdisk, tree = parts['kernel'], parts['ramdisk'], parts['tree']
    kernel, stream_at = unpacked(zimage)
    section, kernel_at = layout.kernel_section(firmware, own_tree, zimage)
    require(section[kernel_at:kernel_at + len(zimage)] == zimage and kernel_at % 0x1000 == 0, 'layout')
    first = layout.FIRMWARE_AT + kernel_at
    menu = [int(x.split()[0], 16) for x in symbols.splitlines() if x.split()[-1] == 'save_boot_params_ret']
    require(len(menu) == 1, 'save_boot_params_ret')
    menu = menu[0]
    normal, charger = filled(tree, b'normal'), filled(tree, b'charger')
    for t in (normal, charger):
        chosen = {x[1]: t[x[2]:x[2] + x[3]] for x in b.hp.walk(t) if x[0] == '/chosen'}
        require(chosen['linux,initrd-start'] == struct.pack('>I', layout.RAMDISK_AT) and b'androidboot.mode=' in chosen['bootargs'], 'filled tree')
    note = (b.NOTE_ANDROID, ~b.NOTE_ANDROID & M32)
    failed = (b.NOTE_FAILED | 1, ~(b.NOTE_FAILED | 1) & M32)
    today, merged, *decisions = b.together([
        lambda: boot(zimage, layout.FIRMWARE_AT, ramdisk, normal),
        lambda: boot(section, first, ramdisk, normal, note=note),
        lambda: decide(section, first, menu, ramdisk, normal),
        lambda: decide(section, first, menu, ramdisk, normal, note=note),
        lambda: decide(section, first, menu, ramdisk, normal, note=failed),
        lambda: decide(section, first, menu, ramdisk, normal, held=(6,)),
        lambda: decide(section, first, menu, ramdisk, charger)])
    names = ('nothing asked for', 'note: Android', 'note: Windows failed', 'volume up held', 'switched on by a charger')
    require([d['goes_to'] for d in decisions] == ['menu', 'android', 'menu', 'android', 'android'], f'decisions: {decisions}')
    entry = dict(r0='0x0', r1=hex(b.R1), r2=hex(layout.TREE_AT), mode_and_masks=hex(b.CPSR), mmu=0, data_cache=0, instruction_cache=0)
    require(all(d['registers'] == entry for d in decisions if d['goes_to'] == 'android'), 'registers at the jump')
    for r, name in ((today, 'today'), (merged, 'merged')):
        require(r['at_zimage'] == entry, f'{name}: registers at the zImage {r["at_zimage"]}')
        at = KERNEL_AT - RAM
        require(r['memory'][at:at + len(kernel)] == kernel, f'{name}: the unpacked kernel differs from the one unpacked on the PC')
    require(today['at_kernel'] == merged['at_kernel'] and today['at_kernel']['r2'] == hex(layout.TREE_AT) and
            not today['at_kernel']['mmu'] and not today['at_kernel']['data_cache'], f'{today["at_kernel"]} / {merged["at_kernel"]}')
    require(today['devices'] == merged['devices'], 'the unpacker touched other device registers')
    apart = ranges(today['memory'], merged['memory'])
    zero = cleared(kernel)
    require(KERNEL_AT < zero[0] <= KERNEL_AT + len(kernel) < zero[1] <= layout.RAMDISK_AT, f'.bss: {[hex(x) for x in zero]}')
    require(all(zero[0] <= lo and hi <= zero[1] for lo, hi in apart), f'memory differs at {[[hex(x) for x in r] for r in apart]}')
    return dict(
        schema='mocha-boot-merge-android/1',
        status='Host emulation only. Nothing was packed; nothing ran on a device.',
        sources={n: b.sha(HERE / n) for n in ('check_android.py', 'layout.py', 'build.py')},
        firmware=dict(raw_sha256=digest(firmware), raw_bytes=len(firmware)),
        backup=dict(sha256=layout.BACKUP_SHA, kernel_sha256=digest(zimage), kernel_bytes=len(zimage), ramdisk_sha256=digest(ramdisk),
                    ramdisk_bytes=len(ramdisk), tree_sha256=digest(tree), tree_bytes=len(tree)),
        kernel_section=dict(bytes=len(section), sha256=digest(section), android_kernel_at=hex(first), ends_at=hex(layout.FIRMWARE_AT + len(section))),
        unpacked_kernel=dict(bytes=len(kernel), sha256=digest(kernel), stream_offset=hex(stream_at), at=hex(KERNEL_AT),
                             same_on_pc_today_and_merged=True),
        registers_at_the_kernel=merged['at_kernel'], same_registers_as_today=True,
        ramdisk_and_tree_untouched=True, nothing_written_above=hex(ABOVE),
        device_accesses_of_the_unpacker=dict(count=len(merged['devices']), same_as_today=True),
        memory_differs_from_today=[[hex(x) for x in r] for r in apart],
        kernel_clears_itself=[hex(x) for x in zero],
        memory_differs_note='all of it in the part the kernel clears itself before any of its C code runs',
        decisions_with_the_real_tree=dict(zip(names, decisions)),
        limits=['Emulation: no caches, no DRAM timing. RAM the boot loader does not fill is zero here.',
                'The command line and the RAM disk address were put into the tree here; the boot loader\'s own additions are not known exactly.'])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--link', metavar='DIR')
    args = ap.parse_args()
    if args.link:
        require(not args.write and not args.verify, '--link is only for debugging')
        place = Path(args.link)
        firmware, tree = (place / 'firmware.bin').read_bytes(), (b.ROOT / 'build/windows-triad-r7/ap-desk4-freq1020-2/board-touch.dtb').read_bytes()
        symbols = b.fw.run([b.d4.pfx + 'nm', '-n', place / 'firmware.elf'])
    else:
        receipt = json.loads(b.RECEIPT.read_text())
        firmware, tree, symbols = (b.OUT / 'firmware.bin').read_bytes(), (b.OUT / 'board-touch.dtb').read_bytes(), (b.OUT / 'firmware.nm').read_text()
        require({n: b.sha(b.OUT / n) for n in ('firmware.bin', 'board-touch.dtb', 'firmware.nm')} ==
                {n: receipt['outputs'][n] for n in ('firmware.bin', 'board-touch.dtb', 'firmware.nm')}, 'build.py output')
    text = json.dumps(check(firmware, symbols, tree), indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'android.json differs')
        print('OK: the tablet\'s own kernel unpacks itself from behind this firmware; memory and registers at its start as today')
    elif args.write:
        require(not RECEIPT.exists(), 'android.json exists')
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
