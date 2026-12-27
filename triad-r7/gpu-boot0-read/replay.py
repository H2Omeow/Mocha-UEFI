#!/usr/bin/python3 -B
"""Offline replay of the linked GK20A BOOT_0 observer; nothing touches a device.

build.py links the observer into the identity control firmware and calls
replay_all() with the linked firmware.bin and its symbol table. Two layers:

1. The gate. The linked mocha_gpu_gate() runs in Unicorn (Cortex-A15) on
   more than 70,000 synthetic value sets: every SMPS45 control and voltage
   byte pair, topology and sample drift, every failed lookup or read
   position, every single bit of the six registers, and pseudo-random sets.
   Each result must equal the gate the host computes with the pinned
   decoders: the seven state rows of ../gpu-board-facts/replay.py
   (MochaSmps45Observe, MochaPwrDecode) plus the hot reset status row.
   The gate may load only its 13 values and use only its own frame.

2. The observer. The linked mocha_show_gpu_boot0() runs with the snapshot
   reader (../gpu-board-facts/gpu-facts.c), the gate and the BOOT_0 reader.
   Peripheral pages, including the GK20A BAR0 page, are callbacks that
   return fixture values and record every access; the I2C, console and delay
   routines are recorded stubs. For each fixture (synthetic, NOT a
   prediction): the six snapshot loads in order; the BAR0 load exactly once
   and only when the host gate is 0, after its "reading" line was printed and
   flushed; no peripheral write; the same I2C calls as the snapshot; the
   screen text and checksum; the 30 s delay at the end.

--decode FILE turns a transcription of the printed lines into values and
their meaning, rechecks the printed gate against the host decoders and
decodes BOOT_0 with ../gpu-upstream/boot0.c. --facts FILE takes a
transcription of the ../gpu-board-facts screen instead and tells which of the
eight rows hold there, i.e. whether this observer would read BOOT_0 on that
state. --selftest runs the decoder and transcription checks.
"""
import argparse
import ctypes
import hashlib
import importlib.util
import json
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
FACTS, UPSTREAM = TRIAD / 'gpu-board-facts', TRIAD / 'gpu-upstream'
PINNED = {
    FACTS / 'replay.py': '3b028cfaa0cc5a17f0caffbbef574e8b45276a0e3c3e5b2ac28dbe9d00ced69f',
    FACTS / 'gpu-facts.c': 'bc671e2e2b5a4c6ef3799addee1d9350169d87c47013808ba47bd26b9cc6a434',
    UPSTREAM / 'boot0.c': '7ac6bd46a11697f3446deb0ebcd6731f3894bf0225ea798ba2893e6024eeafd3',
    UPSTREAM / 'boot0.h': '8f90b16ee9f12fdb4ca6866e4ecc45c0562b11f5d113e5401a67d945fa8cb353',
}
for _path, _digest in PINNED.items():
    if not _path.is_file() or _path.is_symlink() or hashlib.sha256(_path.read_bytes()).hexdigest() != _digest:
        raise SystemExit(f'FAIL: pinned input changed: {_path}')
_spec = importlib.util.spec_from_file_location('mocha_gpu_facts_replay', FACTS / 'replay.py')
facts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(facts)

Failure, need, sha, u32, checksum = facts.Failure, facts.need, facts.sha, facts.u32, facts.checksum
MMIO, PMIC_REGS, NAMES, NOT_READ = facts.MMIO, facts.PMIC_REGS, facts.NAMES, facts.NOT_READ
BUS, CHIP, OFFSET_LEN, STUBS = facts.BUS, facts.CHIP, facts.OFFSET_LEN, facts.STUBS
ENODEV, ETIMEDOUT, EREMOTEIO = facts.ENODEV, facts.ETIMEDOUT, facts.EREMOTEIO
DECODERS = {**facts.DECODERS, UPSTREAM / 'boot0.c': PINNED[UPSTREAM / 'boot0.c'],
            UPSTREAM / 'boot0.h': PINNED[UPSTREAM / 'boot0.h']}

BAR0 = 0x57000000
PAGES = sorted({a & ~0xfff for _, a in MMIO} | {BAR0})
STACK, SENTINEL, DEVICE = 0x10000000, 0x10100000, 0x0d0c0b00
HEAD = ['', 'Mocha R7 | GK20A BOOT_0 before Windows (read only)', 'reading 6 registers', 'begin schema=gpu-boot0/1']
BODY = facts.BODY + ['gate={}']
READING = 'reading GK20A BOOT_0 at 57000000'
TAIL = facts.TAIL
ROWS = [label for label, _, _ in facts.STATE] + [
    'GPU memory client hot reset not in force (MC_CLIENT_HOTRESET_STAT_1 bit 2 = 0)']
