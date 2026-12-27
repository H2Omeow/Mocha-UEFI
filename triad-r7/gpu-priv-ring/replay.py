#!/usr/bin/python3 -B
"""Offline replay of the linked GK20A priv-ring probe; nothing touches a device.

Derived from ../gpu-idle-state/replay.py. New here: the five GK20A stores of
the stock gk20a_reset_priv_ring(), allowed only as (address, value) pairs of
GPU_WRITES, only after the gate (mc_enable, gpc2clk_out and bus_intr_0 as read
on 2026-12-22), in the stock order and with the stock 20 us waits; and a model
of the words involved, in which the gpcpll words answer or not after the reset.

Board is this file's own model. It was not compared with hardware. Its values
are synthetic, NOT predictions. What the replay can show:
  - which addresses are written, with which values, in which order;
  - that nothing is written when the start state is not the one recorded on
    2026-12-13, and that BOOT_0 is loaded only with the rail reported on, the
    clamp off, reset released, the memory client let go and the clock set;
  - that every failure after the first write runs the whole restore order;
  - that each step is announced and flushed before it runs;
  - that the screen text and checksum equal an independent rendering.

--decode FILE turns a transcription of the printed lines into the values and
what they mean. --selftest runs the transcription checks.
"""
import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent

CLAMP, ENB_X, RST_X, RST_SET, RST_CLR, PLLP_OUTC = 0x7000e6d4, 0x60006280, 0x6000628c, 0x60006290, 0x60006294, 0x6000667c
MC_CTRL, MC_STAT, BOOT0 = 0x70019970, 0x70019974, 0x57000000
GET = (CLAMP, ENB_X, RST_X, PLLP_OUTC, MC_CTRL, MC_STAT)
GPU, MC_GPU = 1 << 24, 1 << 2
PLLP_FOUND, PLLP_HALF = 0x00030000, 0x02030000
WORDS = [0x200, 0x137250, 0x137100, 0x12004c, 0x120050, 0x120058, 0x12005c, 0x120060, 0x120074, 0x120078, 0x122204,
         0x1100, 0x9084, 0x9088, 0x137000, 0x137004, 0x13700c, 0x137018, 0x13701c]
WORD_NAMES = ['mc_enable', 'gpc2clk_out', 'sel_vco', 'ringmaster_command', 'ringmaster_start_results',
              'ringmaster_intr_status0', 'ringmaster_intr_status1', 'ringmaster_global_ctl', 'ringmaster_enum_fbp',
              'ringmaster_enum_gpc', 'sys_decode_config', 'bus_intr_0', 'pri_timeout_save_0', 'pri_timeout_save_1',
              'gpcpll_cfg', 'gpcpll_coeff', 'gpcpll_cfg2', 'gpcpll_cfg3', 'gpcpll_ndiv_slowdown']
MC_ENABLE, GPC2CLK, RING_CMD, DECODE = 0x200, 0x137250, 0x12004c, 0x122204
EN_FOUND, EN_OFF, CLK_FOUND, CLK_FAST = 0xc0010020, 0xc0010000, 0x8110003c, 0x81100000
# Every store to the GK20A aperture that may ever happen, in the only allowed order.
GPU_STORES = [(GPC2CLK, CLK_FAST), (MC_ENABLE, EN_OFF), (MC_ENABLE, EN_FOUND), (RING_CMD, 4), (DECODE, 2)]
GPU_WRITES = set(GPU_STORES)
READBACK = [1, 0, 0, 3, 10]                # table index loaded after each store
BUS_INTR, SAVE0, SAVE1 = 0x1100, 0x9084, 0x9088
WORD_ADDR = {BOOT0 + off for off in WORDS}
PAGES = sorted({a & ~0xfff for a in (*GET, RST_SET, RST_CLR, BOOT0, *WORD_ADDR)})
STACK, SENTINEL, DEVICE = 0x90000000, 0xa0000000, 0x9f001000
BUS, CHIP, OFFSET_LEN = 0, 0x58, 1
NOT_READ, UNSTABLE = 0x80000000, 0x80000001
ENODEV, EREMOTEIO = 19, 121
STUBS = ('puts', 'printf', 'video_sync_all', 'udelay', 'i2c_get_chip_for_busnum', 'dm_i2c_reg_read',
         'dm_i2c_reg_write')
PROBE_FUNCTIONS = ('mocha_gpu_ring_probe', 'mgp_stat_held', 'mgp_rail', 'mgp_read')
SOC_FUNCTIONS = ('mocha_gpu_get', 'mocha_gpu_put', 'mocha_gpu_boot0', 'mocha_gpu_word', 'mocha_gpu_poke')
# What may ever be written, anywhere.
SOC_WRITES = {(RST_SET, GPU), (RST_CLR, GPU), (CLAMP, 0), (CLAMP, 1), (PLLP_OUTC, PLLP_FOUND), (PLLP_OUTC, PLLP_HALF)}
PMIC_WRITES = {(0x28, 0x00), (0x28, 0x01)}

NAMES = ['S_GPU_RG', 'S_ENB_X', 'S_RST_X', 'S_PLLP_OUTC', 'S_CTRL1', 'S_STAT1', 'S_CHIP', 'S_R44', 'S_R28', 'S_R2B',
         'STAGE', 'T_STAT1', 'T_RST_X', 'T_PLLP_OUTC', 'T_R28', 'T_R2B', 'T_GPU_RG', 'T_RST_X2', 'T_CTRL1', 'BOOT0',
         'E_GPU_RG', 'E_ENB_X', 'E_RST_X', 'E_PLLP_OUTC', 'E_CTRL1', 'E_STAT1', 'E_R44', 'E_R28', 'E_R2B', 'RESTORED',
         *('PRE_' + n for n in WORD_NAMES[:14]),
         'RB_gpc2clk_out', 'RB_mc_enable_off', 'RB_mc_enable_on', 'RB_ringmaster_command', 'RB_sys_decode_config',
         *('POST_' + n for n in WORD_NAMES[:14]), *('POST_' + n for n in WORD_NAMES[14:]),
         *('PLL_' + n for n in WORD_NAMES[11:14]), 'PHASE']
