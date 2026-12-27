#!/usr/bin/python3 -B
"""Offline replay of the linked GK20A memory probe; nothing touches a device.

Derived from ../gpu-fifo-enable/replay.py. New here: one megabyte of RAM with the
page tables in it, the ten stock stores that open the way from the GPU to the memory
and close it again, and the GPU's second window (BAR1). None of the stock words is
written down in this file. The register stores and the table words come from
stock-sequence.json, those of the step before from its own stock-sequence.json; the
two stock_sequence.py make them by running the stock code (build.py runs the one of
this step again and compares).

Stores to the GK20A and through its window are allowed only as whole sequences, one
for each way the probe can end (sequences()). A use of the window is answered by
translating its address: from what the probe has stored to bus_bar1_block through the
tables that are in the RAM at that moment. A wrong word on that way ends in an MMU
fault or at another word. Between window and RAM the model has an L2 that hands
written data to the RAM only when it is flushed, and that keeps old words of pages
that are not volatile. The model objects on its own when a unit is touched before it
is on, when the window is used before it is bound, flushed and invalidated, when the
GPU touches anything outside the block, when the block is used while the CPU may cache
it, and to all that ../gpu-fifo-enable/replay.py objects to.

Board is this file's own model. It was not compared with hardware. Its values are
synthetic, NOT predictions. What the replay can show:
  - every access, in order, with every value written and every wait, equal to an
    independent description of README.md (reference()) and, for all accesses that
    change something and all GK20A loads, to a plain list (expected_log());
  - that nothing is written when the start state is not the one recorded on
    2026-12-13, that nothing is switched on when the block of RAM does not hold, and
    that each gate that refuses leaves what comes after it unwritten;
  - that every failure after the first register write runs the whole restore order,
    and that the PLL is off and the FIFO shut down before it;
  - what the block holds after the fill and at the end, word for word;
  - what is on the screen at every access, and that the final text and the checksum
    equal the independent rendering.
sweep() runs the routines of gpu-memory.c alone with every argument up to 255 and some
large ones, for several contents of the registers: each number makes exactly the
designed accesses, all others none. The routines that work on the whole block run
there on a block of their own with nothing around it.

--decode FILE turns a transcription of the printed lines into the values and what
they mean by the criteria of README.md. --selftest runs the transcription checks and
the single wrong bits in the tables.
"""
import argparse
import contextlib
import ctypes
import hashlib
import json
import re
import struct
import sys
from array import array
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
BEFORE = HERE.parent / 'gpu-fifo-enable'
FIELD_BEFORE = HERE.parent / '2026-12-23-gpu-fifo-enable-1-field.json'

# ---------------------------------------------------------------------------
# Registers

CLAMP, ENB_X, RST_X, RST_SET, RST_CLR, PLLP_OUTC = 0x7000e6d4, 0x60006280, 0x6000628c, 0x60006290, 0x60006294, 0x6000667c
MC_CTRL, MC_STAT, BOOT0, OSC_CTRL = 0x70019970, 0x70019974, 0x57000000, 0x60006050
MC_ERROR = (0x70019000, 0x70019008, 0x7001900c)        # MC_INT_STATUS, MC_ERR_STATUS, MC_ERR_ADR (reference/mc-errors/mcerr.h)
MC_GPU_CLIENTS = (0x58, 0x59)                          # csr_gpusrd, csw_gpuswr (reference/mc-errors/mcerr-t12.c)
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
    ('pbdma_map_0', 0x002390, 'fifo_pbdma_map', 0),
    ('fifo_intr_en_0', 0x002140, 'fifo_intr_en_0', None), ('fifo_intr_en_1', 0x002528, 'fifo_intr_en_1', None),
    ('pbdma_intr_stall', 0x04013c, 'pbdma_intr_stall', 0), ('pbdma_intr_en_0', 0x04010c, 'pbdma_intr_en_0', 0),
    ('pbdma_intr_en_1', 0x04014c, 'pbdma_intr_en_1', 0), ('fifo_fb_timeout', 0x002a04, 'fifo_fb_timeout', None),
    ('pbdma_timeout', 0x04012c, 'pbdma_timeout', 0), ('fifo_pb_timeout', 0x002a08, 'fifo_pb_timeout', None),
    ('fifo_eng_timeout', 0x002a0c, 'fifo_eng_timeout', None), ('fifo_bar1_base', 0x002254, 'fifo_bar1_base', None),
    ('fb_mmu_ctrl', 0x100c80, 'fb_mmu_ctrl', None), ('fb_mmu_debug_ctrl', 0x100cc4, 'fb_mmu_debug_ctrl', None),
    ('fb_mmu_vpr_info', 0x100cd0, 'fb_mmu_vpr_info', None), ('tstg_cfg1', 0x141104, 'ltc_ltc0_lts0_tstg_cfg1', None),
    ('ltss_intr', 0x140820, 'ltc_ltc0_ltss_intr', None), ('bus_bar1_block', 0x001704, 'bus_bar1_block', None),
    ('flush_fb_flush', 0x070000, 'flush_fb_flush', None),
    ('flush_l2_system_invalidate', 0x070004, 'flush_l2_system_invalidate', None),
    ('fb_mmu_invalidate_pdb', 0x100cb8, 'fb_mmu_invalidate_pdb', None), ('fb_mmu_invalidate', 0x100cbc, 'fb_mmu_invalidate', None),
    ('ltcs_g_elpg', 0x17e828, 'ltc_ltcs_ltss_g_elpg', None), ('ltc0_g_elpg', 0x140828, 'ltc_ltc0_ltss_g_elpg', None),
    ('mmu_fault_id', 0x00259c, 'fifo_intr_mmu_fault_id', None), ('mmu_fault_inst', 0x002840, 'fifo_intr_mmu_fault_inst', 4),
    ('mmu_fault_lo', 0x002844, 'fifo_intr_mmu_fault_lo', 4), ('mmu_fault_hi', 0x002848, 'fifo_intr_mmu_fault_hi', 4),
    ('mmu_fault_info', 0x00284c, 'fifo_intr_mmu_fault_info', 4)]
OFF = {name: off for name, off, _, _ in REGS}
# The second window lies 16 MB above the registers: 0x58000000. Its four words are treated as four more offsets.
WINDOW, TEST_VA = 0x01000000, (0x1000, 0x1004, 0x1080, 0x1ffc)
OFF.update({f'window_{n}': WINDOW + va for n, va in enumerate(TEST_VA)})
NAME = {off: name for name, off in OFF.items()}
W1C = [OFF[n] for n in ('fifo_intr_0', 'pbdma_intr_0', 'pbdma_intr_1', 'fifo_intr_runlist')]
MEMORY_PATH = 0x2010000c               # pfb, l2, xbar and hub in mc_enable: stock_sequence.py derives this word

EN_FOUND, EN_OFF, EN_FIFO, EN_OPEN = 0xc0010020, 0xc0010000, 0xc0210120, 0xe031012c
CLK_FOUND, CLK_FAST, CLK_HALF = 0x8110003c, 0x81100000, 0x81100200
COEFF_FOUND, COEFF_SET, LOCK, CNT_RESET, CNT_START = 0x00014201, 0x00015401, 0x00020000, 0x01000000, 0x00110064
OSC_FOUND, REF_MHZ, REF_CYCLES, LOCK_LOADS, VCO_LOADS = 0x80000011, 12, 100, 151, 25000
PL_TO_DIV = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 12, 16, 20, 24, 32]      # clk_gk20a.c
PAUSE, HOLD_ROUNDS = 20, 50             # us between two loads of a stock wait; rounds of 100 tries before the clamp

# The block of RAM, by README.md.
BLOCK, BLOCK_SIZE, PATTERN = 0xf4000000, 0x100000, 0xae53c5a4
PLACE = dict(inst=BLOCK + 0x10000, pd=BLOCK + 0x20000, data=BLOCK + 0x30000, pt=BLOCK + 0x40000)
TABLE_SIZE = dict(inst=0x1000, pd=0x1000, pt=0x40000)
TEST_AT = tuple(PLACE['data'] - BLOCK + va - 0x1000 for va in TEST_VA)
UNCACHED = 0x12                         # DCACHE_OFF of arch/arm/include/asm/system.h without LPAE
CACHES = [('cache', 'flush', BLOCK, BLOCK + BLOCK_SIZE), ('cache', 'set', BLOCK, BLOCK_SIZE, UNCACHED),
          ('cache', 'flush', BLOCK, BLOCK + BLOCK_SIZE)]


def stock_word(a):
    """A value of stock-sequence.json with this plan's addresses in it."""
    return int(a['set'], 16) | (PLACE[a['piece']] >> a['shift_down'] << a['shift_up'] if 'piece' in a else 0)


# The stock stores, (label, offset, bits kept, bits set), and the longest stock waits in loads.
STOCK_BEFORE, STOCK = (json.loads((d / 'stock-sequence.json').read_text()) for d in (BEFORE, HERE))
FIFO, MEMORY = ([(a['label'], int(a['offset'], 16), int(a.get('keep', '0'), 16), stock_word(a)) for a in s['accesses'] if a['kind'] == 'store']
                for s in (STOCK_BEFORE, STOCK))
FIFO_ON, FIFO_OFF = FIFO[:17], FIFO[17:]
OPEN, NOT_MADE, CLOSE = MEMORY[:9], MEMORY[9:10], MEMORY[10:]
LABELS = ['T1', *(f'F{i}' for i in range(1, 17)), 'S1', 'S2', 'S3']
LIMIT = {name: w['loads'] for name, w in STOCK['longest_waits'].items()}


