#!/usr/bin/python3 -B
"""Offline replay of the linked GK20A FIFO probe; nothing touches a device.

Derived from ../gpu-clock-init/replay.py. New here: after the clock setting come
the stock access timeout, the stock reset of PFIFO and CE2, the stock FIFO stores
and the stock FIFO shutdown. Those twenty stores are not written down in this file:
they come from stock-sequence.json, which stock_sequence.py makes by running the
stock code (build.py runs it again and compares). Three of them keep bits as found.

Stores to the GK20A are allowed only as whole sequences, one for each way the probe
can end (sequences()). The model objects on its own when the coefficients change
while the PLL is enabled, when the clock is switched to a PLL that is not locked,
when the divider goes back before sel_vco reads 1, when the PLL is disabled while it
drives the clock, when a FIFO register is touched before PFIFO is on, when a store
switches on a unit between the GPU and the memory, when the rail is clamped with the
PLL on, and when anything runs before the text that announces it is on the screen.

Board is this file's own model. It was not compared with hardware. Its values are
synthetic, NOT predictions. What the replay can show:
  - every access, in order, with every value written and every wait, equal to an
    independent description of README.md (reference()) and, for all accesses that
    change something and all GK20A loads, to a plain list (expected_log());
  - that nothing is written when the start state is not the one recorded on
    2026-12-13, and that each gate that refuses leaves what comes after it unwritten;
  - that every failure after the first write runs the whole restore order, and that
    the PLL is off and the FIFO shut down before it;
  - what is on the screen at every access, and that the final text and the checksum
    equal the independent rendering.
sweep() runs the routines of gpu-fifo.c alone with every argument up to 255 and some
large ones, for several contents of the registers: each number makes exactly the
designed accesses, all others none.

--decode FILE turns a transcription of the printed lines into the values and what
they mean by the criteria of README.md. --selftest runs the transcription checks.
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

# ---------------------------------------------------------------------------
# Registers

CLAMP, ENB_X, RST_X, RST_SET, RST_CLR, PLLP_OUTC = 0x7000e6d4, 0x60006280, 0x6000628c, 0x60006290, 0x60006294, 0x6000667c
MC_CTRL, MC_STAT, BOOT0, OSC_CTRL = 0x70019970, 0x70019974, 0x57000000, 0x60006050
GET = (CLAMP, ENB_X, RST_X, PLLP_OUTC, MC_CTRL, MC_STAT)
GPU, MC_GPU = 1 << 24, 1 << 2
PLLP_FOUND, PLLP_HALF = 0x00030000, 0x02030000

# GK20A words: the name used here, BAR0 offset, name and index in the stock headers (build.py compares the offsets).
REGS = [
    ('mc_enable', 0x000200, 'mc_enable', None), ('gpc2clk_out', 0x137250, 'trim_sys_gpc2clk_out', None),
    ('sel_vco', 0x137100, 'trim_sys_sel_vco', None), ('gpcpll_cfg', 0x137000, 'trim_sys_gpcpll_cfg', None),
    ('gpcpll_coeff', 0x137004, 'trim_sys_gpcpll_coeff', None), ('bus_intr_0', 0x001100, 'bus_intr_0', None),
    ('save_0', 0x009084, 'timer_pri_timeout_save_0', None), ('save_1', 0x009088, 'timer_pri_timeout_save_1', None),
    ('start_results', 0x120050, 'pri_ringmaster_start_results', None),
    ('ringmaster_command', 0x12004c, 'pri_ringmaster_command', None),
    ('sys_decode_config', 0x122204, 'pri_ringstation_sys_decode_config', None),
    ('clk_cntr_cfg', 0x134124, 'trim_gpc_clk_cntr_ncgpcclk_cfg', 0), ('clk_cntr_cnt', 0x134128, 'trim_gpc_clk_cntr_ncgpcclk_cnt', 0),
    ('mc_enable_pb', 0x000204, 'mc_enable_pb', None), ('timer_pri_timeout', 0x009080, 'timer_pri_timeout', None),
    ('mc_intr_en_0', 0x000140, 'mc_intr_en_0', None), ('mc_intr_en_1', 0x000144, 'mc_intr_en_1', None),
    ('mc_intr_0', 0x000100, 'mc_intr_0', None), ('fifo_intr_0', 0x002100, 'fifo_intr_0', None),
    ('fifo_intr_runlist', 0x002a00, 'fifo_intr_runlist', None), ('pbdma_intr_0', 0x040108, 'pbdma_intr_0', 0),
    ('pbdma_intr_1', 0x040148, 'pbdma_intr_1', 0), ('eng_runlist_0', 0x002284, 'fifo_eng_runlist', 0),
    ('pbdma_map_0', 0x002390, 'fifo_pbdma_map', 0), ('pbdma_status_0', 0x003080, 'fifo_pbdma_status', 0),
    ('engine_status_0', 0x002640, 'fifo_engine_status', 0), ('engine_status_1', 0x002648, 'fifo_engine_status', 1),
    ('fifo_intr_en_0', 0x002140, 'fifo_intr_en_0', None), ('fifo_intr_en_1', 0x002528, 'fifo_intr_en_1', None),
    ('pbdma_intr_stall', 0x04013c, 'pbdma_intr_stall', 0), ('pbdma_intr_en_0', 0x04010c, 'pbdma_intr_en_0', 0),
    ('pbdma_intr_en_1', 0x04014c, 'pbdma_intr_en_1', 0), ('fifo_fb_timeout', 0x002a04, 'fifo_fb_timeout', None),
    ('pbdma_timeout', 0x04012c, 'pbdma_timeout', 0), ('fifo_pb_timeout', 0x002a08, 'fifo_pb_timeout', None),
    ('fifo_eng_timeout', 0x002a0c, 'fifo_eng_timeout', None), ('fifo_bar1_base', 0x002254, 'fifo_bar1_base', None)]
OFF = {name: off for name, off, _, _ in REGS}
NAME = {off: name for name, off, _, _ in REGS}
W1C = [OFF[n] for n in ('fifo_intr_0', 'pbdma_intr_0', 'pbdma_intr_1', 'fifo_intr_runlist')]
MEMORY_PATH = 0x2010000c               # pfb, l2, xbar and hub in mc_enable: stock_sequence.py derives this word

EN_FOUND, EN_OFF, EN_FIFO = 0xc0010020, 0xc0010000, 0xc0210120
CLK_FOUND, CLK_FAST, CLK_HALF = 0x8110003c, 0x81100000, 0x81100200
COEFF_FOUND, COEFF_SET, LOCK, CNT_RESET, CNT_START = 0x00014201, 0x00015401, 0x00020000, 0x01000000, 0x00110064
OSC_FOUND, REF_MHZ, REF_CYCLES, LOCK_LOADS, VCO_LOADS = 0x80000011, 12, 100, 151, 25000
PL_TO_DIV = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 12, 16, 20, 24, 32]      # clk_gk20a.c

# The stock stores of this step, (label, offset, bits kept, bits set), and the waits after them.
STOCK = json.loads((HERE / 'stock-sequence.json').read_text())['accesses']
FIFO = [(a['label'], int(a['offset'], 16), int(a['keep'], 16), int(a['set'], 16)) for a in STOCK if a['kind'] == 'store']
FIFO_ON, FIFO_OFF = FIFO[:17], FIFO[17:]
LABELS = ['T1', *(f'F{i}' for i in range(1, 17)), 'S1', 'S2', 'S3']

const = lambda *pairs: [(OFF[name], 0, value) for name, value in pairs]
RING = const(('gpc2clk_out', CLK_FAST), ('mc_enable', EN_OFF), ('mc_enable', EN_FOUND), ('ringmaster_command', 4), ('sys_decode_config', 2))
PLL_ON = const(('gpc2clk_out', CLK_FAST), ('gpc2clk_out', CLK_HALF), ('sel_vco', 0), ('gpcpll_cfg', 0), ('gpcpll_coeff', COEFF_SET),
               ('gpcpll_cfg', 1))
SWITCH = const(('sel_vco', 1), ('gpc2clk_out', CLK_FAST))
COUNT = const(('clk_cntr_cfg', CNT_RESET), ('clk_cntr_cfg', CNT_START))
PLL_OFF = const(('sel_vco', 0), ('gpcpll_cfg', 0))


def sequences():
    """(phase, FIFO stores made): every sequence of GK20A stores that may ever happen, as (offset, keep, set)."""
    on, off = [x[1:] for x in FIFO_ON], [x[1:] for x in FIFO_OFF]
    counted = RING + PLL_ON + SWITCH + COUNT
    out = {(0, 0): [], (1, 0): [], (2, 0): RING, (3, 0): RING + PLL_ON + PLL_OFF, (4, 0): RING + PLL_ON + SWITCH[:1] + PLL_OFF,
           (5, 0): counted + PLL_OFF, (6, 3): counted + on[:3] + PLL_OFF, (8, 17): counted + on + off + PLL_OFF}
    out.update({(7, n): counted + on[:n] + off + PLL_OFF for n in range(3, 17)})
    return out


SEQUENCES = sequences()

# The load table of gpu-fifo.c, by the readings of README.md.
TRIO = ['bus_intr_0', 'save_0', 'save_1']
CLOCK_WORDS = ['gpc2clk_out', 'sel_vco', 'gpcpll_cfg', 'gpcpll_coeff', *TRIO]
GATE_WORDS = ['mc_enable', *CLOCK_WORDS, 'mc_enable_pb', 'timer_pri_timeout', 'mc_intr_en_0', 'mc_intr_en_1', 'mc_intr_0']
LOOK_WORDS = ['mc_enable', *TRIO, 'eng_runlist_0', 'pbdma_map_0']
AFTER_WORDS = ['mc_enable', 'pbdma_status_0', 'engine_status_0', 'engine_status_1']
FLAGS = ['mc_intr_0', *TRIO, 'fifo_intr_0', 'fifo_intr_runlist', 'pbdma_intr_0', 'pbdma_intr_1', 'eng_runlist_0']
TABLE = [OFF[n] for n in ('mc_enable', *CLOCK_WORDS, 'start_results', 'ringmaster_command', 'sys_decode_config', 'clk_cntr_cfg',
                          'clk_cntr_cnt', 'mc_enable_pb', 'timer_pri_timeout', 'mc_intr_en_0', 'mc_intr_en_1', *FLAGS, 'pbdma_map_0',
                          'pbdma_status_0', 'engine_status_0', 'engine_status_1')] + [off for _, off, _, _ in FIFO_ON[3:]]
STORED = {BOOT0 + off for seq in SEQUENCES.values() for off, _, _ in seq}
LOADED = {BOOT0 + off for off in TABLE}
PAGES = sorted({a & ~0xfff for a in (*GET, RST_SET, RST_CLR, BOOT0, *STORED, *LOADED)})

STACK, SENTINEL, DEVICE = 0x90000000, 0xa0000000, 0x9f001000
BUS, CHIP, OFFSET_LEN = 0, 0x58, 1
NOT_READ, UNSTABLE = 0xeeee0000, 0xeeee0001
ENODEV, EREMOTEIO = 19, 121
STUBS = ('puts', 'printf', 'video_sync_all', 'udelay', 'timer_get_us', 'i2c_get_chip_for_busnum', 'dm_i2c_reg_read',
         'dm_i2c_reg_write')
PROBE_FUNCTIONS = ('mocha_gpu_fifo_probe', 'mgp_fifo', 'mgp_say', 'mgp_stat_held', 'mgp_rail', 'mgp_read', 'mgp_vco', 'mgp_stores')
SOC_FUNCTIONS = ('mocha_gpu_get', 'mocha_gpu_put', 'mocha_gpu_boot0', 'mocha_gpu_word', 'mocha_gpu_poke')
# What may ever be written outside the GK20A.
SOC_WRITES = {(RST_SET, GPU), (RST_CLR, GPU), (CLAMP, 0), (CLAMP, 1), (PLLP_OUTC, PLLP_FOUND), (PLLP_OUTC, PLLP_HALF)}
PMIC_WRITES = {(0x28, 0x00), (0x28, 0x01)}

# ---------------------------------------------------------------------------
# The printed values

POWER = ['GPU_RG', 'ENB_X', 'RST_X', 'PLLP_OUTC', 'CTRL1', 'STAT1']
NAMES = [*('S_' + n for n in POWER), 'S_CHIP', 'S_R44', 'S_R28', 'S_R2B',
         'STAGE', 'T_STAT1', 'T_RST_X', 'T_PLLP_OUTC', 'T_R28', 'T_R2B', 'T_GPU_RG', 'T_RST_X2', 'T_CTRL1', 'BOOT0',
         *('E_' + n for n in POWER), 'E_R44', 'E_R28', 'E_R2B', 'RESTORED',
         *('PRE_' + n for n in ('mc_enable', 'gpc2clk_out', *TRIO)),
         'W1_gpc2clk_out', 'W2_mc_enable_off', 'W2_mc_enable_on', 'W3_ringmaster_command', 'W4_sys_decode_config',
         'SET_osc_ctrl', 'SET_start_results', *('SET_' + n for n in CLOCK_WORDS),
         'C1_gpc2clk_out', 'C2_gpc2clk_out', 'C3_sel_vco', 'C4_gpcpll_cfg', 'C5_gpcpll_coeff', 'C6_gpcpll_cfg',
         'LOADS_WITHOUT_LOCK', 'LAST_gpcpll_cfg', 'C7_LOADS_WITHOUT_1', 'C7_sel_vco', 'C8_gpc2clk_out',
         'CNT_cfg', 'CNT_first', 'CNT_second', *('GATE_' + n for n in GATE_WORDS),
         'T1_timer_pri_timeout', 'F1_mc_enable', 'F2_mc_enable', *('LOOK_' + n for n in LOOK_WORDS),
         *(f'{label}_{what}' for label, *_ in FIFO_ON[3:] for what in ('found', 'back')),
         *('AFTER_' + n for n in AFTER_WORDS), *('A_' + n for n in FLAGS), *('B_' + n for n in FLAGS),
         'S2_fifo_intr_en_0', 'S3_fifo_intr_en_1', 'OFF_LOADS_WITHOUT_0', 'OFF_sel_vco', 'OFF_gpcpll_cfg',
         'RAIL_US', 'PLL_US', 'STORES', 'PHASE']
AT = {n: i for i, n in enumerate(NAMES)}
assert len(NAMES) == len(AT) == 144 and [x[0] for x in FIFO] == LABELS and len(TABLE) == 44
SCREEN, HEADER_LINES = (64, 96), 11    # rows and columns of the panel console; rows the firmware prints first (2026-12-23 photo)
TITLE = 'Mocha R7 | GK20A FIFO probe | WRITES power state and GPU'
BEGIN = 'begin schema=gpu-fifo/1'
TAIL = 'Mocha R7 | not continuing | hold POWER to switch off'
START_LINES = ['s gpu_rg={S_GPU_RG} enb_x={S_ENB_X} rst_x={S_RST_X} pllp_outc={S_PLLP_OUTC} ctrl1={S_CTRL1}',
               's stat1={S_STAT1} chip={S_CHIP} r44={S_R44} r28={S_R28} r2b={S_R2B}']
END_LINES = ['e gpu_rg={E_GPU_RG} enb_x={E_ENB_X} rst_x={E_RST_X} pllp_outc={E_PLLP_OUTC} ctrl1={E_CTRL1}',
             'e stat1={E_STAT1} r44={E_R44} r28={E_R28} r2b={E_R2B}',
             't stat1={T_STAT1} rst_x={T_RST_X} pllp_outc={T_PLLP_OUTC} r28={T_R28} r2b={T_R2B}',
             't gpu_rg={T_GPU_RG} rst_x={T_RST_X2} ctrl1={T_CTRL1}',
             'boot0={BOOT0} stage={STAGE} restored={RESTORED}',
             *('w ' + ' '.join('{%s}' % n for n in NAMES[i:i + 6]) for i in range(30, 144, 6))]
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


def error_word(x):
    """badxxxxx, the usual nvgpu PRI error pattern."""
    return x >> 20 == 0xbad


def checksum(values):
    s = 0
    for v in values:
        s = ((s << 1 | s >> 31) & 0xffffffff) ^ v
    return s


# ---------------------------------------------------------------------------
# The model

FIELD = dict(clamp=1, enb=0x01020000, rst=0, pllp=PLLP_FOUND, ctrl=0, chip=0, r44=0x10, r28=0x00, r2b=0x42)
# GK20A words before the first load. The first eleven were read on the tablet; the FIFO words are invented.
WORDS = dict(mc_enable=EN_FOUND, gpc2clk_out=CLK_FOUND, sel_vco=0, gpcpll_cfg=0, gpcpll_coeff=COEFF_FOUND, ringmaster_command=0,
             sys_decode_config=0, clk_cntr_cfg=0, mc_enable_pb=1, timer_pri_timeout=0x80000100, mc_intr_en_0=0, mc_intr_en_1=0,
             fifo_intr_0=0, fifo_intr_runlist=0, pbdma_intr_0=0, pbdma_intr_1=0, eng_runlist_0=0, pbdma_map_0=1,
             pbdma_status_0=0x00001000, engine_status_0=0x00002000, engine_status_1=0x00003000, fifo_intr_en_0=0, fifo_intr_en_1=0,
             pbdma_intr_stall=0x00010100, pbdma_intr_en_0=0, pbdma_intr_en_1=0, fifo_fb_timeout=0x00010000, pbdma_timeout=0x00010000,
             fifo_pb_timeout=0x80010000, fifo_eng_timeout=0x80002710, fifo_bar1_base=0x00000000)


class Board:
    """SoC registers, PMIC bytes and the GK20A words involved. Knobs in sc make one thing misbehave:
    words      GK20A words before the first load            at_gate, at_look  words that change after the count, after F2
    bad        registers that answer an error word          ignore            registers that take no store
    mask       bits a register has after a store            extra             bits it shows on top after a store
    back       what a register answers after a store        sticky            flags that do not clear
    late       flags that come up 10 ms after the last FIFO store
    """

    def __init__(self, sc):
        self.sc = sc
        for k, v in FIELD.items():
            setattr(self, k, sc.get(k, v))
        self.stat_reads = self.pmic_reads = self.boot0_reads = self.word_loads = self.clocks = self.us = self.syncs = 0
        self.bus, self.save0, self.save1 = 0, 0, 0
        self.gpu = {OFF[n]: v for n, v in {**WORDS, **sc.get('words', {})}.items()}
        self.over = {}                     # words that changed on their own
        self.since_enable = None           # cfg loads since the PLL was enabled
        self.locked = False
        self.vco, self.vco_loads = self.gpu[OFF['sel_vco']], None        # what it reads; loads since the last store
        self.count = self.count_loads = self.fifo_us = 0
        self.stores, self.stored = [], set()
        self.open = list(SEQUENCES.values())
        self.shown, self.flushed = '', True
        self.log, self.at, self.when = [], [], []         # accesses; how much text was out before each; at what time
        self.problems = []

    # -- what both the linked code and the reference do ---------------------
    def text(self, s):
        self.shown += s
        self.flushed = False

    def sync(self):
        self.flushed = True
        self.syncs += 1

    def say(self, s):
        self.text(s)
        self.sync()

    def wait(self, us):
        self.note('d', us)
        self.us += us

    def note(self, *entry):
        if not self.flushed:
            self.problems.append(f'{entry} before its line was flushed')
        self.log.append(entry)
        self.at.append(len(self.shown))
        self.when.append(self.us)

    def clock(self):
        """timer_get_us(): distinct values that wrap during the run."""
        self.note('t')
        self.clocks += 1
        return (0xfffffa00 + 0x345 * self.clocks) & 0xffffffff

    # -- SoC and PMIC ------------------------------------------------------
    def active(self):
        return (self.r28 & 3) == 1 and bool(self.r28 & 0x30) and self.clamp == 0 and not self.rst & GPU

    def state(self):
        return dict(clamp=self.clamp, enb=self.enb, rst=self.rst, pllp=self.pllp, ctrl=self.ctrl, r44=self.r44,
                    r28=self.r28, r2b=self.r2b)

    def read(self, address):
        self.note('r', address)
        if address == MC_STAT:
            self.stat_reads += 1
            if self.sc.get('stat') == 'never' and self.ctrl & MC_GPU:
                return 0
            if self.sc.get('stat') == 'flaky' and self.stat_reads <= 9:
                return MC_GPU if self.stat_reads % 2 else 0
            return self.sc.get('stat_other', 0) | (MC_GPU if self.ctrl & MC_GPU or not self.active() else 0)
        if address == BOOT0:
            self.boot0_reads += 1
            if not (self.active() and not self.ctrl & MC_GPU and self.pllp == PLLP_HALF):
                self.problems.append('BOOT_0 loaded while the model is not powered, released and clocked')
            return self.sc.get('boot0', 0x0ea000a1)
        if address == OSC_CTRL:
            return self.sc.get('osc', OSC_FOUND)
        if address in (RST_SET, RST_CLR):
            self.problems.append('read of a set/clear register')
            return 0
        return {CLAMP: self.clamp, ENB_X: self.enb, RST_X: self.rst, PLLP_OUTC: self.pllp, MC_CTRL: self.ctrl}[address]

    def write(self, address, value):
        self.note('w', address, value)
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
            if value == 1 and self.pll_on():
                self.problems.append('rail clamped with the PLL on')
            if not (stuck == 'clamp_off' and value == 0):
                self.clamp = value
        elif address == PLLP_OUTC:
            if not (stuck == 'pllp' and value == PLLP_HALF):
                self.pllp = value
            if self.sc.get('enable_word_moves') and value == PLLP_FOUND:
                self.enb &= ~(1 << 17)

    def pmic_read(self, reg):
        self.note('pr', reg)
        self.pmic_reads += 1
        if self.sc.get('pmic_read_fails') == self.pmic_reads:
            return -EREMOTEIO
        if reg not in (0x44, 0x28, 0x2b):
            self.problems.append('PMIC read of register %02x' % reg)
            return 0
        return {0x44: self.r44, 0x28: self.r28, 0x2b: self.r2b}[reg]

    def pmic_write(self, reg, value):
        self.note('pw', reg, value)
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

    # -- GK20A -------------------------------------------------------------
    def ring_on(self):
        return bool(self.gpu[OFF['mc_enable']] & 0x20)

    def ring_done(self):
        return len(self.stores) >= 5

    def pll_on(self):
        """The probe itself switched the PLL on. One found on is refused by the second gate and left alone."""
        return len(self.stores) > len(RING) and bool(self.gpu[OFF['gpcpll_cfg']] & 1)

    def fifo_reset_done(self):
        return (OFF['mc_enable'], EN_FIFO) in self.stores

    def reach(self, what, off):
        """What must hold before any access to this GK20A word."""
        if not (self.active() and not self.ctrl & MC_GPU and self.boot0_reads == 1):
            self.problems.append(f'GK20A {what} of {off:06x} while not powered, released and identified')
        if off >= 0x120000 and not self.ring_on():
            self.problems.append(f'GK20A {what} of {off:06x} while the priv ring is disabled')
        if 0x2000 <= off < 0x4000 or 0x40000 <= off < 0x42000:
            if not self.fifo_reset_done():
                self.problems.append(f'GK20A {what} of {off:06x} before PFIFO was switched on')
            elif what == 'store' and not self.gpu[OFF['mc_enable']] & 0x100:
                self.problems.append(f'GK20A store to {off:06x} although PFIFO did not come on')

    def gpc_mhz(self):
        """GPU clock of the model: the PLL through its dividers, or a slow bypass."""
        if not self.vco & 1:
            return 6
        c = self.gpu[OFF['gpcpll_coeff']]
        vcodiv = {0: 1, 2: 2}[self.gpu[OFF['gpc2clk_out']] >> 8 & 0x3f]
        return REF_MHZ * (c >> 8 & 0xff) / ((c & 0xff) * PL_TO_DIV[c >> 16 & 0x3f]) / vcodiv / 2

    def fault(self, off, word):
        """An access that is not answered: an error word, the bus flag, and the address in save_0."""
        self.bus |= 4
        self.save0, self.save1 = 0x80000001 | off, 0
        return word

    def flag(self, off):
        """A flag register: what is set, what does not clear, and what comes up late."""
        late = self.fifo_reset_done() and self.us - self.fifo_us >= 10000
        return (self.gpu[off] if off in W1C else 0) | (self.sc.get('late', {}).get(NAME[off], 0) if late else 0)

    def load(self, off):
        """A GK20A register load. Synthetic values."""
        self.word_loads += 1
        self.note('g', off)
        self.reach('load', off)
        name = NAME[off]
        if off == OFF['clk_cntr_cnt']:
            self.count_loads += 1
        value = self.answer(off, name)
        if off == OFF['clk_cntr_cnt'] and self.count_loads == 2:
            self.over.update({OFF[n]: v for n, v in self.sc.get('at_gate', {}).items()})
        return value

    def answer(self, off, name):
        if name in self.sc.get('bad', {}):
            return self.fault(off, self.sc['bad'][name])
        if off in self.over:
            return self.over[off]
        if name == 'bus_intr_0':
            return self.sc.get('bus_pre', 0) | self.bus | self.flag(off)
        if name in ('save_0', 'save_1'):
            return self.save0 if name == 'save_0' else self.save1
        if name == 'mc_intr_0':
            fifo = self.fifo_reset_done() and any(map(self.flag, W1C))
            return (0x10000000 if self.bus else 0) | (0x100 if fifo else 0) | self.flag(off)
        if off in W1C or name == 'eng_runlist_0' and self.flag(off):
            return self.flag(off)
        pll = OFF['gpcpll_cfg'] <= off <= OFF['gpcpll_coeff']
        if pll and not self.ring_done():
            self.problems.append(f'gpcpll word {off:06x} loaded before the priv ring reset')
        if pll and (not self.ring_done() or self.sc.get('pll') == 'no') or name == 'start_results' and self.sc.get('ring') == 'blocked':
            return self.fault(off, 0xbadf3000)
        if name == 'start_results':
            return self.sc.get('start_results', 1) if self.ring_done() else 0
        if name == 'gpcpll_cfg' and self.since_enable is not None:
            self.since_enable += 1         # the first load is the read-back of the enable store
            late = self.sc.get('lock_after', 3)
            if late != 'never' and self.since_enable > late + 1:
                self.locked = True
            if self.since_enable > 1 and 'cfg_word' in self.sc:
                return self.sc['cfg_word']
            return self.gpu[off] | (LOCK if self.locked else 0)
        if name == 'sel_vco':
            if self.vco_loads is not None:
                self.vco_loads += 1
                late = self.sc.get('vco_on', 2) if self.gpu[off] else self.sc.get('vco_off', 0)
                if late != 'never' and self.vco_loads > late:
                    self.vco = self.gpu[off]
                if self.gpu[off] and 'vco_word' in self.sc:
                    return self.sc['vco_word']
            return self.vco
        if name == 'clk_cntr_cnt':
            return self.count + (7 if self.sc.get('cnt') == 'moving' and self.count_loads > 1 else 0)
        if (off, 'stored') in self.stored:
            if name in self.sc.get('back', {}):
                return self.fault(off, self.sc['back'][name])
            return self.gpu[off] & self.sc.get('mask', {}).get(name, 0xffffffff) | self.sc.get('extra', {}).get(name, 0)
        return self.gpu[off]

    def poke(self, off, value):
        """A GK20A register store: only the sequences above, and only in a state that makes sense."""
        self.note('gw', off, value)
        name, n = NAME[off], len(self.stores)
        before = self.gpu.get(off, 0)
        self.open = [s for s in self.open if len(s) > n and s[n][0] == off and value == before & s[n][1] | s[n][2]]
        if not self.open:
            self.problems.append('GPU store not allowed here: %06x=%08x after %d' % (off, value, n))
        self.reach('store', off)
        fifo = off in (OFF['timer_pri_timeout'], OFF['mc_enable_pb']) or off in W1C or 0x2000 <= off < 0x4000 or 0x40000 <= off < 0x42000
        if name == 'mc_enable' and value & MEMORY_PATH:
            self.problems.append('a unit between the GPU and the memory was switched on')
        if (fifo or name == 'mc_enable' and n > 5) and not (self.vco == 1 and self.pll_on() and self.locked):
            self.problems.append(f'FIFO store {off:06x} while the GPU clock is not the locked PLL')
        if name == 'gpcpll_coeff' and self.gpu[OFF['gpcpll_cfg']] & 1:
            self.problems.append('coefficients changed while the PLL is enabled')
        if name == 'sel_vco' and value & 1 and not (self.pll_on() and self.locked and self.gpu[OFF['gpcpll_coeff']] == COEFF_SET and
                                                    self.gpu[OFF['gpc2clk_out']] == CLK_HALF):
            self.problems.append('clock switched to a PLL that is not locked at the set coefficients behind the 1:2 divider')
        if name == 'gpc2clk_out' and self.gpu[OFF['sel_vco']] == 1 and self.vco != 1:
            self.problems.append('divider restored before sel_vco read 1')
        if name == 'gpcpll_cfg' and not value & 1 and self.vco == 1 and self.vco_loads < VCO_LOADS:
            self.problems.append('PLL disabled while it drives the clock')
        if name == 'clk_cntr_cfg' and self.vco != 1:
            self.problems.append('GPU clock counted on bypass')
        self.stores.append((off, value))
        self.stored.add((off, 'stored'))
        self.over.pop(off, None)
        if fifo or name == 'mc_enable':
            self.fifo_us = self.us
        if name == 'mc_enable' and self.sc.get('ring_bit') == 'stuck' and not value & 0x20:
            return
        if name == 'sys_decode_config' and self.sc.get('ring_error'):
            self.bus |= 4
        if name == 'ringmaster_command' or name in self.sc.get('ignore', ()) or name in self.sc.get('ignore_zero', ()) and value == 0:
            return                         # the model's ring command completes at once and reads 0
        self.gpu[off] = before & ~value | self.sc.get('sticky', {}).get(name, 0) if off in W1C else value
        if name == 'mc_enable' and value == EN_FIFO:
            self.over.update({OFF[k]: v for k, v in self.sc.get('at_look', {}).items()})
        if name == 'gpcpll_cfg':
            self.since_enable, self.locked = (0 if value & 1 else None), False
        if name == 'sel_vco':
            self.vco_loads = 0
        if name == 'clk_cntr_cfg' and value == CNT_START:
            count = self.sc.get('count', int(self.gpc_mhz() * REF_CYCLES / REF_MHZ))
            self.count = 2 * count if self.sc.get('cnt') == 'double' else count


# ---------------------------------------------------------------------------
# An independent description of what the probe must do and print, from README.md and not from the C code

def reference_fifo(b, v):
    def load(prefix, names):
        for n in names:
            v[prefix + n] = b.load(OFF[n])

    def store(name, value, back=None, wait=0):
        b.poke(OFF[name], value)
        if back:
            v[back] = b.load(OFF[name])
        if wait:
            b.wait(wait)

    def poll(want, loads, last):
        v[loads] = VCO_LOADS
        for n in range(VCO_LOADS):
            v[last] = b.load(OFF['sel_vco'])
            if v[last] == want:
                v[loads] = n
                return True
            b.wait(2)
        return False

    b.say('\nring: before')
    load('PRE_', ['mc_enable', 'gpc2clk_out', *TRIO])
    v['PHASE'] = 1
    if [v['PRE_' + n] for n in ('mc_enable', 'gpc2clk_out', 'bus_intr_0')] != [EN_FOUND, CLK_FOUND, 0]:
        b.text('\nring: state differs, GPU not written')
        return
    b.say(' W1')
    store('gpc2clk_out', CLK_FAST, 'W1_gpc2clk_out')
    b.say(' W2')
    store('mc_enable', EN_OFF, 'W2_mc_enable_off', 20)
    store('mc_enable', EN_FOUND, 'W2_mc_enable_on', 20)
    b.say(' W3')
    store('ringmaster_command', 4, 'W3_ringmaster_command')
    b.say(' W4')
    store('sys_decode_config', 2, 'W4_sys_decode_config')

    b.say('\npll: before')
    v['SET_osc_ctrl'] = b.read(OSC_CTRL)
    load('SET_', ['start_results', *CLOCK_WORDS])
    v['PHASE'] = 2
    wanted = dict(start_results=1, gpc2clk_out=CLK_FAST, sel_vco=0, gpcpll_cfg=0, gpcpll_coeff=COEFF_FOUND, bus_intr_0=0)
    if v['SET_osc_ctrl'] >> 28 != 8 or v['SET_osc_ctrl'] >> 26 & 3 or any(v['SET_' + n] != w for n, w in wanted.items()):
        b.text('\npll: state differs, PLL not written')
        return
    b.say(' C1-C3')
    store('gpc2clk_out', CLK_FAST, 'C1_gpc2clk_out')
    store('gpc2clk_out', CLK_HALF, 'C2_gpc2clk_out', 2)
    store('sel_vco', 0, 'C3_sel_vco')
    b.say(' C4 C5')
    store('gpcpll_cfg', 0, 'C4_gpcpll_cfg')
    store('gpcpll_coeff', COEFF_SET, 'C5_gpcpll_coeff')
    b.say(' C6')
    started = b.clock()
    store('gpcpll_cfg', 1, 'C6_gpcpll_cfg')
    v['LOADS_WITHOUT_LOCK'] = LOCK_LOADS
    for n in range(LOCK_LOADS):
        cfg = v['LAST_gpcpll_cfg'] = b.load(OFF['gpcpll_cfg'])
        if cfg >> 20 == 0 and cfg & LOCK and cfg & 1:
            v['LOADS_WITHOUT_LOCK'] = n
            break
        b.wait(2)
    v['PHASE'] = 3

    def use_it():
        """From C7 to the end of the FIFO part; every return goes on with switching the PLL off."""
        if v['LOADS_WITHOUT_LOCK'] == LOCK_LOADS or v['C5_gpcpll_coeff'] != COEFF_SET:
            b.text('\npll: not used, clock left on bypass')
            return
        b.say(' C7')
        store('sel_vco', 1)
        v['PHASE'] = 4
        if not poll(1, 'C7_LOADS_WITHOUT_1', 'C7_sel_vco'):
            b.text('\npll: sel_vco does not read 1, FIFO not written')
            return
        b.say(' C8')
        b.wait(2)
        store('gpc2clk_out', CLK_FAST, 'C8_gpc2clk_out')
        b.say(' count')
        store('clk_cntr_cfg', CNT_RESET)
        store('clk_cntr_cfg', CNT_START, 'CNT_cfg', 2000)
        v['CNT_first'] = b.load(OFF['clk_cntr_cnt'])
        b.wait(100)
        v['CNT_second'] = b.load(OFF['clk_cntr_cnt'])

        b.say('\nfifo: before')
        load('GATE_', GATE_WORDS)
        v['PHASE'] = 5
        wanted = dict(mc_enable=EN_FOUND, gpc2clk_out=CLK_FAST, sel_vco=1, gpcpll_cfg=LOCK | 1, bus_intr_0=0, mc_intr_en_0=0,
                      mc_intr_en_1=0, mc_intr_0=0)
        if v['CNT_first'] != v['CNT_second'] or abs(v['CNT_second'] - 2100) > 21 or any(v['GATE_' + n] != w for n, w in wanted.items()):
            b.text('\nfifo: state differs, FIFO not written')
            return

        def stock(k):
            """One stock store with what README.md puts around it; False when the register reads as an error."""
            label, off, keep, bits = FIFO_ON[k]
            v[label + '_found'] = b.load(off)
            if error_word(v[label + '_found']):
                return False
            b.poke(off, (b.load(off) if keep else 0) & keep | bits)      # keeping bits takes a load of its own
            v[label + '_back'] = b.load(off)
            v['STORES'] = k + 1
            return True

        b.say('\nfifo: T1 access timeout 800186a0')
        b.poke(FIFO_ON[0][1], FIFO_ON[0][3])
        v['T1_timer_pri_timeout'] = b.load(FIFO_ON[0][1])
        b.say('\nfifo: F1 F2 PFIFO and CE2 off, 20 us, on')
        for label, off, keep, bits in FIFO_ON[1:3]:
            b.poke(off, bits)
            v[label + '_mc_enable'] = b.load(off)
            b.wait(20)
        v['STORES'] = 3
        b.say('\nfifo: first look')
        load('LOOK_', LOOK_WORDS)
        v['PHASE'] = 6
        served = v['LOOK_pbdma_map_0']
        if (v['LOOK_mc_enable'], v['LOOK_eng_runlist_0'], v['LOOK_bus_intr_0']) != (EN_FIFO, 0, 0) or \
                error_word(served) or served == 0xffffffff or served % 2 == 0:
            b.text('\nfifo: not as expected, F3-F16 not written')
            return
        v['PHASE'] = 7
        titles = {3: 'F3-F6 PBDMA on, PFIFO interrupts', 7: 'F7-F11 PBDMA interrupts', 12: 'F12-F16 runlist event, timeouts'}
        for k in range(3, 17):
            if k in titles:
                b.say('\nfifo: ' + titles[k])
            if not stock(k):
                b.text('\nfifo: error word, stores stopped')
                break
        else:
            v['PHASE'] = 8
        b.say('\nfifo: after, and again after 10 ms')
        load('AFTER_', AFTER_WORDS)
        load('A_', FLAGS)
        b.wait(10000)
        load('B_', FLAGS)
        b.say('\nfifo: S1-S3 PFIFO shut down')
        b.poke(FIFO_OFF[0][1], 0)
        for (_, off, _, _), slot in zip(FIFO_OFF[1:], ('S2_fifo_intr_en_0', 'S3_fifo_intr_en_1')):
            b.poke(off, 0)
            v[slot] = b.load(off)

    use_it()
    b.say('\npll: off')
    store('sel_vco', 0)
    poll(0, 'OFF_LOADS_WITHOUT_0', 'OFF_sel_vco')
    store('gpcpll_cfg', 0, 'OFF_gpcpll_cfg')
    v['PLL_US'] = u32(b.clock() - started)


def reference(sc):
    b, v = Board(sc), dict.fromkeys(NAMES, NOT_READ)
    v.update(STAGE=0, RESTORED=0, STORES=0, PHASE=0)
    hexed = lambda fmt: fmt.format(**{n: '%08x' % x for n, x in v.items()})
    b.say('\n' + TITLE + '\nreading start state\n')

    def readings(prefix):
        for n, a in zip(POWER, GET):
            v[prefix + n] = b.read(a)
        if b.chip == 0:
            for r in (0x44, 0x28, 0x2b):
                v[f'{prefix}R{r:02X}'] = u32(b.pmic_read(r))

    readings('S_')
    v['S_CHIP'] = u32(b.chip)
    b.text(BEGIN + '\n' + '\n'.join(map(hexed, START_LINES)))
    start_ok = (v['S_GPU_RG'] == 1 and v['S_ENB_X'] & GPU and not v['S_RST_X'] & GPU and v['S_PLLP_OUTC'] == PLLP_FOUND and
                not v['S_CTRL1'] & MC_GPU and v['S_CHIP'] == 0 and v['S_R44'] <= 0xff and not v['S_R44'] & 0x20 and
                v['S_R28'] == 0 and v['S_R2B'] == 0x42)
    rail_at = 0

    def held():
        for _ in range(100):
            b.wait(10)
            first = b.read(MC_STAT)
            if all(b.read(MC_STAT) == first for _ in range(5)) and first & MC_GPU:       # stops comparing at the first difference
                return first
        return UNSTABLE

    def forward():
        nonlocal rail_at
        b.say('\npower: 1 hold')
        b.write(MC_CTRL, b.read(MC_CTRL) | MC_GPU)
        v['T_STAT1'] = held()
        if v['T_STAT1'] == UNSTABLE or not b.read(MC_CTRL) & MC_GPU:
            return
        v['STAGE'] = 1
        b.say(' 2 reset')
        b.write(RST_SET, GPU)
        v['T_RST_X'] = b.read(RST_X)
        if not v['T_RST_X'] & GPU:
            return
        v['STAGE'] = 2
        b.say(' 3 pwrclk')
        b.write(PLLP_OUTC, PLLP_HALF)
        v['T_PLLP_OUTC'] = b.read(PLLP_OUTC)
        if v['T_PLLP_OUTC'] != PLLP_HALF:
            return
        v['STAGE'] = 3
        b.say(' 4 rail')
        rail_at = b.clock()
        r = b.pmic_write(0x28, 1)
        b.wait(5000)
        v['T_R28'], v['T_R2B'] = u32(b.pmic_read(0x28)), u32(b.pmic_read(0x2b))
        if r or v['T_R28'] > 0xff or v['T_R28'] & 3 != 1 or not v['T_R28'] & 0x30 or v['T_R2B'] != 0x42:
            return
        v['STAGE'] = 4
        b.say(' 5 clamp')
        b.wait(10)
        b.write(CLAMP, 0)
        v['T_GPU_RG'] = b.read(CLAMP)
        if v['T_GPU_RG']:
            return
        v['STAGE'] = 5
        b.say(' 6 release')
        b.wait(10)
        b.write(RST_CLR, GPU)
        v['T_RST_X2'] = b.read(RST_X)
        if v['T_RST_X2'] & GPU:
            return
        v['STAGE'] = 6
        b.say(' 7 let go')
        b.wait(10)
        b.write(MC_CTRL, b.read(MC_CTRL) & ~MC_GPU)
        v['T_CTRL1'] = b.read(MC_CTRL)
        if v['T_CTRL1'] & MC_GPU:
            return
        v['STAGE'] = 7
        b.say(' 8 BOOT_0')
        b.wait(10)
        v['BOOT0'] = b.read(BOOT0)
        v['STAGE'] = 8
        if v['BOOT0'] >> 20 & 0x1ff == 0x0ea:
            reference_fifo(b, v)

    if not start_ok:
        b.text('\nstart state differs: nothing written')
    else:
        forward()
        b.say('\nrestoring')
        b.write(MC_CTRL, b.read(MC_CTRL) | MC_GPU)
        held()
        b.wait(10)
        b.write(CLAMP, 1)
        b.wait(10)
        b.write(RST_SET, GPU)
        b.wait(10)
        b.pmic_write(0x28, 0)
        if v['STAGE'] >= 3:
            v['RAIL_US'] = u32(b.clock() - rail_at)
        b.wait(5000)
        b.write(PLLP_OUTC, PLLP_FOUND)
        b.write(RST_CLR, GPU)
        b.write(MC_CTRL, b.read(MC_CTRL) & ~MC_GPU)
    b.say('\nreading end state\n')
    readings('E_')
    v['RESTORED'] = int(all(v['E_' + n] == v['S_' + n] for n in (*POWER, 'R44', 'R28', 'R2B')))
    values = [v[n] for n in NAMES]
    b.say('\n'.join([*map(hexed, END_LINES), 'end sum=%08x' % checksum(values), TAIL]) + '\n')
    return v, b


FULL = [[('w', MC_CTRL, MC_GPU)], [('w', RST_SET, GPU)], [('w', PLLP_OUTC, PLLP_HALF)], [('t',), ('pw', 0x28, 1)],
        [('w', CLAMP, 0)], [('w', RST_CLR, GPU)], [('w', MC_CTRL, 0)], [('r', BOOT0)]]
RESTORE_A = [('w', MC_CTRL, MC_GPU), ('w', CLAMP, 1), ('w', RST_SET, GPU), ('pw', 0x28, 0)]
RESTORE_B = [('w', PLLP_OUTC, PLLP_FOUND), ('w', RST_CLR, GPU), ('w', MC_CTRL, 0)]


def changes(log):
    """Accesses that change or start something, and every GK20A and OSC_CTRL load."""
    return [e for e in log if e[0] in ('w', 'pw', 't', 'g', 'gw') or e[0] == 'r' and e[1] in (BOOT0, OSC_CTRL)]


def expected_log(v):
    """What changes() must give, as a plain list; how far the probe went and how often it polled come from v."""
    g = lambda *names: [('g', OFF[n]) for n in names]
    only = lambda seq: [('gw', off, value) for off, _, value in seq]
    both = lambda seq: [e for off, _, value in seq for e in (('gw', off, value), ('g', off))]
    stage, phase = v['STAGE'], v['PHASE']
    out = sum(FULL[:min(stage + 1, 8)], [])
    if phase >= 1:
        out += g('mc_enable', 'gpc2clk_out', *TRIO)
    if phase >= 2:
        out += both(RING) + [('r', OSC_CTRL)] + g('start_results', *CLOCK_WORDS)
    if phase >= 3:
        out += both(PLL_ON[:5]) + [('t',)] + both(PLL_ON[5:]) + g('gpcpll_cfg') * min(v['LOADS_WITHOUT_LOCK'] + 1, LOCK_LOADS)
    if phase >= 4:
        out += only(SWITCH[:1]) + g('sel_vco') * min(v['C7_LOADS_WITHOUT_1'] + 1, VCO_LOADS)
    if phase >= 5:
        out += both(SWITCH[1:]) + only(COUNT) + g('clk_cntr_cfg', 'clk_cntr_cnt', 'clk_cntr_cnt', *GATE_WORDS)
    if phase >= 6:
        out += both([x[1:] for x in FIFO_ON[:3]]) + g(*LOOK_WORDS)
    if phase >= 7:
        for label, off, keep, bits in FIFO_ON[3:]:
            out += [('g', off)]
            if LABELS[v['STORES']] == label:
                break
            out += ([('g', off)] if keep else []) + [('gw', off, v[label + '_found'] & keep | bits), ('g', off)]
        out += g(*AFTER_WORDS, *FLAGS, *FLAGS) + only([FIFO_OFF[0][1:]]) + both([x[1:] for x in FIFO_OFF[1:]])
    if phase >= 3:
        out += only(PLL_OFF[:1]) + g('sel_vco') * min(v['OFF_LOADS_WITHOUT_0'] + 1, VCO_LOADS) + both(PLL_OFF[1:]) + [('t',)]
    return out + RESTORE_A + ([('t',)] if stage >= 3 else []) + RESTORE_B


# ---------------------------------------------------------------------------
# Scenarios

def done(name, verdict='pass', restored=1, **knobs):
    """The probe makes every store. verdict is what README.md must call the result."""
    return dict(name=name, stage=8, restored=restored, phase=8, stores=17, verdict=verdict, **knobs)


def upto(phase, name, verdict='earlier', stores=0, **knobs):
    return dict(name=name, stage=8, restored=1, phase=phase, stores=stores, verdict=verdict, **knobs)


def start(name, **knobs):
    """The start state differs and nothing may be written."""
    return dict(name=name, stage=None, verdict='earlier', **knobs)


def power(step, name, restored=1, **knobs):
    return dict(name=name, stage=step, restored=restored, phase=0, stores=0, verdict='earlier', **knobs)


FOUR = ('pbdma_intr_stall', 'fifo_fb_timeout', 'pbdma_timeout', 'fifo_pb_timeout')          # nobody has read them on the tablet
SCENARIOS = [
    done('all stores, all clear'),
    # ---- the FIFO stores
    *(done(f'found: the four unknown words read {p:08x}', words=dict.fromkeys(FOUR, p)) for p in (0, 0xffffffff, 0x5a5a5a5a, 0xa5a5a5a5)),
    done('found: flags set before, all clear', words=dict(fifo_intr_0=0x100, fifo_intr_runlist=1, pbdma_intr_0=0x40, pbdma_intr_1=2)),
    done('found: PBDMA unit off, other access timeout', words=dict(mc_enable_pb=0, timer_pri_timeout=0x80000000)),
    done('found: PBDMA 0 serves two runlists', words=dict(pbdma_map_0=3)),
    *(upto(7, f'stop: {label} register reads as an error', 'word', 3 + i, bad={NAME[off]: 0xbadf3000})
      for i, (label, off, _, _) in enumerate(FIFO_ON[3:]) if off != OFF['mc_enable_pb']),
    upto(7, 'stop: F3 register reads as an error', 'word', 3, at_look=dict(mc_enable_pb=0xbadf1002)),
    upto(7, 'stop: F13 register reads as another error', 'word', 13, bad=dict(fifo_fb_timeout=0xbad0fb11)),
    done('back: interrupt enables have fewer bits', mask=dict(fifo_intr_en_0=0x5f810111, fifo_intr_en_1=0, pbdma_intr_en_0=0x7fe1fe7f,
                                                             pbdma_intr_en_1=0x0f, pbdma_timeout=0x00ffffff, fifo_eng_timeout=0x8000ffff)),
    done('back: fifo_eng_timeout has one more bit', 'word', extra=dict(fifo_eng_timeout=2)),
    done('back: pbdma_intr_stall keeps lbreq', 'word', words=dict(pbdma_intr_stall=0x100), ignore=['pbdma_intr_stall']),
    done('back: fifo_pb_timeout keeps its detection bit', 'word', ignore=['fifo_pb_timeout']),
    done('back: pbdma_timeout reads as an error', 'flag', back=dict(pbdma_timeout=0xbadf5040)),
    done('back: access timeout did not take', 'word', ignore=['timer_pri_timeout']),
    done('back: PBDMA unit stays off', 'word', words=dict(mc_enable_pb=0), ignore=['mc_enable_pb']),
    *(done(f'flag: {n} does not clear', 'flag', words={n: 0x10}, sticky={n: 0x10})
      for n in ('fifo_intr_0', 'pbdma_intr_0', 'pbdma_intr_1', 'fifo_intr_runlist')),
    *(done(f'flag: {n} comes up after 10 ms', 'flag', late={n: 0x10})
      for n in ('mc_intr_0', 'bus_intr_0', 'fifo_intr_0', 'fifo_intr_runlist', 'pbdma_intr_0', 'pbdma_intr_1')),
    done('flag: the runlist fills after 10 ms', 'flag', late=dict(eng_runlist_0=1)),
    done('off: fifo_intr_en_0 does not go to 0', 'word', ignore_zero=['fifo_intr_en_0']),
    done('off: fifo_intr_en_1 does not go to 0', 'word', ignore_zero=['fifo_intr_en_1']),
    # ---- the first look
    upto(6, 'look: CE2 did not come on', 'look', 3, at_look=dict(mc_enable=0xc0010120)),
    upto(6, 'look: PFIFO did not come on', 'look', 3, ignore=[], at_look=dict(mc_enable=EN_FOUND, pbdma_map_0=0xbadf3000)),
    upto(6, 'look: an error flag', 'look', 3, at_look=dict(bus_intr_0=8)),
    upto(6, 'look: the runlist is not empty', 'look', 3, words=dict(eng_runlist_0=1)),
    upto(6, 'look: the runlist is pending', 'look', 3, words=dict(eng_runlist_0=0x00100000)),
    upto(6, 'look: PBDMA map reads as an error', 'look', 3, bad=dict(pbdma_map_0=0xbadf3000)),
    upto(6, 'look: PBDMA map reads as an odd error, no flag', 'look', 3, words=dict(pbdma_map_0=0xbadf5545)),
    upto(6, 'look: PBDMA map reads ones', 'look', 3, words=dict(pbdma_map_0=0xffffffff)),
    upto(6, 'look: PBDMA 0 serves no runlist', 'look', 3, words=dict(pbdma_map_0=0)),
    upto(6, 'look: PBDMA 0 serves another runlist', 'look', 3, words=dict(pbdma_map_0=2)),
    # ---- the third gate
    done('gate 3: count one percent low', count=2079),
    done('gate 3: count one percent high', count=2121),
    upto(5, 'gate 3: count too low', 'clock', count=2078),
    upto(5, 'gate 3: count too high', 'clock', count=2122),
    upto(5, 'gate 3: count twice the expected', 'clock', cnt='double'),
    upto(5, 'gate 3: count stays at zero', 'clock', count=0),
    upto(5, 'gate 3: counter still moving', 'clock', cnt='moving'),
    upto(5, 'gate 3: counter does not answer', 'clock', bad=dict(clk_cntr_cnt=0xbadf3000)),
    *(upto(5, f'gate 3: {n} reads {x:08x}', 'clock', at_gate={n: x}) for n, x in (
        ('mc_enable', 0xc0010120), ('gpc2clk_out', CLK_HALF), ('sel_vco', 0), ('gpcpll_cfg', 1), ('bus_intr_0', 8),
        ('mc_intr_en_0', 1), ('mc_intr_en_1', 1), ('mc_intr_0', 0x100))),
    # ---- the clock, as in ../gpu-clock-init
    done('lock: at the first load', lock_after=0),
    done('lock: at the last allowed load', lock_after=150),
    upto(3, 'lock: one load too late', lock_after=151),
    upto(3, 'lock: never', lock_after='never'),
    upto(3, 'lock: cfg answers an error word', lock_after='never', cfg_word=0xbadf3000),
    upto(3, 'lock: cfg answers an odd error word', lock_after='never', cfg_word=0xbadf5545),
    upto(3, 'lock: cfg answers ones', lock_after='never', cfg_word=0xffffffff),
    upto(3, 'lock: reported without the enable bit', lock_after='never', cfg_word=LOCK),
    upto(3, 'lock: coefficients did not take', ignore=['gpcpll_coeff']),
    upto(1, 'gate 1: mc_enable differs', words=dict(mc_enable=0xc0010120)),
    upto(1, 'gate 1: gpc2clk_out differs', words=dict(gpc2clk_out=CLK_FAST)),
    upto(1, 'gate 1: error flag already set', bus_pre=8),
    upto(2, 'gate 2: reference is 19.2 MHz', osc=0x40000011),
    upto(2, 'gate 2: reference divided by 2', osc=0x84000011),
    upto(2, 'gate 2: ring not connected', start_results=0),
    upto(2, 'gate 2: ring result does not answer', ring='blocked'),
    upto(2, 'gate 2: gpcpll does not answer', pll='no'),
    upto(2, 'gate 2: PLL powered down (IDDQ)', words=dict(gpcpll_cfg=2)),
    upto(2, 'gate 2: PLL already enabled', words=dict(gpcpll_cfg=1)),
    upto(2, 'gate 2: coefficients differ', words=dict(gpcpll_coeff=0x00013201)),
    upto(2, 'gate 2: clock not on bypass', words=dict(sel_vco=1)),
    upto(2, 'gate 2: gpc2clk_out store did not take', ignore=['gpc2clk_out']),
    upto(2, 'gate 2: error flag after the ring reset', ring_error=True),
    done('ring: priv ring bit does not clear', ring_bit='stuck'),
    # ---- power
    upto(0, 'all steps, BOOT_0 reads zero', boot0=0),
    upto(0, 'all steps, BOOT_0 reads ones', boot0=0xffffffff),
    upto(0, 'all steps, other status bits set', stat_other=0x40, boot0=0x12b000a1),
    done('status settles after flapping', stat='flaky'),
    start('start: clamp already off', clamp=0),
    start('start: gpu_ref off', enb=0x00020000),
    start('start: GPU in reset', rst=GPU),
    start('start: pll_p_out5 word differs', pllp=0x04030000),
    start('start: memory client already held', ctrl=MC_GPU),
    start('start: PMIC lookup fails', chip=-ENODEV),
    start('start: topology read fails', pmic_read_fails=1),
    start('start: combined SMPS457 rail', r44=0x30),
    start('start: rail already on', r28=0x11),
    start('start: control read fails', pmic_read_fails=2),
    start('start: other voltage code', r2b=0x38),
    start('start: voltage read fails', pmic_read_fails=3),
    power(0, 'step 1: status never holds', stat='never'),
    power(0, 'step 1: hold request does not read back', stuck='ctrl_set'),
    power(1, 'step 2: reset does not assert', stuck='reset_assert'),
    power(2, 'step 3: clock word does not take', stuck='pllp'),
    power(3, 'step 4: rail write fails', rail='write_fails'),
    power(3, 'step 4: rail status stays off', rail='status_off'),
    power(3, 'step 4: rail reads back another mode', rail='other_mode'),
    power(3, 'step 4: control read-back fails', pmic_read_fails=4),
    power(3, 'step 4: voltage code moved', restored=0, rail='voltage_moves'),
    power(4, 'step 5: clamp stays', stuck='clamp_off'),
    power(5, 'step 6: reset stays asserted while the rail is on', stuck='reset_release'),
    power(6, 'step 7: memory client stays held', stuck='ctrl_clear'),
    done('end: a clock enable word differs', 'power', restored=0, enable_word_moves=True),
    # ---- sel_vco; the long polls come last because they take longest to run
    done('sel_vco: reads 1 at the first load', vco_on=0),
    done('sel_vco: reads 1 at the last allowed load', vco_on=VCO_LOADS - 1),
    upto(4, 'sel_vco: one load too late', 'clock', vco_on=VCO_LOADS),
    upto(4, 'sel_vco: reads an odd error word', 'clock', vco_word=0xbadf5545),
    done('sel_vco: takes three loads to go back', vco_off=3),
    done('sel_vco: never goes back', vco_off='never'),
]


# ---------------------------------------------------------------------------
# The linked code in Unicorn

class Linked:
    """Code and read-only data of a linked firmware.bin, below the RAM disk."""

    def __init__(self, firmware_bin, nm_text):
        rows = [(int(p[0], 16), p[1], p[2]) for p in (line.split() for line in nm_text.splitlines()) if len(p) == 3]
        self.rows = rows
        first = [a for a, _, n in rows if n == '_start']
        low = [a for a, _, n in rows if n == 'diagnostic_media']
        need(len(first) == len(low) == 1, 'image bounds')
        self.base, size = first[0], low[0] - first[0]
        with open(firmware_bin, 'rb') as image:            # a quarter of a gigabyte of RAM disk follows
            self.head = image.read(size)
        need(len(self.head) == size, 'linked image extent')
        self.text = sorted({(a, n) for a, t, n in rows if t in 'tTW'})
        self.starts = sorted({a for a, _ in self.text})
        self.known = {}

    def pcs(self, names, exact):
        """Every instruction address of the functions called name, or name.suffix when the compiler cloned one."""
        if (names, exact) in self.known:                  # the same for every scenario of one image
            return self.known[names, exact]
        out = set()
        for name in names:
            found = [a for a, n in self.text if n == name or (not exact and n.startswith(name + '.'))]
            need(found if not exact else len(found) == 1, f'symbol {name}: {len(found)} definitions')
            for lo in found:
                later = [a for a in self.starts if a > lo]
                need(later and later[0] < self.base + len(self.head), 'no symbol after ' + name)
                out |= set(range(lo, later[0], 4))
        self.known[names, exact] = frozenset(out)
        return self.known[names, exact]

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
        self.faults, self.i2c = [], []
        self.holds, self.done = 0, False
        m = self.m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
        m.mem_map(linked.base, (len(linked.head) + 0xfff) & ~0xfff, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_write(linked.base, linked.head)
        m.mem_map(STACK, 0x10000, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        m.mem_map(SENTINEL, 0x1000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        for page in PAGES:
            m.mmio_map(page, 0x1000, self.mmio_read, page, self.mmio_write, page)
        self.soc = linked.pcs(SOC_FUNCTIONS, exact=True)
        self.inside = self.soc | linked.pcs(PROBE_FUNCTIONS, exact=False)
        self.entry = linked.addr('mocha_gpu_fifo_probe')
        self.stubs = {linked.addr(n): getattr(self, 'stub_' + n) for n in STUBS}
        m.hook_add(uc.UC_HOOK_CODE, self.code)
        m.hook_add(uc.UC_HOOK_MEM_WRITE, self.store, begin=STACK, end=STACK + 0xffff)
        m.reg_write(arm.UC_ARM_REG_SP, STACK + 0x8000)
        m.reg_write(arm.UC_ARM_REG_LR, SENTINEL)
        m.reg_write(arm.UC_ARM_REG_CPSR, 0x1d3)

    def go(self):
        try:
            self.m.emu_start(self.entry, SENTINEL, count=10000000)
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
        data = bytes(self.m.mem_read(address, 160))
        return data[:data.index(b'\0')].decode('ascii')

    def stub_puts(self):
        self.b.text(self.string(self.reg(0)))

    def stub_printf(self):
        fmt = self.string(self.reg(0))
        if not (fmt.count('%') <= 6 and fmt.count('%') == fmt.count('%08x')):
            return self.fault('unexpected format ' + fmt)
        more = struct.unpack('<3I', self.m.mem_read(self.m.reg_read(self.arm.UC_ARM_REG_SP), 12))
        args = iter([self.reg(i) for i in (1, 2, 3)] + list(more))        # AAPCS: r1..r3, then the stack
        self.b.text(re.sub('%08x', lambda _: '%08x' % next(args), fmt))

    def stub_video_sync_all(self):
        self.b.sync()

    def stub_udelay(self):
        us = self.reg(0)
        if not self.b.shown.endswith(TAIL + '\n'):
            return self.b.wait(us)
        if us != 1000000 or not self.b.flushed:
            return self.fault('final hold: udelay(%d), flushed=%s' % (us, self.b.flushed))
        self.holds += 1
        if self.holds == 3:                # three rounds of the final loop: it does not fall through
            self.done = True
            self.m.emu_stop()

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
        self.ret(self.b.pmic_read(self.reg(1)))

    def stub_dm_i2c_reg_write(self):
        if self.reg(0) != DEVICE:
            return self.fault('PMIC write on another device')
        self.ret(self.b.pmic_write(self.reg(1), self.reg(2)))

    def code(self, m, pc, size, _):
        if pc in self.inside:
            if self.seen is not None and pc not in self.seen and \
                    condition_true(self.l.word(pc), m.reg_read(self.arm.UC_ARM_REG_CPSR)):
                self.seen.add(pc)
        elif pc in self.stubs:
            self.stubs[pc]()
            m.reg_write(self.arm.UC_ARM_REG_PC, m.reg_read(self.arm.UC_ARM_REG_LR))
        else:
            self.fault(f'code outside the probe at 0x{pc:08x} ({self.l.function_at(pc)})')

    def mmio_read(self, m, off, size, page):
        address = page + off
        if m.reg_read(self.arm.UC_ARM_REG_PC) not in self.soc:
            self.fault('register read outside gpu-fifo.c')
        if size == 4 and address in LOADED:
            return self.b.load(address - BOOT0)
        if size == 4 and address in (*GET, OSC_CTRL, BOOT0):
            return self.b.read(address)
        self.fault(f'unexpected read 0x{address:08x}/{size}')
        return 0

    def mmio_write(self, m, off, size, value, page):
        address = page + off
        if m.reg_read(self.arm.UC_ARM_REG_PC) not in self.soc:
            self.fault('register write outside gpu-fifo.c')
        if size == 4 and address in STORED:
            return self.b.poke(address - BOOT0, value)
        if size == 4 and address in (MC_CTRL, RST_SET, RST_CLR, CLAMP, PLLP_OUTC):
            return self.b.write(address, value)
        self.fault(f'unexpected write 0x{address:08x}/{size}={value:#x}')

    def store(self, m, access, address, size, value, _):
        if m.reg_read(self.arm.UC_ARM_REG_PC) in self.soc:
            self.fault(f'gpu-fifo.c stored to memory at 0x{address:08x}')


def waits(b, v):
    """The waits that matter, looked up in the finished run and not in the reference."""
    log, when = b.log, b.when
    where = lambda *entry: [i for i, e in enumerate(log) if e == entry]
    acts = [i for i, e in enumerate(log) if e[0] != 'd']
    after = lambda i: next(j for j in acts if j > i)
    gw = lambda name, value: where('gw', OFF[name], value)
    g = lambda name: where('g', OFF[name])
    apart = lambda i, j, us, what: need(when[j] - when[i] >= us, f'{what}: {when[j] - when[i]} us, wanted {us}')

    def polled(first, name, us, total, gave_up, what):
        """Loads of one register right after access first: us apart, and at least total before giving up."""
        run = [i for i in acts if i > first]
        run = run[:next((k for k, i in enumerate(run) if log[i] != ('g', OFF[name])), len(run))]
        for i, j in zip(run, run[1:]):
            apart(i, j, us, what)
        need(run and (not gave_up or when[after(run[-1])] - when[first] >= total), f'{what}: gave up early')
        return run[-1]

    for i in where('w', MC_CTRL, MC_GPU):
        apart(i, next(j for j in acts if j > i and log[j] == ('r', MC_STAT)), 10, 'client status')
    for i in where('pw', 0x28, 1) + where('pw', 0x28, 0):
        apart(i, next(j for j in acts if j > i and log[j][0] != 't'), 5000, 'rail write')
    up = [where('w', CLAMP, 0), where('w', RST_CLR, GPU)[:1], where('w', MC_CTRL, 0)[:1], where('r', BOOT0)]
    stage = v['STAGE']
    if stage >= 4:
        apart(where('pw', 0x28, 1)[0], up[0][0], 5010, 'clamp after the rail')
    for n, what in ((5, 'reset release'), (6, 'client'), (7, 'BOOT_0')):
        if stage >= n:
            apart(up[n - 5][0], up[n - 4][0], 10, what)
    down = [i for i, e in enumerate(log) if e[0] in ('w', 'pw')][-len(RESTORE_A + RESTORE_B):]
    apart([i for i in where('r', MC_STAT) if i < down[1]][-1], down[1], 10, 'clamp after the client is held')
    for k, us in ((1, 10), (2, 10), (3, 5000)):
        apart(down[k], down[k + 1], us, 'restore')
    phase = v['PHASE']
    if phase >= 2:
        off, on = gw('mc_enable', EN_OFF)[0], gw('mc_enable', EN_FOUND)[0]
        apart(off, on, 20, 'priv ring off')
        apart(on, gw('ringmaster_command', 4)[0], 20, 'priv ring on')
    if phase >= 3:
        apart(gw('gpc2clk_out', CLK_HALF)[0], [i for i in gw('sel_vco', 0)][0], 2, 'bypass after the divider')
        polled(after(gw('gpcpll_cfg', 1)[0]), 'gpcpll_cfg', 2, 300, v['LOADS_WITHOUT_LOCK'] == LOCK_LOADS, 'lock')
        polled(gw('sel_vco', 0)[-1], 'sel_vco', 2, 50000, v['OFF_LOADS_WITHOUT_0'] == VCO_LOADS, 'sel_vco to 0')
    if phase >= 4:
        last = polled(gw('sel_vco', 1)[0], 'sel_vco', 2, 50000, v['C7_LOADS_WITHOUT_1'] == VCO_LOADS, 'sel_vco to 1')
    if phase >= 5:
        apart(last, gw('gpc2clk_out', CLK_FAST)[-1], 2, 'divider after sel_vco')
        first, second = g('clk_cntr_cnt')
        apart(gw('clk_cntr_cfg', CNT_START)[0], first, 2000, 'count')
        apart(first, second, 100, 'second count')
    if phase >= 6:
        stock = [a for a in STOCK if a['kind'] != 'load']       # the stock wait after F1 and after F2
        need([a['kind'] for a in stock[1:5]] == ['store', 'wait', 'store', 'wait'] and
             sum(a['kind'] == 'wait' for a in stock) == 2, 'stock waits')
        f1, f2 = gw('mc_enable', EN_FOUND)[1], gw('mc_enable', EN_FIFO)[0]
        apart(f1, f2, stock[2]['us'], 'PFIFO off')
        apart(after(f2), after(after(f2)), stock[4]['us'], 'PFIFO on')
    if phase >= 7:
        a, b_ = g('mc_intr_0')[-2:]
        apart(a + len(FLAGS) - 1, b_, 10000, 'second reading of the flags')


def check(run, sc):
    label, b = sc['name'], run.b
    try:
        need(not run.faults, f'{run.faults}')
        need(not b.problems, f'{b.problems[:5]}')
        v, ref = reference(sc)
        need(not ref.problems, f'reference model problems {ref.problems[:5]}')
        lines = ref.shown.split('\n')
        need(b.shown == ref.shown, f'screen text differs:\n{b.shown}\n{ref.shown}')
        need(lines.pop() == '' and len(lines) + HEADER_LINES < SCREEN[0] and max(map(len, lines)) <= SCREEN[1],
             'does not fit on the screen')
        if b.log != ref.log:
            n = next((i for i, (x, y) in enumerate(zip(b.log, ref.log)) if x != y), min(len(b.log), len(ref.log)))
            raise Failure(f'access {n} differs from the reference: {b.log[n:n + 3]}, wanted {ref.log[n:n + 3]}')
        need(b.at == ref.at, 'an access ran under another line')
        need(run.i2c == [('chip', BUS, CHIP, OFFSET_LEN)], f'chip lookup {run.i2c}')
        got, stage = changes(b.log), sc['stage']
        if stage is None:
            need(not got and v['STAGE'] == v['PHASE'] == v['STORES'] == 0, 'a start mismatch must write nothing')
            need(v['RESTORED'] == int('pmic_read_fails' not in sc), f'restored flag {v["RESTORED"]}')   # a failed read is not equal to a later good one
        else:
            want = expected_log(v)
            if got != want:
                n = next((i for i, (x, y) in enumerate(zip(got, want)) if x != y), min(len(got), len(want)))
                raise Failure(f'change {n} is not in the list: {got[n:n + 3]}, wanted {want[n:n + 3]}')
            found = (v['STAGE'], v['RESTORED'], v['PHASE'], v['STORES'])
            need(found == (stage, sc['restored'], sc['phase'], sc['stores']), f'stage, restored, phase, stores: {found}')
            whole = SEQUENCES[v['PHASE'], v['STORES']]
            need(len(b.stores) == len(whole) and b.open and all(off == s[0] for (off, _), s in zip(b.stores, whole)),
                 f'{len(b.stores)} GPU stores, wanted {len(whole)}')
            need((b.state() == Board(sc).state()) == bool(sc['restored']), 'restored flag disagrees with the model')
            need(b.boot0_reads == (stage == 8), f'BOOT_0 loads {b.boot0_reads}')
            need(b.r28 == 0 and b.clamp == 1, 'rail or clamp left open')
            waits(b, v)
    except Failure as exc:
        raise Failure(f'{label}: {exc}') from None
    values = [v[n] for n in NAMES]
    return dict(fixture=label, stage=v['STAGE'], restored=v['RESTORED'], phase=v['PHASE'], fifo_stores=v['STORES'],
                soc_writes=sum(e[0] == 'w' for e in b.log), pmic_writes=sum(e[0] == 'pw' for e in b.log), boot0_loads=b.boot0_reads,
                gpu_word_loads=b.word_loads, gpu_stores=len(b.stores), result=judge(v)['result'], screen_lines=len(lines),
                **flushes(b), sum='%08x' % checksum(values))


def flushes(b):
    """How often the screen is flushed while the rail and while the PLL is on: each took about 21 ms on 2026-12-23."""
    def between(first, last):
        i, j = ([k for k, e in enumerate(b.log) if e == x] for x in (first, last))
        if not i or not j or j[-1] < i[0]:
            return 0
        return len({b.at[k] for k in range(i[0], j[-1] + 1)}) - 1
    return dict(flushes_rail_on=between(('pw', 0x28, 1), ('pw', 0x28, 0)),
                flushes_pll_on=between(('gw', OFF['gpcpll_cfg'], 1), ('gw', OFF['gpcpll_cfg'], 0)))


def replay_all(firmware_bin, nm_text, seen=None, part=slice(None)):
    """seen, if given, collects the address of every probe instruction that executed (condition true)."""
    linked = Linked(firmware_bin, nm_text)
    return [check(Run(linked, sc, seen).go(), sc) for sc in SCENARIOS[part]]


# The fixed operations of gpu-fifo.c by number, from README.md and the READMEs of the steps before: (address, keep, set).
at_gpu = lambda seq: [(BOOT0 + off, keep, bits) for off, keep, bits in seq]
STORES = {
    'mocha_gpu_put': [(MC_CTRL, ~MC_GPU & 0xffffffff, MC_GPU), (MC_CTRL, ~MC_GPU & 0xffffffff, 0), (RST_SET, 0, GPU), (RST_CLR, 0, GPU),
                      (CLAMP, 0, 1), (CLAMP, 0, 0), (PLLP_OUTC, 0, PLLP_HALF), (PLLP_OUTC, 0, PLLP_FOUND)],
    'mocha_gpu_poke': at_gpu(RING + const(('gpc2clk_out', CLK_HALF), ('sel_vco', 0), ('sel_vco', 1), ('gpcpll_cfg', 0), ('gpcpll_cfg', 1),
                                          ('gpcpll_coeff', COEFF_SET)) + COUNT + [x[1:] for x in FIFO])}
LOADS = {'mocha_gpu_get': [*GET, OSC_CTRL], 'mocha_gpu_word': [BOOT0 + off for off in TABLE]}
CONTENTS = [lambda a: a ^ 0x5a5a5a5a, lambda a: a ^ 0xa5a5a5a5,        # every bit is seen as 0 and as 1
            *(lambda a, p=p: p for p in (0, 0xffffffff, 0x80000100, 0xbadf3000))]


def designed(name, n, answer):
    """The accesses one call must make, and what it must return (None: nothing to return)."""
    if name == 'mocha_gpu_boot0':
        return [('r', BOOT0, 4)], answer(BOOT0)
    if name in LOADS:
        if n < len(LOADS[name]):
            return [('r', LOADS[name][n], 4)], answer(LOADS[name][n])
        return [], u32(0xdead0000 | n)
    if n < len(STORES[name]):
        address, keep, bits = STORES[name][n]
        if keep:
            return [('r', address, 4), ('w', address, 4, answer(address) & keep | bits)], None
        return [('w', address, 4, bits)], None
    return [], None


def sweep(firmware_bin, nm_text, seen=None):
    """gpu-fifo.c alone: every routine with every small and some large arguments. The scenarios use only the
    designed numbers; this shows what each number does, and that no other number does anything."""
    import unicorn as uc
    from unicorn import arm_const as arm
    linked = Linked(firmware_bin, nm_text)
    m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
    m.mem_map(linked.base, (len(linked.head) + 0xfff) & ~0xfff, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
    m.mem_write(linked.base, linked.head)              # no stack is mapped: a push or a local store stops the run
    m.mem_map(SENTINEL, 0x1000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
    log, contents, inside = [], [None], linked.pcs(SOC_FUNCTIONS, exact=True)

    def load(_, off, size, page):
        log.append(('r', page + off, size))
        return contents[0](page + off)

    def code(_, pc, size, __):
        if pc not in inside:
            log.append(('outside', pc))
            m.emu_stop()
        elif seen is not None and pc not in seen and condition_true(linked.word(pc), m.reg_read(arm.UC_ARM_REG_CPSR)):
            seen.add(pc)
    for page in PAGES:
        m.mmio_map(page, 0x1000, load, page, lambda _, off, size, value, page: log.append(('w', page + off, size, value)), page)
    m.hook_add(uc.UC_HOOK_CODE, code, begin=linked.base, end=linked.base + len(linked.head) - 1)
    calls = 0
    for name in SOC_FUNCTIONS:
        entry = linked.addr(name)
        for contents[0] in CONTENTS:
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
                want, value = designed(name, n, contents[0])
                need(log == want and m.reg_read(arm.UC_ARM_REG_PC) == SENTINEL, f'{name}({n:#x}) does {log}, designed {want}')
                need(value is None or m.reg_read(arm.UC_ARM_REG_R0) == value, f'{name}({n:#x}) returns another value')
                calls += 1
    return calls


# ---------------------------------------------------------------------------
# Decoding a transcription

def parse(lines):
    """Lines from 'begin' to 'end sum=' -> the values by name, or Failure."""
    lines = [' '.join(x.split()) for x in lines if x.strip()]
    need(lines and lines[0] == BEGIN, 'first line must be: ' + BEGIN)
    need(re.fullmatch(r'end sum=[0-9a-f]{8}', lines[-1]), 'last line must be: end sum=xxxxxxxx')
    v = {}
    waiting = START_LINES + END_LINES
    for line in lines[1:-1]:
        if line.startswith(('power: ', 'ring: ', 'pll: ', 'fifo: ', 'restoring', 'reading ', 'start state differs')):
            continue                       # progress lines
        for fmt in waiting:                # w lines are identical in form: they fill in order
            names = re.findall(r'\{(\w+)\}', fmt)
            m = re.fullmatch(re.sub(r'\{\w+\}', '([0-9a-f]{8})', fmt), line)
            if m:
                v.update(zip(names, (int(x, 16) for x in m.groups())))
                waiting.remove(fmt)
                break
        else:
            raise Failure('line not understood or given twice: ' + line)
    missing = [n for n in NAMES if n not in v]
    need(not missing, f'missing values: {missing}')
    need(checksum(v[n] for n in NAMES) == int(lines[-1][8:], 16), 'checksum differs from the screen: check the transcription')
    return v


def judge(v):
    """The criteria table of README.md. passed is true for its first row only."""
    phase = v['PHASE']
    early = {0: 'the GK20A words were not reached', 1: 'first gate refused: GPU not written',
             2: 'second gate refused: priv ring reset, PLL not touched',
             3: ('PLL did not lock' if v['LOADS_WITHOUT_LOCK'] >= LOCK_LOADS else 'PLL locked but the coefficients read back differently') +
                '; clock stayed on bypass, FIFO not touched'}
    if phase in early:
        return dict(passed=False, kind='earlier', result=early[phase], problems=[early[phase]])
    if phase == 4:
        why = f'sel_vco never read 1 (last {v["C7_sel_vco"]:08x}): FIFO not touched'
        return dict(passed=False, kind='clock', result=why, problems=[why])
    if phase == 5:
        why = 'third gate refused: FIFO not touched'
        return dict(passed=False, kind='clock', result=why, problems=[why])
    if phase == 6:
        why = 'first look refused: PFIFO did not come up as expected, or holds something; F3-F16 not written'
        return dict(passed=False, kind='look', result=why, problems=[why])
    word, flag = [], []
    hexed = lambda x: '%08x' % x
    if phase == 7:
        label = LABELS[v['STORES']]
        word.append(f'{label}: the register reads as an error ({hexed(v[label + "_found"])}); it and what follows were not written')
    for slot, want in (('T1_timer_pri_timeout', 0x800186a0), ('F2_mc_enable', EN_FIFO), ('F3_back', 1), ('AFTER_mc_enable', EN_FIFO)):
        if v[slot] != want and not (slot == 'F3_back' and v['STORES'] < 4):
            word.append(f'{slot} reads {hexed(v[slot])}, wanted {hexed(want)}')
    fewer = {}
    for label, off, keep, bits in FIFO_ON[3:v['STORES']] + [FIFO_ON[1]]:
        back = v['F1_mc_enable' if label == 'F1' else label + '_back']
        if label == 'F3':
            continue
        if off in W1C:
            if back:
                flag.append(f'{label} {NAME[off]} reads {hexed(back)} right after it was cleared')
            continue
        wrote = v[label + '_found'] & keep | bits if keep else bits
        if error_word(back):
            word.append(f'{label} {NAME[off]} reads back as an error ({hexed(back)})')
        elif back & ~wrote:
            word.append(f'{label} {NAME[off]} reads back {hexed(back)}: more than was written ({hexed(wrote)})')
        elif back != wrote:
            fewer[f'{label} {NAME[off]}'] = f'wrote {hexed(wrote)}, reads {hexed(back)}, missing {hexed(wrote & ~back)}'
    for when, prefix in (('', 'A_'), (' after 10 ms', 'B_')):
        for n in FLAGS:
            if v[prefix + n] and n not in ('save_0', 'save_1'):
                flag.append(f'{n}{when} = {hexed(v[prefix + n])}')
    for slot in ('S2_fifo_intr_en_0', 'S3_fifo_intr_en_1'):
        if v[slot]:
            word.append(f'{slot} reads {hexed(v[slot])} after 0 was written')
    end = [] if v['RESTORED'] == 1 else ['the power end state differs from the start state']
    problems = word + flag + end
    result = ('the stock FIFO enable works on this tablet' if not problems else
              'stopped at a register that reads as an error' if phase == 7 else
              'all stores made, but an error flag is set' if flag else
              'all stores made, but a register does not read back as expected' if word else
              'all stores made and as expected, but the power end state differs')
    kind = 'pass' if not problems else 'word' if phase == 7 else 'flag' if flag else 'word' if word else 'power'
    return dict(passed=not problems, kind=kind, result=result, problems=problems, bits_not_kept=fewer)


def save_word(word):
    """timer_pri_timeout_save_0 split as the GV100 manual does: supporting evidence only."""
    return None if not word else dict(word='%08x' % word, error=bool(word & 1), access='store' if word & 2 else 'load',
                                      address='%06x' % (word & 0xfffffc), target_fecs=bool(word >> 31))


def decode(v):
    stage, boot0, phase = v['STAGE'], v['BOOT0'], v['PHASE']
    need(stage <= 8 and v['RESTORED'] <= 1 and phase <= 8 and v['STORES'] <= 17 and
         (phase, v['STORES']) in SEQUENCES, 'stage, restored flag, phase or number of stores out of range')
    wrote = v['T_STAT1'] != NOT_READ
    out = dict(values={n: '%08x' % v[n] for n in NAMES}, wrote_anything=wrote, steps_completed=stage,
               stopped_at=None if stage == 8 else ('start state check' if not wrote else STAGE_TEXT[stage]),
               restored=bool(v['RESTORED']))
    if stage == 8:
        key = boot0 >> 20 & 0x1ff
        out['boot0'] = dict(word='%08x' % boot0, selects_gk20a=key == 0x0ea)
        out['phase'], out['fifo_stores'] = phase, v['STORES']
        out['judgement'] = judge(v)
        if phase >= 3:
            out['lock'] = dict(locked=v['LOADS_WITHOUT_LOCK'] < LOCK_LOADS, loads_without_lock=v['LOADS_WITHOUT_LOCK'])
            out['off'] = dict(loads_without_0=v['OFF_LOADS_WITHOUT_0'], on_bypass=v['OFF_sel_vco'] == 0, disabled=v['OFF_gpcpll_cfg'] & 1 == 0)
            out['pll_enabled_us'] = v['PLL_US']
        if phase >= 4:
            out['switch'] = dict(loads_without_1=v['C7_LOADS_WITHOUT_1'], sel_vco='%08x' % v['C7_sel_vco'])
        if phase >= 5:
            second = v['CNT_second']
            out['counted_mhz'] = None if error_word(second) else (second & 0xfffff) * REF_MHZ / REF_CYCLES
            wanted = dict(mc_enable=EN_FOUND, gpc2clk_out=CLK_FAST, sel_vco=1, gpcpll_cfg=LOCK | 1, bus_intr_0=0, mc_intr_en_0=0,
                          mc_intr_en_1=0, mc_intr_0=0)
            out['third_gate'] = dict({n: v['GATE_' + n] == w for n, w in wanted.items()}, count_stable=v['CNT_first'] == second,
                                     count_in_range=2079 <= second <= 2121)
        if phase >= 6:
            served = v['LOOK_pbdma_map_0']
            out['first_look'] = dict(units_on=v['LOOK_mc_enable'] == EN_FIFO, no_error_flag=v['LOOK_bus_intr_0'] == 0,
                                     runlist_empty=v['LOOK_eng_runlist_0'] == 0,
                                     pbdma_0_serves_runlist_0=not error_word(served) and served != 0xffffffff and served & 1 == 1)
        if phase >= 7:
            out['fifo'] = {f'{label} {NAME[off]}': dict(found='%08x' % v[label + '_found'], back='%08x' % v[label + '_back'])
                           for label, off, _, _ in FIFO_ON[3:] if v[label + '_found'] != NOT_READ}
        out['save_0'] = {p: save_word(v[p + '_save_0']) for p in ('PRE', 'SET', 'GATE', 'LOOK', 'A', 'B')
                         if v[p + '_save_0'] not in (0, NOT_READ)}
        out['error_words'] = [n for n in NAMES[AT['PRE_mc_enable']:AT['RAIL_US']] if error_word(v[n])]
        out['rail_on_us'] = v['RAIL_US']
        out['note'] = ('Raw words. error_words lists words of the form badxxxxx; whether a word is plausible '
                       'otherwise is not judged here.')
    else:
        out['verdict'] = 'no BOOT_0: ' + out['stopped_at']
    if not v['RESTORED']:
        out['attention'] = 'the end state differs from the start state: compare the s and e lines'
    return out


def transcript(sc):
    """What a person would copy from the screen: from the begin line to the end line."""
    v, b = reference(sc)
    need(not b.problems, f'{sc["name"]}: {b.problems[:5]}')
    lines = b.shown.split('\n')
    return v, lines[lines.index(BEGIN):lines.index(TAIL)]


def wait_checks():
    """waits() must object when any single wait of these runs is taken out. It does not see the waits between two
    attempts of the status rule; those are only compared with the reference."""
    tried = 0
    for name in ('all stores, all clear', 'sel_vco: takes three loads to go back'):
        v, b = reference(next(sc for sc in SCENARIOS if sc['name'] == name))
        waits(b, v)
        log, when = b.log, b.when
        for i, e in enumerate(log):
            if e[0] != 'd':
                continue
            b.when = [t - e[1] * (k > i) for k, t in enumerate(when)]
            try:
                waits(b, v)
            except Failure:
                tried += 1
            else:
                near = next(log[k] for k in range(i, len(log)) if log[k][0] != 'd')
                raise Failure(f'{name}: nobody misses the {e[1]} us before {near}')
    return tried


def transcription_checks():
    kinds = {}
    for sc in SCENARIOS:
        v, lines = transcript(sc)
        got = parse(lines)
        need(got == v, sc['name'] + ': round trip')
        d = decode(got)
        need(d['steps_completed'] == (sc['stage'] or 0) and d['wrote_anything'] == (sc['stage'] is not None), sc['name'] + ': decode')
        kind = d['judgement']['kind'] if sc['stage'] == 8 else 'earlier'
        need(kind == sc['verdict'], f'{sc["name"]}: judged {kind}, wanted {sc["verdict"]}')
        need(sc['stage'] != 8 or d['judgement']['passed'] == (kind == 'pass'), sc['name'] + ': passed flag')
        kinds.setdefault(kind, []).append(sc['name'])
    need(set(kinds) == {'pass', 'earlier', 'clock', 'look', 'flag', 'word', 'power'}, 'a row of the criteria has no scenario')
    # the notes on bits that a register does not keep, and the address in save_0
    by = {sc['name']: decode(transcript(sc)[0]) for sc in SCENARIOS if sc['name'] in (
        'back: interrupt enables have fewer bits', 'stop: F7 register reads as an error', 'all stores, all clear')}
    few = by['back: interrupt enables have fewer bits']['judgement']['bits_not_kept']
    need(set(few) == {'F5 fifo_intr_en_0', 'F6 fifo_intr_en_1', 'F9 pbdma_intr_en_0', 'F11 pbdma_intr_en_1', 'F14 pbdma_timeout',
                      'F16 fifo_eng_timeout'} and few['F6 fifo_intr_en_1'].endswith('missing 80000000'), f'fewer bits: {few}')
    stop = by['stop: F7 register reads as an error']
    need(stop['save_0']['A'] == dict(word='8004013d', error=True, access='load', address='04013c', target_fecs=True) and
         stop['fifo_stores'] == 7 and stop['judgement']['problems'][0].startswith('F7: '), 'save_0 or stop text')
    need(by['all stores, all clear']['counted_mhz'] == 252 and not by['all stores, all clear']['judgement']['bits_not_kept'], 'clean run')
    # any single wrong value in the FIFO part of a clean run must be noticed by the criteria
    clean, body = transcript(SCENARIOS[0])
    recorded = {'AFTER_pbdma_status_0', 'AFTER_engine_status_0', 'AFTER_engine_status_1', 'A_save_0', 'A_save_1', 'B_save_0', 'B_save_1'}
    judged = [n for n in NAMES[AT['F2_mc_enable']:AT['OFF_LOADS_WITHOUT_0']]
              if not n.startswith('LOOK_') and not n.endswith('_found') and n not in recorded]
    for n in ['T1_timer_pri_timeout', *judged]:
        for wrong in (0xbadf3000, clean[n] | 0x00000200 if not clean[n] & 0x200 else 0xffffffff):
            need(wrong == clean[n] or not judge({**clean, n: wrong})['passed'], f'{n} = {wrong:08x} passes')
    rejected = 0
    for i, line in enumerate(body):
        for m in re.finditer(r'(?<![0-9a-f])[0-9a-f]{8}(?![0-9a-f])', line) if line[:2] in ('s ', 'e ', 't ', 'w ', 'bo', 'en') else ():
            digit = m.start() + 7
            bad = line[:digit] + ('0' if line[digit] != '0' else '1') + line[digit + 1:]
            try:
                parse(body[:i] + [bad] + body[i + 1:])
            except Failure:
                rejected += 1
            else:
                raise Failure('a changed digit was accepted: ' + bad)
    for broken in (body[1:], body[:-1], body[:1] + body[2:], body + [body[1]], body[:2] + body[1:]):
        try:
            parse(broken)
        except Failure:
            rejected += 1
        else:
            raise Failure('a damaged transcription was accepted')
    return dict(round_trips=len(SCENARIOS), kinds={k: len(x) for k, x in sorted(kinds.items())}, single_wrong_values=len(judged) + 1,
                damaged_rejected=rejected)


def selftest():
    return dict(transcription=transcription_checks(), single_waits_missed=wait_checks())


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