PRE, WR, POST, PLL, PHASE = 30, 44, 49, 63, 71
assert len(NAMES) == 72
TITLE = 'Mocha R7 | GK20A priv-ring probe | WRITES power state and GPU'
RING_LINES = ['ring: reading before', 'ring: W1 gpc2clk_out bypass divider = 0', 'ring: W2 priv ring off, 20 us, on',
              'ring: W3 ringmaster command = 4', 'ring: W4 sys decode config = 2', 'ring: reading after',
              'ring: reading gpcpll']
GATE_LINE = 'ring: state differs, GPU not written'
TAIL = 'Mocha R7 | not continuing | hold POWER to switch off'
STEPS = ['step 1 hold GPU memory client', 'step 2 assert GPU reset', 'step 3 pwr clock = PLLP/2',
         'step 4 GPU rail on (PMIC 0x28 = 01)', 'step 5 remove clamp', 'step 6 release GPU reset',
         'step 7 let GPU memory client go', 'step 8 reading BOOT_0']
STEP_VALUES = [('stat1', [11]), ('rst_x', [12]), ('pllp_outc', [13]), ('r28 r2b', [14, 15]), ('gpu_rg', [16]),
               ('rst_x', [17]), ('ctrl1', [18]), ('boot0', [19])]
START_LINES = [('s gpu_rg={} enb_x={} rst_x={}', [0, 1, 2]), ('s pllp_outc={} ctrl1={} stat1={}', [3, 4, 5]),
               ('s chip={} r44={}', [6, 7]), ('s r28={} r2b={}', [8, 9])]
END_LINES = [('e gpu_rg={} enb_x={} rst_x={}', [20, 21, 22]), ('e pllp_outc={} ctrl1={} stat1={}', [23, 24, 25]),
             ('e r44={} r28={} r2b={}', [26, 27, 28]), ('t stat1={} rst_x={} pllp_outc={}', [11, 12, 13]),
             ('t r28={} r2b={} gpu_rg={}', [14, 15, 16]), ('t rst_x={} ctrl1={}', [17, 18]),
             ('boot0={} stage={} restored={}', [19, 10, 29]),
             *(('w {} {} {}', [i, i + 1, i + 2]) for i in range(30, 72, 3))]
STAGE_TEXT = ['start state differs or step 1 failed', 'step 2 (assert reset) failed', 'step 3 (clock) failed',
              'step 4 (rail on) failed', 'step 5 (remove clamp) failed', 'step 6 (release reset) failed',
              'step 7 (let memory client go) failed', 'stopped before BOOT_0 was read', 'BOOT_0 was read']


