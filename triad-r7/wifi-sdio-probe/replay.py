#!/usr/bin/python3 -B
"""Offline replay and judge of the linked SDIO probe observer; nothing touches a device.

build.py links observe.h and the unchanged ../../wifi-board probe into the
identity control firmware and calls replay_all() with the linked firmware.bin
and its symbol table. For every variant below:

  - reference: the objects that ../../wifi-board/build.py built and verify.py
    replays (clang, pinned) run in verify.py's CardModel;
  - linked: the linked mocha_show_wifi_probe() and the U-Boot GCC build of the
    same sources run in Unicorn (Cortex-A15) on verify.py's attach_mmio()
    model of the same variant. puts, printf, video_sync_all and udelay are
    recorded stubs; executing any other code is a failure;

and the checks are:
  - the peripheral access sequence (reads: address and width; writes:
    address, width and value) and the udelay arguments equal the reference;
  - every access lies in CAR, GPIO, APB pinmux, PMC or SDMMC1
    0x700b0000-0x700b01ff; nothing reaches SDMMC3 or SDMMC4; the written
    addresses over all variants are exactly the 37 of WRITES;
  - the probing line is flushed before the probe; the screen text equals
    screen() of the reference result; the observer stops in its WFI loop;
  - judge() of that screen says MEASURED and the row fixed in VARIANTS.
Values come from the model and variants with edited CIS bytes: NOT predictions.
One more run replaces mocha_wifi_probe() by a stub that checks it receives
udelay and a stack buffer and fills all 29 values with distinct numbers, so a
misplaced or repeated value on the screen cannot hide behind equal values.

--judge FILE judges a transcription (PLAN.md §5). --selftest runs the judge
cases and the transcription checks (each single wrong digit, each missing
line).
"""
import argparse
import ctypes
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

import unicorn as uc
from unicorn import arm_const as arm

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
WIFI = ROOT / 'wifi-board'
MODEL_OUT = ROOT / 'build/windows-avwifi-15035/wifi-board'
LLVM = ROOT / 'desktop/.build/tools/usr'
PINS = {
    WIFI / 'verify.py': '26a69cbd5ee57b04a22f5df8028752e5bf28b9e79805835f12eb1b7855f68614',
    MODEL_OUT / 'mocha_wifi.o': '25e7841cddb041b7575f1cdba73bb7412506bdd082b5ffa027f48ef33ad3d4dd',
    MODEL_OUT / 'probe.o': 'f7c40c4cd7a82faf4a92d2eec1fbe54977873a795d6fc0dc3f22dac7a4d6cbee',
}

OBSERVER = 'mocha_show_wifi_probe'
PROBE_FUNCS = ('mocha_wifi_prepare', 'bits32', 'set_pad', 'mocha_wifi_probe', 'cis', 'command', 'direct',
               'wait_event')
STUBS = ('puts', 'printf', 'video_sync_all', 'udelay')
WFI, BACK_TO_WFI = 0xe320f003, 0xeafffffd           # wfi; b .-4 (back to the wfi)
STACK, SENTINEL = 0x10000000, 0x10100000
CAR, GPIO, APB, PMC, SD = 0x60006000, 0x6000d000, 0x70000000, 0x7000e400, 0x700b0000
WINDOWS = {'CAR': (CAR, 0x1000), 'GPIO': (GPIO, 0x1000), 'APB': (APB, 0x4000), 'PMC': (PMC, 0x400),
           'SDMMC1': (SD, 0x200)}
OTHER_SDHCI = (0x700b0200, 0x700b1000)                # rest of the SDMMC page: SDMMC2/3/4 and beyond
WRITES = sorted([CAR + o for o in (0x150, 0x300, 0x304, 0x320)] +
                [GPIO + o for o in (0x580, 0x58c, 0x590, 0x59c, 0x5ac, 0x680, 0x684)] +
                [APB + o for o in (0x8ec, 0x3048, 0x304c, 0x3050, 0x3054, 0x3058, 0x305c, 0x3198, 0x3384)] +
                [PMC + o for o in (0x20, 0x1c0, 0x1c8)] +
                [SD + o for o in (0x4, 0x8, 0xc, 0x29, 0x2c, 0x2e, 0x2f, 0x30, 0x34, 0x38, 0x3e, 0x100, 0x1e0,
                                  0x1e4)])