def filled():
    """The whole block as README.md describes it: every word its own address changed by a constant, but for the three tables."""
    words = array('I', ((BLOCK + at) ^ PATTERN for at in range(0, BLOCK_SIZE, 4)))
    for piece, size in TABLE_SIZE.items():
        first = (PLACE[piece] - BLOCK) // 4
        words[first:first + size // 4] = array('I', bytes(size))
    for c in STOCK['contents']:
        words[(PLACE[c['table']] - BLOCK + int(c['offset'], 16)) // 4] = stock_word(c)
    return words


WANT = filled()
FILLED = WANT.tobytes()
WAS = [WANT[at // 4] for at in TEST_AT]
FLIPPED = [w ^ 0xffffffff for w in WAS]
TABLE_WORDS = [PLACE[c['table']] - BLOCK + int(c['offset'], 16) for c in STOCK['contents']]


def differing(ram, start=0):
    """The offsets, from start on, of the words of a block that are not as filled in, one after the other."""
    for page in range(start & ~0xfff, BLOCK_SIZE, 0x1000):
        now, want = ctypes.string_at(ctypes.addressof(ram) + page, 0x1000), FILLED[page:page + 0x1000]
        if now != want:
            yield from (page + k for k in range(max(start - page, 0), 0x1000, 4) if now[k:k + 4] != want[k:k + 4])


const = lambda *pairs: [(OFF[name], 0, value) for name, value in pairs]
bare = lambda rows: [x[1:] for x in rows]
RING = const(('gpc2clk_out', CLK_FAST), ('mc_enable', EN_OFF), ('mc_enable', EN_FOUND), ('ringmaster_command', 4), ('sys_decode_config', 2))
PLL_ON = const(('gpc2clk_out', CLK_FAST), ('gpc2clk_out', CLK_HALF), ('sel_vco', 0), ('gpcpll_cfg', 0), ('gpcpll_coeff', COEFF_SET),
               ('gpcpll_cfg', 1))
SWITCH = const(('sel_vco', 1), ('gpc2clk_out', CLK_FAST))
COUNT = const(('clk_cntr_cfg', CNT_RESET), ('clk_cntr_cfg', CNT_START))
PLL_OFF = const(('sel_vco', 0), ('gpcpll_cfg', 0))
# The stores of the window test in their order, each with the number of steps that must have gone well before it.
FLUSH = OPEN[4][1:]
WINDOW_STORES = [(6, const(('window_0', 0x55))[0]), (7, FLUSH), (8, const(('window_0', WAS[0]))[0]),
                 *((9 + n, const((f'window_{n}', FLIPPED[n]))[0]) for n in range(4)), (13, FLUSH),
                 *((14 + n, const((f'window_{n}', WAS[n]))[0]) for n in range(4)), (18, FLUSH)]
STEP_NAMES = ['R1', 'R2', 'R3', 'R4', 'B1', 'B2', 'B3 B4', 'flush after B4', 'B5', 'word 1 changed', 'word 2 changed', 'word 3 changed',
              'word 4 changed', 'flush after the change', 'word 1 put back', 'word 2 put back', 'word 3 put back', 'word 4 put back',
              'last flush']


def sequences():
    """(phase, FIFO stores, memory stores, good steps of the window test): every sequence of stores to the GK20A and its window
    that may ever happen, as (offset, keep, set)."""
    on, off, way, close = map(bare, (FIFO_ON, FIFO_OFF, OPEN, CLOSE))
    counted = RING + PLL_ON + SWITCH + COUNT
    end, whole = off + PLL_OFF, counted + on
    out = {(0, 0, 0, 0): [], (1, 0, 0, 0): [], (2, 0, 0, 0): RING, (3, 0, 0, 0): RING + PLL_ON + PLL_OFF,
           (4, 0, 0, 0): RING + PLL_ON + SWITCH[:1] + PLL_OFF, (5, 0, 0, 0): counted + PLL_OFF, (6, 3, 0, 0): counted + on[:3] + PLL_OFF,
           (8, 17, 2, 0): whole + way[:2] + end}
    out.update({(7, n, 0, 0): counted + on[:n] + end for n in range(3, 18)})
    out.update({(phase, 17, made, 0): whole + way[:made] + close + end for phase, made in ((9, 5), (9, 6), (10, 7), (10, 9))})
    out.update({(11 if good < 5 else 12 if good < 19 else 13, 17, 9, good):
                whole + way + [s for least, s in WINDOW_STORES if good >= least] + close + end for good in range(20)})
    return out


SEQUENCES = sequences()

# The load table of gpu-memory.c, by the readings of README.md.
TRIO = ['bus_intr_0', 'save_0', 'save_1']
CLOCK_WORDS = ['gpc2clk_out', 'sel_vco', 'gpcpll_cfg', 'gpcpll_coeff', *TRIO]
GATE_WORDS = ['mc_enable', *CLOCK_WORDS, 'mc_enable_pb', 'timer_pri_timeout', 'mc_intr_en_0', 'mc_intr_en_1', 'mc_intr_0']
LOOK_WORDS = ['mc_enable', *TRIO, 'eng_runlist_0', 'pbdma_map_0']
FLAGS = ['mc_intr_0', *TRIO, 'fifo_intr_0']
UNIT_WORDS = ['fb_mmu_ctrl', 'fb_mmu_debug_ctrl', 'fb_mmu_vpr_info', 'tstg_cfg1', 'ltss_intr', 'bus_bar1_block']
FAULT_WORDS = ['mmu_fault_id', 'mmu_fault_inst', 'mmu_fault_lo', 'mmu_fault_hi', 'mmu_fault_info']
TABLE = [OFF[n] for n in ('mc_enable', *CLOCK_WORDS, 'start_results', 'ringmaster_command', 'sys_decode_config', 'clk_cntr_cfg',
                          'clk_cntr_cnt', 'mc_enable_pb', 'timer_pri_timeout', 'mc_intr_en_0', 'mc_intr_en_1', *FLAGS, 'eng_runlist_0',
                          'pbdma_map_0')] + [off for _, off, _, _ in FIFO_ON[3:]] + \
    [OFF[n] for n in (*UNIT_WORDS, 'flush_fb_flush', 'flush_l2_system_invalidate', 'ltc0_g_elpg', *FAULT_WORDS)]
WINDOWS = [OFF[f'window_{n}'] for n in range(4)]
STORED = {BOOT0 + off for seq in SEQUENCES.values() for off, _, _ in seq}
LOADED = {BOOT0 + off for off in (*TABLE, *WINDOWS)}
PAGES = sorted({a & ~0xfff for a in (*GET, *MC_ERROR, RST_SET, RST_CLR, BOOT0, *STORED, *LOADED)})

STACK, SENTINEL, DEVICE = 0x90000000, 0xa0000000, 0x9f001000
BUS, CHIP, OFFSET_LEN = 0, 0x58, 1
NOT_READ, UNSTABLE = 0xeeee0000, 0xeeee0001
ENODEV, EREMOTEIO = 19, 121
STUBS = ('puts', 'printf', 'video_sync_all', 'udelay', 'timer_get_us', 'i2c_get_chip_for_busnum', 'dm_i2c_reg_read',
         'dm_i2c_reg_write', 'flush_dcache_range', 'mmu_set_region_dcache_behaviour')
PROBE_FUNCTIONS = ('mocha_gpu_memory_probe', 'mgp_gpu', 'mgp_memory', 'mgp_window', 'mgp_four', 'mgp_flagged', 'mgp_flush', 'mgp_poll',
                   'mgp_say', 'mgp_stat_held', 'mgp_rail', 'mgp_read', 'mgp_vco', 'mgp_stores', 'mgp_ram')
RAM_LOOPS = ('mocha_ram_fill', 'mocha_ram_differs')            # these go through the whole block
RAM_FUNCTIONS = (*RAM_LOOPS, 'mocha_ram_look', 'mocha_ram_put')
SOC_FUNCTIONS = ('mocha_gpu_get', 'mocha_gpu_put', 'mocha_gpu_boot0', 'mocha_gpu_word', 'mocha_gpu_poke', 'mocha_window_get',
                 'mocha_window_put', 'mocha_ram_want', *RAM_FUNCTIONS)
# What may ever be written outside the GK20A.
SOC_WRITES = {(RST_SET, GPU), (RST_CLR, GPU), (CLAMP, 0), (CLAMP, 1), (PLLP_OUTC, PLLP_FOUND), (PLLP_OUTC, PLLP_HALF)}
PMIC_WRITES = {(0x28, 0x00), (0x28, 0x01)}

# ---------------------------------------------------------------------------
# The printed values

POWER = ['GPU_RG', 'ENB_X', 'RST_X', 'PLLP_OUTC', 'CTRL1', 'STAT1']
MC_NAMES = ['int_status', 'err_status', 'err_adr']
waited = lambda *slots: [s + what for s in slots for what in ('_LOADS', '_last')]          # loads that did not end a wait, last word
four = lambda p: [*(f'{p}{n}' for n in range(1, 5)), *waited(p + '_FLUSH'), *(f'{p}{n}_cpu' for n in range(1, 5))]
NAMES = [*('S_' + n for n in POWER), 'S_CHIP', 'S_R44', 'S_R28', 'S_R2B',
         'STAGE', 'T_STAT1', 'T_RST_X', 'T_PLLP_OUTC', 'T_R28', 'T_R2B', 'T_GPU_RG', 'T_RST_X2', 'T_CTRL1', 'BOOT0',
         *('E_' + n for n in POWER), 'E_R44', 'E_R28', 'E_R2B', 'RESTORED',
         *('PRE_' + n for n in ('mc_enable', 'gpc2clk_out', *TRIO)),
         'W1_gpc2clk_out', 'W2_mc_enable_off', 'W2_mc_enable_on', 'W3_ringmaster_command', 'W4_sys_decode_config',
         'SET_osc_ctrl', 'SET_start_results', *('SET_' + n for n in CLOCK_WORDS),
         'C1_gpc2clk_out', 'C2_gpc2clk_out', 'C3_sel_vco', 'C4_gpcpll_cfg', 'C5_gpcpll_coeff', 'C6_gpcpll_cfg',
         'LOADS_WITHOUT_LOCK', 'LAST_gpcpll_cfg', 'C7_LOADS_WITHOUT_1', 'C7_sel_vco', 'C8_gpc2clk_out',
         'CNT_cfg', 'CNT_first', 'CNT_second', *('GATE_' + n for n in GATE_WORDS),
         'T1_timer_pri_timeout', 'F1_mc_enable', 'F2_mc_enable', *('LOOK_' + n for n in LOOK_WORDS), 'F_LAST', 'F_SUM',
         'M1_mc_enable', 'M2_mc_enable', *('OPEN_' + n for n in (*FLAGS, *UNIT_WORDS)), *('MC1_' + n for n in MC_NAMES),
         'M3_fb_mmu_ctrl', 'M4_bus_bar1_block', *waited('M5', 'M6', 'M7', 'SPACE', 'M9'), *('BOUND_' + n for n in FLAGS),
         'R1', 'R2', 'R3', 'R4', 'B1', 'B2', 'B4', 'B4_cpu_at_once', *waited('B_FLUSH'), 'B4_cpu', 'B5', *four('X'), *four('O'),
         'SEEN_fifo_intr_0', *('FLAG1_' + n for n in FLAGS), *('FLAG2_' + n for n in FLAGS), *('FAULT_' + n for n in FAULT_WORDS),
         *waited('L1'), 'S2_fifo_intr_en_0', 'S3_fifo_intr_en_1', *('MC2_' + n for n in MC_NAMES),
         'OFF_LOADS_WITHOUT_0', 'OFF_sel_vco', 'OFF_gpcpll_cfg', 'HELD_STAT1', 'HELD_ROUNDS',
         'RAM_BEFORE', 'RAM_DIFFER', 'RAM_OUTSIDE', 'RAM_FIRST', 'RAM_WORD', 'RAIL_US', 'PLL_US', 'STORES', 'STEPS', 'PHASE']
AT = {n: i for i, n in enumerate(NAMES)}
assert len(NAMES) == len(AT) == 190 and [x[0] for x in FIFO] == LABELS and len(TABLE) == 52
assert [x[0] for x in MEMORY] == [*(f'M{i}' for i in range(1, 10)), 'N1', 'L1'] and len(STEP_NAMES) == 19
SCREEN, HEADER_LINES = (64, 96), 11    # rows and columns of the panel console; rows the firmware prints first (2026-12-23 photo)
TITLE = 'Mocha R7 | GK20A memory probe | WRITES power state, GPU and 1 MB of RAM'
BEGIN = 'begin schema=gpu-memory/1'
TAIL = 'Mocha R7 | not continuing | hold POWER to switch off'
START_LINES = ['s gpu_rg={S_GPU_RG} enb_x={S_ENB_X} rst_x={S_RST_X} pllp_outc={S_PLLP_OUTC} ctrl1={S_CTRL1}',
               's stat1={S_STAT1} chip={S_CHIP} r44={S_R44} r28={S_R28} r2b={S_R2B}']
END_LINES = ['e gpu_rg={E_GPU_RG} enb_x={E_ENB_X} rst_x={E_RST_X} pllp_outc={E_PLLP_OUTC} ctrl1={E_CTRL1}',
             'e stat1={E_STAT1} r44={E_R44} r28={E_R28} r2b={E_R2B}',
             't stat1={T_STAT1} rst_x={T_RST_X} pllp_outc={T_PLLP_OUTC} r28={T_R28} r2b={T_R2B}',
             't gpu_rg={T_GPU_RG} rst_x={T_RST_X2} ctrl1={T_CTRL1}',
             'boot0={BOOT0} stage={STAGE} restored={RESTORED}',
             *('w ' + ' '.join('{%s}' % n for n in NAMES[i:i + 8]) for i in range(30, 190, 8))]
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
# GK20A words before the first load. Those up to fifo_eng_timeout were read on the tablet on 2026-12-23, except fifo_bar1_base;
# the words of the units between the GPU and the memory are invented.
WORDS = dict(mc_enable=EN_FOUND, gpc2clk_out=CLK_FOUND, sel_vco=0, gpcpll_cfg=0, gpcpll_coeff=COEFF_FOUND, ringmaster_command=0,
             sys_decode_config=0, clk_cntr_cfg=0, mc_enable_pb=1, timer_pri_timeout=0x80000100, mc_intr_en_0=0, mc_intr_en_1=0,
             fifo_intr_0=0, fifo_intr_runlist=0, pbdma_intr_0=0, pbdma_intr_1=0, eng_runlist_0=0, pbdma_map_0=1, fifo_intr_en_0=0,
             fifo_intr_en_1=0, pbdma_intr_stall=0xefffffff, pbdma_intr_en_0=0, pbdma_intr_en_1=0, fifo_fb_timeout=0x800003ff,
             pbdma_timeout=0x000003ff, fifo_pb_timeout=0x80007fff, fifo_eng_timeout=0x803fffff, fifo_bar1_base=0,
             fb_mmu_ctrl=0x01000801, fb_mmu_debug_ctrl=0x00000040, fb_mmu_vpr_info=0x00000003, tstg_cfg1=0x00120004,
             ltss_intr=0x00000200, bus_bar1_block=0, fb_mmu_invalidate_pdb=0, fb_mmu_invalidate=0, mmu_fault_id=0, mmu_fault_inst=0x5,
             mmu_fault_lo=0x6, mmu_fault_hi=0x7, mmu_fault_info=0x8)
MC_WORDS = ((0x00000200, 0x02000051, 0x81234560),) * 2                  # the error record before and after; invented
PDE, PTE, LIMIT_VIOL, UNBOUND, RO_VIOL, BAD_APERTURE, BAD_KIND = 0, 2, 3, 4, 6, 10, 12        # fault_type_descs in fifo_gk20a.c


class Board:
    """SoC registers, PMIC bytes, the GK20A words involved, the block of RAM and the GPU's way to it. Knobs in sc make one
    thing misbehave:
    words      GK20A words before the first load
    at_gate, at_look, at_open, at_empty, at_bound    words that change on their own: after the count, after F2, after M2, with M9,
               when the translation cache is empty
    nth        {(name, n): word} given by the n-th load of a register
    bad        registers that answer an error word          ignore       registers that take no store
    mask       bits a register has after a store            extra        bits it shows on top after a store
    back       what a register answers after a store        sticky       flags that do not clear
    late       flags that come up 10 ms after the last store
    ram_bad    words of the block that do not hold          flip         bits of the block that change when the window is bound
    busy       loads that do not end a wait, one number or by wait         never     {(wait, n)}: the n-th of its kind never ends
    bind_to    what the window is really bound to           moved        what the GPU adds to every address
    load_bad   {n: word} given by the n-th window load      flag_at      {n: flags} that come up with the n-th window load
    lost       window stores that do not arrive             wild         {n: {offset: word}}: what else the n-th window store does
    l2         'keeps' old words, or 'through': stores reach the RAM at once
    unwritten  {(n, offset)}: words the n-th flush leaves out
    off_ram    words of the block that change when the rail goes off
    mc_words   the memory controller's error record before and after
    """

    def __init__(self, sc):
        self.sc = sc
        for k, v in FIELD.items():
            setattr(self, k, sc.get(k, v))
        self.stat_reads = self.end_reads = self.mc_reads = self.pmic_reads = self.boot0_reads = self.word_loads = 0
        self.clocks = self.us = self.syncs = 0
        self.bus, self.save0, self.save1 = 0, 0, 0
        self.gpu = {OFF[n]: v for n, v in {**WORDS, **sc.get('words', {})}.items()}
        self.over = {}                     # words that changed on their own
        self.loads = Counter()             # of each register
        self.last, self.kept = {}, {}      # what each register gave last; and before a store that keeps bits of it
        self.since_enable = None           # cfg loads since the PLL was enabled
        self.locked = False
        self.vco, self.vco_loads = self.gpu[OFF['sel_vco']], None        # what it reads; loads since the last store
        self.count = self.count_loads = self.store_us = 0
        self.stores, self.stored = [], set()
        self.open = list(SEQUENCES.values())
        self.ram = (ctypes.c_uint32 * (BLOCK_SIZE // 4))()
        ctypes.memset(self.ram, 0x99, BLOCK_SIZE)                        # whatever was there
        self.caches, self.fresh, self.compared = [], False, False        # fresh: filled in and not looked at yet
        self.waits, self.left, self.running = Counter(), {}, set()       # started so far; loads to come; not over yet
        self.dirty, self.clean = {}, {}    # L2: words not yet in the RAM, words kept from it
        self.pages = None                  # page directory the translation cache was emptied for
        self.window_loads = self.window_stores = 0
        self.outside = []                  # GPU loads outside the block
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

    # -- the block of RAM, as the CPU uses it ---------------------------------
    def cache(self, *what):
        self.note('cache', *what)
        self.caches.append(('cache', *what))
        if self.fresh or self.r28 & 3:
            self.problems.append(f'cache operation {what[0]} on a block in use')

    def ram_use(self, what, n=0):
        """A routine of gpu-memory.c that works on the block is about to run. The accesses are its own; it does them after this."""
        self.note('ram', what, n)
        if self.caches != CACHES:
            self.problems.append(f'block used ({what}) while the CPU may cache it')
        if what == 'fill':
            if self.r28 & 3:
                self.problems.append('block filled while the rail is on')
            self.fresh = True
        elif self.fresh:
            self.fresh, self.compared = False, True
            if bytes(self.ram) != FILLED:
                self.problems.append('block not filled as README.md describes it')
            for at, word in self.sc.get('ram_bad', {}).items():
                self.ram[at // 4] = word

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
            stat, asked = self.sc.get('stat'), self.ctrl & MC_GPU
            if stat == 'never' and asked:
                return 0
            if stat == 'flaky' and self.stat_reads <= 9:
                return MC_GPU if self.stat_reads % 2 else 0
            if asked and self.boot0_reads:                               # at the end the GPU may still have something under way
                self.end_reads += 1
                if stat == 'never at the end' or self.end_reads <= self.sc.get('drains_after', 0):
                    return 0
            return self.sc.get('stat_other', 0) | (MC_GPU if asked or not self.active() else 0)
        if address == BOOT0:
            self.boot0_reads += 1
            if not (self.active() and not self.ctrl & MC_GPU and self.pllp == PLLP_HALF):
                self.problems.append('BOOT_0 loaded while the model is not powered, released and clocked')
            return self.sc.get('boot0', 0x0ea000a1)
        if address == OSC_CTRL:
            return self.sc.get('osc', OSC_FOUND)
        if address in MC_ERROR:
            self.mc_reads += 1                                           # three words before M3, the same three after S3
            return self.sc.get('mc_words', MC_WORDS)[self.mc_reads > 3][MC_ERROR.index(address)]
        if address in (RST_SET, RST_CLR):
            self.problems.append('read of a set/clear register')
            return 0
        return {CLAMP: self.clamp, ENB_X: self.enb, RST_X: self.rst, PLLP_OUTC: self.pllp, MC_CTRL: self.ctrl}[address]

    def write(self, address, value):
        self.note('w', address, value)
        stuck = self.sc.get('stuck')
        if not self.clocks and not (self.compared and bytes(self.ram) == FILLED):       # no clock: the rail was not on yet
            self.problems.append('register written before the block of RAM was found to hold')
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
            self.dirty.clear()                                           # what the L2 still had is gone
            for at, word in self.sc.get('off_ram', {}).items():
                self.ram[at // 4] = word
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

    def way_open(self):
        return (OFF['mc_enable'], EN_OPEN) in self.stores

    def reach(self, what, off):
        """What must hold before any access to this GK20A word."""
        if not (self.active() and not self.ctrl & MC_GPU and self.boot0_reads == 1):
            self.problems.append(f'GK20A {what} of {off:06x} while not powered, released and identified')
        if 0x120000 <= off < 0x140000 and not self.ring_on():
            self.problems.append(f'GK20A {what} of {off:06x} while the priv ring is disabled')
        if 0x2000 <= off < 0x4000 or 0x40000 <= off < 0x42000:
            if not self.fifo_reset_done():
                self.problems.append(f'GK20A {what} of {off:06x} before PFIFO was switched on')
            elif what == 'store' and not self.gpu[OFF['mc_enable']] & 0x100:
                self.problems.append(f'GK20A store to {off:06x} although PFIFO did not come on')
        if 0x70000 <= off < 0x71000 or 0x100000 <= off < 0x101000 or 0x140000 <= off < 0x180000:
            if not self.way_open():
                self.problems.append(f'GK20A {what} of {off:06x} before the units to the memory were switched on')
            elif what == 'store' and self.gpu[OFF['mc_enable']] & MEMORY_PATH != MEMORY_PATH:
                self.problems.append(f'GK20A store to {off:06x} although a unit to the memory did not come on')
        if off >= WINDOW:
            if self.running or self.waits != Counter(fb_flush=max(2, self.waits['fb_flush']), l2=1, space=1, empty=1):
                self.problems.append(f'window {what} before the way was flushed and emptied: {dict(self.waits)}')
            if self.gpu[OFF['bus_bar1_block']] != OPEN[3][3]:
                self.problems.append(f'window {what} while it is not bound')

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
        late = self.fifo_reset_done() and self.us - self.store_us >= 10000
        return (self.gpu[off] if off in W1C else 0) | (self.sc.get('late', {}).get(NAME[off], 0) if late else 0)

    # -- the waits of the stock code -----------------------------------------
    def begin(self, wait):
        self.waits[wait] += 1
        busy = self.sc.get('busy', 1)
        self.left[wait] = busy if isinstance(busy, int) else busy.get(wait, 1)
        if (wait, self.waits[wait]) in self.sc.get('never', ()):
            self.left[wait] = float('inf')
        self.running.add(wait)

    def pending(self, wait):
        """One load of what a wait looks at: True while it is not over. The work is done when the end is seen."""
        if wait not in self.running:
            return False
        if self.left[wait] > 0:
            self.left[wait] -= 1
            return True
        self.running.discard(wait)
        if wait in ('fb_flush', 'elpg'):
            self.write_back(self.waits['fb_flush'] if wait == 'fb_flush' else 0)
        if wait in ('l2', 'elpg'):
            self.clean.clear()
        if wait == 'empty':
            self.pages = self.gpu[OFF['fb_mmu_invalidate_pdb']] >> 4 << 12
            self.over.update({OFF[k]: v for k, v in self.sc.get('at_bound', {}).items()})
        return False

    # -- the way from the window to the RAM ------------------------------------
    def word_of(self, address):
        """What the GPU finds in the memory."""
        if BLOCK <= address < BLOCK + BLOCK_SIZE:
            return self.ram[(address - BLOCK) // 4]
        self.outside.append(address)
        return 0xdeadbeef

    def translate(self, va):
        """(address, volatile, read only) of a window offset, by the tables that are in the RAM now; or the type of MMU fault.
        My reading of hw_bus_gk20a.h, hw_ram_gk20a.h and hw_gmmu_gk20a.h."""
        bind = self.sc.get('bind_to', self.gpu[OFF['bus_bar1_block']])
        if not bind >> 31:                                               # bit 31: through page tables; 29:28: where the block is
            return UNBOUND
        if bind >> 28 & 3:
            return BAD_APERTURE
        block = (bind & 0x0fffffff) << 12
        low, high, limit, limit_high = (self.word_of(block + 0x200 + 4 * k) for k in range(4))
        if low & 3:
            return BAD_APERTURE
        if va > ((limit_high & 0xff) << 32 | limit | 0xfff):
            return LIMIT_VIOL
        directory = (high & 0xff) << 32 | low & 0xfffff000
        if directory != self.pages and not {'flip', 'bind_to'} & self.sc.keys():
            self.problems.append('the translation cache was emptied for another page directory')
        small = self.word_of(directory + (va >> 27) * 8 + 4)             # each entry covers 128 MB; its second word is for small pages
        if small & 3 != 1:
            return BAD_APERTURE if small & 3 else PDE
        entry = (small >> 4 << 12) + (va >> 12 & 0x7fff) * 8
        page, how = self.word_of(entry), self.word_of(entry + 4)
        if not page & 1:
            return PTE
        if how >> 1 & 3:
            return BAD_APERTURE
        if how >> 4 & 0xff:
            return BAD_KIND
        return (page >> 4 << 12 | va & 0xfff) + self.sc.get('moved', 0), bool(how & 1), bool(page & 4)

    def mmu_fault(self, va, kind):
        """bit 28 of fifo_intr_0, and the record of unit 4, BAR1."""
        bind = self.gpu[OFF['bus_bar1_block']]
        self.gpu[OFF['fifo_intr_0']] |= 1 << 28
        for name, word in zip(FAULT_WORDS, (1 << 4, bind & 0x0fffffff, va, 0, 7 << 8 | 1 << 6 | kind)):       # client 7: host cpu
            self.gpu[OFF[name]] = word
        return self.sc.get('fault_word', 0xffffffff)

    def write_back(self, n):
        """The L2 hands its new words to the RAM; n: which flush."""
        for address, word in list(self.dirty.items()):
            if (n, address - BLOCK) in self.sc.get('unwritten', ()):
                continue
            if BLOCK <= address < BLOCK + BLOCK_SIZE:
                self.ram[(address - BLOCK) // 4] = word
            else:
                self.problems.append(f'GPU store to {address:08x}, outside the block')
            del self.dirty[address]

    def window_load(self, va):
        self.window_loads += 1
        self.gpu[OFF['fifo_intr_0']] |= self.sc.get('flag_at', {}).get(self.window_loads, 0)
        if self.window_loads in self.sc.get('load_bad', {}):
            return self.sc['load_bad'][self.window_loads]
        found = self.translate(va)
        if isinstance(found, int):
            return self.mmu_fault(va, found)
        address, volatile, _ = found
        if address in self.dirty:
            return self.dirty[address]
        if volatile and self.sc.get('l2') != 'keeps':
            return self.word_of(address)
        return self.clean.setdefault(address, self.word_of(address))

    def window_store(self, va, value):
        self.window_stores += 1
        if self.window_stores in self.sc.get('lost', ()):
            return
        found = self.translate(va)
        if isinstance(found, int) or found[2]:
            self.mmu_fault(va, found if isinstance(found, int) else RO_VIOL)
            return
        self.clean.pop(found[0], None)
        self.dirty[found[0]] = value
        if self.sc.get('l2') == 'through':
            self.write_back(0)
        for at, word in self.sc.get('wild', {}).get(self.window_stores, {}).items():
            self.ram[at // 4] = word

    # -- GK20A loads and stores ----------------------------------------------
    def load(self, off):
        """A GK20A register load, or one through the window. Synthetic values."""
        self.word_loads += 1
        self.note('g', off)
        self.reach('load', off)
        name = NAME[off]
        if off == OFF['clk_cntr_cnt']:
            self.count_loads += 1
        self.loads[name] += 1
        value = self.last[off] = self.sc.get('nth', {}).get((name, self.loads[name]), self.answer(off, name))
        if off == OFF['clk_cntr_cnt'] and self.count_loads == 2:
            self.over.update({OFF[n]: v for n, v in self.sc.get('at_gate', {}).items()})
        return value

    def answer(self, off, name):
        if off >= WINDOW:
            return self.window_load(off - WINDOW)
        if name in self.sc.get('bad', {}):
            return self.fault(off, self.sc['bad'][name])
        if off in self.over:
            return self.over[off]
        if off in self.stored and name in self.sc.get('back', {}):
            return self.fault(off, self.sc['back'][name])
        if name == 'bus_intr_0':
            return self.sc.get('bus_pre', 0) | self.bus | self.flag(off)
        if name in ('save_0', 'save_1'):
            return (self.save0 if name == 'save_0' else self.save1) | self.flag(off)
        if name == 'mc_intr_0':
            fifo = self.fifo_reset_done() and any(map(self.flag, W1C))
            return (0x10000000 if self.bus else 0) | (0x100 if fifo else 0) | self.flag(off)
        if off in W1C or name == 'eng_runlist_0' and self.flag(off):
            return self.flag(off)
        if name in ('flush_fb_flush', 'flush_l2_system_invalidate'):     # bit 0 pending, bit 1 outstanding
            return 3 if self.pending('fb_flush' if name == 'flush_fb_flush' else 'l2') else 0
        if name == 'ltc0_g_elpg':
            return 1 if self.pending('elpg') else 0
        if name == 'fb_mmu_ctrl':                                        # bits 23:16 room in the queue, bit 15 the queue is empty
            return self.gpu[off] & 0xff007fff | (0 if self.pending('space') else 0x00200000) | (0 if self.pending('empty') else 0x8000)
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
        if off in self.stored:
            return self.gpu[off] & self.sc.get('mask', {}).get(name, 0xffffffff) | self.sc.get('extra', {}).get(name, 0)
        return self.gpu[off]

    def poke(self, off, value):
        """A GK20A register store, or one through the window: only the sequences above, and only in a state that makes sense."""
        self.note('gw', off, value)
        name, n = NAME[off], len(self.stores)
        found = self.last.get(off, 0)      # bits are kept as the load just before gave them
        self.open = [s for s in self.open if len(s) > n and s[n][0] == off and value == found & s[n][1] | s[n][2]]
        if not self.open:
            self.problems.append('GPU store not allowed here: %06x=%08x after %d' % (off, value, n))
        elif self.open[0][n][1]:
            self.kept[off] = found
        self.reach('store', off)
        early = off in (OFF['gpc2clk_out'], OFF['sel_vco'], OFF['gpcpll_cfg'], OFF['gpcpll_coeff'], OFF['ringmaster_command'],
                        OFF['sys_decode_config'], OFF['clk_cntr_cfg']) or name == 'mc_enable' and n < 5
        if name == 'mc_enable' and value & MEMORY_PATH and value != EN_OPEN:
            self.problems.append('some units between the GPU and the memory were switched on, but not all four')
        if not early and not (self.vco == 1 and self.pll_on() and self.locked):
            self.problems.append(f'store {off:06x} while the GPU clock is not the locked PLL')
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
        first_fifo = name == 'mc_enable' and value == EN_FIFO and not self.fifo_reset_done()
        self.stores.append((off, value))
        self.stored.add(off)
        self.over.pop(off, None)
        if not early:
            self.store_us = self.us
        if off >= WINDOW:
            return self.window_store(off - WINDOW, value)
        if name == 'mc_enable' and self.sc.get('ring_bit') == 'stuck' and not value & 0x20:
            return
        if name == 'sys_decode_config' and self.sc.get('ring_error'):
            self.bus |= 4
        if name in ('flush_fb_flush', 'flush_l2_system_invalidate', 'fb_mmu_invalidate', 'ltcs_g_elpg'):
            for wait in {'flush_fb_flush': ['fb_flush'], 'flush_l2_system_invalidate': ['l2', 'space'], 'fb_mmu_invalidate': ['empty'],
                         'ltcs_g_elpg': ['elpg']}[name]:
                self.begin(wait)           # the room in the queue is asked for after the L2 is through
        if name == 'ringmaster_command' or name in self.sc.get('ignore', ()) or name in self.sc.get('ignore_zero', ()) and value == 0:
            return                         # the model's ring command completes at once and reads 0
        before = self.gpu.get(off, 0)
        self.gpu[off] = before & ~value | self.sc.get('sticky', {}).get(name, 0) if off in W1C else value
        if first_fifo:
            self.over.update({OFF[k]: v for k, v in self.sc.get('at_look', {}).items()})
        if value == EN_OPEN and name == 'mc_enable':
            self.over.update({OFF[k]: v for k, v in self.sc.get('at_open', {}).items()})
        if name == 'fb_mmu_invalidate':
            self.over.update({OFF[k]: v for k, v in self.sc.get('at_empty', {}).items()})
        if name == 'bus_bar1_block':
            for at, bits in self.sc.get('flip', {}).items():
                self.ram[at // 4] ^= bits
        if name == 'gpcpll_cfg':
            self.since_enable, self.locked = (0 if value & 1 else None), False
        if name == 'sel_vco':
            self.vco_loads = 0
        if name == 'clk_cntr_cfg' and value == CNT_START:
            count = self.sc.get('count', int(self.gpc_mhz() * REF_CYCLES / REF_MHZ))
            self.count = 2 * count if self.sc.get('cnt') == 'double' else count


# ---------------------------------------------------------------------------
# An independent description of what the probe must do and print, from README.md and not from the C code

def reference_gpu(b, v):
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
        """From C7 to the end of the memory part; every return goes on with switching the PLL off."""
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
        b.say(' T1')
        b.poke(FIFO_ON[0][1], FIFO_ON[0][3])
        v['T1_timer_pri_timeout'] = b.load(FIFO_ON[0][1])
        b.say(' F1 F2')
        for label, off, keep, bits in FIFO_ON[1:3]:
            b.poke(off, bits)
            v[label + '_mc_enable'] = b.load(off)
            b.wait(20)
        v['STORES'] = 3
        b.say(' look')
        load('LOOK_', LOOK_WORDS)
        v['PHASE'] = 6
        served = v['LOOK_pbdma_map_0']
        if (v['LOOK_mc_enable'], v['LOOK_eng_runlist_0'], v['LOOK_bus_intr_0']) != (EN_FIFO, 0, 0) or \
                error_word(served) or served == 0xffffffff or served % 2 == 0:
            b.text('\nfifo: not as expected, F3-F16 not written')
            return
        v['PHASE'] = 7
        if fifo_stores():
            reference_memory(b, v, load, store)
        else:
            b.text('\nfifo: error word, stores stopped')
        b.say('\nflags, and again after 10 ms')
        load('FLAG1_', FLAGS)
        b.wait(10000)
        load('FLAG2_', FLAGS)
        if any(v[f'FLAG{k}_fifo_intr_0'] >> 28 & 1 for k in (1, 2)):
            load('FAULT_', FAULT_WORDS)
        b.text('\noff:')
        if v['PHASE'] > 8:
            b.say(' L1')
            store('ltcs_g_elpg', 1)
            until(b, v, 'ltc0_g_elpg', lambda w: not w & 1, LIMIT['elpg'], 'L1')
        b.say(' S1-S3')
        store('fifo_bar1_base', 0)
        store('fifo_intr_en_0', 0, 'S2_fifo_intr_en_0')
        store('fifo_intr_en_1', 0, 'S3_fifo_intr_en_1')
        error_record(b, v, 'MC2_')

    def fifo_stores():
        """F3..F16, each between two loads. Stops as soon as a load gives an error word."""
        given = []
        titles = {3: ' F3-F6', 7: ' F7-F11', 12: ' F12-F16'}
        for k in range(3, 17):
            if k in titles:
                b.say(titles[k])
            _, off, keep, bits = FIFO_ON[k]
            for stored in (False, True):
                given.append(b.load(off))
                v['F_LAST'], v['F_SUM'] = given[-1], checksum(given)
                if error_word(given[-1]):
                    return False
                if not stored:
                    b.poke(off, (b.load(off) if keep else 0) & keep | bits)      # keeping bits takes a load of its own
                    v['STORES'] = k + 1
        return True

    use_it()
    b.say('\npll: off')
    store('sel_vco', 0)
    poll(0, 'OFF_LOADS_WITHOUT_0', 'OFF_sel_vco')
    store('gpcpll_cfg', 0, 'OFF_gpcpll_cfg')
    v['PLL_US'] = u32(b.clock() - started)


def until(b, v, name, over, limit, slot):
    """A stock wait, at most as long as the stock code's: how many loads did not end it, and the last word."""
    v[slot + '_LOADS'] = limit
    for n in range(limit):
        word = v[slot + '_last'] = b.load(OFF[name])
        if not error_word(word) and word != 0xffffffff and over(word):
            v[slot + '_LOADS'] = n
            return True
        b.wait(PAUSE)
    return False


def error_record(b, v, prefix):
    for n, a in zip(MC_NAMES, MC_ERROR):
        v[prefix + n] = b.read(a)


def reference_memory(b, v, load, store):
    """The way to the memory: gates 丙, 丁 and 戊 of README.md, then the window test."""
    def flush(slot):
        store('flush_fb_flush', 1)
        return until(b, v, 'flush_fb_flush', lambda w: w % 4 == 0, LIMIT['fb_flush'], slot)

    b.say('\nmem: M1 M2')
    store('mc_enable', EN_FIFO, 'M1_mc_enable', 20)
    store('mc_enable', EN_OPEN, 'M2_mc_enable', 20)
    b.say(' look')
    load('OPEN_', (*FLAGS, *UNIT_WORDS))
    error_record(b, v, 'MC1_')
    v['PHASE'] = 8
    control, debug = v['OPEN_fb_mmu_ctrl'], v['OPEN_fb_mmu_debug_ctrl']
    if v['M2_mc_enable'] != EN_OPEN or any(v['OPEN_' + n] for n in FLAGS) or control == 0xffffffff or error_word(control) or \
            error_word(debug) or debug >> 16 & 1:
        b.text('\nmem: not as expected, window not bound')
        return

    b.say(' M3')
    b.poke(OPEN[2][1], b.load(OPEN[2][1]) & OPEN[2][2])
    v['M3_fb_mmu_ctrl'] = b.load(OPEN[2][1])
    b.say(' M4')
    store('bus_bar1_block', OPEN[3][3], 'M4_bus_bar1_block')
    v['PHASE'] = 9
    done = True
    for slot in ('M5', 'M6'):
        if done:
            b.say(' ' + slot)
            done = flush(slot)
    if not done or v['M4_bus_bar1_block'] != OPEN[3][3]:
        b.text('\nmem: not bound or not flushed, window not used')
        return

    b.say(' M7')
    v['PHASE'] = 10
    store('flush_l2_system_invalidate', 1)
    done = until(b, v, 'flush_l2_system_invalidate', lambda w: w % 4 == 0, LIMIT['l2_system_invalidate'], 'M7')
    if done:
        b.say(' M8 M9')
        done = until(b, v, 'fb_mmu_ctrl', lambda w: w >> 16 & 0xff, LIMIT['space'], 'SPACE')
    if done:
        store('fb_mmu_invalidate_pdb', OPEN[7][3])
        store('fb_mmu_invalidate', OPEN[8][3])
        done = until(b, v, 'fb_mmu_ctrl', lambda w: w >> 15 & 1, LIMIT['empty'], 'M9')
    load('BOUND_', FLAGS)
    if not done or any(v['BOUND_' + n] for n in FLAGS):
        b.text('\nmem: not invalidated, window not used')
        return

    def quiet():
        """After every use of the window: PFIFO must not report anything, above all no MMU fault."""
        v['SEEN_fifo_intr_0'] = b.load(OFF['fifo_intr_0'])
        return v['SEEN_fifo_intr_0'] == 0

    def seen(slot, n, want):
        v[slot] = b.load(OFF[f'window_{n}'])
        return quiet() and v[slot] == want

    def in_ram(slot, n, want):
        v[slot] = b.look(TEST_AT[n])
        return v[slot] == want

    def all_four(p, words):
        for n, word in enumerate(words):
            store(f'window_{n}', word)
            yield seen(f'{p}{n + 1}', n, word)
        yield flush(p + '_FLUSH') and all(in_ram(f'{p}{n + 1}_cpu', n, word) for n, word in enumerate(words))     # stops at the first

    def steps():
        """The nineteen steps of the window test: reads first; each is whether it went well."""
        b.say('\nwindow: read 1')
        yield seen('R1', 0, WAS[0])
        b.say(' 2-4')
        for n in (1, 2, 3):
            yield seen(f'R{n + 1}', n, WAS[n])
        b.say('\nwindow: B1 B2')
        yield seen('B1', 0, WAS[0])
        v['PHASE'] = 12
        b.put(0, 0x33)
        good = seen('B2', 0, 0x33)
        if not good:
            b.put(1, WAS[0])
        yield good
        b.say(' B3 B4')
        store('window_0', 0x55)
        v['B4'] = b.load(OFF['window_0'])
        v['B4_cpu_at_once'] = b.look(TEST_AT[0])
        yield quiet() and v['B4'] == 0x55
        b.say(' flush')
        yield flush('B_FLUSH') and in_ram('B4_cpu', 0, 0x55)
        b.say(' B5')
        store('window_0', WAS[0])
        yield seen('B5', 0, WAS[0])
        b.say('\nwindow: four words changed')
        yield from all_four('X', FLIPPED)
        b.say(', put back')
        yield from all_four('O', WAS)

    v['PHASE'] = 11
    for good in steps():
        if not good:
            b.text('\nwindow: not as expected, stopped')
            return
        v['STEPS'] += 1
    v['PHASE'] = 13


def reference(sc):
    b, v = Reference(sc), dict.fromkeys(NAMES, NOT_READ)
    v.update(STAGE=0, RESTORED=0, STORES=0, STEPS=0, PHASE=0)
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

    def compare():
        """The whole block against what was filled in."""
        wrong = b.compare()
        v['RAM_DIFFER'], v['RAM_OUTSIDE'] = len(wrong), sum(at not in TEST_AT for at in wrong)
        v['RAM_FIRST'], v['RAM_WORD'] = (wrong[0], b.look(wrong[0])) if wrong else (BLOCK_SIZE, 0)
        b.go_on(wrong)
        return not wrong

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
            reference_gpu(b, v)

    def prepared():
        """The block: out of the CPU's caches, filled, compared. Gate 甲."""
        b.say('\nram: f4000000-f40fffff fill, check')
        for _, *what in CACHES:
            b.cache(*what)
        b.fill()
        holds = compare()
        v['RAM_BEFORE'] = v['RAM_DIFFER']
        return holds

    if not start_ok:
        b.text('\nstart state differs: nothing written')
    elif not prepared():
        b.text('\nram: does not hold, nothing switched on')
    else:
        forward()
        b.say('\nrestoring')
        b.write(MC_CTRL, b.read(MC_CTRL) | MC_GPU)
        v['HELD_ROUNDS'] = 0
        while v['HELD_ROUNDS'] < HOLD_ROUNDS:
            v['HELD_STAT1'] = held()
            if v['HELD_STAT1'] != UNSTABLE:
                break
            v['HELD_ROUNDS'] += 1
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
        b.say('\nram: check')
        compare()
    b.say('\nreading end state\n')
    readings('E_')
    v['RESTORED'] = int(all(v['E_' + n] == v['S_' + n] for n in (*POWER, 'R44', 'R28', 'R2B')))
    values = [v[n] for n in NAMES]
    b.say('\n'.join([*map(hexed, END_LINES), 'end sum=%08x' % checksum(values), TAIL]) + '\n')
    return v, b


class Reference(Board):
    """The board together with a CPU that does what the routines of gpu-memory.c must do with the block."""

    def fill(self):
        self.ram_use('fill')
        ctypes.memmove(self.ram, FILLED, BLOCK_SIZE)

    def look(self, at):
        self.ram_use('look', at)
        return self.ram[at // 4]

    def put(self, op, word):
        self.ram_use('put', op)
        self.ram[TEST_AT[0] // 4] = word

    def compare(self):
        self.ram_use('differs', 0)
        return list(differing(self.ram))

    def go_on(self, wrong):
        """Each word that differs was found by one call; the next one starts behind it."""
        for at in wrong:
            self.ram_use('differs', at + 4)


FULL = [[('w', MC_CTRL, MC_GPU)], [('w', RST_SET, GPU)], [('w', PLLP_OUTC, PLLP_HALF)], [('t',), ('pw', 0x28, 1)],
        [('w', CLAMP, 0)], [('w', RST_CLR, GPU)], [('w', MC_CTRL, 0)], [('r', BOOT0)]]
RESTORE_A = [('w', MC_CTRL, MC_GPU), ('w', CLAMP, 1), ('w', RST_SET, GPU), ('pw', 0x28, 0)]
RESTORE_B = [('w', PLLP_OUTC, PLLP_FOUND), ('w', RST_CLR, GPU), ('w', MC_CTRL, 0)]


def changes(log):
    """Accesses that change or start something, every GK20A and OSC_CTRL load, the error record, and all use of the block."""
    return [e for e in log if e[0] in ('w', 'pw', 't', 'g', 'gw', 'cache', 'ram') or
            e[0] == 'r' and e[1] in (BOOT0, OSC_CTRL, *MC_ERROR)]


def expected_log(v, sc, b):
    """What changes() must give, as a plain list; how far the probe went and how often it polled come from v, the bits that
    four stores keep from the model."""
    g = lambda *names: [('g', OFF[n]) for n in names]
    only = lambda seq: [('gw', off, b.kept.get(off, 0) & keep | bits) for off, keep, bits in seq]
    both = lambda seq: [e for s in seq for e in (*only([s]), ('g', s[0]))]
    polls = lambda name, slot, limit: g(name) * min(v[slot + '_LOADS'] + 1, LIMIT[limit])
    ram = lambda what, n=0: [('ram', what, n)]
    record = [('r', a) for a in MC_ERROR]
    whole = lambda wrong: ram('differs') + (ram('look', wrong[0]) if wrong else []) + [('ram', 'differs', at + 4) for at in wrong]
    stage, phase, good = v['STAGE'], v['PHASE'], v['STEPS']
    if v['RAM_BEFORE'] == NOT_READ:
        return []
    out = CACHES + ram('fill') + whole(sorted(sc.get('ram_bad', {})))
    if v['RAM_BEFORE']:
        return out
    out += sum(FULL[:min(stage + 1, 8)], [])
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
        out += both(bare(FIFO_ON[:3])) + g(*LOOK_WORDS)
    if phase >= 7:
        for off, keep, bits in bare(FIFO_ON[3:v['STORES']]):
            out += [('g', off)] * (2 if keep else 1) + both([(off, keep, bits)])
        if phase == 7 and 'back' not in sc:
            out += [('g', FIFO_ON[v['STORES']][1])]                      # the register that read as an error
    way = bare(OPEN)
    if phase >= 8:
        out += both(way[:2]) + g(*FLAGS, *UNIT_WORDS) + record
    if phase >= 9:
        out += [('g', way[2][0])] + both(way[2:4]) + only(way[4:5]) + polls('flush_fb_flush', 'M5', 'fb_flush')
        if v['M6_LOADS'] != NOT_READ:
            out += only(way[5:6]) + polls('flush_fb_flush', 'M6', 'fb_flush')
    if phase >= 10:
        out += only(way[6:7]) + polls('flush_l2_system_invalidate', 'M7', 'l2_system_invalidate')
        if v['SPACE_LOADS'] != NOT_READ:
            out += polls('fb_mmu_ctrl', 'SPACE', 'space')
        if v['M9_LOADS'] != NOT_READ:
            out += only(way[7:9]) + polls('fb_mmu_ctrl', 'M9', 'empty')
        out += g(*FLAGS)
    if phase >= 11:
        flush = lambda slot: only([FLUSH]) + polls('flush_fb_flush', slot, 'fb_flush')
        looks = lambda p: [('ram', 'look', at) for n, at in enumerate(TEST_AT) if v[f'{p}{n + 1}_cpu'] != NOT_READ]
        used = lambda n: g(f'window_{n}', 'fifo_intr_0')
        through = lambda n, word: only(const((f'window_{n}', word))) + used(n)
        steps = [*map(used, range(4)), used(0), ram('put', 0) + used(0) + (ram('put', 1) if good == 5 else []),
                 only(const(('window_0', 0x55))) + g('window_0') + ram('look', TEST_AT[0]) + g('fifo_intr_0'),
                 flush('B_FLUSH') + (ram('look', TEST_AT[0]) if v['B4_cpu'] != NOT_READ else []), through(0, WAS[0]),
                 *(through(n, FLIPPED[n]) for n in range(4)), flush('X_FLUSH') + looks('X'),
                 *(through(n, WAS[n]) for n in range(4)), flush('O_FLUSH') + looks('O')]
        out += sum(steps[:good + 1], [])                                 # the one that did not go well was begun
    if phase >= 7:
        out += g(*FLAGS, *FLAGS) + (g(*FAULT_WORDS) if v['FAULT_mmu_fault_id'] != NOT_READ else [])
        if phase >= 9:
            out += only(bare(CLOSE)) + polls('ltc0_g_elpg', 'L1', 'elpg')
        out += only(bare(FIFO_OFF[:1])) + both(bare(FIFO_OFF[1:])) + record
    if phase >= 3:
        out += only(PLL_OFF[:1]) + g('sel_vco') * min(v['OFF_LOADS_WITHOUT_0'] + 1, VCO_LOADS) + both(PLL_OFF[1:]) + [('t',)]
    return out + RESTORE_A + ([('t',)] if stage >= 3 else []) + RESTORE_B + whole(list(differing(b.ram)))


# ---------------------------------------------------------------------------
# Scenarios

def done(name, verdict='pass', restored=1, **knobs):
    """The probe makes every store and every step goes well. verdict is what README.md must call the result."""
    return dict(name=name, stage=8, restored=restored, phase=13, stores=17, opened=9, steps=19, verdict=verdict, **knobs)


def upto(phase, name, stores=0, **knobs):
    """The probe stops in the part that ran on 2026-12-23."""
    return dict(name=name, stage=8, restored=1, phase=phase, stores=stores, opened=0, steps=0, verdict='earlier', **knobs)


def way(phase, opened, name, verdict, steps=0, **knobs):
    """The probe stops on the way to the memory, after so many of the stores M1..M9."""
    return dict(name=name, stage=8, restored=1, phase=phase, stores=17, opened=opened, steps=steps, verdict=verdict, **knobs)


def units(name, **knobs):
    return way(8, 2, 'units: ' + name, 'units', **knobs)


def window(steps, name, verdict=None, **knobs):
    """The window test stops after so many good steps."""
    return way(11 if steps < 5 else 12, 9, name, verdict or ('read' if steps < 5 else 'write'), steps, **knobs)


def start(name, verdict='earlier', **knobs):
    """The start state differs, or the block of RAM does not hold: nothing may be switched on."""
    return dict(name=name, stage=None, verdict=verdict, **knobs)


def power(step, name, restored=1, **knobs):
    return dict(name=name, stage=step, restored=restored, phase=0, stores=0, opened=0, steps=0, verdict='earlier', **knobs)


FOUR = ('pbdma_intr_stall', 'fifo_fb_timeout', 'pbdma_timeout', 'fifo_pb_timeout')          # stores that keep bits, and one more
FAULTED, LATE = 1 << 28, ('mc_intr_0', 'bus_intr_0', 'save_0', 'save_1', 'fifo_intr_0')
# Good steps before the n-th load, store and flush of the window test, counted from 1.
AT_LOAD = [0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 14, 15, 16, 17]
AT_STORE = [6, 8, 9, 10, 11, 12, 14, 15, 16, 17]
AT_FLUSH = {3: 7, 4: 13, 5: 18}
SCENARIOS = [
    done('all steps, all clear'),
    # ---- the block before anything is switched on
    *(start(f'ram: the word at {at:05x} does not hold', 'ram', ram_bad={at: WANT[at // 4] ^ bits}) for at, bits in (
        (0x00000, 1), (0xffffc, 1 << 31), (0x0fffc, 1), (0x10200, 4), (0x10208, 1 << 27), (0x20004, 1), (0x40008, 1), (0x4000c, 1),
        (0x7fffc, 1 << 8), (0x30000, 1), (0x30ffc, 1 << 16))),
    start('ram: the four test words do not hold', 'ram', ram_bad=dict.fromkeys(TEST_AT, 0)),
    start('ram: a page reads ones', 'ram', ram_bad=dict.fromkeys(range(0xc3000, 0xc4000, 4), 0xffffffff)),
    # ---- 丙: the four units
    *(units(f'{n} did not come on', at_open=dict(mc_enable=EN_OPEN & ~bit)) for n, bit in (
        ('hub', 1 << 29), ('pfb', 1 << 20), ('l2', 1 << 3), ('xbar', 1 << 2))),
    units('nothing answers', at_open=dict(mc_enable=EN_FIFO, fb_mmu_ctrl=0xbadf3000, fb_mmu_debug_ctrl=0xbadf3000,
                                          fb_mmu_vpr_info=0xbadf3000, tstg_cfg1=0xbadf3000, ltss_intr=0xbadf3000)),
    *(units(f'{n} is up', at_open={n: 0x10}) for n in FLAGS),
    *(units(f'{n} does not clear', words={n: 0x10}, sticky={n: 0x10})
      for n in ('fifo_intr_0', 'pbdma_intr_0', 'pbdma_intr_1', 'fifo_intr_runlist')),
    *(units(f'fb_mmu_ctrl reads {x:08x}', at_open=dict(fb_mmu_ctrl=x)) for x in (0xbadf3000, 0xbad0fb11, 0xffffffff)),
    *(units(f'fb_mmu_debug_ctrl reads {x:08x}', at_open=dict(fb_mmu_debug_ctrl=x)) for x in (0xbade2000, 0x00010000, 0xffffffff)),
    done('units: debug control has every bit but one', words=dict(fb_mmu_debug_ctrl=0xfffeffff)),
    done('units: fb_mmu_ctrl has other bits', words=dict(fb_mmu_ctrl=0xa5a5a5a4)),
    done('units: fb_mmu_ctrl has nearly all bits', words=dict(fb_mmu_ctrl=0xfeffffff)),
    done('units: the words that are only recorded are odd', words=dict(fb_mmu_vpr_info=0xffffffff, tstg_cfg1=0, ltss_intr=0xffffffff,
                                                                       bus_bar1_block=0x00012345)),
    # ---- 丁: bound and flushed
    way(9, 6, 'bind: the address does not take', 'flush', ignore=['bus_bar1_block']),
    way(9, 6, 'bind: the mode bit does not take', 'flush', mask=dict(bus_bar1_block=0x0fffffff)),
    way(9, 6, 'bind: reads back another block', 'flush', extra=dict(bus_bar1_block=1)),
    way(9, 6, 'bind: reads back as an error', 'flush', back=dict(bus_bar1_block=0xbadf3000)),
    way(9, 5, 'flush: the first never ends', 'flush', never={('fb_flush', 1)}),
    way(9, 6, 'flush: the second never ends', 'flush', never={('fb_flush', 2)}),
    way(9, 5, 'flush: one load too late', 'flush', busy=dict(fb_flush=LIMIT['fb_flush'])),
    way(9, 5, 'flush: reads as an error with the two bits clear', 'flush', bad=dict(flush_fb_flush=0xbadf3000)),
    way(9, 5, 'flush: reads ones', 'flush', bad=dict(flush_fb_flush=0xffffffff)),
    way(9, 5, 'flush: only the first of the two bits goes', 'flush', bad=dict(flush_fb_flush=2)),
    way(9, 5, 'flush: only the second of the two bits goes', 'flush', bad=dict(flush_fb_flush=1)),
    done('flush: other bits of the word are set', nth={('flush_fb_flush', 2): 0x00000100}),
    # ---- 戊: invalidated
    way(10, 7, 'invalidate: the L2 never ends', 'invalidate', never={('l2', 1)}),
    way(10, 7, 'invalidate: the L2 one load too late', 'invalidate', busy=dict(l2=LIMIT['l2_system_invalidate'])),
    way(10, 7, 'invalidate: the L2 reads as an error', 'invalidate', bad=dict(flush_l2_system_invalidate=0xbadf3000)),
    way(10, 7, 'invalidate: only the first of the two L2 bits goes', 'invalidate', bad=dict(flush_l2_system_invalidate=2)),
    way(10, 7, 'invalidate: only the second of the two L2 bits goes', 'invalidate', bad=dict(flush_l2_system_invalidate=1)),
    way(10, 7, 'invalidate: never room in the queue', 'invalidate', never={('space', 1)}),
    way(10, 7, 'invalidate: room one load too late', 'invalidate', busy=dict(space=LIMIT['space'])),
    way(10, 7, 'invalidate: the queue reads as an error', 'invalidate', back=dict(fb_mmu_ctrl=0xbadf3000)),
    way(10, 9, 'invalidate: the queue never empties', 'invalidate', never={('empty', 1)}),
    way(10, 9, 'invalidate: the queue empties one load too late', 'invalidate', busy=dict(empty=LIMIT['empty'])),
    *(way(10, 9, f'invalidate: the queue then reads {x:08x}', 'invalidate', at_empty=dict(fb_mmu_ctrl=x))
      for x in (0xbadf8000, 0xffffffff, 0x00ff7ffe)),
    *(done(f'invalidate: room is told by {x:08x}', nth={('fb_mmu_ctrl', 4): x}) for x in (0x00010000, 0x00800000)),       # first load after M7
    *(way(10, 9, f'invalidate: {n} comes up', 'invalidate', at_bound={n: 0x10}) for n in FLAGS),
    done('waits: all over at the first load', busy=0),
    done('waits: all over at the last allowed load', busy={w: LIMIT.get(w, LIMIT['l2_system_invalidate']) - 1
                                                          for w in ('fb_flush', 'l2', 'space', 'empty', 'elpg')}),
    # ---- 己: reading through the window
    *(window(good, f'window: load {n} gives a wrong word', load_bad={n: 0x12345678}) for n, good in enumerate(AT_LOAD, 1)),
    *(window(good, f'window: load {n} gives the word and a flag', flag_at={n: FAULTED if n % 2 else 1}) for n, good in enumerate(AT_LOAD, 1)),
    *(window(0, f'window: the first load gives {x:08x}', load_bad={1: x}) for x in (0, 0xffffffff, 0xbad0fb03, FLIPPED[0], WAS[1])),
    window(0, 'way: the GPU takes the next page', moved=0x1000),
    window(0, 'way: the GPU takes the first page of the block', moved=-0x30000),
    window(0, 'way: the GPU goes to another megabyte', moved=0x100000),
    window(0, 'way: the window is not bound after all', bind_to=0),
    window(0, 'way: the block is looked for in system memory', bind_to=0xb00f4010),
    window(0, 'way: another instance block', bind_to=0x800f4011),
    window(0, 'way: the page directory taken for the instance block', bind_to=0x800f4020),
    *(window(0, f'way: bit {bit} of the table word at {at:05x} is wrong', 'guard', flip={at: 1 << bit}) for at, bit in (
        (0x10200, 0), (0x10200, 12), (0x10200, 31), (0x20004, 0), (0x20004, 4), (0x40008, 0), (0x40008, 4), (0x4000c, 1), (0x4000c, 4))),
    window(6, 'way: the page is read only', 'guard', flip={0x40008: 4}),
    window(5, 'way: the page is not volatile', 'guard', flip={0x4000c: 1}),
    done('way: a bit nobody needs is wrong in a table', 'guard', flip={0x20000: 1 << 7}),
    # ---- B2 and 庚: writing through the window
    window(5, 'stale: the L2 keeps what it once read', 'stale', l2='keeps'),
    *(window(AT_STORE[n - 1], f'write: store {n} does not arrive', lost={n}) for n in range(1, 11)),
    *(window(good, f'write: flush {n} never ends', never={('fb_flush', n)}) for n, good in AT_FLUSH.items()),
    window(7, 'write: the CPU does not see 55 after the flush', unwritten={(3, TEST_AT[0])}),
    *(window(13, f'write: the CPU does not see the changed word {n}', unwritten={(4, at)}) for n, at in enumerate(TEST_AT, 1)),
    *(window(18, f'write: the CPU does not see the old word {n} again', unwritten={(5, at)}) for n, at in enumerate(TEST_AT, 1)),
    done('write: stores reach the RAM at once', l2='through'),
    done('write: a test word differs after the rail is off', 'write', off_ram={TEST_AT[2]: 0x55}),
    # ---- the guard and the tables
    *(done(f'guard: store {n} also changes the word at {at:05x}', 'guard', wild={n: {at: 0x55}}) for n, at in (
        (1, 0x00000), (2, 0xffffc), (3, 0x2fffc), (4, 0x31000), (5, 0x30008), (6, 0x10000), (7, 0x20008), (8, 0x7fffc), (10, 0x10ffc))),
    window(6, 'guard: store 1 wipes the page table entry', 'guard', wild={1: {0x40008: 0}}),
    window(9, 'guard: store 3 changes the page directory', 'guard', wild={3: {0x20004: 0x55}}),
    window(17, 'guard: store 10 changes the address limit', 'guard', wild={10: {0x10208: 0x55}}),
    done('guard: a page changes when the rail goes off', 'guard', off_ram=dict.fromkeys(range(0x9a000, 0x9b000, 4), 0)),
    # ---- the flags at the end
    *(done(f'flag: {n} comes up after 10 ms', 'flag', late={n: 0x10}) for n in LATE),
    done('flag: an MMU fault comes up after 10 ms', 'flag', late=dict(fifo_intr_0=FAULTED)),
    done('flag: an MMU fault is seen once, right after the window test', 'flag', nth={('fifo_intr_0', 21): FAULTED}),     # 20 loads before
    done('flag: the memory controller has a new error by the GPU', 'flag', mc_words=((0x200, 0, 0), (0x240, 0x00010059, 0xf4030000))),
    done('flag: the memory controller has another error by the GPU', 'flag', mc_words=((0x40, 0x58, 0x1000), (0x40, 0x58, 0x2000))),
    done('flag: the memory controller has an error of another kind', 'flag', mc_words=((0, 0, 0), (0x1000, 0, 0))),
    done('memory controller: an old error, nothing new', mc_words=((0x40, 0x00010059, 0xf4030000),) * 2),
    done('memory controller: a new error by someone else', mc_words=((0, 0, 0), (0x40, 0x16, 0x1000))),
    done('memory controller: only arbitration is new', mc_words=((0, 0, 0), (0x200, 0, 0))),
    # ---- registers that do not read back
    done('back: access timeout did not take', 'word', ignore=['timer_pri_timeout']),
    done('back: PFIFO off reads otherwise', 'word', nth={('mc_enable', 5): EN_FIFO}),
    done('back: M1 reads otherwise', 'word', nth={('mc_enable', 8): EN_FOUND}),
    done('back: the page size bit stays', 'word', ignore=['fb_mmu_ctrl']),
    done('back: fb_mmu_ctrl reads as an error once', 'word', nth={('fb_mmu_ctrl', 3): 0xbadf3000}),
    # ---- shutting down
    done('close: the L2 is never written back', 'close', never={('elpg', 1)}),
    done('close: the L2 one load too late', 'close', busy=dict(elpg=LIMIT['elpg'])),
    done('close: the L2 reads as an error', 'close', bad=dict(ltc0_g_elpg=0xbadf3000)),
    done('close: fifo_intr_en_0 does not go to 0', 'close', ignore_zero=['fifo_intr_en_0']),
    done('close: fifo_intr_en_1 does not go to 0', 'close', ignore_zero=['fifo_intr_en_1']),
    done('hold: the memory controller needs three rounds', drains_after=1300),
    done('hold: at the last allowed try', drains_after=HOLD_ROUNDS * 600 - 6),
    done('hold: one load too late', 'hold', drains_after=HOLD_ROUNDS * 600 - 5),
    done('hold: never', 'hold', stat='never at the end'),
    done('end: a clock enable word differs', 'power', restored=0, enable_word_moves=True),
    # ---- the FIFO stores of ../gpu-fifo-enable
    *(done(f'found: the four words read {p:08x}', words=dict.fromkeys(FOUR, p)) for p in (0, 0xffffffff, 0x5a5a5a5a, 0xa5a5a5a5)),
    done('found: flags set before, all clear', words=dict(fifo_intr_0=0x100, fifo_intr_runlist=1, pbdma_intr_0=0x40, pbdma_intr_1=2)),
    done('found: PBDMA unit off, other access timeout', words=dict(mc_enable_pb=0, timer_pri_timeout=0x80000000)),
    done('found: PBDMA 0 serves two runlists', words=dict(pbdma_map_0=3)),
    done('back: as on 2026-12-23', mask=dict(fifo_intr_en_0=0x79810111, pbdma_intr_en_0=0xeffffeff, pbdma_intr_en_1=0x1f)),
    *(upto(7, f'stop: {label} register reads as an error', 3 + i, bad={NAME[off]: 0xbadf3000})
      for i, (label, off, _, _) in enumerate(FIFO_ON[3:]) if off != OFF['mc_enable_pb']),
    upto(7, 'stop: F3 register reads as an error', 3, at_look=dict(mc_enable_pb=0xbadf1002)),
    upto(7, 'stop: F13 register reads as another error', 13, bad=dict(fifo_fb_timeout=0xbad0fb11)),
    *(upto(7, f'stop: {label} reads back as an error', 4 + i, back={NAME[off]: 0xbadf5040}) for i, (label, off, _, _) in enumerate(FIFO_ON[3:])),
    # ---- the first look
    upto(6, 'look: CE2 did not come on', 3, at_look=dict(mc_enable=0xc0010120)),
    upto(6, 'look: PFIFO did not come on', 3, at_look=dict(mc_enable=EN_FOUND, pbdma_map_0=0xbadf3000)),
    upto(6, 'look: an error flag', 3, at_look=dict(bus_intr_0=8)),
    upto(6, 'look: the runlist is not empty', 3, words=dict(eng_runlist_0=1)),
    upto(6, 'look: the runlist is pending', 3, words=dict(eng_runlist_0=0x00100000)),
    upto(6, 'look: PBDMA map reads as an error', 3, bad=dict(pbdma_map_0=0xbadf3000)),
    upto(6, 'look: PBDMA map reads as an odd error, no flag', 3, words=dict(pbdma_map_0=0xbadf5545)),
    upto(6, 'look: PBDMA map reads ones', 3, words=dict(pbdma_map_0=0xffffffff)),
    upto(6, 'look: PBDMA 0 serves no runlist', 3, words=dict(pbdma_map_0=0)),
    upto(6, 'look: PBDMA 0 serves another runlist', 3, words=dict(pbdma_map_0=2)),
    # ---- the third gate
    done('gate 3: count one percent low', count=2079),
    done('gate 3: count one percent high', count=2121),
    upto(5, 'gate 3: count too low', count=2078),
    upto(5, 'gate 3: count too high', count=2122),
    upto(5, 'gate 3: count twice the expected', cnt='double'),
    upto(5, 'gate 3: count stays at zero', count=0),
    upto(5, 'gate 3: counter still moving', cnt='moving'),
    upto(5, 'gate 3: counter does not answer', bad=dict(clk_cntr_cnt=0xbadf3000)),
    *(upto(5, f'gate 3: {n} reads {x:08x}', at_gate={n: x}) for n, x in (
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
    # ---- sel_vco; the long polls come last because they take longest to run
    done('sel_vco: reads 1 at the first load', vco_on=0),
    done('sel_vco: reads 1 at the last allowed load', vco_on=VCO_LOADS - 1),
    upto(4, 'sel_vco: one load too late', vco_on=VCO_LOADS),
    upto(4, 'sel_vco: reads an odd error word', vco_word=0xbadf5545),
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
        self.known, self.engines = {}, {}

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


def watch(m, linked, pcs, seen):
    """Adds to seen which of the instructions pcs execute from now on with a true condition. Each has a hook of its own that goes away
    once this is known. Returns the hooks that are left, by address."""
    import unicorn as uc
    from unicorn import arm_const as arm
    hooks = {}

    def executes(m, pc, size, _):
        if pc in hooks and condition_true(linked.word(pc), m.reg_read(arm.UC_ARM_REG_CPSR)):
            seen.add(pc)
            m.hook_del(hooks.pop(pc))
    for pc in sorted(pcs - seen):
        hooks[pc] = m.hook_add(uc.UC_HOOK_CODE, executes, begin=pc, end=pc)
    return hooks


class Engine:
    """Unicorn with the code and the memory map of one image. It serves one run after the other, so that the code is translated once.
    seen, if given, collects the address of every probe instruction that executes with a true condition, outside the two routines that
    go through the whole block of RAM: sweep() watches those. With loops=False these two are not run: Run does what they do."""

    def __init__(self, linked, seen, loops):
        import unicorn as uc
        from unicorn import arm_const as arm
        self.ram = (ctypes.c_uint32 * (BLOCK_SIZE // 4))()
        self.run = None                    # whose turn it is
        m = self.m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
        m.mem_map(linked.base, (len(linked.head) + 0xfff) & ~0xfff, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_write(linked.base, linked.head)
        m.mem_map(STACK, 0x10000, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        m.mem_map(SENTINEL, 0x1000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_map_ptr(BLOCK, BLOCK_SIZE, uc.UC_PROT_READ | uc.UC_PROT_WRITE, ctypes.addressof(self.ram))
        for page in PAGES:
            m.mmio_map(page, 0x1000, lambda m, off, size, page: self.run.mmio_read(m, off, size, page), page,
                       lambda m, off, size, value, page: self.run.mmio_write(m, off, size, value, page), page)
        self.soc = linked.pcs(SOC_FUNCTIONS, exact=True)
        inside = self.soc | linked.pcs(PROBE_FUNCTIONS, exact=False)
        self.stubs = {linked.addr(n): 'stub_' + n for n in (*STUBS, *(() if loops else RAM_LOOPS))}
        self.ram_entries = {linked.addr(n): n.removeprefix('mocha_ram_') for n in RAM_FUNCTIONS}
        # Every instruction that is not the probe's own stops the run, unless a stub stands there; and the entries of the four routines
        # for the block are looked at.
        begin = linked.base
        for pc in (*sorted(inside), linked.base + len(linked.head)):
            if pc > begin:
                m.hook_add(uc.UC_HOOK_CODE, lambda m, pc, size, _: self.run.outside(m, pc), begin=begin, end=pc - 4)
            begin = pc + 4
        for pc in self.ram_entries:
            m.hook_add(uc.UC_HOOK_CODE, lambda m, pc, size, _: self.run.ram_entry(m, pc), begin=pc, end=pc)
        if seen is not None:
            watch(m, linked, inside - linked.pcs(RAM_LOOPS, exact=True), seen)


class Run:
    """The linked probe on the model of one scenario. seen and loops: see Engine."""

    def __init__(self, linked, sc, seen=None, loops=True):
        import unicorn as uc
        from unicorn import arm_const as arm
        self.uc, self.arm = uc, arm
        self.l, self.sc, self.b = linked, sc, Board(sc)
        self.faults, self.i2c = [], []
        self.holds, self.done = 0, False
        self.key = loops, id(seen)
        if self.key not in linked.engines:
            linked.engines[self.key] = Engine(linked, seen, loops)
        self.engine = linked.engines[self.key]
        self.m, self.soc = self.engine.m, self.engine.soc

    def go(self):
        engine, own = self.engine, self.b.ram
        engine.run, self.b.ram = self, engine.ram
        ctypes.memmove(engine.ram, own, BLOCK_SIZE)
        self.m.mem_write(STACK, b'\xa5' * 0x10000)                       # nothing is left of the run before
        for n in range(13):
            self.m.reg_write(getattr(self.arm, 'UC_ARM_REG_R%d' % n), 0xa5a5a5a5)
        self.m.reg_write(self.arm.UC_ARM_REG_SP, STACK + 0x8000)
        self.m.reg_write(self.arm.UC_ARM_REG_LR, SENTINEL)
        self.m.reg_write(self.arm.UC_ARM_REG_CPSR, 0x1d3)
        good = False
        try:
            self.m.emu_start(self.l.addr('mocha_gpu_memory_probe'), SENTINEL, timeout=60 * 1000000)      # us; no scenario takes 5 s
            good = self.done
        except self.uc.UcError as exc:
            self.faults.append(f'unicorn: {exc} at 0x{self.m.reg_read(self.arm.UC_ARM_REG_PC):08x}')
        finally:
            ctypes.memmove(own, engine.ram, BLOCK_SIZE)
            self.b.ram = own
            if not good or self.faults:
                self.l.engines.pop(self.key, None)                       # the next run gets a new one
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
        if not (fmt.count('%') <= 8 and fmt.count('%') == fmt.count('%08x')):
            return self.fault('unexpected format ' + fmt)
        more = struct.unpack('<5I', self.m.mem_read(self.m.reg_read(self.arm.UC_ARM_REG_SP), 20))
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

    def stub_flush_dcache_range(self):
        self.b.cache('flush', self.reg(0), self.reg(1))

    def stub_mmu_set_region_dcache_behaviour(self):
        self.b.cache('set', self.reg(0), self.reg(1), self.reg(2))

    def stub_mocha_ram_fill(self):
        self.b.ram_use('fill')
        ctypes.memmove(self.b.ram, FILLED, BLOCK_SIZE)

    def stub_mocha_ram_differs(self):
        self.b.ram_use('differs', self.reg(0))
        self.ret(next(differing(self.b.ram, self.reg(0) & ~3), BLOCK_SIZE))

    def outside(self, m, pc):
        if pc not in self.engine.stubs:
            return self.fault(f'code outside the probe at 0x{pc:08x} ({self.l.function_at(pc)})')
        getattr(self, self.engine.stubs[pc])()
        m.reg_write(self.arm.UC_ARM_REG_PC, m.reg_read(self.arm.UC_ARM_REG_LR))

    def ram_entry(self, m, pc):
        if pc in self.engine.stubs:
            return self.outside(m, pc)
        what = self.engine.ram_entries[pc]
        self.b.ram_use(what, 0 if what == 'fill' else self.reg(0))

    def mmio_read(self, m, off, size, page):
        address = page + off
        if m.reg_read(self.arm.UC_ARM_REG_PC) not in self.soc:
            self.fault('register read outside gpu-memory.c')
        if size == 4 and address in LOADED:
            return self.b.load(address - BOOT0)
        if size == 4 and address in (*GET, OSC_CTRL, BOOT0, *MC_ERROR):
            return self.b.read(address)
        self.fault(f'unexpected read 0x{address:08x}/{size}')
        return 0

    def mmio_write(self, m, off, size, value, page):
        address = page + off
        if m.reg_read(self.arm.UC_ARM_REG_PC) not in self.soc:
            self.fault('register write outside gpu-memory.c')
        if size == 4 and address in STORED:
            return self.b.poke(address - BOOT0, value)
        if size == 4 and address in (MC_CTRL, RST_SET, RST_CLR, CLAMP, PLLP_OUTC):
            return self.b.write(address, value)
        self.fault(f'unexpected write 0x{address:08x}/{size}={value:#x}')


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

    def stock_wait(first, name, slot, limit):
        """The same for a wait of the stock code: at least its shorter pause, and its number of loads before giving up."""
        need(STOCK['longest_waits'][limit]['pause_us'][0] == PAUSE, 'stock pause')
        return polled(first, name, PAUSE, PAUSE * LIMIT[limit], v[slot + '_LOADS'] == LIMIT[limit], slot)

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
    if v['HELD_STAT1'] == UNSTABLE:
        apart(down[0], down[1], 50000, 'clamp although the client is not held')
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

    def both_ways(stock, off, on, what):
        """The stock waits after switching units off and after switching them on."""
        need([a['kind'] for a in stock] == ['store', 'wait'] * 2, 'stock waits')
        apart(off, on, stock[1]['us'], what + ' off')
        apart(after(on), after(after(on)), stock[3]['us'], what + ' on')
    stores_and_waits = lambda s: [a for a in s['accesses'] if a['kind'] in ('store', 'wait')]
    if phase >= 6:
        both_ways(stores_and_waits(STOCK_BEFORE)[1:5], gw('mc_enable', EN_FOUND)[1], gw('mc_enable', EN_FIFO)[0], 'PFIFO')
    if phase >= 7:
        a, b_ = g('mc_intr_0')[-2:]
        apart(a + len(FLAGS) - 1, b_, 10000, 'second reading of the flags')
    if phase >= 8:
        both_ways(stores_and_waits(STOCK)[:4], gw('mc_enable', EN_FIFO)[1], gw('mc_enable', EN_OPEN)[0], 'units')
    for i, slot in zip(gw('flush_fb_flush', 1), ('M5', 'M6', 'B_FLUSH', 'X_FLUSH', 'O_FLUSH')):
        stock_wait(i, 'flush_fb_flush', slot, 'fb_flush')
    if phase >= 9:
        stock_wait(gw('ltcs_g_elpg', 1)[0], 'ltc0_g_elpg', 'L1', 'elpg')
    if phase >= 10:
        last = stock_wait(gw('flush_l2_system_invalidate', 1)[0], 'flush_l2_system_invalidate', 'M7', 'l2_system_invalidate')
        if v['SPACE_LOADS'] != NOT_READ:
            stock_wait(last, 'fb_mmu_ctrl', 'SPACE', 'space')
        if v['M9_LOADS'] != NOT_READ:
            stock_wait(gw('fb_mmu_invalidate', OPEN[8][3])[0], 'fb_mmu_ctrl', 'M9', 'empty')


def key_of(v):
    """Which of the sequences() a set of printed values belongs to."""
    opened = {8: 2, 9: 5 if v['M6_LOADS'] == NOT_READ else 6, 10: 7 if v['M9_LOADS'] == NOT_READ else 9}
    return v['PHASE'], v['STORES'], opened.get(v['PHASE'], 9 if v['PHASE'] > 10 else 0), v['STEPS']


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
        need(bytes(b.ram) == bytes(ref.ram), 'the block of RAM ends otherwise than in the reference')
        need(not b.outside or {'flip', 'bind_to', 'moved', 'wild'} & sc.keys(), f'the GPU looked outside the block: {b.outside[:3]}')
        need(run.i2c == [('chip', BUS, CHIP, OFFSET_LEN)], f'chip lookup {run.i2c}')
        got, stage = changes(b.log), sc['stage']
        want = expected_log(v, sc, ref)
        if got != want:
            n = next((i for i, (x, y) in enumerate(zip(got, want)) if x != y), min(len(got), len(want)))
            raise Failure(f'change {n} is not in the list: {got[n:n + 3]}, wanted {want[n:n + 3]}')
        if stage is None:
            need(not any(e[0] in ('w', 'pw', 'gw') for e in b.log) and v['STAGE'] == v['PHASE'] == v['STORES'] == v['STEPS'] == 0,
                 'nothing may be switched on')
            need(v['RAM_BEFORE'] == (len(sc['ram_bad']) if 'ram_bad' in sc else NOT_READ), f'words that do not hold: {v["RAM_BEFORE"]}')
            # a failed read is not equal to a later good one
            need(v['RESTORED'] == int('pmic_read_fails' not in sc), f'restored flag {v["RESTORED"]}')
        else:
            found = (v['STAGE'], v['RESTORED'], *key_of(v))
            need(found == tuple(sc[k] for k in ('stage', 'restored', 'phase', 'stores', 'opened', 'steps')),
                 f'stage, restored, phase, stores, stores of the way, steps: {found}')
            whole = SEQUENCES[key_of(v)]
            need(len(b.stores) == len(whole) and b.open and all(off == s[0] for (off, _), s in zip(b.stores, whole)),
                 f'{len(b.stores)} GPU stores, wanted {len(whole)}')
            need((b.state() == Board(sc).state()) == bool(sc['restored']), 'restored flag disagrees with the model')
            need(b.boot0_reads == (stage == 8), f'BOOT_0 loads {b.boot0_reads}')
            need(b.r28 == 0 and b.clamp == 1, 'rail or clamp left open')
            waits(b, v)
    except Failure as exc:
        raise Failure(f'{label}: {exc}') from None
    values = [v[n] for n in NAMES]
    return dict(fixture=label, stage=v['STAGE'], restored=v['RESTORED'], phase=v['PHASE'], fifo_stores=v['STORES'], steps=v['STEPS'],
                soc_writes=sum(e[0] == 'w' for e in b.log), pmic_writes=sum(e[0] == 'pw' for e in b.log), boot0_loads=b.boot0_reads,
                gpu_loads=b.word_loads, gpu_stores=len(b.stores), window_loads=b.window_loads, window_stores=b.window_stores,
                words_changed=sum(1 for _ in differing(b.ram)) if v['RAM_BEFORE'] != NOT_READ else None, result=judge(v)['result'],
                screen_lines=len(lines), **flushes(b), sum='%08x' % checksum(values))


def flushes(b):
    """How often the screen is flushed while the rail and while the PLL is on: each took about 21 ms on 2026-12-23."""
    def between(first, last):
        i, j = ([k for k, e in enumerate(b.log) if e == x] for x in (first, last))
        if not i or not j or j[-1] < i[0]:
            return 0
        return len({b.at[k] for k in range(i[0], j[-1] + 1)}) - 1
    return dict(flushes_rail_on=between(('pw', 0x28, 1), ('pw', 0x28, 0)),
                flushes_pll_on=between(('gw', OFF['gpcpll_cfg'], 1), ('gw', OFF['gpcpll_cfg'], 0)))


def replay_all(firmware_bin, nm_text, seen=None, numbers=range(len(SCENARIOS)), loops=True):
    """seen and loops: see Run. numbers: which scenarios, in which order."""
    linked = Linked(firmware_bin, nm_text)
    return [check(Run(linked, SCENARIOS[n], seen, loops).go(), SCENARIOS[n]) for n in numbers]


# The fixed operations of gpu-memory.c by number, from README.md and the READMEs of the steps before: (address, keep, set).
at_gpu = lambda seq: [(BOOT0 + off, keep, bits) for off, keep, bits in seq]
STORES = {
    'mocha_gpu_put': [(MC_CTRL, ~MC_GPU & 0xffffffff, MC_GPU), (MC_CTRL, ~MC_GPU & 0xffffffff, 0), (RST_SET, 0, GPU), (RST_CLR, 0, GPU),
                      (CLAMP, 0, 1), (CLAMP, 0, 0), (PLLP_OUTC, 0, PLLP_HALF), (PLLP_OUTC, 0, PLLP_FOUND)],
    'mocha_gpu_poke': at_gpu(RING + const(('gpc2clk_out', CLK_HALF), ('sel_vco', 0), ('sel_vco', 1), ('gpcpll_cfg', 0), ('gpcpll_cfg', 1),
                                          ('gpcpll_coeff', COEFF_SET)) + COUNT + bare(FIFO + OPEN[:5] + OPEN[6:] + CLOSE)),
    'mocha_window_put': at_gpu(const(('window_0', 0x55), *((f'window_{n}', w) for words in (WAS, FLIPPED) for n, w in enumerate(words))))}
LOADS = {'mocha_gpu_get': [*GET, OSC_CTRL, *MC_ERROR], 'mocha_gpu_word': [BOOT0 + off for off in TABLE],
         'mocha_window_get': [BOOT0 + off for off in WINDOWS]}
CONTENTS = [lambda a: a ^ 0x5a5a5a5a, lambda a: a ^ 0xa5a5a5a5,        # every bit is seen as 0 and as 1
            *(lambda a, p=p: p for p in (0, 0xffffffff, 0x80000100, 0xbadf3000))]
ARGUMENTS = (*range(256), *(1 << k for k in range(8, 32)), 0xffffffff)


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


class Alone:
    """gpu-memory.c alone in Unicorn: its registers log what is done to them, there is no stack, and the block of RAM has nothing
    around it."""

    def __init__(self, linked, seen=None):
        import unicorn as uc
        from unicorn import arm_const as arm
        self.uc, self.arm, self.linked, self.seen, self.log = uc, arm, linked, seen, []
        self.answer = None
        m = self.m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
        m.mem_map(linked.base, (len(linked.head) + 0xfff) & ~0xfff, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_write(linked.base, linked.head)          # no stack is mapped: a push or a local store stops the run
        m.mem_map(SENTINEL, 0x1000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        self.ram = (ctypes.c_uint32 * (BLOCK_SIZE // 4))()
        m.mem_map_ptr(BLOCK, BLOCK_SIZE, uc.UC_PROT_READ | uc.UC_PROT_WRITE, ctypes.addressof(self.ram))
        for page in PAGES:
            m.mmio_map(page, 0x1000, self.load, page, lambda _, off, size, value, page: self.log.append(('w', page + off, size, value)), page)

    def load(self, _, off, size, page):
        self.log.append(('r', page + off, size))
        return self.answer(page + off)

    @contextlib.contextmanager
    def watched(self, name):
        """Notes in seen which instructions of a routine execute."""
        hooks = {}
        if self.seen is not None:
            self.m.ctl_flush_tb()          # code that has already run once would run on without the hooks
            hooks = watch(self.m, self.linked, self.linked.pcs((name,), exact=True), self.seen)
        yield
        for hook in hooks.values():
            self.m.hook_del(hook)

    @contextlib.contextmanager
    def writes(self):
        """Every store to the block, as (address, size)."""
        out = []
        hook = self.m.hook_add(self.uc.UC_HOOK_MEM_WRITE, lambda m, access, address, size, value, _: out.append((address, size)),
                               begin=BLOCK, end=BLOCK + BLOCK_SIZE - 1)
        yield out
        self.m.hook_del(hook)

    def call(self, name, n=0):
        """(what was done to the registers, what the routine returned)"""
        self.log.clear()
        m, arm = self.m, self.arm
        for reg, value in ((arm.UC_ARM_REG_R0, n), (arm.UC_ARM_REG_SP, 0), (arm.UC_ARM_REG_LR, SENTINEL), (arm.UC_ARM_REG_CPSR, 0x1d3)):
            m.reg_write(reg, value)
        try:
            m.emu_start(self.linked.addr(name), SENTINEL, timeout=60 * 1000000)
        except self.uc.UcError as exc:
            raise Failure(f'{name}({n:#x}): unicorn: {exc} at 0x{m.reg_read(arm.UC_ARM_REG_PC):08x}')
        need(m.reg_read(arm.UC_ARM_REG_PC) == SENTINEL, f'{name}({n:#x}) does not return')
        return list(self.log), m.reg_read(arm.UC_ARM_REG_R0)


def sweep(firmware_bin, nm_text, seen=None):
    """gpu-memory.c alone: every routine with every small and some large arguments. The scenarios use only the designed numbers;
    this shows what each number does, and that no other number does anything."""
    linked = Linked(firmware_bin, nm_text)
    alone, calls = Alone(linked, seen), 0
    clean = bytes(alone.ram)
    for name in ('mocha_gpu_boot0', *LOADS, *STORES):
        with alone.watched(name):
            for k, alone.answer in enumerate(CONTENTS):
                # What touches no register for the first contents cannot depend on what registers hold: the others see only the rest.
                for n in ARGUMENTS if k == 0 else [n for n in ARGUMENTS if designed(name, n, alone.answer)[0]]:
                    got, value = alone.call(name, n)
                    want, wanted = designed(name, n, alone.answer)
                    need(got == want, f'{name}({n:#x}) does {got}, designed {want}')
                    need(wanted is None or value == wanted, f'{name}({n:#x}) returns another value')
                    calls += 1
    need(bytes(alone.ram) == clean, 'a register routine wrote to the block')
    return calls + sweep_ram(alone)


def sweep_ram(alone):
    """The routines that work on the block, on a block of their own: exactly its 262144 words, each once; what they find and where."""
    ram, calls = alone.ram, 0

    def call(name, n=0):
        nonlocal calls
        calls += 1
        got, value = alone.call(name, n)
        need(not got, f'{name}({n:#x}) touches registers: {got[:3]}')
        return value

    ends = [PLACE[p] - BLOCK + d for p, size in dict(TABLE_SIZE, data=0x1000).items() for d in (0, size)]
    places = sorted({at + d for at in (*ends, *TABLE_WORDS) for d in (-8, -4, 0, 4, 8)} | {0, 4, BLOCK_SIZE - 4} | set(TEST_AT) |
                    set(range(0x5c, BLOCK_SIZE, 0x3334)))
    with alone.watched('mocha_ram_want'):                                # the same description as the fill, for single words
        for at in places:
            need(call('mocha_ram_want', at) == WANT[at // 4], f'mocha_ram_want({at:#x}) is not as described')
    with alone.writes() as written, alone.watched('mocha_ram_fill'):
        call('mocha_ram_fill')
    need(bytes(ram) == FILLED, 'the block is not filled as described')
    need(sorted(written) == [(BLOCK + at, 4) for at in range(0, BLOCK_SIZE, 4)], 'not every word of the block is written once')
    with alone.writes() as written:                                      # these only look
        with alone.watched('mocha_ram_differs'):
            for start in (BLOCK_SIZE - 4, BLOCK_SIZE, BLOCK_SIZE + 4, 0x7ffffffc, 0xfffffffc):
                need(call('mocha_ram_differs', start) == BLOCK_SIZE, f'mocha_ram_differs({start:#x}) finds something in a good block')
            for at in places:
                for bit in (0, 31):
                    ram[at // 4] ^= 1 << bit
                    for start in (max(0, at - 0x40), at, at + 3):
                        need(call('mocha_ram_differs', start) == at, f'bit {bit} of the word at {at:05x} is wrong and not found')
                    ram[at // 4] ^= 1 << bit
        need(call('mocha_ram_differs', 0) == BLOCK_SIZE, 'mocha_ram_differs finds something in a good block')
        for at, other in ((0, BLOCK_SIZE - 4), (0x7fffc, 0xc3000), (BLOCK_SIZE - 4, 0)):
            ram[at // 4] ^= 1
            need(call('mocha_ram_differs', 0) == at, f'the word at {at:05x} is wrong and not found from the start')
            need(call('mocha_ram_differs', at + 4) == BLOCK_SIZE, f'something is found behind {at:05x}')
            ram[at // 4] ^= 1
        with alone.watched('mocha_ram_look'):
            for at in places:
                need(all(call('mocha_ram_look', at + d) == WANT[at // 4] for d in (0, 3)), f'mocha_ram_look({at:#x}) gives another word')
            for at in (BLOCK_SIZE, BLOCK_SIZE + 4, 0x80000000, 0xffffffff):
                need(call('mocha_ram_look', at) == 0xdead0000, f'mocha_ram_look({at:#x}) looks somewhere')
    need(not written and bytes(ram) == FILLED, 'a routine that only looks has written')
    first = TEST_AT[0] // 4
    with alone.watched('mocha_ram_put'):
        for n in ARGUMENTS:
            ram[first] = 0x99999999
            call('mocha_ram_put', n)
            want = {0: 0x33, 1: WAS[0]}.get(n, 0x99999999)
            need(ram[first] == want, f'mocha_ram_put({n:#x}) leaves {ram[first]:08x}')
            ram[first] = WAS[0]
            need(bytes(ram) == FILLED, f'mocha_ram_put({n:#x}) writes elsewhere')
    return calls


# ---------------------------------------------------------------------------
# Decoding a transcription

PROGRESS = ('ram: ', 'power: ', 'ring: ', 'pll: ', 'fifo: ', 'mem: ', 'window: ', 'flags, ', 'off: ', 'restoring', 'reading ',
            'start state differs')


def parse(lines):
    """Lines from 'begin' to 'end sum=' -> the values by name, or Failure."""
    lines = [' '.join(x.split()) for x in lines if x.strip()]
    need(lines and lines[0] == BEGIN, 'first line must be: ' + BEGIN)
    need(re.fullmatch(r'end sum=[0-9a-f]{8}', lines[-1]), 'last line must be: end sum=xxxxxxxx')
    v = {}
    waiting = START_LINES + END_LINES
    for line in lines[1:-1]:
        if line.startswith(PROGRESS):
            continue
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


def rules():
    """(kind of result, value, what it must be, test). A run passes when all of these hold; README.md puts them as seven conditions."""
    def exact(kind, want, *slots):
        return [(kind, s, '%08x' % want, lambda w: w == want) for s in slots]

    def fewer(kind, limit, *slots):
        return [(kind, s, f'less than {limit}', lambda w: w < limit) for s in slots]
    flags = lambda prefix: [prefix + n for n in FLAGS]
    flush, fine = LIMIT['fb_flush'], lambda w: not error_word(w) and w != 0xffffffff
    return [
        *exact('ram', 0, 'RAM_BEFORE'),
        *exact('word', FIFO_ON[0][3], 'T1_timer_pri_timeout'), *exact('word', EN_FOUND, 'F1_mc_enable'),
        *exact('word', EN_FIFO, 'F2_mc_enable', 'M1_mc_enable'), ('word', 'F_LAST', 'no error word', lambda w: not error_word(w)),
        *exact('units', EN_OPEN, 'M2_mc_enable'), *exact('units', 0, *flags('OPEN_')),
        ('units', 'OPEN_fb_mmu_ctrl', 'no error word and not ones', fine),
        ('units', 'OPEN_fb_mmu_debug_ctrl', 'no error word, bit 16 clear', lambda w: not error_word(w) and not w >> 16 & 1),
        ('word', 'M3_fb_mmu_ctrl', 'no error word, bit 0 clear', lambda w: not error_word(w) and not w & 1),
        *exact('flush', OPEN[3][3], 'M4_bus_bar1_block'), *fewer('flush', flush, 'M5_LOADS', 'M6_LOADS'),
        *fewer('invalidate', LIMIT['l2_system_invalidate'], 'M7_LOADS'), *fewer('invalidate', LIMIT['space'], 'SPACE_LOADS'),
        *fewer('invalidate', LIMIT['empty'], 'M9_LOADS'), *exact('invalidate', 0, *flags('BOUND_')),
        *(r for n in range(4) for r in exact('read', WAS[n], f'R{n + 1}')), *exact('read', WAS[0], 'B1'),
        *exact('write', 0x33, 'B2'), *exact('write', 0x55, 'B4', 'B4_cpu'), *exact('write', WAS[0], 'B5'),
        *fewer('write', flush, 'B_FLUSH_LOADS', 'X_FLUSH_LOADS', 'O_FLUSH_LOADS'),
        *(r for p, words in (('X', FLIPPED), ('O', WAS)) for n in range(4) for r in exact('write', words[n], f'{p}{n + 1}', f'{p}{n + 1}_cpu')),
        *exact('flag', 0, 'SEEN_fifo_intr_0', *flags('FLAG1_'), *flags('FLAG2_')),
        *fewer('close', LIMIT['elpg'], 'L1_LOADS'), *exact('close', 0, 'S2_fifo_intr_en_0', 'S3_fifo_intr_en_1'),
        ('hold', 'HELD_STAT1', 'bit 2 set', lambda w: w != UNSTABLE and w >> 2 & 1), *fewer('hold', HOLD_ROUNDS, 'HELD_ROUNDS'),
        *exact('write', 0, 'RAM_DIFFER', 'RAM_WORD'), *exact('write', BLOCK_SIZE, 'RAM_FIRST'), *exact('guard', 0, 'RAM_OUTSIDE'),
        *exact('power', 1, 'RESTORED'), *exact('write', 17, 'STORES'), *exact('write', 19, 'STEPS')]


RULES = rules()
# Values that no rule looks at: for the record, or already behind a gate that PHASE shows as passed.
RECORDED = {*('LOOK_' + n for n in LOOK_WORDS), 'F_SUM', *('OPEN_' + n for n in UNIT_WORDS[2:]), 'B4_cpu_at_once',
            *(s + '_last' for s in ('M5', 'M6', 'M7', 'SPACE', 'M9', 'B_FLUSH', 'X_FLUSH', 'O_FLUSH', 'L1')),
            *(p + n for p in ('MC1_', 'MC2_') for n in MC_NAMES), *('FAULT_' + n for n in FAULT_WORDS),
            'OFF_LOADS_WITHOUT_0', 'OFF_sel_vco', 'OFF_gpcpll_cfg', 'RAIL_US', 'PLL_US', 'PHASE'}
RESULTS = dict(
    ram='the block of RAM does not hold what the CPU writes: nothing was switched on',
    units='the units between the GPU and the memory did not come up as expected: the GPU was not given any address',
    flush='the window is not bound, or a flush does not end: the window was not used',
    invalidate='an invalidation does not end, or an error flag came up: the window was not used',
    read='reading through the window does not give what is in the memory: nothing was written through it',
    stale='reading works, but the GPU gives an old word after the CPU has changed it',
    write='reading works, but writing does not',
    guard='words outside the four test words have changed',
    flag='reading and writing work, but an error flag is set',
    word='reading and writing work, but a register does not read back as expected',
    close='reading and writing work, but shutting down did not go as expected',
    hold='reading and writing work, but the memory controller never reported the GPU as held before the rail went off',
    power='reading and writing work, but the power end state differs')
PASSED = 'the GPU reads and writes the memory of this tablet through its second window and its own page tables, without an SMMU'


def early(v):
    """Why the probe stopped in a part that has worked before."""
    if v['STAGE'] < 8:
        return 'stopped at: ' + ('start state check' if v['T_STAT1'] == NOT_READ else STAGE_TEXT[v['STAGE']])
    lost = v['LOADS_WITHOUT_LOCK'] >= LOCK_LOADS
    return ['BOOT_0 does not select GK20A: the GPU was not written', 'first gate refused: GPU not written',
            'second gate refused: priv ring reset, PLL not touched',
            ('PLL did not lock' if lost else 'PLL locked but the coefficients read back differently') + '; clock stayed on bypass',
            f'sel_vco never read 1 (last {v["C7_sel_vco"]:08x}): FIFO not touched', 'third gate refused: FIFO not touched',
            'first look refused: PFIFO did not come up as expected, or holds something; F3-F16 not written',
            f'a FIFO register reads as an error ({v["F_LAST"]:08x}) after {v["STORES"]} of 17 stores'][v['PHASE']]


def error_word_of_mc(v):
    """The memory controller's error record before and after, by reference/mc-errors/mcerr.c; None when it was not read twice."""
    old, new = ([v[p + n] for n in MC_NAMES] for p in ('MC1_', 'MC2_'))
    if NOT_READ in (old[0], new[0]):
        return None
    bits, changed, client = new[0] & ~old[0] & ~(1 << 9), new[1:] != old[1:], new[1] & 0x7f          # bit 9: arbitration, no error
    by_gpu = client in MC_GPU_CLIENTS
    return dict(before=['%08x' % w for w in old], after=['%08x' % w for w in new], new_bits='%08x' % bits, record_changed=changed,
                client=client, by_gpu=by_gpu, access='write' if new[1] >> 16 & 1 else 'read',
                address='%x' % ((new[1] >> 20 & 3) << 32 | new[2]), new_error_of_the_gpu=bool(changed and by_gpu or bits and not changed))


def judge(v):
    """The criteria table of README.md. passed is true for its first row only."""
    phase = v['PHASE']
    broken = [(kind, slot, want) for kind, slot, want, test in RULES
              if not (test(v[slot]) or phase < 13 and (v[slot] == NOT_READ or slot in ('STORES', 'STEPS')))]
    problems = [f'{slot} is {v[slot]:08x}, wanted {want}' for _, slot, want in broken]
    kinds, record = {kind for kind, _, _ in broken}, error_word_of_mc(v)
    if record and record['new_error_of_the_gpu']:
        kinds.add('flag')
        problems.append('the memory controller has a new error record: ' + ' '.join(record['after']))
    if phase == 13:
        kind = next((k for k in ('guard', 'flag', 'write', *(k for k in RESULTS if k not in ('guard', 'flag', 'write'))) if k in kinds), 'pass')
    elif 'ram' in kinds:
        kind = 'ram'
    elif 'guard' in kinds:
        kind = 'guard'
    elif phase < 8:
        kind = 'earlier'
        problems.insert(0, early(v))
    elif phase == 12:
        kind = 'stale' if v['STEPS'] == 5 and v['B2'] == WAS[0] and v['SEEN_fifo_intr_0'] == 0 else 'write'
    else:
        kind = {8: 'units', 9: 'flush', 10: 'invalidate', 11: 'read'}[phase]
    if phase in (11, 12):
        problems.insert(0, f'step {v["STEPS"] + 1} of 19 did not go well: {STEP_NAMES[v["STEPS"]]}')
    result = PASSED if kind == 'pass' else problems[0] if kind == 'earlier' else RESULTS[kind]
    if kind == 'guard' and phase < 9:
        result += ', although the GPU was never given an address'
    if kind == 'write' and phase == 13:
        result = 'reading and writing went well, but the data page does not end as it was'
    return dict(passed=kind == 'pass', kind=kind, result=result, problems=problems)


def save_word(word):
    """timer_pri_timeout_save_0 split as the GV100 manual does: supporting evidence only."""
    return None if not word else dict(word='%08x' % word, error=bool(word & 1), access='store' if word & 2 else 'load',
                                      address='%06x' % (word & 0xfffffc), target_fecs=bool(word >> 31))


def belongs(word):
    """Which word of the block this is, or the complement of which: no two of them are equal."""
    for w, what in ((word, ''), (word ^ 0xffffffff, 'complement of ')):
        at = (w ^ PATTERN) - BLOCK
        if 0 <= at < BLOCK_SIZE and at % 4 == 0 and WANT[at // 4] == w:
            return f'{what}the word of {BLOCK + at:08x}'
    return {0x33: 'what the CPU wrote for B2', 0x55: 'what B3 writes'}.get(word)


def stock_names(name):
    """A table of names in the stock fifo_gk20a.c."""
    text = (BEFORE / 'reference/fifo_gk20a.c').read_text()
    return re.findall(r'"([^"]*)"', re.search(r'static const char \* const %s\[\] = \{(.*?)\};' % name, text, re.S)[1])


def fault_record(v):
    """An MMU fault as the stock get_exception_mmu_fault_info() takes it apart."""
    ident, inst, low, high, info = (v['FAULT_' + n] for n in FAULT_WORDS)
    if ident == NOT_READ:
        return None
    hub = info >> 6 & 1
    return dict(units=[n for n in range(32) if ident >> n & 1], address='%x' % (high << 32 | low), instance_block='%x' % ((inst & 0x0fffffff) << 12),
                type=stock_names('fault_type_descs')[info & 15], client=info >> 8 & 0x1f, side='hub' if hub else 'gpc',
                client_name=stock_names('hub_client_descs')[info >> 8 & 0x1f] if hub else None)


STEP_SLOTS = [['R1'], ['R2'], ['R3'], ['R4'], ['B1'], ['B2'], ['B4', 'B4_cpu_at_once'], ['B_FLUSH_LOADS', 'B4_cpu'], ['B5'],
              *([f'X{n}'] for n in range(1, 5)), ['X_FLUSH_LOADS', *(f'X{n}_cpu' for n in range(1, 5))],
              *([f'O{n}'] for n in range(1, 5)), ['O_FLUSH_LOADS', *(f'O{n}_cpu' for n in range(1, 5))]]


def fifo_sum_before():
    """F_SUM as it would have been on 2026-12-23, from the words ../gpu-fifo-enable printed one by one."""
    values = json.loads(FIELD_BEFORE.read_text())['decode']['values']
    return checksum(int(values[f'{label}_{what}'], 16) for label, *_ in FIFO_ON[3:] for what in ('found', 'back'))


def decode(v):
    stage, boot0, phase = v['STAGE'], v['BOOT0'], v['PHASE']
    need(stage <= 8 and v['RESTORED'] <= 1 and key_of(v) in SEQUENCES, 'stage, restored flag, phase, stores or steps out of range')
    wrote = v['T_STAT1'] != NOT_READ
    out = dict(values={n: '%08x' % v[n] for n in NAMES}, wrote_anything=wrote, steps_completed=stage,
               stopped_at=None if stage == 8 else ('ram check' if v['RAM_BEFORE'] not in (0, NOT_READ) else 'start state check')
               if not wrote else STAGE_TEXT[stage], restored=bool(v['RESTORED']), judgement=judge(v))
    if v['RAM_BEFORE'] != NOT_READ:
        out['ram'] = dict(differed_before=v['RAM_BEFORE'], differ_after=v['RAM_DIFFER'], outside_the_test_words=v['RAM_OUTSIDE'],
                          first=None if v['RAM_FIRST'] >= BLOCK_SIZE else dict(
                              address='%08x' % (BLOCK + v['RAM_FIRST']), holds='%08x' % v['RAM_WORD'], is_=belongs(v['RAM_WORD']),
                              wanted='%08x' % WANT[v['RAM_FIRST'] // 4]))
    if stage == 8:
        out['boot0'] = dict(word='%08x' % boot0, selects_gk20a=boot0 >> 20 & 0x1ff == 0x0ea)
        out['phase'], out['fifo_stores'] = phase, v['STORES']
        if phase >= 3:
            out['lock'] = dict(locked=v['LOADS_WITHOUT_LOCK'] < LOCK_LOADS, loads_without_lock=v['LOADS_WITHOUT_LOCK'])
            out['off'] = dict(loads_without_0=v['OFF_LOADS_WITHOUT_0'], on_bypass=v['OFF_sel_vco'] == 0, disabled=v['OFF_gpcpll_cfg'] & 1 == 0)
            out['pll_enabled_us'] = v['PLL_US']
        if phase >= 4:
            out['switch'] = dict(loads_without_1=v['C7_LOADS_WITHOUT_1'], sel_vco='%08x' % v['C7_sel_vco'])
        if phase >= 5:
            second = v['CNT_second']
            out['counted_mhz'] = None if error_word(second) else (second & 0xfffff) * REF_MHZ / REF_CYCLES
        if phase >= 7:
            out['fifo_words'] = dict(last='%08x' % v['F_LAST'], sum='%08x' % v['F_SUM'], same_as_on_2026_12_23=v['F_SUM'] == fifo_sum_before())
        if phase >= 8:
            out['units'] = {n: '%08x' % v['OPEN_' + n] for n in UNIT_WORDS}
            waited = ('M5', 'M6', 'M7', 'SPACE', 'M9', 'B_FLUSH', 'X_FLUSH', 'O_FLUSH', 'L1')
            out['loads_that_did_not_end_a_wait'] = {s: v[s + '_LOADS'] for s in waited if v[s + '_LOADS'] != NOT_READ}
        if phase >= 11:
            out['window'] = [dict(step=n + 1, what=STEP_NAMES[n], went_well=n < v['STEPS'], words={
                s: '%08x' % v[s] + (f' ({belongs(v[s])})' if belongs(v[s]) else '') for s in STEP_SLOTS[n] if v[s] != NOT_READ})
                for n in range(min(v['STEPS'] + 1, 19))]
        out['mmu_fault'] = fault_record(v)
        out['memory_controller'] = error_word_of_mc(v)
        out['held_before_the_rail_went_off'] = dict(held=v['HELD_STAT1'] != UNSTABLE, rounds_without=v['HELD_ROUNDS'])
        out['save_0'] = {p: save_word(v[p + '_save_0']) for p in ('PRE', 'SET', 'GATE', 'LOOK', 'OPEN', 'BOUND', 'FLAG1', 'FLAG2')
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
    for name in ('all steps, all clear', 'sel_vco: takes three loads to go back'):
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


def table_bits():
    """Every single wrong bit in the five words of the tables and in the address the window is bound to. In the model none of them
    lets the GPU write to a wrong place, and the changed table is noticed at the end."""
    count = Counter()
    for at, bit in [(at, bit) for at in TABLE_WORDS for bit in range(32)]:
        v, b = reference(done('', flip={at: 1 << bit}))
        where = f'bit {bit} of {at:05x}'
        need(not b.problems and judge(v)['kind'] == 'guard', f'{where}: {b.problems[:2]} {judge(v)["kind"]}')
        if v['PHASE'] == 13:
            count['no difference to the window'] += 1
        elif b.window_stores:
            need((at, bit) == (TABLE_WORDS[3], 2) and v['STEPS'] == 6, f'{where}: the GPU was asked to write')
            count['page read only: refused at the first store'] += 1
        else:
            count['stopped before any store'] += 1
    for bit in range(32):
        v, b = reference(done('', bind_to=OPEN[3][3] ^ 1 << bit))
        need(not b.problems and (v['PHASE'], v['STEPS']) == ((13, 19) if bit == 30 else (11, 0)), f'bound with bit {bit} wrong: {v["PHASE"]}')
        count['bound elsewhere: ' + ('bit 30 means nothing here' if bit == 30 else 'stopped before any store')] += 1
    return dict(sorted(count.items()))


def transcription_checks():
    kinds = {}
    for sc in SCENARIOS:
        v, lines = transcript(sc)
        got = parse(lines)
        need(got == v, sc['name'] + ': round trip')
        d = decode(got)
        need(d['steps_completed'] == (sc['stage'] or 0) and d['wrote_anything'] == (sc['stage'] is not None), sc['name'] + ': decode')
        kind = d['judgement']['kind']
        need(kind == sc['verdict'], f'{sc["name"]}: judged {kind}, wanted {sc["verdict"]}: {d["judgement"]["problems"][:3]}')
        need(d['judgement']['passed'] == (kind == 'pass') == (not d['judgement']['problems']), sc['name'] + ': passed flag')
        kinds.setdefault(kind, []).append(sc['name'])
    need(set(kinds) == {'pass', 'earlier', *RESULTS}, f'a row of the criteria has no scenario: {set(RESULTS) - set(kinds)}')
    by = {sc['name']: sc for sc in SCENARIOS}
    told = lambda name: decode(transcript(by[name])[0])
    # what is told about a wrong word, a fault, the memory controller and the FIFO words of the step before
    need(told('way: the GPU takes the next page')['window'][0]['words'] == {'R1': '5a50d5a4 (the word of f4031000)'}, 'place of a wrong word')
    fault = told('way: bit 0 of the table word at 40008 is wrong')
    need(fault['mmu_fault'] == dict(units=[4], address='1000', instance_block='f4010000', type='pte', client=7, side='hub', client_name='host cpu')
         and fault['ram']['first'] == dict(address='f4040008', holds='00f40300', is_=None, wanted='00f40301'), f'fault: {fault["mmu_fault"]}')
    stolen = told('flag: the memory controller has a new error by the GPU')['memory_controller']
    need((stolen['client'], stolen['access'], stolen['address'], stolen['new_bits']) == (0x59, 'write', 'f4030000', '00000040'), f'record: {stolen}')
    need(told('back: as on 2026-12-23')['fifo_words']['same_as_on_2026_12_23'] and
         not told('all steps, all clear')['fifo_words']['same_as_on_2026_12_23'], 'comparison with the FIFO words of 2026-12-23')
    clean, body = transcript(SCENARIOS[0])
    need(told(SCENARIOS[0]['name'])['counted_mhz'] == 252, 'clean run')
    # any single wrong value in the new part of a clean run must be noticed by the criteria, or is known to be only recorded
    ruled = [slot for _, slot, _, _ in RULES]
    need(len(set(ruled)) == len(ruled) and set(ruled) | RECORDED == {'RESTORED', *NAMES[AT['T1_timer_pri_timeout']:]} and
         not set(ruled) & RECORDED, 'a value has no rule or two')
    edges = dict(OPEN_fb_mmu_ctrl=0xffffffff, OPEN_fb_mmu_debug_ctrl=0x00010000, M3_fb_mmu_ctrl=clean['M3_fb_mmu_ctrl'] | 1, F_LAST=0xbad00000,
                 M5_LOADS=101, M6_LOADS=101, M7_LOADS=201, SPACE_LOADS=201, M9_LOADS=201, B_FLUSH_LOADS=101, X_FLUSH_LOADS=101,
                 O_FLUSH_LOADS=101, L1_LOADS=101, HELD_STAT1=UNSTABLE, HELD_ROUNDS=50)
    need(judge(clean)['passed'], 'a clean run does not pass')
    for slot, want in ((slot, want) for _, slot, want, _ in RULES):
        need((slot in edges) == (not re.fullmatch('[0-9a-f]{8}', want)), f'{slot}: no edge given')
        for wrong in (0xbadf3000, edges.get(slot, clean[slot] ^ 0x200), NOT_READ):
            if (slot, wrong) not in (('HELD_STAT1', 0xbadf3000), *((s, NOT_READ) for s in edges if s.startswith(('OPEN', 'M3', 'F_')))):
                need(not judge({**clean, slot: wrong})['passed'], f'{slot} = {wrong:08x} passes')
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
    return dict(round_trips=len(SCENARIOS), kinds={k: len(x) for k, x in sorted(kinds.items())}, values_with_a_rule=len(ruled),
                damaged_rejected=rejected)


def selftest():
    return dict(transcription=transcription_checks(), single_waits_missed=wait_checks(), single_table_bits=table_bits())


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
