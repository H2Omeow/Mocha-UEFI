#!/usr/bin/python3 -B
"""Why the board start of 2026-12-25 01:00 stopped before the WLAN step. Host only; nothing touches a device.

The linked firmware is taken out of both packed images: the one with the WLAN step and the one in use. In each the real
mocha_touch_init() runs in Unicorn on the real device tree, and if it fails the real table publisher after it. The PMIC
is a model with one variable: what LDO3, the supply of the touch panel, looks like at the start.

  - the two lines of the photo and the status 80000003 must come out when LDO3 is on and not set to 3.3 V, and only then;
  - off, or on at 3.3 V, must be accepted;
  - both images must do the same in every state, and the WLAN step must never be reached after a failure.

Pins and delays are stubs that report success. How LDO3 got into that state is not shown here (README.md, section 7).
"""
import collections
import hashlib
import importlib.util
import multiprocessing
import os
from pathlib import Path
import struct
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
for _p in (ROOT / 'windows-desktop/touch-board', ROOT / 'windows-desktop'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import unicorn as uc                                            # noqa: E402

_spec = importlib.util.spec_from_file_location('mocha_ap_board_replay_for_touch', TRIAD / 'cpu-ap-board/replay.py')
rp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rp)

BUILD, PAGE = ROOT / 'build/windows-triad-r7', 2048
IMAGES = {
    'with the WLAN step': ('tf-ap-desk4-wifi-1', 'd12bf10d7f2e3181216768f7f9163bb0c82f4ce3bebf16dbc636d7b564bf94d1',
                           '__wrap_winprobe_install_acpi'),
    'in use': ('tf-ap-desk4-freq1020-2', 'e0d66e761545f0e574ddcbf373a26512e845e28fed1e1ac2c1d0005cd66b9f7a',
               'winprobe_install_acpi'),
}
RECORD = TRIAD / '2026-12-25-ap-desk4-wifi-1-transcription.txt'
CTRL, VSEL, SMPS10, V33 = 0x54, 0x55, 0x3c, 49                  # ../../touch-platform/mocha_touch_platform.c
FDT, DEVICE, BUDGET = 0x21000000, 0x7e000040, 20_000_000


def need(ok, message):
    if not ok:
        raise SystemExit('FAIL: ' + message)