class Failure(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise Failure(message)


def u32(v):
    return v & 0xffffffff


def checksum(values):
    s = 0
    for v in values:
        s = ((s << 1 | s >> 31) & 0xffffffff) ^ v
    return s


# ---------------------------------------------------------------------------
# The model

FIELD = dict(clamp=1, enb=0x01020000, rst=0, pllp=PLLP_FOUND, ctrl=0, chip=0, r44=0x10, r28=0x00, r2b=0x42)


class Board:
    """Five SoC registers, BOOT_0 and three PMIC bytes. Knobs in sc make one thing misbehave."""

    def __init__(self, sc):
        self.sc = sc
        for k, v in FIELD.items():
            setattr(self, k, sc.get(k, v))
        self.stat_reads = self.pmic_reads = self.boot0_reads = self.word_reads = 0
        self.bus, self.save0, self.save1 = sc.get('bus_pre', 0), 0, 0
        self.gpu = {MC_ENABLE: sc.get('mc_enable', EN_FOUND), GPC2CLK: sc.get('gpc2clk', CLK_FOUND), 0x137100: 0,
                    RING_CMD: 0, 0x120050: 1, 0x120058: 0, 0x12005c: 0, 0x120060: 0, 0x120074: 1, 0x120078: 1, DECODE: 1,
                    0x137000: 0x00000002, 0x137004: 0x00013201, 0x13700c: 0x00000028, 0x137018: 0x00000100, 0x13701c: 0x00000004}
        self.stores = []                   # GPU stores so far, in order
        self.log = []                      # ('w', address, value) | ('pw', reg, value) | ('boot0',)
        self.problems = []

    def active(self):
        return (self.r28 & 3) == 1 and bool(self.r28 & 0x30) and self.clamp == 0 and not self.rst & GPU

    def state(self):
        return dict(clamp=self.clamp, enb=self.enb, rst=self.rst, pllp=self.pllp, ctrl=self.ctrl, r44=self.r44,
                    r28=self.r28, r2b=self.r2b)

    def read(self, address):
        if address == MC_STAT:
            self.stat_reads += 1
            if self.sc.get('stat') == 'never' and self.ctrl & MC_GPU:
                return 0
            if self.sc.get('stat') == 'flaky' and self.stat_reads <= 9:
                return MC_GPU if self.stat_reads % 2 else 0
            return self.sc.get('stat_other', 0) | (MC_GPU if self.ctrl & MC_GPU or not self.active() else 0)
        if address == BOOT0:
            self.boot0_reads += 1
            self.log.append(('boot0',))
            if not (self.active() and not self.ctrl & MC_GPU and self.pllp == PLLP_HALF):
                self.problems.append('BOOT_0 loaded while the model is not powered, released and clocked')
            return self.sc.get('boot0', 0x0ea000a1)
        if address in WORD_ADDR:
            return self.word(address - BOOT0)
        if address in (RST_SET, RST_CLR):
            self.problems.append('read of a set/clear register')
            return 0
        return {CLAMP: self.clamp, ENB_X: self.enb, RST_X: self.rst, PLLP_OUTC: self.pllp, MC_CTRL: self.ctrl}[address]

    def ring_on(self):
        return bool(self.gpu[MC_ENABLE] & 0x20)

    def word(self, off):
        """A GK20A register load. Synthetic values."""
        self.word_reads += 1
        self.log.append(('g', off))
        if not (self.active() and not self.ctrl & MC_GPU and self.boot0_reads == 1):
            self.problems.append('GK20A word %06x loaded while not powered, released and identified' % off)
        if off == BUS_INTR:
            return self.bus
        if off == SAVE0:
            return self.save0
        if off == SAVE1:
            return self.save1
        if off >= 0x120000 and not self.ring_on():
            self.problems.append('GK20A word %06x loaded while the priv ring is disabled' % off)
        bad = (0x137000 <= off <= 0x13701c and not (self.stores == GPU_STORES and self.sc.get('pll', 'ok') == 'ok')) or \
              (0x120000 <= off < 0x123000 and self.sc.get('ring') == 'blocked')
        if bad:
            self.bus |= 4
            self.save0, self.save1 = 0x80000001 | off, 0
            return 0xbadf3000
        return self.gpu[off]

    def poke(self, off, value):
        """A GK20A register store: only the stock five, in the stock order, each once."""
        self.log.append(('gw', off, value))
        if (off, value) not in GPU_WRITES:
            self.problems.append('GPU store outside the allowed set: %06x=%08x' % (off, value))
            return
        if len(self.stores) >= 5 or GPU_STORES[len(self.stores)] != (off, value):
            self.problems.append('GPU store out of order: %06x=%08x after %d' % (off, value, len(self.stores)))
        if not (self.active() and not self.ctrl & MC_GPU and self.boot0_reads == 1):
            self.problems.append('GPU store while not powered, released and identified')
        if off >= 0x120000 and not self.ring_on():
            self.problems.append('GPU store %06x while the priv ring is disabled' % off)
        self.stores.append((off, value))
        if off == MC_ENABLE and self.sc.get('ring_bit') == 'stuck' and not value & 0x20:
            return
        if off == RING_CMD:
            return                         # the model's command completes at once and reads 0
        self.gpu[off] = value

    def write(self, address, value):
        self.log.append(('w', address, value))
        stuck = self.sc.get('stuck')
        if address == MC_CTRL:
            if value & ~MC_GPU != self.ctrl & ~MC_GPU:
                self.problems.append('MC control: a bit other than the GPU client changed')
            if not (stuck == 'ctrl_clear' and not value & MC_GPU and self.boot0_reads == 0 and self.r28 & 3):
                self.ctrl = value
        elif (address, value) not in SOC_WRITES:
            self.problems.append('write outside the allowed set: %08x=%08x' % (address, value))
        elif address == RST_SET:
            if stuck != 'reset_assert':
                self.rst |= value
        elif address == RST_CLR:
            if not (stuck == 'reset_release' and self.r28 & 3):
                self.rst &= ~value
        elif address == CLAMP:
            if not (stuck == 'clamp_off' and value == 0):
                self.clamp = value
        elif address == PLLP_OUTC:
            if not (stuck == 'pllp' and value == PLLP_HALF):
                self.pllp = value

    def pmic_read(self, reg):
        self.pmic_reads += 1
        if self.sc.get('pmic_read_fails') == self.pmic_reads:
            return -EREMOTEIO
        if reg not in (0x44, 0x28, 0x2b):
            self.problems.append('PMIC read of register %02x' % reg)
            return 0
        return {0x44: self.r44, 0x28: self.r28, 0x2b: self.r2b}[reg]

    def pmic_write(self, reg, value):
        self.log.append(('pw', reg, value))
        if (reg, value) not in PMIC_WRITES:
            self.problems.append('PMIC write outside the allowed set: %02x=%02x' % (reg, value))
            return 0
        rail = self.sc.get('rail')
        if value == 1:
            if rail == 'write_fails':
                return -EREMOTEIO
            self.r28 = 0x01 if rail == 'status_off' else 0x11
            if rail == 'voltage_moves':
                self.r2b = 0x38
        else:
            self.r28 = 0x00
        return 0


# ---------------------------------------------------------------------------
# An independent rendering of what the probe must do and print

def reference(sc):
    b = Board(sc)
    v = [NOT_READ] * len(NAMES)
    v[10] = v[29] = v[PHASE] = 0
    lines = ['', TITLE, 'reading start state']
    for i, a in enumerate(GET):
        v[i] = b.read(a)
    v[6] = u32(b.chip)
    if b.chip == 0:
        v[7], v[8], v[9] = (u32(b.pmic_read(r)) for r in (0x44, 0x28, 0x2b))
    lines.append('begin schema=gpu-ring/1')
    lines += [fmt.format(*('%08x' % v[i] for i in idx)) for fmt, idx in START_LINES]
    start_ok = (v[0] == 1 and v[1] & GPU and not v[2] & GPU and v[3] == PLLP_FOUND and not v[4] & MC_GPU and
                v[6] == 0 and v[7] <= 0xff and not v[7] & 0x20 and v[8] == 0 and v[9] == 0x42)

    def held():
        for _ in range(100):
            first = b.read(MC_STAT)
            if all(b.read(MC_STAT) == first for _ in range(5)) and first & MC_GPU:
                return first
        return UNSTABLE

    def held_exact():                      # the probe stops comparing at the first difference
        for _ in range(100):
            first = b.read(MC_STAT)
            same = True
            for _ in range(5):
                if b.read(MC_STAT) != first:
                    same = False
                    break
            if same and first & MC_GPU:
                return first
        return UNSTABLE

    del held
    if not start_ok:
        lines.append('start state differs: nothing written')
    else:
        def forward():
            lines.append(STEPS[0])
            b.write(MC_CTRL, b.read(MC_CTRL) | MC_GPU)
            v[11] = held_exact()
            if v[11] == UNSTABLE or not b.read(MC_CTRL) & MC_GPU:
                return
            v[10] = 1
            lines.append(STEPS[1])
            b.write(RST_SET, GPU)
            v[12] = b.read(RST_X)
            if not v[12] & GPU:
                return
            v[10] = 2
            lines.append(STEPS[2])
            b.write(PLLP_OUTC, PLLP_HALF)
            v[13] = b.read(PLLP_OUTC)
            if v[13] != PLLP_HALF:
                return
            v[10] = 3
            lines.append(STEPS[3])
            r = b.pmic_write(0x28, 1)
            v[14], v[15] = u32(b.pmic_read(0x28)), u32(b.pmic_read(0x2b))
            if r or v[14] > 0xff or v[14] & 3 != 1 or not v[14] & 0x30 or v[15] != 0x42:
                return
            v[10] = 4
            lines.append(STEPS[4])
            b.write(CLAMP, 0)
            v[16] = b.read(CLAMP)
            if v[16]:
                return
            v[10] = 5
            lines.append(STEPS[5])
            b.write(RST_CLR, GPU)
            v[17] = b.read(RST_X)
            if v[17] & GPU:
                return
            v[10] = 6
            lines.append(STEPS[6])
            b.write(MC_CTRL, b.read(MC_CTRL) & ~MC_GPU)
            v[18] = b.read(MC_CTRL)
            if v[18] & MC_GPU:
                return
            v[10] = 7
            lines.append(STEPS[7])
            v[19] = b.read(BOOT0)
            v[10] = 8
            if v[19] >> 20 & 0x1ff != 0x0ea:
                return
            def load(dst, lo, hi):
                for i in range(lo, hi):
                    v[dst + i - lo] = b.read(BOOT0 + WORDS[i])

            lines.append(RING_LINES[0])
            load(PRE, 0, 11)
            load(PRE + 11, 11, 14)
            v[PHASE] = 1
            if v[PRE] != EN_FOUND or v[PRE + 1] != CLK_FOUND or v[PRE + 11] != 0:
                lines.append(GATE_LINE)
                return
            for k, (off, value) in enumerate(GPU_STORES):
                if k != 2:
                    lines.append(RING_LINES[1 + k - (k > 2)])
                b.poke(off, value)
                v[WR + k] = b.read(BOOT0 + WORDS[READBACK[k]])
            v[PHASE] = 2
            lines.append(RING_LINES[5])
            load(POST, 0, 11)
            load(POST + 11, 11, 14)
            v[PHASE] = 3
            lines.append(RING_LINES[6])
            load(PLL, 14, 19)
            load(PLL + 5, 11, 14)
            v[PHASE] = 4

        forward()
        lines.append('restoring')
        b.write(MC_CTRL, b.read(MC_CTRL) | MC_GPU)
        held_exact()
        b.write(CLAMP, 1)
        b.write(RST_SET, GPU)
        b.pmic_write(0x28, 0)
        b.write(PLLP_OUTC, PLLP_FOUND)
        b.write(RST_CLR, GPU)
        b.write(MC_CTRL, b.read(MC_CTRL) & ~MC_GPU)
    lines.append('reading end state')
    for i, a in enumerate(GET):
        v[20 + i] = b.read(a)
    if b.chip == 0:
        v[26], v[27], v[28] = (u32(b.pmic_read(r)) for r in (0x44, 0x28, 0x2b))
    v[29] = int(v[20:26] == v[0:6] and v[26:29] == v[7:10])
    lines += [fmt.format(*('%08x' % v[i] for i in idx)) for fmt, idx in END_LINES]
    lines += ['end sum=%08x' % checksum(v), TAIL]
    return v, lines, b


FULL = [('w', MC_CTRL, MC_GPU), ('w', RST_SET, GPU), ('w', PLLP_OUTC, PLLP_HALF), ('pw', 0x28, 1), ('w', CLAMP, 0),
        ('w', RST_CLR, GPU), ('w', MC_CTRL, 0), ('boot0',)]
RESTORE = [('w', MC_CTRL, MC_GPU), ('w', CLAMP, 1), ('w', RST_SET, GPU), ('pw', 0x28, 0), ('w', PLLP_OUTC, PLLP_FOUND),
           ('w', RST_CLR, GPU), ('w', MC_CTRL, 0)]

# stage = steps completed; None = the start state differs and nothing may be written.
SCENARIOS = [
    dict(name='all steps, GK20A-like word', stage=8, restored=1),
    dict(name='all steps, BOOT_0 reads zero', stage=8, restored=1, boot0=0),
    dict(name='all steps, BOOT_0 reads ones', stage=8, restored=1, boot0=0xffffffff),
    dict(name='all steps, other status bits set', stage=8, restored=1, stat_other=0x40, boot0=0x12b000a1),
    dict(name='status settles after flapping', stage=8, restored=1, stat='flaky'),
    dict(name='ring reset, gpcpll answers afterwards', stage=8, restored=1, phase=4),
    dict(name='ring reset, gpcpll still fails', stage=8, restored=1, phase=4, pll='no'),
    dict(name='ring reset, priv ring bit does not clear', stage=8, restored=1, phase=4, ring_bit='stuck'),
    dict(name='gate: mc_enable differs', stage=8, restored=1, phase=1, mc_enable=0xc0010120),
    dict(name='gate: gpc2clk_out differs', stage=8, restored=1, phase=1, gpc2clk=0x81100000),
    dict(name='gate: error flag already set', stage=8, restored=1, phase=1, bus_pre=8),
    dict(name='gate: ringmaster words do not answer', stage=8, restored=1, phase=1, ring='blocked'),
    dict(name='start: clamp already off', stage=None, clamp=0),
    dict(name='start: gpu_ref off', stage=None, enb=0x00020000),
    dict(name='start: GPU in reset', stage=None, rst=GPU),
    dict(name='start: pll_p_out5 word differs', stage=None, pllp=0x04030000),
    dict(name='start: memory client already held', stage=None, ctrl=MC_GPU),
    dict(name='start: PMIC lookup fails', stage=None, chip=-ENODEV),
    dict(name='start: topology read fails', stage=None, pmic_read_fails=1),
    dict(name='start: combined SMPS457 rail', stage=None, r44=0x30),
    dict(name='start: rail already on', stage=None, r28=0x11),
    dict(name='start: control read fails', stage=None, pmic_read_fails=2),
    dict(name='start: other voltage code', stage=None, r2b=0x38),
    dict(name='start: voltage read fails', stage=None, pmic_read_fails=3),
    dict(name='step 1: status never holds', stage=0, restored=1, stat='never'),
    dict(name='step 2: reset does not assert', stage=1, restored=1, stuck='reset_assert'),
    dict(name='step 3: clock word does not take', stage=2, restored=1, stuck='pllp'),
    dict(name='step 4: rail write fails', stage=3, restored=1, rail='write_fails'),
    dict(name='step 4: rail status stays off', stage=3, restored=1, rail='status_off'),
    dict(name='step 4: control read-back fails', stage=3, restored=1, pmic_read_fails=4),
    dict(name='step 4: voltage code moved', stage=3, restored=0, rail='voltage_moves'),
    dict(name='step 5: clamp stays', stage=4, restored=1, stuck='clamp_off'),
    dict(name='step 6: reset stays asserted while the rail is on', stage=5, restored=1, stuck='reset_release'),
    dict(name='step 7: memory client stays held', stage=6, restored=1, stuck='ctrl_clear'),
]


# ---------------------------------------------------------------------------
# The linked code in Unicorn

class Linked:
    """Code and read-only data of a linked firmware.bin, below the RAM disk."""

    def __init__(self, firmware_bin, nm_text):
        rows = [(int(p[0], 16), p[1], p[2]) for p in (line.split() for line in nm_text.splitlines()) if len(p) == 3]
        self.rows = rows
        start = [a for a, _, n in rows if n == '_start']
        low = [a for a, _, n in rows if n == 'diagnostic_media']
        need(len(start) == len(low) == 1, 'image bounds')
        data = Path(firmware_bin).read_bytes()
        need(len(data) >= low[0] - start[0], 'linked image extent')
        self.base, self.head = start[0], data[:low[0] - start[0]]
        self.text = sorted({(a, n) for a, t, n in rows if t in 'tTW'})
        self.starts = sorted({a for a, _ in self.text})

    def spans(self, names, exact):
        """[lo, hi) of every text symbol called name, or name.suffix when the compiler cloned it."""
        out = []
        for name in names:
            found = [a for a, n in self.text if n == name or (not exact and n.startswith(name + '.'))]
            need(found if not exact else len(found) == 1, f'symbol {name}: {len(found)} definitions')
            for lo in found:
                later = [a for a in self.starts if a > lo]
                need(later and later[0] < self.base + len(self.head), 'no symbol after ' + name)
                out.append((lo, later[0]))
        return out

    def addr(self, name):
        found = [a for a, n in self.text if n == name]
        need(len(found) == 1, f'symbol {name} not unique: {len(found)}')
        return found[0]

    def function_at(self, pc):
        best = None
        for a, n in self.text:
            if a > pc:
                break
            best = n
        return best


class Run:
    def __init__(self, linked, sc):
        import unicorn as uc
        from unicorn import arm_const as arm
        self.uc, self.arm = uc, arm
        self.l, self.sc, self.b = linked, sc, Board(sc)
        self.events, self.text, self.faults, self.i2c = [], [], [], []
        self.us = 0
        self.flushed = self.done = False
        m = self.m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
        m.mem_map(linked.base, (len(linked.head) + 0xfff) & ~0xfff, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_write(linked.base, linked.head)
        m.mem_map(STACK, 0x10000, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        m.mem_map(SENTINEL, 0x1000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        for page in PAGES:
            m.mmio_map(page, 0x1000, self.mmio_read, page, self.mmio_write, page)
        self.probe = linked.spans(PROBE_FUNCTIONS, exact=False)
        self.soc = linked.spans(SOC_FUNCTIONS, exact=True)
        self.entry = linked.addr('mocha_gpu_ring_probe')
        self.stubs = {linked.addr(n): getattr(self, 'stub_' + n) for n in STUBS}
        m.hook_add(uc.UC_HOOK_CODE, self.code)
        m.hook_add(uc.UC_HOOK_MEM_WRITE, self.store, begin=STACK, end=STACK + 0xffff)
        m.reg_write(arm.UC_ARM_REG_SP, STACK + 0x8000)
        m.reg_write(arm.UC_ARM_REG_LR, SENTINEL)
        m.reg_write(arm.UC_ARM_REG_CPSR, 0x1d3)

    def go(self):
        try:
            self.m.emu_start(self.entry, SENTINEL, count=600000)
        except self.uc.UcError as exc:
            self.faults.append(f'unicorn: {exc} at 0x{self.m.reg_read(self.arm.UC_ARM_REG_PC):08x}')
        if self.m.reg_read(self.arm.UC_ARM_REG_PC) == SENTINEL:
            self.faults.append('the probe returned; it must not')
        elif not self.done and not self.faults:
            self.faults.append('the probe did not reach its final hold')
        return self

    def fault(self, message):
        self.faults.append(message)
        self.m.emu_stop()

    def reg(self, n):
        return self.m.reg_read(getattr(self.arm, 'UC_ARM_REG_R%d' % n))

    def ret(self, value):
        self.m.reg_write(self.arm.UC_ARM_REG_R0, u32(value))

    def string(self, address):
        data = bytes(self.m.mem_read(address, 128))
        return data[:data.index(b'\0')].decode('ascii')

    def stub_puts(self):
        self.flushed = False
        self.events.append(('text', self.us))
        self.text.append(self.string(self.reg(0)))

    def stub_printf(self):
        fmt = self.string(self.reg(0))
        if not (fmt.count('%') <= 3 and fmt.count('%') == fmt.count('%08x')):
            return self.fault('unexpected format ' + fmt)
        args = iter(self.reg(i) for i in (1, 2, 3))
        self.flushed = False
        self.events.append(('text', self.us))
        self.text.append(re.sub('%08x', lambda _: '%08x' % next(args), fmt))

    def stub_video_sync_all(self):
        self.flushed = True
        self.events.append(('sync', self.us))

    def stub_udelay(self):
        us = self.reg(0)
        if self.text and self.text[-1] == TAIL + '\n':
            if us != 1000000 or not self.flushed:
                return self.fault('final hold: udelay(%d), flushed=%s' % (us, self.flushed))
            self.holds = getattr(self, 'holds', 0) + 1
            if self.holds == 3:            # three rounds of the final loop: it does not fall through
                self.done = True
                self.m.emu_stop()
            return
        if us not in (10, 20, 5000):
            return self.fault('unexpected delay %d' % us)
        self.us += us

    def stub_i2c_get_chip_for_busnum(self):
        bus, address, offset_len, devp = (self.reg(i) for i in range(4))
        self.i2c.append(('chip', bus, address, offset_len))
        if not STACK <= devp <= STACK + 0x10000 - 4:
            return self.fault(f'device pointer 0x{devp:08x} outside the stack')
        if self.b.chip == 0:
            self.m.mem_write(devp, struct.pack('<I', DEVICE))
        self.ret(self.b.chip)

    def stub_dm_i2c_reg_read(self):
        if self.reg(0) != DEVICE:
            return self.fault('PMIC read on another device')
        self.events.append(('pmic_read', self.us, self.reg(1)))
        self.ret(self.b.pmic_read(self.reg(1)))

    def stub_dm_i2c_reg_write(self):
        if self.reg(0) != DEVICE:
            return self.fault('PMIC write on another device')
        self.events.append(('pmic_write', self.us, self.reg(1), self.reg(2), self.flushed))
        self.ret(self.b.pmic_write(self.reg(1), self.reg(2)))

    def inside(self, spans, pc):
        return any(lo <= pc < hi for lo, hi in spans)

    def code(self, m, pc, size, _):
        if pc in self.stubs:
            self.stubs[pc]()
            m.reg_write(self.arm.UC_ARM_REG_PC, m.reg_read(self.arm.UC_ARM_REG_LR))
            return
        if self.inside(self.probe, pc) or self.inside(self.soc, pc):
            return
        self.fault(f'code outside the probe at 0x{pc:08x} ({self.l.function_at(pc)})')

    def mmio_read(self, m, off, size, page):
        address = page + off
        if size != 4 or address not in (*GET, BOOT0, *WORD_ADDR):
            self.fault(f'unexpected read 0x{address:08x}/{size}')
            return 0
        if not self.inside(self.soc, m.reg_read(self.arm.UC_ARM_REG_PC)):
            self.fault('register read outside gpu-ring.c')
        if address == BOOT0:
            self.events.append(('boot0', self.us, self.flushed))
        elif address in WORD_ADDR:
            self.events.append(('word', self.us, address - BOOT0, self.flushed, len(self.text)))
        return self.b.read(address)

    def mmio_write(self, m, off, size, value, page):
        address = page + off
        if size == 4 and address in WORD_ADDR:
            if not self.inside(self.soc, m.reg_read(self.arm.UC_ARM_REG_PC)):
                self.fault('GPU store outside gpu-ring.c')
            self.events.append(('poke', self.us, address - BOOT0, value, self.flushed, len(self.text)))
            return self.b.poke(address - BOOT0, value)
        if size != 4 or address not in (MC_CTRL, RST_SET, RST_CLR, CLAMP, PLLP_OUTC):
            return self.fault(f'unexpected write 0x{address:08x}/{size}={value:#x}')
        if not self.inside(self.soc, m.reg_read(self.arm.UC_ARM_REG_PC)):
            self.fault('register write outside gpu-ring.c')
        self.events.append(('write', self.us, address, value, self.flushed))
        self.b.write(address, value)

    def store(self, m, access, address, size, value, _):
        if self.inside(self.soc, m.reg_read(self.arm.UC_ARM_REG_PC)):
            self.fault(f'gpu-ring.c stored to memory at 0x{address:08x}')


def check(run, sc):
    label = sc['name']
    need(not run.faults, f'{label}: {run.faults}')
    need(not run.b.problems, f'{label}: {run.b.problems}')
    values, lines, ref = reference(sc)
    need(not ref.problems, f'{label}: reference model problems {ref.problems}')
    text = ''.join(run.text).split('\n')
    need(text[-1] == '' and text[:-1] == lines, f'{label}: screen text differs:\n{text[:-1]}\n{lines}')
    need(run.b.log == ref.log, f'{label}: access order differs from the reference')
    need(run.i2c == [('chip', BUS, CHIP, OFFSET_LEN)], f'{label}: chip lookup {run.i2c}')
    log, stage = run.b.log, sc['stage']
    if stage is None:
        need(not log and values[10] == 0 and values[PHASE] == 0, f'{label}: a start mismatch must write nothing')
        need(values[29] == int('pmic_read_fails' not in sc), f'{label}: restored flag {values[29]}')   # a failed read is not equal to a later good one
    else:
        gk = stage == 8 and sc.get('boot0', 0x0ea000a1) >> 20 & 0x1ff == 0x0ea
        phase = sc.get('phase', 4) if gk else 0
        need(phase == 0 or 'phase' in sc or sc is SCENARIOS[0] or sc.get('stat') == 'flaky', f'{label}: fixture lacks a phase')
        idx = lambda lo, hi: [('g', WORDS[i]) for i in range(lo, hi)]
        loads = []
        if phase >= 1:
            loads += idx(0, 11) + idx(11, 14)
        if phase >= 2:
            for (off, value), rb in zip(GPU_STORES, READBACK):
                loads += [('gw', off, value), ('g', WORDS[rb])]
            loads += idx(0, 11) + idx(11, 14) + idx(14, 19) + idx(11, 14)
        want = FULL[:min(stage + 1, 8)] + loads + RESTORE
        need(values[PHASE] == phase and run.b.stores == (GPU_STORES if phase >= 2 else []), f'{label}: phase {values[PHASE]}, stores {run.b.stores}')
        words = [e for e in run.events if e[0] == 'word']
        pokes = [e for e in run.events if e[0] == 'poke']
        need(all(e[3] for e in words) and all(e[4] for e in pokes), f'{label}: GK20A access before its line was flushed')
        need(len({e[-1] for e in words + pokes}) == {0: 0, 1: 1, 4: 7}[phase], f'{label}: text printed inside a section')
        if pokes:
            order = [e for e in run.events if e[0] in ('word', 'poke')]
            at = lambda e: order.index(e)
            need(pokes[2][1] - pokes[1][1] >= 20, f'{label}: priv ring re-enabled before 20 us')
            need(order[at(pokes[3])][1] - pokes[2][1] >= 20, f'{label}: ring command before 20 us after the enable')
        need(values[10] == stage and values[29] == sc['restored'], f'{label}: stage {values[10]} restored {values[29]}')
        need((run.b.state() == Board(sc).state()) == bool(sc['restored']), f'{label}: restored flag disagrees with the model')
        need(run.b.boot0_reads == (stage == 8), f'{label}: BOOT_0 loads {run.b.boot0_reads}')
        need(run.b.r28 == 0 and run.b.clamp == 1, f'{label}: rail or clamp left open')
        # every store and the BOOT_0 load come after a flush of the line that announces them
        acts = [e for e in run.events if e[0] in ('write', 'pmic_write', 'boot0')]
        forward = acts[:min(stage + 1, 8)]
        need(all(e[-1] for e in forward) and acts[len(forward)][-1], f'{label}: a step ran before its line was flushed')
        # delays: 5 ms after each rail write before the next PMIC or register access; 10 us inside both sequences
        times = [(e[0], e[1]) + tuple(e[2:4]) for e in run.events if e[0] in ('write', 'pmic_write', 'pmic_read', 'boot0')]
        for i, e in enumerate(times):
            if e[0] == 'pmic_write':
                need(i + 1 < len(times) and times[i + 1][1] - e[1] >= 5000, f'{label}: no 5 ms after the rail write')
        when = {}
        for e in times:
            when.setdefault((e[0],) + e[2:], []).append(e[1])
        if stage >= 4:
            need(when[('write', CLAMP, 0)][0] - when[('pmic_write', 0x28, 1)][0] >= 5010, f'{label}: clamp removed early')
        if stage >= 5:
            need(when[('write', RST_CLR, GPU)][0] - when[('write', CLAMP, 0)][0] >= 10, f'{label}: reset released early')
        if stage >= 6:
            need(when[('write', MC_CTRL, 0)][0] - when[('write', RST_CLR, GPU)][0] >= 10, f'{label}: client let go early')
        if stage >= 7 and stage == 8:
            need([t for n, t, *_ in times if n == 'boot0'][0] - when[('write', MC_CTRL, 0)][0] >= 10, f'{label}: BOOT_0 early')
        r = [e for e in run.events if e[0] in ('write', 'pmic_write')][-len(RESTORE):]
        need(r[1][1] - r[0][1] >= 10 and r[2][1] - r[1][1] >= 10 and r[3][1] - r[2][1] >= 10 and r[4][1] - r[3][1] >= 5000,
             f'{label}: restore delays')
    return dict(fixture=label, stage=values[10], restored=values[29], soc_writes=sum(1 for e in log if e[0] == 'w'),
                pmic_writes=sum(1 for e in log if e[0] == 'pw'), boot0_loads=run.b.boot0_reads,
                gpu_word_loads=run.b.word_reads, gpu_stores=len(run.b.stores), phase=values[PHASE],
                screen_lines=len(lines), sum='%08x' % checksum(values))


def replay_all(firmware_bin, nm_text):
    linked = Linked(firmware_bin, nm_text)
    return [check(Run(linked, sc).go(), sc) for sc in SCENARIOS]


# ---------------------------------------------------------------------------
# Decoding a transcription

def parse(lines):
    """Lines from 'begin' to 'end sum=' -> the 72 values, or Failure."""
    lines = [' '.join(x.split()) for x in lines if x.strip()]
    need(lines and lines[0] == 'begin schema=gpu-ring/1', 'first line must be: begin schema=gpu-ring/1')
    need(re.fullmatch(r'end sum=[0-9a-f]{8}', lines[-1]), 'last line must be: end sum=xxxxxxxx')
    v = [None] * len(NAMES)
    templates = START_LINES + END_LINES
    for line in lines[1:-1]:
        if line.startswith(('step ', 'ring: ', 'restoring', 'reading ', 'start state differs')) or \
                re.fullmatch(r'(stat1|rst_x|pllp_outc|gpu_rg|ctrl1|boot0|r28)=[0-9a-f]{8}( r2b=[0-9a-f]{8})?', line):
            continue                       # progress lines; their values are repeated in the t and boot0 lines
        for fmt, idx in templates:
            m = re.fullmatch(re.escape(fmt).replace(r'\{\}', '([0-9a-f]{8})'), line)
            if m and fmt.startswith('w ') and v[idx[0]] is not None:
                continue                   # w lines are identical in form: they fill in order
            if m:
                for i, word in zip(idx, m.groups()):
                    need(v[i] is None, f'value given twice: {NAMES[i]}')
                    v[i] = int(word, 16)
                break
        else:
            raise Failure('line not understood: ' + line)
    missing = [NAMES[i] for i, x in enumerate(v) if x is None]
    need(not missing, f'missing values: {missing}')
    need(checksum(v) == int(lines[-1][8:], 16), 'checksum differs from the screen: check the transcription')
    return v


def decode(v):
    d = dict(zip(NAMES, ('%08x' % x for x in v)))
    stage, boot0 = v[10], v[19]
    need(stage <= 8 and v[29] <= 1 and v[PHASE] <= 4, 'stage, restored flag or phase out of range')
    wrote = v[11] != NOT_READ
    out = dict(values=d, wrote_anything=wrote, steps_completed=stage,
               stopped_at=None if stage == 8 else ('start state check' if not wrote else STAGE_TEXT[stage]),
               restored=bool(v[29]))
    if stage == 8:
        key = boot0 >> 20 & 0x1ff
        out['boot0'] = dict(word='%08x' % boot0, architecture='%02x' % (boot0 >> 24 & 0x1f), implementation='%x' % (boot0 >> 20 & 0xf),
                            major_revision=boot0 >> 4 & 0xf, minor_revision=boot0 & 0xf, key_28_20='%03x' % key,
                            selects_gk20a=key == 0x0ea)
        out['verdict'] = ('BOOT_0 selects the GK20A HAL' if key == 0x0ea else
                          'BOOT_0 was read but does not select GK20A')
        named = lambda base, names: {n: '%08x' % v[base + i] for i, n in enumerate(names)}
        out['phase'] = v[PHASE]
        out['phase_text'] = ['no GK20A word read', 'read before; gate refused, GPU not written', 'stores done',
                             'stores done, read after', 'stores done, read after, gpcpll read'][v[PHASE]]
        if v[PHASE] >= 1:
            out['before'] = named(PRE, WORD_NAMES[:14])
            out['gate'] = dict(mc_enable_as_found=v[PRE] == EN_FOUND, gpc2clk_out_as_found=v[PRE + 1] == CLK_FOUND,
                               bus_intr_0_clear=v[PRE + 11] == 0)
        if v[PHASE] >= 2:
            rb = v[WR:WR + 5]
            out['stores'] = dict(readbacks=named(WR, NAMES[WR:WR + 5]),
                                 gpc2clk_out_took=rb[0] == CLK_FAST, priv_ring_bit_cleared=rb[1] == EN_OFF,
                                 priv_ring_bit_set_again=rb[2] == EN_FOUND, decode_config_reads_2=rb[4] == 2)
        if v[PHASE] >= 3:
            out['after'] = named(POST, WORD_NAMES[:14])
        if v[PHASE] >= 4:
            pll = named(PLL, WORD_NAMES[14:])
            out['gpcpll'] = dict(words=pll, error_values=[n for n, x in pll.items() if x.startswith('bad')],
                                 bus_intr_0='%08x' % v[PLL + 5], pri_timeout_save_0='%08x' % v[PLL + 6],
                                 pri_timeout_save_1='%08x' % v[PLL + 7])
            out['gpcpll_answers'] = not out['gpcpll']['error_values'] and v[PLL + 5] == v[POST + 11]
        out['note'] = ('Raw words. error_values lists words of the form badxxxxx; whether a word is plausible '
                       'otherwise is not judged here.')
    else:
        out['verdict'] = 'no BOOT_0: ' + out['stopped_at']
    if not v[29]:
        out['attention'] = 'the end state differs from the start state: compare the s and e lines'
    return out


def transcription_checks():
    cases = []
    for sc in SCENARIOS:
        v, lines, _ = reference(sc)
        got = parse(lines[lines.index('begin schema=gpu-ring/1'):-1])
        need(got == v, sc['name'] + ': round trip')
        d = decode(got)
        need(d['steps_completed'] == (sc['stage'] or 0) and d['wrote_anything'] == (sc['stage'] is not None), sc['name'] + ': decode')
        cases.append(sc['name'])
    v, lines, _ = reference(SCENARIOS[0])
    body = lines[lines.index('begin schema=gpu-ring/1'):-1]
    need(decode(parse(body))['boot0']['selects_gk20a'] and not decode(parse(
        reference(SCENARIOS[1])[1][3:-1]))['boot0']['selects_gk20a'], 'verdict')
    by = {s['name']: decode(parse(reference(s)[1][3:-1])) for s in SCENARIOS[:8] + SCENARIOS[5:12]}
    need(by['ring reset, gpcpll answers afterwards']['gpcpll_answers'] and
         not by['ring reset, gpcpll still fails']['gpcpll_answers'] and
         not by['ring reset, priv ring bit does not clear']['stores']['priv_ring_bit_cleared'] and
         by['gate: mc_enable differs']['phase'] == 1 and not by['gate: mc_enable differs']['gate']['mc_enable_as_found'] and
         not by['gate: error flag already set']['gate']['bus_intr_0_clear'] and 'stores' not in by['gate: gpc2clk_out differs'],
         'ring decode')
    rejected = 0
    for i, line in enumerate(body):
        for m in re.finditer(r'[0-9a-f]{8}', line):
            if line.startswith((' ', 'step', 'ring')):
                continue
            digit = m.start() + 7
            bad = line[:digit] + ('0' if line[digit] != '0' else '1') + line[digit + 1:]
            try:
                parse(body[:i] + [bad] + body[i + 1:])
            except Failure:
                rejected += 1
            else:
                raise Failure('a changed digit was accepted: ' + bad)
    for broken in (body[1:], body[:-1], body[:3] + body[4:], body + [body[2]]):
        try:
            parse(broken)
        except Failure:
            rejected += 1
        else:
            raise Failure('a damaged transcription was accepted')
    return dict(round_trips=len(cases), damaged_rejected=rejected)


def selftest():
    return dict(transcription=transcription_checks())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--decode', type=Path, metavar='FILE')
    g.add_argument('--selftest', action='store_true')
    args = ap.parse_args()
    try:
        if args.selftest:
            print(json.dumps(selftest(), indent=2))
        else:
            data = args.decode.read_bytes()
            out = decode(parse(data.decode('ascii').splitlines()))
            out['transcription_sha256'] = hashlib.sha256(data).hexdigest()
            print(json.dumps(out, indent=2))
    except Failure as exc:
        raise SystemExit(f'FAIL: {exc}')


if __name__ == '__main__':
    main()