HEAD = ['', 'Mocha R7 | SDIO probe before Windows (SDMMC1 + WLAN power only)',
        'probing SDMMC1 0x700b0000: power cycle, CMD0/5/3/7, CMD52/53']
BEGIN = 'begin schema=wifi-probe/1'
FIELDS = [('status', ('ret', 'probe', 'restore')), ('last', ('step', 'cmd', 'arg')),
          ('host', ('int', 'resp', 'present')), ('card', ('ocr', 'fn', 'cccr')), ('cis0', ('at', 'man', 'prod')),
          ('cis1', ('at', 'man', 'prod')), ('cis2', ('at', 'man', 'prod')), ('data', ('ready', 'cmd52', 'cmd53')),
          ('irq', ('ien', 'pend', 'dat1')), ('wow', ('level', 'high'))]
NAMES = ['ret', 'probe_status', 'restore_status', 'step', 'last_command', 'last_argument', 'interrupt_status',
         'response', 'present_state', 'ocr', 'functions', 'cccr', 'common_cis', 'manufacturer', 'product',
         'fn1_cis', 'fn1_manufacturer', 'fn1_product', 'fn2_cis', 'fn2_manufacturer', 'fn2_product', 'io_ready',
         'cmd52_value', 'cmd53_value', 'irq_enable', 'irq_pending', 'dat1_irq_seen', 'wow_level', 'wow_seen_high']
WIDTH = [32] * 10 + [8, 8, 32, 16, 16, 32, 16, 16, 32, 16, 16] + [8] * 8
END = 'end result=probed sum=%08x'
TAIL = 'Mocha R7 | SDIO probe done | module power cycled | Windows will not start | hold power to turn off'
STATUS = ('OK', 'BAD_ARGUMENT', 'PAD_POWER', 'PINMUX', 'PARENT_CLOCK', 'HOST_RESET', 'PAD_CALIBRATION', 'POWER',
          'CLOCK', 'TIMEOUT', 'COMMAND_ERROR', 'NO_IO_CARD', 'CIS_ERROR', 'R5_ERROR', 'UNSUPPORTED_PROBE',
          'DATA_MISMATCH')
PREPARE = {2, 3, 4, 5, 6, 7}                          # what mocha_wifi_prepare() returns besides 0 and 1
REACHABLE = {0: PREPARE, 1: {8, 9, 10, 11}, 2: {9, 10, 12, 13, 14}, 3: {9, 10, 13}, 4: {9, 10, 13, 15},
             5: {9, 10, 13}, 6: {0}}                  # PLAN.md §5.1 (5), from mocha_wifi.c and probe.c
INF = (0x02d0, 0x4354)                                # MochaWlan.inf and MochaSdio.inf: SD\VID_02D0&PID_4354
ROWS = {'W1': 'enumerated, INF identity', 'W2': 'enumerated, identity differs from the INF',
        'W3': 'card answered, a later step failed', 'W4': 'no SDIO answer', 'W5': 'host preparation failed',
        'W6': 'enumerated, exit cold restart failed', 'WS': 'no return within 15 minutes'}
CRIT = ('C1 heading and probing lines', 'C2 eleven result lines in the schema', 'C3 sum matches',
        'C4 values within their field widths', 'C5 ret is probe, else restore',
        'C6 statuses reachable at this step', 'C7 step 6 preconditions', 'C8 done line')