GATE_BITS = len(ROWS)
RET = 0xe12fff1e   # bx lr


def screen(values, gate, boot0):
    it = iter('%08x' % v for v in list(values) + [gate])
    body = [line.format(*(next(it) for _ in range(line.count('{}')))) for line in BODY]
    return (HEAD + body + ([READING] if gate == 0 else []) + ['gk20a boot0=%08x' % boot0,
            'end result=%s sum=%08x' % ('skipped' if gate else 'read', checksum(list(values) + [gate, boot0])),
            TAIL])


class Decoders(facts.Decoders):
    """The snapshot's two decoders and ../gpu-upstream's BOOT_0 decoder, built for this host."""

    class Boot0(ctypes.Structure):
        _fields_ = [('architecture', ctypes.c_uint16), ('implementation', ctypes.c_uint8),
                    ('revision', ctypes.c_uint8), ('selects_gk20a_hal', ctypes.c_uint32)]

    def __init__(self, scratch):
        for path, digest in DECODERS.items():
            need(path.is_file() and not path.is_symlink() and sha(path) == digest, f'decoder changed: {path}')
        lib = Path(scratch) / 'gpu-boot0-decoders.so'
        subprocess.run(['gcc', '-std=c11', '-O1', '-Wall', '-Werror', '-shared', '-fPIC', '-o', str(lib),
                        *(str(p) for p in DECODERS if p.suffix == '.c')], check=True)
        self.lib = ctypes.CDLL(str(lib))
        self.lib.MochaPwrDecode.argtypes = (ctypes.c_uint, ctypes.c_char_p, ctypes.c_uint,
                                            ctypes.POINTER(facts.PwrConfig))
        self.lib.MochaSmps45Observe.argtypes = (ctypes.POINTER(facts.Ops), ctypes.c_void_p,
                                                ctypes.POINTER(facts.View))
        self.lib.MochaGpuDecodeBoot0.argtypes = (ctypes.c_uint32,)
        self.lib.MochaGpuDecodeBoot0.restype = self.Boot0

    def boot0(self, word):
        f = self.lib.MochaGpuDecodeBoot0(word)
        return dict(architecture='0x%x' % f.architecture, implementation='0x%x' % f.implementation,
                    revision='0x%02x' % f.revision, selects_gk20a_hal=bool(f.selects_gk20a_hal),
                    raw_fields=dict(architecture_28_24=word >> 24 & 0x1f, implementation_23_20=word >> 20 & 0xf,
                                    major_revision_7_4=word >> 4 & 0xf, minor_revision_3_0=word & 0xf))


def host_rows(values, dec):
    """The eight rows, from the snapshot's decode plus the hot reset status bit: True, False or None."""
    d = facts.decode(list(values), dec)
    rows = [r['holds'] for r in d['state']]
    rows.append(values[5] >> 2 & 1 == 0)
    return rows, d


def host_gate(values, dec):
    rows, _ = host_rows(values, dec)
    return sum(1 << k for k, holds in enumerate(rows) if holds is not True)


# ---------------------------------------------------------------------------
# Layer 1: the gate alone


class Spans:
    def __init__(self, linked):
        self.l = linked
        self.observer = linked.span('mocha_show_gpu_boot0')
        self.gate = linked.span('mocha_gpu_gate')
        self.facts = self.leaf('mocha_gpu_facts')
        self.boot0 = self.leaf('mocha_gpu_boot0')

    def leaf(self, name):
        lo = self.l.addr(name)
        words = struct.iter_unpack('<I', self.l.head[lo - self.l.base:lo - self.l.base + 0x100])
        rets = [i for i, (w,) in enumerate(words) if w == RET]
        need(rets, name + ': return not found')
        return lo, lo + 4 * (rets[0] + 1)