class Start:
    printf, puts, cstr, word, lines = (rp.Session.printf, rp.Session.puts, rp.Session.cstr, rp.Session.word,
                                       rp.Session.lines)

    def __init__(self, which, ctrl, vsel):
        folder, pin, self.publisher = IMAGES[which]
        image = next((BUILD / folder).glob('*.img')).read_bytes()
        need(hashlib.sha256(image).hexdigest() == pin, f'image {which}')
        symbols = {n: (int(a, 16), t, 0) for a, t, n in
                   (x.split() for x in (BUILD / folder / 'firmware.nm').read_text().splitlines() if len(x.split()) == 3)}
        first, end = symbols['_start'][0], symbols['_end'][0]
        kernel = image[PAGE:PAGE + struct.unpack_from('<I', image, 8)[0]]
        raw, tree = kernel[:end - first], kernel[end - first:]
        need(tree[:4] == bytes.fromhex('d00dfeed') and int.from_bytes(tree[4:8], 'big') == len(tree), 'device tree')
        vm = self.vm = rp.board.Replay(raw, symbols)
        m, s = self.m, self.s = vm.uc, vm.s
        size = (end - first + 4095) & ~4095
        if size > vm.image_size:
            m.mem_map(first + vm.image_size, size - vm.image_size)
        m.mem_write(s['__bss_start'], bytes(s['__bss_end'] - s['__bss_start']))
        m.mem_map(FDT, (len(tree) + 4095) & ~4095)
        m.mem_write(FDT, tree)
        vm.put(rp.board.GD + 8, FDT)
        m.mmio_map(0x70000000, 0x1000, self.chip, None, self.no_store, None)
        self.text, self.stores, self.accepted, self.wlan = [], [], False, 0
        self.pmic = {CTRL: ctrl, VSEL: vsel, SMPS10: 0x0c}      # the 5 V input of LDO3 as the board has it
        for name, model in {
                'printf': self.printf, 'puts': self.puts, 'uclass_get_device_by_of_path': self.device,
                'device_is_compatible': lambda *_: 1, 'pmic_reg_read': lambda dev, reg, *_: self.pmic[reg],
                'pmic_reg_write': self.store, 'claim_pin': lambda *_: 0, 'udelay': lambda *_: 0,
                'dm_gpio_get_value': lambda *_: 1, 'dm_gpio_set_value': self.release,
                '__efi_entry_check': lambda *_: 0, '__efi_exit_check': lambda *_: 0}.items():
            vm.intercept(name, model)
        if 'mw_run' in s:
            m.hook_add(uc.UC_HOOK_CODE, self.reached, begin=s['mw_run'], end=s['mw_run'])

    def chip(self, m, offset, size, _):
        need(offset == 0x804, f'chip register {offset:#x}')     # HIDREV
        return rp.FIELD['hidrev']

    def no_store(self, m, offset, size, value, _):
        raise SystemExit('FAIL: store to the chip registers')

    def device(self, kind, path, out, *_):
        need(self.cstr(path) == '/i2c@7000d000/tps65913@58', 'PMIC path')
        self.vm.put(out, DEVICE)
        return 0

    def store(self, dev, reg, value, *_):
        self.stores.append((reg, value))
        self.pmic[reg] = value & ~0x10 | (value & 1) << 4 if reg == CTRL else value     # on follows the switch
        return 0

    def release(self, *_):                                      # the next step after the supply was accepted
        self.accepted = True
        self.m.emu_stop()
        return 0

    def reached(self, *_):
        self.wlan += 1

    def run(self):
        try:
            self.vm.run(self.s['mocha_touch_init'], (), count=BUDGET)
        except Exception:
            if not self.accepted:
                raise
        if self.accepted:
            return 'accepted', None
        status = self.vm.run(self.s[self.publisher], (rp.ACPI_STRUCT, rp.TIMER, 0), count=BUDGET)
        need(not self.wlan, 'the WLAN step was reached')
        return self.lines(), status


def one(job):
    start = Start(*job)
    return job, start.run(), start.stores


def main():
    text = RECORD.read_text().splitlines()
    photo = [x for x in text if x.startswith(('MTCH ', 'WINPROBE '))]
    need(len(photo) == 2 and any(x.endswith('ACPI EFI=80000003') for x in text), 'record of the photo')
    os.nice(5)
    states = [(0x11, v) for v in range(64)] + [(c, v) for c in (0x01, 0x10, 0x91, 0xff) for v in (0, 43)] + \
             [(0x00, v) for v in (0, 43, V33)] + [(0x10, V33)]
    with multiprocessing.get_context('fork').Pool(6) as pool:
        got = pool.map(one, [(w, *x) for w in IMAGES for x in states], 4)
    by_image = [[(job[1:], result, stores) for job, result, stores in got if job[0] == w] for w in IMAGES]
    need(by_image[0] == by_image[1], 'the two images differ')
    count = collections.Counter()
    for (ctrl, vsel), result, stores in by_image[0]:
        on = bool(ctrl & 0x11)
        if on and vsel & 0x3f != V33:
            need(result == (photo, 0x80000003) and not stores, f'LDO3 {ctrl:02x} {vsel:02x}: {result} {stores}')
            count['as on the photo'] += 1
        else:
            want = [] if on else ([] if vsel == V33 else [(VSEL, V33)]) + [(CTRL, 1)]
            need(result[0] == 'accepted' and stores == want, f'LDO3 {ctrl:02x} {vsel:02x}: {result} {stores}')
            count['accepted'] += 1
    print(f'OK: both images, {len(states)} states of LDO3 each: on and not 3.3 V {count["as on the photo"]} times, always '
          f'the lines of the photo; off or 3.3 V {count["accepted"]} times, always accepted; WLAN step never reached')


if __name__ == '__main__':
    main()