# Edited CIS bytes of verify.py's card (common MANFID product at 0x1009/0x100a, vendor at 0x1007/0x1008;
# F1 MANFID product at 0x1104/0x1105; 0x1100 = 0xff ends the F1 tuples, so F1 has no MANFID of its own).
VARIANTS = [
    ('active', 'active', {}, 'W2'), ('quiet', 'quiet', {}, 'W2'), ('no_card', 'no_card', {}, 'W4'),
    ('bad_cis', 'bad_cis', {}, 'W3'), ('r5', 'r5', {}, 'W3'), ('mismatch', 'mismatch', {}, 'W3'),
    ('dpd_stuck', 'dpd_stuck', {}, 'W5'),
    ('inf_id', 'active', {0x1009: 0x54, 0x100a: 0x43, 0x1104: 0x54, 0x1105: 0x43}, 'W1'),
    ('inf_id_common_only', 'active', {0x1009: 0x54, 0x100a: 0x43, 0x1100: 0xff}, 'W1'),
    ('id_4329', 'active', {0x1009: 0x29, 0x100a: 0x43, 0x1100: 0xff}, 'W2'),
    ('not_broadcom', 'active', {0x1007: 0x2d, 0x1008: 0x01, 0x1100: 0xff}, 'W3'),
    ('restore_fails', 'active', 'host_reset_stuck_on_exit', 'W6'),
]