class GateRunner:
    """Calls the linked gate on a 13-word array; loads only from it, stores only to its own frame."""
    FRAME = 0x200

    def __init__(self, linked):
        self.spans = Spans(linked)
        m = self.m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
        m.mem_map(linked.base, (len(linked.head) + 0xfff) & ~0xfff, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_write(linked.base, linked.head)
        m.mem_map(STACK, 0x10000, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        m.mem_map(SENTINEL, 0x1000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        self.f, self.sp = STACK + 0x100, STACK + 0x8000
        self.faults = []
        m.hook_add(uc.UC_HOOK_BLOCK, self.block)
        m.hook_add(uc.UC_HOOK_MEM_READ, self.load)
        m.hook_add(uc.UC_HOOK_MEM_WRITE, self.store)
        self.calls = 0

    def block(self, m, address, size, _):
        lo, hi = self.spans.gate
        if not (lo <= address < hi or address == SENTINEL):
            self.faults.append(f'gate left its code at 0x{address:08x}')
            m.emu_stop()

    def in_frame(self, address, size):
        return self.sp - self.FRAME <= address and address + size <= self.sp

    def load(self, m, access, address, size, value, _):
        lo, hi = self.spans.gate
        if not (self.f <= address and address + size <= self.f + 4 * len(NAMES) or self.in_frame(address, size)
                or lo <= address and address + size <= hi):
            self.faults.append(f'gate load 0x{address:08x}')
            m.emu_stop()

    def store(self, m, access, address, size, value, _):
        if not self.in_frame(address, size):
            self.faults.append(f'gate store 0x{address:08x}')
            m.emu_stop()

    def __call__(self, values):
        m = self.m
        m.mem_write(self.f, struct.pack('<13I', *values))
        m.reg_write(arm.UC_ARM_REG_R0, self.f)
        m.reg_write(arm.UC_ARM_REG_SP, self.sp)
        m.reg_write(arm.UC_ARM_REG_LR, SENTINEL)
        m.reg_write(arm.UC_ARM_REG_CPSR, 0x1d3)
        try:
            m.emu_start(self.spans.gate[0], SENTINEL, count=4000)
        except uc.UcError as exc:
            self.faults.append(f'unicorn: {exc} at 0x{m.reg_read(arm.UC_ARM_REG_PC):08x}')
        need(not self.faults, f'gate on {["%08x" % v for v in values]}: {self.faults}')
        need(m.reg_read(arm.UC_ARM_REG_PC) == SENTINEL, 'gate did not return')
        need(bytes(m.mem_read(self.f, 4 * len(NAMES))) == struct.pack('<13I', *values), 'gate changed its input')
        self.calls += 1
        return m.reg_read(arm.UC_ARM_REG_R0)


# Synthetic base where every row holds; don't-care bits are distinct so a misplaced value shows. NOT a prediction.
GOOD = [0xb0000000, 0xb1000111, 0xb0020222, 0xb0030333, 0xb0040440, 0xb0050550,
        0, 0x01, 0x11, 0x3d, 0x3d, 0x11, 0x41]


def lcg(seed):
    while True:
        seed = (seed * 1103515245 + 12345) & 0x7fffffff
        yield seed


def gate_sets():
    """(name, list of 13-value sets) for the gate cross-check; synthetic, not predictions."""
    def pmic(r44, r28, r2b, r2bb=None, r28b=None, r44b=None):
        return [r44, r28, r2b, r2b if r2bb is None else r2bb, r28 if r28b is None else r28b,
                r44 if r44b is None else r44b]
    sets = []
    good_mmio = GOOD[:6]
    sets.append(('every control and voltage byte pair, both samples equal',
                 [good_mmio + [0] + pmic(0x01, r28, r2b) for r28 in range(256) for r2b in range(256)]))
    tops = (0x00, 0x01, 0x20, 0x21, 0x1f, 0xdf, 0xff, 0x41)
    drift = [good_mmio + [0] + pmic(a, 0x11, 0x3d, r44b=b) for a in tops for b in tops]
    drift += [good_mmio + [0] + pmic(0x01, a, 0x3d, r28b=b) for a, b in
              ((0x11, 0x12), (0x11, 0x91), (0x10, 0x11), (0x11, 0x10), (0x33, 0x31), (0x11, 0x111))]
    drift += [good_mmio + [0] + pmic(0x01, 0x11, a, r2bb=b) for a, b in
              ((0x3d, 0x3e), (0x3d, 0xbd), (0x00, 0x3d), (0x3d, 0x13d), (0x1a, 0x9a))]
    sets.append(('topology and drift between the two samples', drift))
    fails = []
    for chip in (ENODEV, ETIMEDOUT, EREMOTEIO, 1, 0x7fffffff):
        fails.append(good_mmio + [u32(-chip)] + [NOT_READ] * 6)
    fails.append(good_mmio + [0x00000001] + [NOT_READ] * 6)
    for chip in (ENODEV, EREMOTEIO):           # never printed (bytes after a failed lookup), still refused
        fails.append(good_mmio + [u32(-chip)] + GOOD[7:])
    fails.append(good_mmio + [1] + GOOD[7:])
    for k in range(6):
        for err in (EREMOTEIO, ETIMEDOUT, ENODEV):
            p = GOOD[7:7 + k] + [u32(-err)] + [NOT_READ] * (5 - k)
            fails.append(good_mmio + [0] + p)
        p = list(GOOD[7:])
        p[k] = 0x100 | p[k]           # not a byte although no errno: never produced, still refused
        fails.append(good_mmio + [0] + p)
    sets.append(('failed lookup, failed read at each position, non-byte values', fails))
    flips = []
    for w in range(6):
        for b in range(32):
            v = list(GOOD)
            v[w] ^= 1 << b
            flips.append(v)
    sets.append(('every single bit of the six registers flipped', flips))
    rnd, rows = lcg(0x6b20), []
    for _ in range(4096):
        rows.append([u32(next(rnd) << 1 ^ next(rnd)) for _ in range(6)] + GOOD[6:])
    for _ in range(4096):
        v = [u32(next(rnd) << 1 ^ next(rnd)) for _ in range(6)]
        # Bias the decisive bits toward "holds" so mixed outcomes are common.
        if next(rnd) & 1:
            v[0] &= ~1
            v[1] |= 1 << 24
            v[2] &= ~(1 << 24)
            v[3] |= 3 << 16
            v[4] &= ~4
            v[5] &= ~4
        p = [next(rnd) & 0xff for _ in range(3)]
        if next(rnd) & 1:
            p[0] &= ~0x20
        same = next(rnd) & 3
        tail = [p[2], p[1], p[0]] if same else [next(rnd) & 0xff for _ in range(3)]
        chip = 0 if next(rnd) & 7 else u32(-ENODEV)
        pm = p + tail if not chip else [NOT_READ] * 6
        rows.append(v + [chip] + pm)
    sets.append(('pseudo-random sets (fixed seed)', rows))
    return sets


def gate_crosscheck(linked, dec):
    run = GateRunner(linked)
    out, bits = [], [0] * GATE_BITS
    total = 0
    for name, sets in gate_sets():
        seen, passing = set(), 0
        for values in sets:
            got, want = run(values), host_gate(values, dec)
            need(got == want, f'gate {name}: {["%08x" % v for v in values]} gave {got:#x}, host {want:#x}')
            seen.add(got)
            passing += got == 0
            for k in range(GATE_BITS):
                bits[k] += got >> k & 1
        total += len(sets)
        out.append(dict(set=name, cases=len(sets), gate_zero=passing, distinct_results=len(seen)))
    need(all(bits), f'a gate bit was never set: {bits}')
    return dict(cases=total, calls=run.calls, bit_set_counts=bits, sets=out)


# ---------------------------------------------------------------------------
# Layer 2: the whole observer


def printed(sc):
    pmic = [NOT_READ] * len(PMIC_REGS)
    if sc['chip'] == 0:
        for i, v in enumerate(sc['pmic']):
            pmic[i] = u32(v)
    return list(sc['mmio']) + [u32(sc['chip'])] + pmic


def fixture(name, mmio=None, chip=0, pmic=None, boot0=0x5a5a00c3):
    return dict(name=name, mmio=list(GOOD[:6] if mmio is None else mmio), chip=chip,
                pmic=list(GOOD[7:] if pmic is None else pmic), boot0=boot0)


def scenarios():
    out = [fixture('every row holds; BOOT_0 0x5a5a00c3 (synthetic)'),
           fixture('every row holds; BOOT_0 0x0ea000a1 (synthetic; selects the GK20A HAL in the decoder)',
                   boot0=0x0ea000a1)]
    single = [('row 0 fails: SMPS45 ACTIVE 0', None, dict(pmic=[0x01, 0x10, 0x3d, 0x3d, 0x10, 0x41])),
              ('row 1 fails: SMPS45 STATUS 0', None, dict(pmic=[0x01, 0x01, 0x3d, 0x3d, 0x01, 0x41])),
              ('row 2 fails: clamp engaged', (0, 1), None),
              ('row 3 fails: gpu_ref off', (1, 1 << 24), None),
              ('row 4 fails: GPU in reset', (2, 1 << 24), None),
              ('row 5 fails: pll_p_out5 divider in reset', (3, 1 << 16), None),
              ('row 6 fails: memory client hot reset requested', (4, 4), None),
              ('row 7 fails: hot reset still in force', (5, 4), None)]
    for name, flip, extra in single:
        mmio = list(GOOD[:6])
        if flip:
            mmio[flip[0]] ^= flip[1]
        out.append(fixture(name, mmio=mmio, **(extra or {})))
    out.append(fixture('combined SMPS457 rail', pmic=[0x21, 0x11, 0x3d, 0x3d, 0x11, 0x21]))
    out.append(fixture('SMPS45 control changed between samples', pmic=[0x01, 0x11, 0x3d, 0x3d, 0x12, 0x41]))
    out.append(fixture('chip lookup fails (-ENODEV)', chip=-ENODEV, pmic=[]))
    for k in range(len(PMIC_REGS)):
        out.append(fixture(f'PMIC read {k} fails (-EREMOTEIO)', pmic=GOOD[7:7 + k] + [-EREMOTEIO]))
    out.append(fixture('all zero', mmio=[0] * 6, pmic=[0] * 6))
    out.append(fixture('all ones', mmio=[0xffffffff] * 6, pmic=[0xff] * 6))
    return out


class Run:
    def __init__(self, linked, spans, sc, gate):
        self.l, self.s, self.sc, self.gate = linked, spans, sc, gate
        self.reads, self.events, self.text, self.faults, self.i2c = [], [], [], [], []
        self.values = dict(zip((a for _, a in MMIO), sc['mmio']))
        m = self.m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
        m.mem_map(linked.base, (len(linked.head) + 0xfff) & ~0xfff, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_write(linked.base, linked.head)
        m.mem_map(STACK, 0x10000, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        m.mem_map(SENTINEL, 0x1000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        for page in PAGES:
            m.mmio_map(page, 0x1000, self.mmio_read, page, self.mmio_write, page)
        self.stubs = {linked.addr(n): getattr(self, 'stub_' + n) for n in STUBS}
        m.hook_add(uc.UC_HOOK_CODE, self.code)
        m.hook_add(uc.UC_HOOK_MEM_READ, self.load, begin=STACK, end=STACK + 0xffff)
        m.hook_add(uc.UC_HOOK_MEM_WRITE, self.store, begin=STACK, end=STACK + 0xffff)
        m.reg_write(arm.UC_ARM_REG_SP, STACK + 0x8000)
        m.reg_write(arm.UC_ARM_REG_LR, SENTINEL)
        m.reg_write(arm.UC_ARM_REG_CPSR, 0x1d3)
        self.out = self.gate_in = self.gate_sp = None
        self.gate_calls = self.boot0_calls = 0

    def go(self):
        try:
            self.m.emu_start(self.s.observer[0], SENTINEL, count=40000)
        except uc.UcError as exc:
            self.faults.append(f'unicorn: {exc} at 0x{self.m.reg_read(arm.UC_ARM_REG_PC):08x}')
        if self.m.reg_read(arm.UC_ARM_REG_PC) != SENTINEL and not self.faults:
            self.faults.append('observer did not return')
        return self

    def fault(self, message):
        self.faults.append(message)
        self.m.emu_stop()

    def reg(self, n):
        return self.m.reg_read(getattr(arm, 'UC_ARM_REG_R%d' % n))

    def string(self, address):
        data = bytes(self.m.mem_read(address, 128))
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

    def stub_i2c_get_chip_for_busnum(self):
        bus, address, offset_len, devp = (self.reg(i) for i in range(4))
        self.i2c.append(('chip', bus, address, offset_len))
        self.events.append(('chip',))
        if not STACK <= devp <= STACK + 0x10000 - 4:
            return self.fault(f'device pointer 0x{devp:08x} outside the stack')
        if self.sc['chip'] == 0:
            self.m.mem_write(devp, struct.pack('<I', DEVICE))
        self.m.reg_write(arm.UC_ARM_REG_R0, u32(self.sc['chip']))

    def stub_dm_i2c_reg_read(self):
        k = sum(1 for e in self.i2c if e[0] == 'read')
        self.i2c.append(('read', self.reg(0), self.reg(1)))
        self.events.append(('pmic',))
        if k >= len(self.sc['pmic']):
            return self.fault(f'PMIC read {k} after a failure or beyond the six')
        self.m.reg_write(arm.UC_ARM_REG_R0, u32(self.sc['pmic'][k]))

    def code(self, m, pc, size, _):
        if pc in self.stubs:
            self.stubs[pc]()
            m.reg_write(arm.UC_ARM_REG_PC, m.reg_read(arm.UC_ARM_REG_LR))
            return
        if self.s.observer[0] <= pc < self.s.observer[1]:
            return
        if self.s.facts[0] <= pc < self.s.facts[1]:
            if pc == self.s.facts[0]:
                self.out = m.reg_read(arm.UC_ARM_REG_R0)
            return
        if self.s.gate[0] <= pc < self.s.gate[1]:
            if pc == self.s.gate[0]:
                self.gate_calls += 1
                self.gate_in, self.gate_sp = m.reg_read(arm.UC_ARM_REG_R0), m.reg_read(arm.UC_ARM_REG_SP)
            return
        if self.s.boot0[0] <= pc < self.s.boot0[1]:
            if pc == self.s.boot0[0]:
                self.boot0_calls += 1
            return
        self.fault(f'code outside the observer at 0x{pc:08x} ({self.l.function_at(pc)})')

    def mmio_read(self, m, off, size, page):
        address = page + off
        self.reads.append((address, size))
        self.events.append(('read',))
        if address == BAR0 and size == 4:
            if self.gate != 0:
                self.fault(f'BAR0 load although the host gate is {self.gate:#x}')
                return 0
            if sum(1 for a, _ in self.reads if a == BAR0) > 1:
                self.fault('second BAR0 load')
                return 0
            return self.sc['boot0']
        if address not in self.values or size != 4:
            self.fault(f'unexpected read 0x{address:08x}/{size}')
            return 0
        return self.values[address]

    def mmio_write(self, m, off, size, value, page):
        self.fault(f'peripheral write 0x{page + off:08x}={value:#x}')

    def where(self, m):
        pc = m.reg_read(arm.UC_ARM_REG_PC)
        for name in ('facts', 'gate', 'boot0'):
            lo, hi = getattr(self.s, name)
            if lo <= pc < hi:
                return name
        return None

    def gate_frame(self, address, size):
        return self.gate_sp - GateRunner.FRAME <= address and address + size <= self.gate_sp

    def load(self, m, access, address, size, value, _):
        if self.where(m) == 'gate' and not (
                self.gate_in <= address and address + size <= self.gate_in + 4 * len(NAMES)
                or self.gate_frame(address, size)):
            self.fault(f'gate load 0x{address:08x}')
        elif self.where(m) == 'boot0':
            self.fault(f'BOOT_0 reader stack load 0x{address:08x}')

    def store(self, m, access, address, size, value, _):
        where = self.where(m)
        if where == 'facts':
            if self.out is None or not (self.out <= address and address + size <= self.out + 4 * len(MMIO)):
                self.fault(f'reader store outside out[] at 0x{address:08x}')
        elif where == 'gate' and not self.gate_frame(address, size):
            self.fault(f'gate store 0x{address:08x}')
        elif where == 'boot0':
            self.fault(f'BOOT_0 reader store 0x{address:08x}')


def expected_events(sc, gate):
    k = 0 if sc['chip'] else len(sc['pmic'])
    ev = (['puts', 'puts', 'video_sync_all'] + ['read'] * len(MMIO) +
          ['puts', 'printf', 'printf', 'printf', 'puts', 'video_sync_all', 'chip'] + ['pmic'] * k +
          ['printf'] * 4)
    if gate == 0:
        ev += ['puts', 'video_sync_all', 'read']
    return ev + ['printf', 'printf', 'puts', 'video_sync_all', 'udelay']


def check(run, sc, gate):
    label = sc['name']
    need(not run.faults, f'{label}: {run.faults}')
    want = [(a, 4) for _, a in MMIO] + ([(BAR0, 4)] if gate == 0 else [])
    need(run.reads == want, f'{label}: read sequence {[(hex(a), n) for a, n in run.reads]}')
    need(run.gate_calls == 1 and run.boot0_calls == (gate == 0), f'{label}: gate {run.gate_calls}, '
         f'BOOT_0 reader {run.boot0_calls} calls')
    calls = [('chip', BUS, CHIP, OFFSET_LEN)]
    if sc['chip'] == 0:
        calls += [('read', DEVICE, r) for r in PMIC_REGS[:len(sc['pmic'])]]
    need(run.i2c == calls, f'{label}: I2C calls {run.i2c}')
    need([e[0] for e in run.events] == expected_events(sc, gate), f'{label}: event order {run.events}')
    need(run.events[-1] == ('udelay', 30_000_000), f'{label}: tail {run.events[-1]}')
    values = printed(sc)
    boot0 = sc['boot0'] if gate == 0 else NOT_READ
    text = ''.join(run.text).split('\n')
    need(text[-1] == '' and text[:-1] == screen(values, gate, boot0), f'{label}: screen text differs: {text}')
    return dict(fixture=label, gate='%08x' % gate, mmio_reads=len(run.reads), bar0_loads=int(gate == 0),
                i2c_calls=len(run.i2c), screen_lines=len(text) - 1,
                sum='%08x' % checksum(values + [gate, boot0]))


def replay_all(firmware_bin, nm_text):
    linked = facts.Linked(firmware_bin, nm_text)
    spans = Spans(linked)
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-boot0-replay-', dir='/var/tmp') as tmp:
        dec = Decoders(tmp)
        cases = []
        for sc in scenarios():
            gate = host_gate(printed(sc), dec)
            cases.append(check(Run(linked, spans, sc, gate).go(), sc, gate))
        need(sum(1 for c in cases if c['gate'] == '00000000') == 2, 'the two passing fixtures do not both pass')
        need(len({c['gate'] for c in cases}) >= 10, 'fixtures do not spread over the gate rows')
        crosscheck = gate_crosscheck(linked, dec)
    return dict(observer=cases, gate=crosscheck)


# ---------------------------------------------------------------------------
# Decoding a transcription


def parse(lines):
    """Values, gate and BOOT_0 from the lines between begin and end; structure and checksum checked."""
    lines = [x.strip() for x in lines if x.strip()]
    need('begin schema=gpu-boot0/1' in lines, 'no "begin schema=gpu-boot0/1" line')
    rest = lines[lines.index('begin schema=gpu-boot0/1') + 1:]
    need(len(rest) >= len(BODY) + 2, 'lines missing after begin')
    values = []
    for template, line in zip(BODY, rest):
        pattern = '([0-9a-fA-F]{8})'.join(re.escape(part) for part in template.split('{}'))
        m = re.fullmatch(pattern, line)
        need(m, f'line does not match "{template}": {line}')
        values += [int(g, 16) for g in m.groups()]
    values, gate = values[:len(NAMES)], values[len(NAMES)]
    at = len(BODY)
    need(gate < 1 << GATE_BITS, 'gate has bits beyond the eight rows')
    if gate == 0:
        need(rest[at] == READING, 'gate 0 but no "%s" line' % READING)
        at += 1
    else:
        need(rest[at] != READING, 'BOOT_0 was read although the gate is not 0')
    need(len(rest) > at + 1, 'lines missing at the end')
    m = re.fullmatch(r'gk20a boot0=([0-9a-fA-F]{8})', rest[at])
    need(m, 'BOOT_0 line missing or malformed: ' + rest[at])
    boot0 = int(m.group(1), 16)
    m = re.fullmatch(r'end result=(read|skipped) sum=([0-9a-fA-F]{8})', rest[at + 1])
    need(m, 'end line missing or malformed: ' + rest[at + 1])
    need(int(m.group(2), 16) == checksum(values + [gate, boot0]), 'checksum differs: a value was misread or mistyped')
    need(m.group(1) == ('skipped' if gate else 'read'), 'end line word does not match the gate')
    need(gate == 0 or boot0 == NOT_READ, 'BOOT_0 value although the gate is not 0')
    facts.validate(values)
    return values, gate, boot0


def decode(values, gate, boot0, dec):
    rows, d = host_rows(values, dec)
    host = sum(1 << k for k, holds in enumerate(rows) if holds is not True)
    need(host == gate, f'printed gate {gate:08x} differs from the host decoders ({host:08x})')
    d.pop('boot0_read_proposal', None)
    d['state'] = [dict(check=label, holds=holds) for label, holds in zip(ROWS, rows)]
    d['gate'] = '%08x' % gate
    if gate:
        d['boot0'] = 'not read: ' + '; '.join(ROWS[k] for k in range(GATE_BITS) if gate >> k & 1)
    else:
        d['boot0'] = dict(word='%08x' % boot0, **dec.boot0(boot0))
    return d


def facts_gate(lines, dec):
    """The rows and gate implied by a transcribed ../gpu-board-facts screen (schema gpu-facts/1)."""
    values = facts.parse(lines)
    rows, _ = host_rows(values, dec)
    gate = sum(1 << k for k, holds in enumerate(rows) if holds is not True)
    return dict(gate='%08x' % gate, state=[dict(check=label, holds=holds) for label, holds in zip(ROWS, rows)],
                this_observer='would read BOOT_0 once' if gate == 0 else 'would print skipped and not read BOOT_0')


def decoder_checks(dec):
    base = list(GOOD)
    rows, _ = host_rows(base, dec)
    need(all(r is True for r in rows) and host_gate(base, dec) == 0, 'decoder: base fixture fails')
    out = []
    for sc in scenarios():
        values = printed(sc)
        gate = host_gate(values, dec)
        boot0 = sc['boot0'] if gate == 0 else NOT_READ
        values2, gate2, boot02 = parse(screen(values, gate, boot0))
        need((values2, gate2, boot02) == (values, gate, boot0), 'decoder: round trip ' + sc['name'])
        d = decode(values, gate, boot0, dec)
        out.append(dict(fixture=sc['name'], gate=d['gate'],
                        boot0=d['boot0'] if isinstance(d['boot0'], str) else d['boot0']['selects_gk20a_hal']))
    d = decode(base, 0, 0x0ea000a1, dec)
    need(d['boot0']['selects_gk20a_hal'] is True and d['boot0']['architecture'] == '0xe0'
         and d['boot0']['implementation'] == '0xa' and d['boot0']['revision'] == '0xa1', 'decoder: BOOT_0 fields')
    for word in (0x0eb000a1, 0x1ea000a1, 0xffffffff, 0x00000000):
        need(decode(base, 0, word, dec)['boot0']['selects_gk20a_hal'] is False, f'decoder: {word:08x} selects')
    try:
        decode(base, 1, NOT_READ, dec)
    except Failure:
        pass
    else:
        raise SystemExit('FAIL: decoder accepted a printed gate that disagrees with the host')
    for sc in scenarios():                 # a snapshot screen of the same state implies the same gate
        values = printed(sc)
        need(facts_gate(facts.screen(values), dec)['gate'] == '%08x' % host_gate(values, dec),
             'decoder: snapshot gate ' + sc['name'])
    out.append(dict(check='snapshot screens imply the same gate', fixtures=len(scenarios())))
    return out


def transcription_checks(dec):
    """A transcribed screen parses back; a wrong digit, a missing line or a broken structure is rejected."""
    caught = missing = 0
    samples = []
    for sc in scenarios():
        values = printed(sc)
        gate = host_gate(values, dec)
        samples.append((values, gate, sc['boot0'] if gate == 0 else NOT_READ))
    for values, gate, boot0 in samples:
        lines = screen(values, gate, boot0)
        first = lines.index('begin schema=gpu-boot0/1')
        end = len(lines) - 1     # the tail line is not part of the transcription
        for row in range(first + 1, end):
            for col in [c for m in re.finditer('=([0-9a-f]{8})', lines[row]) for c in range(*m.span(1))]:
                bad = list(lines)
                bad[row] = lines[row][:col] + '%x' % (int(lines[row][col], 16) ^ 1) + lines[row][col + 1:]
                try:
                    parse(bad)
                except Failure:
                    caught += 1
                    continue
                raise SystemExit('FAIL: wrong digit accepted: ' + bad[row])
        for row in range(first, end):
            try:
                parse(lines[:row] + lines[row + 1:])
            except Failure:
                missing += 1
                continue
            raise SystemExit('FAIL: missing line accepted: ' + lines[row])
    broken = []
    values, gate, boot0 = samples[0]
    need(gate == 0, 'first sample does not pass the gate')
    read, skipped = screen(values, 0, boot0), screen(values, 4, NOT_READ)
    at = skipped.index('gk20a boot0=80000000')
    variants = [('end word "skipped" with gate 0', [x.replace('end result=read', 'end result=skipped') for x in read]),
                ('end word "read" with a nonzero gate',
                 [x.replace('end result=skipped', 'end result=read') for x in skipped]),
                ('reading line with a nonzero gate', skipped[:at] + [READING] + skipped[at:]),
                ('BOOT_0 value with a nonzero gate', screen(values, 4, 0x0ea000a1)),
                ('gate bit beyond the eight rows', screen(values, 0x100, NOT_READ))]
    for label, bad in variants:
        try:
            parse(bad)
        except Failure as exc:
            broken.append(dict(pattern=label, rejected_by=str(exc)))
            continue
        raise SystemExit('FAIL: broken structure accepted: ' + label)
    return dict(samples=len(samples), single_digit_errors_rejected=caught, missing_lines_rejected=missing,
                broken_structures=broken)


def selftest():
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-boot0-decode-', dir='/var/tmp') as tmp:
        dec = Decoders(tmp)
        return dict(decoder=decoder_checks(dec), transcription=transcription_checks(dec),
                    decoders={str(p.relative_to(TRIAD)): d for p, d in DECODERS.items()})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--decode', metavar='FILE', help='transcription of the lines from begin to end')
    mode.add_argument('--facts', metavar='FILE', help='transcription of a ../gpu-board-facts screen')
    mode.add_argument('--selftest', action='store_true')
    args = ap.parse_args()
    if args.selftest:
        print(json.dumps(selftest(), indent=2))
        return
    if args.facts:
        lines = Path(args.facts).read_text().splitlines()
        with tempfile.TemporaryDirectory(prefix='mocha-gpu-boot0-decode-', dir='/var/tmp') as tmp:
            print(json.dumps(facts_gate(lines, Decoders(tmp)), indent=2))
        return
    values, gate, boot0 = parse(Path(args.decode).read_text().splitlines())
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-boot0-decode-', dir='/var/tmp') as tmp:
        print(json.dumps(decode(values, gate, boot0, Decoders(tmp)), indent=2))


if __name__ == '__main__':
    try:
        main()
    except Failure as exc:
        raise SystemExit('FAIL: ' + str(exc))
