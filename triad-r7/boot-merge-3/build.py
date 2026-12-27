#!/usr/bin/python3 -B
"""Link the firmware of ../boot-merge-2 with a ResetSystem that switches the tablet off when Windows is shut down, and check it.

Third version of ../boot-merge. On 2026-12-24 the second one started Windows from its menu and started it again after a
restart, but after a shutdown the tablet stayed dark and had to be forced off (../2026-12-24-ap-desk4-merge-2-shutdown-field-2.json).
There a shutdown was a reset, and the next start switched the tablet off. Here ResetSystem tells the power chip itself;
that reset is only what is left if it does not work.

What changes in that link:
  reset.o  of this directory in place of ../boot-merge-2's
  map.o    the touch code's list of run-time register pages (touch-efi/overlay/mocha_touch_map.c) with five places, not four
  menu.o   the same source with another version number to show
start.o and card.o are the very objects that ran on the board.

../boot-merge-2/build.py, loaded unchanged, does the link and runs its own checks on it. Replaced or added here:
  * ResetSystem on the linked image has no call, no privileged instruction and no stack; it returns only if the page of the
    PMC is not there; and one address in it has to be moved
  * U-Boot's own code for "power off", from the image that switched this tablet off from its menu on 2026-12-22 and from this
    link, and ResetSystem run on one model of the I2C controller and the power chip: the same register accesses, one for one
  * ResetSystem as Windows reaches it, moved by the board's SetVirtualAddressMap: a shutdown writes the charger mask bit
    and the off register and nothing else; for every way in which that can go wrong it ends in the old reset, in bounded
    time, and leaves the reason; the other reset types make the same accesses as before
  * the list with five places: the linked function, and the one of the second version, against the rules written down once
    more here, on the same made-up memory maps
  * the chains of ../boot-merge-2 with a power chip that does not answer, and shutdowns with one that does

  build.py               print the receipt
  build.py --write       write receipt.json and the output directory (both must not exist)
  build.py --verify      rebuild and compare with both
  build.py --emulate DIR debugging aid: emulate a kept link only; not a receipt (MOCHA_KEEP=DIR keeps one)

MOCHA_TMP names another directory for the temporary build tree (default /var/tmp; it needs several GB).

Host only. No boot image is packed here; nothing runs on a device; no card is read or written.
"""
import argparse, contextlib, functools, hashlib, importlib.util, json, os, random, re, struct, sys, tempfile, types
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
M2DIR = TRIAD / 'boot-merge-2'
OUT = ROOT / 'build/windows-triad-r7/ap-desk4-merge-3'
RECEIPT = HERE / 'receipt.json'
SECOND = ROOT / 'build/windows-triad-r7/ap-desk4-merge-2'
MENU1 = ROOT / 'build/windows-triad-r7/ap-desk4-menu-1'
MAP_SOURCE = ROOT / 'touch-efi/overlay/mocha_touch_map.c'
UBOOT = ROOT / 'build/u-boot-src'
SHUTDOWN_FIELD = TRIAD / '2026-12-24-ap-desk4-merge-2-shutdown-field-2.json'
RESTART_FIELD = TRIAD / '2026-12-24-ap-desk4-merge-2-restart-field.json'
WINDOWS_FIELD = TRIAD / '2026-12-24-ap-desk4-merge-2-windows-field-2.json'
OFF_FIELD = TRIAD / '2026-12-22-ap-desk4-menu-1-field-5.json'
PINNED = {
    M2DIR / 'build.py': 'd6644a1b9b19bf8a32812ca7b6215d53fadbec86d5272496a7c2312be642026e',
    M2DIR / 'receipt.json': '6f23f34e6d2324f28c2ec26ed6a054bfd5f188a54156f0a63225a66a09e396a7',
    M2DIR / 'start.c': '7a9a91b786a807c56d073479c0d47e1416c7b9671f0ad0bbcd5afa988f9a255c',
    M2DIR / 'menu.c': '223998bc3d13b36f10a684de9d4d2eedba489f0df3d63078fc885872e9b8890c',
    M2DIR / 'reset.c': '6e1da6dc95ef359cff900715a93b63c63d230f7f30f5138b397c1cb03dba1158',
    M2DIR / 'merge.h': 'c5fd07358f566d25ac707a93d2e27da101fb149e1f7ecdb56741e8cf805aa545',
    M2DIR / 'assets.py': 'bbbc5931757a1747065b9709c1c85dc2bee8fddd32e12a33d84df0e9b87e0e48',
    SECOND / 'firmware.bin': '830b2f6f1be16a61cc73feae8f31c70a37dc2875d000737da28fd9b831faf22d',
    SECOND / 'firmware.nm': 'a1213e774c08a34c1fc20a553fcba81f610ab09518682be4b12a9d92d2db146b',
    MENU1 / 'firmware.bin': '0bd38467ff05f69fd368c945907a352cc25cc601d874825cb4559c10feae8cf4',
    MENU1 / 'firmware.nm': '3e11e0b03e6a635c5e8ae64a3a5a516130c6043c70b03ca18250393b129d8776',
    MAP_SOURCE: 'cdead5eb68ebb6f0fe1720e0390c197c5cca4e3f020e8f58ebdf9cf9dd12d960',
    ROOT / 'touch-efi/overlay/mocha_touch.h': '260d4ddd520c07065ed6353f20d7a151ee4dbc8f5022bc831bf3f825d6727f46',
    ROOT / 'touch-platform/mocha_touch_hw.h': 'c7dd7c20e35094c206d101b3bfb10c75cc5e7b44bf87b330a7f348a7c64ad474',
    UBOOT / 'drivers/sysreset/sysreset_palmas.c': '04ff2d47b623fc4165360ec0d33a0a3e54d2ab2f0ef5f27f41fc5815d2d64eb9',
    UBOOT / 'drivers/i2c/tegra_i2c.c': 'f43579e25ec8a318daec923d4a1e2d94b906042b6680b3c187a26ac04fbed8a5',
    UBOOT / 'include/power/palmas.h': '71110d8edd28311bc074b3bcf5cbbaca50221ef0a7a27dc0a8a88ddee50a8beb',
    UBOOT / 'arch/arm/include/asm/arch-tegra/tegra_i2c.h': 'db120469c429b3315b5a37cd6442368287d4495c4c59654eda1bb9121a3bf3de',
    SHUTDOWN_FIELD: '47ec51b47ae82ca0c8bf3b0f8a8ced94d56aabada6fd8efb6dfd6d11da3b4734',
    RESTART_FIELD: '2484dbe94d0db65242387384d1465926b3e080cce541dd1eaaa2650027b09cc0',
    WINDOWS_FIELD: '197ae55c64ff370775730d08ce82fe1344fc5410a3a0408420734b0ea3c26942',
    OFF_FIELD: '23c0847605833f2c6642f2ba98a5105af7019e81ce8bd98fa792e90afa4cb33a',
}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


for _p, _d in PINNED.items():
    if hashlib.sha256(_p.read_bytes()).hexdigest() != _d:
        raise SystemExit(f'FAIL: pinned file changed: {_p}')
m2 = load('mocha_merge_build_2', M2DIR / 'build.py')
assets = load('mocha_merge_assets_3', HERE / 'assets.py')
bm, hp, d4, fw, ab, require = m2.bm, m2.hp, m2.d4, m2.fw, m2.ab, m2.require
sha, digest, together, M32 = m2.sha, m2.digest, m2.together, m2.M32
CAR, PMC, RTC, NOTE, NOTE_NOT, SCRATCH0, CNTRL = m2.CAR, m2.PMC, m2.RTC, m2.NOTE, m2.NOTE_NOT, m2.SCRATCH0, m2.CNTRL
COLD, WARM, SHUTDOWN, PLATFORM = m2.COLD, m2.WARM, m2.SHUTDOWN, m2.PLATFORM
SECOND_RECEIPT = json.loads((M2DIR / 'receipt.json').read_text())
two = types.SimpleNamespace(assets=m2.assets, compile_objects=m2.compile_objects, with_ours=m2.with_ours, emulate_chain=m2.emulate_chain)
PLACES = ('#define MAX_WINDOWS 4\n', '#define MAX_WINDOWS 5\n')


# ---- the objects ----

def compile_objects(work):
    """Those of the second version, with another number in the menu, and with ResetSystem and the list of this one."""
    spr, head, objs, card = two.compile_objects(work)
    ran = SECOND_RECEIPT['link']['objects']
    require([n for n in objs if sha(objs[n]) != ran[n]] == ['menu'], 'objects of the second version')
    other = work / 'menu-of-second'
    other.mkdir()
    (other / 'menu_assets.h').write_text(two.assets.header(two.assets.sprites()))
    fw.compile_object('common/.main.o.cmd', M2DIR / 'menu.c', other / 'menu.o', ('-I' + str(M2DIR), '-I' + str(other), '-Werror'))
    require(sha(other / 'menu.o') == ran['menu'], 'menu.c with the pictures of the second version is not the object that ran')
    objs['reset'] = work / 'merge-reset-3.o'
    fw.compile_object('common/.main.o.cmd', HERE / 'reset.c', objs['reset'], ('-Werror',))
    text, five = MAP_SOURCE.read_text(), work / 'list-of-five'
    require(text.count(PLACES[0]) == 1 and len(re.findall(r'\bMAX_WINDOWS\b', text)) == 4, 'mocha_touch_map.c')
    five.mkdir()
    (five / MAP_SOURCE.name).write_text(text.replace(*PLACES))
    flags = (*fw.TOUCH_FLAGS, '-I' + str(MAP_SOURCE.parent), '-I' + str(ROOT / 'touch-platform'), '-Werror')
    objs['map'] = five / 'merge-map.o'
    for source, target in ((MAP_SOURCE, five / 'four.o'), (five / MAP_SOURCE.name, objs['map'])):
        fw.compile_object(fw.EFI / '.efi_var_common.o.cmd', source, target, flags)
    return spr, head, objs, card


