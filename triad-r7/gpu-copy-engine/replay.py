#!/usr/bin/python3 -B
"""Offline replay of the linked GK20A copy engine probe; nothing touches a device.

Derived from ../gpu-first-command/replay.py. New here: a job for the copy engine in front of
the "job done" command, the pages it copies between, the marks behind each copy, and an
engine that copies. None of the stock words is written down in this file. The register
stores, the words in RAM, the copies and the marks come from stock-sequence.json, the stores
of the steps before from their own; the stock_sequence.py of each step makes them by running
the stock code (build.py runs the one of this step again and compares).

Stores to the GK20A and through its window are allowed only as whole sequences, one for
each way the probe can end (sequences()). A use of the window is answered by translating
its address through the tables that are in the RAM at that moment. "Start" is a store
through the window to the GP_PUT of a channel. The model notices it only if PFIFO was told
where to listen; then it takes the runlist it fetched from the RAM, the binding and the
enable bit of the channel, its instance block, the USERD, the ring and the commands, each
from where the word before says it is, and does what the commands say. The copy engine
moves whatever the words of the job say from page to page through the same tables. A wrong
word on that way ends in an MMU fault, in an error of the command unit or of the engine, in
silence, or in a write to another place. Data are on their way until a mark waits for the
engine, or a flush for everything. Between the GPU and the RAM the model has an L2 that
hands written data on only when it is flushed. The model objects on its own when a unit is
touched before it is on, when a runlist is handed over for a channel that is not bound and
enabled, when a flag is cleared that is not up, when the graphics unit is cleared while it
is busy, and to all that ../gpu-memory-path/replay.py objects to.

Board is this file's own model. It was not compared with hardware. Its values are
synthetic, NOT predictions. What the replay can show:
  - every access, in order, with every value written and every wait, equal to an
    independent description of README.md (reference()) and, for all accesses that
    change something and all GK20A loads, to a plain list (expected_log());
  - that nothing is written when the start state is not the one recorded on
    2026-12-13, that nothing is switched on when the block of RAM does not hold, and
    that each gate that refuses leaves what comes after it unwritten;
  - that "start" is given at most once, and that after any end everything that was
    written is taken back: the channel, the graphics unit, the FIFO, the PLL, the rail;
  - what the block holds after the fill and at the end, word for word;
  - what is on the screen at every access, and that the final text and the checksum
    equal the independent rendering.
sweep() runs the routines of gpu-copy.c alone with every argument up to 255 and some
large ones, for several contents of the registers: each number makes exactly the
designed accesses, all others none. The routines that work on the whole block run
there on a block of their own with nothing around it.

A wait is up to 25000 times the same round of loads and a pause. Once a round came twice,
some lines of C (NOTE) answer it in place of the model, as often as Board.quiet() says that
nothing changes; Board.repeat() counts them. The reference goes through every round, and
both must end with the same accesses, times and counts.

--decode FILE turns a transcription of the printed lines into the values and what
they mean by the criteria of README.md. --selftest runs the transcription checks and
the single wrong bits in the tables (--jobs processes).
"""
import argparse
import bisect
import concurrent.futures
import contextlib
import ctypes
import functools
import hashlib
import json
import marshal
import multiprocessing
import operator
import re
import struct
import subprocess
import sys
import tempfile
from array import array
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
FIFO_STEP, MEMORY_STEP = HERE.parent / 'gpu-fifo-enable', HERE.parent / 'gpu-memory-path'
CLASS_HEADER = HERE / 'reference/open-gpu-doc/cla0b5.h'
FIELD_FIFO = HERE.parent / '2026-12-23-gpu-fifo-enable-1-field.json'

# ---------------------------------------------------------------------------
# Registers

CLAMP, ENB_X, RST_X, RST_SET, RST_CLR, PLLP_OUTC = 0x7000e6d4, 0x60006280, 0x6000628c, 0x60006290, 0x60006294, 0x6000667c
MC_CTRL, MC_STAT, BOOT0, OSC_CTRL = 0x70019970, 0x70019974, 0x57000000, 0x60006050
MC_ERROR = (0x70019000, 0x70019008, 0x7001900c)        # MC_INT_STATUS, MC_ERR_STATUS, MC_ERR_ADR (mcerr.h of ../gpu-memory-path)
MC_GPU_CLIENTS = (0x58, 0x59)                          # csr_gpusrd, csw_gpuswr (mcerr-t12.c there)
GET = (CLAMP, ENB_X, RST_X, PLLP_OUTC, MC_CTRL, MC_STAT)
GPU, MC_GPU = 1 << 24, 1 << 2
PLLP_FOUND, PLLP_HALF = 0x00030000, 0x02030000
CHANNEL = 5

# GK20A words: the name used here, BAR0 offset, name and index in the stock headers (build.py compares the offsets).
FAULT_UNITS = {0x07: 'HOST0', 0x1b: 'CE2', 0x06: 'SCHED', 0x00: 'graphics', 0x04: 'BAR1'}      # in the order the probe looks at them
FAULT_PARTS = ('inst', 'lo', 'hi', 'info')
same = lambda text, index=None: [(n, off, prefix + n, index) for prefix, n, off in (
    (p, n, int(off, 16)) for p, n, off in (x.split(':') for x in text.split()))]
REGS = [
    ('mc_enable', 0x000200, 'mc_enable', None), ('gpc2clk_out', 0x137250, 'trim_sys_gpc2clk_out', None),
    ('sel_vco', 0x137100, 'trim_sys_sel_vco', None), ('gpcpll_cfg', 0x137000, 'trim_sys_gpcpll_cfg', None),
    ('gpcpll_coeff', 0x137004, 'trim_sys_gpcpll_coeff', None), ('bus_intr_0', 0x001100, 'bus_intr_0', None),
    ('save_0', 0x009084, 'timer_pri_timeout_save_0', None), ('save_1', 0x009088, 'timer_pri_timeout_save_1', None),
    ('start_results', 0x120050, 'pri_ringmaster_start_results', None),
    ('ringmaster_command', 0x12004c, 'pri_ringmaster_command', None),
    ('sys_decode_config', 0x122204, 'pri_ringstation_sys_decode_config', None),
    ('clk_cntr_cfg', 0x134124, 'trim_gpc_clk_cntr_ncgpcclk_cfg', 0), ('clk_cntr_cnt', 0x134128, 'trim_gpc_clk_cntr_ncgpcclk_cnt', 0),
    ('eng_runlist_0', 0x002284, 'fifo_eng_runlist', 0), ('pbdma_map_0', 0x002390, 'fifo_pbdma_map', 0),
    ('tstg_cfg1', 0x141104, 'ltc_ltc0_lts0_tstg_cfg1', None), ('ltss_intr', 0x140820, 'ltc_ltc0_ltss_intr', None),
    ('ltcs_g_elpg', 0x17e828, 'ltc_ltcs_ltss_g_elpg', None), ('ltc0_g_elpg', 0x140828, 'ltc_ltc0_ltss_g_elpg', None),
    *same(':mc_enable_pb:204 :timer_pri_timeout:9080 :mc_intr_en_0:140 :mc_intr_en_1:144 :mc_intr_0:100 :fifo_intr_0:2100 '
          ':fifo_intr_runlist:2a00 :fifo_intr_en_0:2140 :fifo_intr_en_1:2528 :fifo_fb_timeout:2a04 :fifo_pb_timeout:2a08 '
          ':fifo_eng_timeout:2a0c :fifo_bar1_base:2254 :fb_mmu_ctrl:100c80 :fb_mmu_debug_ctrl:100cc4 :fb_mmu_vpr_info:100cd0 '
          ':bus_bar1_block:1704 :flush_fb_flush:70000 :flush_l2_system_invalidate:70004 :fb_mmu_invalidate_pdb:100cb8 '
          ':fb_mmu_invalidate:100cbc'),
    *same(':pbdma_intr_0:40108 :pbdma_intr_1:40148 :pbdma_intr_stall:4013c :pbdma_intr_en_0:4010c :pbdma_intr_en_1:4014c '
          ':pbdma_timeout:4012c', 0),
    # the graphics unit, the runlist and the scheduler, both engines, the channel, the command unit, MMU faults
    *same(':gr_gpfifo_ctl:400500 :gr_status:400700 :gr_engine_status:40060c :gr_intr:400100 :gr_exception:400108 :gr_intr_en:40013c '
          ':gr_exception_en:400138 :gr_exception1:400118 :gr_exception1_en:400130 :gr_exception2:40011c :gr_exception2_en:400134 '
          'fifo_:runlist_base:2270 fifo_:runlist:2274 fifo_:sched_disable:2630 fifo_:error_sched_disable:262c fifo_:preempt:2634 '
          'fifo_intr_:sched_error:254c fifo_intr_:bind_error:252c fifo_intr_:chsw_error:256c fifo_intr_:mmu_fault_id:259c'),
    *same(':ccsr_channel:80002c :ccsr_channel_inst:800028', CHANNEL),
    ('pbdma_status_0', 0x003080, 'fifo_pbdma_status', 0), ('engine_status_0', 0x002640, 'fifo_engine_status', 0),
    ('engine_status_1', 0x002648, 'fifo_engine_status', 1),
    *same(':pbdma_gp_get:40014 :pbdma_gp_put:40000 :pbdma_put:4005c :pbdma_get:40018 :pbdma_gp_fetch:40050 :pbdma_pb_header:40084 '
          ':pbdma_hdr_shadow:40118 :pbdma_method0:400c0 :pbdma_data0:400c4 :pbdma_target:400ac :pbdma_channel:40120 '
          ':pbdma_status:40100', 0),
    *((f'fault_{unit:02x}_{part}', 0x2800 + 16 * unit + 4 * k, 'fifo_intr_mmu_fault_' + part, unit)
      for unit in FAULT_UNITS for k, part in enumerate(FAULT_PARTS)),
    # this step: the copy engine and the switch of its clock, whether the channel is privileged, the clock of the GPU
    *same(':ce2_intr_status:106908 :timer_time_0:9400 :timer_time_1:9410'), ('therm_gate_ctrl_1', 0x020204, 'therm_gate_ctrl', 1),
    ('pbdma_hce_ctrl', 0x0400e4, 'pbdma_hce_ctrl', 0)]
LAUNCH_ERROR = 0x106f14                # not in the stock headers: 0x104f14 of the first copy engine in nouveau's engine_ce_gk104.c, two further on
OFF = {**{name: off for name, off, _, _ in REGS}, 'ce2_launch_error': LAUNCH_ERROR}
W1C = [OFF[n] for n in ('fifo_intr_0', 'pbdma_intr_0', 'pbdma_intr_1', 'fifo_intr_runlist')]
MEMORY_PATH = 0x2010000c               # pfb, l2, xbar and hub in mc_enable: stock_sequence.py of the step before derives this word
GRAPHICS = 0x18001000                  # graphics, blg and perfmon in mc_enable: build.py compares it with the stock header

EN_FOUND, EN_OFF, EN_FIFO, EN_OPEN, EN_ALL = 0xc0010020, 0xc0010000, 0xc0210120, 0xe031012c, 0xf831112c
CLK_FOUND, CLK_FAST, CLK_HALF = 0x8110003c, 0x81100000, 0x81100200
COEFF_FOUND, COEFF_SET, LOCK, CNT_RESET, CNT_START = 0x00014201, 0x00015401, 0x00020000, 0x01000000, 0x00110064
OSC_FOUND, REF_MHZ, REF_CYCLES, LOCK_LOADS, VCO_LOADS = 0x80000011, 12, 100, 151, 25000
PL_TO_DIV = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 12, 16, 20, 24, 32]      # clk_gk20a.c
PAUSE, HOLD_ROUNDS = 20, 50             # us between two loads of a stock wait; rounds of 100 tries before the clamp
NEW_LOADS, MARK_LOADS = 12500, 25000    # README.md: 250 ms for the waits of ../gpu-first-command, 500 ms for the last mark
MMU_FAULT, UNIT_ERROR, TAKEN, FINISHED = 1 << 28, 1 << 29, 1 << 30, 1 << 31        # in fifo_intr_0: MMU, command unit, runlist, command
SCHED_ERROR, SWITCH_TIMEOUT = 1 << 8, 0x0a                                         # there too; and the code in sched_error for a stuck switch
TICKS = 384                             # README.md expects so many ns on the clock of the GPU for each us

# The block of RAM, by README.md.
BLOCK, BLOCK_SIZE, PATTERN = 0xf4000000, 0x100000, 0xae53c5a4
PLACE = {name: BLOCK + at for name, at in dict(
    inst=0x10000, pd=0x20000, userd=0x30000, pt=0x40000, channel=0x80000, runlist=0x90000, ring=0xa0000, commands=0xb0000, result=0xc0000,
    job=0xd0000, from1=0xd2000, to1=0xd4000, from2=0xd6000, to2=0xd9000, from3=0xe0000, to3=0xe8000).items()}
TABLE_SIZE = dict(inst=0x1000, pd=0x1000, userd=0x10000, pt=0x40000, channel=0x1000, runlist=0x400, ring=0x400, commands=0x1000, job=0x1000)
UNCACHED = 0x12                         # DCACHE_OFF of arch/arm/include/asm/system.h without LPAE
CACHES = [('cache', 'flush', BLOCK, BLOCK + BLOCK_SIZE), ('cache', 'set', BLOCK, BLOCK_SIZE, UNCACHED),
          ('cache', 'flush', BLOCK, BLOCK + BLOCK_SIZE)]


def stock_word(a):
    """A value of stock-sequence.json with this plan's addresses in it."""
    return int(a['set'], 16) | (PLACE[a['piece']] >> a['shift_down'] << a['shift_up'] if 'piece' in a else 0) + int(a.get('add', '0'), 16)


# The stock stores, (label, offset, bits kept, bits set), and the longest stock waits: in loads, or in ms for those of the channel.
STOCK_FIFO, STOCK_MEMORY, STOCK = (json.loads((d / 'stock-sequence.json').read_text()) for d in (FIFO_STEP, MEMORY_STEP, HERE))
FIFO, MEMORY, WHOLE = ([(a['label'], int(a['offset'], 16), int(a.get('keep', '0'), 16), stock_word(a)) for a in s['accesses'] if a['kind'] == 'store']
                       for s in (STOCK_FIFO, STOCK_MEMORY, STOCK))
FIFO_ON, FIFO_OFF = FIFO[:17], FIFO[17:]
OPEN, CLOSE = MEMORY[:9], MEMORY[10:]                                     # between them N1, which that step left out
LABELS = ['T1', *(f'F{i}' for i in range(1, 17)), 'S1', 'S2', 'S3']
LIMIT = {name: w['loads'] for name, w in STOCK_MEMORY['longest_waits'].items()}
NEW_LABELS = ['N1', 'P1', 'P2', 'P3', 'C1', 'C2', 'C3', 'R1', 'R2', 'E1', 'E2', 'E3', 'K1', 'K2', 'K3', 'K4', *(f'Q{i}' for i in range(1, 10))]
NEW = {label: row for label, *row in WHOLE if label in NEW_LABELS}
STOCK_WINDOW = {a['label']: (int(a['address'], 16), int(a['value'], 16)) for a in STOCK['accesses'] if a['kind'].startswith('bar1')}
content = {(c['table'], int(c['offset'], 16)): stock_word(c) for c in STOCK['contents']}

# What the words in the block say about where things are for the GPU.
RING_VA = content['channel', 0x48]
(JOB_VA, JOB_WORDS), (COMMAND_VA, COMMAND_WORDS) = ((content['ring', at], content['ring', at + 4] >> 10) for at in (0, 8))
RESULT_VA, PAYLOAD = content['commands', 0x0c], content['commands', 0x14]
TEST_VA, PUT_VA, GET_VA = (STOCK_WINDOW[label][0] for label in ('B1', 'G1', 'G2'))
# The pages the GPU can see, and what they are in the block; the copies; the marks in the order in which they are written.
SEEN_AT = {int(va, 16): int(at, 16) - BLOCK for va, at in STOCK['pages'].items()}
SHOWN_AT = {at: va for va, at in SEEN_AT.items()}
at_va, va_at = lambda va: SEEN_AT[va & ~0xfff] + (va & 0xfff), lambda at: SHOWN_AT[at & ~0xfff] + (at & 0xfff)
COPIES = [{k: int(x, 16) if k in ('source', 'target') else x for k, x in c.items()} for c in STOCK['copies']]
MARKS = [(int(m['address'], 16) - BLOCK, int(m['payload'], 16)) for m in STOCK['marks']]
MARK_AT, COPY_PAGES = [at for at, _ in MARKS], sorted(va for va in SEEN_AT if va > JOB_VA)
# {offset of a word that a copy writes: offset of the word that belongs there}, for each copy
LANDS = [{at_va(c['target'] + k * c['pitch_out'] + n): at_va(c['source'] + k * c['pitch_in'] + n) for k in range(c['lines']) for n in range(0, c['line'], 4)}
         for c in COPIES]
# The words of the window that the probe uses, in their order.
WINDOW = 0x01000000                     # it lies 16 MB above the registers: 0x58000000. Its words are treated as more offsets.
run_of = lambda va, words: [va + 4 * k for k in range(words)]
WINDOW_VA = [TEST_VA, *run_of(RING_VA, 4), *run_of(JOB_VA, JOB_WORDS), *run_of(COMMAND_VA, COMMAND_WORDS),
             *(va for at in MARK_AT for va in run_of(va_at(at), 4)), (RESULT_VA | 0xfff) - 3, *(va + d for va in COPY_PAGES for d in (0, 0xffc)), PUT_VA, GET_VA]
PUT_WORD, GET_WORD, RESULT_WORD = len(WINDOW_VA) - 2, len(WINDOW_VA) - 1, WINDOW_VA.index(RESULT_VA)          # by number in that list
PAGES_READ = range(1, PUT_WORD)
OFF.update({f'window_{n}': WINDOW + va for n, va in enumerate(WINDOW_VA)})
NAME = {off: name for name, off in OFF.items()}
in_block = lambda piece, at=0: PLACE[piece] - BLOCK + at
SLOT_AT, STATE_AT, RESULT_AT, TEST_AT = (in_block('userd', 0x200 * CHANNEL), in_block('channel'), in_block('result', RESULT_VA & 0xfff), in_block('userd'))
PAGE_AT = [at_va(WINDOW_VA[n]) for n in PAGES_READ]
END_AT = dict(END_gp_put=SLOT_AT + 0x8c, END_gp_get=SLOT_AT + 0x88, END_saved_gp_put=STATE_AT, END_saved_gp_get=STATE_AT + 0x14,
              **{f'END_mark{k}': at for k, at in enumerate(MARK_AT, 1)})


