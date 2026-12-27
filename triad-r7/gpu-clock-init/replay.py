#!/usr/bin/python3 -B
"""Offline replay of the linked GK20A clock probe; nothing touches a device.

Derived from ../gpu-priv-ring/replay.py. New here: OSC_CTRL is loaded; after the
five stores of the priv ring reset come the stores of the stock first GPU clock
setting, a count of the GPU clock, and the stock way to switch the PLL off. They
are allowed only as whole (address, value) sequences (SEQUENCES), and the model
also objects on its own when the coefficients change while the PLL is enabled,
when the clock is switched to a PLL that is not locked or without the 1:2 output
divider, when the PLL is disabled while it drives the clock, and when the rail is
clamped with the PLL on.

Board is this file's own model. It was not compared with hardware. Its values
are synthetic, NOT predictions. What the replay can show:
  - which addresses are written, with which values, in which order;
  - that nothing is written when the start state is not the one recorded on
    2026-12-13, and that BOOT_0 is loaded only with the rail reported on, the
    clamp off, reset released, the memory client let go and the clock set;
  - that a refused gate leaves the GK20A (first gate) or its PLL (second) unwritten;
  - that a PLL which does not lock is never used, and is switched off again;
  - that every failure after the first write runs the whole restore order;
  - that each step is announced and flushed before it runs;
  - that the screen text and checksum equal an independent rendering.
sweep() runs the routines of gpu-clock.c alone with every argument up to 255 and
some large ones: each number makes exactly the designed access, all others none.

--decode FILE turns a transcription of the printed lines into the values and
what they mean by the criteria of README.md. --selftest runs the transcription
checks.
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
MC_CTRL, MC_STAT, BOOT0, OSC_CTRL = 0x70019970, 0x70019974, 0x57000000, 0x60006050
GET = (CLAMP, ENB_X, RST_X, PLLP_OUTC, MC_CTRL, MC_STAT)
GPU, MC_GPU = 1 << 24, 1 << 2
PLLP_FOUND, PLLP_HALF = 0x00030000, 0x02030000
WORDS = [0x200, 0x137250, 0x137100, 0x137000, 0x137004, 0x13700c, 0x137018, 0x13701c, 0x1100, 0x9084, 0x9088,
         0x120050, 0x100, 0x134124, 0x134128, 0x12004c, 0x122204]
WORD_NAMES = ['mc_enable', 'gpc2clk_out', 'sel_vco', 'gpcpll_cfg', 'gpcpll_coeff', 'gpcpll_cfg2', 'gpcpll_cfg3',
              'gpcpll_ndiv_slowdown', 'bus_intr_0', 'pri_timeout_save_0', 'pri_timeout_save_1',
              'ringmaster_start_results', 'mc_intr_0', 'clk_cntr_cfg', 'clk_cntr_cnt', 'ringmaster_command',
              'sys_decode_config']
MC_ENABLE, GPC2CLK, SEL_VCO, CFG, COEFF = 0x200, 0x137250, 0x137100, 0x137000, 0x137004
RING_CMD, DECODE, START, MC_INTR, CNTR, CNT = 0x12004c, 0x122204, 0x120050, 0x100, 0x134124, 0x134128
EN_FOUND, EN_OFF, CLK_FOUND, CLK_FAST, CLK_HALF = 0xc0010020, 0xc0010000, 0x8110003c, 0x81100000, 0x81100200
COEFF_FOUND, COEFF_SET, LOCK, CNT_RESET, CNT_START = 0x00014201, 0x00015401, 0x00020000, 0x01000000, 0x00110064
OSC_FOUND, REF_MHZ, REF_CYCLES, POLLS = 0x80000011, 12, 100, 151
PL_TO_DIV = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 12, 16, 20, 24, 32]      # clk_gk20a.c
# Every store to the GK20A aperture that may ever happen, in the only allowed orders.
RING = [(GPC2CLK, CLK_FAST), (MC_ENABLE, EN_OFF), (MC_ENABLE, EN_FOUND), (RING_CMD, 4), (DECODE, 2)]
PLL_ON = [(GPC2CLK, CLK_FAST), (GPC2CLK, CLK_HALF), (SEL_VCO, 0), (CFG, 0), (COEFF, COEFF_SET), (CFG, 1)]
SWITCH, COUNT = [(SEL_VCO, 1), (GPC2CLK, CLK_FAST)], [(CNTR, CNT_RESET), (CNTR, CNT_START)]
PLL_OFF = [(SEL_VCO, 0), (CFG, 0)]
SEQUENCES = {0: [], 1: [], 2: RING, 3: RING + PLL_ON + PLL_OFF, 4: RING + PLL_ON + SWITCH + COUNT + PLL_OFF}
BUS_INTR, SAVE0, SAVE1 = 0x1100, 0x9084, 0x9088
WORD_ADDR = {BOOT0 + off for off in WORDS}
PAGES = sorted({a & ~0xfff for a in (*GET, RST_SET, RST_CLR, BOOT0, *WORD_ADDR)})
STACK, SENTINEL, DEVICE = 0x90000000, 0xa0000000, 0x9f001000
BUS, CHIP, OFFSET_LEN = 0, 0x58, 1
NOT_READ, UNSTABLE = 0x80000000, 0x80000001
ENODEV, EREMOTEIO = 19, 121
STUBS = ('puts', 'printf', 'video_sync_all', 'udelay', 'timer_get_us', 'i2c_get_chip_for_busnum', 'dm_i2c_reg_read',
         'dm_i2c_reg_write')
PROBE_FUNCTIONS = ('mocha_gpu_clock_probe', 'mgp_clock', 'mgp_stat_held', 'mgp_rail', 'mgp_read')
SOC_FUNCTIONS = ('mocha_gpu_get', 'mocha_gpu_put', 'mocha_gpu_boot0', 'mocha_gpu_word', 'mocha_gpu_poke')
# What may ever be written, anywhere.
SOC_WRITES = {(RST_SET, GPU), (RST_CLR, GPU), (CLAMP, 0), (CLAMP, 1), (PLLP_OUTC, PLLP_FOUND), (PLLP_OUTC, PLLP_HALF)}
PMIC_WRITES = {(0x28, 0x00), (0x28, 0x01)}

NAMES = ['S_GPU_RG', 'S_ENB_X', 'S_RST_X', 'S_PLLP_OUTC', 'S_CTRL1', 'S_STAT1', 'S_CHIP', 'S_R44', 'S_R28', 'S_R2B',
         'STAGE', 'T_STAT1', 'T_RST_X', 'T_PLLP_OUTC', 'T_R28', 'T_R2B', 'T_GPU_RG', 'T_RST_X2', 'T_CTRL1', 'BOOT0',
         'E_GPU_RG', 'E_ENB_X', 'E_RST_X', 'E_PLLP_OUTC', 'E_CTRL1', 'E_STAT1', 'E_R44', 'E_R28', 'E_R2B', 'RESTORED',
         *('PRE_' + WORD_NAMES[i] for i in (0, 1, 8, 9, 10)),
         'RB_gpc2clk_out', 'RB_mc_enable_off', 'RB_mc_enable_on', 'RB_ringmaster_command', 'RB_sys_decode_config',
         'SET_osc_ctrl', 'SET_ringmaster_start_results', *('SET_' + n for n in WORD_NAMES[1:11]),
         'C1_gpc2clk_out', 'C2_gpc2clk_out', 'C3_sel_vco', 'C4_gpcpll_cfg', 'C5_gpcpll_coeff', 'C6_gpcpll_cfg',
         'LOADS_WITHOUT_LOCK', 'LAST_gpcpll_cfg', 'C7_sel_vco', 'C8_gpc2clk_out',
         'CNT_cfg', 'CNT_first', 'CNT_second', *('CNT_' + n for n in WORD_NAMES[8:11]),
         *('POST_' + n for n in WORD_NAMES[:8]), 'POST_mc_intr_0', *('POST_' + n for n in WORD_NAMES[8:11]),
         'OFF_sel_vco', 'OFF_gpcpll_cfg', 'RAIL_US', 'PLL_US', 'PHASE']
PRE, WR, SET, C, CN, POST, OFF, RAIL_US, PLL_US, PHASE = 30, 35, 40, 52, 62, 68, 80, 82, 83, 84
assert len(NAMES) == 85 and NAMES[PHASE] == 'PHASE' and NAMES[SET] == 'SET_osc_ctrl' and NAMES[C] == 'C1_gpc2clk_out' and \
    NAMES[CN] == 'CNT_cfg' and NAMES[POST] == 'POST_mc_enable' and NAMES[OFF] == 'OFF_sel_vco' and NAMES[RAIL_US] == 'RAIL_US'
SCREEN, HEADER_LINES = (64, 96), 11    # rows and columns of the panel console; rows the firmware prints first (2026-12-23 photo)
BEGIN = 'begin schema=gpu-clock/1'
TITLE = 'Mocha R7 | GK20A clock probe | WRITES power state and GPU'
RING_LINES = ['ring: reading before', 'ring: W1 gpc2clk_out bypass divider = 0', 'ring: W2 priv ring off, 20 us, on',
              'ring: W3 ringmaster command = 4', 'ring: W4 sys decode config = 2']
GATE1_LINE, GATE2_LINE = 'ring: state differs, GPU not written', 'pll: state differs, PLL not written'
PLL_LINES = ['pll: reading before', 'pll: C1-C3 output 1:2, bypass', 'pll: C4-C5 off, coeff = 00015401 (M1 N84 PL1)',
             'pll: C6 enable, waiting for lock']
USE_LINES = ['pll: C7 GPU clock from the PLL', 'pll: C8 output 1:1', 'pll: counting the GPU clock']
UNUSED_LINE, AFTER_LINE, OFF_LINE = 'pll: not used, clock left on bypass', 'pll: reading after', 'pll: off'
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
             *(('w {} {} {} {} {}', list(range(i, i + 5))) for i in range(30, 85, 5))]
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
    """SoC registers, PMIC bytes and the GK20A words involved. Knobs in sc make one thing misbehave."""

    def __init__(self, sc):
        self.sc = sc
        for k, v in FIELD.items():
            setattr(self, k, sc.get(k, v))
        self.stat_reads = self.pmic_reads = self.boot0_reads = self.word_reads = self.clocks = 0
        self.bus, self.save0, self.save1 = sc.get('bus_pre', 0), 0, 0
        self.gpu = {MC_ENABLE: sc.get('mc_enable', EN_FOUND), GPC2CLK: sc.get('gpc2clk', CLK_FOUND),
                    SEL_VCO: sc.get('sel_vco', 0), CFG: sc.get('cfg', 0), COEFF: sc.get('coeff', COEFF_FOUND),
                    0x13700c: 0x14000000, 0x137018: 0x00040000, 0x13701c: 0x4100372a, RING_CMD: 0, DECODE: 0, CNTR: 0}
        self.since_enable = None           # cfg loads since the PLL was enabled
        self.locked = False
        self.count = self.count_reads = 0
        self.stores = []                   # GPU stores so far, in order
        self.log = []                      # ('w', address, value) | ('pw', reg, value) | ('boot0',) | ('t',) | ('osc',) | ('g'/'gw', ...)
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
        if address == OSC_CTRL:
            self.log.append(('osc',))
            return self.sc.get('osc', OSC_FOUND)
        if address in WORD_ADDR:
            return self.word(address - BOOT0)
        if address in (RST_SET, RST_CLR):
            self.problems.append('read of a set/clear register')
            return 0
        return {CLAMP: self.clamp, ENB_X: self.enb, RST_X: self.rst, PLLP_OUTC: self.pllp, MC_CTRL: self.ctrl}[address]

    def ring_on(self):
        return bool(self.gpu[MC_ENABLE] & 0x20)

    def clock(self):
        """timer_get_us(): distinct values that wrap during the run."""
        self.log.append(('t',))
        self.clocks += 1
        return (0xfffffa00 + 0x345 * self.clocks) & 0xffffffff

    def ring_done(self):
        return self.stores[:5] == RING

    def gpc_mhz(self):
        """GPU clock of the model: the PLL through its dividers, or a slow bypass."""
        if not self.gpu[SEL_VCO] & 1:
            return 6
        c = self.gpu[COEFF]
        vcodiv = {0: 1, 2: 2}[self.gpu[GPC2CLK] >> 8 & 0x3f]
        return REF_MHZ * (c >> 8 & 0xff) / ((c & 0xff) * PL_TO_DIV[c >> 16 & 0x3f]) / vcodiv / 2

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
        if off == MC_INTR:
            return 0x10000000 if self.bus else 0
        if off >= 0x120000 and not self.ring_on():
            self.problems.append('GK20A word %06x loaded while the priv ring is disabled' % off)
        if CFG <= off <= 0x13701c and not self.ring_done():
            self.problems.append('gpcpll word %06x loaded before the priv ring reset' % off)
        if (CFG <= off <= 0x13701c and (not self.ring_done() or self.sc.get('pll') == 'no')) or \
                (off in (CNTR, CNT) and self.sc.get('cnt') == 'no') or (off == START and self.sc.get('ring') == 'blocked'):
            self.bus |= 4
            self.save0, self.save1 = 0x80000001 | off, 0
            return 0xbadf3000
        if off == START:
            return self.sc.get('start_results', 1) if self.ring_done() else 0
        if off == CFG and self.since_enable is not None:
            self.since_enable += 1         # the first load is the read-back of the enable store
            late = self.sc.get('lock_after', 3)
            if late != 'never' and self.since_enable > late + 1:
                self.locked = True
            if self.since_enable > 1 and 'cfg_word' in self.sc:
                return self.sc['cfg_word']
            return self.gpu[CFG] | (LOCK if self.locked else 0)
        if off == CNT:
            self.count_reads += 1
            return self.count + (7 if self.sc.get('cnt') == 'moving' and self.count_reads > 1 else 0)
        return self.gpu[off]

    def poke(self, off, value):
        """A GK20A register store: only the sequences above, and only in a state that makes sense."""
        self.log.append(('gw', off, value))
        so_far = self.stores + [(off, value)]
        if not any(so_far == seq[:len(so_far)] for seq in SEQUENCES.values()):
            self.problems.append('GPU store not allowed here: %06x=%08x after %d' % (off, value, len(self.stores)))
        if not (self.active() and not self.ctrl & MC_GPU and self.boot0_reads == 1):
            self.problems.append('GPU store while not powered, released and identified')
        if off >= 0x120000 and not self.ring_on():
            self.problems.append('GPU store %06x while the priv ring is disabled' % off)
        if off == COEFF and self.gpu[CFG] & 1:
            self.problems.append('coefficients changed while the PLL is enabled')
        if off == SEL_VCO and value & 1 and not (self.gpu[CFG] & 1 and self.locked and self.gpu[COEFF] == COEFF_SET and
                                                 self.gpu[GPC2CLK] == CLK_HALF):
            self.problems.append('clock switched to a PLL that is not locked at the set coefficients behind the 1:2 divider')
        if off == CFG and not value & 1 and self.gpu[SEL_VCO] & 1:
            self.problems.append('PLL disabled while it drives the clock')
        if off == CNTR and not self.gpu[SEL_VCO] & 1:
            self.problems.append('GPU clock counted on bypass')
        self.stores.append((off, value))
        if off == MC_ENABLE and self.sc.get('ring_bit') == 'stuck' and not value & 0x20:
            return
        if off == DECODE and self.sc.get('ring_error'):
            self.bus |= 4
        if off == RING_CMD or off == self.sc.get('gpu_stuck'):
            return                         # the model's ring command completes at once and reads 0
        self.gpu[off] = value
        if off == CFG:
            self.since_enable, self.locked = (0 if value & 1 else None), False
        if off == CNTR and value == CNT_START:
            count = int(self.gpc_mhz() * REF_CYCLES / REF_MHZ)
            self.count = {'double': 2 * count, 'zero': 0}.get(self.sc.get('cnt'), count)

    def write(self, address, value):
        self.log.append(('w', address, value))
        stuck = self.sc.get('stuck')
        if address == MC_CTRL:
            if value & ~MC_GPU != self.ctrl & ~MC_GPU:
                self.problems.append('MC control: a bit other than the GPU client changed')
            if not (stuck == 'ctrl_clear' and not value & MC_GPU and self.boot0_reads == 0 and self.r28 & 3 or
                    stuck == 'ctrl_set' and value & MC_GPU):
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
            if value == 1 and len(self.stores) > 5 and (self.gpu[CFG] | self.gpu[SEL_VCO]) & 1:
                self.problems.append('rail clamped with the PLL on')
            if not (stuck == 'clamp_off' and value == 0):
                self.clamp = value
        elif address == PLLP_OUTC:
            if not (stuck == 'pllp' and value == PLLP_HALF):
                self.pllp = value
            if self.sc.get('enable_word_moves') and value == PLLP_FOUND:
                self.enb &= ~(1 << 17)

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
            self.r28 = {'status_off': 0x01, 'other_mode': 0x13}.get(rail, 0x11)
            if rail == 'voltage_moves':
                self.r2b = 0x38
        else:
            self.r28 = 0x00
        return 0


# ---------------------------------------------------------------------------
# An independent rendering of what the probe must do and print

def reference_clock(b, v, lines):
    """What mgp_clock() must do, written from README.md and not from the C code."""
    word = lambda off: b.read(BOOT0 + off)
    trio = [BUS_INTR, SAVE0, SAVE1]

    def load(dst, offsets):
        for i, off in enumerate(offsets):
            v[dst + i] = word(off)

    lines.append(RING_LINES[0])
    load(PRE, [MC_ENABLE, GPC2CLK, *trio])
    v[PHASE] = 1
    if (v[PRE], v[PRE + 1], v[PRE + 2]) != (EN_FOUND, CLK_FOUND, 0):
        lines.append(GATE1_LINE)
        return
    for k, (off, value) in enumerate(RING):
        if k != 2:
            lines.append(RING_LINES[1 + k - (k > 2)])
        b.poke(off, value)
        v[WR + k] = word(off)

    lines.append(PLL_LINES[0])
    v[SET] = b.read(OSC_CTRL)
    load(SET + 1, [START, *WORDS[1:8], *trio])
    v[PHASE] = 2
    if not (v[SET] >> 28 == 8 and v[SET] >> 26 & 3 == 0 and
            v[SET + 1:SET + 6] == [1, CLK_FAST, 0, 0, COEFF_FOUND] and v[SET + 9] == 0):
        lines.append(GATE2_LINE)
        return
    started = 0
    for k, (off, value) in enumerate(PLL_ON):
        if k in (0, 3, 5):
            lines.append(PLL_LINES[{0: 1, 3: 2, 5: 3}[k]])
        if k == 5:
            started = b.clock()
        b.poke(off, value)
        v[C + k] = word(off)
    missed = 0
    while missed < POLLS:
        last = word(CFG)
        if last >> 20 == 0 and last & LOCK and last & 1:
            break
        missed += 1
    v[C + 6], v[C + 7], v[PHASE] = missed, last, 3
    if missed < POLLS and v[C + 4] == COEFF_SET:
        for k, (off, value) in enumerate(SWITCH):
            lines.append(USE_LINES[k])
            b.poke(off, value)
            v[C + 8 + k] = word(off)
        lines.append(USE_LINES[2])
        for off, value in COUNT:
            b.poke(off, value)
        load(CN, [CNTR, CNT, CNT, *trio])
        v[PHASE] = 4
    else:
        lines.append(UNUSED_LINE)
    lines.append(AFTER_LINE)
    load(POST, [*WORDS[:8], MC_INTR, *trio])
    lines.append(OFF_LINE)
    for k, (off, value) in enumerate(PLL_OFF):
        b.poke(off, value)
        v[OFF + k] = word(off)
    v[PLL_US] = u32(b.clock() - started)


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
    lines.append(BEGIN)
    rail_at = 0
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
            nonlocal rail_at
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
            rail_at = b.clock()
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
            reference_clock(b, v, lines)

        forward()
        lines.append('restoring')
        b.write(MC_CTRL, b.read(MC_CTRL) | MC_GPU)
        held_exact()
        b.write(CLAMP, 1)
        b.write(RST_SET, GPU)
        b.pmic_write(0x28, 0)
        if v[10] >= 3:
            v[RAIL_US] = u32(b.clock() - rail_at)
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


FULL = [[('w', MC_CTRL, MC_GPU)], [('w', RST_SET, GPU)], [('w', PLLP_OUTC, PLLP_HALF)], [('t',), ('pw', 0x28, 1)],
        [('w', CLAMP, 0)], [('w', RST_CLR, GPU)], [('w', MC_CTRL, 0)], [('boot0',)]]
RESTORE_A = [('w', MC_CTRL, MC_GPU), ('w', CLAMP, 1), ('w', RST_SET, GPU), ('pw', 0x28, 0)]
RESTORE_B = [('w', PLLP_OUTC, PLLP_FOUND), ('w', RST_CLR, GPU), ('w', MC_CTRL, 0)]


def expected_log(stage, phase, missed):
    """Every access that changes or starts something, plus every GK20A load, in order."""
    g = lambda *offsets: [('g', off) for off in offsets]
    stored = lambda seq: [e for off, value in seq for e in (('gw', off, value), ('g', off))]
    trio = g(BUS_INTR, SAVE0, SAVE1)
    out = sum(FULL[:min(stage + 1, 8)], [])
    if phase >= 1:
        out += g(MC_ENABLE, GPC2CLK) + trio
    if phase >= 2:
        out += stored(RING) + [('osc',)] + g(START, *WORDS[1:8]) + trio
    if phase >= 3:
        out += stored(PLL_ON[:5]) + [('t',)] + stored(PLL_ON[5:]) + g(CFG) * min(missed + 1, POLLS)
        if phase == 4:
            out += stored(SWITCH) + [('gw', off, value) for off, value in COUNT] + g(CNTR, CNT, CNT) + trio
        out += g(*WORDS[:8], MC_INTR) + trio + stored(PLL_OFF) + [('t',)]
    return out + RESTORE_A + ([('t',)] if stage >= 3 else []) + RESTORE_B


# stage = steps completed; None = the start state differs and nothing may be written.
SCENARIOS = [
    dict(name='PLL locks, 252 MHz counted', stage=8, restored=1, phase=4),
    dict(name='all steps, BOOT_0 reads zero', stage=8, restored=1, phase=0, boot0=0),
    dict(name='all steps, BOOT_0 reads ones', stage=8, restored=1, phase=0, boot0=0xffffffff),
    dict(name='all steps, other status bits set', stage=8, restored=1, phase=0, stat_other=0x40, boot0=0x12b000a1),
    dict(name='status settles after flapping', stage=8, restored=1, phase=4, stat='flaky'),
    dict(name='ring: priv ring bit does not clear', stage=8, restored=1, phase=4, ring_bit='stuck'),
    dict(name='lock: at the first load', stage=8, restored=1, phase=4, lock_after=0),
    dict(name='lock: at the last allowed load', stage=8, restored=1, phase=4, lock_after=150),
    dict(name='lock: one load too late', stage=8, restored=1, phase=3, lock_after=151),
    dict(name='lock: never', stage=8, restored=1, phase=3, lock_after='never'),
    dict(name='lock: cfg answers an error word', stage=8, restored=1, phase=3, lock_after='never', cfg_word=0xbadf3000),
    dict(name='lock: cfg answers an odd error word', stage=8, restored=1, phase=3, lock_after='never', cfg_word=0xbadf5545),
    dict(name='lock: cfg answers ones', stage=8, restored=1, phase=3, lock_after='never', cfg_word=0xffffffff),
    dict(name='lock: reported without the enable bit', stage=8, restored=1, phase=3, lock_after='never', cfg_word=LOCK),
    dict(name='lock: coefficients did not take', stage=8, restored=1, phase=3, gpu_stuck=COEFF),
    dict(name='count: counter does not answer', stage=8, restored=1, phase=4, cnt='no'),
    dict(name='count: counter still moving', stage=8, restored=1, phase=4, cnt='moving'),
    dict(name='count: twice the expected', stage=8, restored=1, phase=4, cnt='double'),
    dict(name='count: stays at zero', stage=8, restored=1, phase=4, cnt='zero'),
    dict(name='gate 1: mc_enable differs', stage=8, restored=1, phase=1, mc_enable=0xc0010120),
    dict(name='gate 1: gpc2clk_out differs', stage=8, restored=1, phase=1, gpc2clk=0x81100000),
    dict(name='gate 1: error flag already set', stage=8, restored=1, phase=1, bus_pre=8),
    dict(name='gate 2: reference is 19.2 MHz', stage=8, restored=1, phase=2, osc=0x40000011),
    dict(name='gate 2: reference divided by 2', stage=8, restored=1, phase=2, osc=0x84000011),
    dict(name='gate 2: ring not connected', stage=8, restored=1, phase=2, start_results=0),
    dict(name='gate 2: ring result does not answer', stage=8, restored=1, phase=2, ring='blocked'),
    dict(name='gate 2: gpcpll does not answer', stage=8, restored=1, phase=2, pll='no'),
    dict(name='gate 2: PLL powered down (IDDQ)', stage=8, restored=1, phase=2, cfg=2),
    dict(name='gate 2: PLL already enabled', stage=8, restored=1, phase=2, cfg=1),
    dict(name='gate 2: coefficients differ', stage=8, restored=1, phase=2, coeff=0x00013201),
    dict(name='gate 2: clock not on bypass', stage=8, restored=1, phase=2, sel_vco=1),
    dict(name='gate 2: gpc2clk_out store did not take', stage=8, restored=1, phase=2, gpu_stuck=GPC2CLK),
    dict(name='gate 2: error flag after the ring reset', stage=8, restored=1, phase=2, ring_error=True),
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
    dict(name='step 1: hold request does not read back', stage=0, restored=1, stuck='ctrl_set'),
    dict(name='step 2: reset does not assert', stage=1, restored=1, stuck='reset_assert'),
    dict(name='step 3: clock word does not take', stage=2, restored=1, stuck='pllp'),
    dict(name='step 4: rail write fails', stage=3, restored=1, rail='write_fails'),
    dict(name='step 4: rail status stays off', stage=3, restored=1, rail='status_off'),
    dict(name='step 4: rail reads back another mode', stage=3, restored=1, rail='other_mode'),
    dict(name='step 4: control read-back fails', stage=3, restored=1, pmic_read_fails=4),
    dict(name='step 4: voltage code moved', stage=3, restored=0, rail='voltage_moves'),
    dict(name='step 5: clamp stays', stage=4, restored=1, stuck='clamp_off'),
    dict(name='step 6: reset stays asserted while the rail is on', stage=5, restored=1, stuck='reset_release'),
    dict(name='step 7: memory client stays held', stage=6, restored=1, stuck='ctrl_clear'),
    dict(name='end: a clock enable word differs', stage=8, restored=0, phase=4, enable_word_moves=True),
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

    def word(self, pc):
        return struct.unpack_from('<I', self.head, pc - self.base)[0]

    def function_at(self, pc):
        best = None
        for a, n in self.text:
            if a > pc:
                break
            best = n
        return best


def condition_true(word, cpsr):
    """Whether an A32 instruction with this condition field executes with these flags."""
    n, z, c, v = (cpsr >> 31 & 1, cpsr >> 30 & 1, cpsr >> 29 & 1, cpsr >> 28 & 1)
    return bool([z, not z, c, not c, n, not n, v, not v, c and not z, not c or z, n == v, n != v,
                 not z and n == v, z or n != v, True, True][word >> 28])


class Run:
    def __init__(self, linked, sc, seen=None):
        import unicorn as uc
        from unicorn import arm_const as arm
        self.uc, self.arm = uc, arm
        self.l, self.sc, self.b, self.seen = linked, sc, Board(sc), seen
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
        self.entry = linked.addr('mocha_gpu_clock_probe')
        self.stubs = {linked.addr(n): getattr(self, 'stub_' + n) for n in STUBS}
        m.hook_add(uc.UC_HOOK_CODE, self.code)
        m.hook_add(uc.UC_HOOK_MEM_WRITE, self.store, begin=STACK, end=STACK + 0xffff)
        m.reg_write(arm.UC_ARM_REG_SP, STACK + 0x8000)
        m.reg_write(arm.UC_ARM_REG_LR, SENTINEL)
        m.reg_write(arm.UC_ARM_REG_CPSR, 0x1d3)

    def go(self):
        try:
            self.m.emu_start(self.entry, SENTINEL, count=1000000)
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
        if not (fmt.count('%') <= 5 and fmt.count('%') == fmt.count('%08x')):
            return self.fault('unexpected format ' + fmt)
        more = struct.unpack('<2I', self.m.mem_read(self.m.reg_read(self.arm.UC_ARM_REG_SP), 8))
        args = iter([self.reg(i) for i in (1, 2, 3)] + list(more))        # AAPCS: r1..r3, then the stack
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
        if us not in (2, 10, 20, 100, 2000, 5000):
            return self.fault('unexpected delay %d' % us)
        self.us += us

    def stub_timer_get_us(self):
        self.ret(self.b.clock())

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
            if self.seen is not None and condition_true(self.l.word(pc), m.reg_read(self.arm.UC_ARM_REG_CPSR)):
                self.seen.add(pc)
            return
        self.fault(f'code outside the probe at 0x{pc:08x} ({self.l.function_at(pc)})')

    def mmio_read(self, m, off, size, page):
        address = page + off
        if size != 4 or address not in (*GET, OSC_CTRL, BOOT0, *WORD_ADDR):
            self.fault(f'unexpected read 0x{address:08x}/{size}')
            return 0
        if not self.inside(self.soc, m.reg_read(self.arm.UC_ARM_REG_PC)):
            self.fault('register read outside gpu-clock.c')
        if address == BOOT0:
            self.events.append(('boot0', self.us, self.flushed))
        elif address == OSC_CTRL:
            self.events.append(('osc', self.us, self.flushed, len(self.text)))
        elif address in WORD_ADDR:
            self.events.append(('word', self.us, address - BOOT0, self.flushed, len(self.text)))
        return self.b.read(address)

    def mmio_write(self, m, off, size, value, page):
        address = page + off
        if size == 4 and address in WORD_ADDR:
            if not self.inside(self.soc, m.reg_read(self.arm.UC_ARM_REG_PC)):
                self.fault('GPU store outside gpu-clock.c')
            self.events.append(('poke', self.us, address - BOOT0, value, self.flushed, len(self.text)))
            return self.b.poke(address - BOOT0, value)
        if size != 4 or address not in (MC_CTRL, RST_SET, RST_CLR, CLAMP, PLLP_OUTC):
            return self.fault(f'unexpected write 0x{address:08x}/{size}={value:#x}')
        if not self.inside(self.soc, m.reg_read(self.arm.UC_ARM_REG_PC)):
            self.fault('register write outside gpu-clock.c')
        self.events.append(('write', self.us, address, value, self.flushed))
        self.b.write(address, value)

    def store(self, m, access, address, size, value, _):
        if self.inside(self.soc, m.reg_read(self.arm.UC_ARM_REG_PC)):
            self.fault(f'gpu-clock.c stored to memory at 0x{address:08x}')


def check(run, sc):
    label = sc['name']
    need(not run.faults, f'{label}: {run.faults}')
    need(not run.b.problems, f'{label}: {run.b.problems}')
    values, lines, ref = reference(sc)
    need(not ref.problems, f'{label}: reference model problems {ref.problems}')
    text = ''.join(run.text).split('\n')
    need(text[-1] == '' and text[:-1] == lines, f'{label}: screen text differs:\n{text[:-1]}\n{lines}')
    need(len(lines) + HEADER_LINES < SCREEN[0] and max(map(len, lines)) <= SCREEN[1], f'{label}: does not fit on the screen')
    need(run.b.log == ref.log, f'{label}: access order differs from the reference')
    need(run.i2c == [('chip', BUS, CHIP, OFFSET_LEN)], f'{label}: chip lookup {run.i2c}')
    log, stage = run.b.log, sc['stage']
    if stage is None:
        need(not log and values[10] == 0 and values[PHASE] == 0, f'{label}: a start mismatch must write nothing')
        need(values[29] == int('pmic_read_fails' not in sc), f'{label}: restored flag {values[29]}')   # a failed read is not equal to a later good one
    else:
        phase = sc.get('phase', 0)
        need('phase' in sc or stage != 8, f'{label}: fixture lacks a phase')
        want = expected_log(stage, phase, values[C + 6])
        need(log == want, f'{label}: accesses {log}\nwanted {want}')
        need(values[PHASE] == phase and run.b.stores == SEQUENCES[phase], f'{label}: phase {values[PHASE]}, stores {run.b.stores}')
        words = [e for e in run.events if e[0] in ('word', 'osc')]
        pokes = [e for e in run.events if e[0] == 'poke']
        need(all(e[-2] for e in words + pokes), f'{label}: GK20A access before its line was flushed')
        need(len({e[-1] for e in words + pokes}) == {0: 0, 1: 1, 2: 6, 3: 11, 4: 14}[phase], f'{label}: text printed inside a section')
        order = [e for e in run.events if e[0] in ('word', 'poke', 'osc')]
        at = lambda e: next(i for i, x in enumerate(order) if x is e)
        if phase >= 2:
            need(pokes[2][1] - pokes[1][1] >= 20, f'{label}: priv ring re-enabled before 20 us')
            need(order[at(pokes[3])][1] - pokes[2][1] >= 20, f'{label}: ring command before 20 us after the enable')
        if phase >= 3:
            need(pokes[7][1] - pokes[6][1] >= 2, f'{label}: bypass selected before 2 us')
            polls = order[at(pokes[10]) + 2:at(pokes[10]) + 2 + min(values[C + 6] + 1, POLLS)]
            need(all(e[0] == 'word' and e[2] == CFG for e in polls) and
                 all(b[1] - a[1] >= 2 for a, b in zip(polls, polls[1:])), f'{label}: lock polled faster than every 2 us')
            need(values[C + 6] < POLLS or order[at(polls[-1]) + 1][1] - pokes[10][1] >= 300, f'{label}: gave up before 300 us')
        if phase == 4:
            need(pokes[12][1] - pokes[11][1] >= 2, f'{label}: divider restored before 2 us')
            reads = [e for e in words if e[0] == 'word' and e[2] == CNT]
            need(len(reads) == 2 and reads[0][1] - pokes[14][1] >= 2000 and reads[1][1] - reads[0][1] >= 100,
                 f'{label}: counter read early')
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
        r = [e for e in run.events if e[0] in ('write', 'pmic_write')][-len(RESTORE_A + RESTORE_B):]
        need(r[1][1] - r[0][1] >= 10 and r[2][1] - r[1][1] >= 10 and r[3][1] - r[2][1] >= 10 and r[4][1] - r[3][1] >= 5000,
             f'{label}: restore delays')
    return dict(fixture=label, stage=values[10], restored=values[29], soc_writes=sum(1 for e in log if e[0] == 'w'),
                pmic_writes=sum(1 for e in log if e[0] == 'pw'), boot0_loads=run.b.boot0_reads,
                gpu_word_loads=run.b.word_reads, gpu_stores=len(run.b.stores), phase=values[PHASE], result=judge(values)['result'],
                screen_lines=len(lines), sum='%08x' % checksum(values))


def replay_all(firmware_bin, nm_text, seen=None):
    """seen, if given, collects the address of every probe instruction that executed (condition true)."""
    linked = Linked(firmware_bin, nm_text)
    return [check(Run(linked, sc, seen).go(), sc) for sc in SCENARIOS]


# The fixed operations of gpu-clock.c by number, from README.md and ../gpu-power-on/README.md.
STORES = {
    'mocha_gpu_put': [None, None, (RST_SET, GPU), (RST_CLR, GPU), (CLAMP, 1), (CLAMP, 0),
                      (PLLP_OUTC, PLLP_HALF), (PLLP_OUTC, PLLP_FOUND)],         # 0 and 1 change one bit of MC_CTRL
    'mocha_gpu_poke': [(BOOT0 + off, value) for off, value in
                       [*RING, (GPC2CLK, CLK_HALF), (SEL_VCO, 0), (SEL_VCO, 1), (CFG, 0), (CFG, 1),
                        (COEFF, COEFF_SET), (CNTR, CNT_RESET), (CNTR, CNT_START)]]}
LOADS = {'mocha_gpu_get': [*GET, OSC_CTRL], 'mocha_gpu_word': [BOOT0 + off for off in WORDS]}


def designed(name, n, answer):
    """The accesses one call must make, and what it must return (None: nothing to return)."""
    if name == 'mocha_gpu_boot0':
        return [('r', BOOT0, 4)], answer(BOOT0)
    if name in LOADS:
        if n < len(LOADS[name]):
            return [('r', LOADS[name][n], 4)], answer(LOADS[name][n])
        return [], 0xdead0000 | n
    if name == 'mocha_gpu_put' and n < 2:
        old = answer(MC_CTRL)
        return [('r', MC_CTRL, 4), ('w', MC_CTRL, 4, old & ~MC_GPU if n else old | MC_GPU)], None
    if n < len(STORES[name]):
        return [('w', STORES[name][n][0], 4, STORES[name][n][1])], None
    return [], None


def sweep(firmware_bin, nm_text, seen=None):
    """gpu-clock.c alone: every routine with every small and some large arguments. The scenarios use only the
    designed numbers; this shows what each number does, and that no other number does anything."""
    import unicorn as uc
    from unicorn import arm_const as arm
    linked = Linked(firmware_bin, nm_text)
    m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
    m.mem_map(linked.base, (len(linked.head) + 0xfff) & ~0xfff, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
    m.mem_write(linked.base, linked.head)              # no stack is mapped: a push or a local store stops the run
    m.mem_map(SENTINEL, 0x1000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
    log, mask, spans = [], [0], linked.spans(SOC_FUNCTIONS, exact=True)
    answer = lambda address: address ^ mask[0]

    def load(_, off, size, page):
        log.append(('r', page + off, size))
        return answer(page + off)

    def code(_, pc, size, __):
        if not any(lo <= pc < hi for lo, hi in spans):
            log.append(('outside', pc))
            m.emu_stop()
        elif seen is not None and condition_true(linked.word(pc), m.reg_read(arm.UC_ARM_REG_CPSR)):
            seen.add(pc)
    for page in PAGES:
        m.mmio_map(page, 0x1000, load, page, lambda _, off, size, value, page: log.append(('w', page + off, size, value)), page)
    m.hook_add(uc.UC_HOOK_CODE, code, begin=linked.base, end=linked.base + len(linked.head) - 1)
    calls = 0
    for name in SOC_FUNCTIONS:
        entry = linked.addr(name)
        for mask[0] in (0x5a5a5a5a, 0xa5a5a5a5):       # every bit of a loaded word is seen as 0 and as 1
            for n in (*range(256), *(1 << k for k in range(8, 32)), 0xffffffff):
                log.clear()
                m.reg_write(arm.UC_ARM_REG_R0, n)
                m.reg_write(arm.UC_ARM_REG_SP, 0)
                m.reg_write(arm.UC_ARM_REG_LR, SENTINEL)
                m.reg_write(arm.UC_ARM_REG_CPSR, 0x1d3)
                try:
                    m.emu_start(entry, SENTINEL, count=1000)
                except uc.UcError as exc:
                    raise Failure(f'{name}({n:#x}): unicorn: {exc}')
                want, value = designed(name, n, answer)
                need(log == want and m.reg_read(arm.UC_ARM_REG_PC) == SENTINEL, f'{name}({n:#x}) does {log}, designed {want}')
                need(value is None or m.reg_read(arm.UC_ARM_REG_R0) == value, f'{name}({n:#x}) returns another value')
                calls += 1
    return calls


# ---------------------------------------------------------------------------
# Decoding a transcription

def parse(lines):
    """Lines from 'begin' to 'end sum=' -> the 85 values, or Failure."""
    lines = [' '.join(x.split()) for x in lines if x.strip()]
    need(lines and lines[0] == BEGIN, 'first line must be: ' + BEGIN)
    need(re.fullmatch(r'end sum=[0-9a-f]{8}', lines[-1]), 'last line must be: end sum=xxxxxxxx')
    v = [None] * len(NAMES)
    templates = START_LINES + END_LINES
    for line in lines[1:-1]:
        if line.startswith(('step ', 'ring: ', 'pll: ', 'restoring', 'reading ', 'start state differs')) or \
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


def error_word(x):
    """badxxxxx, the usual nvgpu PRI error pattern."""
    return x >> 20 == 0xbad


def judge(v):
    """The criteria table of README.md. frequency_confirmed is true for its first two rows only."""
    phase, out = v[PHASE], dict(frequency_confirmed=False, gpu_mhz=None)
    if phase == 0:
        out['result'] = 'the GK20A words were not reached'
    elif phase == 1:
        out['result'] = 'first gate refused: GPU not written'
    elif phase == 2:
        out['result'] = 'second gate refused: priv ring reset, PLL not touched'
    elif phase == 3:
        out['result'] = ('PLL did not lock; clock stayed on bypass' if v[C + 6] >= POLLS else
                         'PLL locked but the coefficients read back differently; clock stayed on bypass')
    else:
        first, second = v[CN + 1], v[CN + 2]
        flags = [v[CN + 3], v[POST + 9]]
        out['counted_mhz'] = None if error_word(first) or error_word(second) else (second & 0xfffff) * REF_MHZ / REF_CYCLES
        hit = [mhz for mhz in (252, 504) if abs((second & 0xfffff) * REF_MHZ / REF_CYCLES - mhz) <= mhz / 100]
        if error_word(first) or error_word(second):
            out['result'] = 'clock switched to the locked PLL; the counter did not answer, frequency not confirmed'
        elif first != second:
            out['result'] = 'clock switched to the locked PLL; the counter was still moving, frequency not confirmed'
        elif not hit:
            out['result'] = 'clock switched to the locked PLL; the count does not fit, frequency not confirmed'
        elif any(flags):
            out['result'] = 'clock switched and the count fits, but an error flag is set: not confirmed'
        else:
            out.update(result='GPU clock runs from the PLL and the count confirms it' +
                       ('' if hit == [252] else ' (the counter counts gpc2clk)'), frequency_confirmed=True, gpu_mhz=252)
    return out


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
        span = lambda lo, hi: {NAMES[i]: '%08x' % v[i] for i in range(lo, hi)}
        out['phase'] = v[PHASE]
        out['judgement'] = judge(v)
        if v[PHASE] >= 1:
            out['first_gate'] = dict(words=span(PRE, WR), mc_enable_as_found=v[PRE] == EN_FOUND,
                                     gpc2clk_out_as_found=v[PRE + 1] == CLK_FOUND, bus_intr_0_clear=v[PRE + 2] == 0)
        if v[PHASE] >= 2:
            out['ring_reset'] = span(WR, SET)
            out['second_gate'] = dict(words=span(SET, C), reference_12_mhz=v[SET] >> 28 == 8,
                                      reference_divider_1=v[SET] >> 26 & 3 == 0, ring_connected=v[SET + 1] == 1,
                                      gpc2clk_out_as_found=v[SET + 2] == CLK_FAST, on_bypass=v[SET + 3] == 0,
                                      cfg_as_found=v[SET + 4] == 0, coeff_as_found=v[SET + 5] == COEFF_FOUND,
                                      bus_intr_0_clear=v[SET + 9] == 0)
        if v[PHASE] >= 3:
            wanted = [value for _, value in PLL_ON]
            out['pll_stores'] = dict(readbacks=span(C, C + 6), all_took=v[C:C + 5] == wanted[:5] and v[C + 5] & 1 == 1)
            out['lock'] = dict(locked=v[C + 6] < POLLS, loads_without_lock=v[C + 6],
                               waited_us_at_least=2 * v[C + 6], last_cfg='%08x' % v[C + 7])
        if v[PHASE] == 4:
            out['switch'] = dict(readbacks=span(C + 8, C + 10), took=v[C + 8:C + 10] == [1, CLK_FAST])
            out['count'] = dict(words=span(CN, POST), stable=v[CN + 1] == v[CN + 2])
        if v[PHASE] >= 3:
            out['after'] = span(POST, OFF)
            out['off'] = dict(words=span(OFF, OFF + 2), on_bypass=v[OFF] & 1 == 0, disabled=v[OFF + 1] & 1 == 0)
            out['pll_enabled_us'] = v[PLL_US]
        out['error_words'] = [NAMES[i] for i in range(PRE, OFF + 2) if error_word(v[i])]
        out['rail_on_us'] = v[RAIL_US]
        out['note'] = ('Raw words. error_words lists words of the form badxxxxx; whether a word is plausible '
                       'otherwise is not judged here.')
    else:
        out['verdict'] = 'no BOOT_0: ' + out['stopped_at']
    if not v[29]:
        out['attention'] = 'the end state differs from the start state: compare the s and e lines'
    return out


def transcription_checks():
    cases, by = [], {}
    for sc in SCENARIOS:
        v, lines, _ = reference(sc)
        got = parse(lines[lines.index(BEGIN):-1])
        need(got == v, sc['name'] + ': round trip')
        d = by[sc['name']] = decode(got)
        need(d['steps_completed'] == (sc['stage'] or 0) and d['wrote_anything'] == (sc['stage'] is not None), sc['name'] + ': decode')
        need(sc['stage'] != 8 or d['phase'] == sc['phase'], sc['name'] + ': phase')
        cases.append(sc['name'])
    verdict = lambda name: by[name]['judgement']['result']
    confirmed = sorted(n for n, d in by.items() if d.get('judgement', {}).get('frequency_confirmed'))
    need(confirmed == sorted(['PLL locks, 252 MHz counted', 'status settles after flapping', 'ring: priv ring bit does not clear',
                              'lock: at the first load', 'lock: at the last allowed load', 'count: twice the expected',
                              'end: a clock enable word differs']),
         f'frequency confirmed for {confirmed}')
    need(by['PLL locks, 252 MHz counted']['judgement']['counted_mhz'] == 252 and
         by['count: twice the expected']['judgement']['counted_mhz'] == 504 and
         'did not answer' in verdict('count: counter does not answer') and 'still moving' in verdict('count: counter still moving') and
         'does not fit' in verdict('count: stays at zero') and 'did not lock' in verdict('lock: never') and
         'did not lock' in verdict('lock: cfg answers an odd error word') and
         'read back differently' in verdict('lock: coefficients did not take') and
         not by['lock: coefficients did not take']['pll_stores']['all_took'] and
         not by['gate 2: reference is 19.2 MHz']['second_gate']['reference_12_mhz'] and
         not by['gate 2: reference divided by 2']['second_gate']['reference_divider_1'] and
         not by['gate 2: ring not connected']['second_gate']['ring_connected'] and
         'pll_stores' not in by['gate 2: coefficients differ'] and 'ring_reset' not in by['gate 1: mc_enable differs'] and
         by['gate 2: gpcpll does not answer']['error_words'] == ['SET_' + n for n in WORD_NAMES[3:8]] and
         by['PLL locks, 252 MHz counted']['boot0']['selects_gk20a'] and not by['all steps, BOOT_0 reads zero']['boot0']['selects_gk20a'] and
         by['PLL locks, 252 MHz counted']['off']['disabled'], 'decode texts')
    # one count off in either direction still confirms; two percent off does not; a set flag does not
    v, lines, _ = reference(SCENARIOS[0])
    near = lambda count, flag=0: judge(v[:CN + 1] + [count, count, flag] + v[CN + 4:])['frequency_confirmed']
    need(near(2099) and near(2101) and not near(2058) and not near(2142) and near(4200) and not near(2100, 4), 'count limits')
    body = lines[lines.index(BEGIN):-1]
    rejected = 0
    for i, line in enumerate(body):
        if line.startswith(('step', 'ring', 'pll')):
            continue
        for m in re.finditer(r'(?<![0-9a-f])[0-9a-f]{8}(?![0-9a-f])', line):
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