def with_ours(inputs, extra_wrap, objs):
    inputs, extra_wrap = two.with_ours(inputs, extra_wrap, objs)
    old = [x for x in inputs if Path(x).name == 'mocha_touch_map.o']
    require(len(old) == 1 and sha(old[0]) == sha(objs['map'].with_name('four.o')), 'mocha_touch_map.c does not give the object in the link')
    inputs[inputs.index(old[0])] = str(objs['map'])
    return inputs, extra_wrap


m2.assets, m2.compile_objects, m2.with_ours = assets, compile_objects, with_ours


# ---- the power chip and its I2C controller ----

BUS = 0x7000d000                                 # I2C5
CLOCKS_ON, IN_RESET, I2C5 = CAR + 0x014, CAR + 0x008, 1 << 15      # CLK_OUT_ENB_H, RST_DEVICES_H, and its bit there
WHY_AT = PMC + 0xaec                             # SCRATCH115
FIRST, SECOND_PAGE, DEV_CTRL, INT3_MASK, VBUS = 0x58, 0x59, 0xa0, 0x1b, 0x80
NO_ACK, LOST, FINISHED = 1 << 3, 1 << 2, 1 << 7
SLAVE_SIDE = 0x00800000
POLLS = 200000                                   # as in reset.c
REASONS = [None, 'not mapped', 'clock off or in reset', 'controller not as U-Boot leaves it', 'word never left the FIFO', 'nothing received',
           'refused or never finished', 'power still on']


@functools.lru_cache(None)
def bus_layout():
    """Offsets and numbers of U-Boot's drivers, from the compiler that builds the firmware."""
    names = dict({'dev_' + k: f'offsetof(struct udevice, {v})' for k, v in dict(
                      driver='driver', parent='parent', priv='priv_', parent_plat='parent_plat_', uclass_priv='uclass_priv_').items()},
                 **{'bus_' + k: f'offsetof(struct i2c_bus, {k})' for k in ('id', 'control', 'regs', 'type')},
                 **{k: f'offsetof(struct dm_i2c_chip, {k})' for k in ('chip_addr', 'offset_len', 'flags', 'chip_addr_offset_mask')},
                 trans_len='offsetof(struct uc_pmic_priv, trans_len)', chip2='offsetof(struct palmas_priv, chip2)',
                 cnfg='offsetof(struct i2c_ctlr, cnfg)', tx='offsetof(struct i2c_ctlr, control.tx_fifo)', rx='offsetof(struct i2c_ctlr, control.rx_fifo)',
                 fifo='offsetof(struct i2c_ctlr, control.fifo_status)', status='offsetof(struct i2c_ctlr, control.int_status)',
                 type_114='TYPE_114', power_off='SYSRESET_POWER_OFF', biggest='sizeof(struct udevice) > sizeof(struct i2c_bus) ? '
                 'sizeof(struct udevice) : sizeof(struct i2c_bus)', no_ack='I2C_INT_NO_ACK_MASK', lost='I2C_INT_ARBITRATION_LOST_MASK',
                 finished='I2C_INT_XFER_COMPLETE_MASK')
    with tempfile.TemporaryDirectory(prefix='mocha-bus-', dir=os.environ.get('MOCHA_TMP', '/var/tmp')) as tmp:
        src = Path(tmp) / 'bus.c'
        src.write_text('#include "drivers/i2c/tegra_i2c.c"\n#include <sysreset.h>\n#include <power/pmic.h>\n#include <power/palmas.h>\n'
                       '#include <linux/stddef.h>\nconst unsigned int mm_offs[] __attribute__((section(".mmoffs"), used)) = {'
                       + ', '.join(names.values()) + '};\n')
        fw.compile_object('common/.main.o.cmd', src, src.with_suffix('.o'), ('-I' + str(UBOOT),))
        fw.run([d4.pfx + 'objcopy', '-O', 'binary', '-j', '.mmoffs', src.with_suffix('.o'), src.with_suffix('.bin')])
        lay = dict(zip(names, struct.unpack(f'<{len(names)}I', src.with_suffix('.bin').read_bytes())))
    require((lay['no_ack'], lay['lost'], lay['finished']) == (NO_ACK, LOST, FINISHED) and lay['biggest'] <= 0x100, f'bus layout: {lay}')
    return lay


class PowerBus:
    """The controller in packet mode with the TPS65913 behind it, as far as tegra_i2c.c and palmas.h tell: three header
    words, then the bytes to write; the first byte sent names the register. Only the two registers of the power-off exist.

    mask: what INT3_MASK holds. slow: how many times a state is read before it changes. stays_on: the chip takes the order,
    but the power does not go. fails: packet -> what goes wrong with it. cnfg, fifo: CNFG and, if given, a FIFO state that does not change."""
    FAILS = ('no answer', 'no answer, word left', 'arbitration lost', 'word never leaves', 'nothing comes', 'never finishes',
             'comes, no answer after it', 'comes, arbitration lost after it')

    def __init__(self, mask=0, slow=0, stays_on=False, fails=None, cnfg=0xc00, fifo=None):
        self.lay, self.slow, self.stays_on, self.fails, self.cnfg, self.fifo = bus_layout(), slow, stays_on, dict(fails or {}), cnfg, fifo
        require(set(self.fails.values()) <= set(self.FAILS), 'kind of failure')
        self.chips = {FIRST: {DEV_CTRL: 0x01}, SECOND_PAGE: {INT3_MASK: mask}}
        self.pointer = {FIRST: None, SECOND_PAGE: None}
        self.level, self.latched = 0x02, 0xc0    # a request for more words, always there; what the last transfer of U-Boot left
        self.words, self.packets, self.came = [], [], []
        self.stuck, self.held, self.off = False, None, False
        self.wait = dict(sent=0, came=0, finished=0)
        self.outcome = 0

    def later(self, what):
        """True while a state still has to be read a few times more."""
        if self.wait[what]:
            self.wait[what] -= 1
            return True
        return False

    def read(self, at):
        lay = self.lay
        if at == lay['cnfg']:
            return self.cnfg
        if at == lay['fifo']:                    # the upper half is about the slave side, which nobody uses
            if self.fifo is not None:
                return SLAVE_SIDE | self.fifo
            waiting = len(self.words) or int(self.stuck) or int(self.later('sent'))
            return SLAVE_SIDE | (8 - waiting) << 4 | (0 if self.later('came') else len(self.came))
        if at == lay['status']:
            if not self.later('finished'):
                self.latched, self.outcome = self.latched | self.outcome, 0
            return self.latched | self.level
        require(at == lay['rx'] and self.came, f'read of the controller at {at:#x}')
        return self.came.pop(0)

    def write(self, at, value):
        if at == self.lay['status']:
            self.latched &= ~value
            return
        require(at == self.lay['tx'], f'write to the controller at {at:#x}')
        require(not self.stuck and not self.off and self.fifo is None, 'a word for a controller that is stuck')
        self.words.append(value)
        if len(self.words) >= 3:
            n = (self.words[1] & 0xfff) + 1
            if self.words[2] >> 19 & 1 or len(self.words) == 3 + (n + 3) // 4:
                self.packet(n)

    def packet(self, n):
        head, size, target, *data = self.words
        reads, more, address = target >> 19 & 1, target >> 16 & 1, target & 0x3ff
        # protocol I2C, packet 1, controller 0, as U-Boot numbers this bus
        require((head, size) == (0x00010010, n - 1) and not target & ~0x903ff and address & 1 == reads, f'packet {[hex(w) for w in self.words]}')
        require(self.held in (None, address >> 1), 'a repeated start for another chip')
        self.held = address >> 1 if more else None
        self.words, chip = [], self.chips.get(address >> 1)
        self.packets.append([hex(address), n])
        fails = self.fails.get(len(self.packets))
        self.wait = dict(sent=self.slow, came=self.slow, finished=self.slow)
        self.stuck = fails in ('no answer, word left', 'word never leaves')
        if chip is None or fails in ('no answer', 'no answer, word left', 'arbitration lost'):
            self.outcome = LOST if fails == 'arbitration lost' else NO_ACK
            return
        if fails in ('word never leaves', 'nothing comes'):
            return
        self.outcome = {'never finishes': 0, 'comes, no answer after it': NO_ACK, 'comes, arbitration lost after it': LOST}.get(fails, FINISHED)
        if reads:
            require(n == 1 and self.pointer[address >> 1] in chip, 'a read of another register')
            self.came = [chip[self.pointer[address >> 1]]]
            return
        first, *rest = b''.join(struct.pack('<I', w) for w in data)[:n]
        require(first in chip and len(rest) <= 1, f'register {first:#x} of chip {address >> 1:#x}')
        self.pointer[address >> 1] = first
        for b in rest:
            chip[first] = b
        self.off = not self.stays_on and not self.chips[FIRST][DEV_CTRL] & 1