def filled():
    """The whole block as README.md describes it: every word its own address changed by a constant, but for the tables."""
    words = array('I', ((BLOCK + at) ^ PATTERN for at in range(0, BLOCK_SIZE, 4)))
    for piece, size in TABLE_SIZE.items():
        first = in_block(piece) // 4
        words[first:first + size // 4] = array('I', bytes(size))
    for (piece, at), word in content.items():
        words[in_block(piece, at) // 4] = word
    return words


WANT = filled()
FILLED = WANT.tobytes()
TABLE_WORDS = [in_block(piece, at) for piece, at in content]


def after_the_copies():
    """The whole block with what README.md says the three copies put into their targets."""
    words = array('I', WANT)
    for one in LANDS:
        for to, origin in one.items():
            words[to // 4] = WANT[origin // 4]
    return words


COPIED_WORDS = after_the_copies()
COPIED = COPIED_WORDS.tobytes()


def differing(ram, start=0, wanted=FILLED):
    """The offsets, from start on, of the words of a block that are not as wanted, one after the other."""
    for page in range(start & ~0xfff, BLOCK_SIZE, 0x1000):
        now, want = ctypes.string_at(ctypes.addressof(ram) + page, 0x1000), wanted[page:page + 0x1000]
        if now != want:
            yield from (page + k for k in range(max(start - page, 0), 0x1000, 4) if now[k:k + 4] != want[k:k + 4])


# Where a word that is not as wanted may be. What is in the second list must never change.
PLACES, NEVER = ('MARKS', 'TO1', 'TO2', 'TO3', 'GAPS', 'FROM', 'USERD', 'CHANNEL', 'OUTSIDE'), ('GAPS', 'FROM', 'OUTSIDE')
LANDED = {at: f'TO{n}' for n, one in enumerate(LANDS, 1) for at in one}
GAP_PAGES, SOURCE_PAGES = {at >> 12 for at in LANDS[1]}, {at >> 12 for one in LANDS for at in one.values()}


@functools.lru_cache(maxsize=None)
def place_of(at):
    """Which of these an offset belongs to."""
    return LANDED.get(at) or ('MARKS' if any(first <= at < first + 16 for first in MARK_AT) else 'GAPS' if at >> 12 in GAP_PAGES else
                              'FROM' if at >> 12 in SOURCE_PAGES else 'USERD' if SLOT_AT <= at < SLOT_AT + 0x200 else
                              'CHANNEL' if STATE_AT <= at < STATE_AT + 0x200 else 'OUTSIDE')


const = lambda *pairs: [(OFF[name], 0, value) for name, value in pairs]
bare = lambda rows: [x[1:] for x in rows]
new = lambda *labels: [tuple(NEW[label]) for label in labels]
RING = const(('gpc2clk_out', CLK_FAST), ('mc_enable', EN_OFF), ('mc_enable', EN_FOUND), ('ringmaster_command', 4), ('sys_decode_config', 2))
PLL_ON = const(('gpc2clk_out', CLK_FAST), ('gpc2clk_out', CLK_HALF), ('sel_vco', 0), ('gpcpll_cfg', 0), ('gpcpll_coeff', COEFF_SET),
               ('gpcpll_cfg', 1))
SWITCH = const(('sel_vco', 1), ('gpc2clk_out', CLK_FAST))
COUNT = const(('clk_cntr_cfg', CNT_RESET), ('clk_cntr_cfg', CNT_START))
PLL_OFF = const(('sel_vco', 0), ('gpcpll_cfg', 0))
# The stores of the window test in their order, each with the number of steps that must have gone well before it.
FLUSH = OPEN[4][1:]
WINDOW_STORES = [(2, const(('window_0', 0x55))[0]), (3, FLUSH), (4, const(('window_0', 0))[0])]
START = const((f'window_{PUT_WORD}', STOCK_WINDOW['G3'][1]))
STEP_NAMES = ['B1', 'B2', 'B3 B4', 'flush after B4', 'B5', *(f'ring word {k}' for k in range(1, 5)), *(f'job word {k + 1}' for k in range(JOB_WORDS)),
              *(f'command word {k + 1}' for k in range(COMMAND_WORDS)), *(f'mark {k} word {n}' for k in range(1, 6) for n in range(1, 5)),
              'last word of the result page', *(f'{which} word of page {va:05x}' for va in COPY_PAGES for which in ('first', 'last')), 'the flags after that']
STEPS = 150                             # how many steps count; the flags after them are looked at once
ON, BIND, LIST, CLEAR, UNBIND, QUIET = (new('N1', 'P1', 'P2', 'P3'), new('C1', 'C2', 'C3', 'R1'), new('R2'), new('E1', 'E2'),
                                        new('K1', 'K2', 'K3', 'K4'), new(*NEW_LABELS[-9:]))


def sequences():
    """(phase, FIFO stores, memory stores, good steps of the window test, whether E1 and E2 followed R2, whether E3 was made, whether E1
    and E2 followed K3, whether Q1..Q9 were made): every sequence of stores to the GK20A and its window that may ever happen, as
    (offset, keep, set)."""
    on, off, way, close = map(bare, (FIFO_ON, FIFO_OFF, OPEN, CLOSE))
    counted = RING + PLL_ON + SWITCH + COUNT
    end, whole = off + PLL_OFF, counted + on
    out = {(0, 0, 0, 0): [], (1, 0, 0, 0): [], (2, 0, 0, 0): RING, (3, 0, 0, 0): RING + PLL_ON + PLL_OFF,
           (4, 0, 0, 0): RING + PLL_ON + SWITCH[:1] + PLL_OFF, (5, 0, 0, 0): counted + PLL_OFF, (6, 3, 0, 0): counted + on[:3] + PLL_OFF,
           (8, 17, 2, 0): whole + way[:2] + end}
    out.update({(7, n, 0, 0): counted + on[:n] + end for n in range(3, 18)})
    out.update({(phase, 17, made, 0): whole + way[:made] + close + end for phase, made in ((9, 5), (9, 6), (10, 7), (10, 9))})
    tested = lambda good: whole + way + [s for least, s in WINDOW_STORES if good >= least]
    out.update({(12 if good else 11, 17, 9, good): tested(good) + close + end for good in range(STEPS + 1)})
    out = {(*key, 0, 0, 0, 0): seq for key, seq in out.items()}
    for phase in range(13, 19):
        for taken in (0, 1) if phase >= 15 else (0,):
            for seen in (0, 1) if phase >= 17 else (0,):
                for empty in (0, 1) if phase >= 14 else (0,):
                    for quiet in (0, 1):
                        out[phase, 17, 9, STEPS, taken, seen, empty, quiet] = (
                            tested(STEPS) + ON + (BIND if phase >= 14 else []) + (LIST + CLEAR * taken if phase >= 15 else []) +
                            (START + new('E3') * seen if phase >= 17 else []) + ([FLUSH] if phase == 17 else []) +
                            (UNBIND + CLEAR * empty if phase >= 14 else []) + QUIET * quiet + close + end)
    return out


SEQUENCES = sequences()
DISTINCT = [list(s) for s in dict.fromkeys(tuple(s) for s in SEQUENCES.values())]

# The load table of gpu-copy.c, by the readings of README.md.
TRIO = ['bus_intr_0', 'save_0', 'save_1']
CLOCK_WORDS = ['gpc2clk_out', 'sel_vco', 'gpcpll_cfg', 'gpcpll_coeff', *TRIO]
GATE_WORDS = ['mc_enable', *CLOCK_WORDS, 'mc_enable_pb', 'timer_pri_timeout', 'mc_intr_en_0', 'mc_intr_en_1', 'mc_intr_0']
LOOK_WORDS = ['mc_enable', *TRIO, 'eng_runlist_0', 'pbdma_map_0']
FLAGS = ['mc_intr_0', *TRIO, 'fifo_intr_0']
UNIT_WORDS = ['fb_mmu_ctrl', 'fb_mmu_debug_ctrl', 'fb_mmu_vpr_info', 'tstg_cfg1', 'ltss_intr', 'bus_bar1_block']
ON_WORDS = ['gr_status', 'gr_engine_status', 'gr_intr', 'gr_exception', 'ccsr_channel', 'ccsr_channel_inst']
ENGINE_WORDS = ['ce2_intr_status', 'therm_gate_ctrl_1']
QUEUE_WORDS = ['sched_disable', 'eng_runlist_0', 'pbdma_status_0']
FIRST_WORDS = ['pbdma_status_0', 'pbdma_gp_get', 'pbdma_gp_put', 'pbdma_intr_0', 'pbdma_intr_1', 'engine_status_0', 'engine_status_1', 'ccsr_channel']
MORE_WORDS = ['pbdma_put', 'pbdma_get', 'pbdma_gp_fetch', 'pbdma_pb_header', 'pbdma_hdr_shadow', 'pbdma_method0', 'pbdma_data0', 'pbdma_target',
              'pbdma_channel', 'pbdma_status', 'sched_disable', 'error_sched_disable', 'sched_error', 'bind_error', 'chsw_error']
REFUSED_WORDS = ['pbdma_hce_ctrl', 'ce2_launch_error']
QUIET_WORDS = ['gr_status', 'mc_enable', 'engine_status_0', 'gr_engine_status']
CLOCK = [('hi', 'timer_time_1'), ('lo', 'timer_time_0'), ('hi_again', 'timer_time_1')]
TABLE = [OFF[n] for n in ('mc_enable', *CLOCK_WORDS, 'start_results', 'ringmaster_command', 'sys_decode_config', 'clk_cntr_cfg',
                          'clk_cntr_cnt', 'mc_enable_pb', 'timer_pri_timeout', 'mc_intr_en_0', 'mc_intr_en_1', *FLAGS, 'eng_runlist_0',
                          'pbdma_map_0')] + [off for _, off, _, _ in FIFO_ON[3:]] + \
    [OFF[n] for n in (*UNIT_WORDS, 'flush_fb_flush', 'flush_l2_system_invalidate', 'ltc0_g_elpg', 'fifo_bar1_base', 'gr_gpfifo_ctl', *ON_WORDS,
                      'runlist_base', *QUEUE_WORDS, 'preempt', *FIRST_WORDS, *MORE_WORDS, 'mmu_fault_id',
                      *(f'fault_{unit:02x}_{part}' for unit in FAULT_UNITS for part in FAULT_PARTS), *QUIET_WORDS,
                      *ENGINE_WORDS, *REFUSED_WORDS, *(n for _, n in CLOCK))]
WINDOWS = [OFF[f'window_{n}'] for n in range(len(WINDOW_VA))]
STORED = {BOOT0 + off for seq in SEQUENCES.values() for off, _, _ in seq}
LOADED = {BOOT0 + off for off in (*TABLE, *WINDOWS)}
PAGES = sorted({a & ~0xfff for a in (*GET, *MC_ERROR, RST_SET, RST_CLR, BOOT0, *STORED, *LOADED)})

STACK, SENTINEL, DEVICE = 0x90000000, 0xa0000000, 0x9f001000
BUS, CHIP, OFFSET_LEN = 0, 0x58, 1
NOT_READ, UNSTABLE = 0xeeee0000, 0xeeee0001
ENODEV, EREMOTEIO = 19, 121
STUBS = ('puts', 'printf', 'video_sync_all', 'udelay', 'timer_get_us', 'i2c_get_chip_for_busnum', 'dm_i2c_reg_read',
         'dm_i2c_reg_write', 'flush_dcache_range', 'mmu_set_region_dcache_behaviour')
PROBE = 'mocha_gpu_copy_probe'
PROBE_FUNCTIONS = (PROBE, 'mgp_gpu', 'mgp_memory', 'mgp_window', 'mgp_channel', 'mgp_look', 'mgp_unbind', 'mgp_quiet', 'mgp_flagged',
                   'mgp_event', 'mgp_flush', 'mgp_poll', 'mgp_stores', 'mgp_vco', 'mgp_flags', 'mgp_read', 'mgp_error', 'mgp_rail',
                   'mgp_stat_held', 'mgp_say', 'mgp_ram', 'mgp_print', 'mgp_times', 'mgp_live')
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
FAULT_NAMES = ['FAULT_id', *('FAULT_' + part for part in FAULT_PARTS)]
waited = lambda *slots: [s + what for s in slots for what in ('_LOADS', '_last')]          # loads that did not end a wait, last word
HEAD_NAMES = [*('S_' + n for n in POWER), 'S_CHIP', 'S_R44', 'S_R28', 'S_R2B',
              'STAGE', 'T_STAT1', 'T_RST_X', 'T_PLLP_OUTC', 'T_R28', 'T_R2B', 'T_GPU_RG', 'T_RST_X2', 'T_CTRL1', 'BOOT0',
              *('E_' + n for n in POWER), 'E_R44', 'E_R28', 'E_R2B', 'RESTORED']
A_NAMES = [*('PRE_' + n for n in ('mc_enable', 'gpc2clk_out', *TRIO)),
           'W1_gpc2clk_out', 'W2_mc_enable_off', 'W2_mc_enable_on', 'W3_ringmaster_command', 'W4_sys_decode_config',
           'SET_osc_ctrl', 'SET_start_results', *('SET_' + n for n in CLOCK_WORDS),
           'PLL1_gpc2clk_out', 'PLL2_gpc2clk_out', 'PLL3_sel_vco', 'PLL4_gpcpll_cfg', 'PLL5_gpcpll_coeff', 'PLL6_gpcpll_cfg',
           'LOADS_WITHOUT_LOCK', 'LAST_gpcpll_cfg', 'PLL7_LOADS', 'PLL7_sel_vco', 'PLL8_gpc2clk_out',
           'CNT_cfg', 'CNT_first', 'CNT_second', *('GATE_' + n for n in GATE_WORDS), *('LOOK_' + n for n in LOOK_WORDS), 'F_LAST']
KEPT_NAMES = ['M1_mc_enable', 'M3_fb_mmu_ctrl', *('MC1_' + n for n in MC_NAMES)]         # these end the m lines and begin the b lines
WAY_NAMES = [*('OPEN_' + n for n in (*FLAGS, *UNIT_WORDS)), *waited('M5', 'M6', 'M7', 'SPACE', 'M9'), *('BOUND_' + n for n in FLAGS),
             'M2_mc_enable', 'M4_bus_bar1_block']
B_NAMES = [*KEPT_NAMES,
           'B1', 'B2', 'B4', 'B4_cpu_at_once', *waited('B_FLUSH'), 'B4_cpu', 'B5', 'SEEN_fifo_intr_0', 'PAGE_word', *('READY_' + n for n in FLAGS),
           'N1_fifo_bar1_base', 'P1_mc_enable', 'P2_mc_enable', 'P3_gr_gpfifo_ctl', *('ON_' + n for n in (*ON_WORDS, *ENGINE_WORDS, *FLAGS)),
           'C1_ccsr_channel', 'C2_ccsr_channel_inst', 'C3_ccsr_channel', 'R1_runlist_base', *('BIND_' + n for n in (*QUEUE_WORDS, *FLAGS)),
           *waited('R2', 'R2_EVENT'), *('TAKEN_' + n for n in FLAGS), 'G1_gp_put', 'G2_gp_get',
           *(f'CLOCK{k}_{what}' for k in (1, 2, 3) for what in (*(slot for slot, _ in CLOCK), 'us')), 'MARK_LOOKS', 'INTR_LOADS',
           'LIVE_TO1', 'LIVE_TO2', 'LIVE_TO3', 'LIVE_FIRST_TO', 'LIVE_WORD_TO', *(f'MARK{k}_{n}' for k in range(1, 6) for n in range(1, 5)),
           'USERD_gp_get', 'USERD_gp_put', *('FIRST_' + n for n in (*FIRST_WORDS, 'ce2_intr_status')),
           *waited('LATE_FLUSH'), 'LATE_cpu', 'LATE_window', *('MORE_' + n for n in (*MORE_WORDS, *REFUSED_WORDS)),
           *waited('IDLE0', 'IDLE1'), 'K1_ccsr_channel', *waited('K2', 'K3'), 'K4_ccsr_channel_inst', *waited('K3_EVENT'), *('FREE_' + n for n in FLAGS),
           'QUIET_ROUNDS', 'QUIET_engine_status_0', 'QUIET_gr_engine_status', 'Q_STORES']
C_NAMES = ['T1_timer_pri_timeout', 'F1_mc_enable', 'F2_mc_enable', 'F_SUM', *('FLAG1_' + n for n in FLAGS), *('FLAG2_' + n for n in FLAGS),
           *FAULT_NAMES, *waited('L1'), 'S2_fifo_intr_en_0', 'S3_fifo_intr_en_1', *('MC2_' + n for n in MC_NAMES),
           'OFF_LOADS', 'OFF_sel_vco', 'OFF_gpcpll_cfg', 'HELD_STAT1', 'HELD_ROUNDS',
           'RAM_BEFORE', *('RAM_' + p for p in PLACES), 'RAM_FIRST', 'RAM_WORD', 'RAM_FIRST_TO', 'RAM_WORD_TO', *END_AT,
           'RAIL_US', 'PLL_US', 'STORES', 'STEPS', 'PHASE']
NAMES = HEAD_NAMES + A_NAMES + WAY_NAMES + B_NAMES + C_NAMES
AT = {n: i for i, n in enumerate(NAMES)}
assert [len(x) for x in (HEAD_NAMES, A_NAMES, WAY_NAMES, B_NAMES, C_NAMES)] == [30, 53, 28, 152, 59] and len(AT) == 322 and len(TABLE) == 115
assert [x[0] for x in FIFO] == LABELS and [x[0] for x in MEMORY] == [*(f'M{i}' for i in range(1, 10)), 'N1', 'L1'] and len(STEP_NAMES) == STEPS + 1
assert sorted(NEW) == sorted(NEW_LABELS) and all(tuple(row) == tuple(NEW[label]) for label, *row in WHOLE if label in NEW)      # E1, E2 twice
assert len(WINDOW_VA) == 148 and PAUSE * MARK_LOADS <= 1000 * min(w['ms'] for w in STOCK['longest_waits'].values())
assert MARKS[-1] == (RESULT_AT, PAYLOAD) and [len(x) for x in LANDS] == [c['words'] for c in COPIES] and STOCK['pattern'] == f'address ^ {PATTERN:08x}'
assert len(LANDED) == sum(map(len, LANDS)) and not SOURCE_PAGES & {at >> 12 for at in LANDED} and not any(at in LANDED for at in TABLE_WORDS)
middle = lambda phase: B_NAMES if phase >= 11 else WAY_NAMES + KEPT_NAMES if phase >= 8 else A_NAMES if phase else []
shown = lambda phase: HEAD_NAMES + middle(phase) + C_NAMES             # what is printed, in this order
SCREEN, HEADER_LINES = (64, 96), 11    # rows and columns of the panel console; rows the firmware prints first (2026-12-23 photo)
TITLE = 'Mocha R7 | GK20A copy engine probe | WRITES power state, GPU and 1 MB of RAM'
BEGIN = 'begin schema=gpu-copy-engine/1'
TAIL = 'Mocha R7 | not continuing | hold POWER to switch off'
START_LINES = ['s gpu_rg={S_GPU_RG} enb_x={S_ENB_X} rst_x={S_RST_X} pllp_outc={S_PLLP_OUTC} ctrl1={S_CTRL1}',
               's stat1={S_STAT1} chip={S_CHIP} r44={S_R44} r28={S_R28} r2b={S_R2B}']
END_LINES = ['e gpu_rg={E_GPU_RG} enb_x={E_ENB_X} rst_x={E_RST_X} pllp_outc={E_PLLP_OUTC} ctrl1={E_CTRL1}',
             'e stat1={E_STAT1} r44={E_R44} r28={E_R28} r2b={E_R2B}',
             't stat1={T_STAT1} rst_x={T_RST_X} pllp_outc={T_PLLP_OUTC} r28={T_R28} r2b={T_R2B}',
             't gpu_rg={T_GPU_RG} rst_x={T_RST_X2} ctrl1={T_CTRL1}',
             'boot0={BOOT0} stage={STAGE} restored={RESTORED}']
rows_of = lambda letter, names: [letter + ''.join(' {%s}' % n for n in names[i:i + 10]) for i in range(0, len(names), 10)]
A_LINES, M_LINES, B_LINES, C_LINES = (rows_of(letter, names) for letter, names in (
    ('a', A_NAMES), ('m', WAY_NAMES + KEPT_NAMES), ('b', B_NAMES), ('c', C_NAMES)))
lines_of = lambda phase: END_LINES + (B_LINES if phase >= 11 else M_LINES if phase >= 8 else A_LINES if phase else []) + C_LINES
STAGE_TEXT = ['start state differs or step 1 failed', 'step 2 (assert reset) failed', 'step 3 (clock) failed',
              'step 4 (rail on) failed', 'step 5 (remove clamp) failed', 'step 6 (release reset) failed',
              'step 7 (let memory client go) failed', 'stopped before BOOT_0 was read', 'BOOT_0 was read']


class Failure(ValueError):
    pass


class Values(dict):
    """The printed values by name. One that is not printed counts as not read."""

    def __missing__(self, name):
        need(name in AT, f'no value is called {name}')
        return NOT_READ


def need(ok, message):
    if not ok:
        raise Failure(message)


def u32(v):
    return v & 0xffffffff


def error_word(x):
    """badxxxxx, the usual nvgpu PRI error pattern."""
    return x >> 20 == 0xbad


def silent(x):
    """What a register that does not answer reads as."""
    return error_word(x) or x == 0xffffffff


def checksum(values):
    s = 0
    for v in values:
        s = ((s << 1 | s >> 31) & 0xffffffff) ^ v
    return s


def seen_bit(word, bit):
    """Whether a flag register was read, answered, and showed this bit."""
    return word != NOT_READ and not silent(word) and bool(word & bit)


# ---------------------------------------------------------------------------
# The model

FIELD = dict(clamp=1, enb=0x01020000, rst=0, pllp=PLLP_FOUND, ctrl=0, chip=0, r44=0x10, r28=0x00, r2b=0x42)
# GK20A words before the first load. Those of the steps before were read on the tablet on 2026-12-23; the words of the units between the
# GPU and the memory, and all of the graphics unit, the channel and the command unit, are invented, except pbdma_status_0.
WORDS = dict(mc_enable=EN_FOUND, gpc2clk_out=CLK_FOUND, sel_vco=0, gpcpll_cfg=0, gpcpll_coeff=COEFF_FOUND, ringmaster_command=0,
             sys_decode_config=0, clk_cntr_cfg=0, mc_enable_pb=1, timer_pri_timeout=0x80000100, mc_intr_en_0=0, mc_intr_en_1=0,
             fifo_intr_0=0, fifo_intr_runlist=0, pbdma_intr_0=0, pbdma_intr_1=0, eng_runlist_0=0, pbdma_map_0=1, fifo_intr_en_0=0,
             fifo_intr_en_1=0, pbdma_intr_stall=0xefffffff, pbdma_intr_en_0=0, pbdma_intr_en_1=0, fifo_fb_timeout=0x800003ff,
             pbdma_timeout=0x000003ff, fifo_pb_timeout=0x80007fff, fifo_eng_timeout=0x803fffff, fifo_bar1_base=0,
             fb_mmu_ctrl=0x01000801, fb_mmu_debug_ctrl=0x00000040, fb_mmu_vpr_info=0x00000003, tstg_cfg1=0x00120004,
             ltss_intr=0x00000200, bus_bar1_block=0, fb_mmu_invalidate_pdb=0, fb_mmu_invalidate=0,
             gr_gpfifo_ctl=0x00000100, gr_status=0x00000006, gr_engine_status=0x00000100, gr_intr=0, gr_exception=0x00000400,
             ccsr_channel=0x02070100, ccsr_channel_inst=0x00012345, runlist_base=0x0000abcd, runlist=0, sched_disable=0,
             error_sched_disable=0, preempt=0, pbdma_status_0=0x00720000, engine_status_0=0x00000300, engine_status_1=0x00000500,
             pbdma_gp_get=0, pbdma_gp_put=0, pbdma_put=0x21, pbdma_get=0x22, pbdma_gp_fetch=0x23, pbdma_pb_header=0x24, pbdma_hdr_shadow=0x25,
             pbdma_method0=0x26, pbdma_data0=0x27, pbdma_target=0x28, pbdma_channel=0x29, pbdma_status=0x2a, sched_error=0, bind_error=0,
             chsw_error=0, ce2_intr_status=0, therm_gate_ctrl_1=0x00000024, pbdma_hce_ctrl=0, ce2_launch_error=0,
             mmu_fault_id=0, **{f'fault_{unit:02x}_{part}': unit << 8 | k for unit in FAULT_UNITS for k, part in enumerate(FAULT_PARTS)})
MC_WORDS = ((0x00000200, 0x02000051, 0x81234560),) * 2                  # the error record before and after; invented
PDE, PTE, LIMIT_VIOL, UNBOUND, RO_VIOL, BAD_APERTURE, BAD_KIND = 0, 2, 3, 4, 6, 10, 12        # fault_type_descs in fifo_gk20a.c
HOST_CPU, HOST, CE2 = 7, 6, 0x19        # hub_client_descs there: who asked, the window, the command unit or the copy engine
TIME = 0x0000000bffa40000               # the GPU's clock when the model starts; invented, and its low half runs over between the two looks
COPY_CLASS, COPY_SUBCHANNEL = 0xa0b5, 4                                 # cla0b5.h; nouveau_dma.h
HOW = 0x386                             # the only way to copy that the model knows: by lines, between addresses of the page tables
# Bits that show for the first loads of a register: name of the wait, register, bit, how many loads if nothing else is said. The first load
# of each belongs to a reading before the wait.
COUNTED = [('engine0', 'engine_status_0', 31, 2), ('engine1', 'engine_status_1', 31, 2), ('switch', 'engine_status_0', 15, 4),
           ('graphics', 'gr_engine_status', 0, 2)]
# The registers that Board.answer() gives a meaning of their own.
# While the probe waits it repeats a round of loads or looks and a pause. WAIT, LOOK, LOAD: the kinds of access in it. The registers of which
# Board.quiet() knows how long the same answer comes, and the waits that a load of them counts for.
WAIT, LOOK, LOAD = range(3)
POLLED = {'engine_status_0': (), 'engine_status_1': (), 'mc_enable': (), 'gr_status': (), 'gr_engine_status': (), 'sel_vco': (),
          'preempt': ('preempt',), 'eng_runlist_0': ('runlist',), 'fifo_intr_0': ('event', 'interrupt')}
SPECIAL = {'bus_intr_0', 'save_0', 'save_1', 'mc_intr_0', 'timer_time_0', 'timer_time_1', *(NAME[off] for off in W1C), 'flush_fb_flush', 'flush_l2_system_invalidate',
           'ltc0_g_elpg', 'eng_runlist_0', 'preempt', 'fb_mmu_ctrl', 'gpcpll_cfg', 'gpcpll_coeff', 'start_results', 'sel_vco', 'clk_cntr_cnt'}


QUIET_ROUNDS, LONGEST = 30000, 500000    # more rounds than any wait has; more accesses than any scenario makes
ENTRIES = {}                            # every different entry of a log once: a long wait makes the same two a hundred thousand times


class Board:
    """SoC registers, PMIC bytes, the GK20A words involved, the block of RAM and what the GPU does with it. Knobs in sc make one
    thing misbehave:
    words      GK20A words before the first load
    at_gate, at_look, at_open, at_empty, at_bound    words that change on their own: after the count, after F2, after M2, with M9,
               when the translation cache is empty
    at_on, at_bind, at_taken, at_start, at_done, at_free    the same after P2, after R1, when the first runlist is taken, with G3, when
               the command is through, when the empty runlist is taken
    up_...     the same moments: flags that come up on top of what is there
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
    stops_at   'ring': the command unit never fetches the ring; (n, k): it stops before the k-th word of what the n-th entry points to
    kept_in_l2 what the commands write stays in the L2 until a flush         unsaved   the channel's state is not written back
    also       {offset: word}: what else the commands change in the block    time      what the GPU's clock shows in the marks
    stuck_switch   which engine hangs when the channel is to go to the copy engine
    refuses    {(entry, k): bit} the command unit takes the k-th word of that entry for wrong and sets this bit of its second flag word
    launch_error   {n: code}: the engine refuses the n-th copy         goes_on   and yet goes on with what follows
    halts      n: the n-th copy is taken and nothing follows           never_idle   n: it is done, but the engine does not say so
    lost_page  (n, address): the n-th copy does not find this page     late_data    {n}: these copies are not waited for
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
        self.last, self.kept = {}, {}      # what each register gave last; and before the n-th store, if it keeps bits of it
        self.since_enable = None           # cfg loads since the PLL was enabled
        self.locked = False
        self.vco, self.vco_loads = self.gpu[OFF['sel_vco']], None        # what it reads; loads since the last store
        self.count = self.count_loads = self.store_us = 0
        self.stores, self.stored = [], set()
        self.open = DISTINCT
        self.ram = (ctypes.c_uint32 * (BLOCK_SIZE // 4))()
        ctypes.memset(self.ram, 0x99, BLOCK_SIZE)                        # whatever was there
        self.caches, self.fresh, self.compared = [], False, False        # fresh: filled in and not looked at yet
        self.waits, self.left, self.running = Counter(), {}, set()       # started so far; loads to come; not over yet
        self.dirty, self.clean = {}, {}    # L2: words not yet in the RAM, words kept from it
        self.pages = None                  # page directory the translation cache was emptied for
        self.window_loads = self.window_stores = 0
        self.outside, self.stray = [], []  # GPU loads and stores outside the block
        self.list, self.unit = [], None    # channels of the runlist that was taken; what the command unit is at
        self.started, self.wrote = 0, set()                              # stores to the GP_PUT; where the command unit wrote
        self.on_the_way, self.landed = [], []                            # what the copy engine has yet to write; where it wrote, and how much
        self.launches, self.began = 0, 0                                 # copies so far; the GPU's clock at "start"
        self.hung, self.due = False, None                                # the channel does not leave its engine; when a stuck switch is reported
        self.shown, self.flushed = '', True
        self.log, self.at, self.when = [], [], []         # accesses; how much text was out before each; at what time
        self.problems = []
        busy, never, self.counted = sc.get('busy', {}), sc.get('never', ()), {}                      # COUNTED: how many loads of a register show which bits
        for wait, reg, bit, usual in COUNTED:
            loads = float('inf') if (wait, 1) in never else busy if isinstance(busy, int) else busy.get(wait, usual)
            self.counted.setdefault(reg, []).append((loads, 1 << bit))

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
        self.log.append(ENTRIES.setdefault(entry, entry))
        self.at.append(len(self.shown))
        self.when.append(self.us)

    def clock(self):
        """timer_get_us(): what was waited, and a little for each time it was asked. It wraps during the run."""
        self.note('t')
        self.clocks += 1
        return (0xfffffa00 + self.us + 0x345 * self.clocks) & 0xffffffff

    def gpu_clock(self):
        """The clock of the GPU, in its ns: it runs with the other one, 32 at a time."""
        return TIME + TICKS * (self.us + 0x345 * self.clocks) & ~31

    # -- the block of RAM, as the CPU uses it ---------------------------------
    def cache(self, *what):
        self.note('cache', *what)
        self.caches.append(('cache', *what))
        if self.fresh or self.r28 & 3:
            self.problems.append(f'cache operation {what[0]} on a block in use')

    def ram_use(self, what, n=0):
        """A routine of gpu-copy.c that works on the block is about to run. The accesses are its own; it does them after this."""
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
        if what == 'look' and n == RESULT_AT and self.active():
            self.pending('result')                                       # each look at the last mark is one step of time for the commands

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
            self.dirty.clear()                                           # what the L2 still had is gone, and what was on its way to it
            self.on_the_way.clear()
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

    def enabled(self):
        """mc_enable as it answers now."""
        return self.over.get(OFF['mc_enable'], self.gpu[OFF['mc_enable']])

    def reach(self, what, off):
        """What must hold before any access to this GK20A word."""
        if not (self.active() and not self.ctrl & MC_GPU and self.boot0_reads == 1):
            self.problems.append(f'GK20A {what} of {off:06x} while not powered, released and identified')
        if 0x120000 <= off < 0x140000 and not self.ring_on():
            self.problems.append(f'GK20A {what} of {off:06x} while the priv ring is disabled')
        if 0x2000 <= off < 0x4000 or 0x40000 <= off < 0x42000 or 0x106000 <= off < 0x107000 or 0x800000 <= off < 0x801000:
            if not self.fifo_reset_done():                               # the copy engine comes on with the same store
                self.problems.append(f'GK20A {what} of {off:06x} before PFIFO was switched on')
            elif what == 'store' and not self.gpu[OFF['mc_enable']] & 0x100:
                self.problems.append(f'GK20A store to {off:06x} although PFIFO did not come on')
        if 0x70000 <= off < 0x71000 or 0x100000 <= off < 0x101000 or 0x140000 <= off < 0x180000:
            if not self.way_open():
                self.problems.append(f'GK20A {what} of {off:06x} before the units to the memory were switched on')
            elif what == 'store' and self.gpu[OFF['mc_enable']] & MEMORY_PATH != MEMORY_PATH:
                self.problems.append(f'GK20A store to {off:06x} although a unit to the memory did not come on')
        if 0x400000 <= off < 0x420000:
            if (OFF['mc_enable'], EN_ALL) not in self.stores:
                self.problems.append(f'GK20A {what} of {off:06x} before the graphics unit was switched on')
            elif what == 'store' and off != OFF['gr_gpfifo_ctl'] and not self.enabled() & 0x1000:
                self.problems.append(f'GK20A store to {off:06x} although the graphics unit did not come on')
        if off >= WINDOW:
            way = ('fb_flush', 'l2', 'space', 'empty')
            if not self.started and self.running & set(way) or self.waits['fb_flush'] < 2 or any(self.waits[w] != 1 for w in way[1:]):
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

    def happens(self, moment):
        """What the scenario lets change on its own now."""
        self.over.update({OFF[n]: w for n, w in self.sc.get('at_' + moment, {}).items()})
        for n, w in self.sc.get('up_' + moment, {}).items():
            self.gpu[OFF[n]] |= w

    # -- the waits of the stock code -----------------------------------------
    def begin(self, wait):
        self.waits[wait] += 1
        busy = self.sc.get('busy', 1)
        self.left[wait] = busy if isinstance(busy, int) else busy.get(wait, 1)
        if (wait, self.waits[wait]) in self.sc.get('never', ()) or wait == 'preempt' and self.hung:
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
            self.happens('bound')
        if wait == 'runlist':
            self.take_runlist()
        if wait == 'event':                                              # it is latched in two places
            self.gpu[OFF['fifo_intr_runlist']] |= 1
            self.gpu[OFF['fifo_intr_0']] |= TAKEN
        if wait == 'result':
            self.execute()
            self.happens('done')
        if wait == 'interrupt':
            self.gpu[OFF['fifo_intr_0']] |= FINISHED
        if wait == 'preempt':
            self.save()
        return False

    def still(self, name):
        """The bits of COUNTED that this load of a register still shows."""
        so_far = self.loads[name]
        return sum([bit for loads, bit in self.counted[name] if so_far <= loads])

    def quiet(self, accesses):
        """How many more rounds of these accesses find everything as this one did, but for what repeat() counts. (kind, pc, what, answer);
        the last one is the pause."""
        names = Counter(NAME[what - BOOT0] for kind, _, what, _ in accesses[:-1] if kind == LOAD)
        if self.problems or not self.flushed or names.keys() - POLLED.keys() or 'late' in self.sc and 'fifo_intr_0' in names or \
                any(name in names for name, _ in self.sc.get('nth', ())):
            return 0
        most, each = [QUIET_ROUNDS], []                                  # each: (what may still come, how much of it a round takes)
        if names and self.due is not None:
            most.append((self.due - self.us - 1) // accesses[-1][2])
        for name, n in names.items():
            each += [(self.left[wait], n) for wait in POLLED[name] if wait in self.running]
            each += [(loads - self.loads[name], n) for loads, _ in self.counted.get(name, ()) if loads >= self.loads[name]]
            if name == 'sel_vco' and self.vco_loads is not None:
                late = self.sc.get('vco_on', 2) if self.gpu[OFF[name]] else self.sc.get('vco_off', 0)
                if late != 'never' and late >= self.vco_loads:
                    each.append((late - self.vco_loads, n))
        looks = sum(kind == LOOK and what == RESULT_AT for kind, _, what, _ in accesses)
        if looks and self.active() and 'result' in self.running:
            each.append((self.left['result'], looks))
        return min(most + [left // n for left, n in each if left != float('inf')])

    def many(self, entries):
        """Accesses that are only noted, at once."""
        self.log.extend([ENTRIES.setdefault(entry, entry) for entry in entries])
        self.at.extend([len(self.shown)] * len(entries))
        self.when.extend([self.us] * len(entries))

    def repeat(self, accesses, rounds):
        """That many rounds which quiet() allows, at once."""
        entries, when, us = [], [], self.us
        for kind, _, what, _ in accesses:
            entry = ('d', what) if kind == WAIT else ('ram', 'look', what) if kind == LOOK else ('g', what - BOOT0)
            entries.append(ENTRIES.setdefault(entry, entry))
            when.append(us)
            if kind == WAIT:
                us += what
            elif kind == LOAD:
                name = NAME[what - BOOT0]
                self.word_loads += rounds
                self.loads[name] += rounds
                for wait in self.running.intersection(POLLED[name]):
                    self.left[wait] -= rounds
                if name == 'sel_vco' and self.vco_loads is not None:
                    self.vco_loads += rounds
            elif what == RESULT_AT and self.active() and 'result' in self.running:
                self.left['result'] -= rounds
        step = us - self.us
        self.log.extend(entries * rounds)
        self.at.extend([len(self.shown)] * (rounds * len(entries)))
        self.when.extend([at + step * n for n in range(rounds) for at in when])
        self.us += step * rounds

    # -- the way from the GPU to the RAM ---------------------------------------
    def word_of(self, address):
        """What the GPU finds in the memory."""
        if BLOCK <= address < BLOCK + BLOCK_SIZE:
            return self.ram[(address - BLOCK) // 4]
        self.outside.append(address)
        return 0xdeadbeef

    def seen(self, address):
        """What the GPU finds there with what the L2 still has."""
        return self.dirty[address] if address in self.dirty else self.word_of(address)

    def translate(self, va, block):
        """(address, volatile, read only) of an address by the page tables of an instance block, as they are in the RAM now; or the type
        of MMU fault. My reading of hw_ram_gk20a.h and hw_gmmu_gk20a.h."""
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

    def through_window(self, va):
        """The same for a window offset. My reading of hw_bus_gk20a.h."""
        bind = self.sc.get('bind_to', self.gpu[OFF['bus_bar1_block']])
        if not bind >> 31:                                               # bit 31: through page tables; 29:28: where the block is
            return UNBOUND
        return BAD_APERTURE if bind >> 28 & 3 else self.translate(va, (bind & 0x0fffffff) << 12)

    def mmu_fault(self, va, kind, unit=4, client=HOST_CPU, block=None, write=False):
        """bit 28 of fifo_intr_0, and the record of the unit: 4 is BAR1, 7 the command unit, 1b the copy engine. The first one stays."""
        inst = self.gpu[OFF['bus_bar1_block']] & 0x0fffffff if block is None else block >> 12
        self.gpu[OFF['fifo_intr_0']] |= MMU_FAULT
        if self.gpu[OFF['mmu_fault_id']] >> unit & 1:
            return self.sc.get('fault_word', 0xffffffff)
        self.gpu[OFF['mmu_fault_id']] |= 1 << unit
        for part, word in zip(FAULT_PARTS, (inst, va & 0xffffffff, va >> 32, client << 8 | write << 7 | 1 << 6 | kind)):
            self.gpu[OFF[f'fault_{unit:02x}_{part}']] = word
        return self.sc.get('fault_word', 0xffffffff)

    def deliver(self, address, word):
        """A word of the GPU arrives in the RAM."""
        if BLOCK <= address < BLOCK + BLOCK_SIZE:
            self.ram[(address - BLOCK) // 4] = word
        else:
            self.stray.append(address)

    def bytes_at(self, address, size):
        """What the GPU finds there, with what the L2 still has and what is on its way."""
        if BLOCK <= address and address + size <= BLOCK + BLOCK_SIZE:
            data = bytearray(ctypes.string_at(ctypes.addressof(self.ram) + address - BLOCK, size))
        else:
            self.outside.append(address)
            data = bytearray(size)
        for at, part in ((at, struct.pack('<I', word)) for at, word in self.dirty.items()) if self.dirty else ():
            for k in range(max(at, address), min(at + 4, address + size)):
                data[k - address] = part[k - at]
        for at, part in self.on_the_way:
            for k in range(max(at, address), min(at + len(part), address + size)):
                data[k - address] = part[k - at]
        return bytes(data)

    def arrive(self):
        """What the copy engine has written gets to the RAM, or into the L2."""
        for address, data in self.on_the_way:
            self.landed.append((address, len(data)))
            if self.sc.get('kept_in_l2'):
                self.dirty.update({address + 4 * k: word for k, (word,) in enumerate(struct.iter_unpack('<I', data))})
            elif BLOCK <= address and address + len(data) <= BLOCK + BLOCK_SIZE:
                ctypes.memmove(ctypes.addressof(self.ram) + address - BLOCK, data, len(data))
            else:
                self.stray.append(address)
        self.on_the_way.clear()

    def write_back(self, n):
        """The L2 hands its new words to the RAM; n: which flush."""
        self.arrive()
        for address, word in list(self.dirty.items()):
            if (n, address - BLOCK) not in self.sc.get('unwritten', ()):
                self.deliver(address, word)
                del self.dirty[address]

    def window_load(self, va):
        self.window_loads += 1
        self.gpu[OFF['fifo_intr_0']] |= self.sc.get('flag_at', {}).get(self.window_loads, 0)
        if self.window_loads in self.sc.get('load_bad', {}):
            return self.sc['load_bad'][self.window_loads]
        found = self.through_window(va)
        if isinstance(found, int):
            return self.mmu_fault(va, found)
        address, volatile, _ = found
        if address in self.dirty or volatile and self.sc.get('l2') != 'keeps':
            return self.seen(address)
        return self.clean.setdefault(address, self.word_of(address))

    def window_store(self, va, value):
        self.window_stores += 1
        if self.window_stores in self.sc.get('lost', ()):
            return
        found = self.through_window(va)
        if isinstance(found, int) or found[2]:
            self.mmu_fault(va, found if isinstance(found, int) else RO_VIOL)
            return
        self.clean.pop(found[0], None)
        self.dirty[found[0]] = value
        if self.sc.get('l2') == 'through':
            self.write_back(0)
        for at, word in self.sc.get('wild', {}).get(self.window_stores, {}).items():
            self.ram[at // 4] = word
        base = self.gpu[OFF['fifo_bar1_base']]                           # PFIFO listens to stores to every GP_PUT, once it was told where
        at = va - ((base & 0x0fffffff) << 12)
        if base >> 28 & 1 and 0 <= at < 0x10000 and at % 0x200 == 0x8c:
            self.go(at // 0x200)

    # -- the runlist, the command unit and the copy engine ----------------------
    def take_runlist(self):
        """The scheduler reads the runlist it was given: two words for each channel. My reading of hw_fifo_gk20a.h."""
        base, length = (self.gpu[OFF['runlist_base']] & 0x0fffffff) << 12, self.gpu[OFF['runlist']] & 0xffff
        self.list = [self.seen(base + 8 * k) & 0xfff for k in range(length)]
        self.gpu[OFF['eng_runlist_0']] = length
        self.begin('event')
        self.happens('taken' if self.waits['runlist'] == 1 and length else 'free')

    def go(self, channel):
        """Work was announced for a channel. The command unit takes its instance block if it is on the runlist, bound and enabled. My
        reading of hw_ram_gk20a.h, hw_ccsr_gk20a.h and hw_pbdma_gk20a.h."""
        bound, state = self.gpu[OFF['ccsr_channel_inst']], self.gpu[OFF['ccsr_channel']]
        if channel != CHANNEL or channel not in self.list or not bound >> 31 or not state & 1 or self.gpu[OFF['sched_disable']] & 1:
            return
        block = (bound & 0x0fffffff) << 12
        word = lambda at: self.seen(block + at)
        if word(0x10) != 0xface:
            return self.unit_error(1 << 31)                              # signature
        userd = (word(0x0c) & 0xff) << 32 | word(0x08) & 0xfffffe00
        self.unit = dict(block=block, userd=userd, ring=(word(0x4c) & 0xff) << 32 | word(0x48) & 0xfffffff8,
                         entries=1 << (word(0x4c) >> 16 & 0x1f), get=word(0x14), at=0, classes={}, copy={})
        self.began = self.gpu_clock()
        self.unit['put'] = self.seen(userd + 0x8c) % self.unit['entries']
        self.show(pbdma_gp_put=self.unit['put'], pbdma_gp_get=self.unit['get'], pbdma_status_0=0x2000 | channel, pbdma_channel=0x2000 | channel)
        self.begin('result')

    def show(self, **words):
        self.gpu.update({OFF[n]: w for n, w in words.items()})

    def unit_error(self, bits, which=0):
        """The command unit reports an error of its own, in one of its two flag words."""
        self.gpu[OFF[f'pbdma_intr_{which}']] |= bits
        self.gpu[OFF['fifo_intr_0']] |= UNIT_ERROR

    def fetch(self, va):
        """A word for the command unit, through the page tables of its channel; None after an MMU fault."""
        found = self.translate(va, self.unit['block'])
        if isinstance(found, int):
            self.mmu_fault(va, found, 7, HOST, self.unit['block'])
            return None
        return self.seen(found[0])

    def execute(self):
        """The command unit works off the ring. My reading of open-gpu-doc/cla06f.h."""
        unit, stop, refuses = self.unit, self.sc.get('stops_at'), self.sc.get('refuses', {})
        entry = 0
        while unit['get'] != unit['put'] and stop != 'ring':
            low = self.fetch(unit['ring'] + 8 * unit['get'])
            high = None if low is None else self.fetch(unit['ring'] + 8 * unit['get'] + 4)
            if high is None:
                return
            unit['get'] = (unit['get'] + 1) % unit['entries']
            at, length = (high & 0xff) << 32 | low & 0xfffffffc, high >> 10 & 0x1fffff
            self.show(pbdma_gp_get=unit['get'], pbdma_gp_fetch=unit['get'], pbdma_put=(at + 4 * length) & 0xffffffff)
            count = method = where = 0
            for k in range(length):
                word = self.fetch(at + 4 * k) if (entry, k) != stop else None
                if word is None:
                    return
                unit['at'] = at + 4 * k + 4
                self.show(pbdma_get=unit['at'] & 0xffffffff)
                if count:
                    self.show(pbdma_method0=0x80000000 | where << 16 | method, pbdma_data0=word)
                    if (entry, k) in refuses:
                        return self.unit_error(1 << refuses[entry, k], 1)
                    if not self.method(where, method, word):
                        return
                    count, method = count - 1, method + 4
                elif word >> 29 in (1, 4):                               # a header: so many words for this method and the ones after it,
                    where, count, method = word >> 13 & 7, word >> 16 & 0x1fff, (word & 0xfff) << 2
                    self.show(pbdma_pb_header=word, pbdma_hdr_shadow=word)
                    if word >> 29 == 4:                                  # or one that brings its short word along
                        self.show(pbdma_method0=0x80000000 | where << 16 | method, pbdma_data0=count)
                        if (entry, k) in refuses:
                            return self.unit_error(1 << refuses[entry, k], 1)
                        if not self.method(where, method, count):
                            return
                        count = 0
                elif word:                                               # a zero is passed over
                    return self.unit_error(1 << 18)                      # pbentry
            entry += 1
        for at, word in self.sc.get('also', {}).items():
            self.ram[at // 4] = word

    def method(self, where, method, word):
        """One method, by its subchannel; whether the command unit goes on. Those below 0x100 are its own, the others are for an engine."""
        unit = self.unit
        if method == 0:
            return self.take_engine(where, word)
        if method >= 0x100:
            if where not in unit['classes']:
                return self.unit_error(1 << 4, 1)                        # no class there
            if 0x400 <= method <= 0x41c:
                unit['copy'][method] = word
                return True
            return self.copy(word) if method == 0x300 else self.unit_error(1 << 3, 1)
        if method in (0x10, 0x14, 0x18):
            unit[method] = word
        elif method == 0x1c and word & 15 == 2:                          # release: the payload, a zero, the time; or the payload alone
            if not word >> 20 & 1 and not self.engine_idle():
                return False
            va = (unit.get(0x10, 0) & 0xff) << 32 | unit.get(0x14, 0) & 0xfffffffc
            found = self.translate(va, unit['block'])
            if isinstance(found, int) or found[2]:
                self.mmu_fault(va, found if isinstance(found, int) else RO_VIOL, 7, HOST, unit['block'], True)
                return False
            now = self.began + 32 * len(self.wrote) + sum(size for _, size in self.landed + [(0, len(d)) for _, d in self.on_the_way]) // 8 & ~31
            words = (unit.get(0x18, 0), 0, *self.sc.get('time', (now & 0xffffffff, now >> 32)))
            for k, w in enumerate(words[:1] if word >> 24 & 1 else words):
                self.wrote.add(found[0] + 4 * k)
                if self.sc.get('kept_in_l2'):
                    self.dirty[found[0] + 4 * k] = w
                else:
                    self.deliver(found[0] + 4 * k, w)
        elif method == 0x20:
            self.begin('interrupt')
        else:                                                            # waits for a semaphore for ever; or a method nobody serves
            if method != 0x1c or not word & 15:
                self.unit_error(1 << 21 if method < 0x100 else 1 << 23)
            return False
        return True

    def hang(self, engine=1, state=1):
        """An engine stays busy with the channel, and the channel does not leave it. state: 1 it is on it, 5 it is being loaded."""
        self.hung = True
        self.show(**{f'engine_status_{engine}': 1 << 31 | state << 13 | CHANNEL})
        return False

    def take_engine(self, where, word):
        """A class is set for a subchannel: the channel goes to the engine that serves it. One that hangs in this is reported when the
        time of fifo_eng_timeout is over, in us on the clock of the GPU."""
        if word & 0xffff != COPY_CLASS or where != COPY_SUBCHANNEL:
            return self.unit_error(1 << 4, 1)
        if 'stuck_switch' in self.sc:
            limit = self.gpu[OFF['fifo_eng_timeout']]
            self.due = self.us + (limit & 0x7fffffff) * 1000 // TICKS if limit >> 31 else None
            return self.hang(self.sc['stuck_switch'], 5)
        self.unit['classes'][where] = word & 0xffff
        self.show(engine_status_1=1 << 13 | CHANNEL)
        return True

    def engine_idle(self):
        """A mark waits until the engine has done all it was given. Whether that ever comes."""
        if self.launches and self.sc.get('never_idle') == self.launches:
            self.arrive()
            return self.hang()
        if self.launches not in self.sc.get('late_data', ()):
            self.arrive()
        return True

    def copy(self, how):
        """One copy, line by line. My reading of open-gpu-doc/cla0b5.h; what the engine says to wrong words is invented."""
        self.launches += 1
        n, sc, block, regs = self.launches, self.sc, self.unit['block'], self.unit['copy']
        if how >> 12 & 3:
            return self.unit_error(1 << 2, 1)                            # physical addresses: this channel is not privileged
        source, target = ((regs.get(a, 0) & 0xff) << 32 | regs.get(a + 4, 0) for a in (0x400, 0x408))
        pitch_in, pitch_out = (x - (x >> 31 << 32) for x in (regs.get(a, 0) for a in (0x410, 0x414)))
        length, lines = regs.get(0x418, 0), regs.get(0x41c, 0)
        wrong = 2 if how != HOW or not length or not lines else 4 if lines > 1 and length > abs(pitch_in) else 6 if lines > 1 and length > abs(pitch_out) else 0
        wrong = sc.get('launch_error', {}).get(n, wrong)
        if wrong:
            self.show(ce2_intr_status=4, ce2_launch_error=wrong)
            return True if sc.get('goes_on') else self.hang()
        if sc.get('halts') == n:
            return self.hang()
        for k in range(lines):
            at = 0
            while at < length:
                here, there = source + k * pitch_in + at, target + k * pitch_out + at
                size = min(length - at, 0x1000 - here % 0x1000, 0x1000 - there % 0x1000)
                places = []
                for va, write in ((here, False), (there, True)):
                    found = PTE if sc.get('lost_page') == (n, va & ~0xfff) else self.translate(va, block)
                    if isinstance(found, int) or write and found[2]:
                        self.mmu_fault(va, found if isinstance(found, int) else RO_VIOL, 0x1b, CE2, block, write)
                        return self.hang()
                    places.append(found[0])
                self.on_the_way.append((places[1], self.bytes_at(places[0], size)))
                at += size
        return True

    def save(self):
        """The channel leaves the command unit: its state goes to its instance block, and how far it came in the ring to its USERD."""
        unit, self.unit = self.unit, None
        self.running.discard('result')
        self.show(pbdma_status_0=WORDS['pbdma_status_0'], engine_status_1=WORDS['engine_status_1'])
        if unit is None or self.sc.get('unsaved'):
            return
        for address, word in {unit['block']: unit['put'], unit['block'] + 0x14: unit['get'], unit['block'] + 0x18: unit['at'] & 0xffffffff,
                              unit['userd'] + 0x88: unit['get']}.items():
            self.wrote.add(address)
            self.dirty[address] = word
        if self.sc.get('l2') == 'through':
            self.write_back(0)

    # -- GK20A loads and stores ----------------------------------------------
    def load(self, off):
        """A GK20A register load, or one through the window. Synthetic values."""
        self.word_loads += 1
        self.note('g', off)
        self.reach('load', off)
        if self.due is not None and self.us >= self.due:                 # the switch has taken too long
            self.due = None
            self.gpu[OFF['fifo_intr_0']] |= SCHED_ERROR
            self.show(sched_error=SWITCH_TIMEOUT)
        name = NAME[off]
        if off == OFF['clk_cntr_cnt']:
            self.count_loads += 1
        self.loads[name] += 1
        value = self.last[off] = self.sc.get('nth', {}).get((name, self.loads[name]), self.answer(off, name))
        if off == OFF['clk_cntr_cnt'] and self.count_loads == 2:
            self.happens('gate')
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
        if 0x400000 <= off < 0x420000 and not self.enabled() & 0x1000:
            return self.fault(off, 0xbadf3000)                           # the graphics unit is not on
        if name not in SPECIAL:
            return self.plain(off, name)
        if name == 'bus_intr_0':
            return self.sc.get('bus_pre', 0) | self.bus | self.flag(off)
        if name in ('save_0', 'save_1'):
            return (self.save0 if name == 'save_0' else self.save1) | self.flag(off)
        if name == 'fifo_intr_0':
            for wait in ('event', 'interrupt'):
                self.pending(wait)
        if name == 'mc_intr_0':                                          # the interrupt of a command goes to the other tree
            fifo = self.fifo_reset_done() and any(self.flag(x) & ~(FINISHED if NAME[x] == 'fifo_intr_0' else 0) for x in W1C)
            copying = self.fifo_reset_done() and self.gpu[OFF['ce2_intr_status']] & 5              # bit 7 by the device table: 8403aa3e
            return (0x10000000 if self.bus else 0) | (0x100 if fifo else 0) | (0x80 if copying else 0) | self.flag(off)
        if name in ('timer_time_0', 'timer_time_1'):
            return self.gpu_clock() >> (32 if name == 'timer_time_1' else 0) & 0xffffffff
        if off in W1C:
            return self.flag(off)
        if name in ('flush_fb_flush', 'flush_l2_system_invalidate'):     # bit 0 pending, bit 1 outstanding
            return 3 if self.pending('fb_flush' if name == 'flush_fb_flush' else 'l2') else 0
        if name == 'ltc0_g_elpg':
            return 1 if self.pending('elpg') else 0
        if name == 'eng_runlist_0':                                      # bit 20 until it is taken, 15:0 its length
            return (1 << 20 if self.pending('runlist') else 0) | self.gpu[off]
        if name == 'preempt':
            return (1 << 20 if self.pending('preempt') else 0) | self.gpu[off]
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
        return self.plain(off, name)

    def plain(self, off, name):
        """A register that keeps what is stored to it, or shows what the tablet had."""
        if off in self.stored:
            return self.gpu[off] & self.sc.get('mask', {}).get(name, 0xffffffff) | self.sc.get('extra', {}).get(name, 0)
        return self.gpu[off] | self.still(name) if name in self.counted else self.gpu[off]

    def poke(self, off, value):
        """A GK20A register store, or one through the window: only the sequences above, and only in a state that makes sense."""
        self.note('gw', off, value)
        name, n = NAME[off], len(self.stores)
        found = self.last.get(off, 0)      # bits are kept as the load just before gave them
        self.open = [s for s in self.open if len(s) > n and s[n][0] == off and value == found & s[n][1] | s[n][2]]
        if not self.open:
            self.problems.append('GPU store not allowed here: %06x=%08x after %d' % (off, value, n))
        elif self.open[0][n][1]:
            self.kept[n] = found
        self.reach('store', off)
        early = off in (OFF['gpc2clk_out'], OFF['sel_vco'], OFF['gpcpll_cfg'], OFF['gpcpll_coeff'], OFF['ringmaster_command'],
                        OFF['sys_decode_config'], OFF['clk_cntr_cfg']) or name == 'mc_enable' and n < 5
        if name == 'mc_enable' and (value & MEMORY_PATH not in (0, MEMORY_PATH) or value & GRAPHICS not in (0, GRAPHICS)):
            self.problems.append('some units were switched on, but not all that belong together')
        if not early and not (self.vco == 1 and self.pll_on() and self.locked):
            self.problems.append(f'store {off:06x} while the GPU clock is not the locked PLL')
        if name == 'gpcpll_coeff' and self.gpu[OFF['gpcpll_cfg']] & 1:
            self.problems.append('coefficients changed while the PLL is enabled')
        if name == 'sel_vco' and value & 1 and not (self.pll_on() and self.locked and self.gpu[OFF['gpcpll_coeff']] == COEFF_SET and
                                                    self.gpu[OFF['gpc2clk_out']] == CLK_HALF):
            self.problems.append('clock switched to a PLL that is not locked at the set coefficients behind the 1:2 divider')
        if name == 'gpc2clk_out' and self.gpu[OFF['sel_vco']] == 1 and self.vco != 1:
            self.problems.append('divider restored before sel_vco read 1')
        if name == 'gpcpll_cfg' and not value & 1 and self.vco == 1 and self.vco_loads < VCO_LOADS and not silent(self.last[OFF['sel_vco']]):
            self.problems.append('PLL disabled while it drives the clock')
        if name == 'clk_cntr_cfg' and self.vco != 1:
            self.problems.append('GPU clock counted on bypass')
        self.sensible(name, value)
        first_fifo = name == 'mc_enable' and value == EN_FIFO and not self.fifo_reset_done()
        self.stores.append((off, value))
        self.stored.add(off)
        self.over.pop(off, None)
        if not early:
            self.store_us = self.us
        if off >= WINDOW:
            self.started += name == f'window_{PUT_WORD}'
            self.window_store(off - WINDOW, value)
            if name == f'window_{PUT_WORD}':
                self.happens('start')
            return
        if name == 'mc_enable' and self.sc.get('ring_bit') == 'stuck' and not value & 0x20:
            return
        if name == 'sys_decode_config' and self.sc.get('ring_error'):
            self.bus |= 4
        # the room in the queue is asked for after the L2 is through
        for wait in {'flush_fb_flush': ['fb_flush'], 'flush_l2_system_invalidate': ['l2', 'space'], 'fb_mmu_invalidate': ['empty'],
                     'ltcs_g_elpg': ['elpg'], 'runlist': ['runlist'], 'preempt': ['preempt']}.get(name, ()):
            self.begin(wait)
        if name == 'ringmaster_command' or name in self.sc.get('ignore', ()) or name in self.sc.get('ignore_zero', ()) and value == 0:
            return                         # the model's ring command completes at once and reads 0
        before = self.gpu.get(off, 0)
        if off in W1C:
            value = before & (~value | self.sc.get('sticky', {}).get(name, 0))
        elif name == 'ccsr_channel':       # bits 10 and 11 switch bit 0 on and off, 19:16 take what is stored; the rest is the unit's own
            value = before & 0xfff0f3fe | value & 0x000f0000 | (1 if value >> 10 & 1 else 0 if value >> 11 & 1 else before & 1)
        self.gpu[off] = value
        if first_fifo:
            self.happens('look')
        if value == EN_OPEN and name == 'mc_enable' and (off, EN_OPEN) not in self.stores[:-1]:
            self.happens('open')
        if value == EN_ALL and name == 'mc_enable':
            self.happens('on')
        if name == 'runlist_base':
            self.happens('bind')
        if name == 'fb_mmu_invalidate':
            self.happens('empty')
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

    def sensible(self, name, value):
        """What the stores of this step need besides their order: each is given to a unit that can do something with it."""
        reads = lambda n: self.gpu[OFF[n]]
        if name == 'runlist' and value & 0xffff and not (reads('ccsr_channel') & 1 and reads('ccsr_channel_inst') >> 31 and
                                                        not reads('ccsr_channel') >> 16 & 15 and reads('runlist_base') == new('R1')[0][2]):
            self.problems.append('a runlist was handed over, but its channel is not bound and enabled, or it is not where the list is')
        if name == f'window_{PUT_WORD}' and (self.started or not self.list or 'runlist' in self.running):
            self.problems.append('"start" without a runlist that was taken, or for the second time')
        if name in ('fifo_intr_runlist', 'fifo_intr_0') and value != 0xffffffff and not reads(name) & value and 'sticky' not in self.sc:
            self.problems.append(f'{name}: a flag is cleared that is not up: {value:08x}')
        if name.startswith('gr_') and value == 0 and (self.still('gr_engine_status') or not self.enabled() & 0x1000):
            self.problems.append(f'{name} cleared while the graphics unit is busy or off')
        if name == 'ccsr_channel_inst' and not value and reads('ccsr_channel') & 1 and 'ccsr_channel' not in self.sc.get('ignore', ()):
            self.problems.append('the binding was taken away from a channel that is enabled')


# ---------------------------------------------------------------------------
# An independent description of what the probe must do and print, from README.md and not from the C code

def until(b, v, name, over, limit, slot):
    """A wait for a register: how many loads did not end it, and the last word. One that does not answer ends it as not reached."""
    for n in range(limit):
        word = b.load(OFF[name])
        v[slot + '_LOADS'], v[slot + '_last'] = n, word
        if silent(word):
            return False
        if over(word):
            return True
        b.wait(PAUSE)
    v[slot + '_LOADS'] = limit
    return False


def error_record(b, v, prefix):
    for n, a in zip(MC_NAMES, MC_ERROR):
        v[prefix + n] = b.read(a)


def flush(b, v, slot):
    """M5: what the GPU has written arrives in the RAM."""
    b.poke(FLUSH[0], FLUSH[2])
    return until(b, v, 'flush_fb_flush', lambda w: w % 4 == 0, LIMIT['fb_flush'], slot)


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
        """sel_vco every 2 us, at most 50 ms; one that does not answer ends it."""
        for n in range(VCO_LOADS):
            v[loads], v[last] = n, b.load(OFF['sel_vco'])
            if v[last] == want:
                return True
            if silent(v[last]):
                return False
            b.wait(2)
        v[loads] = VCO_LOADS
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
    store('gpc2clk_out', CLK_FAST, 'PLL1_gpc2clk_out')
    store('gpc2clk_out', CLK_HALF, 'PLL2_gpc2clk_out', 2)
    store('sel_vco', 0, 'PLL3_sel_vco')
    b.say(' C4 C5')
    store('gpcpll_cfg', 0, 'PLL4_gpcpll_cfg')
    store('gpcpll_coeff', COEFF_SET, 'PLL5_gpcpll_coeff')
    b.say(' C6')
    started = b.clock()
    store('gpcpll_cfg', 1, 'PLL6_gpcpll_cfg')
    v['LOADS_WITHOUT_LOCK'] = LOCK_LOADS
    for n in range(LOCK_LOADS):
        cfg = v['LAST_gpcpll_cfg'] = b.load(OFF['gpcpll_cfg'])
        if cfg >> 20 == 0 and cfg & LOCK and cfg & 1:
            v['LOADS_WITHOUT_LOCK'] = n
            break
        b.wait(2)
    v['PHASE'] = 3

    def use_it():
        """From the switch to the PLL to S3; every return goes on with switching the PLL off."""
        if v['LOADS_WITHOUT_LOCK'] == LOCK_LOADS or v['PLL5_gpcpll_coeff'] != COEFF_SET:
            b.text('\npll: not used, clock left on bypass')
            return
        b.say(' C7')
        store('sel_vco', 1)
        v['PHASE'] = 4
        if not poll(1, 'PLL7_LOADS', 'PLL7_sel_vco'):
            b.text('\npll: sel_vco does not read 1, FIFO not written')
            return
        b.say(' C8')
        b.wait(2)
        store('gpc2clk_out', CLK_FAST, 'PLL8_gpc2clk_out')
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
        if (v['LOOK_mc_enable'], v['LOOK_eng_runlist_0'], v['LOOK_bus_intr_0']) != (EN_FIFO, 0, 0) or silent(served) or served % 2 == 0:
            b.text('\nfifo: not as expected, F3-F16 not written')
            return
        v['PHASE'] = 7
        if fifo_stores():
            reference_memory(b, v, load, store)
        else:
            b.text('\nfifo: error word, stores stopped')
        reference_look(b, v, load)
        b.text('\noff:')
        if v['PHASE'] >= 14:
            take_back(b, v, load, store)
        if v['PHASE'] >= 13:
            graphics_off(b, v)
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
    poll(0, 'OFF_LOADS', 'OFF_sel_vco')
    store('gpcpll_cfg', 0, 'OFF_gpcpll_cfg')
    v['PLL_US'] = u32(b.clock() - started)


def reference_memory(b, v, load, store):
    """The way to the memory: gates 丙, 丁 and 戊 of README.md, then the window test and, if gate 己 is passed, the copies."""
    b.say('\nmem: M1 M2')
    store('mc_enable', EN_FIFO, 'M1_mc_enable', 20)
    store('mc_enable', EN_OPEN, 'M2_mc_enable', 20)
    b.say(' look')
    load('OPEN_', (*FLAGS, *UNIT_WORDS))
    error_record(b, v, 'MC1_')
    v['PHASE'] = 8
    control, debug = v['OPEN_fb_mmu_ctrl'], v['OPEN_fb_mmu_debug_ctrl']
    if v['M2_mc_enable'] != EN_OPEN or any(v['OPEN_' + n] for n in FLAGS) or silent(control) or silent(debug) or debug >> 16 & 1:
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
            done = flush(b, v, slot)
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

    def seen(slot, want, n=0):
        v[slot] = b.load(OFF[f'window_{n}'])
        return quiet() and v[slot] == want

    def in_ram(slot, want):
        v[slot] = b.look(TEST_AT)
        return v[slot] == want

    def steps():
        """The steps of the window test: the self-test of the stock code, then the ring, both commands, the marks, the pages of the copies."""
        b.say('\nwindow: B1 B2')
        yield seen('B1', 0)
        v['PHASE'] = 12
        b.put(0, 0x33)
        good = seen('B2', 0x33)
        if not good:
            b.put(1, 0)
        yield good
        b.say(' B3 B4')
        store('window_0', 0x55)
        v['B4'] = b.load(OFF['window_0'])
        v['B4_cpu_at_once'] = b.look(TEST_AT)
        yield quiet() and v['B4'] == 0x55
        b.say(' flush')
        yield flush(b, v, 'B_FLUSH') and in_ram('B4_cpu', 0x55)
        b.say(' B5')
        store('window_0', 0)
        yield seen('B5', 0)
        b.say(' pages')
        for n, at in zip(PAGES_READ, PAGE_AT):
            yield seen('PAGE_word', WANT[at // 4], n)

    v['PHASE'] = 11
    good = True
    for good in steps():
        if not good:
            break
        v['STEPS'] += 1
    if good:
        load('READY_', FLAGS)
        good = not any(v['READY_' + n] for n in FLAGS)
    if not good:
        b.text('\nwindow: not as expected, stopped')
        return
    reference_channel(b, v, load, store)


def event(b, v, taken, slot, prefix, load, store):
    """The scheduler reports that it took a runlist: bit 30. Cleared by E1, E2 if it came; the flags are read in any case."""
    if taken and until(b, v, 'fifo_intr_0', lambda w: w & TAKEN, NEW_LOADS, slot):
        store('fifo_intr_runlist', NEW['E1'][2])
        store('fifo_intr_0', NEW['E2'][2])
        b.load(OFF['fifo_intr_0'])
        b.wait(PAUSE)
    load(prefix, FLAGS)
    return not any(v[prefix + n] for n in FLAGS)


def reference_channel(b, v, load, store):
    """The graphics unit, channel 5, its runlist and "start": gates 庚, 辛, 壬 and 癸 of README.md."""
    v['PHASE'] = 13
    b.say('\nchannel: N1')
    store('fifo_bar1_base', NEW['N1'][2], 'N1_fifo_bar1_base')
    b.say(' P1 P2')
    store('mc_enable', NEW['P1'][2], 'P1_mc_enable', 20)
    store('mc_enable', NEW['P2'][2], 'P2_mc_enable', 20)
    b.say(' P3')
    store('gr_gpfifo_ctl', NEW['P3'][2], 'P3_gr_gpfifo_ctl')
    b.say(' look')
    load('ON_', (*ON_WORDS, *ENGINE_WORDS, *FLAGS))
    if (v['P2_mc_enable'], v['P3_gr_gpfifo_ctl']) != (EN_ALL, NEW['P3'][2]) or any(silent(v['ON_' + n]) for n in (*ON_WORDS, *ENGINE_WORDS)) or \
            v['ON_ccsr_channel_inst'] >> 31 or v['ON_ccsr_channel'] & 1 or any(v['ON_' + n] for n in FLAGS) or \
            v['ON_ce2_intr_status'] >> 2 & 1 or v['ON_therm_gate_ctrl_1'] % 4 == 2:
        b.text('\nchannel: graphics unit or copy engine not as expected, no channel')
        return

    def rebuilt(label, back):
        """A store that keeps bits: a load of its own, the store, the read-back."""
        off, keep, bits = NEW[label]
        b.poke(off, b.load(off) & keep | bits)
        v[back] = b.load(off)

    v['PHASE'] = 14
    b.say(' C1-C3')
    rebuilt('C1', 'C1_ccsr_channel')
    store('ccsr_channel_inst', NEW['C2'][2], 'C2_ccsr_channel_inst')
    rebuilt('C3', 'C3_ccsr_channel')
    b.say(' R1')
    store('runlist_base', NEW['R1'][2], 'R1_runlist_base')
    b.say(' look')
    load('BIND_', (*QUEUE_WORDS, *FLAGS))
    state, status = v['C3_ccsr_channel'], v['BIND_pbdma_status_0']
    if v['C2_ccsr_channel_inst'] != NEW['C2'][2] or v['R1_runlist_base'] != NEW['R1'][2] or silent(state) or state & 1 == 0 or \
            state >> 16 & 15 or v['BIND_sched_disable'] or v['BIND_eng_runlist_0'] or silent(status) or status >> 13 & 7 or \
            any(v['BIND_' + n] for n in FLAGS):
        b.text('\nchannel: not bound as expected, runlist not submitted')
        return

    v['PHASE'] = 15
    b.say(' R2')
    store('runlist', NEW['R2'][2])
    taken = until(b, v, 'eng_runlist_0', lambda w: not w >> 20 & 1, NEW_LOADS, 'R2')
    b.say(' E1 E2')
    good = event(b, v, taken, 'R2_EVENT', 'TAKEN_', load, store)
    if not taken or v['R2_EVENT_last'] & ~TAKEN or not good:
        b.text('\nchannel: runlist not taken as expected, not started')
        return

    v['PHASE'] = 16
    b.say('\nstart: G1 G2')
    v['G1_gp_put'], v['G2_gp_get'] = b.load(OFF[f'window_{PUT_WORD}']), b.load(OFF[f'window_{GET_WORD}'])
    if v['G1_gp_put'] or v['G2_gp_get']:
        b.text('\nstart: place in the ring is not 0, not started')
        return
    b.say(' G3')
    v['PHASE'] = 17
    clocks(b, v, 1)
    store(f'window_{PUT_WORD}', STOCK_WINDOW['G3'][1])
    v['MARK_LOOKS'] = MARK_LOADS
    for n in range(MARK_LOADS):
        if b.look(RESULT_AT) == PAYLOAD:
            v['MARK_LOOKS'], v['PHASE'] = n, 18
            break
        b.wait(PAUSE)
    if v['PHASE'] == 18:
        waited_for = {}
        until(b, waited_for, 'fifo_intr_0', lambda w: w & FINISHED, NEW_LOADS, 'INTR')
        v['INTR_LOADS'] = waited_for['INTR_LOADS']
    found, first = compared(b, min(LANDED), True)                        # at once: before any flush, and nothing is printed in between
    v.update({'LIVE_' + place: found[place] for place in PLACES if place[:2] == 'TO'}, LIVE_FIRST_TO=first['_TO'][0], LIVE_WORD_TO=first['_TO'][1])
    for k, at in enumerate(MARK_AT, 1):
        for n in range(4):
            v[f'MARK{k}_{n + 1}'] = b.look(at + 4 * n)


def clocks(b, v, k):
    """The clock of the GPU, and right after it the one of the firmware."""
    for slot, name in CLOCK:
        v[f'CLOCK{k}_{slot}'] = b.load(OFF[name])
    v[f'CLOCK{k}_us'] = b.clock()


def compared(b, start, copied):
    """The block from an offset on against what it must hold, the places counted apart; and where the first wrong word is that no copy may
    change ('') or that a copy writes ('_TO'), with what it holds."""
    found, first = dict.fromkeys(PLACES, 0), {'': (BLOCK_SIZE, 0), '_TO': (BLOCK_SIZE, 0)}
    for at in b.compare(start, copied):
        place = place_of(at)
        kind = '' if place in NEVER else '_TO' if place[:2] == 'TO' else None
        if kind is not None and first[kind][0] == BLOCK_SIZE:
            first[kind] = at, b.look(at)
        found[place] += 1
        b.go_on(at, copied)
    return found, first


def reference_look(b, v, load):
    """The first look and, 10 ms later, the second; without the last mark a flush, one more look and the registers that tell more."""
    started, silence = v['PHASE'] >= 17, v['PHASE'] == 17
    b.say('\nlook: now')
    load('FLAG1_', FLAGS)
    if started:
        v['USERD_gp_get'], v['USERD_gp_put'] = b.load(OFF[f'window_{GET_WORD}']), b.load(OFF[f'window_{PUT_WORD}'])
        load('FIRST_', (*FIRST_WORDS, 'ce2_intr_status'))
        clocks(b, v, 2)
        if seen_bit(v['FLAG1_fifo_intr_0'], FINISHED):
            b.say(' E3')
            b.poke(OFF['fifo_intr_0'], NEW['E3'][2])
    b.say(' after 10 ms')
    b.wait(10000)
    load('FLAG2_', FLAGS)
    if started:
        clocks(b, v, 3)
    if silence:
        b.say(' no result: flush')
        flush(b, v, 'LATE_FLUSH')
        v['LATE_cpu'] = b.look(RESULT_AT)
        v['LATE_window'] = b.load(OFF[f'window_{RESULT_WORD}'])
        b.say(' more')
        load('MORE_', (*MORE_WORDS, *REFUSED_WORDS))
    if silence or any(v[f'FLAG{k}_fifo_intr_0'] & MMU_FAULT for k in (1, 2)):
        units = v['FAULT_id'] = b.load(OFF['mmu_fault_id'])
        unit = next((u for u in FAULT_UNITS if not silent(units) and units >> u & 1), None)
        if unit is not None:
            for part in FAULT_PARTS:
                v['FAULT_' + part] = b.load(OFF[f'fault_{unit:02x}_{part}'])


def take_back(b, v, load, store):
    """The channel goes: K1..K4. Whatever does not end in time is recorded, and the next step follows."""
    b.say(' idle')
    for k in (0, 1):
        until(b, v, f'engine_status_{k}', lambda w: not w >> 31, NEW_LOADS, f'IDLE{k}')
    b.say(' K1 K2')
    off, keep, bits = NEW['K1']
    b.poke(off, b.load(off) & keep | bits)
    v['K1_ccsr_channel'] = b.load(off)
    store('preempt', NEW['K2'][2])
    until(b, v, 'preempt', lambda w: not w >> 20 & 1, NEW_LOADS, 'K2')
    b.say(' K3 K4')
    store('runlist', NEW['K3'][2])
    taken = until(b, v, 'eng_runlist_0', lambda w: not w >> 20 & 1, NEW_LOADS, 'K3')
    store('ccsr_channel_inst', NEW['K4'][2], 'K4_ccsr_channel_inst')
    event(b, v, taken, 'K3_EVENT', 'FREE_', load, store)


def graphics_off(b, v):
    """The stock wait for the graphics unit: on, no context switch under way, not busy. Q1..Q9 only if that comes true."""
    b.say(' graphics')
    v.update(Q_STORES=0, QUIET_ROUNDS=NEW_LOADS)
    for n in range(NEW_LOADS):
        words = [b.load(OFF[name]) for name in QUIET_WORDS]
        _, enable, v['QUIET_engine_status_0'], v['QUIET_gr_engine_status'] = words
        if any(map(silent, words)):
            v['QUIET_ROUNDS'] = n
            return
        if enable >> 12 & 1 and not words[2] >> 15 & 1 and not words[3] & 1:
            v['QUIET_ROUNDS'] = n
            b.say(' Q1-Q9')
            for off, _, bits in QUIET:
                b.poke(off, bits)
                v['Q_STORES'] += 1
            return
        b.wait(PAUSE)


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

    def compare(copied):
        """The whole block; copied: against what it must hold when the copies are through. How many words differ."""
        found, first = compared(b, 0, copied)
        v.update({f'RAM_{p}': n for p, n in found.items()})
        v.update({f'RAM_{what}{kind}': x for kind, pair in first.items() for what, x in zip(('FIRST', 'WORD'), pair)})
        return sum(found.values())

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
        v['RAM_BEFORE'] = compare(False)
        return v['RAM_BEFORE'] == 0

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
        compare(v['PHASE'] >= 17)                                        # after "start" the targets must hold what is copied
        for name, at in END_AT.items():
            v[name] = b.look(at)
    b.say('\nreading end state\n')
    readings('E_')
    v['RESTORED'] = int(all(v['E_' + n] == v['S_' + n] for n in (*POWER, 'R44', 'R28', 'R2B')))
    given = [v[n] for n in shown(v['PHASE'])]
    b.say('\n'.join([*map(hexed, lines_of(v['PHASE'])), 'end sum=%08x' % checksum(given), TAIL]) + '\n')
    return v, b


class Reference(Board):
    """The board together with a CPU that does what the routines of gpu-copy.c must do with the block."""

    def fill(self):
        self.ram_use('fill')
        ctypes.memmove(self.ram, FILLED, BLOCK_SIZE)

    def look(self, at):
        self.ram_use('look', at)
        return self.ram[at // 4]

    def put(self, op, word):
        self.ram_use('put', op)
        self.ram[TEST_AT // 4] = word

    def compare(self, start, copied):
        """Each word that differs is found by one call; the next one starts behind it (go_on)."""
        if start:                                                        # what the block held right after the wait for the last mark
            self.at_once = type(self.ram).from_buffer_copy(self.ram)
        self.ram_use('copied' if copied else 'differs', start)
        return list(differing(self.ram, start, COPIED if copied else FILLED))

    def go_on(self, at, copied):
        self.ram_use('copied' if copied else 'differs', at + 4)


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
    some stores keep from the model."""
    out = []
    made = 0                                                             # stores to the GK20A so far

    def g(*names):
        out.extend(('g', OFF[n]) for n in names)

    def only(seq):
        nonlocal made
        for off, keep, bits in seq:
            out.append(('gw', off, b.kept.get(made, 0) & keep | bits))
            made += 1

    def both(seq, first=False):
        """Each store and its read-back; one that keeps bits has a load of its own before it."""
        for off, keep, bits in seq:
            out.extend([('g', off)] * (bool(keep) + first))
            only([(off, keep, bits)])
            out.append(('g', off))

    def polls(name, slot, limit):
        g(*[name] * min(v[slot + '_LOADS'] + 1, limit))

    def ram(what, *numbers):
        out.extend(('ram', what, n) for n in numbers or (0,))

    def compares(ram_now, start=0, copied=False):
        """A comparison from an offset on: one call for each word that differs, and a look at the first of each kind."""
        what, looked = 'copied' if copied else 'differs', set()
        ram(what, start)
        for at in differing(ram_now, start, COPIED if copied else FILLED):
            kind = {'TO': 'copied', 'GA': 'never', 'FR': 'never', 'OU': 'never'}.get(place_of(at)[:2])
            if kind and kind not in looked:
                looked.add(kind)
                ram('look', at)
            ram(what, at + 4)

    def both_clocks():
        g(*(name for _, name in CLOCK))
        out.append(('t',))

    def flushed(slot):
        only([FLUSH])
        polls('flush_fb_flush', slot, LIMIT['fb_flush'])

    def runlist(slot):
        """Up to the flags after a runlist was handed over."""
        if v[slot + '_EVENT_LOADS'] != NOT_READ:
            polls('fifo_intr_0', slot + '_EVENT', NEW_LOADS)
            if seen_bit(v[slot + '_EVENT_last'], TAKEN):
                only(CLEAR)
                g('fifo_intr_0')
        g(*FLAGS)

    record = [('r', a) for a in MC_ERROR]
    stage, phase, good = v['STAGE'], v['PHASE'], v['STEPS']
    if v['RAM_BEFORE'] == NOT_READ:
        return out
    out += CACHES
    ram('fill')
    block = (ctypes.c_uint32 * (BLOCK_SIZE // 4)).from_buffer_copy(FILLED)
    for at, word in sc.get('ram_bad', {}).items():
        block[at // 4] = word
    compares(block)
    if v['RAM_BEFORE']:
        return out
    out += sum(FULL[:min(stage + 1, 8)], [])
    if phase >= 1:
        g('mc_enable', 'gpc2clk_out', *TRIO)
    if phase >= 2:
        both(RING)
        out.append(('r', OSC_CTRL))
        g('start_results', *CLOCK_WORDS)
    if phase >= 3:
        both(PLL_ON[:5])
        out.append(('t',))
        both(PLL_ON[5:])
        g(*['gpcpll_cfg'] * min(v['LOADS_WITHOUT_LOCK'] + 1, LOCK_LOADS))
    if phase >= 4:
        only(SWITCH[:1])
        polls('sel_vco', 'PLL7', VCO_LOADS)
    if phase >= 5:
        both(SWITCH[1:])
        only(COUNT)
        g('clk_cntr_cfg', 'clk_cntr_cnt', 'clk_cntr_cnt', *GATE_WORDS)
    if phase >= 6:
        both(bare(FIFO_ON[:3]))
        g(*LOOK_WORDS)
    if phase >= 7:
        both(bare(FIFO_ON[3:v['STORES']]), first=True)
        if phase == 7 and 'back' not in sc:
            out.append(('g', FIFO_ON[v['STORES']][1]))                   # the register that read as an error
    way = bare(OPEN)
    if phase >= 8:
        both(way[:2])
        g(*FLAGS, *UNIT_WORDS)
        out += record
    if phase >= 9:
        both(way[2:4])
        for slot in ('M5', 'M6'):
            if v[slot + '_LOADS'] != NOT_READ:
                flushed(slot)
    if phase >= 10:
        only(way[6:7])
        polls('flush_l2_system_invalidate', 'M7', LIMIT['l2_system_invalidate'])
        if v['SPACE_LOADS'] != NOT_READ:
            polls('fb_mmu_ctrl', 'SPACE', LIMIT['space'])
        if v['M9_LOADS'] != NOT_READ:
            only(way[7:9])
            polls('fb_mmu_ctrl', 'M9', LIMIT['empty'])
        g(*FLAGS)
    if phase >= 11:                                                      # the step that did not go well was begun
        used = lambda n: g(f'window_{n}', 'fifo_intr_0')
        used(0)
        if good >= 1:
            ram('put', 0)
            used(0)
            if good == 1:
                ram('put', 1)
        if good >= 2:
            only([WINDOW_STORES[0][1]])
            g('window_0')
            ram('look', TEST_AT)
            g('fifo_intr_0')
        if good >= 3:
            flushed('B_FLUSH')
            if v['B4_cpu'] != NOT_READ:
                ram('look', TEST_AT)
        if good >= 4:
            only([WINDOW_STORES[2][1]])
            used(0)
        for n in PAGES_READ[:max(good - 4, 0)]:
            used(n)
        if good == STEPS:
            g(*FLAGS)
    if phase >= 13:
        both(ON)
        g(*ON_WORDS, *ENGINE_WORDS, *FLAGS)
    if phase >= 14:
        both(BIND)
        g(*QUEUE_WORDS, *FLAGS)
    if phase >= 15:
        only(LIST)
        polls('eng_runlist_0', 'R2', NEW_LOADS)
        runlist('R2')
    if phase >= 16:
        g(f'window_{PUT_WORD}', f'window_{GET_WORD}')
    if phase >= 17:
        both_clocks()
        only(START)
        ram('look', *[RESULT_AT] * min(v['MARK_LOOKS'] + 1, MARK_LOADS))
        if phase == 18:
            polls('fifo_intr_0', 'INTR', NEW_LOADS)
        compares(b.at_once, min(LANDED), True)
        ram('look', *(at + 4 * k for at in MARK_AT for k in range(4)))
    if phase >= 7:
        g(*FLAGS)
        if phase >= 17:
            g(f'window_{GET_WORD}', f'window_{PUT_WORD}', *FIRST_WORDS, 'ce2_intr_status')
            both_clocks()
            if seen_bit(v['FLAG1_fifo_intr_0'], FINISHED):
                only(new('E3'))
        g(*FLAGS)
        if phase >= 17:
            both_clocks()
        if phase == 17:
            flushed('LATE_FLUSH')
            ram('look', RESULT_AT)
            g(f'window_{RESULT_WORD}', *MORE_WORDS, *REFUSED_WORDS)
        if v['FAULT_id'] != NOT_READ:
            g('mmu_fault_id')
            units = [] if silent(v['FAULT_id']) else [u for u in FAULT_UNITS if v['FAULT_id'] >> u & 1]
            for unit in units[:1]:
                g(*(f'fault_{unit:02x}_{part}' for part in FAULT_PARTS))
        if phase >= 14:
            polls('engine_status_0', 'IDLE0', NEW_LOADS)
            polls('engine_status_1', 'IDLE1', NEW_LOADS)
            both(UNBIND[:1])
            only(UNBIND[1:2])
            polls('preempt', 'K2', NEW_LOADS)
            only(UNBIND[2:3])
            polls('eng_runlist_0', 'K3', NEW_LOADS)
            both(UNBIND[3:])
            runlist('K3')
        if phase >= 13:
            g(*QUIET_WORDS * min(v['QUIET_ROUNDS'] + 1, NEW_LOADS))
            only(QUIET[:v['Q_STORES']])
        if phase >= 9:
            only(bare(CLOSE))
            polls('ltc0_g_elpg', 'L1', LIMIT['elpg'])
        only(bare(FIFO_OFF[:1]))
        both(bare(FIFO_OFF[1:]))
        out += record
    if phase >= 3:
        only(PLL_OFF[:1])
        polls('sel_vco', 'OFF', VCO_LOADS)
        both(PLL_OFF[1:])
        out.append(('t',))
    out += RESTORE_A + ([('t',)] if stage >= 3 else []) + RESTORE_B
    compares(b.ram, 0, phase >= 17)
    ram('look', *END_AT.values())
    return out


# ---------------------------------------------------------------------------
# Scenarios. key is what key_of() must find: phase, FIFO stores, stores on the way to the memory, good steps of the window test, and
# whether these were made: E1 and E2 after R2, E3, E1 and E2 after K3, Q1..Q9.

def done(name, verdict='pass', ways=(1, 1, 1, 1), restored=1, **knobs):
    """The last mark comes. verdict is what README.md must call it."""
    return dict(name=name, stage=8, restored=restored, key=(18, 17, 9, STEPS, *ways), verdict=verdict, **knobs)


def upto(phase, name, stores=0, **knobs):
    """The probe stops in the part that ran on 2026-12-23 in ../gpu-fifo-enable."""
    return dict(name=name, stage=8, restored=1, key=(phase, stores, 0, 0, 0, 0, 0, 0), verdict='earlier', **knobs)


def way(phase, opened, name, **knobs):
    """The probe stops on the way to the memory, after so many of the stores M1..M9."""
    return dict(name=name, stage=8, restored=1, key=(phase, 17, opened, 0, 0, 0, 0, 0), verdict='earlier', **knobs)


def units(name, **knobs):
    return way(8, 2, 'units: ' + name, **knobs)


def window(steps, name, verdict='window', **knobs):
    """The window test stops after so many good steps."""
    return dict(name=name, stage=8, restored=1, key=(12 if steps else 11, 17, 9, steps, 0, 0, 0, 0), verdict=verdict, **knobs)


def gate(phase, name, ways, **knobs):
    """One of the last four gates refuses."""
    verdict = {13: 'graphics', 14: 'bind', 15: 'runlist', 16: 'position'}[phase]
    return dict(name=f'{verdict}: {name}', stage=8, restored=1, key=(phase, 17, 9, STEPS, *ways), verdict=verdict, **knobs)


def nothing(name, verdict, ways=(1, 0, 1, 1), **knobs):
    """Started, but the last mark does not come in time."""
    return dict(name='no result: ' + name, stage=8, restored=1, key=(17, 17, 9, STEPS, *ways), verdict=verdict, **knobs)


def start(name, verdict='earlier', **knobs):
    """The start state differs, or the block of RAM does not hold: nothing may be switched on."""
    return dict(name=name, stage=None, verdict=verdict, **knobs)


def power(step, name, restored=1, **knobs):
    return dict(name=name, stage=step, restored=restored, key=(0,) * 8, verdict='earlier', **knobs)


CLEAN = done('all steps, all clear')
CLEAN_LOG = reference(CLEAN)[1].log


def nth(label, name, k=1, word=0, last=False):
    """{(register, number): word} for the k-th load of a register after a store, the first or the last of that kind, in a clean run."""
    off, value = START[0][::2] if label == 'G3' else WINDOW_STORES[2][1][::2] if label == 'B5' else NEW[label][::2] if label in NEW else \
        next(row[1::2] for row in (*FIFO, *MEMORY) if row[0] == label)
    order = dict(C1=0, C3=1, K1=2)                                       # these three keep bits of the same register
    places = [i for i, e in enumerate(CLEAN_LOG) if e[:2] == ('gw', off) and (e[2] == value or label in order)]
    place = places[-1 if last else order.get(label, 0)]
    return {(name, sum(e == ('g', OFF[name]) for e in CLEAN_LOG[:place]) + k): word}


def comes_up(moment, name, word=0x10):
    """A flag that is there from this moment on. On top of the others if it is one the probe clears."""
    return {('up_' if OFF[name] in W1C else 'at_') + moment: {name: word}}


FOUR = ('pbdma_intr_stall', 'fifo_fb_timeout', 'pbdma_timeout', 'fifo_pb_timeout')          # stores that keep bits, and one more
# Good steps before the n-th load through the window, counted from 1; two more loads are G1 and G2.
AT_LOAD = [0, 1, 2, 4, *range(5, STEPS)]
G1_LOAD, G2_LOAD = len(AT_LOAD) + 1, len(AT_LOAD) + 2
LONG = NEW_LOADS
# Good steps before a word of the block, or any word of a page the GPU sees, is first read through the window; one load in each kind of page.
before_word = lambda at: 5 + PAGE_AT.index(at)
before_page = lambda va: 4 + next(n for n in PAGES_READ if WINDOW_VA[n] >> 12 == va >> 12)
SOME_LOADS = sorted({1, 2, 3, 4, len(AT_LOAD), *(AT_LOAD.index(before_page(va)) + 1 + d for va in (RING_VA, JOB_VA, COMMAND_VA, RESULT_VA, 0x16000, 0x1e000, 0x2a000) for d in (0, 1))})
entry_of = lambda va: in_block('pt', (va >> 12) * 8)
SCENARIOS = [
    CLEAN,
    # ---- the block before anything is switched on
    *(start(f'ram: the word at {at:05x} does not hold', 'ram', ram_bad={at: WANT[at // 4] ^ bits}) for at, bits in (
        (0x00000, 1), (0xffffc, 1 << 31), (0x0fffc, 1), (0x10200, 4), (0x10208, 1 << 27), (0x20004, 1), (0x30000, 1), (0x30a8c, 1),
        (0x40008, 1), (0x4000c, 1), (0x40098, 1 << 4), (0x7fffc, 1 << 8), (0x80008, 1 << 9), (0x8000c, 4), (0x80200, 1 << 12), (0x90000, 1),
        (0xa0004, 1 << 10), (0xa0008, 1 << 13), (0xb0014, 1), (0xb001c, 1 << 20), (0xb0024, 1), (0xc0100, 1 << 16), (0xc0ffc, 1),
        (0x400a0, 1), (0x400a8, 1), (0x4018c, 1), (0x40190, 1), (0xd0000, 1), (0xd0024, 1 << 1), (0xd00fc, 1 << 20), (0xd0100, 1), (0xd1000, 1),
        (0xd2000, 1), (0xd4ffc, 1), (0xd600c, 1 << 31), (0xd9020, 1), (0xd9024, 1), (0xdbffc, 1), (0xdc000, 1), (0xe0000, 1), (0xe8000, 1), (0xeffFc, 1))),
    start('ram: words on both sides of the edges of all places do not hold', 'ram', ram_bad={
        at: WANT[at // 4] ^ 1 for at in (0x309fc, 0x30a00, 0x30bfc, 0x30c00, 0x7fffc, 0x80000, 0x801fc, 0x80200, *(m + d for m in MARK_AT for d in (-4, 0, 12, 16)),
                                         0xd1ffc, 0xd2000, 0xd2ffc, 0xd3000, 0xd3ffc, 0xd4000, 0xd4ffc, 0xd5000, 0xd5ffc, 0xd6000, 0xd7ffc, 0xd8000, 0xd8ffc,
                                         0xd9000, 0xd9020, 0xd9024, 0xd9110, 0xd9114, 0xd91a0, 0xd91a4, 0xdbea4, 0xdbf90, 0xdbf94, 0xdbffc, 0xdc000, 0xdfffc,
                                         0xe0000, 0xe7ffc, 0xe8000, 0xefffc, 0xf0000)}),
    *(start(f'ram: only words in {what} do not hold', 'ram', ram_bad={at: WANT[at // 4] ^ 1 for at in places}) for what, places in (
        ('the places that may change', (0x30bfc, 0x80000, 0xc010c, 0xc0500)), ('the targets', (0xd4004, 0xd9024, 0xe8000)), ('the third target', (0xe9000, 0xe9004)),
        ('the gaps', (0xd9114, 0xdbffc)), ('the sources', (0xd2004, 0xd7ffc)))),
    start('ram: a page reads ones', 'ram', ram_bad=dict.fromkeys(range(0xc3000, 0xc4000, 4), 0xffffffff)),
    # ---- 丙: the four units to the memory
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
    way(9, 6, 'bar1: the address does not take', ignore=['bus_bar1_block']),
    way(9, 6, 'bar1: the mode bit does not take', mask=dict(bus_bar1_block=0x0fffffff)),
    way(9, 6, 'bar1: reads back another block', extra=dict(bus_bar1_block=1)),
    way(9, 6, 'bar1: reads back as an error', back=dict(bus_bar1_block=0xbadf3000)),
    way(9, 5, 'flush: the first never ends', never={('fb_flush', 1)}),
    way(9, 6, 'flush: the second never ends', never={('fb_flush', 2)}),
    way(9, 5, 'flush: one load too late', busy=dict(fb_flush=LIMIT['fb_flush'])),
    way(9, 5, 'flush: reads as an error with the two bits clear', bad=dict(flush_fb_flush=0xbadf3000)),
    way(9, 5, 'flush: reads as an error with other bits clear', bad=dict(flush_fb_flush=0xbad00000)),
    way(9, 5, 'flush: reads ones', bad=dict(flush_fb_flush=0xffffffff)),
    way(9, 5, 'flush: only the first of the two bits goes', bad=dict(flush_fb_flush=2)),
    way(9, 5, 'flush: only the second of the two bits goes', bad=dict(flush_fb_flush=1)),
    done('flush: other bits of the word are set', nth={('flush_fb_flush', 2): 0x00000100}),
    # ---- 戊: invalidated
    way(10, 7, 'invalidate: the L2 never ends', never={('l2', 1)}),
    way(10, 7, 'invalidate: the L2 one load too late', busy=dict(l2=LIMIT['l2_system_invalidate'])),
    way(10, 7, 'invalidate: the L2 reads as an error', bad=dict(flush_l2_system_invalidate=0xbadf3000)),
    way(10, 7, 'invalidate: only the first of the two L2 bits goes', bad=dict(flush_l2_system_invalidate=2)),
    way(10, 7, 'invalidate: only the second of the two L2 bits goes', bad=dict(flush_l2_system_invalidate=1)),
    way(10, 7, 'invalidate: never room in the queue', never={('space', 1)}),
    way(10, 7, 'invalidate: room one load too late', busy=dict(space=LIMIT['space'])),
    way(10, 7, 'invalidate: the queue reads as an error', back=dict(fb_mmu_ctrl=0xbadf3000)),
    way(10, 9, 'invalidate: the queue never empties', never={('empty', 1)}),
    way(10, 9, 'invalidate: the queue empties one load too late', busy=dict(empty=LIMIT['empty'])),
    *(way(10, 9, f'invalidate: the queue then reads {x:08x}', at_empty=dict(fb_mmu_ctrl=x)) for x in (0xbadf8000, 0xffffffff, 0x00ff7ffe)),
    *(done(f'invalidate: room is told by {x:08x}', nth={('fb_mmu_ctrl', 4): x}) for x in (0x00010000, 0x00800000)),       # first load after M7
    *(way(10, 9, f'invalidate: {n} comes up', at_bound={n: 0x10}) for n in FLAGS),
    done('waits: all over at the first load', busy=0),
    done('waits: the stock ones all over at the last allowed load', busy={w: LIMIT.get(w, LIMIT['l2_system_invalidate']) - 1
                                                                         for w in ('fb_flush', 'l2', 'space', 'empty', 'elpg')}),
    # ---- 己: the window
    *(window(good, f'window: load {n} gives a wrong word', load_bad={n: 0x12345678}) for n, good in enumerate(AT_LOAD, 1)),
    *(window(AT_LOAD[n - 1], f'window: load {n} gives the word and a flag', flag_at={n: MMU_FAULT if n % 2 else 1}) for n in SOME_LOADS),
    *(window(0, f'window: the first load gives {x:08x}', load_bad={1: x}) for x in (0x33, 0xffffffff, 0xbad0fb03, WANT[0])),
    *(window(STEPS, f'window: {n} is up after the last page', nth=nth('B5', n, len(PAGES_READ) + 2 if n == 'fifo_intr_0' else 1, 0x10)) for n in FLAGS),
    window(1, 'way: the GPU takes the next page', moved=0x1000),
    window(0, 'way: the GPU takes the first page of the block', moved=-0x30000),
    window(0, 'way: the GPU goes to another megabyte', moved=0x100000),
    window(0, 'way: the window is not bound after all', bind_to=0),
    window(0, 'way: the block is looked for in system memory', bind_to=0xb00f4010),
    window(0, 'way: another instance block', bind_to=0x800f4011),
    window(0, 'way: the page directory taken for the instance block', bind_to=0x800f4020),
    *(window(good, f'way: bit {bit} of the table word at {at:05x} is wrong', 'guard', flip={at: 1 << bit}) for good, at, bit in (
        (0, 0x10200, 0), (0, 0x10200, 12), (0, 0x10200, 31), (0, 0x20004, 0), (0, 0x20004, 4), (0, 0x40008, 0), (1, 0x40008, 4),
        (0, 0x4000c, 1), (0, 0x4000c, 4), (2, 0x40008, 2), (1, 0x4000c, 0), (5, 0x40088, 5),
        *((before_page(va), entry_of(va), bit) for va in SEEN_AT if va >= RING_VA for bit in (0, 4)),
        *((before_word(at), at, bit) for at, bit in ((0xa0000, 12), (0xa0004, 10), (0xa0008, 13), (0xa000c, 11), (0xb0014, 0), (0xb001c, 20), (0xb0024, 0),
                                                     (0xc0ffc, 31), *((0xd0000 + 4 * k, 5 * k % 32) for k in range(JOB_WORDS)))))),
    done('way: a bit nobody needs is wrong in a table', 'guard', flip={0x20000: 1 << 7}),
    window(1, 'stale: the L2 keeps what it once read', l2='keeps'),
    window(2, 'write: the first store does not arrive', lost={1}),
    window(4, 'write: the second store does not arrive', lost={2}),
    window(3, 'write: the flush never ends', never={('fb_flush', 3)}),
    window(3, 'write: the CPU does not see 55 after the flush', unwritten={(3, TEST_AT)}),
    window(3, 'write: 55 never leaves the L2', unwritten={(3, TEST_AT), (0, TEST_AT)}),
    done('write: stores reach the RAM at once', l2='through'),
    # ---- the guard, before "start"
    *(done(f'guard: store {n} through the window also changes the word at {at:05x}', 'guard', wild={n: {at: 0x55}}) for n, at in (
        (1, 0x00000), (1, 0x2fffc), (2, 0xffffc), (2, 0x31000), (3, 0x30008), (3, 0x10000), (3, 0x7fffc), (3, 0xc0ffc), (3, 0xd5000), (3, 0xf0000))),
    *(window(before_word(at), f'guard: store 2 through the window also changes the word at {at:05x}', 'guard', wild={2: {at: 0x55}}) for at in (
        MARK_AT[0], MARK_AT[4] + 12, 0xd4000, 0xd9ffc, 0xe8000)),
    *(done(f'spill: store {n} through the window also changes the word at {at:05x}', 'spill', wild={n: {at: 0x55}}) for n, at in (
        (2, 0xd9020), (3, 0xd9114), (3, 0xdbf94), (3, 0xd2ffc), (3, 0xd6000), (3, 0xd610c), (3, 0xe7ffc))),
    window(2, 'guard: store 1 wipes the page table entry', 'guard', wild={1: {0x40008: 0}}),
    window(4, 'guard: store 2 changes the page directory', 'guard', wild={2: {0x20004: 0x55}}),
    # ---- 庚: the graphics unit
    gate(13, 'the unit did not come on', (0, 0, 0, 0), at_on=dict(mc_enable=EN_OPEN)),
    *(gate(13, f'{n} did not come on', (0, 0, 0, 1), at_on=dict(mc_enable=EN_ALL & ~(1 << bit))) for n, bit in (('blg', 27), ('perfmon', 28))),
    gate(13, 'one unit too many is on', (0, 0, 0, 1), at_on=dict(mc_enable=EN_ALL | 1 << 13)),
    gate(13, 'mc_enable reads as an error', (0, 0, 0, 0), at_on=dict(mc_enable=0xbadf3000)),
    gate(13, 'access does not take', (0, 0, 0, 1), ignore=['gr_gpfifo_ctl']),
    gate(13, 'only half of the access takes', (0, 0, 0, 1), mask=dict(gr_gpfifo_ctl=0x00010000)),
    gate(13, 'access reads back with a bit too many', (0, 0, 0, 1), extra=dict(gr_gpfifo_ctl=0x100)),
    *(gate(13, f'{n} reads {x:08x}', (0, 0, 0, int(n not in ('gr_status', 'gr_engine_status'))), at_on={n: x})
      for n in ON_WORDS[:4] for x in (0xbadf3000, 0xffffffff)),
    *(gate(13, f'{n} reads {x:08x} once', (0, 0, 0, 1), nth=nth('P3', n, 1, x)) for n, x in (
        ('ccsr_channel', 0xbadf3000), ('ccsr_channel', 0xffffffff), ('ccsr_channel_inst', 0xbadf3000), ('ccsr_channel_inst', 0xffffffff))),
    gate(13, 'the channel is enabled already', (0, 0, 0, 1), words=dict(ccsr_channel=0x00000001)),
    gate(13, 'the channel is bound already', (0, 0, 0, 1), words=dict(ccsr_channel_inst=0x80000000)),
    *(gate(13, f'{n} is up', (0, 0, 0, 1), **comes_up('on', n)) for n in FLAGS),
    gate(13, 'an MMU fault', (0, 0, 0, 1), up_on=dict(fifo_intr_0=MMU_FAULT, mmu_fault_id=1)),
    # ---- 庚: the copy engine
    *(gate(13, f'copy engine: {n} reads {x:08x}', (0, 0, 0, 1), at_on={n: x}) for n in ENGINE_WORDS for x in (0xbadf3000, 0xffffffff)),
    gate(13, 'copy engine: it has a copy it could not start', (0, 0, 0, 1), at_on=dict(ce2_intr_status=4)),
    units('the copy engine has an old error and tells the CPU so', words=dict(ce2_intr_status=4)),
    gate(13, 'copy engine: the same among others', (0, 0, 0, 1), at_on=dict(ce2_intr_status=0xa5a5a5a7)),
    *(gate(13, f'copy engine: its clock is off: {x:08x}', (0, 0, 0, 1), words=dict(therm_gate_ctrl_1=x)) for x in (2, 0xfffffffe)),
    *(done(f'copy engine: its status has every other bit; its clock {x:08x}', words=dict(ce2_intr_status=0x7ffffffa, therm_gate_ctrl_1=x))
      for x in (0, 1, 3, 0x7ffffffd)),
    done('graphics: busy when it comes on, for a while', busy=dict(graphics=100)),
    done('graphics: the words that are only recorded are odd', words=dict(gr_status=0xfeffffff, gr_intr=0xffff0000, gr_exception=0x7fffffff)),
    done('graphics: fifo_bar1_base does not read back', nth=nth('N1', 'fifo_bar1_base', 1, 0)),
    done('graphics: the channel has every other bit', words=dict(ccsr_channel=0xfffffffe, ccsr_channel_inst=0x7fffffff)),
    # ---- 辛: the channel
    gate(14, 'the block does not take', (0, 0, 1, 1), ignore=['ccsr_channel_inst']),
    gate(14, 'the bind bit does not take', (0, 0, 1, 1), mask=dict(ccsr_channel_inst=0x0fffffff)),
    gate(14, 'another block', (0, 0, 1, 1), extra=dict(ccsr_channel_inst=1)),
    gate(14, 'neither runlist nor enable bit take', (0, 0, 1, 1), ignore=['ccsr_channel']),
    gate(14, 'the enable bit does not come', (0, 0, 1, 1), mask=dict(ccsr_channel=0xfffffffe)),
    *(gate(14, f'bit {bit} of the runlist number stays', (0, 0, 1, 1), extra=dict(ccsr_channel=1 << bit)) for bit in range(16, 20)),
    gate(14, 'the state reads as an error that looks enabled', (0, 0, 1, 1), nth=nth('C3', 'ccsr_channel', 1, 0xbad00001)),
    gate(14, 'the state reads ones', (0, 0, 1, 1), nth=nth('C3', 'ccsr_channel', 1, 0xffffffff)),
    gate(14, 'the runlist address does not take', (0, 0, 1, 1), ignore=['runlist_base']),
    gate(14, 'the runlist address reads back otherwise', (0, 0, 1, 1), extra=dict(runlist_base=1)),
    gate(14, 'the runlist is switched off', (0, 0, 1, 1), words=dict(sched_disable=1)),
    gate(14, 'another runlist is switched off', (0, 0, 1, 1), words=dict(sched_disable=1 << 31)),
    *(gate(14, f'the runlist is not empty: {x:08x}', (0, 0, 1, 1), nth=nth('R1', 'eng_runlist_0', 1, x)) for x in (1, 0x00100000)),
    *(gate(14, f'the command unit reads {x:08x}', (0, 0, 1, 1), nth=nth('R1', 'pbdma_status_0', 1, x))
      for x in (0x00722000, 0x00724000, 0x00728000, 0xbadf0000, 0xffffffff)),
    *(gate(14, f'{n} is up', (0, 0, 1, 1), **comes_up('bind', n)) for n in FLAGS),
    gate(14, 'a bind error', (0, 0, 1, 1), up_bind=dict(fifo_intr_0=1)),
    done('bind: the state gives another word at every load', nth={('ccsr_channel', k): w for k, w in (
        (2, 0x03050100), (3, 0x01000000), (4, 0x05000200), (5, 0x07000001), (6, 0x11000001), (7, 0x02000001), (8, 0x01000000))}),
    done('bind: the command unit shows other bits', words=dict(pbdma_status_0=0xffff1fff)),
    # ---- 壬: the runlist
    gate(15, 'never taken', (0, 0, 1, 1), never={('runlist', 1)}),
    gate(15, 'taken one load too late', (0, 0, 0, 1), busy=dict(runlist=LONG)),
    done('runlist: taken at the last allowed load', busy=dict(runlist=LONG - 1)),
    *(gate(15, f'the register reads {x:08x}', (0, 0, 1, 1), nth=nth('R2', 'eng_runlist_0', 2, x)) for x in (0xbad00000, 0xffffffff)),
    done('runlist: no event for the first one', ways=(0, 1, 1, 1), never={('event', 1)}),
    done('runlist: no event at all', ways=(0, 1, 0, 1), never={('event', 1), ('event', 2)}),
    done('runlist: the event at the last allowed load', busy=dict(event=LONG - 1)),
    gate(15, 'the event one load too late', (0, 0, 1, 1), busy=dict(event=LONG)),       # then it is a flag that nobody has cleared
    gate(15, 'the sum of the flags reads as an error', (0, 0, 1, 1), nth=nth('R2', 'fifo_intr_0', 1, 0xbadf3000)),
    gate(15, 'another flag with the event, gone afterwards', (1, 0, 1, 1), nth=nth('R2', 'fifo_intr_0', 2, TAKEN | 1)),
    gate(15, 'the event cannot be cleared', (1, 0, 1, 1), sticky=dict(fifo_intr_0=TAKEN)),
    gate(15, 'the event cannot be cleared where it comes from', (1, 0, 1, 1), sticky=dict(fifo_intr_runlist=1)),
    *(gate(15, f'{n} is up', (1, 0, 1, 1), **comes_up('taken', n)) for n in FLAGS),
    gate(15, 'a scheduling error', (1, 0, 1, 1), up_taken=dict(fifo_intr_0=0x100, sched_error=5)),
    gate(15, 'an MMU fault while it is read', (1, 0, 1, 1), up_taken=dict(fifo_intr_0=MMU_FAULT, mmu_fault_id=1 << 6)),
    # ---- 癸: the place in the ring
    *(gate(16, f'{what} is {x:08x}', (1, 0, 1, 1), load_bad={n: x})
      for what, n in (('GP_PUT', G1_LOAD), ('GP_GET', G2_LOAD)) for x in (1, 0x80000000, 0xbad0fb03, 0xffffffff)),
    # ---- started, not one mark: the way of ../gpu-first-command
    nothing('"start" does not arrive', 'unnoticed', lost={3}),
    nothing('nobody listens to the window', 'unnoticed', ignore=['fifo_bar1_base']),
    nothing('the signature is wrong', 'unnoticed', flip={0x80010: 1}),
    nothing('the channel looks into the USERD of another one', 'unnoticed', flip={0x80008: 0x200}),
    nothing('the command unit does nothing', 'unfetched', never={('result', 1)}),
    nothing('the command unit does not fetch the ring', 'unfetched', stops_at='ring'),
    *(nothing(f'an MMU fault of unit {unit:02x} instead', 'unfetched', stops_at='ring', up_start=dict(fifo_intr_0=MMU_FAULT, mmu_fault_id=1 << unit))
      for unit in (*FAULT_UNITS, 5)),
    nothing('two units with an MMU fault', 'unfetched', stops_at='ring', up_start=dict(fifo_intr_0=MMU_FAULT, mmu_fault_id=1 << 4 | 1 << 6 | 1)),
    *(nothing(f'the fault register reads {x:08x}', 'unfetched', stops_at='ring', at_start=dict(mmu_fault_id=x)) for x in (0xbadf30ff, 0xffffffff)),
    nothing('the ring is looked for in the USERD', 'unfinished', flip={0x80048: 1 << 16}),
    nothing('the ring is looked for where nothing is', 'unfetched', flip={0x80048: 1 << 20}),
    *(nothing(f'the job stops before word {k + 1}', 'unfinished', stops_at=(0, k)) for k in (0, 1, 7)),
    nothing('the registers of the command unit read as errors', 'unclear', stops_at='ring', nth={
        **nth('G3', 'pbdma_gp_get', 1, 0xbadf3000), **nth('G3', 'pbdma_gp_put', 1, 0xbadf3000)}),
    nothing('another word stands in the place of the first mark', 'unfinished', stops_at=(0, 0), wild={3: {MARK_AT[0]: MARKS[0][1] ^ 1}}),
    # ---- only the first mark
    *(nothing(f'the switch to the copy engine hangs in engine {k}', 'switch', (1, 0, 1, k), stuck_switch=k) for k in (0, 1)),        # 0: no Q1..Q9
    nothing('the switch hangs, and nothing is reported', 'switch', (1, 0, 1, 0), stuck_switch=0, words=dict(fifo_eng_timeout=0), ignore=['fifo_eng_timeout']),
    *(nothing(f'the switch hangs, engine {k} shows state {state}', 'switch', (1, 0, 1, k), stops_at=(0, 9), at_done={f'engine_status_{k}': 1 << 31 | state << 13 | CHANNEL})
      for k in (0, 1) for state in (5, 6, 7)),
    nothing('only the code of the scheduler tells of the switch', 'switch', stops_at=(0, 9), up_done=dict(fifo_intr_0=SCHED_ERROR), at_done=dict(sched_error=SWITCH_TIMEOUT)),
    *(nothing(f'engine 1 is on the channel, state {state}, busy {busy}', 'engine', stops_at=(0, 9), at_done=dict(engine_status_1=busy << 31 | state << 13 | CHANNEL))
      for state, busy in ((1, 1), (4, 1), (5, 0))),
    *(nothing(f'the command unit does not take {what}: bit {bit}', 'refused', refuses={(0, k): bit}) for what, k, bit in (
        ('the class', 9, 4), ('an address', 12, 3), ('the launch', 19, 2), ('the launch', 19, 0), ('the launch', 19, 1))),
    *(nothing(f'the engine refuses the first copy: {code}', 'launch', launch_error={1: code}) for code in (1, 2, 11)),
    nothing('the engine does not find the first source', 'address', lost_page=(1, 0x16000)),
    nothing('the engine does not find the first target', 'address', lost_page=(1, 0x18000)),
    nothing('the job stops before the class', 'engine', stops_at=(0, 9)),
    nothing('the first copy is taken, and nothing follows', 'engine', halts=1),
    # what is left when a register does not answer; and which reason is told when there are two
    *(nothing(f'the job stops before the class, and {what} reads {x:08x}', 'engine', stops_at=(0, 9), at_done={what: x}) for what, x in (
        ('mmu_fault_id', 0xffffffff), ('mmu_fault_id', 0xbadf3000), ('ce2_intr_status', 0xffffffff), ('ce2_intr_status', 0xbadf3004),
        ('engine_status_1', 0xffffffff), ('engine_status_1', 0xbadfa000), ('sched_error', 0xbadf300a), ('sched_error', 0x0b))),
    *(nothing(f'the job stops before the class, and the second flag word reads {x:08x}', 'engine', stops_at=(0, 9), nth=nth('G3', 'pbdma_intr_1', 1, x))
      for x in (0xbadf301f, 0xffffffff, 0x7fffffe0)),
    nothing('two reasons: an address, and the time for a switch is over', 'address', lost_page=(1, 0x16000), at_done=dict(sched_error=SWITCH_TIMEOUT)),
    nothing('two reasons: an address, and a refused copy', 'address', lost_page=(2, 0x1a000), at_done=dict(ce2_intr_status=4)),
    nothing('two reasons: a refused copy and a refused command', 'launch', launch_error={1: 2}, up_done=dict(pbdma_intr_1=8)),
    nothing('two reasons: a refused command, and the time for a switch is over', 'refused', refuses={(0, 9): 4}, at_done=dict(sched_error=SWITCH_TIMEOUT)),
    nothing('the first copy is done, but the engine does not say so', 'idle', never_idle=1),
    nothing('the first copy is done but for one word, and the engine does not say so', 'engine', never_idle=1, off_ram={0xd4ffc: WANT[0xd4ffc // 4]}),
    # ---- some more marks
    nothing('the second copy is taken, and nothing follows', 'partial', halts=2),
    nothing('the second copy is done, but the engine does not say so', 'partial', never_idle=2),
    nothing('the engine refuses the second copy', 'launch', launch_error={2: 4}),
    nothing('the engine does not find the second page of the second target', 'address', lost_page=(2, 0x1e000)),
    nothing('the command unit does not take the second launch', 'refused', refuses={(0, 37): 3}),
    nothing('the third copy is taken, and nothing follows', 'partial', halts=3),
    nothing('the third copy is done, but the engine does not say so', 'partial', never_idle=3),
    nothing('the engine refuses the third copy', 'launch', launch_error={3: 6}),
    nothing('the engine does not find the last page of the third target', 'address', lost_page=(3, 0x31000)),
    nothing('the engine does not find the first page of the third source', 'address', lost_page=(3, 0x21000)),
    *(nothing(f'the job stops before word {k + 1}', 'partial', stops_at=(0, k)) for k in (30, 45, 63)),
    *(nothing(f'the last command stops before word {k + 1}', 'last', stops_at=(1, k)) for k in range(8)),
    nothing('another word stands in the place of the last mark', 'last', stops_at=(1, 0), wild={3: {RESULT_AT: PAYLOAD ^ 1}}),
    # ---- the last mark is late
    nothing('the marks are there at the first look', 'late', busy=dict(result=MARK_LOADS)),
    nothing('all stays in the L2 until the flush', 'late', kept_in_l2=True),
    nothing('all stays in the L2, the interrupt comes at once', 'late', ways=(1, 1, 1, 1), kept_in_l2=True, busy=dict(interrupt=0)),
    nothing('all stays in the L2, and the flush never ends', 'late', kept_in_l2=True, never={('fb_flush', 4)}),
    nothing('it is not seen before the rail is off', 'late', kept_in_l2=True, unwritten={(4, RESULT_AT)}, l2='keeps', load_bad={2: 0x33}),
    nothing('the job writes to another place', 'guard', stops_at=(0, 7), wild={3: {0xd1000: PAYLOAD}}),
    nothing('the job stops, and a gap has changed', 'spill', stops_at=(0, 45), also={}, wild={3: {0xd9114: 0x55}}),
    # ---- the last mark is there, but not all is well
    done('interrupt: it never comes', 'interrupt', ways=(1, 0, 1, 1), never={('interrupt', 1)}),
    *(done(f'interrupt: the command stops before word {k + 1}', 'interrupt', ways=(1, 0, 1, 1), stops_at=(1, k)) for k in (8, 9)),
    done('interrupt: at the last allowed load', busy=dict(interrupt=LONG - 1)),
    done('interrupt: just after the wait, in time for the first look', busy=dict(interrupt=LONG)),
    done('interrupt: it cannot be cleared', 'flag', sticky=dict(fifo_intr_0=FINISHED)),
    done('marks: at the last allowed look', busy=dict(result=MARK_LOADS - 1)),
    done('marks: at the first look', busy=dict(result=0)),
    done('marks: the time is zero', time=(0, 0)),
    done('marks: the time looks like the pattern', time=(WANT[(RESULT_AT + 8) // 4], WANT[(RESULT_AT + 12) // 4])),
    *(done(f'marks: number {k} has another payload', 'marks', also={at: payload ^ 1}) for k, (at, payload) in enumerate(MARKS[:4], 1)),
    done('marks: the first is not there', 'marks', also={MARK_AT[0] + 4 * n: WANT[MARK_AT[0] // 4 + n] for n in range(4)}),
    done('marks: the third comes after the last', 'marks', nth={}, also={MARK_AT[2]: 0}, off_ram={MARK_AT[2]: MARKS[2][1]}),
    done('marks: all other words are odd', also={at + 4: 0xffffffff for at in MARK_AT}),
    done('marks: the GPU changes more words where it may', also={0x30a00: 1, 0x30bfc: 2, 0x80000: 3, 0x801fc: 4}),
    *(done(f'marks: number {k} does not stay', 'guard', off_ram={at: 0}) for k, at in enumerate(MARK_AT, 1)),
    *(done(f'guard: the command also changes the word at {at:05x}', 'guard', also={at: 0x55}) for at in (
        0x00000, 0x1020c, 0x309fc, 0x30c00, 0x40098, 0x80200, 0xb0000, 0xc0000, 0xc00fc, 0xc0110, 0xc0210, 0xc0600, 0xc0ffc, 0xd0000, 0xd3000, 0xd5ffc, 0xdc000, 0xf0000, 0xffffc)),
    done('guard: a page changes when the rail goes off', 'guard', off_ram=dict.fromkeys(range(0x9a000, 0x9b000, 4), 0)),
    # ---- the copies
    *(done(f'behind: the data of copy {k} come after the marks', 'behind', late_data=set(range(k, 4))) for k in (1, 2, 3)),
    done('behind: one word comes after the marks', 'behind', also={0xe8ffc: WANT[0xe8ffc // 4]}, off_ram={0xe8ffc: COPIED_WORDS[0xe8ffc // 4]}),
    done('behind: one word is right only for a moment', 'wrong', off_ram={0xd4000: WANT[0xd4000 // 4]}),
    *(done(f'wrong: the word at {at:05x} is not copied', 'wrong', also={at: WANT[at // 4]}) for at in (0xd4000, 0xd4ffc, 0xd9024, 0xd9110, 0xdbf90, 0xe8000, 0xefffc)),
    done('wrong: the pages of the third target are not turned round', 'wrong', also={0xe8000 + n: WANT[(0xe0000 + n) // 4] for n in range(0, 0x8000, 4)}),
    done('wrong: the lines of the second target are shifted by a word', 'wrong', also={at: WANT[(origin + 4) // 4] for at, origin in LANDS[1].items()}),
    *(done(f'wrong: the engine refuses copy {k} and goes on', 'wrong', launch_error={k: 2}, goes_on=True) for k in (1, 2, 3)),
    *(done(f'spill: the word at {at:05x} changes', 'spill', also={at: word}) for at, word in (
        (0xd9000, 0), (0xd9020, 0), (0xd9114, WANT[0xd60fc // 4]), (0xd91a0, 0), (0xdbf94, 0), (0xdbffc, 0), (0xd2000, 0), (0xd2ffc, 0), (0xd6000, 0), (0xd610c, 0),
        (0xd7ffc, 0), (0xe0000, 0), (0xe7ffc, 0))),
    done('spill: the gaps are filled as well', 'spill', also={at: 0 for at in range(0xd9000, 0xdc000, 4) if at not in LANDED}),
    done('guard: gaps, sources and another place change', 'guard', also={0xd9000: 0, 0xd2000: 0, 0xdc000: 0}),
    # ---- the clocks
    done('clock: the high half moves on between the loads', nth={('timer_time_1', 4): (TIME >> 32) + 1}),
    done('clock: it reads as an error', bad=dict(timer_time_0=0xbadf3000, timer_time_1=0xbadf3000), verdict='flag'),
    done('clock: it stands still', at_on=dict(timer_time_0=0x1000, timer_time_1=0)),
    # ---- the state of the channel
    done('unsaved: the state of the channel does not come back', 'unsaved', unsaved=True),
    done('unsaved: GP_GET is lost when the rail goes off', 'unsaved', off_ram={SLOT_AT + 0x88: 0}),
    *(done(f'unsaved: {what} is {n}', 'unsaved', off_ram={SLOT_AT + at: n}) for what, at in (('GP_PUT', 0x8c), ('GP_GET', 0x88)) for n in (1, 3)),
    # ---- the flags
    *(done(f'flag: {n} is up with the result', 'flag', **comes_up('done', n)) for n in FLAGS),
    *(done(f'flag: the copy engine reads {x:08x} at the first look', 'flag', at_done=dict(ce2_intr_status=x)) for x in (4, 0xbadf3000, 0xffffffff)),
    done('flag: the copy engine shows other bits', at_done=dict(ce2_intr_status=0x7ffffffb)),
    *(done(f'flag: {n} comes up after 10 ms', 'flag', late={n: 0x10}) for n in FLAGS),
    *(done(f'flag: {n} is up after the empty runlist', 'flag', **comes_up('free', n)) for n in FLAGS),
    done('flag: an MMU fault with the result', 'flag', up_done=dict(fifo_intr_0=MMU_FAULT, mmu_fault_id=1 << 7)),
    done('flag: an MMU fault comes up after 10 ms', 'flag', late=dict(fifo_intr_0=MMU_FAULT), words=dict(mmu_fault_id=1 << 0x1b)),
    done('flag: the sum of the flags reads as an error at the first look', 'flag', ways=(1, 0, 1, 1), nth=nth('G3', 'fifo_intr_0', 3, 0xbadf3000)),
    done('flag: the sum of the flags reads ones at the first look', 'flag', ways=(1, 0, 1, 1), nth=nth('G3', 'fifo_intr_0', 3, 0xffffffff)),
    done('flag: the memory controller has a new error by the GPU', 'flag', mc_words=((0x200, 0, 0), (0x240, 0x00010059, 0xf4030000))),
    done('flag: the memory controller has another error by the GPU', 'flag', mc_words=((0x40, 0x58, 0x1000), (0x40, 0x58, 0x2000))),
    done('flag: the memory controller has an error of another kind', 'flag', mc_words=((0, 0, 0), (0x1000, 0, 0))),
    done('memory controller: an old error, nothing new', mc_words=((0x40, 0x00010059, 0xf4030000),) * 2),
    done('memory controller: a new error by someone else', mc_words=((0, 0, 0), (0x40, 0x16, 0x1000))),
    done('memory controller: only arbitration is new', mc_words=((0, 0, 0), (0x200, 0, 0))),
    # ---- the way back
    *(done(f'back out: engine {k} never gets idle', 'stuck', never={(f'engine{k}', 1)}) for k in (0, 1)),
    *(done(f'back out: engine {k} reads {x:08x}', 'stuck', nth=nth('E3', f'engine_status_{k}', 1, x)) for k in (0, 1) for x in (0xbadf3000, 0xffffffff)),
    done('back out: both engines idle at the last allowed load', busy=dict(engine0=LONG, engine1=LONG)),       # one load before the wait
    done('back out: the channel stays enabled', 'stuck', nth=nth('K1', 'ccsr_channel', 1, 0x02000101)),
    done('back out: the channel reads as an error', 'stuck', nth=nth('K1', 'ccsr_channel', 1, 0xbadf3000)),
    done('back out: the channel does not leave', 'stuck', never={('preempt', 1)}),
    done('back out: the channel leaves one load too late', 'stuck', busy=dict(preempt=LONG)),
    done('back out: the channel leaves at the last allowed load', busy=dict(preempt=LONG - 1)),
    done('back out: fifo_preempt reads as an error', 'stuck', nth=nth('K2', 'preempt', 1, 0xbad00000)),
    done('back out: the empty runlist is never taken', 'stuck', ways=(1, 1, 0, 1), never={('runlist', 2)}),
    done('back out: the runlist register reads as an error', 'stuck', ways=(1, 1, 0, 1), nth=nth('K3', 'eng_runlist_0', 2, 0xbad00000)),
    done('back out: the runlist is not empty then', 'stuck', nth=nth('K3', 'eng_runlist_0', 2, 1)),
    done('back out: the block stays bound', 'stuck', ignore_zero=['ccsr_channel_inst']),
    done('back out: no event for the empty runlist', ways=(1, 1, 0, 1), never={('event', 2)}),
    done('graphics off: never idle', 'busy', ways=(1, 1, 1, 0), never={('graphics', 1)}),
    done('graphics off: a context switch never ends', 'busy', ways=(1, 1, 1, 0), never={('switch', 1)}),
    done('graphics off: idle at the last allowed round', busy=dict(graphics=LONG)),                            # one load before the wait
    done('graphics off: one round too late', 'busy', ways=(1, 1, 1, 0), busy=dict(graphics=LONG + 1)),
    *(done(f'graphics off: {n} reads {x:08x}', 'busy', ways=(1, 1, 1, 0), nth=nth('K4', n, 1, x)) for n in QUIET_WORDS for x in (0xbadf3000, 0xffffffff)),
    done('graphics off: the unit shows up as on only in the fourth round', nth={
        k: w for n in range(1, 4) for k, w in nth('K4', 'mc_enable', n, EN_OPEN).items()}),
    done('graphics off: the unit has gone off by itself', 'busy', ways=(1, 1, 1, 0), at_free=dict(mc_enable=EN_OPEN)),
    done('close: the L2 is never written back', 'unsaved', never={('elpg', 1)}),
    done('close: the L2 one load too late', 'unsaved', busy=dict(elpg=LIMIT['elpg'])),
    done('close: the L2 reads as an error', 'unsaved', bad=dict(ltc0_g_elpg=0xbadf3000)),
    done('close: the L2 is through, but its register reads as an error', 'close', at_free=dict(ltc0_g_elpg=0xbad00000), l2='through'),
    done('close: fifo_intr_en_0 does not go to 0', 'close', ignore_zero=['fifo_intr_en_0']),
    done('close: fifo_intr_en_1 does not go to 0', 'close', ignore_zero=['fifo_intr_en_1']),
    done('hold: the memory controller needs three rounds', drains_after=1300),
    done('hold: at the last allowed try', drains_after=HOLD_ROUNDS * 600 - 6),
    done('hold: one load too late', 'hold', drains_after=HOLD_ROUNDS * 600 - 5),
    done('hold: never', 'hold', stat='never at the end'),
    done('end: a clock enable word differs', 'power', restored=0, enable_word_moves=True),
    # ---- registers that do not read back
    done('back: access timeout did not take', 'word', ignore=['timer_pri_timeout']),
    done('back: PFIFO off reads otherwise', 'word', nth=nth('F1', 'mc_enable', 1, EN_FIFO, last=True)),
    done('back: M1 reads otherwise', 'word', nth=nth('M1', 'mc_enable', 1, EN_FOUND, last=True)),
    done('back: P1 reads otherwise', 'word', nth=nth('P1', 'mc_enable', 1, EN_ALL, last=True)),
    done('back: the page size bit stays', 'word', ignore=['fb_mmu_ctrl']),
    done('back: fb_mmu_ctrl reads as an error once', 'word', nth={('fb_mmu_ctrl', 3): 0xbadf3000}),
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
    upto(4, 'sel_vco: reads ones', vco_word=0xffffffff),
    done('sel_vco: takes three loads to go back', vco_off=3),
    done('sel_vco: never goes back', vco_off='never'),
    done('sel_vco: reads as an error while it goes back', vco_off=3, nth={('sel_vco', sum(e == ('g', OFF['sel_vco']) for e in CLEAN_LOG)): 0xbadf3000}),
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
        self.named, self.clones = {}, {}                  # name: addresses; the same for name.suffix
        for a, n in self.text:
            self.named.setdefault(n, []).append(a)
            if '.' in n:
                self.clones.setdefault(n.split('.')[0], []).append(a)
        self.known, self.engines = {}, {}

    def pcs(self, names, exact):
        """Every instruction address of the functions called name, or name.suffix when the compiler cloned one."""
        if (names, exact) in self.known:                  # the same for every scenario of one image
            return self.known[names, exact]
        out = set()
        for name in names:
            found = self.named.get(name, []) + ([] if exact else self.clones.get(name, []))
            need(found if not exact else len(found) == 1, f'symbol {name}: {len(found)} definitions')
            for lo in found:
                later = bisect.bisect_right(self.starts, lo)
                need(later < len(self.starts) and self.starts[later] < self.base + len(self.head), 'no symbol after ' + name)
                out |= set(range(lo, self.starts[later], 4))
        self.known[names, exact] = frozenset(out)
        return self.known[names, exact]

    def addr(self, name):
        if name not in self.known:
            found = [a for a, n in self.text if n == name]
            need(len(found) == 1, f'symbol {name} not unique: {len(found)}')
            self.known[name] = found[0]
        return self.known[name]

    def word(self, pc):
        return struct.unpack_from('<I', self.head, pc - self.base)[0]

    def function_at(self, pc):
        best = None
        for a, n in self.text:
            if a > pc:
                break
            best = n
        return best


# Which instructions execute with a true condition is noted by the first of these C functions. Unicorn calls it before every single one of
# them: in the loops over the block that is millions of times. The others are for the long waits, a hundred thousand accesses each.
NOTE = r'''#include <stdint.h>
struct to { int (*reg_read)(void *, int, void *); const uint32_t *code; uint8_t *seen; uint32_t *times, first, cpsr; };
void note(void *uc, uint64_t pc, uint32_t size, struct to *to)
{
	uint32_t at = ((uint32_t)pc - to->first) / 4, f = 0;

	(void)size;
	++to->times[at];
	if (to->seen[at])
		return;
	to->reg_read(uc, to->cpsr, &f);
	uint8_t n = f >> 31, z = f >> 30 & 1, c = f >> 29 & 1, v = f >> 28 & 1;
	uint8_t holds[16] = { z, !z, c, !c, n, !n, v, !v, c && !z, !c || z, n == v, n != v, !z && n == v, z || n != v, 1, 1 };

	to->seen[at] = holds[to->code[at] >> 28];
}

/* A round of accesses while the probe waits. As long as the next access is the next one of the round it is answered here, "left" times at most.
   And the calls that compare the block of RAM, one for each word that differs: while "compare" is set they are only written down, and done
   here if the routine is not to run itself. Everything else is for Python, which then puts into the model what has passed (Run.catch_up). */
enum { WAIT, LOOK, LOAD, CALLS = 8192 };
struct access { uint32_t kind, pc, what, answer; };
struct quick {
	int (*reg_read)(void *, int, void *), (*reg_write)(void *, int, const void *);
	void (*code)(void *, uint64_t, uint32_t, void *);
	const uint32_t *ram, *want[2];
	struct access round[8];
	uint32_t length, at, left, passed, r0, r1, lr, pc, words, itself, compare, calls, called[CALLS][2];
};
struct page { struct quick *quick; uint64_t (*load)(void *, uint64_t, unsigned, void *); uint32_t address; };

static int again(struct quick *q, uint32_t kind, uint32_t pc, uint32_t what)
{
	const struct access *next = &q->round[q->at];

	if (!q->left || next->kind != kind || next->pc != pc || next->what != what)
		return 0;
	--q->left;
	++q->passed;
	q->at = q->at + 1 == q->length ? 0 : q->at + 1;
	return 1;
}

/* The first instruction of udelay(), which goes back at once, or of mocha_ram_look(), which runs. */
void entry(void *uc, uint64_t pc, uint32_t size, struct quick *q)
{
	uint32_t r0 = 0, lr = 0;

	q->reg_read(uc, q->r0, &r0);
	if (again(q, WAIT, pc, r0)) {
		q->reg_read(uc, q->lr, &lr);
		q->reg_write(uc, q->pc, &lr);
	} else if (!again(q, LOOK, pc, r0))
		q->code(uc, pc, size, 0);
}

/* The first instruction of mocha_ram_differs(from, copied). */
void differs(void *uc, uint64_t pc, uint32_t size, struct quick *q)
{
	uint32_t at = 0, copied = 0, lr = 0;

	if (!q->compare || q->calls == CALLS) {
		q->code(uc, pc, size, 0);
		return;
	}
	q->reg_read(uc, q->r0, &at);
	q->reg_read(uc, q->r1, &copied);
	q->called[q->calls][0] = at;
	q->called[q->calls++][1] = copied;
	if (q->itself)
		return;
	for (at /= 4; at < q->words && q->ram[at] == q->want[!!copied][at]; ++at)
		;
	at = at < q->words ? 4 * at : 4 * q->words;
	q->reg_write(uc, q->r0, &at);
	q->reg_read(uc, q->lr, &lr);
	q->reg_write(uc, q->pc, &lr);
}

/* A load from one of the register pages. */
uint64_t load(void *uc, uint64_t off, unsigned size, struct page *page)
{
	struct quick *q = page->quick;
	uint32_t pc = 0, answer = q->round[q->at].answer;

	q->reg_read(uc, q->pc, &pc);
	return size == 4 && again(q, LOAD, pc, page->address + off) ? answer : page->load(uc, off, size, 0);
}
'''


class To(ctypes.Structure):
    _fields_ = [(n, ctypes.c_void_p) for n in ('reg_read', 'code', 'seen', 'times')] + [(n, ctypes.c_uint32) for n in ('first', 'cpsr')]


class Access(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint32) for n in ('kind', 'pc', 'what', 'answer')]


class Quick(ctypes.Structure):
    _fields_ = [(n, ctypes.c_void_p) for n in ('reg_read', 'reg_write', 'code', 'ram', 'filled', 'copied')] + [('round', Access * 8)] + \
               [(n, ctypes.c_uint32) for n in ('length', 'at', 'left', 'passed', 'r0', 'r1', 'lr', 'pc', 'words', 'itself', 'compare', 'calls')] + \
               [('called', ctypes.c_uint32 * 2 * 8192)]


class Page(ctypes.Structure):
    _fields_ = [('quick', ctypes.c_void_p), ('load', ctypes.c_void_p), ('address', ctypes.c_uint32)]


@functools.lru_cache
def helpers():
    """The C functions above, compiled once for each process."""
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / 'note.c'
        source.write_text(NOTE)
        subprocess.run(['gcc', '-O2', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC', '-o', source.with_suffix('.so'), source], check=True)
        return ctypes.CDLL(source.with_suffix('.so'))


class Watch:
    """Notes which of the instructions pcs execute from now on with a true condition, and how often the run came to them."""

    def __init__(self, m, linked, pcs):
        import unicorn as uc
        from unicorn import arm_const as arm
        from unicorn.unicorn_py3.unicorn import uclib
        self.m, self.first, self.lib = m, min(pcs), uclib
        size = max(pcs) + 4 - self.first
        self.code = ctypes.create_string_buffer(linked.head[self.first - linked.base:][:size], size)
        self.marks, self.times = (ctypes.c_uint8 * (size // 4))(), (ctypes.c_uint32 * (size // 4))()
        self.to = To(ctypes.cast(uclib.uc_reg_read, ctypes.c_void_p), ctypes.cast(self.code, ctypes.c_void_p),
                     ctypes.cast(self.marks, ctypes.c_void_p), ctypes.cast(self.times, ctypes.c_void_p), self.first, arm.UC_ARM_REG_CPSR)
        self.hooks = []
        for pc in sorted(pcs):
            if pc - 4 in pcs:
                continue
            end = next(at for at in range(pc, max(pcs) + 4, 4) if at + 4 not in pcs)                      # one hook for each run of them
            hook = ctypes.c_size_t()
            need(uclib.uc_hook_add(m._uch, ctypes.byref(hook), uc.UC_HOOK_CODE, ctypes.cast(helpers().note, ctypes.c_void_p),
                                      ctypes.cast(ctypes.byref(self.to), ctypes.c_void_p), pc, end) == 0, 'uc_hook_add')
            self.hooks.append(hook)

    def found(self):
        """{address: times} since the last call."""
        out = {self.first + 4 * n: self.times[n] for n, mark in enumerate(bytes(self.marks)) if mark}
        for part in (self.marks, self.times):
            ctypes.memset(part, 0, ctypes.sizeof(part))
        return out

    def stop(self):
        for hook in self.hooks:
            need(self.lib.uc_hook_del(self.m._uch, hook) == 0, 'uc_hook_del')
        return self.found()


class Engine:
    """Unicorn with the code and the memory map of one image. It serves one run after the other, so that the code is translated once.
    seen, if given, collects the address of every probe instruction that executes with a true condition, outside the two routines that
    go through the whole block of RAM: sweep() watches those. With loops=False these two are not run: Run does what they do."""

    def __init__(self, linked, seen, loops):
        import unicorn as uc
        from unicorn import arm_const as arm
        from unicorn.unicorn_py3 import unicorn as binding
        uclib = binding.uclib
        self.ram = (ctypes.c_uint32 * (BLOCK_SIZE // 4))()
        self.run = None                    # whose turn it is
        m = self.m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
        m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
        m.mem_map(linked.base, (len(linked.head) + 0xfff) & ~0xfff, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_write(linked.base, linked.head)
        m.mem_map(STACK, 0x10000, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        m.mem_map(SENTINEL, 0x1000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_map_ptr(BLOCK, BLOCK_SIZE, uc.UC_PROT_READ | uc.UC_PROT_WRITE, ctypes.addressof(self.ram))
        pointer = lambda x: ctypes.cast(x, ctypes.c_void_p)
        self.python = [binding.uccallback(m, binding.HOOK_CODE_CFUNC)(lambda m, pc, size, _: self.run.entered(m, pc))]
        self.quick = Quick(pointer(uclib.uc_reg_read), pointer(uclib.uc_reg_write), pointer(self.python[0]), pointer(self.ram), pointer(FILLED),
                           pointer(COPIED), r0=arm.UC_ARM_REG_R0, r1=arm.UC_ARM_REG_R1, lr=arm.UC_ARM_REG_LR, pc=arm.UC_ARM_REG_PC,
                           words=BLOCK_SIZE // 4, itself=loops)
        self.pages = []
        for page in PAGES:
            load = binding.uccallback(m, binding.MMIO_READ_CFUNC)(lambda m, off, size, _, page=page: self.run.mmio_read(m, off, size, page))
            store = binding.uccallback(m, binding.MMIO_WRITE_CFUNC)(lambda m, off, size, value, _, page=page: self.run.mmio_write(m, off, size, value, page))
            self.python += load, store
            self.pages.append(Page(pointer(ctypes.byref(self.quick)), pointer(load), page))
            need(uclib.uc_mmio_map(m._uch, page, 0x1000, pointer(helpers().load), pointer(ctypes.byref(self.pages[-1])), pointer(store), None) == 0,
                 'uc_mmio_map')
        self.soc = linked.pcs(SOC_FUNCTIONS, exact=True)
        inside = self.soc | linked.pcs(PROBE_FUNCTIONS, exact=False)
        self.stubs = {linked.addr(n): 'stub_' + n for n in (*STUBS, *(() if loops else RAM_LOOPS))}
        self.ram_entries = {linked.addr(n): n.removeprefix('mocha_ram_') for n in RAM_FUNCTIONS}
        # Every instruction that is not the probe's own stops the run, unless a stub stands there; and the entries of the four routines
        # for the block are looked at. Those that run ten thousand times have a hook in C.
        waiting = {linked.addr('udelay'): 'entry', linked.addr('mocha_ram_look'): 'entry', linked.addr('mocha_ram_differs'): 'differs'}
        for pc, name in waiting.items():
            hook = ctypes.c_size_t()
            need(uclib.uc_hook_add(m._uch, ctypes.byref(hook), uc.UC_HOOK_CODE, pointer(getattr(helpers(), name)), pointer(ctypes.byref(self.quick)),
                                   ctypes.c_uint64(pc), ctypes.c_uint64(pc)) == 0, 'uc_hook_add')
        begin = linked.base
        for pc in (*sorted(inside | waiting.keys()), linked.base + len(linked.head)):
            if pc > begin:
                m.hook_add(uc.UC_HOOK_CODE, lambda m, pc, size, _: self.run.outside(m, pc), begin=begin, end=pc - 4)
            begin = pc + 4
        for pc in self.ram_entries.keys() - waiting.keys():
            m.hook_add(uc.UC_HOOK_CODE, lambda m, pc, size, _: self.run.ram_entry(m, pc), begin=pc, end=pc)
        self.seen, self.watch = seen, None if seen is None else Watch(m, linked, inside - linked.pcs(RAM_LOOPS, exact=True))


class Run:
    """The linked probe on the model of one scenario. seen and loops: see Engine."""

    def __init__(self, linked, sc, seen=None, loops=True):
        import unicorn as uc
        from unicorn import arm_const as arm
        from unicorn.unicorn_py3.unicorn import uclib
        self.uc, self.arm, self.lib = uc, arm, uclib
        self.l, self.sc, self.b = linked, sc, Board(sc)
        self.faults, self.i2c = [], []
        self.now, self.before = [], []                                   # the accesses since the last pause; those of the round before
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
            self.m.emu_start(self.l.addr(PROBE), SENTINEL, timeout=60 * 1000000)      # us; no scenario takes 5 s
            good = self.done
        except self.uc.UcError as exc:
            self.faults.append(f'unicorn: {exc} at 0x{self.m.reg_read(self.arm.UC_ARM_REG_PC):08x}')
        finally:
            self.catch_up()
            ctypes.memmove(own, engine.ram, BLOCK_SIZE)
            self.b.ram = own
            if engine.watch:
                self.executed = engine.watch.found()
                engine.seen.update(self.executed)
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

    def value(self, reg):
        """What m.reg_read() gives, without its detours: this runs a hundred thousand times in a long wait."""
        word = ctypes.c_uint32()
        self.lib.uc_reg_read(self.m._uch, reg, ctypes.byref(word))
        return word.value

    def put(self, reg, value):
        """The same for m.reg_write()."""
        self.lib.uc_reg_write(self.m._uch, reg, ctypes.byref(ctypes.c_uint32(value)))

    def reg(self, n):
        return self.value(self.arm.UC_ARM_REG_R0 + n)

    def ret(self, value):
        self.put(self.arm.UC_ARM_REG_R0, u32(value))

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

    def catch_up(self):
        """Puts into the model what C has answered."""
        quick, before = self.engine.quick, self.before
        quick.compare = 0
        if quick.calls:
            self.b.many([('ram', 'copied' if copied else 'differs', at) for at, copied in quick.called[:quick.calls]])
            self.now.append(None)
            quick.calls = 0
        if quick.length:
            (rounds, more), quick.length, quick.left, quick.passed, quick.at = divmod(quick.passed, quick.length), 0, 0, 0, 0
            self.b.repeat(before, rounds)
            for access in before[:more]:                                 # a round that goes on in another way
                self.now.append(access)
                need(self.b.ram_use('look', access[2]) is None if access[0] == LOOK else self.b.load(access[2] - BOOT0) == access[3], 'quiet()')

    def stub_udelay(self):
        us = self.reg(0)
        if not self.b.shown.endswith(TAIL + '\n'):
            self.b.wait(us)
            self.now.append((WAIT, self.value(self.arm.UC_ARM_REG_PC), us, 0))
            if len(self.b.log) > LONGEST:
                return self.fault('the probe does not come to an end')
            if self.now == self.before and None not in self.now and len(self.now) <= 8:                  # twice the same
                if self.b.problems:                                      # it has failed already: what comes now only takes long
                    return self.fault(f'{self.b.problems[:5]}')
                rounds, quick = self.b.quiet(self.now), self.engine.quick
                if rounds > 0:
                    quick.round[:len(self.now)] = [Access(*access) for access in self.now]
                    quick.length, quick.left = len(self.now), rounds * len(self.now)
            self.before, self.now = self.now, []
            return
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

    def comparing(self):
        """A call that compares was put into the model. The next ones are only noted there: C may do them."""
        self.engine.quick.compare = self.b.flushed and not self.b.problems and not self.b.fresh

    def stub_mocha_ram_differs(self):
        copied = self.reg(1)
        self.b.ram_use('copied' if copied else 'differs', self.reg(0))
        self.comparing()
        self.ret(next(differing(self.b.ram, self.reg(0) & ~3, COPIED if copied else FILLED), BLOCK_SIZE))

    def entered(self, m, pc):
        """udelay(), mocha_ram_look() or mocha_ram_differs(), if C did not answer it."""
        return self.ram_entry(m, pc) if pc in self.engine.ram_entries else self.outside(m, pc)

    def outside(self, m, pc):
        self.catch_up()
        if self.engine.stubs.get(pc) != 'stub_udelay':
            self.now.append(None)
        if pc not in self.engine.stubs:
            return self.fault(f'code outside the probe at 0x{pc:08x} ({self.l.function_at(pc)})')
        getattr(self, self.engine.stubs[pc])()
        self.put(self.arm.UC_ARM_REG_PC, self.value(self.arm.UC_ARM_REG_LR))

    def ram_entry(self, m, pc):
        if pc in self.engine.stubs:
            return self.outside(m, pc)
        self.catch_up()
        what = self.engine.ram_entries[pc]
        self.now.append((LOOK, pc, self.reg(0), 0) if what == 'look' else None)
        if what == 'differs' and self.reg(1):
            what = 'copied'                                              # against what it must hold when the copies are through
        self.b.ram_use(what, 0 if what == 'fill' else self.reg(0))
        if what in ('differs', 'copied'):
            self.comparing()

    def mmio_read(self, m, off, size, page):
        self.catch_up()
        address, pc = page + off, self.value(self.arm.UC_ARM_REG_PC)
        if pc not in self.soc:
            self.fault('register read outside gpu-copy.c')
        if size == 4 and address in LOADED:
            word = self.b.load(address - BOOT0)
            self.now.append((LOAD, pc, address, word))
            return word
        self.now.append(None)
        if size == 4 and address in (*GET, OSC_CTRL, BOOT0, *MC_ERROR):
            return self.b.read(address)
        self.fault(f'unexpected read 0x{address:08x}/{size}')
        return 0

    def mmio_write(self, m, off, size, value, page):
        self.catch_up()
        self.now.append(None)
        address = page + off
        if m.reg_read(self.arm.UC_ARM_REG_PC) not in self.soc:
            self.fault('register write outside gpu-copy.c')
        if size == 4 and address in STORED:
            return self.b.poke(address - BOOT0, value)
        if size == 4 and address in (MC_CTRL, RST_SET, RST_CLR, CLAMP, PLLP_OUTC):
            return self.b.write(address, value)
        self.fault(f'unexpected write 0x{address:08x}/{size}={value:#x}')


def waits(b, v):
    """The waits that matter, looked up in the finished run and not in the reference."""
    log, when, index = b.log, b.when, {}
    for i, e in enumerate(log):
        index.setdefault(e, []).append(i)
    where = lambda *entry: index.get(entry, [])
    acts = [i for i, e in enumerate(log) if e[0] != 'd']
    after = lambda i: acts[bisect.bisect_right(acts, i)]
    gw = lambda name, value: where('gw', OFF[name], value)
    g = lambda name: where('g', OFF[name])
    apart = lambda i, j, us, what: when[j] - when[i] >= us or need(False, f'{what}: {when[j] - when[i]} us, wanted {us}')

    def all_apart(run, us, what):
        """Each of these accesses at least us after the one before it."""
        times = [when[i] for i in run]
        need(min(map(operator.sub, times[1:], times), default=us) >= us, f'{what}: not {us} us apart')

    def polled(first, name, us, total, gave_up, what, entry=None):
        """Loads of one register, or looks at the RAM, right after access first: us apart, and at least total before giving up."""
        start, wanted = bisect.bisect_right(acts, first), entry or ('g', OFF[name])
        run = acts[start:next((k for k in range(start, len(acts)) if log[acts[k]] != wanted), len(acts))]
        all_apart(run, us, what)
        need(run and (not gave_up or when[after(run[-1])] - when[first] >= total), f'{what}: gave up early')
        return run[-1]

    def stock_wait(first, name, slot, limit):
        """The same for a wait of the stock code: at least its shorter pause, and its number of loads before giving up."""
        need(STOCK_MEMORY['longest_waits'][limit]['pause_us'][0] == PAUSE, 'stock pause')
        return polled(first, name, PAUSE, PAUSE * LIMIT[limit], v[slot + '_LOADS'] == LIMIT[limit], slot)

    def new_wait(first, name, slot, entry=None):
        """The same for a wait that is not taken from the stock code: 250 ms, by README.md."""
        return polled(first, name, 20, 250000, v[slot] == NEW_LOADS, slot, entry)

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
        polled(gw('sel_vco', 0)[-1], 'sel_vco', 2, 50000, v['OFF_LOADS'] == VCO_LOADS, 'sel_vco to 0')
    if phase >= 4:
        last = polled(gw('sel_vco', 1)[0], 'sel_vco', 2, 50000, v['PLL7_LOADS'] == VCO_LOADS, 'sel_vco to 1')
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
    stores_and_waits = lambda accesses: [a for a in accesses if a['kind'] in ('store', 'wait')]
    if phase >= 6:
        both_ways(stores_and_waits(STOCK_FIFO['accesses'])[1:5], gw('mc_enable', EN_FOUND)[1], gw('mc_enable', EN_FIFO)[0], 'PFIFO')
    if phase >= 7:
        unbound = (gw('ccsr_channel_inst', 0) or [len(log)])[0]          # the flags are read once more after K4
        a, b_ = [i for i in g('mc_intr_0') if i < unbound][-2:]
        apart(a + len(FLAGS) - 1, b_, 10000, 'second reading of the flags')
    if phase >= 8:
        both_ways(stores_and_waits(STOCK_MEMORY['accesses'])[:4], gw('mc_enable', EN_FIFO)[1], gw('mc_enable', EN_OPEN)[0], 'units')
    slots = ['M5', 'M6', 'B_FLUSH', 'LATE_FLUSH']
    for i, slot in zip(gw('flush_fb_flush', 1), slots):
        stock_wait(i, 'flush_fb_flush', slot, 'fb_flush')
    if phase >= 9:
        stock_wait(gw('ltcs_g_elpg', 1)[0], 'ltc0_g_elpg', 'L1', 'elpg')
    if phase >= 10:
        last = stock_wait(gw('flush_l2_system_invalidate', 1)[0], 'flush_l2_system_invalidate', 'M7', 'l2_system_invalidate')
        if v['SPACE_LOADS'] != NOT_READ:
            stock_wait(last, 'fb_mmu_ctrl', 'SPACE', 'space')
        if v['M9_LOADS'] != NOT_READ:
            stock_wait(gw('fb_mmu_invalidate', OPEN[8][3])[0], 'fb_mmu_ctrl', 'M9', 'empty')
    if phase >= 13:
        both_ways([a for a in stores_and_waits(STOCK['accesses']) if a['part'] == 'graphics'][:4], gw('mc_enable', EN_OPEN)[1],
                  gw('mc_enable', EN_ALL)[0], 'graphics unit')
        rounds = [i for i in g('gr_engine_status')][1:]                  # the first load belongs to the look after P3
        need(all(when[i] == when[i - len(QUIET_WORDS) + 1] for i in rounds), 'graphics unit: a pause within a round')
        all_apart(rounds, 20, 'graphics unit')
        need(v['QUIET_ROUNDS'] < NEW_LOADS or when[after(rounds[-1])] - when[rounds[0]] >= 250000, 'graphics unit: gave up early')

    def event(first, slot):
        """After a runlist was taken: the wait for bit 30, and the pause before the flags if E1 and E2 were made."""
        if v[slot + '_LOADS'] != NOT_READ:
            last = new_wait(first, 'fifo_intr_0', slot + '_LOADS')
            if seen_bit(v[slot + '_last'], TAKEN):
                cleared = [i for i in gw('fifo_intr_0', TAKEN) if i > last][0]
                apart(cleared, next(i for i in g('mc_intr_0') if i > cleared), 20, 'flags after E2')
    if phase >= 14:
        new_wait(gw('preempt', CHANNEL)[0], 'preempt', 'K2_LOADS')
        last = new_wait(gw('runlist', 0)[0], 'eng_runlist_0', 'K3_LOADS')
        event(gw('ccsr_channel_inst', 0)[0] + 1, 'K3_EVENT')
        before = [i for i, e in enumerate(log) if e[:2] == ('gw', OFF['ccsr_channel'])][-1]              # K1
        for k in (1, 0):                                                 # the loads right before it, and those before them
            loads = [i for i in g(f'engine_status_{k}') if i < before]
            before = loads[-min(v[f'IDLE{k}_LOADS'] + 1, NEW_LOADS)]
            new_wait(before - 1, f'engine_status_{k}', f'IDLE{k}_LOADS')
    if phase >= 15:
        event(new_wait(gw('runlist', 1)[0], 'eng_runlist_0', 'R2_LOADS'), 'R2_EVENT')
    if phase >= 17:
        started = gw(f'window_{PUT_WORD}', START[0][2])[0]
        last = polled(started, None, 20, 500000, v['MARK_LOOKS'] == MARK_LOADS, 'MARK_LOOKS', ('ram', 'look', RESULT_AT))
        if phase == 18:
            new_wait(last, 'fifo_intr_0', 'INTR_LOADS')


def key_of(v):
    """Which of the sequences() a set of printed values belongs to."""
    phase = v['PHASE']
    opened = {8: 2, 9: 5 if v['M6_LOADS'] == NOT_READ else 6, 10: 7 if v['M9_LOADS'] == NOT_READ else 9}
    return (phase, v['STORES'], opened.get(phase, 9 if phase > 10 else 0), v['STEPS'], int(seen_bit(v['R2_EVENT_last'], TAKEN)),
            int(phase >= 17 and seen_bit(v['FLAG1_fifo_intr_0'], FINISHED)), int(seen_bit(v['K3_EVENT_last'], TAKEN)), int(v['Q_STORES'] == 9))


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
        need(all(getattr(b, name) == getattr(ref, name) for name in ('when', 'us', 'loads', 'left', 'word_loads', 'vco_loads')),
             'the model has counted otherwise than the reference')
        need(bytes(b.ram) == bytes(ref.ram), 'the block of RAM ends otherwise than in the reference')
        astray = {'flip', 'bind_to', 'moved', 'wild'} & sc.keys()
        need(astray or not b.outside, f'the GPU looked outside the block: {b.outside[:3]}')
        need(not b.stray, f'the GPU wrote outside the block: {b.stray[:3]}')
        need(astray or b.wrote <= {BLOCK + at for at in (*(m + 4 * k for m in MARK_AT for k in range(4)), STATE_AT, STATE_AT + 0x14, STATE_AT + 0x18,
                                                         SLOT_AT + 0x88)}, f'the command unit wrote to {sorted(b.wrote)}')
        need(astray or touched(b) <= LANDED.keys(), f'the copy engine wrote to {sorted(touched(b) - LANDED.keys())[:3]}')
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
            found = (v['STAGE'], v['RESTORED'], key_of(v))
            need(found == (stage, sc['restored'], sc['key']), f'stage, restored, key: {found}')
            whole = SEQUENCES[key_of(v)]
            need(len(b.stores) == len(whole) and b.open and all(off == s[0] for (off, _), s in zip(b.stores, whole)),
                 f'{len(b.stores)} GPU stores, wanted {len(whole)}')
            need((b.state() == Board(sc).state()) == bool(sc['restored']), 'restored flag disagrees with the model')
            need(b.boot0_reads == (stage == 8), f'BOOT_0 loads {b.boot0_reads}')
            need(b.r28 == 0 and b.clamp == 1, 'rail or clamp left open')
            need(b.started == (v['PHASE'] >= 17), f'"start" was given {b.started} times')
            waits(b, v)
    except Failure as exc:
        raise Failure(f'{label}: {exc}') from None
    given = Values((n, v[n]) for n in shown(v['PHASE']))
    return dict(fixture=label, stage=v['STAGE'], restored=v['RESTORED'], phase=v['PHASE'], fifo_stores=v['STORES'], steps=v['STEPS'],
                soc_writes=sum(e[0] == 'w' for e in b.log), pmic_writes=sum(e[0] == 'pw' for e in b.log), boot0_loads=b.boot0_reads,
                gpu_loads=b.word_loads, gpu_stores=len(b.stores), window_loads=b.window_loads, window_stores=b.window_stores,
                words_changed=sum(1 for _ in differing(b.ram)) if v['RAM_BEFORE'] != NOT_READ else None, result=judge(given)['kind'],
                screen_lines=len(lines), **flushes(b), sum='%08x' % checksum(given.values()))


def touched(b):
    """The offsets of all words the copy engine wrote."""
    return {at - BLOCK for address, size in b.landed for at in range(address & ~3, address + size, 4)}


def flushes(b):
    """How often the screen is flushed while the rail and while the PLL is on. ../gpu-memory-path on the board: 44
    and 30 times in 682621 and 453304 us, so about 15 ms each."""
    def between(first, last):
        i, j = ([k for k, e in enumerate(b.log) if e == x] for x in (first, last))
        if not i or not j or j[-1] < i[0]:
            return 0
        return len({b.at[k] for k in range(i[0], j[-1] + 1)}) - 1
    return dict(flushes_rail_on=between(('pw', 0x28, 1), ('pw', 0x28, 0)),
                flushes_pll_on=between(('gw', OFF['gpcpll_cfg'], 1), ('gw', OFF['gpcpll_cfg'], 0)))


def fingerprint(run):
    """Everything that check() looks at in a run. One with the fingerprint of a run of the same scenario that passed would pass as well."""
    b = run.b
    found = hashlib.sha256(marshal.dumps((run.faults, run.i2c, b.problems, b.shown, b.log, b.at, b.when, b.outside, b.stray, sorted(b.wrote), b.landed,
                                          b.stores, sorted(b.state().items()), b.boot0_reads, b.started, len(b.open), b.us, sorted(b.loads.items()),
                                          sorted(b.left.items()), b.word_loads, b.vco_loads), 2))
    found.update(b.ram)
    return found.digest()


def replay_all(firmware_bin, nm_text, seen=None, numbers=range(len(SCENARIOS)), loops=True, passed=None):
    """seen and loops: see Run. numbers: which scenarios, in which order. passed: the fingerprints of runs that passed."""
    linked, told = Linked(firmware_bin, nm_text), []
    for n in numbers:
        run = Run(linked, SCENARIOS[n], seen, loops).go()
        if passed is None or fingerprint(run) != passed[n]:
            told.append(check(run, SCENARIOS[n]))
    return told


# The fixed operations of gpu-copy.c by number, from README.md and the READMEs of the steps before: (address, keep, set).
at_gpu = lambda seq: [(BOOT0 + off, keep, bits) for off, keep, bits in seq]
STORES = {
    'mocha_gpu_put': [(MC_CTRL, ~MC_GPU & 0xffffffff, MC_GPU), (MC_CTRL, ~MC_GPU & 0xffffffff, 0), (RST_SET, 0, GPU), (RST_CLR, 0, GPU),
                      (CLAMP, 0, 1), (CLAMP, 0, 0), (PLLP_OUTC, 0, PLLP_HALF), (PLLP_OUTC, 0, PLLP_FOUND)],
    'mocha_gpu_poke': at_gpu(RING + const(('gpc2clk_out', CLK_HALF), ('sel_vco', 0), ('sel_vco', 1), ('gpcpll_cfg', 0), ('gpcpll_cfg', 1),
                                          ('gpcpll_coeff', COEFF_SET)) + COUNT + bare(FIFO + OPEN[:5] + OPEN[6:] + CLOSE) + new(*NEW_LABELS)),
    'mocha_window_put': at_gpu([WINDOW_STORES[0][1], WINDOW_STORES[2][1], *START])}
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
    """gpu-copy.c alone in Unicorn: its registers log what is done to them, there is no stack, and the block of RAM has nothing
    around it."""

    def __init__(self, linked, seen=None):
        import unicorn as uc
        from unicorn import arm_const as arm
        from unicorn.unicorn_py3.unicorn import uclib
        self.uc, self.arm, self.linked, self.seen, self.log = uc, arm, linked, seen, []
        self.lib, self.word, self.answer = uclib, ctypes.c_uint32(), None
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
        if self.seen is None:
            yield
            return
        self.m.ctl_flush_tb()              # code that has already run once would run on without the hooks
        watch = Watch(self.m, self.linked, self.linked.pcs((name,), exact=True))
        yield
        self.seen.update(watch.stop())

    @contextlib.contextmanager
    def writes(self):
        """Every store to the block, as (address, size)."""
        out = []
        hook = self.m.hook_add(self.uc.UC_HOOK_MEM_WRITE, lambda m, access, address, size, value, _: out.append((address, size)),
                               begin=BLOCK, end=BLOCK + BLOCK_SIZE - 1)
        yield out
        self.m.hook_del(hook)

    def call(self, name, n=0, second=0xa5a5a5a5):
        """(what was done to the registers, what the routine returned)"""
        self.log.clear()
        m, arm, word = self.m, self.arm, self.word
        for reg, word.value in ((arm.UC_ARM_REG_R0, n), (arm.UC_ARM_REG_R1, second), (arm.UC_ARM_REG_SP, 0), (arm.UC_ARM_REG_LR, SENTINEL),
                                (arm.UC_ARM_REG_CPSR, 0x1d3)):
            need(self.lib.uc_reg_write(m._uch, reg, ctypes.byref(word)) == 0, 'uc_reg_write')
        try:
            m.emu_start(self.linked.addr(name), SENTINEL, timeout=60 * 1000000)
        except self.uc.UcError as exc:
            raise Failure(f'{name}({n:#x}): unicorn: {exc} at 0x{m.reg_read(arm.UC_ARM_REG_PC):08x}')
        need(m.reg_read(arm.UC_ARM_REG_PC) == SENTINEL, f'{name}({n:#x}) does not return')
        need(self.lib.uc_reg_read(m._uch, arm.UC_ARM_REG_R0, ctypes.byref(word)) == 0, 'uc_reg_read')
        return list(self.log), word.value


def sweep(firmware_bin, nm_text, seen=None):
    """gpu-copy.c alone: every routine with every small and some large arguments. The scenarios use only the designed numbers;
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

    def call(name, *args):
        nonlocal calls
        calls += 1
        got, value = alone.call(name, *args)
        need(not got, f'{name}{args} touches registers: {got[:3]}')
        return value

    ends = [PLACE[p] - BLOCK + d for p, size in dict(TABLE_SIZE, result=0x1000).items() for d in (0, size)]
    ends += [at_va(c[where] + k * c[pitch]) + d for c in COPIES for where, pitch in (('source', 'pitch_in'), ('target', 'pitch_out'))
             for k in range(c['lines']) for d in (0, c['line'])]
    places = sorted({at + d for at in (*ends, *TABLE_WORDS) for d in (-8, -4, 0, 4, 8)} | {0, 4, BLOCK_SIZE - 4} | set(END_AT.values()) |
                    set(range(0x5c, BLOCK_SIZE, 0x3334)))
    images = [(0, FILLED, WANT), (1, COPIED, COPIED_WORDS)]              # before the copies, and when they are through
    with alone.watched('mocha_ram_want'):                                # the same description as the fill, for single words
        for copied, _, words in images:
            for at in places:
                need(call('mocha_ram_want', at, copied) == words[at // 4], f'mocha_ram_want({at:#x}, {copied}) is not as described')
    with alone.writes() as written, alone.watched('mocha_ram_fill'):
        call('mocha_ram_fill')
    need(bytes(ram) == FILLED, 'the block is not filled as described')
    need(sorted(written) == [(BLOCK + at, 4) for at in range(0, BLOCK_SIZE, 4)], 'not every word of the block is written once')
    with alone.writes() as written:                                      # these only look
        with alone.watched('mocha_ram_differs'):
            at, found = call('mocha_ram_differs', 0, 1), []              # in a block that is only filled in, exactly the targets are missing
            while at < BLOCK_SIZE:
                found.append(at)
                at = call('mocha_ram_differs', at + 4, 1)
            need(found == sorted(LANDED), 'mocha_ram_differs does not miss exactly what is to be copied')
            for copied, image, _ in images:
                find = lambda start: call('mocha_ram_differs', start, copied)
                ctypes.memmove(ram, image, BLOCK_SIZE)
                for start in (BLOCK_SIZE - 4, BLOCK_SIZE, BLOCK_SIZE + 4, 0x7ffffffc, 0xfffffffc):
                    need(find(start) == BLOCK_SIZE, f'mocha_ram_differs({start:#x}, {copied}) finds something in a good block')
                for at in places:
                    for bit in (0, 31):
                        ram[at // 4] ^= 1 << bit
                        for start in (max(0, at - 0x40), at, at + 3):
                            need(find(start) == at, f'bit {bit} of the word at {at:05x} is wrong and not found')
                        ram[at // 4] ^= 1 << bit
                need(find(0) == BLOCK_SIZE, 'mocha_ram_differs finds something in a good block')
                for at, other in ((0, BLOCK_SIZE - 4), (0x7fffc, 0xc3000), (BLOCK_SIZE - 4, 0)):
                    ram[at // 4] ^= 1
                    need(find(0) == at, f'the word at {at:05x} is wrong and not found from the start')
                    need(find(at + 4) == BLOCK_SIZE, f'something is found behind {at:05x}')
                    ram[at // 4] ^= 1
            ctypes.memmove(ram, FILLED, BLOCK_SIZE)
        with alone.watched('mocha_ram_look'):
            for at in places:
                need(all(call('mocha_ram_look', at + d) == WANT[at // 4] for d in (0, 3)), f'mocha_ram_look({at:#x}) gives another word')
            for at in (BLOCK_SIZE, BLOCK_SIZE + 4, 0x80000000, 0xffffffff):
                need(call('mocha_ram_look', at) == 0xdead0000, f'mocha_ram_look({at:#x}) looks somewhere')
    need(not written and bytes(ram) == FILLED, 'a routine that only looks has written')
    first = TEST_AT // 4
    with alone.watched('mocha_ram_put'):
        for n in ARGUMENTS:
            ram[first] = 0x99999999
            call('mocha_ram_put', n)
            want = {0: 0x33, 1: 0}.get(n, 0x99999999)
            need(ram[first] == want, f'mocha_ram_put({n:#x}) leaves {ram[first]:08x}')
            ram[first] = 0
            need(bytes(ram) == FILLED, f'mocha_ram_put({n:#x}) writes elsewhere')
    return calls


# ---------------------------------------------------------------------------
# Decoding a transcription

PROGRESS = ('ram: ', 'power: ', 'ring: ', 'pll: ', 'fifo: ', 'mem: ', 'window: ', 'channel: ', 'start: ', 'look: ', 'off: ', 'restoring', 'reading ',
            'start state differs')


def parse(lines):
    """Lines from 'begin' to 'end sum=' -> the printed values by name, or Failure."""
    lines = [' '.join(x.split()) for x in lines if x.strip()]
    need(lines and lines[0] == BEGIN, 'first line must be: ' + BEGIN)
    need(re.fullmatch(r'end sum=[0-9a-f]{8}', lines[-1]), 'last line must be: end sum=xxxxxxxx')
    v = Values()
    waiting, used = START_LINES + END_LINES + A_LINES + M_LINES + B_LINES + C_LINES, []
    for line in lines[1:-1]:
        if line.startswith(PROGRESS):
            continue
        for fmt in waiting:                # lines of one letter are identical in form: they fill in order
            names = re.findall(r'\{(\w+)\}', fmt)
            m = re.fullmatch(re.sub(r'\{\w+\}', '([0-9a-f]{8})', fmt), line)
            if m:
                v.update(zip(names, (int(x, 16) for x in m.groups())))
                waiting.remove(fmt)
                used.append(fmt)
                break
        else:
            raise Failure('line not understood or given twice: ' + line)
    need('PHASE' in v, 'the last c line is missing')
    wanted = shown(v['PHASE'])
    missing = [n for n in wanted if n not in v]
    need(not missing, f'missing values: {missing}')
    need(sorted(used) == sorted(START_LINES + lines_of(v['PHASE'])), 'lines that do not belong to the phase')
    need(checksum(v[n] for n in wanted) == int(lines[-1][8:], 16), 'checksum differs from the screen: check the transcription')
    return v


def rules():
    """(kind of result, value, what it must be, test, words next to a good one that the test must refuse). A run passes when all of these
    hold; README.md puts them as ten conditions."""
    every = [1 << bit for bit in range(32)]

    def exact(kind, want, *slots):
        return [(kind, s, '%08x' % want, lambda w: w == want, lambda w: [w ^ x for x in every]) for s in slots]

    def fewer(kind, limit, *slots):
        return [(kind, s, f'less than {limit}', lambda w: w < limit, lambda w: [limit, limit + 1]) for s in slots]

    def fits(kind, text, *slots, clear=0, up=0):
        """Read, no error word and not ones, these bits clear, those set."""
        return [(kind, s, 'no error word' + text, lambda w: w != NOT_READ and not silent(w) and not w & clear and w & up == up,
                 lambda w: [0xffffffff, *(w | x for x in every if clear & x), *(w & ~x for x in every if up & x)]) for s in slots]
    flags = lambda prefix: [prefix + n for n in FLAGS]
    others = lambda prefix: [prefix + n for n in FLAGS if n != 'fifo_intr_0']
    flush = LIMIT['fb_flush']
    return [
        *exact('ram', 0, 'RAM_BEFORE'),
        *exact('word', FIFO_ON[0][3], 'T1_timer_pri_timeout'), *exact('word', EN_FOUND, 'F1_mc_enable'),
        *exact('word', EN_FIFO, 'F2_mc_enable', 'M1_mc_enable'),
        *exact('earlier', 17, 'STORES'), *exact('earlier', EN_OPEN, 'M2_mc_enable'), *exact('earlier', 0, *flags('OPEN_')),
        *fits('earlier', '', 'OPEN_fb_mmu_ctrl'), *fits('earlier', ', bit 16 clear', 'OPEN_fb_mmu_debug_ctrl', clear=1 << 16),
        *fits('word', ', bit 0 clear', 'M3_fb_mmu_ctrl', clear=1),
        *exact('earlier', OPEN[3][3], 'M4_bus_bar1_block'), *fewer('earlier', flush, 'M5_LOADS', 'M6_LOADS'),
        *fewer('earlier', LIMIT['l2_system_invalidate'], 'M7_LOADS'), *fewer('earlier', LIMIT['space'], 'SPACE_LOADS'),
        *fewer('earlier', LIMIT['empty'], 'M9_LOADS'), *exact('earlier', 0, *flags('BOUND_')),
        *exact('window', 0, 'B1', 'B5', 'SEEN_fifo_intr_0', *flags('READY_')), *exact('window', 0x33, 'B2'), *exact('window', 0x55, 'B4', 'B4_cpu'),
        *fewer('window', flush, 'B_FLUSH_LOADS'), *exact('window', WANT[PAGE_AT[-1] // 4], 'PAGE_word'), *exact('window', STEPS, 'STEPS'),
        *exact('word', NEW['P1'][2], 'P1_mc_enable'), *exact('graphics', EN_ALL, 'P2_mc_enable'),
        *exact('graphics', NEW['P3'][2], 'P3_gr_gpfifo_ctl'), *fits('graphics', '', *('ON_' + n for n in ON_WORDS[:4])),
        *fits('graphics', ', bit 0 clear', 'ON_ccsr_channel', clear=1), *fits('graphics', ', bit 31 clear', 'ON_ccsr_channel_inst', clear=1 << 31),
        *fits('graphics', ', bit 2 clear', 'ON_ce2_intr_status', clear=1 << 2),
        ('graphics', 'ON_therm_gate_ctrl_1', 'no error word, bits 1:0 not 2', lambda w: w != NOT_READ and not silent(w) and w & 3 != 2,
         lambda w: [0xffffffff, w & ~3 | 2]),
        *exact('graphics', 0, *flags('ON_')),
        *exact('bind', NEW['C2'][2], 'C2_ccsr_channel_inst'), *exact('bind', NEW['R1'][2], 'R1_runlist_base'),
        *fits('bind', ', bit 0 set, bits 19:16 clear', 'C3_ccsr_channel', clear=0x000f0000, up=1),
        *exact('bind', 0, 'BIND_sched_disable', 'BIND_eng_runlist_0', *flags('BIND_')),
        *fits('bind', ', bits 15:13 clear', 'BIND_pbdma_status_0', clear=0xe000),
        *fewer('runlist', NEW_LOADS, 'R2_LOADS'), *fits('runlist', ', bit 20 clear', 'R2_last', clear=1 << 20),
        *fits('runlist', ', no bit besides 30', 'R2_EVENT_last', clear=~TAKEN), *exact('runlist', 0, *flags('TAKEN_')),
        *exact('position', 0, 'G1_gp_put', 'G2_gp_get'),
        *exact('guard', 0, 'RAM_OUTSIDE'), *exact('spill', 0, 'RAM_GAPS', 'RAM_FROM', 'RAM_WORD'), *exact('spill', BLOCK_SIZE, 'RAM_FIRST'),
        *(row for k, (_, payload) in enumerate(MARKS, 1) for row in (*exact('marks' if k < len(MARKS) else 'guard', payload, f'MARK{k}_1'),
                                                                     *exact('guard', payload, f'END_mark{k}'))),
        *exact('wrong', 0, 'RAM_TO1', 'RAM_TO2', 'RAM_TO3', 'RAM_WORD_TO'), *exact('wrong', BLOCK_SIZE, 'RAM_FIRST_TO'),
        *exact('behind', 0, 'LIVE_TO1', 'LIVE_TO2', 'LIVE_TO3', 'LIVE_WORD_TO'), *exact('behind', BLOCK_SIZE, 'LIVE_FIRST_TO'),
        *fits('flag', ', bit 2 clear', 'FIRST_ce2_intr_status', clear=1 << 2),
        *fits('flag', ', no bit besides 31', 'FLAG1_fifo_intr_0', clear=~FINISHED), *fits('interrupt', ', bit 31 set', 'FLAG1_fifo_intr_0', up=FINISHED),
        *exact('flag', 0, *others('FLAG1_'), *flags('FLAG2_'), *flags('FREE_')),
        *fewer('stuck', NEW_LOADS, 'IDLE0_LOADS', 'IDLE1_LOADS', 'K2_LOADS', 'K3_LOADS'),
        *fits('stuck', ', bit 31 clear', 'IDLE0_last', 'IDLE1_last', clear=1 << 31), *fits('stuck', ', bit 0 clear', 'K1_ccsr_channel', clear=1),
        *fits('stuck', ', bit 20 clear', 'K2_last', clear=1 << 20), *exact('stuck', 0, 'K3_last', 'K4_ccsr_channel_inst'),
        *exact('unsaved', 2, *list(END_AT)[:2]),
        *fewer('busy', NEW_LOADS, 'QUIET_ROUNDS'), *fits('busy', ', bit 15 clear', 'QUIET_engine_status_0', clear=0x8000),
        *fits('busy', ', bit 0 clear', 'QUIET_gr_engine_status', clear=1), *exact('busy', 9, 'Q_STORES'),
        *fewer('close', LIMIT['elpg'], 'L1_LOADS'), *fits('close', ', bit 0 clear', 'L1_last', clear=1),
        *exact('close', 0, 'S2_fifo_intr_en_0', 'S3_fifo_intr_en_1'),
        ('hold', 'HELD_STAT1', 'bit 2 set', lambda w: w != UNSTABLE and w >> 2 & 1, lambda w: [UNSTABLE, w & ~4]),
        *fewer('hold', HOLD_ROUNDS, 'HELD_ROUNDS'),
        *exact('power', 1, 'RESTORED')]


RULES = rules()
# These must be so only if the last mark came, and so must the interrupt.
WITH_RESULT = {*(f'MARK{k}_1' for k in range(1, 6)), *(p + what for p in ('RAM_', 'LIVE_') for what in ('TO1', 'TO2', 'TO3', 'FIRST_TO', 'WORD_TO')),
               'FIRST_ce2_intr_status', *END_AT}
# Values that no rule looks at: for the record, or already behind a gate that PHASE shows as passed.
RECORDED = {'F_SUM', *('OPEN_' + n for n in UNIT_WORDS[2:]), 'B4_cpu_at_once', 'N1_fifo_bar1_base', 'C1_ccsr_channel', 'R2_EVENT_LOADS',
            *(s + '_last' for s in ('M5', 'M6', 'M7', 'SPACE', 'M9', 'B_FLUSH')), *(p + n for p in ('MC1_', 'MC2_') for n in MC_NAMES),
            *(f'CLOCK{k}_{what}' for k in (1, 2, 3) for what in ('hi', 'lo', 'hi_again', 'us')), 'MARK_LOOKS', 'INTR_LOADS',
            *(f'MARK{k}_{n}' for k in range(1, 6) for n in (2, 3, 4)), 'USERD_gp_get', 'USERD_gp_put', *('FIRST_' + n for n in FIRST_WORDS),
            *waited('LATE_FLUSH', 'K3_EVENT'), 'LATE_cpu', 'LATE_window', *('MORE_' + n for n in (*MORE_WORDS, *REFUSED_WORDS)), *FAULT_NAMES,
            'OFF_LOADS', 'OFF_sel_vco', 'OFF_gpcpll_cfg', 'RAM_MARKS', 'RAM_USERD', 'RAM_CHANNEL', 'END_saved_gp_put', 'END_saved_gp_get',
            'RAIL_US', 'PLL_US', 'PHASE'}
RESULTS = dict(
    ram='the block of RAM does not hold what the CPU writes: nothing was switched on',
    earlier='a part that worked on 2026-12-24 did not work this time',
    window='the window does not show what is in the block: there was no channel, and the graphics unit stayed off',
    graphics='the graphics unit or the copy engine is not as expected, or the channel is in use: there was no channel',
    bind='the channel was not bound as expected: the runlist was not submitted',
    runlist='the runlist was not taken as expected: not started',
    position='the place in the ring was not 0: not started',
    unnoticed='no mark at all: the GPU did not notice "start"',
    unfetched='no mark at all: the command unit knows of the work but has not fetched the ring',
    unfinished='no mark at all: the job was fetched, but its first command did not do what it should',
    unclear='no mark at all, and the registers of the command unit do not tell where it stopped',
    address='marks are missing: the copy engine did not find an address',
    launch='marks are missing: the copy engine got the copy and says that something in it is wrong',
    refused='marks are missing: the command unit does not take a command for the copy engine',
    switch='marks are missing: the channel does not get to the copy engine, the switch hangs',
    engine='only the first mark: stopped where the engine is chosen or started, and nothing tells why',
    idle='the first copy is done, but the wait for the engine did not end',
    partial='the first copy is done, but the one with a pitch or the one over several pages is not',
    last='all copies are done, but the command behind them did not finish',
    late='everything was done, but the last mark was not in the memory within 500 ms',
    guard='words of the block have changed that should not, or a mark did not stay',
    spill='the gaps in the second target or one of the sources have changed',
    wrong='the marks came, but there are wrong words in the targets',
    behind='the copies are right, but their data came later than the marks',
    marks='the last mark came, but one of the others is missing or wrong',
    flag='the copies are right, but an error flag is set or the memory controller has a new error by the GPU',
    interrupt='the copies are right, but the interrupt of the last command did not come',
    stuck='the copies are right, but the channel could not be taken back as expected',
    unsaved='the copies are right, but GP_PUT and GP_GET are not both 2 in the memory at the end: the state of the channel was not saved',
    busy='the copies are right, but the graphics unit did not get idle: Q1 to Q9 were left out',
    word='the copies are right, but a register does not read back as expected',
    close='the copies are right, but shutting down did not go as expected',
    hold='the copies are right, but the memory controller never reported the GPU as held before the rail went off',
    power='the copies are right, but the power end state differs')
PASSED = 'the copy engine did all three copies without firmware, and not one word is wrong'


def early(v):
    """Why the probe stopped in a part that has worked before."""
    if v['STAGE'] < 8:
        return 'stopped at: ' + ('start state check' if v['T_STAT1'] == NOT_READ else STAGE_TEXT[v['STAGE']])
    lost = v['LOADS_WITHOUT_LOCK'] >= LOCK_LOADS
    return ['BOOT_0 does not select GK20A: the GPU was not written', 'first gate refused: GPU not written',
            'second gate refused: priv ring reset, PLL not touched',
            ('PLL did not lock' if lost else 'PLL locked but the coefficients read back differently') + '; clock stayed on bypass',
            f'sel_vco never read 1 (last {v["PLL7_sel_vco"]:08x}): FIFO not touched', 'third gate refused: FIFO not touched',
            'first look refused: PFIFO did not come up as expected, or holds something; F3-F16 not written',
            f'a FIFO register reads as an error ({v["F_LAST"]:08x}) after {v["STORES"]} of 17 stores',
            'the units between the GPU and the memory did not come up as expected: the GPU was not given any address',
            'the window is not bound, or a flush does not end: the window was not used',
            'an invalidation does not end, or an error flag came up: the window was not used'][v['PHASE']]


def error_word_of_mc(v):
    """The memory controller's error record before and after, by ../gpu-memory-path/reference/mc-errors/mcerr.c; None when it was not read twice."""
    old, new = ([v[p + n] for n in MC_NAMES] for p in ('MC1_', 'MC2_'))
    if NOT_READ in (old[0], new[0]):
        return None
    bits, changed, client = new[0] & ~old[0] & ~(1 << 9), new[1:] != old[1:], new[1] & 0x7f          # bit 9: arbitration, no error
    by_gpu = client in MC_GPU_CLIENTS
    return dict(before=['%08x' % w for w in old], after=['%08x' % w for w in new], new_bits='%08x' % bits, record_changed=changed,
                client=client, by_gpu=by_gpu, access='write' if new[1] >> 16 & 1 else 'read',
                address='%x' % ((new[1] >> 20 & 3) << 32 | new[2]), new_error_of_the_gpu=bool(changed and by_gpu or bits and not changed))


def left_by_the_test(v):
    """Between B2 and B5 the first word of the USERD is not 0. If the window test stops there, or if the L2 is not written back after B5,
    it may stay so: that is no wrong write."""
    written_back = v['L1_LOADS'] < LIMIT['elpg'] and not silent(v['L1_last'])
    return ((v['PHASE'] == 12 and 2 <= v['STEPS'] <= 4 or v['PHASE'] >= 12 and not written_back) and
            (v['RAM_OUTSIDE'], v['RAM_FIRST']) == (1, TEST_AT) and v['RAM_WORD'] in (0x33, 0x55))


def bits_of(word):
    """The bits of a register that answered; 0 for one that did not, or was not read."""
    return 0 if word == NOT_READ or silent(word) else word


def in_the_switch(v):
    """The engines that hang while the channel is loaded or saved: busy, and state 5, 6 or 7. By hw_fifo_gk20a.h."""
    return [n for n in (0, 1) if bits_of(v[f'FIRST_engine_status_{n}']) >> 31 and v[f'FIRST_engine_status_{n}'] >> 13 & 7 in (5, 6, 7)]


def marks_there(v):
    """Which marks have been in the memory: right after the wait, or at the end."""
    return [k for k, (_, payload) in enumerate(MARKS, 1) if payload in (v[f'MARK{k}_1'], v[f'END_mark{k}'])]


def why_not(v):
    """The rows of README.md for a run without the last mark in time."""
    there, get, put = marks_there(v), v['FIRST_pbdma_gp_get'], v['FIRST_pbdma_gp_put']
    if len(MARKS) in there or PAYLOAD in (v['LATE_cpu'], v['LATE_window']):
        return 'late'
    if not there:                                                        # as in ../gpu-first-command, now with two entries in the ring
        return 'unfinished' if get in (1, 2) else 'unfetched' if (put, get) == (2, 0) else 'unnoticed' if put == 0 else 'unclear'
    if bits_of(v['FAULT_id']) >> 0x1b & 1:
        return 'address'
    if bits_of(v['FIRST_ce2_intr_status']) & 4:
        return 'launch'
    if bits_of(v['FIRST_pbdma_intr_1']) & 0x1f:
        return 'refused'
    if in_the_switch(v) or bits_of(v['MORE_sched_error']) & 0xff == SWITCH_TIMEOUT:
        return 'switch'
    return {1: 'idle' if v['RAM_TO1'] == 0 else 'engine', 4: 'last'}.get(max(there), 'partial')


def judge(v):
    """The criteria table of README.md. passed is true for its first row only."""
    phase = v['PHASE']

    def applies(kind, slot):
        if slot in WAY_NAMES and phase >= 11 or slot in ('RAM_OUTSIDE', 'RAM_FIRST', 'RAM_WORD') and left_by_the_test(v):
            return False                                                 # those are not printed then: their gate is passed
        if phase < 18 and (slot in WITH_RESULT or kind == 'interrupt') or phase < 17 and (v[slot] == NOT_READ or slot in ('STORES', 'STEPS')):
            return False
        return not (slot[:8] == 'END_mark' and v[f'MARK{slot[8:]}_1'] != MARKS[int(slot[8:]) - 1][1])           # it was wrong from the start
    broken = [(kind, slot, want) for kind, slot, want, test, _ in RULES if applies(kind, slot) and not test(v[slot])]
    problems = [f'{slot} is {v[slot]:08x}, wanted {want}' for _, slot, want in broken]
    kinds, record = {kind for kind, _, _ in broken}, error_word_of_mc(v)
    if record and record['new_error_of_the_gpu']:
        kinds.add('flag')
        problems.append('the memory controller has a new error record: ' + ' '.join(record['after']))
    early_words = [p for p in PLACES if phase < 17 and v['RAM_BEFORE'] == 0 and p not in NEVER and v['RAM_' + p] not in (0, NOT_READ)]
    if early_words:                                                      # nothing was started: they must be as the CPU left them
        kinds.add('guard')
        problems += [f'RAM_{p} is {v["RAM_" + p]:08x}, wanted 00000000 without "start"' for p in early_words]
    first = ('ram', 'guard', 'spill')
    kind = next((k for k in first if k in kinds), None)
    if kind is None:
        if phase == 18:
            kind = next((k for k in RESULTS if k in kinds), 'pass')
        elif phase == 17:
            kind = why_not(v)
        else:
            kind = 'earlier' if phase < 11 else {11: 'window', 12: 'window', 13: 'graphics', 14: 'bind', 15: 'runlist', 16: 'position'}[phase]
    if phase < 11 and kind == 'earlier':
        problems.insert(0, early(v))
    if phase in (11, 12):
        problems.insert(0, f'step {v["STEPS"] + 1} of {STEPS + 1} did not go well: {STEP_NAMES[v["STEPS"]]}')
    if phase == 17:
        problems.insert(0, f'no {PAYLOAD:08x} in the memory within 500 ms; marks that came: {marks_there(v)}')
    result = PASSED if kind == 'pass' else problems[0] if kind == 'earlier' else RESULTS[kind]
    if kind == 'guard':
        result += '; the GPU was never given an address' if phase < 9 else '' if phase >= 17 else '; the GPU was not started'
    return dict(passed=kind == 'pass', kind=kind, result=result, problems=problems)


def save_word(word):
    """timer_pri_timeout_save_0 split as the GV100 manual does: supporting evidence only."""
    return None if not word else dict(word='%08x' % word, error=bool(word & 1), access='store' if word & 2 else 'load',
                                      address='%06x' % (word & 0xfffffc), target_fecs=bool(word >> 31))


def belongs(word):
    """Which word of the block this is, if it is one of the pattern: no two of those are equal. Copied words tell so where they are from."""
    at = (word ^ PATTERN) - BLOCK
    if 0 <= at < BLOCK_SIZE and at % 4 == 0 and WANT[at // 4] == word:
        return f'the word of {BLOCK + at:08x}'
    return {0x33: 'what the CPU wrote for B2', 0x55: 'what B3 writes'}.get(word)


def stock_names(name):
    """A table of names in the stock fifo_gk20a.c."""
    text = (FIFO_STEP / 'reference/fifo_gk20a.c').read_text()
    return re.findall(r'"([^"]*)"', re.search(r'static const char \* const %s\[\] = \{(.*?)\};' % name, text, re.S)[1])


def fault_record(v):
    """An MMU fault as the stock get_exception_mmu_fault_info() takes it apart."""
    ident, inst, low, high, info = (v[n] for n in FAULT_NAMES)
    if ident == NOT_READ:
        return None
    out = dict(word='%08x' % ident, units=None if silent(ident) else [
        dict(unit='%02x' % n, name=FAULT_UNITS.get(n)) for n in range(32) if ident >> n & 1])
    if info == NOT_READ:
        return out
    hub = info >> 6 & 1
    return dict(out, taken_apart='%02x' % next(u for u in FAULT_UNITS if ident >> u & 1), address='%x' % ((high & 0xff) << 32 | low),
                instance_block='%x' % ((inst & 0x0fffffff) << 12), type=dict(enumerate(stock_names('fault_type_descs'))).get(info & 15),
                access='write' if info >> 7 & 1 else 'read', client=info >> 8 & 0x1f, side='hub' if hub else 'gpc',
                client_name=stock_names('hub_client_descs')[info >> 8 & 0x1f] if hub else None)


STEP_SLOTS = [['B1'], ['B2'], ['B4', 'B4_cpu_at_once'], ['B_FLUSH_LOADS', 'B4_cpu'], ['B5']]


def fifo_sum_before():
    """F_SUM as it would have been on 2026-12-23, from the words ../gpu-fifo-enable printed one by one."""
    values = json.loads(FIELD_FIFO.read_text())['decode']['values']
    return checksum(int(values[f'{label}_{what}'], 16) for label, *_ in FIFO_ON[3:] for what in ('found', 'back'))


def names_in(path, first, last):
    """{number: name} from a list of the nouveau driver."""
    rows = re.search(re.escape(first) + r'(.*?)' + re.escape(last), (HERE / path).read_text(), re.S)[1]
    return {int(number, 16): name for number, name in re.findall(r'\{ (0x[0-9a-f]+), "([^"]+)" \}', rows)}


def copy_engine(v):
    """What tells about the copy engine, and about the way to it."""
    refused, code = bits_of(v['FIRST_pbdma_intr_1']) & 0x1f, v['MORE_ce2_launch_error']
    bits = names_in('../gpu-fifo-enable/reference/nouveau-v4.9/engine_fifo_gk104.c', 'gk104_fifo_pbdma_intr_1[] = {', '};')
    codes = names_in('reference/nouveau-v4.9/engine_ce_gk104.c', 'gk104_ce_launcherr_report[] = {', '};')
    return dict(could_not_start_a_copy=bool(bits_of(v['FIRST_ce2_intr_status']) & 4),
                reason=codes.get(code & 15) if v['PHASE'] == 17 and not silent(code) else None,
                refused_by_the_command_unit=[name for bit, name in bits.items() if refused & bit], hangs_in_the_switch=in_the_switch(v),
                privileged=None if v['PHASE'] != 17 or silent(v['MORE_pbdma_hce_ctrl']) else bool(v['MORE_pbdma_hce_ctrl'] >> 5 & 1))


def gpu_clock(v, k):
    """One reading of the GPU's clock, and the firmware's right after it; None if one of the words is an error."""
    high, low, again = words = [v[f'CLOCK{k}_{what}'] for what, _ in CLOCK]
    return None if any(map(silent, words)) else ((high if low >> 31 else again) << 32 | low, v[f'CLOCK{k}_us'])        # the high half may move on


def times(v):
    """README.md: how many ns of its own the GPU counts in one us, and how long the copies took by that. Only for the record."""
    read, at = [gpu_clock(v, k) for k in (1, 2, 3)], [v[f'MARK{k}_4'] << 32 | v[f'MARK{k}_3'] for k in range(1, 6)]
    there = [v[f'MARK{k}_1'] == payload for k, (_, payload) in enumerate(MARKS, 1)]
    rate = lambda one, other: (other[0] - one[0]) / ((other[1] - one[1]) % (1 << 32) or 1) if one and other else None
    counted = [rate(read[0], read[k]) for k in (1, 2)]
    per_us = counted[1] or TICKS
    took = [(at[k + 1] - at[k]) / per_us if there[k] and there[k + 1] else None for k in range(4)]           # mark to mark: 1, 2, 3, end
    return dict(ns_of_the_gpu_in_one_us=dict(first_look=counted[0], second_look=counted[1], expected=TICKS),
                from_start_to_the_first_mark_us=(at[0] - read[0][0]) / per_us if there[0] and read[0] else None,
                copies=[dict(bytes=4 * c['words'], us=us, bytes_in_one_us=4 * c['words'] / us if us and us > 0 else None) for c, us in zip(COPIES, took)],
                from_the_last_copy_to_the_end_us=took[3])


def wrong_word(at, word):
    """The first wrong word of the targets, as README.md wants it told."""
    return None if at >= BLOCK_SIZE else dict(address='%08x' % (BLOCK + at), target=int(LANDED[at][2]) if at in LANDED else None, holds='%08x' % word,
                                              is_=belongs(word), wanted='%08x' % COPIED_WORDS[at // 4], wanted_is=belongs(COPIED_WORDS[at // 4]))


def command_unit(v):
    """What the first look, and without a result the second, tell about the command unit. Bits by hw_fifo_gk20a.h and hw_pbdma_gk20a.h."""
    status = v['FIRST_pbdma_status_0']
    out = dict(noticed=None if silent(v['FIRST_pbdma_gp_put']) else v['FIRST_pbdma_gp_put'],
               fetched=None if silent(v['FIRST_pbdma_gp_get']) else v['FIRST_pbdma_gp_get'],
               channel_on_it=None if silent(status) or not status >> 13 & 7 else status & 0xfff,
               engines={n: dict(busy=bool(w >> 31), channel=w & 0xfff if w >> 13 & 7 else None) for n, w in (
                   ('graphics', v['FIRST_engine_status_0']), ('CE2', v['FIRST_engine_status_1'])) if not silent(w)})
    if v['PHASE'] == 17:
        at = v['MORE_pbdma_get']
        where = [f'word {(at - va) // 4 + 1} of {what}' for what, va, words in (('the job', JOB_VA, JOB_WORDS), ('the last command', COMMAND_VA, COMMAND_WORDS))
                 if va <= at <= va + 4 * words]
        out.update(next_word=where[0] if where else None,
                   method='%x' % ((v['MORE_pbdma_method0'] & 0xfff) if not silent(v['MORE_pbdma_method0']) else 0),
                   sched_error_code=None if silent(v['MORE_sched_error']) else v['MORE_sched_error'] & 0xff,
                   bind_error_code=None if silent(v['MORE_bind_error']) else v['MORE_bind_error'] & 0xff)
    return out


def decode(v):
    stage, boot0, phase = v['STAGE'], v['BOOT0'], v['PHASE']
    need(stage <= 8 and v['RESTORED'] <= 1 and key_of(v) in SEQUENCES, 'stage, restored flag, phase, stores or steps out of range')
    wrote = v['T_STAT1'] != NOT_READ
    out = dict(values={n: '%08x' % v[n] for n in shown(phase)}, wrote_anything=wrote, steps_completed=stage,
               stopped_at=None if stage == 8 else ('ram check' if v['RAM_BEFORE'] not in (0, NOT_READ) else 'start state check')
               if not wrote else STAGE_TEXT[stage], restored=bool(v['RESTORED']), judgement=judge(v))
    if v['RAM_BEFORE'] != NOT_READ:
        out['ram'] = dict(differed_before=v['RAM_BEFORE'], differ_after=dict(
            marks=v['RAM_MARKS'], targets=[v[f'RAM_TO{k}'] for k in (1, 2, 3)], gaps=v['RAM_GAPS'], sources=v['RAM_FROM'],
            userd_of_the_channel=v['RAM_USERD'], state_of_the_channel=v['RAM_CHANNEL'], elsewhere=v['RAM_OUTSIDE']),
            first_never=None if v['RAM_FIRST'] >= BLOCK_SIZE else dict(
                address='%08x' % (BLOCK + v['RAM_FIRST']), holds='%08x' % v['RAM_WORD'], is_=belongs(v['RAM_WORD']),
                wanted='%08x' % WANT[v['RAM_FIRST'] // 4]))
        if wrote:
            out['ram']['at_the_end'] = {n.removeprefix('END_'): '%08x' % v[n] for n in END_AT}
            out['ram']['first_in_a_target'] = wrong_word(v['RAM_FIRST_TO'], v['RAM_WORD_TO']) if phase >= 17 else None
    if stage == 8:
        out['boot0'] = dict(word='%08x' % boot0, selects_gk20a=boot0 >> 20 & 0x1ff == 0x0ea)
        out['phase'], out['fifo_stores'] = phase, v['STORES']
        if phase >= 3:
            out['off'] = dict(loads_without_0=v['OFF_LOADS'], on_bypass=v['OFF_sel_vco'] == 0, disabled=v['OFF_gpcpll_cfg'] & 1 == 0)
            out['pll_enabled_us'] = v['PLL_US']
        if 3 <= phase < 8:
            out['lock'] = dict(locked=v['LOADS_WITHOUT_LOCK'] < LOCK_LOADS, loads_without_lock=v['LOADS_WITHOUT_LOCK'])
        if 4 <= phase < 8:
            out['switch'] = dict(loads_without_1=v['PLL7_LOADS'], sel_vco='%08x' % v['PLL7_sel_vco'])
        if 5 <= phase < 8:
            second = v['CNT_second']
            out['counted_mhz'] = None if error_word(second) else (second & 0xfffff) * REF_MHZ / REF_CYCLES
        if phase >= 7:
            out['fifo_words'] = dict(sum='%08x' % v['F_SUM'], same_as_on_2026_12_23=v['F_SUM'] == fifo_sum_before())
        if 8 <= phase < 11:
            out['units'] = {n: '%08x' % v['OPEN_' + n] for n in UNIT_WORDS}
        if phase >= 8:
            out['loads_that_did_not_end_a_wait'] = {n.removesuffix('_LOADS'): v[n] for n in shown(phase) if n.endswith('_LOADS') and v[n] != NOT_READ}
        if phase >= 11:
            good = v['STEPS']
            out['window'] = [dict(step=n + 1, what=STEP_NAMES[n], went_well=n < good, words={
                s: '%08x' % v[s] + (f' ({belongs(v[s])})' if belongs(v[s]) else '') for s in STEP_SLOTS[n] if v[s] != NOT_READ})
                for n in range(min(good + 1, len(STEP_SLOTS)))]
            if good >= 5:
                last = min(good - 5, len(PAGE_AT) - 1)
                out['pages'] = dict(good=good - 5, of=len(PAGE_AT), last=dict(address='%08x' % (BLOCK + PAGE_AT[last]), read='%08x' % v['PAGE_word'],
                                                                              wanted='%08x' % WANT[PAGE_AT[last] // 4]))
        if phase >= 13:
            out['graphics_unit'] = {n: '%08x' % v['ON_' + n] for n in ON_WORDS[:4]}
            out['copy_engine_before'] = {n: '%08x' % v['ON_' + n] for n in ENGINE_WORDS}
        if phase >= 17:
            looks = v['MARK_LOOKS']
            out['copies'] = dict(
                marks={'%08x' % payload: ['%08x' % v[f'MARK{k}_{n}'] for n in range(1, 5)] for k, (_, payload) in enumerate(MARKS, 1)},
                last_mark_seen_after_at_least_us=PAUSE * looks if looks < MARK_LOADS else None,
                interrupt_after_at_least_us=PAUSE * v['INTR_LOADS'] if v['INTR_LOADS'] < NEW_LOADS else None,
                wrong_words_right_after=[v[f'LIVE_TO{k}'] for k in (1, 2, 3)], first_right_after=wrong_word(v['LIVE_FIRST_TO'], v['LIVE_WORD_TO']),
                times=times(v), engine=copy_engine(v),
                userd_at_the_first_look=dict(gp_get='%08x' % v['USERD_gp_get'], gp_put='%08x' % v['USERD_gp_put']), command_unit=command_unit(v))
        out['mmu_fault'] = fault_record(v)
        out['memory_controller'] = error_word_of_mc(v)
        out['held_before_the_rail_went_off'] = dict(held=v['HELD_STAT1'] != UNSTABLE, rounds_without=v['HELD_ROUNDS'])
        out['save_0'] = {n.removesuffix('_save_0'): save_word(v[n]) for n in shown(phase) if n.endswith('_save_0') and v[n] not in (0, NOT_READ)}
        out['error_words'] = [n for n in shown(phase) if n in AT and AT[n] >= AT['PRE_mc_enable'] and error_word(v[n])]
        out['rail_on_us'] = v['RAIL_US']
        out['note'] = ('Raw words. error_words lists words of the form badxxxxx; whether a word is plausible '
                       'otherwise is not judged here.')
    else:
        out['verdict'] = 'no BOOT_0: ' + out['stopped_at']
    if not v['RESTORED']:
        out['attention'] = 'the end state differs from the start state: compare the s and e lines'
    return out


def transcript(sc):
    """What a person would copy from the screen: from the begin line to the end line. And the values that are printed."""
    v, b = reference(sc)
    need(not b.problems, f'{sc["name"]}: {b.problems[:5]}')
    lines = b.shown.split('\n')
    return Values((n, v[n]) for n in shown(v['PHASE'])), lines[lines.index(BEGIN):lines.index(TAIL)]


def wait_checks(name):
    """waits() must object when any single wait of this run is taken out. It does not see the waits between two
    attempts of the status rule; those are only compared with the reference. How many it missed."""
    v, b = reference(next(sc for sc in SCENARIOS if sc['name'] == name))
    waits(b, v)
    log, when, tried, looks = b.log, b.when, 0, 0
    for i, e in enumerate(log):
        if e[0] != 'd':
            continue
        if log[i - 1] == ('ram', 'look', RESULT_AT):
            looks += 1
            if looks > 3:                  # a long wait: three of its equal pauses are enough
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


def one_bit(change):
    """One wrong bit in a word of the tables, the runlist, the ring or the command; or in the address the window is bound to."""
    at, bit = change
    sc = done('', bind_to=OPEN[3][3] ^ 1 << bit) if at is None else done('', flip={at: 1 << bit})
    v, b = reference(sc)
    kind = judge(Values((n, v[n]) for n in shown(v['PHASE'])))['kind']
    where = f'bit {bit} of ' + ('the binding' if at is None else f'{at:05x}')
    need(not b.problems, f'{where}: {b.problems[:2]}')
    allowed = place_of(at) not in NEVER if at is not None else True
    need(allowed or kind == 'guard', f'{where}: judged {kind}')
    if b.stray:
        found = 'started, and the GPU wrote outside the block'
    elif v['PHASE'] >= 17 and any(place_of(x) in NEVER for x in (*(w - BLOCK for w in b.wrote), *touched(b)) if 0 <= x < BLOCK_SIZE):
        found = 'started, and the GPU wrote to a wrong place in the block'
    elif v['PHASE'] >= 17:
        found = 'started, ' + ('all marks' if v['PHASE'] == 18 else 'the last mark missing') + ', no write to a wrong place'
    else:
        found = 'stopped before "start"'
    return found, (at, bit)


def table_bits(pool):
    """Every single wrong bit in the words that stock-sequence.json puts into the block, and in the address the window is bound to: what
    the model makes of it. A wrong bit is there from the moment the window is bound, that is after the CPU has compared the block."""
    found = list(pool.map(one_bit, [(at, bit) for at in (*TABLE_WORDS, None) for bit in range(32)], chunksize=8))
    words = lambda what: sorted({f'{at:05x}' for w, (at, _) in found if w == what})
    return dict(tried=len(found), **dict(sorted(Counter(what for what, _ in found).items())),
                words_with_a_write_outside_the_block=words('started, and the GPU wrote outside the block'),
                words_with_a_write_to_a_wrong_place_in_it=words('started, and the GPU wrote to a wrong place in the block'))


def round_trip(n):
    """One scenario from the screen back to its values, and what they are judged to be."""
    sc = SCENARIOS[n]
    v, lines = transcript(sc)
    got = parse(lines)
    need(got == v, sc['name'] + ': round trip')
    d = decode(got)
    need(d['steps_completed'] == (sc['stage'] or 0) and d['wrote_anything'] == (sc['stage'] is not None), sc['name'] + ': decode')
    kind = d['judgement']['kind']
    need(kind == sc['verdict'], f'{sc["name"]}: judged {kind}, wanted {sc["verdict"]}: {d["judgement"]["problems"][:3]}')
    need(d['judgement']['passed'] == (kind == 'pass') == (not d['judgement']['problems']), sc['name'] + ': passed flag')
    return kind


def transcription_checks():
    by = {sc['name']: sc for sc in SCENARIOS}
    told = lambda name: decode(transcript(by[name])[0])
    # what is told about a wrong word, a fault, the memory controller, the FIFO words of the step before, and where the command stopped
    need(told('way: the GPU takes the first page of the block')['window'][0]['words'] == {'B1': '5a53c5a4 (the word of f4000000)'}, 'place of a wrong word')
    fault = told('way: bit 0 of the table word at 40008 is wrong')
    need({k: fault['mmu_fault'][k] for k in ('taken_apart', 'address', 'instance_block', 'type', 'side', 'client_name')} ==
         dict(taken_apart='04', address='1000', instance_block='f4010000', type='pte', side='hub', client_name='host cpu') and
         fault['ram']['first_never'] == dict(address='f4040008', holds='00f40300', is_=None, wanted='00f40301'), f'fault: {fault["mmu_fault"]}')
    lost = told('no result: the ring is looked for where nothing is')['mmu_fault']
    need((lost['taken_apart'], lost['address'], lost['instance_block'], lost['type'], lost['client_name']) == ('07', '111000', 'f4080000', 'pte', 'host'),
         f'fault of the command unit: {lost}')
    missed = told('no result: the engine does not find the second page of the second target')['mmu_fault']
    need([missed[k] for k in ('taken_apart', 'address', 'instance_block', 'type', 'access', 'client_name')] ==
         ['1b', '1e000', 'f4080000', 'pte', 'write', 'ce2'], f'fault of the copy engine: {missed}')
    stolen = told('flag: the memory controller has a new error by the GPU')['memory_controller']
    need((stolen['client'], stolen['access'], stolen['address'], stolen['new_bits']) == (0x59, 'write', 'f4030000', '00000040'), f'record: {stolen}')
    need(told('back: as on 2026-12-23')['fifo_words']['same_as_on_2026_12_23'] and
         not told('all steps, all clear')['fifo_words']['same_as_on_2026_12_23'], 'comparison with the FIFO words of 2026-12-23')
    halted = told('no result: the job stops before word 46')['copies']['command_unit']
    need((halted['noticed'], halted['fetched'], halted['channel_on_it'], halted['next_word'], halted['method']) ==
         (2, 1, CHANNEL, 'word 46 of the job', '18'), f'{halted}')
    said = [told('no result: ' + name)['copies']['engine'] for name in ('the engine refuses the second copy', 'the command unit does not take the class: bit 4',
                                                                       'the switch to the copy engine hangs in engine 0')]
    need((said[0]['could_not_start_a_copy'], said[0]['reason'], said[1]['refused_by_the_command_unit'], said[2]['hangs_in_the_switch']) ==
         (True, 'SRC_LINE_EXCEEDS_PITCH', ['HCE_ILLEGAL_CLASS'], [0]) and said[2]['privileged'] is False, f'{said}')
    shifted = told('wrong: the pages of the third target are not turned round')['ram']['first_in_a_target']
    need((shifted['address'], shifted['target'], shifted['is_'], shifted['wanted_is']) ==
         ('f40e8000', 3, 'the word of f40e0000', 'the word of f40e7000'), f'{shifted}')
    clocks = told('all steps, all clear')['copies']['times']
    need(all(abs(clocks['ns_of_the_gpu_in_one_us'][k] - TICKS) < 1 for k in ('first_look', 'second_look')) and
         abs(told('clock: the high half moves on between the loads')['copies']['times']['ns_of_the_gpu_in_one_us']['second_look'] - TICKS) < 1 and
         [c['bytes'] for c in clocks['copies']] == [4096, 7680, 32768] and all(c['us'] > 0 for c in clocks['copies']), f'{clocks}')
    clean, body = transcript(CLEAN)
    # any single wrong value in the new part of a clean run must be noticed by the criteria, or is known to be only recorded
    ruled = [(kind, slot) for kind, slot, *_ in RULES]
    slots, known = {slot for _, slot in ruled}, {'RESTORED', *WAY_NAMES, *B_NAMES, *C_NAMES}
    need(len(set(ruled)) == len(ruled) == len(slots) + 1 and not slots & RECORDED and slots | RECORDED == known,
         f'a value has no rule or two: {(slots | RECORDED) ^ known or slots & RECORDED}')
    need(judge(clean)['passed'], 'a clean run does not pass')
    on_the_way = transcript(by['invalidate: the queue never empties'])[0]                # these print what is not on the screen of a clean run
    tried = 0
    for _, slot, _, _, wrong in RULES:
        run = on_the_way if slot in WAY_NAMES else clean
        for word in (0xbadf3000, *([NOT_READ] if run is clean else []), *wrong(run[slot])):
            said = judge(Values(run, **{slot: word}))
            need(not said['passed'] and any(slot in problem for problem in said['problems']) or
                 slot in {f'END_mark{k}' for k in range(1, 6)} and not said['passed'], f'{slot} = {word:08x} passes')
            tried += 1
    rejected = 0
    for i, line in enumerate(body):
        for m in re.finditer(r'(?<![0-9a-f])[0-9a-f]{8}(?![0-9a-f])', line) if line[:2] in ('s ', 'e ', 't ', 'b ', 'c ', 'bo', 'en') else ():
            digit = m.start() + 7
            bad = line[:digit] + ('0' if line[digit] != '0' else '1') + line[digit + 1:]
            try:
                parse(body[:i] + [bad] + body[i + 1:])
            except Failure:
                rejected += 1
            else:
                raise Failure('a changed digit was accepted: ' + bad)
    other = transcript(by['gate 3: count too low'])[1]
    a_line = next(x for x in other if x.startswith('a '))
    b_line = next(x for x in body if x.startswith('b '))
    where = body.index(b_line)
    for broken in (body[1:], body[:-1], body[:1] + body[2:], body + [body[1]], body[:2] + body[1:], body[:where] + body[where + 1:],
                   body[:where] + [a_line] + body[where:], [a_line if x == b_line else x for x in body]):
        try:
            parse(broken)
        except Failure:
            rejected += 1
        else:
            raise Failure('a damaged transcription was accepted')
    return dict(values_with_a_rule=len(slots), wrong_values_noticed=tried, damaged_rejected=rejected)


def selftest(pool):
    """Parts that do not depend on each other, in the processes of a pool."""
    checks = pool.submit(transcription_checks)
    missed = [pool.submit(wait_checks, name) for name in (
        'all steps, all clear', 'sel_vco: takes three loads to go back', 'no result: all stays in the L2 until the flush')]
    kinds = Counter(pool.map(round_trip, range(len(SCENARIOS)), chunksize=4))
    need(set(kinds) == {'pass', *RESULTS}, f'a row of the criteria has no scenario: {set(RESULTS) - set(kinds)}')
    bits = table_bits(pool)
    return dict(transcription=dict(round_trips=len(SCENARIOS), kinds=dict(sorted(kinds.items())), **checks.result()),
                single_waits_missed=sum(x.result() for x in missed), single_wrong_bits=bits)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--decode', type=Path, metavar='FILE')
    g.add_argument('--selftest', action='store_true')
    ap.add_argument('--jobs', type=int, default=8, help='processes for the self-test (default 8)')
    args = ap.parse_args()
    try:
        if args.selftest:
            with concurrent.futures.ProcessPoolExecutor(args.jobs, mp_context=multiprocessing.get_context('fork')) as pool:
                print(json.dumps(selftest(pool), indent=2))
        else:
            data = args.decode.read_bytes()
            out = decode(parse(data.decode('ascii').splitlines()))
            out['transcription_sha256'] = hashlib.sha256(data).hexdigest()
            print(json.dumps(out, indent=2))
    except Failure as exc:
        raise SystemExit(f'FAIL: {exc}')


if __name__ == '__main__':
    main()