class Failure(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise Failure(message)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def checksum(values):
    s = 0
    for v in values:
        s = ((s << 1 | s >> 31) & 0xffffffff) ^ (v & 0xffffffff)
    return s


def body(values):
    it = iter(values)
    return [head + ' ' + ' '.join('%s=%08x' % (n, next(it)) for n in names) for head, names in FIELDS]


def screen(values):
    return HEAD + [BEGIN] + body(values) + [END % checksum(values), TAIL]


def model():
    for path, digest in PINS.items():
        need(sha(path) == digest, f'pinned input changed: {path}')
    spec = importlib.util.spec_from_file_location('mocha_wifi_board_verify', WIFI / 'verify.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# Judge (PLAN.md §5), fixed before any board run


def row(v):
    step, probe, restore = v[3], v[1], v[2]
    if step == 6:
        if restore:
            return 'W6'
        f1 = (v[16], v[17])
        return 'W1' if (v[13], v[14]) == INF and f1 in {(0, 0), INF} else 'W2'
    return 'W5' if step == 0 else 'W4' if step == 1 else 'W3'


def parse(lines):
    """The 29 values of the eleven result lines after BEGIN, or a reason."""
    if BEGIN not in lines:
        return None, 'no begin line'
    rest = lines[lines.index(BEGIN) + 1:]
    if len(rest) < len(FIELDS) + 1:
        return None, 'result lines missing'
    values = []
    for (head, names), line in zip(FIELDS, rest):
        m = re.fullmatch(re.escape(head) + ''.join(r' ' + n + r'=([0-9a-f]{8})' for n in names), line)
        if not m:
            return None, 'line not in the schema: ' + line
        values += [int(x, 16) for x in m.groups()]
    m = re.fullmatch(r'end result=probed sum=([0-9a-f]{8})', rest[len(FIELDS)])
    if not m:
        return None, 'end line not in the schema: ' + rest[len(FIELDS)]
    return (values, int(m.group(1), 16)), None


def judge(text):
    lines = [line.strip() for line in text]
    shown = [line for line in lines if line]
    heading = HEAD[1] in shown and HEAD[2] in shown and shown.index(HEAD[1]) < shown.index(HEAD[2])
    if BEGIN not in shown and not any(line.startswith('end result=') for line in shown) and TAIL not in shown:
        stopped = heading and shown[-1] == HEAD[2]
        return dict(verdict='MEASURED' if stopped else 'INVALID', row='WS' if stopped else None,
                    meaning=ROWS['WS'] if stopped else None,
                    criteria={CRIT[0]: heading, 'probing line last, nothing after it': stopped},
                    failing=[] if stopped else [CRIT[0] if not heading else 'probing line last, nothing after it'],
                    values=None, parse_error='no begin line')
    parsed, error = parse(shown)
    values, sum_shown = parsed if parsed else (None, None)
    ok = values is not None
    v = values or [0] * len(NAMES)
    criteria = dict(zip(CRIT, (
        heading and (not ok or shown.index(HEAD[2]) < shown.index(BEGIN)),
        ok,
        ok and checksum(values) == sum_shown,
        ok and not any(x >> w for x, w in zip(values, WIDTH)),
        ok and v[0] == (v[1] or v[2]),
        ok and v[3] in REACHABLE and v[1] in REACHABLE[v[3]] and v[2] in {0} | PREPARE,
        ok and (v[3] != 6 or (v[10] >= 2 and v[22] == v[23] and v[9] >> 31 == 1)),
        TAIL in shown and (not ok or shown.index(TAIL) > shown.index(BEGIN)))))
    failing = [k for k, good in criteria.items() if not good]
    r = None if failing else row(values)
    named = None if values is None else {n: '%08x' % x for n, x in zip(NAMES, values)}
    detail = None
    if values is not None:
        detail = dict(
            probe_status=STATUS[v[1]] if v[1] < len(STATUS) else v[1],
            restore_status=STATUS[v[2]] if v[2] < len(STATUS) else v[2],
            identity=dict(common='%04x:%04x' % (v[13], v[14]), f1='%04x:%04x' % (v[16], v[17]),
                          f2='%04x:%04x' % (v[19], v[20]), inf='%04x:%04x' % INF,
                          f1_effective='%04x:%04x' % ((v[16], v[17]) if v[16] else (v[13], v[14]))),
            interrupts_recorded_only=dict(irq_pending=v[25], dat1_irq_seen=v[26], wow_seen_high=v[28]))
    return dict(verdict='INVALID' if failing else 'MEASURED', row=r, meaning=ROWS.get(r),
                restore_failed_too=bool(r in ('W3', 'W4', 'W5') and v[2]), criteria=criteria, failing=failing,
                values=named, detail=detail, parse_error=error)


# ---------------------------------------------------------------------------
# Reference and linked runs


def variant(card, edits):
    """Apply a VARIANTS edit to a verify.py CardMmio instance (standalone CardModel or attach_mmio)."""
    if edits == 'host_reset_stuck_on_exit':
        count = [0]

        def stuck(u, access, address, size, value, _):     # runs after CardMmio.write, which clears it
            count[0] += 1
            if count[0] == 2:                               # the exit mocha_wifi_prepare() reset
                card.mmio[SD + 0x2f] = 1
        card.uc.hook_add(uc.UC_HOOK_MEM_WRITE, stuck, begin=SD + 0x2f, end=SD + 0x2f)
    else:
        card.card.update(edits)


def tracer(log):
    def hook(u, access, address, size, value, _):
        if access == uc.UC_MEM_WRITE:
            log.append(('W', address, size, value & ((1 << 8 * size) - 1)))
        else:
            log.append(('R', address, size))
    return hook


def reference_elf(tmp):
    env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(
        str(LLVM / p) for p in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib')))
    elf = Path(tmp) / 'reference.elf'
    subprocess.run([LLVM / 'bin/ld.lld-18', '-Ttext=0x100000', '--no-undefined', '-e', 'mocha_wifi_probe',
                    MODEL_OUT / 'mocha_wifi.o', MODEL_OUT / 'probe.o', '-o', elf], check=True, env=env)
    return elf.read_bytes()


def reference(v, image, scenario, edits):
    m = v.CardModel(image, scenario)
    variant(m, edits)
    trace = []
    m.uc.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, tracer(trace), begin=0x60000000, end=0x7fffffff)
    ret, r = m.execute()
    values = [ret & 0xffffffff] + [getattr(r, n) & 0xffffffff for n in NAMES[1:]]
    return dict(values=values, trace=trace, delays=list(m.delays), powers=list(m.powers))


class Linked:
    """Code and read-only data of a linked firmware.bin, below the RAM disk."""

    def __init__(self, firmware_bin, nm_text):
        rows = [(int(p[0], 16), p[1], p[2]) for p in (line.split() for line in nm_text.splitlines()) if len(p) == 3]
        self.count, self.sym = {}, {}
        for a, _, n in rows:
            self.count[n] = self.count.get(n, 0) + 1
            self.sym.setdefault(n, a)
        start, low = self.addr('_start'), self.addr('diagnostic_media')
        data = Path(firmware_bin).read_bytes()
        need(len(data) >= low - start, 'linked image extent')
        self.base, self.head = start, data[:low - start]
        self.starts = sorted({a for a, t, _ in rows if t in 'tTW'})

    def addr(self, name):
        need(self.count.get(name) == 1, f'symbol {name} not unique: {self.count.get(name)}')
        return self.sym[name]

    def span(self, name):
        lo = self.addr(name)
        later = [a for a in self.starts if a > lo]
        need(later and later[0] <= self.base + len(self.head), 'no symbol after ' + name)
        return lo, later[0]

    def words(self, lo, hi):
        return [w for (w,) in struct.iter_unpack('<I', self.head[lo - self.base:hi - self.base])]

    def halt_site(self):
        lo, hi = self.span(OBSERVER)
        words = self.words(lo, hi)
        sites = [i for i, w in enumerate(words) if w == WFI]
        need(len(sites) == 1, f'observer has {len(sites)} WFI instructions')
        need(sites[0] + 1 < len(words) and words[sites[0] + 1] == BACK_TO_WFI, 'the WFI is not followed by b .-4')
        return lo + 4 * sites[0]


class Run:
    def __init__(self, v, linked, scenario, edits, fill=None):
        self.l, self.fill = linked, fill
        self.events, self.text, self.faults, self.trace = [], [], [], []
        self.halted = False
        m = self.m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
        m.reg_write(arm.UC_ARM_REG_C1_C0_2, m.reg_read(arm.UC_ARM_REG_C1_C0_2) | (0xf << 20))
        m.reg_write(arm.UC_ARM_REG_FPEXC, 1 << 30)
        m.mem_map(linked.base, (len(linked.head) + 0xfff) & ~0xfff, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_write(linked.base, linked.head)
        m.mem_map(STACK, 0x10000, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        m.mem_map(SENTINEL, 0x1000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        self.card = v.attach_mmio(m, scenario)
        variant(self.card, edits)
        m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, tracer(self.trace), begin=0x60000000, end=0x7fffffff)
        self.allowed = [linked.span(OBSERVER)] + [linked.span(n) for n in PROBE_FUNCS]
        self.halt = linked.halt_site()
        self.stubs = {linked.addr(n): getattr(self, 'stub_' + n) for n in STUBS}
        if fill is not None:
            self.stubs[linked.addr('mocha_wifi_probe')] = self.stub_mocha_wifi_probe
        m.hook_add(uc.UC_HOOK_CODE, self.code)
        m.reg_write(arm.UC_ARM_REG_SP, STACK + 0xc000)
        m.reg_write(arm.UC_ARM_REG_LR, SENTINEL)
        m.reg_write(arm.UC_ARM_REG_CPSR, 0x1d3)

    def go(self):
        try:
            self.m.emu_start(self.l.addr(OBSERVER), SENTINEL, count=8_000_000)
        except uc.UcError as exc:
            self.faults.append(f'unicorn: {exc} at 0x{self.m.reg_read(arm.UC_ARM_REG_PC):08x}')
        except AssertionError as exc:                      # verify.py's card model asserts on bad commands
            self.faults.append(f'card model: {exc!r}')
        if not self.halted and not self.faults:
            self.faults.append('observer did not reach its WFI loop (pc 0x%08x)' % self.m.reg_read(arm.UC_ARM_REG_PC))
        return self

    def fault(self, message):
        self.faults.append(message)
        self.m.emu_stop()

    def reg(self, n):
        return self.m.reg_read(getattr(arm, 'UC_ARM_REG_R%d' % n))

    def string(self, address):
        data = b''
        while b'\0' not in data and len(data) < 256:
            data += bytes(self.m.mem_read(address + len(data), 32))
        need(b'\0' in data, 'unterminated string')
        return data[:data.index(b'\0')].decode('ascii')

    def stub_puts(self):
        self.events.append(('puts',))
        self.text.append(self.string(self.reg(0)))

    def stub_printf(self):
        fmt = self.string(self.reg(0))
        if not (fmt.count('%') <= 3 and fmt.count('%') == fmt.count('%08x')):
            return self.fault('unexpected format ' + fmt)
        args = iter(self.reg(i) for i in (1, 2, 3))
        self.events.append(('printf',))
        self.text.append(re.sub('%08x', lambda _: '%08x' % next(args), fmt))

    def stub_video_sync_all(self):
        self.events.append(('video_sync_all',))

    def stub_udelay(self):
        self.events.append(('udelay', self.reg(0)))

    def stub_mocha_wifi_probe(self):
        ret, data = self.fill
        delay, result = self.reg(0), self.reg(1)
        self.events.append(('probe',))
        if delay != self.l.addr('udelay') or not STACK <= result <= STACK + 0x10000 - len(data):
            return self.fault(f'probe called with delay 0x{delay:08x}, result 0x{result:08x}')
        self.m.mem_write(result, data)
        self.m.reg_write(arm.UC_ARM_REG_R0, ret)

    def code(self, m, pc, size, _):
        if pc in self.stubs:
            self.stubs[pc]()
            m.reg_write(arm.UC_ARM_REG_PC, m.reg_read(arm.UC_ARM_REG_LR))
            return
        if pc == self.halt:
            self.events.append(('halt',))
            self.halted = True
            m.emu_stop()
            return
        if not any(lo <= pc < hi for lo, hi in self.allowed):
            self.fault(f'code outside the observer and the probe at 0x{pc:08x}')


def where(address):
    for name, (lo, n) in WINDOWS.items():
        if lo <= address < lo + n:
            return name
    return None


def check(run, ref, label, expected):
    need(not run.faults, f'{label}: {run.faults}')
    need(run.halted, f'{label}: no halt')
    need(run.trace == ref['trace'], f'{label}: peripheral access sequence differs from the reference '
         f'({len(run.trace)} vs {len(ref["trace"])} accesses)')
    stray = [a for _, a, *_ in run.trace if where(a) is None]
    need(not stray, f'{label}: access outside the five windows: {[hex(a) for a in stray[:4]]}')
    need(not any(OTHER_SDHCI[0] <= a < OTHER_SDHCI[1] for _, a, *_ in run.trace), f'{label}: other SDHCI')
    delays = [e[1] for e in run.events if e[0] == 'udelay']
    need(delays == ref['delays'], f'{label}: udelay arguments differ from the reference')
    kinds = [e[0] for e in run.events if e[0] != 'udelay']
    need(kinds == ['puts', 'puts', 'video_sync_all', 'puts'] + ['printf'] * 11 + ['puts', 'video_sync_all', 'halt'],
         f'{label}: event order {kinds}')
    first = next((i for i, e in enumerate(run.events) if e[0] == 'udelay'), None)
    need(first is None or [e[0] for e in run.events[:first]] == ['puts', 'puts', 'video_sync_all'],
         f'{label}: probing line not flushed before the probe')
    text = ''.join(run.text).split('\n')
    need(text[-1] == '' and text[:-1] == screen(ref['values']), f'{label}: screen text differs: {text}')
    verdict = judge(text[:-1])
    need(verdict['verdict'] == 'MEASURED' and verdict['row'] == expected,
         f'{label}: judged {verdict["verdict"]} {verdict["row"]}, expected {expected}')
    writes = sorted({a for k, a, *_ in run.trace if k == 'W'})
    return dict(variant=label, row=expected, probe=STATUS[ref['values'][1]], restore=STATUS[ref['values'][2]],
                step=ref['values'][3], identity=verdict['detail']['identity']['common'],
                accesses=len(run.trace), writes=sum(1 for k, *_ in run.trace if k == 'W'),
                written_registers=len(writes), delay_calls=len(delays), delay_total_us=sum(delays),
                module_power=ref['powers'], sum='%08x' % checksum(ref['values'])), writes


def distinct(v):
    """A result struct with a different number in every field, and a different return value."""
    r = v.Result()
    for i, (name, ctype) in enumerate(v.Result._fields_):
        bits = 8 * ctypes.sizeof(ctype)
        setattr(r, name, {32: 0xa0000000 | i << 16 | 0x100 + i, 16: 0xb000 + i, 8: 0x40 + i}[bits])
    ret = 0xc0de0001
    values = [ret] + [getattr(r, n) for n in NAMES[1:]]
    need(len(set(values)) == len(values), 'distinct values repeat')
    return ret, bytes(r), values


def observer_case(v, linked):
    ret, data, values = distinct(v)
    run = Run(v, linked, 'active', {}, fill=(ret, data)).go()
    need(not run.faults and run.halted, f'observer, distinct values: {run.faults}')
    need(not run.trace, 'observer, distinct values: peripheral access without the probe')
    kinds = [e[0] for e in run.events]
    need(kinds == ['puts', 'puts', 'video_sync_all', 'probe', 'puts'] + ['printf'] * 11 +
         ['puts', 'video_sync_all', 'halt'], f'observer, distinct values: event order {kinds}')
    text = ''.join(run.text).split('\n')
    need(text[-1] == '' and text[:-1] == screen(values), f'observer, distinct values: screen text differs: {text}')
    return dict(variant='observer only, distinct values', screen_lines=len(text) - 1, sum='%08x' % checksum(values))


def replay_all(firmware_bin, nm_text):
    v = model()
    linked = Linked(firmware_bin, nm_text)
    with tempfile.TemporaryDirectory(prefix='mocha-wifi-ref-') as tmp:
        image = reference_elf(tmp)
    cases, written = [], set()
    for label, scenario, edits, expected in VARIANTS:
        ref = reference(v, image, scenario, edits)
        case, writes = check(Run(v, linked, scenario, edits).go(), ref, label, expected)
        cases.append(case)
        written |= set(writes)
    need(sorted(written) == WRITES, 'written registers over all variants: %s' % sorted(hex(a) for a in written))
    need({c['row'] for c in cases} == set(ROWS) - {'WS'}, 'a row is not reached by any variant')
    return [observer_case(v, linked)] + cases


# ---------------------------------------------------------------------------
# Self-checks of the judge (no firmware needed)


def synthetic(**kw):
    """A consistent value vector: W1 by default; keyword arguments override fields by NAMES."""
    v = dict(zip(NAMES, [0] * len(NAMES)))
    v.update(step=6, last_command=52, last_argument=0x80000800, interrupt_status=0x101, ocr=0xa0ff8000,
             functions=2, cccr=0x32, common_cis=0x1000, manufacturer=0x2d0, product=0x4354, fn1_cis=0x1100,
             io_ready=2, cmd52_value=0x80, cmd53_value=0x80, irq_enable=3)
    v.update(kw)
    if 'ret' not in kw:
        v['ret'] = v['probe_status'] or v['restore_status']
    return [v[n] for n in NAMES]


def judge_cases():
    W1 = synthetic()
    cases = [
        ('W1 common only', screen(W1), 'MEASURED', 'W1'),
        ('W1 F1 MANFID too', screen(synthetic(fn1_manufacturer=0x2d0, fn1_product=0x4354)), 'MEASURED', 'W1'),
        ('W2 product 4329', screen(synthetic(product=0x4329)), 'MEASURED', 'W2'),
        ('W2 F1 product differs', screen(synthetic(fn1_manufacturer=0x2d0, fn1_product=0xa9a6)), 'MEASURED', 'W2'),
        ('W6 exit reset', screen(synthetic(restore_status=5)), 'MEASURED', 'W6'),
        ('W3 IORx timeout', screen(synthetic(step=3, probe_status=9, cmd52_value=0, cmd53_value=0)),
         'MEASURED', 'W3'),
        ('W3 not Broadcom', screen(synthetic(step=2, probe_status=14, manufacturer=0x12d)), 'MEASURED', 'W3'),
        ('W4 no IO card', screen(synthetic(step=1, probe_status=10, manufacturer=0, product=0)), 'MEASURED', 'W4'),
        ('W5 pad power, restore too', screen(synthetic(step=0, probe_status=2, restore_status=2)), 'MEASURED', 'W5'),
        ('WS probing line last', HEAD[:3], 'MEASURED', 'WS'),
        ('blank', [], 'INVALID', None),
        ('heading only', HEAD[:2], 'INVALID', None),
        ('sum off by one digit', screen(W1)[:-2] + [END % (checksum(W1) ^ 1), TAIL], 'INVALID', None),
        ('ret not probe-or-restore', screen(synthetic(ret=9)), 'INVALID', None),
        ('status not reachable at its step', screen(synthetic(step=0, probe_status=9)), 'INVALID', None),
        ('bad argument is never returned here', screen(synthetic(step=0, probe_status=1)), 'INVALID', None),
        ('u8 field too wide', screen(synthetic(functions=0x102)), 'INVALID', None),
        ('step 6 with CMD52/CMD53 differing', screen(synthetic(cmd53_value=0x7f)), 'INVALID', None),
        ('step 6 with one function', screen(synthetic(functions=1)), 'INVALID', None),
        ('done line missing', screen(W1)[:-1], 'INVALID', None),
        ('end line missing', screen(W1)[:-2] + [TAIL], 'INVALID', None),
    ]
    out = []
    for label, lines, verdict, r in cases:
        got = judge(lines)
        need(got['verdict'] == verdict and got['row'] == r, f'judge case {label}: {got["verdict"]} {got["row"]}')
        out.append(dict(case=label, verdict=verdict, row=r, failing=got['failing']))
    need({c['row'] for c in out} >= set(ROWS), 'a row has no judge case')
    return out


def transcription_checks():
    """Every single wrong hex digit in a result or end line, and every missing line, is INVALID."""
    caught = 0
    for values in (synthetic(), synthetic(step=4, probe_status=15, cmd53_value=0x7f, restore_status=0)):
        lines = screen(values)
        need(judge(lines)['verdict'] == 'MEASURED', 'base screen')
        first = lines.index(BEGIN) + 1
        for r in range(first, first + len(FIELDS) + 1):
            for col in [c for m in re.finditer('=([0-9a-f]{8})', lines[r]) for c in range(*m.span(1))]:
                for bit in (1, 2, 4, 8):
                    bad = list(lines)
                    bad[r] = lines[r][:col] + '%x' % (int(lines[r][col], 16) ^ bit) + lines[r][col + 1:]
                    need(judge(bad)['verdict'] == 'INVALID', 'wrong digit accepted: ' + bad[r])
                    caught += 1
        for r in range(1, len(lines)):
            need(judge(lines[:r] + lines[r + 1:])['verdict'] == 'INVALID', 'missing line accepted: ' + lines[r])
            caught += 1
    return caught


def selftest():
    return dict(judge=judge_cases(), transcription_errors_rejected=transcription_checks())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--judge', metavar='FILE', help='transcribed screen lines, one per line')
    mode.add_argument('--selftest', action='store_true')
    args = ap.parse_args()
    if args.judge:
        print(json.dumps(judge(Path(args.judge).read_text().splitlines()), indent=2))
    else:
        result = selftest()
        print(json.dumps(dict(judge_cases=len(result['judge']),
                              transcription_errors_rejected=result['transcription_errors_rejected']), indent=2))


if __name__ == '__main__':
    main()