class Log(list):
    """Register accesses in order; the same read made again and again is one entry [kind, address, value, times]."""
    def add(self, kind, address, value):
        if self and kind == 'r' and self[-1][:3] == [kind, address, value]:
            self[-1][3] += 1
        else:
            self.append([kind, address, value, 1])


def connect(uc, at, now):
    """Put the controller now.bus on a page of the emulator, its accesses into now.log. When the power goes, the run ends."""
    def read(_, offset, size, __):
        require(size == 4 and not offset & 3 and now.bus is not None, f'read of the power bus at {offset:#x}')
        value = now.bus.read(offset)
        now.log.add('r', BUS + offset, value)
        return value

    def write(_, offset, size, value, __):
        require(size == 4 and not offset & 3 and now.bus is not None, f'write to the power bus at {offset:#x}')
        now.log.add('w', BUS + offset, value)
        now.bus.write(offset, value)
        if now.bus.off:
            uc.emu_stop()
    uc.mmio_map(at, 0x1000, read, None, write, None)


def driver_off(image, symbols, bus):
    """U-Boot's own way to switch off, from the sysreset driver down to the registers, on the model. The devices are made up here."""
    import handoff_check as hc
    board, lay, log, waited = hc.board, bus_layout(), Log(), [0]
    vm = board.Replay(image, symbols)
    free = iter(range(board.SCRATCH + 0x4000, board.SCRATCH + 0xc000, 0x100))

    def block(**fields):
        at = next(free)
        for name, value in fields.items():
            vm.put(at + lay[name], value)
        return at

    def chip(address, **more):
        return block(dev_parent=controller, dev_parent_plat=block(chip_addr=address, offset_len=1), **more)
    controller = block(dev_driver=vm.s['_u_boot_list_2_driver_2_i2c_tegra'],
                       dev_priv=block(bus_id=0, bus_control=BUS + lay['tx'], bus_regs=BUS, bus_type=lay['type_114']))
    pmic = chip(FIRST, dev_driver=vm.s['_u_boot_list_2_driver_2_pmic_palmas'], dev_priv=block(chip2=chip(SECOND_PAGE)),
                dev_uclass_priv=block(trans_len=1))
    vm.intercept('udelay', lambda us, *_: waited.__setitem__(0, waited[0] + us) or 0)
    connect(vm.uc, BUS, types.SimpleNamespace(bus=bus, log=log))
    try:
        vm.run(vm.s['palmas_sysreset_request'], (block(dev_parent=pmic), lay['power_off']), count=5_000_000)
        end = 'returned'
    except ValueError:
        require(bus.off, 'the driver did not come back')
        end = 'off'
    return end, log, waited[0]


def nm_symbols(text):
    return {f[2]: (int(f[0], 16), f[1], 0) for f in (line.split() for line in text.splitlines()) if len(f) == 3}


# ---- emulation: ResetSystem ----

# page -> (first register registered, bytes, where Windows puts it here). The last two are neighbours, in Windows' map too.
PAGES = {'clocks': (0x60006358, 0x70, 0x41000358), 'keys': (0x6000d434, 4, 0x42000434), 'touch': (0x7000c700, 0x70, 0x43000700),
         'power': (BUS, 0x70, 0x46000000), 'pmc': (PMC, m2.PAGE_USED, 0x46001000)}
TOUCH_PAGES = ('clocks', 'keys', 'touch')
BEFORE = {SCRATCH0: 0xc0000102, CNTRL: 0x00030a00, NOTE: 0x11111111, NOTE_NOT: 0x22222222, WHY_AT: 0x33333333}


def reset_machine(work, started=1000, quick=0, clocks=m2.CLOCKS_L, touch=True, refused=(), missing=(), one_piece=False):
    """The linked ResetSystem as Windows reaches it: registered at boot, moved by the board's SetVirtualAddressMap, and the firmware's
    own addresses gone. From ../boot-merge-2/build.py. Returns a function that calls it once, and facts.

    touch: the touch code has registered its pages. refused: pages that efi_add_memory_map takes no entry for. missing: pages that
    Windows' map has no entry for. one_piece: 'power' and 'pmc' in one entry, as U-Boot joins neighbours of one kind."""
    import handoff_check as hc
    from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
    board = hc.board
    symbols = board.syms(work / 'firmware.elf')
    desc = struct.Struct('<IIQQQQ')
    vm = hc.machine(work / 'firmware.bin', symbols)
    s, uc = vm.s, vm.uc
    for name in ('__efi_entry_check', '__efi_exit_check', 'puts', 'printf', 'mocha_touch_platform_init', 'mocha_touch_decoder_init',
                 'mocha_touch_decoder_evidence'):
        vm.intercept(name, lambda *_: 0)
    vm.intercept('mocha_touch_platform_stage', lambda *_: 17)
    vm.run(s['mocha_touch_init'])
    added, seen = [], []

    def add(base, high, size, kind):
        added.append((base, high, size, kind))
        return 0x80000009 if any(PAGES[p][0] == base for p in refused) else 0
    vm.intercept('efi_add_memory_map', add)
    hw, ours = s['mocha_touch_hw'], s['mocha_reset_pmc']
    slots = dict(clocks=hw + 4, keys=hw + 8, touch=hw, pmc=ours, power=ours + 12)
    for p in TOUCH_PAGES:
        vm.put(slots[p], PAGES[p][0])
        if touch:
            require(vm.run(s['mocha_touch_add_mmio'], (slots[p], PAGES[p][1])) == (0x80000009 if p in refused else 0), 'touch MMIO registration')
    before, asked = len(added), touch and 'clocks' not in refused      # without the clock registers the power bus is not even asked for
    fields = lambda at: [vm.get(at + n) for n in range(0, 20, 4)]
    require(fields(ours) == [PMC, 0, 0, 0, 0], 'the structure before its start')
    for p in (CAR, PMC):
        uc.mem_map(p, 0x1000)
    vm.put(RTC, started)
    vm.put(s['mocha_menu_quick'], quick)
    vm.put(CAR + 0x10, clocks)
    switch_on = [('read', CAR + 0x10), ('write', CAR + 0x10)] + [('read', CAR + 0x10)] * 64
    note_io = lambda u, op, a, n, *_: seen.append(('write' if op == UC_MEM_WRITE else 'read', a))
    hooks = [uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, note_io, begin=p, end=p + 0xfff) for p in (CAR, PMC)]
    require(vm.run(s['efi_reset_system_init']) == 0, 'the start of ResetSystem')     # the power bus is not mapped here: a touch would show
    want = [(PMC, 0, m2.PAGE_USED, 0)] + ([(BUS, 0, 0x70, 0)] if asked else [])
    kept = [0 if 'pmc' in refused else PMC, started, quick, BUS if asked and 'power' not in refused else 0, slots['clocks'] - ours & M32]
    require(added[before:] == want and fields(ours) == kept and vm.get(CAR + 0x10) == clocks | m2.RTC_CLOCK and
            seen == [('read', CAR + 0x10), *([] if clocks & m2.RTC_CLOCK else switch_on), ('read', RTC)], f'registration: {added[before:]} {seen}')
    for h in hooks:
        uc.hook_del(h)
    for p in (CAR, PMC):
        uc.mem_unmap(p, 0x1000)
    listed = [p for p in PAGES if p not in refused and (touch or p == 'pmc') and (asked or p != 'power')]
    rt, systab = s['efi_runtime_services'], s['systab']
    vm.run(s['efi_variables_boot_exit_notify'])
    vm.run(s['efi_runtime_detach'])
    require(vm.get(rt + 64) == s['efi_reset_system'] and vm.get(rt + 40) == s['winprobe_set_virtual_address_map'], 'detached run-time slots')
    old, alias = vm.base, 0xa1000000
    n = (s['__efi_runtime_stop'] - old + 4095) // 4096
    maps = [desc.pack(5, 0, old, alias, n, 1 << 63 | 8), desc.pack(6, 0, board.POOL, 0x30000000, 1, 1 << 63 | 8)]
    maps += [desc.pack(11, 0, PAGES[p][0] & ~4095, PAGES[p][2] & ~4095, 2 if one_piece and p == 'power' else 1, 1 << 63 | 1)
             for p in listed if p not in missing and not (one_piece and p == 'pmc')]
    uc.mem_write(board.DESC, b''.join(maps))
    require(vm.run(vm.get(rt + 40), (len(maps) * desc.size, desc.size, 1, board.DESC)) == 0, 'the board SetVirtualAddressMap failed')
    uc.mem_map(alias, 4096 * n)
    uc.mem_write(alias, bytes(uc.mem_read(old, 4096 * n)))
    uc.mem_unmap(old, vm.image_size)
    delta = alias - old
    rt = vm.get(systab + delta + 56)
    vm.crc(rt)
    target = vm.get(rt + 64)
    require(target == s['efi_reset_system'] + delta, 'ResetSystem slot after the map')
    whole = not set(missing) & set(listed)       # one page missing: every slot in the list is emptied
    moved = {p: vm.get(slots[p] + delta) for p in PAGES}
    require(moved == {p: PAGES[p][2] * whole if p in listed else PAGES[p][0] if p in TOUCH_PAGES else 0 for p in PAGES}, f'moved slots {moved}')
    there = [p for p in listed if whole]
    pages = {p: (PAGES[p][0] & ~4095, PAGES[p][2] & ~4095) for p in ('clocks', 'pmc') if p in there}      # as memory, with hooks
    for _, va in pages.values():
        uc.mem_map(va, 0x1000)
    now = types.SimpleNamespace(bus=None, log=None)
    if 'power' in there:
        connect(uc, PAGES['power'][2], now)
    lo, hi = target, target + symbols['efi_reset_system'][2]

    def call(kind, seconds, bus=None, tick=None, clock_on=I2C5, in_reset=M32 ^ I2C5, count=True):
        """bus: the power bus, None if it must not be touched. tick: how many reads of the RTC make a second; None: it stands still;
        0: that too, and its reads are not noted, for very many of them. clock_on, in_reset: the two clock registers.
        count: count the instructions, which takes long when a wait runs to its end."""
        log, steps, reads, ended = Log(), [0], [0], []
        now.bus, now.log = bus, log
        values = {CLOCKS_ON: clock_on, IN_RESET: in_reset, RTC: seconds, **BEFORE}
        for pa, va in pages.values():
            for a, v in values.items():
                if a & ~4095 == pa:
                    vm.put(a - pa + va, v)

        def access(_, op, a, size, value, page):
            pa, va = page
            a = a - va + pa
            require(size == 4 and a in values, f'ResetSystem: {size} bytes at {a:#x}')
            if op == UC_MEM_WRITE:
                log.add('w', a, value & M32)
                if a == CNTRL and value & m2.MAIN_RST:
                    ended.append('reset')
                    uc.emu_stop()                # the board resets here
                return
            if a == RTC and tick:
                reads[0] += 1
                if reads[0] % tick == 0:
                    vm.put(a - pa + va, vm.get(a - pa + va) + 1 & M32)       # seen by this read
            log.add('r', a, vm.get(a - pa + va))

        def stray(_, what, a, *__):
            raise ValueError(f'ResetSystem: a stray access or jump, {a if what in (16, 17) else what:#x}')
        hooks = []
        for page in pages.values():
            pa, va = page
            parts = [(va, va + RTC - PMC - 1), (va + RTC - PMC + 4, va + 0xfff)] if pa == PMC and tick == 0 else [(va, va + 0xfff)]
            hooks += [uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access, page, begin=a, end=b) for a, b in parts]
        hooks += [uc.hook_add(UC_HOOK_MEM_WRITE, stray, begin=alias, end=alias + 4096 * n - 1),
                  uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, stray, begin=board.SCRATCH, end=board.SCRATCH + 0xffff),      # no stack
                  uc.hook_add(UC_HOOK_CODE, stray, begin=alias, end=lo - 1), uc.hook_add(UC_HOOK_CODE, stray, begin=hi, end=alias + 4096 * n - 1)]
        if count:
            hooks.append(uc.hook_add(UC_HOOK_CODE, lambda *_: steps.__setitem__(0, steps[0] + 1), begin=lo, end=hi - 1))
        for r, v in zip(board.REGS, (kind, 0, 0, 0)):
            uc.reg_write(r, v)
        uc.reg_write(board.UC_ARM_REG_SP, board.SCRATCH + 0xf000)
        uc.reg_write(board.UC_ARM_REG_LR, board.RETURN)
        uc.emu_start(target, board.RETURN, timeout=60_000_000)
        for h in hooks:
            uc.hook_del(h)
        if bus is not None and bus.off:
            ended.append('off')
        if uc.reg_read(board.UC_ARM_REG_PC) == board.RETURN:
            ended.append('returned')
        require(len(ended) == 1, f'ResetSystem came to no end: {ended}')
        left = {a: vm.get(a - PMC + pages['pmc'][1]) for a in BEFORE} if 'pmc' in pages else {}
        return types.SimpleNamespace(end=ended[0], left=left, log=log, steps=steps[0] if count else None)
    return call, dict(registered=[[hex(a), hex(size)] for a, _, size, _ in added[before:]], slots_after_map={p: hex(v) for p, v in moved.items()},
                      before_windows=['read clock word' + ('' if clocks & m2.RTC_CLOCK else ', switch the RTC clock on, wait'), 'read RTC seconds'])


RESET = [['r', SCRATCH0, 0xc0000102, 1], ['w', SCRATCH0, 0x00000100, 1], ['r', CNTRL, 0x00030a00, 1], ['w', CNTRL, 0x00030a10, 1]]
CHECKS = [['r', CLOCKS_ON], ['r', IN_RESET], ['r', BUS + 0x60], ['r', BUS]]


def with_note(note):
    return [['w', NOTE, note, 1], ['w', NOTE_NOT, ~note & M32, 1], *RESET]


def packets(mask):
    """What goes into the FIFO for each packet."""
    return [[0x00010010, 0, 0x000100b2, INT3_MASK], [0x00010010, 0, 0x000800b3], [0x00010010, 1, 0xb2, INT3_MASK | (mask | VBUS) << 8],
            [0x00010010, 1, 0xb0, DEV_CTRL]]


def why(packet, reason, status=0):
    return 0x4f460000 | packet << 12 | reason << 8 | status


def shutdown_cases():
    """name -> (the way things are, packets that go out, the reason left). Reasons are numbered as in reset.c."""
    fails = lambda k, what: dict(bus=lambda: PowerBus(mask=0x21, fails={k: what}))
    still = lambda **kw: dict(bus=lambda: PowerBus(mask=0x21, stays_on=True, **kw))
    odd = lambda **kw: dict(bus=lambda: PowerBus(mask=0x21, **kw))
    on, off = 0x5a5a0000 | I2C5, M32 ^ I2C5
    cases = {
        'clock off': (dict(clock_on=off, in_reset=off), 0, why(0, 2)),
        'in reset': (dict(clock_on=on, in_reset=I2C5), 0, why(0, 2)),
        **{f'mode register {v:#x}': (odd(cnfg=v), 0, why(0, 3, 0x80)) for v in (0, 0x400, 0x800, 0x2c00 ^ 0x400, 0xe00, 0x2e08)},
        **{f'FIFO register {v:#x}': (odd(fifo=v), 0, why(0, 3, v)) for v in (0x70, 0x00, 0x81, 0x78)},
        **{f'packet {k}: no answer': (fails(k, 'no answer'), k, why(k, {1: 6, 2: 5, 3: 6, 4: 7}[k], 0x0a)) for k in (1, 2, 3, 4)},
        **{f'packet {k}: no answer, word left': (fails(k, 'no answer, word left'), k, why(k, {1: 4, 3: 4, 4: 7}[k], 0x0a)) for k in (1, 3, 4)},
        **{f'packet {k}: arbitration lost': (fails(k, 'arbitration lost'), k, why(k, {1: 6, 2: 5, 3: 6, 4: 7}[k], 0x06)) for k in (1, 2, 3, 4)},
        **{f'packet {k}: word never leaves': (fails(k, 'word never leaves'), k, why(k, {1: 4, 2: 5, 3: 4, 4: 7}[k], 0x02)) for k in (1, 2, 3, 4)},
        'packet 2: nothing comes': (fails(2, 'nothing comes'), 2, why(2, 5, 0x02)),
        'packet 2: comes, no answer after it': (fails(2, 'comes, no answer after it'), 2, why(2, 6, 0x0a)),
        'packet 2: comes, arbitration lost after it': (fails(2, 'comes, arbitration lost after it'), 2, why(2, 6, 0x06)),
        **{f'packet {k}: never finishes': (fails(k, 'never finishes'), k, why(k, 6, 0x02)) for k in (1, 2, 3)},
        'every state shows late, power stays on': (still(slow=5000), 4, why(4, 7, 0x02)),
        'power stays on': (still(), 4, why(4, 7, 0x82)),
        'power stays on, counter runs over': (dict(still(), seconds=M32), 4, why(4, 7, 0x82)),
        'power stays on, RTC stands still': (dict(still(), tick=0), 4, why(4, 7, 0x82)),
    }
    return cases


def one_shutdown(call, name, how, sent, reason):
    """A shutdown that does not switch off: the reason, the note and the reset of the second version, after a bounded wait."""
    how = dict(how)
    bus, seconds = how.pop('bus', lambda: None)(), how.pop('seconds', 5000)
    r = call(SHUTDOWN, seconds, bus=bus, count=False, **{'tick': 1000, **how})
    tail = [['w', WHY_AT, reason, 1], *with_note(m2.NOTE_OFF)]
    require(r.end == 'reset' and r.log[-len(tail):] == tail, f'{name}: {r.end}, {[[hex(x) for x in e[1:]] for e in r.log[-len(tail):]]}, wanted {reason:#x}')
    body = r.log[:-len(tail)]
    status = [e for e in body if e[0] == 'w' and e[1] == BUS + 0x68]
    fifo = [[e[2]] * e[3] for e in body if e[0] == 'w' and e[1] == BUS + 0x50]
    require(sum(fifo, []) == sum(packets(0x21)[:sent], []) and len(status) == sent and
            all(e[1] in (BUS + 0x50, BUS + 0x68) for e in body if e[0] == 'w'), f'{name}: writes {body}')
    clock = [e for e in body if e[1] == RTC]
    require(bool(clock) == (sent == 4 and how.get('tick') != 0) and [e[1] for e in body if e[1] in (CLOCKS_ON, IN_RESET)] == (
        [] if reason == why(0, 1) else [CLOCKS_ON] if name == 'clock off' else [CLOCKS_ON, IN_RESET]), f'{name}: reads {body}')
    if clock:                                    # from the first look at the counter two ticks go by, not one
        require(sum(e[3] for e in clock) in range(1000, 2002) and [e[2] - clock[0][2] & M32 for e in clock] == [0, 1, 2], f'{name}: {clock}')
        last = max(i for i, e in enumerate(body) if e[0] == 'w')
        require(all(e[1] == RTC for e in body[last + 1:-1]) and body[-1][:2] == ['r', BUS + 0x68], f'{name}: after the last word {body[last + 1:]}')
    polls = max([e[3] for e in body if e[1] != RTC], default=0)
    refused = reason >> 8 & 15 == 6 and reason & (NO_ACK | LOST)
    require(polls <= (2 if refused else POLLS + 1), f'{name}: {polls} reads of one state')      # a refusal ends the wait at once
    return dict(reason=hex(reason), says=REASONS[reason >> 8 & 15], packets_sent=sent, reads_of_the_bus=sum(e[3] for e in body if e[0] == 'r' and e[1] != RTC),
                reads_of_the_clock=sum(e[3] for e in clock) if how.get('tick') != 0 else 'not counted, up to 20 million', then='note and reset as in the second version')


def emulate_reset(work):
    """Every type of reset, and a shutdown under all sorts of conditions, on the real linked code."""
    jobs = []

    def restarts(quick, label, started, ran, clocks=m2.CLOCKS_L):
        call, made = reset_machine(work, started, quick, clocks=clocks)
        now, found = started + ran & M32, {}
        for kind, name in ((COLD, 'cold'), (WARM, 'warm'), (PLATFORM, 'platform')):
            note = m2.NOTE_WINDOWS | (quick + 1 & 0xff if ran < m2.QUICK_SECONDS else 0)
            r = call(kind, now)                  # the power bus must not be touched, nor the clock registers
            require(r.end == 'reset' and r.log == [['r', RTC, now, 1], *with_note(note)] and r.left[WHY_AT] == BEFORE[WHY_AT],
                    f'ResetSystem {name}, {quick} quick before, {label}: {r.log}')
            found[name] = dict(note=hex(note), instructions=r.steps)
        return {f'{quick} quick restarts before, {label}': found}, {'RTC clock found off' if clocks != m2.CLOCKS_L else 'as usual': made}, {}
    for quick in (0, 1, 2, 3, 254, 255):
        for label, started, ran in (('at once', 1000, 0), ('after 299 s', 1000, 299), ('after 300 s', 1000, 300), ('after a day', 1000, 86400),
                                    ('counter runs over, 40 s', M32 - 9, 40), ('counter runs over, 400 s', M32 - 9, 400)):
            jobs.append(lambda q=quick, a=label, b=started, c=ran: restarts(q, a, b, c))
    jobs.append(lambda: restarts(0, 'after 40 s, RTC clock found off', 1000, 40, m2.CLOCKS_L & ~m2.RTC_CLOCK))
    cases = shutdown_cases()
    slow = [n for n, (how, *_) in cases.items() if how.get('tick') == 0]
    rest = [n for n in cases if n not in slow]

    def shutdowns(names):
        call, _ = reset_machine(work)
        return {}, {}, {n: one_shutdown(call, n, *cases[n]) for n in names}
    for names in [slow, *(rest[i::5] for i in range(5))]:
        jobs.append(lambda names=names: shutdowns(names))

    def pages(name, fallback, **how):
        """Something about the pages is not as usual."""
        call, made = reset_machine(work, **how)
        if fallback == 'returned':
            seen = [call(kind, 5000) for kind in range(4)]
            require(all(r.end == 'returned' and not r.log and r.steps <= 10 for r in seen), f'{name}: {[r.log for r in seen]}')
            return {}, {name: made}, {name: dict(returned=True, instructions=[r.steps for r in seen], reset_types=[0, 1, 2, 3])}
        if fallback == 'no bus':
            r = call(WARM, 5000)
            require(r.end == 'reset' and r.log == [['r', RTC, 5000, 1], *with_note(m2.NOTE_WINDOWS)], f'{name}: a restart {r.log}')
            return {}, {name: made}, {name: one_shutdown(call, name, {}, 0, why(0, 1))}
        bus = PowerBus(mask=0x21)
        r = call(SHUTDOWN, 5000, bus=bus)
        require(r.end == 'off' and not any(e[1] & ~4095 == PMC for e in r.log), f'{name}: {r.end}')
        return {}, {name: made}, {name: dict(ends='off', otherwise=one_shutdown(call, name, *cases['power stays on']))}
    jobs += [lambda: pages('power bus and PMC in one entry of the map', 'usual', one_piece=True),
             lambda: pages('touch pages not registered', 'no bus', touch=False),
             lambda: pages('power bus not taken into the memory map', 'no bus', refused=('power',)),
             lambda: pages('clock registers not taken into the memory map', 'no bus', refused=('clocks',)),
             lambda: pages('PMC not taken into the memory map', 'returned', refused=('pmc',)),
             *[lambda p=p: pages(f"page '{p}' missing from Windows' map", 'returned', missing=(p,)) for p in PAGES]]
    out, facts, shut = {}, {}, {}
    for found, made, ended in together(jobs):
        for to, new in ((out, found), (facts, made), (shut, ended)):
            require(to is facts or not set(to) & set(new), 'two cases with one name')
            to.update(new)
    require(len(shut) == len(cases) + 5 + len(PAGES) and len(out) == 37, 'cases')
    return dict(cases=out, registration=facts, shutdown_that_does_not_switch_off=shut, device_accesses=dict(
        restart=['read RTC seconds', 'write note', 'write its complement', 'read SCRATCH0', 'write it without the boot-mode bits', 'read CNTRL',
                 'write it with MAIN_RST'],
        shutdown=['read CLK_OUT_ENB_H and RST_DEVICES_H (I2C5: bit 15)', 'read FIFO status and CNFG of I2C5', 'four packets',
                  'only if the power stays on: two ticks of the RTC, then write SCRATCH115, and as for a restart but with the note for off']))


def emulate_off(work, tree):
    """U-Boot's own driver and ResetSystem switch off on the same model: the same accesses, one for one."""
    import handoff_check as hc

    def prop(path, name):
        hit = [tree[at:at + size] for p, n, at, size, _ in hp.walk(tree) if (p, n) == (path, name)]
        require(len(hit) == 1, f'{path} {name}')
        return hit[0]
    node, chip = '/i2c@7000d000', '/i2c@7000d000/tps65913@58'
    require(prop('/aliases', 'i2c0') == node.encode() + b'\0' and prop(node, 'reg')[:4] == struct.pack('>I', BUS) and
            prop(node, 'resets')[4:] == prop(node, 'clocks')[4:] == struct.pack('>I', 47) and prop(chip, 'reg') == struct.pack('>I', FIRST) and
            not [n for p, n, *_ in hp.walk(tree) if p.startswith(node) and n.startswith('u-boot,i2c')], 'the power chip in the device tree')
    images = {'boot-menu': ((MENU1 / 'firmware.bin').read_bytes(), nm_symbols((MENU1 / 'firmware.nm').read_text())),
              'this link': ((work / 'firmware.bin').read_bytes(), hc.board.syms(work / 'firmware.elf'))}

    def one(mask, slow, cnfg=0xc00):
        logs = {}
        for name, (image, symbols) in images.items():
            bus = PowerBus(mask=mask, slow=slow, cnfg=cnfg)
            end, log, waited = driver_off(image, symbols, bus)
            require(end == 'off' and bus.chips == {FIRST: {DEV_CTRL: 0}, SECOND_PAGE: {INT3_MASK: mask | VBUS}}, f'{name}: {end} {bus.chips}')
            logs[name] = [list(e) for e in log]
        call, _ = reset_machine(work)
        bus = PowerBus(mask=mask, slow=slow, cnfg=cnfg)
        r = call(SHUTDOWN, 5000, bus=bus, clock_on=0xa5a50000 | I2C5)
        require(r.end == 'off' and bus.chips == {FIRST: {DEV_CTRL: 0}, SECOND_PAGE: {INT3_MASK: mask | VBUS}}, f'ResetSystem: {r.end} {bus.chips}')
        require(r.left == BEFORE, 'ResetSystem left something in the PMC')
        ours = [list(e) for e in r.log]
        require([e[:2] for e in ours[:4]] == CHECKS and ours[4:] == logs['boot-menu'] == logs['this link'], f'mask {mask:#x}, slow {slow}: {ours}')
        sent = [e[2] for e in ours if e[:2] == ['w', BUS + 0x50] for _ in range(e[3])]
        require(sent == sum(packets(mask), []) and len(bus.packets) == 4, f'words {sent}')
        return {f'mask {mask:#04x}, {slow} reads late, CNFG {cnfg:#x}': dict(accesses=sum(e[3] for e in ours[4:]), instructions=r.steps, words=[hex(v) for v in sent])}
    cases = [(m, 0) for m in (0x00, 0x21, 0x5a, 0x7f, 0x80, 0xff)] + [(0x21, n) for n in (1, 2, 50, 999)] + [(0x21, 0, 0x7d0f)]
    out = {}
    for found in together([lambda c=c: one(*c) for c in cases]):
        out.update(found)
    call, _ = reset_machine(work)                # slower than U-Boot waits for: ResetSystem still does
    r = call(SHUTDOWN, 5000, bus=PowerBus(mask=0x21, slow=POLLS - 1), count=False)
    require(r.end == 'off', 'a slow bus')
    return dict(switched_this_tablet_off=dict(firmware=str((MENU1 / 'firmware.bin').relative_to(ROOT)), sha256=PINNED[MENU1 / 'firmware.bin'],
                                              record=OFF_FIELD.name, entry='palmas_sysreset_request(dev, SYSRESET_POWER_OFF)'),
                same_accesses=out, before_them=['CLK_OUT_ENB_H', 'RST_DEVICES_H', 'I2C5 FIFO status', 'I2C5 CNFG'],
                registers_of_the_chip_written=['0x59: 0x1b, bit 7 added', '0x58: 0xa0 = 0'], pmc_written=False,
                latest_state_still_waited_for=f'{POLLS - 1} reads')


# ---- the list of run-time register pages ----

def list_rules(slots, entries):
    """mocha_touch_map.c in other words. slots: (what the slot holds, base registered, bytes). entries: (type, physical, virtual, pages, run-time).
    Returns the new address for each slot, or None for one that does not go; one of those and all slots are emptied."""
    new = []
    for holds, base, size in slots:
        end, run = base + size, [e for e in entries if e[4]]
        near = [e for e in run if base < e[1] + e[3] * 4096 and e[1] < end]
        good = holds == base and len(near) == 1 and near[0][0] == 11 and near[0][1] <= base and end <= near[0][1] + near[0][3] * 4096 and near[0][2] != 0
        at = near[0][2] + base - near[0][1] if good else 0
        good = good and at + size <= 1 << 32 and not any(e is not near[0] and at < e[2] + e[3] * 4096 and e[2] < at + size for e in run)
        new.append(at if good else None)
    return new


def check_list(image, symbols, places, trials=2500):
    """The linked list code, with 4 or 5 places, against list_rules on made-up memory maps; and what it takes into the list."""
    import handoff_check as hc
    board, desc = hc.board, struct.Struct('<IIQQQQ')
    vm = board.Replay(image, symbols)
    s, uc, added = vm.s, vm.uc, []
    vm.intercept('efi_add_memory_map', lambda base, high, size, kind: added.append((base, high, size, kind)) or 0)
    hw, ours, status = s['mocha_touch_hw'], s['mocha_reset_pmc'], s['mocha_touch_mapping']
    # any aligned word of the run-time image will do for a slot: six that both versions have
    slots = [hw + 4, hw + 8, hw, ours, ours + 4, ours + 8]
    real = [PAGES[p][:2] for p in ('clocks', 'keys', 'touch', 'pmc', 'power')] + [(0x70006000, 4)]
    add, virtual_map = s['mocha_touch_add_mmio'], s['mocha_touch_virtual_map']

    def start(windows):
        uc.mem_write(status, bytes(3))
        added.clear()
        got = []
        for slot, (base, size) in zip(slots, windows):
            vm.put(slot, base)
            got.append(vm.run(add, (slot, size)))
        return got
    empty = lambda: vm.get(s['nwin']) == 0
    require(empty(), 'the list at the start')
    got = start(real)
    require(got == [0] * places + [0x80000009] * (6 - places) and added == [(b, 0, n, 0) for b, n in real[:places]] and
            uc.mem_read(status, 3) == b'\x07\0\0' and vm.get(s['nwin']) == places, f'{places} places: {got}')
    refusals = {'second register in a page already listed': (slots[5], 0x7000e500, 4), 'slot already listed': (slots[0], 0x70007000, 4),
                'over the end of the page': (slots[5], 0x70007ffc, 8), 'more than a page': (slots[5], 0x70007000, 4097), 'nothing': (slots[5], 0x70007000, 0),
                'null register': (slots[5], 0, 4), 'slot outside the run-time image': (s['__efi_runtime_stop'], 0x70007000, 4),
                'slot not aligned': (ours + 9, 0x70007000, 4)}
    for name, (slot, base, size) in refusals.items():
        if slot in slots[5:]:
            vm.put(slot, base)
        known = len(added)
        require(vm.run(add, (slot, size)) in (0x80000002, 0x80000009) and len(added) == known, f'{places} places, {name}')
    pick, tally = random.Random(20261224), {'all moved': 0, 'all emptied': 0}

    def one_map(windows):
        """Entries around the windows: mostly right, with a few things wrong now and then."""
        entries, used = [], set()
        for base, size in windows:
            page = base & ~4095
            if any(e[1] <= page < e[1] + e[3] * 4096 for e in entries) and pick.random() < .97:
                continue                         # a neighbour's entry covers it
            luck = pick.random()
            before, after = (pick.choice((0, 0, 1, 2)), pick.choice((0, 0, 1, 3))) if luck < .5 else (0, 0)
            first, pages = page - before * 4096, before + 1 + after
            va = pick.randrange(0x100, 0xffff0) * 4096
            while used & set(range(va >> 12, (va >> 12) + pages)) and pick.random() < .97:
                va = pick.randrange(0x100, 0xffff0) * 4096
            used |= set(range(va >> 12, (va >> 12) + pages))
            kind, run = 11, True
            wrong = pick.random()
            if wrong < .01:
                continue
            if wrong < .02:
                kind = pick.choice((0, 5, 6, 12))
            elif wrong < .03:
                run = False
            elif wrong < .04:
                va = 0
            elif wrong < .05:
                va = (1 << 32) - pages * 4096    # up to the last byte: still right
            elif wrong < .055:
                va = (1 << 32) - pages * 4096 + 4096     # over the end; the caller has refused such a map before
            elif wrong < .065:
                entries.append((kind, first, pick.randrange(0x100, 0xffff0) * 4096, pages, True))       # twice
            entries.append((kind, first, va, pages, run))
        for _ in range(pick.randrange(4)):       # others that have nothing to do with it, as RAM of the firmware
            entries.append((pick.choice((5, 6, 7)), pick.randrange(0x80000, 0xf0000) * 4096, pick.randrange(0x100, 0xffff0) * 4096,
                            pick.choice((1, 4, 16)), pick.random() < .5))
        pick.shuffle(entries)
        return entries
    fixed = [[(11, b & ~4095, 0x40000000 + i * 0x10000, 1, True) for i, (b, _) in enumerate(real)]]
    fixed.append([e for e in fixed[0] if e[1] not in (PMC, BUS)] + [(11, BUS, 0x40080000, 2, True)])
    require(vm.run(virtual_map, (board.DESC, 0, 40)) is not None and empty(), 'the list after the refusals')
    for i in range(trials):
        n = places if i < len(fixed) or pick.random() < .7 else pick.randrange(places + 1)
        windows = list(real[:n])
        if i >= len(fixed):
            for k in range(n):                   # other registers, at the edges of a page too
                if pick.random() < .3:
                    size = pick.choice((1, 4, 0x70, 0xb00, 4096))
                    windows[k] = ((windows[k][0] & ~4095) + pick.choice((0, 4096 - size, pick.randrange(4097 - size))), size)
        entries, stride = fixed[i] if i < len(fixed) else one_map(windows), pick.choice((40, 48))
        require(start(windows) == [0] * n, f'{places} places, map {i}: registration')
        table = b''.join(desc.pack(k, 0, pa, va, pages, (1 << 63 if run else 0) | 1).ljust(stride, b'\xff') for k, pa, va, pages, run in entries)
        require(len(table) <= 0x1000, 'made-up map')
        uc.mem_write(board.DESC, table)
        holds = [base for base, _ in windows]
        if n and i >= len(fixed) and pick.random() < .01:
            k = pick.randrange(n)
            holds[k] = pick.choice((0, windows[k][0] ^ 4))
            vm.put(slots[k], holds[k])
        new = list_rules([(h, *w) for h, w in zip(holds, windows)], entries)
        vm.run(virtual_map, (board.DESC, len(entries), stride))
        whole = None not in new
        base_bit = {0x60006358: 1, 0x6000d434: 2, 0x7000c700: 4}
        good = sum(base_bit.get(w[0], 0) for w, v in zip(windows, new) if v is not None)
        got = [vm.get(slot) for slot in slots[:n]]
        require(got == (new if whole else [0] * n) and uc.mem_read(status, 3) == bytes([sum(base_bit.get(b, 0) for b, _ in windows), good, 1]) and
                empty() and not any(uc.mem_read(s['windows'] + k * 16, 4) != bytes(4) for k in range(places)),
                f'{places} places, map {i}: {[hex(v) for v in got]}, wanted {[v and hex(v) for v in new]}, {entries}')
        require(i >= len(fixed) or whole, 'the usual maps')
        tally['all moved' if whole else 'all emptied'] += 1
    require(min(tally.values()) > trials // 10, f'made-up maps are one-sided: {tally}')
    return dict(places=places, made_up_maps=trials, **tally, refused=sorted(refusals))


# ---- the chains ----

def emulate_chain(work, own_tree, lay):
    """The stories of the second version with a power chip that says nothing, which must end as they did; and with one that answers."""
    def silent(work, started=1000, quick=0):
        call, facts = reset_machine(work, started, quick)

        def once(kind, seconds):
            r = call(kind, seconds, bus=PowerBus(fails={1: 'no answer'}) if kind == SHUTDOWN else None)
            require(r.end == 'reset', f'chain: {r.end}')
            return (r.left[NOTE], r.left[NOTE_NOT]), r.log, r.steps
        return once, facts
    kept, m2.reset_machine = m2.reset_machine, silent
    try:
        as_before = two.emulate_chain(work, own_tree, lay)
    finally:
        m2.reset_machine = kept
    require(json.loads(json.dumps(as_before)) == SECOND_RECEIPT['windows_ends']['chains'], 'the chains differ from those of the second version')
    case, c = m2.start_case(work, own_tree)
    run = m2.menu_run(work, lay)

    def answering(name, seconds, quick, pattern, charger):
        """Windows is shut down, the power goes, and later the power key is pressed: the registers hold what a power-on leaves there."""
        call, _ = reset_machine(work, 1000, quick)
        r = call(SHUTDOWN, 1000 + seconds, bus=PowerBus(mask=0x21))
        require(r.end == 'off' and r.left == BEFORE, f'{name}: {r.end}')
        started = case(name, ('android', m2.BY_CHARGER, 0) if charger else ('menu', 0, 0), note=pattern, ram={m2.R2: c.tree(b'charger')} if charger else None)
        came = 'Android, which shows the charging picture'
        if not charger:
            shown = run(name, passed=0, status=0, ldo3=0)
            require((shown['stopped'], shown['choice']) == ('reset', m2.ANDROID) and started['handed_on'] is None, f'{name}: {shown["stopped"]}')
            left = dict(shown['writes'])
            case(name + ', after the menu', ('android', m2.BY_NOTE, 0), note=(left[NOTE], left[NOTE_NOT]))
            came = 'menu, then Android'
        return dict(ends='off', without_a_reset=True, switched_on_later=came)
    stories = [(f'shut down, the power chip answers, power-on pattern {i + 1}', 4000, 0, pair, False) for i, pair in enumerate(m2.readings()[:4])]
    stories += [('shut down after two quick restarts, the power chip answers', 20, 2, m2.readings()[0], False),
                ('shut down, the power chip answers, then a charger starts it', 4000, 0, m2.readings()[0], True)]
    now = dict(zip([n for n, *_ in stories], together([lambda x=x: answering(*x) for x in stories])))
    return dict(power_chip_answers=now, power_chip_silent=as_before)


# ---- the link ----

def check_reset(funcs, raw, nm):
    """ResetSystem on the linked image: where it is, what is in it, and when its registration runs."""
    rows = [f for f in (line.split() for line in nm.splitlines()) if len(f) == 3]
    at = {f[2]: (int(f[0], 16), f[1]) for f in rows}
    lo, hi = at['__efi_runtime_start'][0], at['__efi_runtime_stop'][0]
    require(all(sum(f[2] == n for f in rows) == 1 for n in ('mocha_reset_pmc', 'efi_reset_system', 'mocha_touch_hw', 'windows', 'nwin')), 'names')
    ours, hw = at['mocha_reset_pmc'][0], at['mocha_touch_hw'][0]
    require(lo <= at['efi_reset_system'][0] < hi and lo <= ours <= hi - 20 and lo <= hw <= hi - 12 and lo <= at['windows'][0] <= hi - 80 and
            not lo <= at['efi_reset_system_init'][0] < hi and at['efi_reset_system'][1] == at['efi_reset_system_init'][1] == 'T', 'placement of ResetSystem')
    require(raw[ours - at['_start'][0]:][:20] == struct.pack('<5I', PMC, 0, 0, 0, 0), 'the structure in the image')
    body = funcs['efi_reset_system']
    end = next(i for i, x in enumerate(body) if x[2] == '.word')
    code = body[:end]
    ops = [x[2] for x in code]
    jumps = [x for x in code if re.fullmatch(r'b(?!x|ic|f)\w*', x[2])]
    require(not any(re.fullmatch(r'blx?|svc|smc|hvc|mcr\w*|mrc\w*|mrrc\w*|msr|mrs|cps\w*|push|pop|ldm\w*|stm\w*|wf[ei]', o) for o in ops) and
            not any(re.search(r'\bsp\b', x[3]) for x in code), f'ResetSystem instructions: {sorted(set(ops))}')
    require(ops[-1] == 'b' and all(re.search(r'<efi_reset_system(\+0x[0-9a-f]+)?>', x[3]) for x in jumps), 'jumps of ResetSystem')
    backs = [i for i, x in enumerate(code) if x[2].startswith('bx') or re.search(r'\bpc\b', re.sub(r'\[pc, #\d+\]', '', x[3]))]
    require(len(backs) == 1 and (code[backs[0]][2], code[backs[0]][3].strip()) == ('bxeq', 'lr') and backs[0] < 6 and
            re.fullmatch(r'(r\d+|ip), #0', code[backs[0] - 1][3].strip()) and code[backs[0] - 1][2] == 'cmp', f'ways out of ResetSystem: {backs}')
    forever = [x for x in jumps if x[2] == 'b' and int(x[3].split()[0], 16) == x[0]]
    require(len(forever) == 1, 'the end of ResetSystem')
    used = {x[0] + 8 + int(m[1]) for x in code for m in [re.search(r'\[pc, #(\d+)\]', x[3])] if m}
    require(used == {x[0] for x in body[end:end + len(used)]}, 'words behind ResetSystem')      # after them come strings of other functions
    literals = [struct.unpack_from('<I', raw, a - at['_start'][0])[0] for a in sorted(used)]
    moved = [v for v in literals if at['_start'][0] <= v < at['__bss_end'][0]]
    require(moved == [ours], f'addresses in ResetSystem: {[hex(v) for v in literals]}')
    before, _ = m2.reach({**funcs, '__wrap_main_loop': []}, 'board_init_r')   # by direct calls, up to the menu
    require('__wrap_main_loop' in before and len(before) > 100, 'start-up path')
    require(d4.callees(funcs, 'efi_reset_system_init') == ['mocha_touch_add_mmio'] and
            ab.callers_of(funcs, 'efi_reset_system_init') == ['efi_init_obj_list'] and 'efi_init_obj_list' not in before,
            'EFI start-up is reached before the menu')
    order = [m[1] for x in funcs['efi_init_obj_list'] if x[2] == 'bl' for m in [re.search(r'<(\w+)>', x[3])]
             if m and m[1] in ('mocha_touch_init', 'efi_reset_system_init')]
    require(order == ['mocha_touch_init', 'efi_reset_system_init'], f'the touch pages come first: {order}')
    adds = ab.callers_of(funcs, 'mocha_touch_add_mmio')
    old = nm_symbols((SECOND / 'firmware.nm').read_text())
    return dict(in_runtime_image=True, instructions=len(code), calls=[], privileged=[], uses_the_stack=False, constants=[hex(v) for v in literals],
                addresses_to_be_moved=['mocha_reset_pmc'], returns_only_without_the_pmc_page=True, registered_by='efi_init_obj_list',
                registered_after='mocha_touch_init', efi_init_obj_list_callers=ab.callers_of(funcs, 'efi_init_obj_list'),
                efi_start_up_reached_before_the_menu_by_direct_calls=False, add_to_list_callers=adds,
                runtime_image=dict(bytes=hi - lo, second_version=old['__efi_runtime_stop'][0] - old['__efi_runtime_start'][0],
                                   last_page=hex(hi - 1 & ~4095), last_page_second_version=hex(old['__efi_runtime_stop'][0] - 1 & ~4095)))


m2.emulate_reset, m2.emulate_chain, m2.check_reset = emulate_reset, emulate_chain, check_reset


def new_limits(old):
    """The limits of the second version, brought up to what has been seen since and to what is different here. Some had come down
    unchanged from firmwares that had not run yet."""
    seen = f'with the second version (../{WINDOWS_FIELD.name})'
    changed = {
        'That a note survives this firmware\'s own reset was seen on the board with ../boot-merge.':
            'That a note survives the reset, also when ResetSystem writes it, called by Windows, was seen on the board: ../' + RESTART_FIELD.name + '. '
            'SCRATCH115 was seen to keep what it holds over the reset only when written by other code (../boot-merge/README.md).',
        'Which reset types Windows 15035 asks for was read':
            'That Windows 15035 asks for type 2 (shutdown) when it is shut down was read from its hal.dll and ntoskrnl.exe '
            '(../boot-merge-2/README.md), not seen on the board.',
        'That the RTC counts on this board has not been checked.':
            'That the RTC counts on this board has not been checked. If it stands still, every restart counts as quick and the third one in a row '
            'ends in the menu, and after a failed power-off ResetSystem waits for 20 million reads of it instead of two seconds. Windows\' own '
            'timer extension reads the same seconds and never writes them (../boot-merge-2/README.md, from its code).',
        'Windows has not been started on the board after a reset without a power cut':
            'Windows was started once on the board after a reset without a power cut (../' + RESTART_FIELD.name + '). What the PMIC, the card and '
            'the other CPUs keep over such a reset is not in this emulation; only LDO3 is looked at.',
        'The tablet is switched off by the next start, a few seconds after Windows':
            'Only if the power chip does not do it at once is the tablet switched off by the next start, as in the second version: then the boot '
            'loader\'s logo shows once more.',
        'Emulation is of the linked code with RAM in place of the PMC.':
            'Emulation is of the linked code with RAM in place of the PMC. The board does reset on MAIN_RST; why it stayed dark after some of these '
            'resets is not known (../' + SHUTDOWN_FIELD.name + ').',
        'That Windows measures and shows the new frequency is expected':
            f'Windows showed about 1.02 GHz on the board {seen}. The real frequency was not measured.',
        'The page test runs in emulation against host memory.':
            f'The page test runs in emulation against host memory. On the board it gave the range to Windows, which showed about 1.94 GB {seen}. '
            'It is decided anew at every start.',
        'Without a GTDT, Windows 15035 has no clock unless':
            'Without a GTDT, Windows 15035 has no clock unless HalExtTegra2.dll and its OSExtensionDatabase key are in the installed system. '
            f'The card in use has them: it reached the desktop on the board {seen}. With another card this firmware is expected to stop at the Windows logo.',
        'The installed system has never run with more than one CPU.':
            f'The installed system runs on four CPUs on the board {seen}. Its own drivers on the card (mochasd3.sys for the card itself, touch, audio, '
            'the Wi-Fi SDIO stack) were first used on one CPU; the card is written by a running desktop, so a storage fault there can damage the '
            'system volume.',
        'What ../cpu-ap-win4 did not show still is not shown:':
            'What ../cpu-ap-win4 did not show still is not shown: physical MPIDR per logical CPU, simultaneous execution, supply and temperature '
            'with four cores.',
    }
    out = []
    for text in old:
        hit = [k for k in changed if text.startswith(k)]
        out.append(changed.pop(hit[0]) if hit else text)
    require(not changed, f'limits that are gone: {list(changed)}')
    return ['The power chip and its I2C controller are a model made from U-Boot\'s driver. The same words, sent by that driver from the menu, '
            'switched this tablet off on 2026-12-22; that they do so when Windows calls has not run on the board.',
            'Why the tablet stayed dark after the shutdown of 2026-12-24 is not known. If Windows had hung before it calls ResetSystem, this '
            'version would hang as well. The log of Windows says that its own shutdown had ended.',
            'A restart of Windows, and the menu on its way to Android, still use the chip reset after which the tablet has stayed dark.',
            'One or a few good shutdowns do not show that a rare fault is gone: 2 of 19 stayed dark before.',
            'The waits are counted in register reads. How long they take on the board has not been measured.',
            'A driver in Windows that used I2C5 would only be noticed by the clock, reset, mode and FIFO bits looked at before the first packet. '
            'None does today.',
            'With the charger masked as a reason to switch on, what the tablet does when a charger is plugged in while it is off has not been tried.',
            *out]


def build(work):
    bus_layout()                                 # once, for every process that comes from this one
    result, files = m2.build(work)
    image, symbols = files['firmware.bin'], nm_symbols(files['firmware.nm'].decode())
    off = emulate_off(work, files['board-touch.dtb'])
    lists = together([lambda: check_list((SECOND / 'firmware.bin').read_bytes(), nm_symbols((SECOND / 'firmware.nm').read_text()), 4),
                      lambda: check_list(image, symbols, 5)])
    link, ran = result['link'], SECOND_RECEIPT['link']
    plain = json.loads(json.dumps(result))
    same = [k for k in ('decision', 'menu', 'windows_did_not_start', 'main_loop') if plain[k] == SECOND_RECEIPT[k]]
    pinned = {**m2.PINNED, **PINNED}
    new = dict(
        schema='mocha-ap-desk4-merge-link/3', status=result.pop('status'),
        sources={str(p.relative_to(ROOT)): sha(p) for p in (HERE / n for n in ('build.py', 'reset.c', 'assets.py'))},
        pinned={str(p.relative_to(ROOT)): sha(p) for p in pinned}, assets=result.pop('assets'), baseline=result.pop('baseline'),
        first_version=result.pop('first_version'),
        second_version=dict(receipt=str((M2DIR / 'receipt.json').relative_to(ROOT)), raw_sha256=ran['raw_sha256'], ran_on_the_board='2026-12-24',
                            same_objects=[n for n in ran['objects'] if link['objects'][n] == ran['objects'][n]],
                            menu_object='with the pictures of the second version the same source gives the object that ran',
                            results_equal_on_this_link=same),
        link=dict(link, replaced={**link['replaced'], 'reset.o': 'reset.o of this directory',
                                  'mocha_touch_map.o': 'the same source with MAX_WINDOWS 5; with 4 it gives the object that was there'}),
        card=result.pop('card'), calls=result.pop('calls'), decision=result.pop('decision'), menu=result.pop('menu'),
        windows_did_not_start=result.pop('windows_did_not_start'), main_loop=result.pop('main_loop'),
        windows_ends=dict(result.pop('windows_ends'), power_off=off), register_pages=lists,
        desk4=result.pop('desk4'), limits=new_limits(result.pop('limits')), outputs=result.pop('outputs'))
    for k in ('schema', 'sources', 'pinned', 'link'):
        result.pop(k)
    require(not result and new['second_version']['same_objects'] == ['start', 'card'], f'left over: {list(result)}')
    return new, files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--emulate', metavar='DIR')
    ap.add_argument('--part', choices=('start', 'menu', 'loop', 'reset', 'off', 'list', 'chain'), help='with --emulate: only this part')
    args = ap.parse_args()
    tmpdir = os.environ.get('MOCHA_TMP', '/var/tmp')
    if args.emulate:
        kept = Path(args.emulate)
        sys.path[:0] = [str(ROOT / 'windows-desktop/touch-board'), str(ROOT / 'windows-desktop')]
        import handoff_check as hc
        tree, wants, out = (SECOND / 'board-touch.dtb').read_bytes(), lambda part: args.part in (None, part), {}
        bus_layout()
        if wants('menu') or wants('chain'):
            with tempfile.TemporaryDirectory(prefix='mocha-merge-', dir=tmpdir) as tmp, contextlib.redirect_stdout(sys.stderr):
                lay = dict(bm.priv_layout(Path(tmp)), uclass_pmic=m2.pmic_uclass(Path(tmp)))
        for part, check in dict(
                start=lambda: m2.emulate_start(kept, tree), loop=lambda: m2.emulate_loop(kept), reset=lambda: emulate_reset(kept),
                off=lambda: emulate_off(kept, tree), chain=lambda: emulate_chain(kept, tree, lay),
                list=lambda: check_list((kept / 'firmware.bin').read_bytes(), hc.board.syms(kept / 'firmware.elf'), 5),
                menu=lambda: m2.emulate_menu(kept, lay, assets.sprites())[:2]).items():
            if wants(part):
                out[part] = check()
        print(json.dumps(out, indent=1))
        return
    with tempfile.TemporaryDirectory(prefix='mocha-ap-merge3-', dir=tmpdir) as tmp, contextlib.redirect_stdout(sys.stderr):
        result, files = build(Path(tmp))
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        require(OUT.is_dir() and {p.name: p.read_bytes() for p in OUT.iterdir()} == files, 'output directory differs')
        ends = result['windows_ends']
        print('OK: the checks of the second version hold on this link; %d restarts, %d power-offs as U-Boot does it, %d shutdowns with something wrong, '
              '%d chains, %d maps for the page list; raw %s' %
              (sum(map(len, ends['emulation']['cases'].values())), len(ends['power_off']['same_accesses']),
               len(ends['emulation']['shutdown_that_does_not_switch_off']), sum(map(len, ends['chains'].values())),
               sum(x['made_up_maps'] for x in result['register_pages']), result['link']['raw_sha256'][:16]))
    elif args.write:
        require(not RECEIPT.exists() and not os.path.lexists(OUT), 'receipt.json or the output directory exists')
        OUT.mkdir()
        for name, data in files.items():
            (OUT / name).open('xb').write(data)
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT, 'and', OUT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
