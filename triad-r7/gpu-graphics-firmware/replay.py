#!/usr/bin/python3 -B
"""Offline replay of the linked GK20A graphics firmware probe; nothing touches a device.

Derived from ../gpu-copy-engine/replay.py. New here: the two small processors of the graphics
unit with their memories, the ports through which the CPU fills and reads them, their start
and the mailbox. Gone: the channel, the runlist, the command unit and the copy engine. None of
the stock words is written down in this file. The register stores come from stock-sequence.json
and those of the steps before from their own files; the stock_sequence.py of each step makes
them by running the stock code (build.py runs the one of this step again and compares). The
words of the firmware are read from the stock file where stock-sequence.json says they stand,
and only after their hashes were found right. Nothing here takes them apart, and no message
shows one of them: hidden() leaves out what goes through a port and what is in the list.

Stores to the GK20A and through its window are allowed only in the order of main_line(), and
from any place in it only one of the ENDINGS may follow. At the end the stores must be exactly
those of whole() for what the probe printed. A use of the window is answered by translating its
address through the tables that are in the RAM at that moment. Between the GPU and the RAM the
model has an L2 that hands written data on only when it is flushed. The model objects on its
own when a unit is touched before it is on, when a memory of a processor is used while it is
being cleared or without its port opened for that, when a processor is started without the
right words in both of them, in the wrong order or twice, when a question is asked before
"ready" or while another is open, when the graphics unit is cleared while it is busy, and to
all that ../gpu-memory-path/replay.py objects to.

Board is this file's own model. It was not compared with hardware. Its values are
synthetic, NOT predictions. What the replay can show:
  - every access, in order, with every value written and every wait, equal to an
    independent description of README.md (reference()) and, for all accesses that
    change something and all GK20A loads, to a plain list (expected_log());
  - that nothing is written when the start state is not the one recorded on
    2026-12-13, that nothing is switched on when the block of RAM does not hold or
    the firmware in the image has changed, and that each gate that refuses leaves
    what comes after it unwritten;
  - that no processor is started unless every word was read back right, that each is
    started at most once, and that after any end everything that was written is taken
    back: the graphics unit, the FIFO, the PLL, the rail;
  - that the block holds the same words after the fill and at the end;
  - what is on the screen at every access, that nothing takes longer than SILENCE
    without a new word on it, and that the final text and the checksum equal the
    independent rendering.
sweep() runs the routines of gpu-graphics.c alone with every argument up to 255 and some
large ones, for several contents of the registers: each number makes exactly the
designed accesses, all others none. The routines that work on the whole block run
there on a block of their own with nothing around it.

A wait is up to 100000 times the same round of loads and a pause. Once a round came twice,
some lines of C (NOTE) answer it in place of the model, as often as Board.quiet() says that
nothing changes; Board.repeat() counts them. In the same way they compare the accesses that
store a part of the firmware or read it back with those Board.part() expects, up to the first
that is another one; Board.follow() then puts them into the model. The reference goes through
every round and every word, and both must end with the same accesses, times and counts.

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
import zlib
from array import array
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
FIFO_STEP, MEMORY_STEP, COMMAND_STEP = (HERE.parent / n for n in ('gpu-fifo-enable', 'gpu-memory-path', 'gpu-first-command'))
FIELD_FIFO = HERE.parent / '2026-12-23-gpu-fifo-enable-1-field.json'
FIRMWARE = HERE.parents[1] / '.deps/gk20a-format-8e2ed51f/stock/NETB_img.bin'

# ---------------------------------------------------------------------------
# Registers

CLAMP, ENB_X, RST_X, RST_SET, RST_CLR, PLLP_OUTC = 0x7000e6d4, 0x60006280, 0x6000628c, 0x60006290, 0x60006294, 0x6000667c
MC_CTRL, MC_STAT, BOOT0, OSC_CTRL = 0x70019970, 0x70019974, 0x57000000, 0x60006050
MC_ERROR = (0x70019000, 0x70019008, 0x7001900c)        # MC_INT_STATUS, MC_ERR_STATUS, MC_ERR_ADR (mcerr.h of ../gpu-memory-path)
MC_GPU_CLIENTS = (0x58, 0x59)                          # csr_gpusrd, csw_gpuswr (mcerr-t12.c there)
GET = (CLAMP, ENB_X, RST_X, PLLP_OUTC, MC_CTRL, MC_STAT)
GPU, MC_GPU = 1 << 24, 1 << 2
PLLP_FOUND, PLLP_HALF = 0x00030000, 0x02030000

# GK20A words: the name used here, BAR0 offset, name and index in the stock headers (build.py compares the offsets).
FAULT_UNITS = {0x00: 'graphics', 0x04: 'BAR1', 0x07: 'HOST0', 0x06: 'SCHED'}      # in the order the probe looks at them
FAULT_PARTS = ('inst', 'lo', 'hi', 'info')
same = lambda text, index=None: [(n, off, prefix + n, index) for prefix, n, off in (
    (p, n, int(off, 16)) for p, n, off in (x.split(':') for x in text.split()))]
PORT_REGS = dict(imemc=0x180, imemd=0x184, imemt=0x188, dmemc=0x1c0, dmemd=0x1c4)      # control, data and tag of the ports to both memories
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
    # the graphics unit as in ../gpu-first-command, MMU faults
    *same(':gr_gpfifo_ctl:400500 :gr_status:400700 :gr_engine_status:40060c :gr_intr:400100 :gr_exception:400108 :gr_intr_en:40013c '
          ':gr_exception_en:400138 :gr_exception1:400118 :gr_exception1_en:400130 :gr_exception2:40011c :gr_exception2_en:400134 '
          'fifo_intr_:mmu_fault_id:259c'),
    ('engine_status_0', 0x002640, 'fifo_engine_status', 0),
    *((f'fault_{unit:02x}_{part}', 0x2800 + 16 * unit + 4 * k, 'fifo_intr_mmu_fault_' + part, unit)
      for unit in FAULT_UNITS for k, part in enumerate(FAULT_PARTS)),
    # this step: the clocks of the unit, the reset of its processors, what they are and what they do
    *same(':gr_fe_pwr_mode:404170 :gr_scc_init:40802c gr_:fecs_ctxsw_reset_ctl:409614 gr_:fecs_dmactl:40910c gr_:gpccs_dmactl:41a10c '
          'gr_:fecs_cfg:409620 gr_:gpc0_cfg:502620 gr_:fecs_falcon_hwcfg:409108 gr_:fecs_cpuctl:409100 gr_:gpccs_cpuctl:41a100 '
          'gr_:fecs_method_data:409500 gr_:fecs_method_push:409504 gr_:fecs_intr:400144 gr_:fecs_current_ctx:409b00 gr_:fecs_new_ctx:409b04 '
          'gr_:fecs_os:409080 gr_:fecs_idlestate:40904c gr_:fecs_mailbox0:409040 gr_:fecs_mailbox1:409044 gr_:fecs_irqstat:409008 '
          'gr_:fecs_irqmode:40900c gr_:fecs_irqmask:409018 gr_:fecs_irqdest:40901c gr_:fecs_debug1:409090 gr_:fecs_debuginfo:409094 '
          'gr_:fecs_engctl:4090a4 gr_:fecs_curctx:409050 gr_:fecs_nxtctx:409054 gr_:fecs_icd_cmd:409200 gr_:fecs_icd_rdata:40920c'),
    ('box_clear', 0x409840, 'gr_fecs_ctxsw_mailbox_clear', 0), *((f'fecs_box_{i}', 0x409800 + 4 * i, 'gr_fecs_ctxsw_mailbox', i) for i in range(8)),
    *((f'{who}_{port}', base + at, f'gr_{who}_{port}', 0) for who, base in (('fecs', 0x409000), ('gpccs', 0x41a000)) for port, at in PORT_REGS.items())]
# Not in the stock header: why FECS complains (nouveau's engine_gr_gf100.c), and the GPCCS of GPC 0 alone, 0x502000 in place of 0x41a000 there.
OWN_REGS = {'fecs_error': 0x409c18, 'gpc0_cpuctl': 0x502100, 'gpc0_hwcfg': 0x502108, **{f'gpc0_box_{i}': 0x502800 + 4 * i for i in range(8)},
            **{f'gpc0_{port}': 0x502000 + at for port, at in PORT_REGS.items()}}
OFF = {**{name: off for name, off, _, _ in REGS}, **OWN_REGS}
W1C = [OFF[n] for n in ('fifo_intr_0', 'pbdma_intr_0', 'pbdma_intr_1', 'fifo_intr_runlist')]
MEMORY_PATH = 0x2010000c               # pfb, l2, xbar and hub in mc_enable: stock_sequence.py of ../gpu-first-command derives this word
GRAPHICS = 0x18001000                  # graphics, blg and perfmon in mc_enable: build.py compares it with the stock header

EN_FOUND, EN_OFF, EN_FIFO, EN_OPEN, EN_ALL = 0xc0010020, 0xc0010000, 0xc0210120, 0xe031012c, 0xf831112c
CLK_FOUND, CLK_FAST, CLK_HALF = 0x8110003c, 0x81100000, 0x81100200
COEFF_FOUND, COEFF_SET, LOCK, CNT_RESET, CNT_START = 0x00014201, 0x00015401, 0x00020000, 0x01000000, 0x00110064
OSC_FOUND, REF_MHZ, REF_CYCLES, LOCK_LOADS, VCO_LOADS = 0x80000011, 12, 100, 151, 25000
PL_TO_DIV = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 12, 16, 20, 24, 32]      # clk_gk20a.c
PAUSE, HOLD_ROUNDS = 20, 50             # us between two loads of a stock wait; rounds of 100 tries before the clamp
NEW_LOADS, BOX_LOOKS = 12500, 100000    # README.md: 250 ms for each wait, 2 s from the start to the last answer
LOOKING = 2000000                       # us: how long registers are loaded for the record
SILENCE = 5000000                       # us: README.md says to switch off when a line stands still for longer
MMU_FAULT, REQUEST, HALTED, CLEARING = 1 << 28, 1 << 4, 1 << 4, 6      # in fifo_intr_0; gr_fe_pwr_mode; cpuctl; both dmactl
LIST_ROOM = range(0x400000, 0x420000)   # where the stores of the list may go

# The block of RAM, by README.md.
BLOCK, BLOCK_SIZE, PATTERN = 0xf4000000, 0x100000, 0xae53c5a4
PLACE = {name: BLOCK + at for name, at in dict(inst=0x10000, pd=0x20000, userd=0x30000, pt=0x40000).items()}
TABLE_SIZE = dict(inst=0x1000, pd=0x1000, userd=0x10000, pt=0x40000)
UNCACHED = 0x12                         # DCACHE_OFF of arch/arm/include/asm/system.h without LPAE
CACHES = [('cache', 'flush', BLOCK, BLOCK + BLOCK_SIZE), ('cache', 'set', BLOCK, BLOCK_SIZE, UNCACHED),
          ('cache', 'flush', BLOCK, BLOCK + BLOCK_SIZE)]


def stock_word(a):
    """A value of the stock-sequence.json of a step before with this plan's addresses in it."""
    return int(a['set'], 16) | (PLACE[a['piece']] >> a['shift_down'] << a['shift_up'] if 'piece' in a else 0) + int(a.get('add', '0'), 16)


# The stock stores, (label, offset, bits kept, bits set), and the longest stock waits, in loads.
STOCK_FIFO, STOCK_MEMORY, STOCK_COMMAND, STOCK = (json.loads((d / 'stock-sequence.json').read_text()) for d in (FIFO_STEP, MEMORY_STEP, COMMAND_STEP, HERE))
FIFO, MEMORY = ([(a['label'], int(a['offset'], 16), int(a.get('keep', '0'), 16), stock_word(a)) for a in s['accesses'] if a['kind'] == 'store']
                for s in (STOCK_FIFO, STOCK_MEMORY))
FIFO_ON, FIFO_OFF = FIFO[:17], FIFO[17:]
OPEN, CLOSE = MEMORY[:9], MEMORY[10:]                                     # between them N1, which that step left out
LABELS = ['T1', *(f'F{i}' for i in range(1, 17)), 'S1', 'S2', 'S3']
LIMIT = {name: w['loads'] for name, w in STOCK_MEMORY['longest_waits'].items()}
# This step: P1..P3 and Q1..Q9 have no label there, all others have one. The list and the four parts are only described.
part_of = lambda name: [(a.get('label'), int(a['offset'], 16), 0, int(a['value'], 16)) for a in STOCK['accesses'] if a['part'] == name and a['kind'] == 'store']
GIVEN = part_of('load')
NEW = {'N1': list(MEMORY[9][1:]), **{f'{letter}{k}': row[1:] for letter, rows in (('P', part_of('prepare')), ('Q', part_of('leave'))) for k, row in enumerate(rows, 1)},
       **{label: row for label, *row in GIVEN}}
STOCK_WINDOW = {a['label']: (int(a['address'], 16), int(a['value'], 16)) for a in STOCK_COMMAND['accesses'] if a['kind'].startswith('bar1')}
# The tables: those of ../gpu-first-command, but for its channel and the pages only that needs.
content = {(c['table'], int(c['offset'], 16)): stock_word(c) for c in STOCK_COMMAND['contents']
           if c['table'] in ('inst', 'pd') or c['table'] == 'pt' and c.get('piece', 'userd') == 'userd'}
for at in [at for table, at in content if table == 'pt' and at % 8 and (table, at - 4) not in content]:
    del content['pt', at]

# ---------------------------------------------------------------------------
# The firmware: only where it stands is written down. Its words are never printed.

PART = {p['label']: p for p in STOCK['parts']}


def cut_out():
    """{label: words} of the list and the four parts, from the stock file, after all hashes were found right."""
    raw = FIRMWARE.read_bytes()
    assert (len(raw), hashlib.sha256(raw).hexdigest()) == (STOCK['firmware']['bytes'], STOCK['firmware']['sha256']), 'another firmware file'
    out = {}
    for label, p in PART.items():
        part = raw[p['offset']:p['offset'] + p['bytes']]
        assert hashlib.sha256(part).hexdigest() == p['sha256'], f'{label}: another part'
        out[label] = array('I', part + bytes(-len(part) % 4))
    return out


IMAGE = cut_out()
NETB = b''.join(words.tobytes() for words in IMAGE.values())              # in the order of the file: what build.py puts into the image
PACKED_SUM = zlib.crc32(NETB)
LIST = list(zip(IMAGE['A8'][::2], IMAGE['A8'][1::2]))
PARTS = ('D1', 'D2', 'D3', 'D4')
# How many blocks of 64 words of a program are stored: (GPCCS, FECS). The last one of the larger number is only zeros.
ROOMS = [(g, f) for g in (PART['D3']['blocks'], PART['D3']['blocks_if_there_is_room']) for f in (PART['D4']['blocks'], PART['D4']['blocks_if_there_is_room'])]


@functools.lru_cache(maxsize=None)
def stored_words(label, rooms):
    """Every word that goes through the port of a part, with the zeros behind a program."""
    words = IMAGE[label].tolist()
    return tuple(words + [0] * (64 * rooms[('D3', 'D4').index(label)] - len(words)) if 'tag' in PART[label] else words)


# The numbers of the ports in gpu-graphics.c: 0..3 are D1..D4 and can be read back as well; 4 and 5 are D1 and D3 by the address of GPC 0.
BACK = {row['label']: row for row in STOCK['read_back']}
PORT_PART = dict(zip(range(6), (*PARTS, 'D1', 'D3')))
PORT_CONTROL = {n: int((BACK if n > 3 else PART)[label]['control'], 16) for n, label in PORT_PART.items()}
PORT_BY_CONTROL = {off: n for n, off in PORT_CONTROL.items()}
PORT_DATA = {n: int((BACK if n > 3 else PART)[label]['port'], 16) for n, label in PORT_PART.items()}
READ_ORDER, AGAIN = (4, 1, 5, 3), {4: 0, 5: 2}                            # and what is read once more if it was not right
FORWARD = {'store': int(PART['D1']['value'], 16), 'load': int(BACK['D1']['value'], 16)}

# ---------------------------------------------------------------------------
# The window, the block, the order of the stores

WINDOW = 0x01000000                     # it lies 16 MB above the registers: 0x58000000. Its one word is treated as one more offset.
WINDOW_VA = [STOCK_WINDOW['B1'][0]]
OFF['window_0'] = WINDOW + WINDOW_VA[0]
NAME = {off: name for name, off in OFF.items()}
for k, (off, _) in enumerate(LIST):
    NAME.setdefault(off, f'list_{k}')                                     # these have no name here, and none of them is ever printed
in_block = lambda piece, at=0: PLACE[piece] - BLOCK + at
TEST_AT = in_block('userd')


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


def differing(ram, start=0):
    """The offsets, from start on, of the words of a block that are not as filled in, one after the other."""
    for page in range(start & ~0xfff, BLOCK_SIZE, 0x1000):
        now, want = ctypes.string_at(ctypes.addressof(ram) + page, 0x1000), FILLED[page:page + 0x1000]
        if now != want:
            yield from (page + k for k in range(max(start - page, 0), 0x1000, 4) if now[k:k + 4] != want[k:k + 4])


const = lambda *pairs: [(OFF[name], 0, value) for name, value in pairs]
bare = lambda rows: [x[1:] for x in rows]
new = lambda *labels: [tuple(NEW[label]) for label in labels]
numbered = lambda letter, last: [f'{letter}{k}' for k in range(1, last + 1)]
RING = const(('gpc2clk_out', CLK_FAST), ('mc_enable', EN_OFF), ('mc_enable', EN_FOUND), ('ringmaster_command', 4), ('sys_decode_config', 2))
PLL_ON = const(('gpc2clk_out', CLK_FAST), ('gpc2clk_out', CLK_HALF), ('sel_vco', 0), ('gpcpll_cfg', 0), ('gpcpll_coeff', COEFF_SET),
               ('gpcpll_cfg', 1))
SWITCH = const(('sel_vco', 1), ('gpc2clk_out', CLK_FAST))
COUNT = const(('clk_cntr_cfg', CNT_RESET), ('clk_cntr_cfg', CNT_START))
PLL_OFF = const(('sel_vco', 0), ('gpcpll_cfg', 0))
# The stores of the window test in their order, each with the number of steps that must have gone well before it.
FLUSH = OPEN[4][1:]
WINDOW_STORES = [(2, const(('window_0', STOCK_WINDOW['B3'][1]))[0]), (3, FLUSH), (4, const(('window_0', STOCK_WINDOW['B5'][1]))[0])]
STEP_NAMES = ['B1', 'B2', 'B3 B4', 'flush after B4', 'B5', 'the flags after that']
STEPS = 5                               # how many steps count; the flags after them are looked at once
ON, QUIET = new('N1', 'P1', 'P2', 'P3'), new(*numbered('Q', 9))
READY, WATCHDOG, QUESTIONS = numbered('V', 5), numbered('W', 3), numbered('X', 9)
DEBUG = const(*(('fecs_icd_cmd', int(row['after'], 16)) for row in STOCK['timeout_dump'] if 'after' in row))


def main_line(rooms, read):
    """(label, offset, keep, set) of every store of a run that comes through, up to the last question. rooms: ROOMS; read: which ports
    are opened to read the parts back."""
    line = [(f'ring{k}', *s) for k, s in enumerate(RING, 1)] + [(f'pll{k}', *s) for k, s in enumerate(PLL_ON + SWITCH, 1)]
    line += [(f'count{k}', *s) for k, s in enumerate(COUNT, 1)] + FIFO_ON + OPEN
    line += [(label, *s) for label, (_, s) in zip(('B3', 'B4', 'B5'), WINDOW_STORES)]
    line += [(label, *NEW[label]) for label in ('N1', *numbered('P', 3), *numbered('A', 7))]
    line += [(f'A8.{k}', off, 0, value) for k, (off, value) in enumerate(LIST)]
    for n, label in enumerate(PARTS):
        line.append((f'{label} open', PORT_CONTROL[n], 0, FORWARD['store']))
        tag = int(PART[label].get('tag', '0'), 16)
        for k, word in enumerate(stored_words(label, rooms)):
            if tag and k % 64 == 0:
                line.append((f'{label} block {k // 64}', tag, 0, k // 64))
            line.append((f'{label}.{k}', PORT_DATA[n], 0, word))
    line += [(f'read {n}', PORT_CONTROL[n], 0, FORWARD['load']) for n in read]
    return line + [(label, *NEW[label]) for label in (*READY, *WATCHDOG, *QUESTIONS)]


READS = [(*READ_ORDER, *(AGAIN[n] for n in more)) for more in ((), (4,), (5,), (4, 5))]
MAIN = {(rooms, read): main_line(rooms, read) for rooms in ROOMS for read in READS}
LINES = {which: bare(line) for which, line in MAIN.items()}
AFTER = {which: {label: k for k, (label, *_) in enumerate(line, 1)} for which, line in MAIN.items()}       # how many stores up to this one


def ending(debug, quiet, closing, fifo=True):
    """What may follow from any place on: so many stores to the debug port; Q1..Q9; L1; S1..S3; and always the PLL off."""
    return DEBUG[:debug] + QUIET * quiet + bare(CLOSE) * closing + bare(FIFO_OFF) * fifo + PLL_OFF


ENDINGS = [ending(debug, quiet, 1) for debug in range(len(DEBUG) + 1) for quiet in (0, 1)] + [ending(0, 0, 0), ending(0, 0, 0, False)]


def whole(key):
    """Every store to the GK20A and its window of a run with this key (key_of()), as (offset, keep, set). None if there is no such run."""
    phase, fifo, opened, steps, made, rooms, stored, read, said, debug, quiet = key
    which = rooms if rooms in ROOMS else ROOMS[0], read if read in READS else READS[0]
    after, line = AFTER[which], LINES[which]
    if phase <= 5:
        good = key == (phase, *(0,) * 4, None, 0, (), 0, 0, 0)
        count, end = [0, 0, after['ring5'], after['pll6'], after['pll7'], after['count2']][phase], ending(0, 0, 0, False) if phase > 2 else []
    elif phase <= 10:
        good = key[4:] == (0, None, 0, (), 0, 0, 0) and steps == 0 and (fifo, opened) in {
            6: [(3, 0)], 7: [(n, 0) for n in range(3, 18)], 8: [(17, 2)], 9: [(17, 5), (17, 6)], 10: [(17, 7), (17, 9)]}[phase]
        count, end = after['T1'] - 1 + fifo + opened, ending(0, 0, phase > 8, phase > 6)
    else:
        begun = after['P3']                                              # A1 is the next one
        good = (fifo, opened) == (17, 9) and (steps == STEPS if phase > 12 else 1 <= steps <= STEPS if phase == 12 else steps == 0) and \
            (phase > 12 or key[4:] == (0, None, 0, (), 0, 0, 0)) and (phase != 13 or key[4:-1] == (0, None, 0, (), 0, 0)) and \
            (phase != 14 or made in (3, 5, 6, *range(7, 178)) and key[5:-1] == (None, 0, (), 0, 0)) and (phase < 15 or made == 177 and rooms in ROOMS)
        count = after['M9'] + sum(steps >= least for least, _ in WINDOW_STORES) if phase < 13 else begun + made
        if good and phase >= 15:
            total = [len(stored_words(label, rooms)) for label in PARTS]
            ends = [sum(total[:k + 1]) for k in range(4)]
            n = next((k for k in range(4) if stored <= ends[k]), None)
            good = n is not None and stored > 0 and (stored == ends[n] or (stored - sum(total[:n])) % 16 == 0)
            if good:
                count = after[f'{PARTS[n]}.{stored - sum(total[:n]) - 1}']
                good = not read and not said or stored == ends[3] and any(read == r[:len(read)] for r in READS)
            if good and read:
                count = after['D4.%d' % (total[3] - 1)] + len(read)
                good = said in {15: (0, 1), 16: (5,), 17: (11, 14, 17), 18: (17,)}[phase] and (not said or read in READS)
                count += said
            else:
                good = good and not said and phase == 15
        good = good and (debug == 0 or phase in (16, 17) and debug <= len(DEBUG)) and quiet <= (phase >= 13)
        end = ending(debug, quiet, 1)
    if not good or fifo > 17:
        return None
    if phase >= 15 and read and read not in READS:                       # the reading stopped at a flag: the ports opened up to there
        line = next(LINES[rooms, r] for r in READS if r[:len(read)] == read)
    return line[:count] + end


# The load table of gpu-graphics.c, by the readings of README.md.
TRIO = ['bus_intr_0', 'save_0', 'save_1']
CLOCK_WORDS = ['gpc2clk_out', 'sel_vco', 'gpcpll_cfg', 'gpcpll_coeff', *TRIO]
GATE_WORDS = ['mc_enable', *CLOCK_WORDS, 'mc_enable_pb', 'timer_pri_timeout', 'mc_intr_en_0', 'mc_intr_en_1', 'mc_intr_0']
LOOK_WORDS = ['mc_enable', *TRIO, 'eng_runlist_0', 'pbdma_map_0']
FLAGS = ['mc_intr_0', *TRIO, 'fifo_intr_0']
UNIT_WORDS = ['fb_mmu_ctrl', 'fb_mmu_debug_ctrl', 'fb_mmu_vpr_info', 'tstg_cfg1', 'ltss_intr', 'bus_bar1_block']
ON_WORDS = ['gr_status', 'gr_engine_status', 'gr_intr', 'gr_exception']
QUIET_WORDS = ['gr_status', 'mc_enable', 'engine_status_0', 'gr_engine_status']
CLEAR_WORDS = ['fecs_dmactl', 'gpccs_dmactl']
SIZE_WORDS = ['fecs_cfg', 'gpc0_cfg', 'fecs_falcon_hwcfg', 'gpc0_hwcfg']
FIRST_WORDS = ['fecs_cpuctl', 'gpc0_cpuctl', 'fecs_error', 'gr_intr', 'gr_intr_en', 'fecs_intr', 'gr_exception', 'fecs_current_ctx', 'fecs_new_ctx',
               *(f'{who}_box_{i}' for who in ('fecs', 'gpc0') for i in range(8))]
SECOND_WORDS = FIRST_WORDS[:4]
MORE_WORDS = [NAME[int(row['register'], 16)] for row in STOCK['timeout_dump'] if 'after' not in row]
DEBUG_NAMES = [f'DEBUG{k}_{value:04x}' for k, (_, _, value) in enumerate(DEBUG, 1)]
TABLE = [OFF[n] for n in ('mc_enable', *CLOCK_WORDS, 'start_results', 'ringmaster_command', 'sys_decode_config', 'clk_cntr_cfg',
                          'clk_cntr_cnt', 'mc_enable_pb', 'timer_pri_timeout', 'mc_intr_en_0', 'mc_intr_en_1', *FLAGS, 'eng_runlist_0',
                          'pbdma_map_0')] + [off for _, off, _, _ in FIFO_ON[3:]] + \
    [OFF[n] for n in (*UNIT_WORDS, 'flush_fb_flush', 'flush_l2_system_invalidate', 'ltc0_g_elpg', 'fifo_bar1_base', 'gr_gpfifo_ctl', *ON_WORDS,
                      *QUIET_WORDS, 'mmu_fault_id', *(f'fault_{unit:02x}_{part}' for unit in FAULT_UNITS for part in FAULT_PARTS),
                      'gr_fe_pwr_mode', 'fecs_ctxsw_reset_ctl', *CLEAR_WORDS, *SIZE_WORDS, 'fecs_box_0', *FIRST_WORDS, *MORE_WORDS, 'fecs_icd_rdata')]
WINDOWS = [OFF['window_0']]
STORED = {BOOT0 + off for seq in (*LINES.values(), *ENDINGS) for off, _, _ in seq}
LOADED = {BOOT0 + off for off in (*TABLE, *WINDOWS, *PORT_DATA.values())}
PAGES = sorted({a & ~0xfff for a in (*GET, *MC_ERROR, RST_SET, RST_CLR, BOOT0, *STORED, *LOADED)})

STACK, SENTINEL, DEVICE = 0x90000000, 0xa0000000, 0x9f001000
BUS, CHIP, OFFSET_LEN = 0, 0x58, 1
NOT_READ, UNSTABLE = 0xeeee0000, 0xeeee0001
ENODEV, EREMOTEIO = 19, 121
STUBS = ('puts', 'printf', 'video_sync_all', 'udelay', 'timer_get_us', 'i2c_get_chip_for_busnum', 'dm_i2c_reg_read',
         'dm_i2c_reg_write', 'flush_dcache_range', 'mmu_set_region_dcache_behaviour')
PROBE = 'mocha_gpu_graphics_probe'
PROBE_FUNCTIONS = (PROBE, 'mgp_gpu', 'mgp_memory', 'mgp_window', 'mgp_unit', 'mgp_prepare', 'mgp_install', 'mgp_load', 'mgp_back', 'mgp_start',
                   'mgp_answer', 'mgp_look', 'mgp_record', 'mgp_idle', 'mgp_quiet', 'mgp_flagged', 'mgp_flush', 'mgp_poll', 'mgp_stores',
                   'mgp_vco', 'mgp_flags', 'mgp_trio', 'mgp_read', 'mgp_error', 'mgp_rail', 'mgp_stat_held', 'mgp_say', 'mgp_ram', 'mgp_print')
FIRMWARE_SYMBOL = 'mgp_firmware'         # the words of the firmware in gpu-graphics.o
RAM_LOOPS = ('mocha_ram_fill', 'mocha_ram_differs')            # these go through the whole block
RAM_FUNCTIONS = (*RAM_LOOPS, 'mocha_ram_look', 'mocha_ram_put')
PORT_FUNCTIONS = ('mocha_firmware_sum', 'mocha_list_put', 'mocha_port_block', 'mocha_port_put', 'mocha_port_check')
SOC_FUNCTIONS = ('mocha_gpu_get', 'mocha_gpu_put', 'mocha_gpu_boot0', 'mocha_gpu_word', 'mocha_gpu_poke', 'mocha_window_get',
                 'mocha_window_put', *PORT_FUNCTIONS, *RAM_FUNCTIONS)
# What may ever be written outside the GK20A.
SOC_WRITES = {(RST_SET, GPU), (RST_CLR, GPU), (CLAMP, 0), (CLAMP, 1), (PLLP_OUTC, PLLP_FOUND), (PLLP_OUTC, PLLP_HALF)}
PMIC_WRITES = {(0x28, 0x00), (0x28, 0x01)}

# ---------------------------------------------------------------------------
# The printed values

POWER = ['GPU_RG', 'ENB_X', 'RST_X', 'PLLP_OUTC', 'CTRL1', 'STAT1']
MC_NAMES = ['int_status', 'err_status', 'err_adr']
FAULT_NAMES = ['FAULT_id', *('FAULT_' + part for part in FAULT_PARTS)]
waited = lambda *slots: [s + what for s in slots for what in ('_LOADS', '_last')]          # loads that did not end a wait, last word
idle = lambda prefix: [prefix + '_ROUNDS', prefix + '_engine_status_0', prefix + '_gr_engine_status']
back = lambda n: [f'BACK{n}_{what}' for what in ('WRONG', 'FIRST', 'KIND', 'LAST')]          # words that are not right, the first of them, what the first and the last are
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
SAID = [f'SAID{k}{what}' for k in range(4) for what in ('', '_us')]                       # "ready" and the three answers, and when they came
B_NAMES = [*KEPT_NAMES,
           'B1', 'B2', 'B4', 'B4_cpu_at_once', *waited('B_FLUSH'), 'B4_cpu', 'B5', 'SEEN_fifo_intr_0', *('READY_' + n for n in FLAGS),
           'N1_fifo_bar1_base', 'P1_mc_enable', 'P2_mc_enable', 'P3_gr_gpfifo_ctl', *('ON_' + n for n in (*ON_WORDS, *FLAGS)),
           *waited('A3'), 'A4_reset_ctl', 'A5_reset_ctl', *waited('A6'), 'A8_STORES', 'CLEAR_ROUNDS', *('CLEAR_' + n for n in CLEAR_WORDS),
           *idle('CALM'), *('SIZE_' + n for n in SIZE_WORDS), *('BEFORE_' + n for n in FLAGS),
           'D_STORED', 'D_CHECKED', *(name for n in range(6) for name in back(n)), 'V1_box', *('START_' + n for n in FLAGS),
           *('TRIO_' + n for n in TRIO), 'BOX_LOOKS', *SAID, *('FIRST_' + n for n in FIRST_WORDS), *('SECOND_' + n for n in SECOND_WORDS),
           *('MORE_' + n for n in MORE_WORDS), *DEBUG_NAMES, *idle('QUIET'), 'Q_STORES']
C_NAMES = ['T1_timer_pri_timeout', 'F1_mc_enable', 'F2_mc_enable', 'F_SUM', *('FLAG1_' + n for n in FLAGS), *('FLAG2_' + n for n in FLAGS),
           *FAULT_NAMES, *waited('L1'), 'S2_fifo_intr_en_0', 'S3_fifo_intr_en_1', *('MC2_' + n for n in MC_NAMES),
           'OFF_LOADS', 'OFF_sel_vco', 'OFF_gpcpll_cfg', 'HELD_STAT1', 'HELD_ROUNDS', 'FIRMWARE_SUM',
           'RAM_BEFORE', 'RAM_AFTER', 'RAM_FIRST', 'RAM_WORD', 'RAIL_US', 'PLL_US', 'STORES', 'STEPS', 'PHASE']
NAMES = HEAD_NAMES + A_NAMES + WAY_NAMES + B_NAMES + C_NAMES
AT = {n: i for i, n in enumerate(NAMES)}
assert [len(x) for x in (HEAD_NAMES, A_NAMES, WAY_NAMES, B_NAMES, C_NAMES)] == [30, 53, 28, 166, 41] and len(AT) == 318 and len(TABLE) == 131
assert [x[0] for x in FIFO] == LABELS and [x[0] for x in MEMORY] == [*(f'M{i}' for i in range(1, 10)), 'N1', 'L1'] and len(STEP_NAMES) == STEPS + 1
assert [label for label, *_ in GIVEN] == [*numbered('A', 7), *READY, *WATCHDOG, *QUESTIONS] and len(ON) == 4 and len(QUIET) == 9 and len(DEBUG) == 13
assert list(IMAGE) == ['A8', *PARTS] and len(LIST) == PART['A8']['stores'] == 170 and len(NETB) == 28388 and all(off in LIST_ROOM and off % 4 == 0 for off, _ in LIST)
assert ROOMS == [(32, 60), (32, 61), (33, 60), (33, 61)] and set(FORWARD.values()) == {1 << 24, 1 << 25} and len(TABLE_WORDS) == 3 + 32
for row in STOCK['stores']:             # how many stores the stock code makes from A1 to X9, for several sizes of the memories
    fits = AFTER[(ROOMS[0][0] + (row['gpccs_blocks'] > ROOMS[0][0]), ROOMS[0][1] + (row['fecs_blocks'] > ROOMS[0][1])), READS[0]]
    assert fits['X9'] - fits['P3'] - len(READS[0]) == row['stores'], row
middle = lambda phase: B_NAMES if phase >= 11 else WAY_NAMES + KEPT_NAMES if phase >= 8 else A_NAMES if phase else []
shown = lambda phase: HEAD_NAMES + middle(phase) + C_NAMES             # what is printed, in this order
SCREEN, HEADER_LINES = (64, 96), 11    # rows and columns of the panel console; rows the firmware prints first (2026-12-23 photo)
TITLE = 'Mocha R7 | GK20A graphics firmware probe | WRITES power state, GPU and 1 MB of RAM'
BEGIN = 'begin schema=gpu-graphics-firmware/1'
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
# GPU and the memory, and all of the graphics unit and its processors, are invented.
WORDS = dict(mc_enable=EN_FOUND, gpc2clk_out=CLK_FOUND, sel_vco=0, gpcpll_cfg=0, gpcpll_coeff=COEFF_FOUND, ringmaster_command=0,
             sys_decode_config=0, clk_cntr_cfg=0, mc_enable_pb=1, timer_pri_timeout=0x80000100, mc_intr_en_0=0, mc_intr_en_1=0,
             fifo_intr_0=0, fifo_intr_runlist=0, pbdma_intr_0=0, pbdma_intr_1=0, eng_runlist_0=0, pbdma_map_0=1, fifo_intr_en_0=0,
             fifo_intr_en_1=0, pbdma_intr_stall=0xefffffff, pbdma_intr_en_0=0, pbdma_intr_en_1=0, fifo_fb_timeout=0x800003ff,
             pbdma_timeout=0x000003ff, fifo_pb_timeout=0x80007fff, fifo_eng_timeout=0x803fffff, fifo_bar1_base=0,
             fb_mmu_ctrl=0x01000801, fb_mmu_debug_ctrl=0x00000040, fb_mmu_vpr_info=0x00000003, tstg_cfg1=0x00120004,
             ltss_intr=0x00000200, bus_bar1_block=0, fb_mmu_invalidate_pdb=0, fb_mmu_invalidate=0,
             gr_gpfifo_ctl=0x00000100, gr_status=0x00000006, gr_engine_status=0x00000100, gr_intr=0x00000080, gr_exception=0x00000400,
             engine_status_0=0x00000300, mmu_fault_id=0, **{f'fault_{unit:02x}_{part}': unit << 8 | k for unit in FAULT_UNITS for k, part in enumerate(FAULT_PARTS)},
             gr_fe_pwr_mode=0x00000002, gr_scc_init=0, fecs_ctxsw_reset_ctl=0x00000770, fecs_dmactl=1, gpccs_dmactl=1, fecs_cfg=0x00302040, gpc0_cfg=0x00201020,
             fecs_falcon_hwcfg=0x00002040, gpc0_hwcfg=0x00001020, fecs_error=0x00000100, fecs_intr=0, fecs_current_ctx=0x31, fecs_new_ctx=0x32,
             fecs_os=0x33, fecs_idlestate=0x34, fecs_mailbox0=0x35, fecs_mailbox1=0x36, fecs_irqstat=0x37, fecs_irqmode=0x38, fecs_irqmask=0x39,
             fecs_irqdest=0x3a, fecs_debug1=0x3b, fecs_debuginfo=0x3c, fecs_engctl=0x3d, fecs_curctx=0x3e, fecs_nxtctx=0x3f,
             **{f'{who}_box_{i}': 0x50 + 0x10 * k + i for k, who in enumerate(('fecs', 'gpc0')) for i in range(8)})
MC_WORDS = ((0x00000200, 0x02000051, 0x81234560),) * 2                  # the error record before and after; invented
PDE, PTE, LIMIT_VIOL, UNBOUND, RO_VIOL, BAD_APERTURE, BAD_KIND = 0, 2, 3, 4, 6, 10, 12        # fault_type_descs in fifo_gk20a.c
HOST_CPU = 7                            # hub_client_descs there: who asked, the window
FOUND_THERE = 0x5c5c5c5c                # what the memories of the processors hold at first. Clearing should leave zeros; the probe must not count on that.
# What FECS says: "ready", and how many bytes each of the three states needs. The numbers are invented.
SAYS = dict(ready=1, answer1=0x0000b400, answer2=0x00000d00, answer3=0x00000a00)
ASKED = {NEW[label][2]: wait for label, wait in (('W3', None), ('X3', 'answer1'), ('X6', 'answer2'), ('X9', 'answer3'))}
# Bits that show for the first loads of a register: name of the wait, register, bit, how many loads if nothing else is said. The first load
# of gr_engine_status belongs to a reading before the wait. The two that end in 2 begin again when the firmware runs.
COUNTED = [('switch', 'engine_status_0', 15, 2), ('graphics', 'gr_engine_status', 0, 3), ('fecs data', 'fecs_dmactl', 1, 1), ('fecs program', 'fecs_dmactl', 2, 2),
           ('gpccs data', 'gpccs_dmactl', 1, 3), ('gpccs program', 'gpccs_dmactl', 2, 4)]
COUNTED_AGAIN = [('switch2', 'engine_status_0', 15, 4), ('graphics2', 'gr_engine_status', 0, 2)]
# While the probe waits it repeats a round of loads and a pause. WAIT, LOAD: the kinds of access in it. The registers of which
# Board.quiet() knows how long the same answer comes, and the waits that a load of them counts for.
WAIT, LOAD, STORE = range(3)
POLLED = {'engine_status_0': (), 'mc_enable': (), 'gr_status': (), 'gr_engine_status': (), 'sel_vco': (), 'fecs_dmactl': (), 'gpccs_dmactl': (),
          'gr_fe_pwr_mode': ('power',), 'fecs_box_0': tuple(SAYS)}
# The registers that Board.answer() gives a meaning of their own.
SPECIAL = {'bus_intr_0', 'save_0', 'save_1', 'mc_intr_0', *(NAME[off] for off in W1C), 'flush_fb_flush', 'flush_l2_system_invalidate', 'ltc0_g_elpg',
           'fb_mmu_ctrl', 'gpcpll_cfg', 'gpcpll_coeff', 'start_results', 'sel_vco', 'clk_cntr_cnt', 'gr_fe_pwr_mode', 'fecs_box_0', 'fecs_cpuctl', 'gpc0_cpuctl',
           'gpccs_cpuctl', 'fecs_icd_rdata'}
# The ports by offset: which processor, which memory, and what it is: c its control, d its data, t the number of the block. 0x502000 and
# 0x41a000 lead to the same processor.
PORT_AT = {OFF[f'{who}_{port}']: ('gpccs' if who == 'gpc0' else who, port[:4], port[4]) for who in ('fecs', 'gpccs', 'gpc0') for port in PORT_REGS}
LIST_AT = {off: k for k, (off, _) in enumerate(LIST)}
QUIET_ROUNDS, LONGEST = 120000, 500000   # more rounds than any wait has; more accesses than any scenario makes
ENTRIES = {}                            # every different entry of a log once: a long wait makes the same two a hundred thousand times


# The words of the firmware, and the numbers that the probe stores anyway: those say nothing about it.
IN_THE_FILE = {word for words in IMAGE.values() for word in words}
PUBLISHED = {int(a['value'], 16) for a in STOCK['accesses'] if 'value' in a} | {*FORWARD.values(), *(off for off, name in NAME.items() if not name.startswith('list_'))}


def hidden(entry):
    """An access as a message may show it: without the words of the firmware, wherever a changed probe stores them, and without the registers
    of its list."""
    kind, *rest = entry
    if kind == 'gw' and rest in ([off, value] for off, value in LIST) or kind in ('g', 'gw') and NAME.get(rest[0], '').startswith('list_'):
        return kind, 'a register of the list'
    port = PORT_AT[rest[0]][2] if kind == 'gw' and rest[0] in PORT_AT else ''
    if port == 'd' or port == 'c' and rest[1] not in FORWARD.values() or kind == 'gw' and rest[1] > 255 and rest[1] in IN_THE_FILE - PUBLISHED:
        return kind, NAME.get(rest[0], 'another register'), '(firmware)'
    return entry


HEXADECIMAL, DECIMAL = r'(?<![0-9a-fA-F])(?:0x)?([0-9a-fA-F]{5,8})(?![0-9a-fA-F])', r'(?<![0-9a-zA-Z])([0-9]{5,10})(?![0-9a-zA-Z])'


def numbers_in(text):
    """Every number of a text that could be a word of a program, read as hexadecimal and as decimal. Round ones stand in every program."""
    found = {int(x, 16) for x in re.findall(HEXADECIMAL, text)} | {int(x) for x in re.findall(DECIMAL, text)}
    return {n for n in found if 0xffff < n <= 0xffff0000 and len(set(n.to_bytes(4, 'little'))) > 2 and bin(n).count('1') > 4}


@functools.cache
def secret():
    """The words of the firmware that a text may not show: not those that are numbers of the probe itself, and in the file by chance."""
    return IN_THE_FILE - PUBLISHED - numbers_in(''.join((HERE / name).read_text() for name in ('gpu-graphics.c', 'observe.h')))


def tells(text):
    """How many numbers in a text are words of the firmware."""
    return len(numbers_in(text) & secret())


def masked(text, most=300):
    """The first characters of a text, with "(firmware)" in place of every number that tells() would count, also of one that the cut makes."""
    for _ in 'before the cut', 'after it':
        for pattern in (HEXADECIMAL, DECIMAL):
            text = re.sub(pattern, lambda found: '(firmware)' if tells(found[0]) else found[0], text)
        text = text[:most]
    return text


class Part:
    """The accesses that store a part of the firmware through its port, or that load it, if nothing goes wrong: for every 64th word of a
    program the number of its block, and after every 16 words and at the end a look at the three registers that say that an access went wrong.
    A Part with the words that its loads give is what given() returns."""
    known = {}

    @classmethod
    def of(cls, *which):
        if which not in cls.known:
            cls.known[which] = cls(*which)
        return cls.known[which]

    def __init__(self, n, what, rooms):
        label, port = PORT_PART[n], PORT_DATA[n]
        self.n, self.what, self.words = n, what, stored_words(label, rooms)
        self.tag = int(PART[label]['tag'], 16) if what == 'store' and 'tag' in PART[label] else 0
        rows = []
        for k, word in enumerate(self.words):
            rows += [(STORE, self.tag, k // 64)] if self.tag and k % 64 == 0 else []
            rows.append((STORE if what == 'store' else LOAD, port, word))
            rows += [(LOAD, OFF[name], 0) for name in TRIO] if k % 16 == 15 or k == len(self.words) - 1 else []
        self.rows, self.offsets = rows, {off for _, off, _ in rows}
        self.entries = [ENTRIES.setdefault(e, e) for e in (('gw', off, word) if kind == STORE else ('g', off) for kind, off, word in rows)]
        self.stores = [(off, word) for kind, off, word in rows if kind == STORE]
        self.allowed = [(off, 0, word) for off, word in self.stores]
        self.all_loads, self.places = Counter(off for kind, off, _ in rows if kind == LOAD), [i for i, row in enumerate(rows) if row[1] == port]
        self.usual = None

    def loads(self, n):
        return self.all_loads if n == len(self.rows) else Counter(off for kind, off, _ in self.rows[:n] if kind == LOAD)

    def words_in(self, n):
        return bisect.bisect_left(self.places, n)

    def stores_in(self, n):
        return len(self.stores) if n == len(self.rows) else sum(kind == STORE for kind, *_ in self.rows[:n])

    def given(self, flags, words):
        """flags: what the three registers read as; words: what comes from the port, None if it is stored to."""
        usual = not any(flags) and words in (None, self.words)
        if usual and self.usual:
            return self.usual
        out, answers = Given(self, flags, words), dict(zip((OFF[name] for name in TRIO), flags))
        rows = [(kind, 0, BOOT0 + off, answers.get(off, word)) for kind, off, word in self.rows]
        for i, word in zip(self.places, words or ()):
            rows[i] = *rows[i][:3], word
        out.script = (Access * len(rows))(*rows)
        if usual:
            self.usual = out
        return out


class Given:
    """See Part.given()."""
    def __init__(self, part, flags, words):
        self.part, self.flags, self.words, self.script = part, flags, words, None


class Falcon:
    """One of the two processors as its registers show it: two memories behind their ports, and whether it runs. My reading of
    hw_falcon_gk20a.h, falcon_gk20a.c and falcon_gk20a_fusa.c."""

    def __init__(self, program, data, there):
        self.memory = dict(imem=[there] * (64 * program), dmem=[there] * (64 * data))                     # in words; the sizes are in blocks
        self.control, self.place = dict(imem=None, dmem=None), dict(imem=0, dmem=0)
        self.tag, self.tags, self.state = None, {}, 'new'

    def open(self, kind, control):
        """The control word of a port: where it begins (15:2), and whether it goes on after each store (24) or load (25)."""
        self.control[kind], self.place[kind] = control, (control & 0xffff) >> 2


class Board:
    """SoC registers, PMIC bytes, the GK20A words involved, the block of RAM, the two processors. Knobs in sc make one thing misbehave:
    words      GK20A words before the first load
    at_gate, at_look, at_open, at_empty, at_bound    words that change on their own: after the count, after F2, after M2, with M9,
               when the translation cache is empty
    at_on, at_listed, at_started, at_ready, at_answered    the same after P2, after the last store of the list, when FECS is started,
               when it says "ready", with the last answer
    up_...     the same moments: flags that come up on top of what is there
    nth        {(name, n): word} given by the n-th load of a register
    bad        registers that answer an error word          ignore       registers that take no store
    mask       bits a register has after a store            extra        bits it shows on top after a store
    back       what a register answers after a store        sticky       flags that do not clear
    late       flags that come up 10 ms after the last store
    dead       (first, end): offsets where nothing answers; a load gives an error word, a store only the flags
    slow       us that each access takes to which nothing answers
    ram_bad    words of the block that do not hold          flip         bits of the block that change when the window is bound
    image      {n: bits} that are wrong in the firmware of this image
    busy       loads that do not end a wait, one number or by wait         never     {(wait, n)}: the n-th of its kind never ends
    bind_to    what the window is really bound to           moved        what the GPU adds to every address
    load_bad   {n: word} given by the n-th window load      flag_at      {n: flags} that come up with the n-th window load
    lost       window stores that do not arrive             wild         {n: {offset: word}}: what else the n-th window store does
    l2         'keeps' old words, or 'through': stores reach the RAM at once
    unwritten  {(n, offset)}: words the n-th flush leaves out
    off_ram    words of the block that change when the rail goes off
    mc_words   the memory controller's error record before and after
    raises     {(what, n)}: the n-th store to a data port, the n-th load from one or the n-th store of the list raises the error flags.
               what: 'store ' or 'load ' and the name of the port; or 'list'
    there      what the memories of the processors hold at first
    lost_from  {(processor, memory): n}: from word n on the stores through this port do not arrive
    wrong_at   {(processor, memory, n): bits} that are wrong in word n of a memory
    reads      {name of a data port: how}: zeros, ones, error, stuck, before, behind or other: what comes from it in place of the words
    says       {'ready' or 'answer1'..: word}: what FECS puts into the mailbox
    halts      {processor: moment}: it stops then, at 'started', 'ready' or 'answered'
    changes    {offset: word}: what the firmware does to the block of RAM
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
        self.lines, self.endings, self.left_at = list(LINES.values()), None, 0                       # which orders of stores are still open; where the end began
        self.ram = (ctypes.c_uint32 * (BLOCK_SIZE // 4))()
        ctypes.memset(self.ram, 0x99, BLOCK_SIZE)                        # whatever was there
        self.caches, self.fresh, self.compared = [], False, False        # fresh: filled in and not looked at yet
        self.summed = False                # whether the CPU has gone through the firmware in the image
        self.waits, self.left, self.running = Counter(), {}, set()       # started so far; loads to come; not over yet
        self.dirty, self.clean = {}, {}    # L2: words not yet in the RAM, words kept from it
        self.pages = None                  # page directory the translation cache was emptied for
        self.window_loads = self.window_stores = 0
        self.outside, self.stray = [], []  # GPU loads and stores outside the block
        self.falcons = {who: Falcon(self.gpu[OFF[cfg]] & 0xff, self.gpu[OFF[hwcfg]] >> 9 & 0x1ff, sc.get('there', FOUND_THERE))
                        for who, cfg, hwcfg in (('fecs', 'fecs_cfg', 'fecs_falcon_hwcfg'), ('gpccs', 'gpc0_cfg', 'gpc0_hwcfg'))}
        self.uses = Counter()              # stores and loads of each data port, stores of the list
        self.looks = Counter()             # at the mailbox, by how many waits for something in it have begun
        self.graphics_on, self.started = False, 0                        # whether P2 was made; how often FECS was started
        self.shown, self.flushed = '', True
        self.longest = self.synced_at = 0  # the longest time without anything new on the screen
        self.log, self.at, self.when = [], [], []         # accesses; how much text was out before each; at what time
        self.problems = []
        self.counted = {}                  # COUNTED: how many loads of a register show which bits
        self.count_on(COUNTED)

    def count_on(self, rows):
        """From now on these registers show their bits for so many loads."""
        busy, never = self.sc.get('busy', {}), self.sc.get('never', ())
        for wait, reg, bit, usual in rows:
            loads = float('inf') if (wait, 1) in never else busy if isinstance(busy, int) else busy.get(wait, usual)
            self.counted.setdefault(reg, []).append((self.loads[reg] + loads, 1 << bit))
    # -- what both the linked code and the reference do ---------------------
    def text(self, s):
        self.shown += s
        self.flushed = False

    def sync(self):
        self.flushed = True
        self.syncs += 1
        self.longest, self.synced_at = max(self.longest, self.us - self.synced_at), self.us

    def say(self, s):
        self.text(s)
        self.sync()

    def wait(self, us):
        self.note('d', us)
        self.us += us

    def note(self, *entry):
        if not self.flushed:
            self.problems.append(f'{hidden(entry)} before its line was flushed')
        self.log.append(ENTRIES.setdefault(entry, entry))
        self.at.append(len(self.shown))
        self.when.append(self.us)

    def clock(self):
        """timer_get_us(): what was waited, and a little for each time it was asked. It wraps during the run."""
        self.note('t')
        self.clocks += 1
        return (0xfffffa00 + self.us + 0x345 * self.clocks) & 0xffffffff

    # -- the block of RAM and the firmware, as the CPU uses them ----------------
    def cache(self, *what):
        self.note('cache', *what)
        self.caches.append(('cache', *what))
        if self.fresh or self.r28 & 3:
            self.problems.append(f'cache operation {what[0]} on a block in use')

    def ram_use(self, what, n=0):
        """A routine of gpu-graphics.c that works on the block is about to run. The accesses are its own; it does them after this."""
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

    def image(self):
        """The firmware as it lies in the image of this scenario."""
        words = array('I', NETB)
        for n, bits in self.sc.get('image', {}).items():
            words[n] ^= bits
        return words.tobytes()

    def sums(self):
        """The CPU goes through the firmware in the image and sums it up: after the block, with nothing switched on yet."""
        self.note('sum')
        self.summed = True
        if not self.compared or self.r28 & 3:
            self.problems.append('the firmware was summed up out of turn')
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
        if not self.clocks and (not self.summed or 'image' in self.sc):
            self.problems.append('register written before the firmware in the image was found to be the right one')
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

    def enabled(self):
        """mc_enable as it answers now."""
        return self.over.get(OFF['mc_enable'], self.gpu[OFF['mc_enable']])

    def reach(self, what, off):
        """What must hold before any access to this GK20A word."""
        if not (self.active() and not self.ctrl & MC_GPU and self.boot0_reads == 1):
            self.problems.append(f'GK20A {what} of {NAME[off]} while not powered, released and identified')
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
        if 0x400000 <= off < 0x600000:                                   # the unit, its processors, and GPC 0
            if not self.graphics_on:
                self.problems.append(f'GK20A {what} of {NAME[off]} before the graphics unit was switched on')
            elif what == 'store' and off != OFF['gr_gpfifo_ctl'] and not self.enabled() & 0x1000:
                self.problems.append(f'GK20A store to {NAME[off]} although the graphics unit did not come on')
        if off >= WINDOW:
            way = ('fb_flush', 'l2', 'space', 'empty')
            if self.running & set(way) or self.waits['fb_flush'] < 2 or any(self.waits[w] != 1 for w in way[1:]):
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
        """An access that is not answered: an error word, the bus flag, and the address in save_0. That of a register of the list is not told."""
        self.bus |= 4
        self.save0, self.save1 = 0x80000001 | (0x400000 if off in LIST_AT else off), 0
        self.us += self.sc.get('slow', 0)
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
        for who, when in self.sc.get('halts', {}).items():
            if when == moment:
                self.falcons[who].state = 'halted'
        if self.falcons['fecs'].state == 'halted':                       # then it says nothing any more
            self.left.update(dict.fromkeys(self.running & SAYS.keys(), float('inf')))

    # -- the waits -------------------------------------------------------------
    def begin(self, wait):
        self.waits[wait] += 1
        busy = self.sc.get('busy', 1)
        self.left[wait] = busy if isinstance(busy, int) else busy.get(wait, 1)
        if (wait, self.waits[wait]) in self.sc.get('never', ()) or wait in SAYS and self.falcons['fecs'].state == 'halted':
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
        if wait == 'power':
            self.gpu[OFF['gr_fe_pwr_mode']] &= ~REQUEST
        if wait in SAYS:
            self.gpu[OFF['fecs_box_0']] |= self.sc.get('says', {}).get(wait, SAYS[wait])
            if wait == 'ready':
                for at, word in self.sc.get('changes', {}).items():
                    self.ram[at // 4] = word
            if wait in ('ready', 'answer3'):
                self.happens('ready' if wait == 'ready' else 'answered')
        return False

    def still(self, name):
        """The bits of COUNTED that this load of a register still shows."""
        so_far = self.loads[name]
        return functools.reduce(operator.or_, [bit for loads, bit in self.counted[name] if so_far <= loads], 0)

    def quiet(self, accesses):
        """How many more rounds of these accesses find everything as this one did, but for what repeat() counts. (kind, pc, what, answer);
        the last one is the pause."""
        names = Counter(NAME[what - BOOT0] for kind, _, what, _ in accesses[:-1] if kind == LOAD)
        if self.problems or not self.flushed or names.keys() - POLLED.keys() or any(name in names for name, _ in self.sc.get('nth', ())):
            return 0
        if 'slow' in self.sc and any(silent(answer) for kind, _, _, answer in accesses if kind == LOAD):
            return 0
        most, each = [QUIET_ROUNDS], []                                  # each: (what may still come, how much of it a round takes)
        for name, n in names.items():
            each += [(self.left[wait], n) for wait in POLLED[name] if wait in self.running]
            each += [(loads - self.loads[name], n) for loads, _ in self.counted.get(name, ()) if loads >= self.loads[name]]
            if name == 'sel_vco' and self.vco_loads is not None:
                late = self.sc.get('vco_on', 2) if self.gpu[OFF[name]] else self.sc.get('vco_off', 0)
                if late != 'never' and late >= self.vco_loads:
                    each.append((late - self.vco_loads, n))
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
            entry = ('d', what) if kind == WAIT else ('g', what - BOOT0)
            entries.append(ENTRIES.setdefault(entry, entry))
            when.append(us)
            if kind == WAIT:
                us += what
            else:
                name = NAME[what - BOOT0]
                self.word_loads += rounds
                self.loads[name] += rounds
                for wait in self.running.intersection(POLLED[name]):
                    self.left[wait] -= rounds
                if name == 'sel_vco' and self.vco_loads is not None:
                    self.vco_loads += rounds
                if name == 'fecs_box_0':
                    self.looks[self.asked()] += rounds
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

    def write_back(self, n):
        """The L2 hands its new words to the RAM; n: which flush."""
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

    # -- the two processors ----------------------------------------------------
    def clearing(self, who):
        """Whether a memory of this processor is still being cleared, as its last load showed it."""
        name = who + '_dmactl'
        return self.stored.isdisjoint({OFF[name]}) and (not self.loads[name] or self.still(name) != 0)

    def port_use(self, what, off):
        """Common to both directions: (processor, its memory, the place, how often this port was used so)."""
        who, kind, _ = PORT_AT[off]
        falcon = self.falcons[who]
        control = falcon.control[kind]
        if control != FORWARD[what]:
            self.problems.append(f'{what} at {NAME[off]}: the port was not opened for that')
        if falcon.state != 'new' or self.clearing(who):
            self.problems.append(f'{what} at {NAME[off]} while the processor runs or its memory is being cleared')
        at = falcon.place[kind]
        falcon.place[kind] += 1
        if at >= len(falcon.memory[kind]):
            self.problems.append(f'{what} at {NAME[off]} beyond the end of the memory')
            at = 0
        key = f'{what} {NAME[off]}'
        self.uses[key] += 1
        if (key, self.uses[key]) in self.sc.get('raises', ()):
            self.fault(off, 0)
        return who, falcon, kind, at

    def part(self, off):
        """The control word of a port was stored: all accesses that come next if nothing goes wrong, or None if this scenario could change
        one of them on the way. Then each is looked at by itself, and so is everything from the first on that is not as expected."""
        falcon, n = self.falcons[PORT_AT[off][0]], PORT_BY_CONTROL[off]
        kind, sc = PORT_AT[off][1], self.sc
        what = {word: what for what, word in FORWARD.items()}.get(falcon.control[kind])
        rooms = tuple(least + (self.last.get(OFF[cfg], 0) & 0xff > least) for least, cfg in zip(ROOMS[0], ('gpc0_cfg', 'fecs_cfg')))
        if what is None or what == 'store' and n > 3:
            return None
        part = Part.of(n, what, rooms)
        touched, here = {NAME[x] for x in part.offsets}, len(self.stores)
        if (self.problems or not self.flushed or falcon.state != 'new' or falcon.place[kind] or len(falcon.memory[kind]) < len(part.words) or self.clearing(PORT_AT[off][0]) or
                self.uses['list'] != len(LIST) or not (self.vco == 1 and self.pll_on() and self.locked) or any(map(self.is_dead, part.offsets)) or
                touched & sc.get('bad', {}).keys() or any(name in touched for name, _ in sc.get('nth', ())) or
                any(key == f'{what} {NAME[PORT_DATA[n]]}' for key, _ in sc.get('raises', ()))):
            return None
        for x in part.offsets:
            self.reach(what, x)
        if self.problems:                                                # they are written down when the accesses come
            self.problems.clear()
            return None
        self.after = None
        if what == 'store':                                              # an order that is open and goes on like this
            self.after = [] if self.endings else [s for s in self.lines if s[here:here + len(part.stores)] == part.allowed and s[:here] == self.lines[0][:here]]
            if not self.after:
                return None
        flags = [self.answer(OFF[name], name) for name in TRIO]
        words = [self.from_port(falcon, kind, at, NAME[PORT_DATA[n]]) for at in range(len(part.words))] if what == 'load' else None
        return part.given(flags, words)

    def follow(self, given, n):
        """The first n accesses that part() said have come."""
        part, flags, words = given.part, given.flags, given.words
        who, kind, _ = PORT_AT[PORT_DATA[part.n]]
        falcon, loads, many = self.falcons[who], part.loads(n), part.words_in(n)
        self.log.extend(part.entries[:n])
        self.at.extend([len(self.shown)] * n)
        self.when.extend([self.us] * n)
        for off, times in loads.items():
            self.loads[NAME[off]] += times
            self.word_loads += times
            self.last[off] = words[times - 1] if off == PORT_DATA[part.n] else flags[TRIO.index(NAME[off])]
        if many:
            self.uses[f'{part.what} {NAME[PORT_DATA[part.n]]}'] += many
            falcon.place[kind] += many
        stores, here = part.stores[:part.stores_in(n)], len(self.stores)
        if not stores:
            return
        if self.lines[0][here:here + len(stores)] != part.allowed[:len(stores)]:
            self.lines = self.after
        self.stores.extend(stores)
        self.store_us = self.us
        arrive = min(many, self.sc.get('lost_from', {}).get((who, kind), many))
        falcon.memory[kind][:arrive] = part.words[:arrive]
        for (*where, at), bits in self.sc.get('wrong_at', {}).items():
            if where == [who, kind] and at < arrive:
                falcon.memory[kind][at] ^= bits
        if part.tag:
            falcon.tag = self.gpu[part.tag] = len(stores) - many - 1     # the number of the block that was stored last
            falcon.tags.update((block, block) for block in range(-(-arrive // 64)))
            self.stored.add(part.tag)
            self.over.pop(part.tag, None)

    def port_store(self, off, value):
        """A word into a memory of a processor. The number of its block belongs to every 64th one of a program."""
        who, falcon, kind, at = self.port_use('store', off)
        if self.is_dead(off):
            self.fault(off, 0)
        elif at < self.sc.get('lost_from', {}).get((who, kind), at + 1):
            falcon.memory[kind][at] = value ^ self.sc.get('wrong_at', {}).get((who, kind, at), 0)
            if kind == 'imem' and at % 64 == 0:
                falcon.tags[at // 64] = falcon.tag

    def port_load(self, off):
        """The next word from a memory of a processor, or what a port gives that does not work so."""
        _, falcon, kind, at = self.port_use('load', off)
        if self.is_dead(off):
            return self.fault(off, 0xbadf1100)
        return self.from_port(falcon, kind, at, NAME[off])

    def from_port(self, falcon, kind, at, name):
        """What a port gives for this place of a memory."""
        memory, how = falcon.memory[kind], self.sc.get('reads', {}).get(name)
        if how is None:
            return memory[at]
        return dict(zeros=0, ones=0xffffffff, error=0xbadf5040, stuck=memory[0], before=memory[max(at - 1, 0)],
                    behind=memory[(at + 1) % len(memory)], other=memory[at] ^ 0x00100000)[how]

    def asked(self):
        """How many waits for something in the mailbox have begun."""
        return sum(self.waits[wait] for wait in SAYS)

    def is_dead(self, off):
        first, end = self.sc.get('dead', (0, 0))
        return first <= off < end

    def start(self, who):
        """A processor begins with its program. Everything must be in place: FECS can change any register of the GPU."""
        falcon = self.falcons[who]
        dmactl = self.gpu[OFF[who + '_dmactl']]
        wrong = [f'{who} is started ' + text for bad, text in (
            (falcon.state != 'new', 'for the second time'), (dmactl & 1 or self.clearing(who), 'before its memories may be used without a context'),
            (who == 'fecs' and self.falcons['gpccs'].state == 'new', 'before GPCCS'), (who == 'fecs' and self.gpu[OFF['fecs_box_0']], 'with something in the mailbox'),
            (self.uses['list'] != len(LIST) or 'power' in self.running, 'before the unit is ready'), (self.bus, 'although an access went wrong')) if bad]
        for kind, label in (('dmem', 'D1' if who == 'gpccs' else 'D2'), ('imem', 'D3' if who == 'gpccs' else 'D4')):
            words = list(IMAGE[label])
            if kind == 'imem':                                           # with zeros up to the end of the block, and one block more if there is room
                blocks = -(-len(words) // 64)
                blocks += blocks < len(falcon.memory[kind]) // 64
                words += [0] * (64 * blocks - len(words))
                if falcon.tags != {n: n for n in range(blocks)}:
                    wrong.append(f'{who} is started with wrong numbers of the blocks of its program')
            if falcon.memory[kind][:len(words)] != words:
                wrong.append(f'{who} is started with wrong words in its {kind}')
        self.problems += wrong
        falcon.state = 'runs'
        if who == 'fecs':
            self.started += 1
            self.begin('ready')
            self.count_on(COUNTED_AGAIN)
            self.happens('started')

    def ask(self, value):
        """A method for FECS: the watchdog, which it does not answer, or a question."""
        if self.waits['ready'] != 1 or 'ready' in self.running or self.running & SAYS.keys() or self.gpu[OFF['fecs_box_0']]:
            self.problems.append(f'method {value:x} before FECS is ready for it')
        if value not in ASKED:
            self.problems.append(f'FECS is given method {value:x}, which it does not know')
        elif ASKED[value]:
            self.begin(ASKED[value])
        elif self.gpu.get(OFF['fecs_method_data']) != NEW['W2'][2] or self.waits['answer1']:
            self.problems.append('the watchdog is set to another time, or too late')

    # -- GK20A loads and stores ----------------------------------------------
    def load(self, off):
        """A GK20A register load, or one through the window. Synthetic values."""
        self.word_loads += 1
        self.note('g', off)
        self.reach('load', off)
        name = NAME[off]
        if off == OFF['clk_cntr_cnt']:
            self.count_loads += 1
        if name == 'fecs_box_0':
            self.looks[self.asked()] += 1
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
        if off in PORT_AT and PORT_AT[off][2] == 'd':
            return self.port_load(off)
        if self.is_dead(off):
            return self.fault(off, 0xbadf1100)
        if off in self.over:
            return self.over[off]
        if off in self.stored and name in self.sc.get('back', {}):
            return self.fault(off, self.sc['back'][name])
        if 0x400000 <= off < 0x600000 and not self.enabled() & 0x1000:
            return self.fault(off, 0xbadf3000)                           # the graphics unit is not on
        if name not in SPECIAL:
            return self.plain(off, name)
        if name == 'bus_intr_0':
            return self.sc.get('bus_pre', 0) | self.bus | self.flag(off)
        if name in ('save_0', 'save_1'):
            return (self.save0 if name == 'save_0' else self.save1) | self.flag(off)
        if name == 'mc_intr_0':
            fifo = self.fifo_reset_done() and any(self.flag(x) for x in W1C)
            return (0x10000000 if self.bus else 0) | (0x100 if fifo else 0) | self.flag(off)
        if off in W1C:
            return self.flag(off)
        if name in ('flush_fb_flush', 'flush_l2_system_invalidate'):     # bit 0 pending, bit 1 outstanding
            return 3 if self.pending('fb_flush' if name == 'flush_fb_flush' else 'l2') else 0
        if name == 'ltc0_g_elpg':
            return 1 if self.pending('elpg') else 0
        if name == 'gr_fe_pwr_mode':                                     # bit 4 until the request is granted
            self.pending('power')
            return self.gpu[off]
        if name == 'fecs_box_0':
            for wait in SAYS:
                self.pending(wait)
            return self.gpu[off]
        if name.endswith('_cpuctl'):                                     # bit 4: it does not run
            return 0 if self.falcons['fecs' if name == 'fecs_cpuctl' else 'gpccs'].state == 'runs' else HALTED
        if name == 'fecs_icd_rdata':                                     # what the debug port was asked for; the program counter moves on while it runs
            asked = self.gpu.get(OFF['fecs_icd_cmd'], 0)
            return 0x01000000 | asked << 8 | (self.loads[name] if asked == DEBUG[5][2] and self.falcons['fecs'].state == 'runs' else 0)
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

    def allowed(self, off, value):
        """The next store of an order that is still open, (offset, keep, set), or None. It must follow main_line(), or an end begins."""
        n, found = len(self.stores), self.last.get(off, 0)               # bits are kept as the load just before gave them
        fits = lambda s: s[0] == off and value == found & s[1] | s[2]
        if self.endings is None:
            while self.lines:
                line = self.lines[0]
                if n < len(line) and fits(line[n]):
                    return line[n]
                others = [s for s in self.lines[1:] if s[:n] == line[:n] and n < len(s) and fits(s[n])]           # they began in the same way
                if not others:
                    break
                self.lines = others
            self.endings, self.left_at = ENDINGS, n
        at = n - self.left_at
        self.endings = [s for s in self.endings if at < len(s) and fits(s[at])]
        return self.endings[0][at] if self.endings else None

    def poke(self, off, value):
        """A GK20A register store, or one through the window: only in one of the orders above, and only in a state that makes sense."""
        self.note('gw', off, value)
        name, n = NAME[off], len(self.stores)
        row = self.allowed(off, value)
        if row is None:
            self.problems.append(f'GPU store not allowed here: {hidden(("gw", off, value))} after {n}')
        elif row[1]:
            self.kept[n] = self.last.get(off, 0)
        self.reach('store', off)
        early = off in (OFF['gpc2clk_out'], OFF['sel_vco'], OFF['gpcpll_cfg'], OFF['gpcpll_coeff'], OFF['ringmaster_command'],
                        OFF['sys_decode_config'], OFF['clk_cntr_cfg']) or name == 'mc_enable' and n < 5
        if not early and not (self.vco == 1 and self.pll_on() and self.locked):
            self.problems.append(f'store to {name} while the GPU clock is not the locked PLL')
        self.stores.append((off, value))
        if not early:
            self.store_us = self.us
        if off in PORT_AT and PORT_AT[off][2] == 'd':
            return self.port_store(off, value)
        if name == 'mc_enable' and (value & MEMORY_PATH not in (0, MEMORY_PATH) or value & GRAPHICS not in (0, GRAPHICS)):
            self.problems.append('some units were switched on, but not all that belong together')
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
        self.sensible(name, off, value)
        first_fifo = name == 'mc_enable' and value == EN_FIFO and (off, value) not in self.stores[:-1]
        self.stored.add(off)
        self.over.pop(off, None)
        if off >= WINDOW:
            return self.window_store(off - WINDOW, value)
        if name == 'mc_enable' and self.sc.get('ring_bit') == 'stuck' and not value & 0x20:
            return
        if name == 'sys_decode_config' and self.sc.get('ring_error'):
            self.bus |= 4
        if off in PORT_AT:                                               # the control word of a port, or the number of a block
            who, kind, what = PORT_AT[off]
            if what == 'c':
                self.falcons[who].open(kind, value)
            else:
                self.falcons[who].tag = value
        if self.is_dead(off):
            self.fault(off, 0)
            return
        # the room in the queue is asked for after the L2 is through
        for wait in {'flush_fb_flush': ['fb_flush'], 'flush_l2_system_invalidate': ['l2', 'space'], 'fb_mmu_invalidate': ['empty'],
                     'ltcs_g_elpg': ['elpg'], 'gr_fe_pwr_mode': ['power'] * bool(value & REQUEST)}.get(name, ()):
            self.begin(wait)
        if name == 'ringmaster_command' or name in self.sc.get('ignore', ()) or name in self.sc.get('ignore_zero', ()) and value == 0:
            return                         # the model's ring command completes at once and reads 0
        before = self.gpu.get(off, 0)
        if off in W1C:
            value = before & (~value | self.sc.get('sticky', {}).get(name, 0))
        elif name == 'gr_intr':
            value = before & ~value
        elif name == 'box_clear':
            self.gpu[OFF['fecs_box_0']] &= ~value
        self.gpu[off] = value
        if first_fifo:
            self.happens('look')
        if value == EN_OPEN and name == 'mc_enable' and (off, EN_OPEN) not in self.stores[:-1]:
            self.happens('open')
        if value == EN_ALL and name == 'mc_enable':
            self.graphics_on = True
            self.happens('on')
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
        if self.in_the_list:
            self.uses['list'] += 1
            if ('list', self.uses['list']) in self.sc.get('raises', ()):
                self.fault(off, 0)
            if self.uses['list'] == len(LIST):
                self.happens('listed')
        if name in ('fecs_cpuctl', 'gpccs_cpuctl') and value & 2:
            self.start(name.removesuffix('_cpuctl'))
        if name == 'fecs_method_push':
            self.ask(value)

    def sensible(self, name, off, value):
        """What the stores of this step need besides their order: each is given to a unit that can do something with it."""
        reads = lambda n: self.gpu[OFF[n]]
        self.in_the_list = OFF['gr_scc_init'] in self.stored and self.uses['list'] < len(LIST) and (off, value) == LIST[self.uses['list']]
        if self.in_the_list and ('power' in self.running or reads('gr_fe_pwr_mode') & REQUEST or self.bus):
            self.problems.append('a store of the list while a request is open, or after one that went wrong')
        if name == 'fecs_ctxsw_reset_ctl' and 'power' in self.running:
            self.problems.append('the processors are reset before the clocks were switched on')
        if name in [NAME[off] for off, _, _ in QUIET] and value == 0 and not self.in_the_list and (self.still('gr_engine_status') or not self.enabled() & 0x1000):
            self.problems.append(f'{name} cleared while the graphics unit is busy or off')
        if name == 'box_clear' and self.running & SAYS.keys():
            self.problems.append('the mailbox is cleared while something is expected in it')
        if name == 'fecs_icd_cmd' and not self.started:
            self.problems.append('the debug port is used before the start')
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
    """The way to the memory: gates 丙, 丁 and 戊 of README.md, then the window test and, if gate 己 is passed, the graphics unit."""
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

    def seen(slot, want):
        v[slot] = b.load(OFF['window_0'])
        return quiet() and v[slot] == want

    def in_ram(slot, want):
        v[slot] = b.look(TEST_AT)
        return v[slot] == want

    def steps():
        """The steps of the window test: the self-test of the stock code, on the first word of the USERD."""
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
    reference_graphics(b, v, load)


def reference_graphics(b, v, load):
    """The graphics unit: on and as expected; made ready for its firmware; the firmware stored and read back; started and asked. Gates 庚, 辛,
    壬 and 癸 of README.md: the first thing that is not right ends it."""
    def given(*labels):
        for label in labels:
            b.poke(NEW[label][0], NEW[label][2])

    def stored(label, slot, wait=0):
        given(label)
        v[slot] = b.load(NEW[label][0])
        if wait:
            b.wait(wait)

    def trouble():
        """Whether an access to a register went wrong."""
        load('TRIO_', TRIO)
        return any(v['TRIO_' + n] for n in TRIO)

    def flagged(prefix):
        load(prefix, FLAGS)
        return any(v[prefix + n] for n in FLAGS)

    def on():
        b.say('\ngraphics: N1')
        stored('N1', 'N1_fifo_bar1_base')
        b.say(' P1 P2')
        stored('P1', 'P1_mc_enable', PAUSE)
        stored('P2', 'P2_mc_enable', PAUSE)
        b.say(' P3')
        stored('P3', 'P3_gr_gpfifo_ctl')
        b.say(' look')
        load('ON_', ON_WORDS)
        up = flagged('ON_')
        return not up and v['P2_mc_enable'] == EN_ALL and v['P3_gr_gpfifo_ctl'] == 0x00010001 and not any(silent(v['ON_' + n]) for n in ON_WORDS)

    def prepared():
        """A1..A8 and what must be over before the firmware can be stored."""
        granted = lambda word: not word & REQUEST
        b.say('\nprepare: A1-A3')
        given('A1', 'A2', 'A3')
        if not until(b, v, 'gr_fe_pwr_mode', granted, NEW_LOADS, 'A3'):
            return False
        b.say(' A4 A5')
        stored('A4', 'A4_reset_ctl', PAUSE)
        stored('A5', 'A5_reset_ctl', PAUSE)
        if silent(v['A4_reset_ctl']) or silent(v['A5_reset_ctl']):
            return False
        b.say(' A6')
        given('A6')
        if not until(b, v, 'gr_fe_pwr_mode', granted, NEW_LOADS, 'A6'):
            return False
        b.say(' A7 A8')
        given('A7')
        v['A8_STORES'] = 0
        for off, value in LIST:                                          # one more only while nothing has gone wrong
            if trouble():
                return False
            b.poke(off, value)
            v['A8_STORES'] += 1
        if trouble():
            return False
        b.say(' clear')
        v['CLEAR_ROUNDS'] = NEW_LOADS
        for n in range(NEW_LOADS):
            load('CLEAR_', CLEAR_WORDS)
            fecs, gpccs = (v['CLEAR_' + name] for name in CLEAR_WORDS)
            if silent(fecs) or silent(gpccs):
                v['CLEAR_ROUNDS'] = n
                return False
            if not fecs & CLEARING and not gpccs & CLEARING:
                v['CLEAR_ROUNDS'] = n
                break
            b.wait(PAUSE)
        else:
            return False
        b.say(' idle')
        if not rest(b, v, 'CALM'):
            return False
        b.say(' size')
        load('SIZE_', SIZE_WORDS)
        up = flagged('BEFORE_')
        fecs, gpccs = v['SIZE_fecs_cfg'], v['SIZE_gpc0_cfg']
        return not up and not silent(fecs) and not silent(gpccs) and fecs % 256 >= ROOMS[0][1] and gpccs % 256 >= ROOMS[0][0]

    def in_place():
        """D1..D4 and what comes back; only then V1."""
        rooms = ROOMS[0][0] + (v['SIZE_gpc0_cfg'] % 256 > ROOMS[0][0]), ROOMS[0][1] + (v['SIZE_fecs_cfg'] % 256 > ROOMS[0][1])
        looked_at = lambda k, words: k % 16 == 15 or k == len(words) - 1       # after these words the three flags are looked at
        v.update(D_STORED=0, D_CHECKED=0)
        b.say('\nfirmware: D1-D4')
        for n, label in enumerate(PARTS):
            words = stored_words(label, rooms)
            b.poke(PORT_CONTROL[n], FORWARD['store'])
            for k, word in enumerate(words):
                if 'tag' in PART[label] and k % PART[label]['tag_every'] == 0:
                    b.poke(int(PART[label]['tag'], 16), k // PART[label]['tag_every'])
                b.poke(PORT_DATA[n], word)
                v['D_STORED'] += 1
                if looked_at(k, words) and trouble():
                    return False

        def read(n):
            """One part from one port. None if an access went wrong, otherwise whether every word was right."""
            words = stored_words(PORT_PART[n], rooms)
            wrong = []
            b.poke(PORT_CONTROL[n], FORWARD['load'])
            for k, word in enumerate(words):
                found = b.load(PORT_DATA[n])
                if found != word:
                    wrong.append((k, wrong_how(found, words, k)))
                v['D_CHECKED'] += 1
                ends = looked_at(k, words) and trouble()
                if ends or k == len(words) - 1:
                    first, last = (wrong or [(len(words), 0)])[0], (wrong or [(0, 0)])[-1]
                    v.update(zip(back(n), (len(wrong), *first, last[1])))
                if ends:
                    return None
            return not wrong

        b.say(' read back')
        right = {}
        for n in READ_ORDER:
            right[n] = read(n)
            if right[n] is None:
                return False
        for n, other in AGAIN.items():                                   # GPCCS once more by the address by which it was filled
            if not right[n]:
                right[n] = read(other)
                if right[n] is None:
                    return False
        if not all(right.values()):
            return False
        b.say(' V1')
        given('V1')
        v['V1_box'] = b.load(OFF['fecs_box_0'])
        return not flagged('START_') and v['V1_box'] == 0

    def says(n):
        """Until there is something in the mailbox: 1 for "ready", anything for an answer. All looks together are limited."""
        while True:
            word = v[f'SAID{n}'] = b.load(OFF['fecs_box_0'])
            there = word == 1 if n == 0 else word != 0
            if silent(word) or there:
                break
            v['BOX_LOOKS'] += 1
            if v['BOX_LOOKS'] == BOX_LOOKS:
                break
            b.wait(PAUSE)
        v[f'SAID{n}_us'] = u32(b.clock() - begun)
        return there and not silent(word)

    v['PHASE'] = 13
    if not on():
        b.text('\ngraphics: not as expected, not prepared')
        return
    v['PHASE'] = 14
    if not prepared():
        b.text('\nprepare: stopped, firmware not stored')
        return
    v['PHASE'] = 15
    if not in_place():
        b.text('\nfirmware: stopped, not started')
        return
    v.update(PHASE=16, BOX_LOOKS=0)
    b.say('\nstart: V2-V5 W1-W3 X1-X9')
    begun = b.clock()
    given(*READY[1:])
    if not says(0):
        return
    v['PHASE'] = 17
    given(*WATCHDOG)
    for n in (1, 2, 3):
        given(*QUESTIONS[3 * n - 3:3 * n])
        if not says(n):
            return
    v['PHASE'] = 18


def wrong_how(found, words, k):
    """What a word that is not right looks like: README.md numbers these ways. words: the part with the zeros behind it."""
    ways = [found == 0, found == 0xffffffff, error_word(found), found == words[0], k > 0 and found == words[k - 1],
            k + 1 < len(words) and found == words[k + 1]]
    return (ways + [True]).index(True) + 1


def reference_look(b, v, load):
    """Two looks 10 ms apart. After the start they show both processors as well; without an answer also what the stock code records then."""
    started = v['PHASE'] >= 16

    def in_time():
        return u32(b.clock() - since) < LOOKING

    def record(prefix, names):
        for name in names:
            if not in_time():
                return
            v[prefix + name] = b.load(OFF[name])

    b.say('\nlook: now')
    since = b.clock()
    load('FLAG1_', FLAGS)
    if started:
        record('FIRST_', FIRST_WORDS)
    b.say(' after 10 ms')
    b.wait(10000)
    load('FLAG2_', FLAGS)
    if started:
        record('SECOND_', SECOND_WORDS)
    if started and v['PHASE'] < 18:
        b.say(' no answer: more')
        record('MORE_', MORE_WORDS)
        for name, (off, _, asked) in zip(DEBUG_NAMES, DEBUG):
            if not in_time():
                break
            b.poke(off, asked)
            v[name] = b.load(OFF['fecs_icd_rdata'])
    if (v['FLAG1_fifo_intr_0'] | v['FLAG2_fifo_intr_0']) & MMU_FAULT:
        which = v['FAULT_id'] = b.load(OFF['mmu_fault_id'])
        for unit in [] if silent(which) else [u for u in FAULT_UNITS if which >> u & 1][:1]:
            for part in FAULT_PARTS:
                v['FAULT_' + part] = b.load(OFF[f'fault_{unit:02x}_{part}'])


def rest(b, v, prefix):
    """The stock wait for the graphics unit: on, no context switch under way, not busy. Whether that came true."""
    v[prefix + '_ROUNDS'] = NEW_LOADS
    for n in range(NEW_LOADS):
        words = [b.load(OFF[name]) for name in QUIET_WORDS]
        _, enable, switch, busy = words
        v[prefix + '_engine_status_0'], v[prefix + '_gr_engine_status'] = switch, busy
        dumb = any(map(silent, words))
        if dumb or enable >> 12 & 1 and not switch >> 15 & 1 and not busy & 1:
            v[prefix + '_ROUNDS'] = n
            return not dumb
        b.wait(PAUSE)
    return False


def graphics_off(b, v):
    """Q1..Q9, but only if the unit is idle."""
    b.say(' graphics')
    v['Q_STORES'] = 0
    if rest(b, v, 'QUIET'):
        b.say(' Q1-Q9')
        for off, _, bits in QUIET:
            b.poke(off, bits)
            v['Q_STORES'] += 1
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
        """The whole block against what was filled in: how many words differ, where the first one is, what it holds."""
        found = b.compare()
        v.update(RAM_AFTER=len(found), RAM_FIRST=found[0][0] if found else BLOCK_SIZE, RAM_WORD=found[0][1] if found else 0)
        return len(found)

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

    def holds():
        """The block: out of the CPU's caches, filled, compared. The first half of gate 甲."""
        b.say('\nram: f4000000-f40fffff fill, check')
        for _, *what in CACHES:
            b.cache(*what)
        b.fill()
        v['RAM_BEFORE'] = compare()
        return v['RAM_BEFORE'] == 0

    def packed():
        """Its other half: the firmware in the image is the one that was put there."""
        b.say(' firmware')
        v['FIRMWARE_SUM'] = b.sum_up()
        return v['FIRMWARE_SUM'] == PACKED_SUM

    if not start_ok:
        b.text('\nstart state differs: nothing written')
    elif not holds():
        b.text('\nram: does not hold, nothing switched on')
    elif not packed():
        b.text('\nfirmware: not the one that was packed, nothing switched on')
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
    given = [v[n] for n in shown(v['PHASE'])]
    b.say('\n'.join([*map(hexed, lines_of(v['PHASE'])), 'end sum=%08x' % checksum(given), TAIL]) + '\n')
    return v, b

class Reference(Board):
    """The board together with a CPU that does what the routines of gpu-graphics.c must do with the block and the firmware."""

    def fill(self):
        self.ram_use('fill')
        ctypes.memmove(self.ram, FILLED, BLOCK_SIZE)

    def look(self, at):
        self.ram_use('look', at)
        return self.ram[at // 4]

    def put(self, op, word):
        self.ram_use('put', op)
        self.ram[TEST_AT // 4] = word

    def compare(self):
        """Each word that differs is found by one call; the next one starts behind it. What the first one holds is looked at."""
        found = []
        self.ram_use('differs', 0)
        for at in differing(self.ram):
            found.append((at, self.ram[at // 4] if found else self.look(at)))
            self.ram_use('differs', at + 4)
        return found

    def sum_up(self):
        self.sums()
        return zlib.crc32(self.image())


FULL = [[('w', MC_CTRL, MC_GPU)], [('w', RST_SET, GPU)], [('w', PLLP_OUTC, PLLP_HALF)], [('t',), ('pw', 0x28, 1)],
        [('w', CLAMP, 0)], [('w', RST_CLR, GPU)], [('w', MC_CTRL, 0)], [('r', BOOT0)]]
RESTORE_A = [('w', MC_CTRL, MC_GPU), ('w', CLAMP, 1), ('w', RST_SET, GPU), ('pw', 0x28, 0)]
RESTORE_B = [('w', PLLP_OUTC, PLLP_FOUND), ('w', RST_CLR, GPU), ('w', MC_CTRL, 0)]


def changes(log):
    """Accesses that change or start something, every GK20A and OSC_CTRL load, the error record, and all use of the block and the firmware."""
    return [e for e in log if e[0] in ('w', 'pw', 't', 'g', 'gw', 'cache', 'ram', 'sum') or
            e[0] == 'r' and e[1] in (BOOT0, OSC_CTRL, *MC_ERROR)]
def rooms_of(v):
    """How many blocks of each program are stored, by the sizes that were read: (GPCCS, FECS)."""
    return ROOMS[0][0] + (v['SIZE_gpc0_cfg'] % 256 > ROOMS[0][0]), ROOMS[0][1] + (v['SIZE_fecs_cfg'] % 256 > ROOMS[0][1])


def expected_log(v, sc, b):
    """What changes() must give, as a plain list; how far the probe went and how often it polled come from v, the bits that
    some stores keep and how the looks at the mailbox divide among the four waits from the model."""
    out = []
    made = 0                                                             # stores to the GK20A so far
    read = lambda name: v[name] != NOT_READ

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

    def compares(ram_now):
        """The comparison: one call for each word that differs, and a look at the first of them."""
        ram('differs', 0)
        for n, at in enumerate(differing(ram_now)):
            if n == 0:
                ram('look', at)
            ram('differs', at + 4)

    def flushed(slot):
        only([FLUSH])
        polls('flush_fb_flush', slot, LIMIT['fb_flush'])

    def words(off, seq, total, load):
        """What goes through the data port of a part: after every 16 words, and after the last of the part, a look at the trio."""
        for k, word in enumerate(seq):
            if load:
                out.append(('g', off))
            else:
                if off in tags and k % 64 == 0:
                    only([(tags[off], 0, k // 64)])
                only([(off, 0, word)])
            if k % 16 == 15 or k + 1 == total:
                g(*TRIO)

    def recorded(prefix, names):
        """Registers for the record: a look at the clock before each, and the one that finds the time over."""
        there = [name for name in names if read(prefix + name)]
        for name in there:
            out.append(('t',))
            g(name)
        out.extend([('t',)] * (len(there) < len(names)))

    record = [('r', a) for a in MC_ERROR]
    tags = {PORT_DATA[n]: int(PART[label]['tag'], 16) for n, label in enumerate(PARTS) if 'tag' in PART[label]}
    stage, phase, good = v['STAGE'], v['PHASE'], v['STEPS']
    if not read('RAM_BEFORE'):
        return out
    out += CACHES
    ram('fill')
    block = (ctypes.c_uint32 * (BLOCK_SIZE // 4)).from_buffer_copy(FILLED)
    for at, word in sc.get('ram_bad', {}).items():
        block[at // 4] = word
    compares(block)
    if v['RAM_BEFORE']:
        return out
    out.append(('sum',))
    if v['FIRMWARE_SUM'] != PACKED_SUM:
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
            if read(slot + '_LOADS'):
                flushed(slot)
    if phase >= 10:
        only(way[6:7])
        polls('flush_l2_system_invalidate', 'M7', LIMIT['l2_system_invalidate'])
        if read('SPACE_LOADS'):
            polls('fb_mmu_ctrl', 'SPACE', LIMIT['space'])
        if read('M9_LOADS'):
            only(way[7:9])
            polls('fb_mmu_ctrl', 'M9', LIMIT['empty'])
        g(*FLAGS)
    if phase >= 11:                                                      # the step that did not go well was begun
        g('window_0', 'fifo_intr_0')
        if good >= 1:
            ram('put', 0)
            g('window_0', 'fifo_intr_0')
            if good == 1:
                ram('put', 1)
        if good >= 2:
            only([WINDOW_STORES[0][1]])
            g('window_0')
            ram('look', TEST_AT)
            g('fifo_intr_0')
        if good >= 3:
            flushed('B_FLUSH')
            if read('B4_cpu'):
                ram('look', TEST_AT)
        if good >= 4:
            only([WINDOW_STORES[2][1]])
            g('window_0', 'fifo_intr_0')
        if good == STEPS:
            g(*FLAGS)
    if phase >= 13:
        both(ON)
        g(*ON_WORDS, *FLAGS)
    if phase >= 14:
        only(new('A1', 'A2', 'A3'))
        polls('gr_fe_pwr_mode', 'A3', NEW_LOADS)
        if read('A4_reset_ctl'):
            both(new('A4', 'A5'))
        if read('A6_LOADS'):
            only(new('A6'))
            polls('gr_fe_pwr_mode', 'A6', NEW_LOADS)
        if read('A8_STORES'):
            only(new('A7'))
            g(*TRIO)
            for off, value in LIST[:v['A8_STORES']]:
                only([(off, 0, value)])
                g(*TRIO)
        if read('CLEAR_ROUNDS'):
            g(*CLEAR_WORDS * min(v['CLEAR_ROUNDS'] + 1, NEW_LOADS))
        if read('CALM_ROUNDS'):
            g(*QUIET_WORDS * min(v['CALM_ROUNDS'] + 1, NEW_LOADS))
        if read('SIZE_fecs_cfg'):
            g(*SIZE_WORDS, *FLAGS)
    if phase >= 15:
        left = v['D_STORED']
        for n, label in enumerate(PARTS):
            seq = stored_words(label, rooms_of(v))
            if left:
                only([(PORT_CONTROL[n], 0, FORWARD['store'])])
                words(PORT_DATA[n], seq[:left], len(seq), False)
            left = max(left - len(seq), 0)
        left = v['D_CHECKED']
        for n in (*READ_ORDER, *AGAIN.values()):
            seq = stored_words(PORT_PART[n], rooms_of(v))
            if read(f'BACK{n}_WRONG'):
                only([(PORT_CONTROL[n], 0, FORWARD['load'])])
                words(PORT_DATA[n], seq[:left], len(seq), True)
                left = max(left - len(seq), 0)
        if read('V1_box'):
            only(new('V1'))
            g('fecs_box_0', *FLAGS)
    if phase >= 16:
        out.append(('t',))
        for n, labels in enumerate((READY[1:], WATCHDOG + QUESTIONS[:3], QUESTIONS[3:6], QUESTIONS[6:])):
            if read(f'SAID{n}'):
                only(new(*labels))
                later = read('FIRST_fecs_box_0') + read('MORE_fecs_box_0') if n == 3 or not read(f'SAID{n + 1}') else 0
                g(*['fecs_box_0'] * (b.looks[n + 1] - later))
                out.append(('t',))
    if phase >= 7:
        out.append(('t',))
        g(*FLAGS)
        if phase >= 16:
            recorded('FIRST_', FIRST_WORDS)
        g(*FLAGS)
        if phase >= 16:
            recorded('SECOND_', SECOND_WORDS)
        if phase in (16, 17):
            recorded('MORE_', MORE_WORDS)
            asked = [store for name, store in zip(DEBUG_NAMES, DEBUG) if read(name)]
            for store in asked:
                out.append(('t',))
                only([store])
                g('fecs_icd_rdata')
            out.extend([('t',)] * (len(asked) < len(DEBUG)))
        if read('FAULT_id'):
            g('mmu_fault_id')
            units = [] if silent(v['FAULT_id']) else [u for u in FAULT_UNITS if v['FAULT_id'] >> u & 1]
            for unit in units[:1]:
                g(*(f'fault_{unit:02x}_{part}' for part in FAULT_PARTS))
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
    compares(b.ram)
    return out
# ---------------------------------------------------------------------------
# Scenarios. key is what key_of() must find: phase, FIFO stores, stores on the way to the memory, good steps of the window test,
# stores of A1..A8, blocks of both programs, words of the firmware stored, ports from which it was read back, stores from V1 on, stores to
# the debug port, and whether Q1..Q9 were made.

ROOM = 32, 61                            # what the sizes in WORDS leave room for
ALL = {rooms: sum(len(stored_words(label, rooms)) for label in PARTS) for rooms in ROOMS}
MADE = 7 + len(LIST)
NO_UNIT = 0, None, 0, (), 0, 0, 0


def done(name, verdict='pass', quiet=1, restored=1, rooms=ROOM, read=READ_ORDER, **knobs):
    """All three questions are answered. verdict is what README.md must call it."""
    return dict(name=name, stage=8, restored=restored, key=(18, 17, 9, STEPS, MADE, rooms, ALL[rooms], read, 17, 0, quiet), verdict=verdict, **knobs)


def upto(phase, name, stores=0, **knobs):
    """The probe stops in the part that ran on 2026-12-23 in ../gpu-fifo-enable."""
    return dict(name=name, stage=8, restored=1, key=(phase, stores, 0, 0, *NO_UNIT), verdict='earlier', **knobs)


def way(phase, opened, name, **knobs):
    """The probe stops on the way to the memory, after so many of the stores M1..M9."""
    return dict(name=name, stage=8, restored=1, key=(phase, 17, opened, 0, *NO_UNIT), verdict='earlier', **knobs)


def units(name, **knobs):
    return way(8, 2, 'units: ' + name, **knobs)


def window(steps, name, verdict='earlier', **knobs):
    """The window test stops after so many good steps."""
    return dict(name=name, stage=8, restored=1, key=(12 if steps else 11, 17, 9, steps, *NO_UNIT), verdict=verdict, **knobs)


def unit(name, quiet=1, **knobs):
    """Gate 庚 refuses: the graphics unit is not as expected."""
    return dict(name='graphics: ' + name, stage=8, restored=1, key=(13, 17, 9, STEPS, *NO_UNIT[:-1], quiet), verdict='earlier', **knobs)


def ready(made, name, verdict='prepare', quiet=1, **knobs):
    """Gate 辛 refuses, after so many of the stores A1..A8."""
    return dict(name='prepare: ' + name, stage=8, restored=1, key=(14, 17, 9, STEPS, made, *NO_UNIT[1:-1], quiet), verdict=verdict, **knobs)


def firmware(name, verdict, stored=None, read=READ_ORDER, said=0, rooms=ROOM, quiet=1, **knobs):
    """Gate 壬 refuses: the firmware is not started. stored: so many words, if not all of them."""
    return dict(name='firmware: ' + name, stage=8, restored=1, verdict=verdict,
                key=(15, 17, 9, STEPS, MADE, rooms, stored or ALL[rooms], () if stored else read, said, 0, quiet), **knobs)


def mute(name, verdict='silent', debug=len(DEBUG), quiet=1, **knobs):
    """Started, but FECS does not say "ready"."""
    return dict(name='no "ready": ' + name, stage=8, restored=1, key=(16, 17, 9, STEPS, MADE, ROOM, ALL[ROOM], READ_ORDER, 5, debug, quiet),
                verdict=verdict, **knobs)


def unanswered(n, name, verdict='question', debug=len(DEBUG), quiet=1, **knobs):
    """Ready, but question n is not answered."""
    return dict(name=f'question {n}: ' + name, stage=8, restored=1, verdict=verdict,
                key=(17, 17, 9, STEPS, MADE, ROOM, ALL[ROOM], READ_ORDER, 8 + 3 * n, debug, quiet), **knobs)


def start(name, verdict='earlier', **knobs):
    """The start state differs, or the block of RAM does not hold, or the firmware is another one: nothing may be switched on."""
    return dict(name=name, stage=None, verdict=verdict, **knobs)


def power(step, name, restored=1, **knobs):
    return dict(name=name, stage=step, restored=restored, key=(0,) * 4 + NO_UNIT, verdict='earlier', **knobs)


CLEAN = done('all steps, all clear')
CLEAN_LOG = reference(CLEAN)[1].log
CLEAN_LABELS = [label for label, *_ in MAIN[ROOM, READ_ORDER]] + numbered('Q', 9) + ['L1', 'S1', 'S2', 'S3', 'bypass', 'pll off']
CLEAN_STORES = [i for i, e in enumerate(CLEAN_LOG) if e[0] == 'gw']
LAST = f'A8.{len(LIST) - 1}'             # the last store of the list


def nth(label, name, k=1, word=0):
    """{(register, number): word} for the k-th load of a register after a store, in a clean run."""
    place = CLEAN_STORES[CLEAN_LABELS.index(label)]
    return {(name, sum(e == ('g', OFF[name]) for e in CLEAN_LOG[:place]) + k): word}


def comes_up(moment, name, word=0x10):
    """A flag that is there from this moment on. On top of the others if it is one the probe clears."""
    return {('up_' if OFF[name] in W1C else 'at_') + moment: {name: word}}


def seen_after(label, n):
    """How many words are stored when the look at the flags comes after the n-th one of a part."""
    return sum(len(stored_words(x, ROOM)) for x in PARTS[:PARTS.index(label)]) + min((n + 15) // 16 * 16, len(stored_words(label, ROOM)))


FOUR = ('pbdma_intr_stall', 'fifo_fb_timeout', 'pbdma_timeout', 'fifo_pb_timeout')          # stores that keep bits, and one more
AT_LOAD = [0, 1, 2, 4]                   # good steps before the n-th load through the window, counted from 1
LONG = NEW_LOADS
ERRORS = 0xbadf3000, 0xffffffff          # what a register reads as that does not answer
GPCCS_PORTS, GPC0_PORTS, FECS_PORTS = ([who + '_dmemd', who + '_imemd'] for who in ('gpccs', 'gpc0', 'fecs'))
PORTS = GPCCS_PORTS + GPC0_PORTS + FECS_PORTS
SHORT = dict(nth=nth('V5', 'fecs_box_0', 1, 0xbadf0001))            # the mailbox does not answer once: the wait for "ready" is over
SLOW = 0x40000                           # us for an access without an answer: README.md, 0x86a0 or 0x186a0 ticks of an unknown clock
SCENARIOS = [
    CLEAN,
    # ---- 甲: the block and the firmware, before anything is switched on
    *(start(f'ram: the word at {at:05x} does not hold', 'ram', ram_bad={at: WANT[at // 4] ^ bits}) for at, bits in (
        (0x00000, 1), (0xffffc, 1 << 31), (0x0fffc, 1), (0x10200, 4), (0x10208, 1 << 27), (0x20004, 1), (0x30000, 1), (0x30a8c, 1),
        (0x40008, 1), (0x4000c, 1), (0x40084, 1 << 2), (0x40088, 1), (0x40098, 1 << 4), (0x7fffc, 1 << 8), (0x80008, 1 << 9), (0xc0100, 1 << 16))),
    start('ram: words on both sides of the edges of all tables do not hold', 'ram', ram_bad={
        at: WANT[at // 4] ^ 1 for place, size in ((in_block(piece), size) for piece, size in TABLE_SIZE.items()) for at in (
            place - 4, place, place + size - 4, place + size)}),
    start('ram: a page reads ones', 'ram', ram_bad=dict.fromkeys(range(0xc3000, 0xc4000, 4), 0xffffffff)),
    *(start(f'image: word {n} of the firmware is not right', 'image', image={n: bits}) for n, bits in (
        (0, 1), (339, 1 << 31), (340, 1 << 7), (788, 1), (789, 1 << 16), (1267, 1), (1268, 1 << 8), (3282, 1 << 23), (3283, 1), (7096, 1 << 31))),
    start('image: two words of the firmware are not right', 'image', image={1000: 0x00ff00ff, 5000: 0xffffffff}),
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
    *(window(good, f'window: load {n} gives the word and flag {flag:08x}', flag_at={n: flag}) for n, good in enumerate(AT_LOAD, 1) for flag in (MMU_FAULT, 1)),
    *(window(0, f'window: the first load gives {x:08x}', load_bad={1: x}) for x in (0x33, 0xffffffff, 0xbad0fb03, WANT[0])),
    *(window(STEPS, f'window: {n} is up after the test', nth=nth('B5', n, 1 + (n == 'fifo_intr_0'), 0x10)) for n in FLAGS),
    window(1, 'way: the GPU takes the next page', moved=0x1000),
    window(0, 'way: the GPU takes the first page of the block', moved=-0x30000),
    window(0, 'way: the GPU goes to another megabyte', moved=0x100000),
    window(0, 'way: the window is not bound after all', bind_to=0),
    window(0, 'way: the block is looked for in system memory', bind_to=0xb00f4010),
    window(0, 'way: another instance block', bind_to=0x800f4011),
    window(0, 'way: the page directory taken for the instance block', bind_to=0x800f4020),
    *(window(good, f'way: bit {bit} of the table word at {at:05x} is wrong', 'guard', flip={at: 1 << bit}) for good, at, bit in (
        (0, 0x10200, 0), (0, 0x10200, 12), (0, 0x10200, 31), (0, 0x20004, 0), (0, 0x20004, 4), (0, 0x40008, 0), (1, 0x40008, 4),
        (0, 0x4000c, 1), (0, 0x4000c, 4), (2, 0x40008, 2), (1, 0x4000c, 0))),
    done('way: a bit nobody needs is wrong in a table', 'guard', flip={0x20000: 1 << 7}),
    window(1, 'stale: the L2 keeps what it once read', l2='keeps'),
    window(2, 'write: the first store does not arrive', lost={1}),
    window(4, 'write: the second store does not arrive', lost={2}),
    window(3, 'write: the flush never ends', never={('fb_flush', 3)}),
    window(3, 'write: the CPU does not see 55 after the flush', unwritten={(3, TEST_AT)}),
    window(3, 'write: 55 never leaves the L2', unwritten={(3, TEST_AT), (0, TEST_AT)}),
    done('write: stores reach the RAM at once', l2='through'),
    # ---- the guard
    *(done(f'guard: store {n} through the window also changes the word at {at:05x}', 'guard', wild={n: {at: 0x55}}) for n, at in (
        (1, 0x00000), (1, 0x2fffc), (2, 0xffffc), (2, 0x31000), (2, 0x30008), (1, 0x10000), (2, 0x7fffc), (1, 0xc0ffc))),
    window(2, 'guard: store 1 wipes the page table entry', 'guard', wild={1: {0x40008: 0}}),
    window(4, 'guard: store 2 changes the page directory', 'guard', wild={2: {0x20004: 0x55}}),
    *(done(f'guard: the firmware changes the word at {at:05x}', 'guard', changes={at: 0x55}) for at in (0x00000, 0x10200, 0x20004, 0x30004, 0x3fffc, 0x40010, 0x80000, 0xffffc)),
    done('guard: a page changes when the rail goes off', 'guard', off_ram=dict.fromkeys(range(0x9a000, 0x9b000, 4), 0)),
    # ---- 庚: the graphics unit
    unit('it did not come on', 0, at_on=dict(mc_enable=EN_OPEN)),
    *(unit(f'{n} did not come on', at_on=dict(mc_enable=EN_ALL & ~(1 << bit))) for n, bit in (('blg', 27), ('perfmon', 28))),
    unit('one unit too many is on', at_on=dict(mc_enable=EN_ALL | 1 << 13)),
    unit('mc_enable reads as an error', 0, at_on=dict(mc_enable=0xbadf3000)),
    unit('access does not take', ignore=['gr_gpfifo_ctl']),
    unit('only half of the access takes', mask=dict(gr_gpfifo_ctl=0x00010000)),
    unit('access reads back with a bit too many', extra=dict(gr_gpfifo_ctl=0x100)),
    *(unit(f'{n} reads {x:08x}', int(n not in ('gr_status', 'gr_engine_status')), at_on={n: x}) for n in ON_WORDS for x in ERRORS),
    *(unit(f'{n} is up', **comes_up('on', n)) for n in FLAGS),
    unit('an MMU fault', up_on=dict(fifo_intr_0=MMU_FAULT, mmu_fault_id=1)),
    unit('it does not answer, and each access takes long', 0, at_on=dict(mc_enable=EN_OPEN), slow=SLOW),
    done('graphics: busy when it comes on, for a while', busy=dict(graphics=100)),
    done('graphics: the words that are only recorded are odd', words=dict(gr_status=0xfeffffff, gr_intr=0xffff0000, gr_exception=0x7fffffff)),
    done('graphics: fifo_bar1_base does not read back', nth=nth('N1', 'fifo_bar1_base', 1, 0)),
    # ---- 辛: the clocks and the reset
    *(ready(made, f'the request of {label} is never granted', 'power_mode', never={('power', n)}) for label, made, n in (('A3', 3, 1), ('A6', 6, 2))),
    ready(3, 'the request is granted one load too late', 'power_mode', busy=dict(power=LONG)),
    done('prepare: both requests are granted at the last allowed load', busy=dict(power=LONG - 1)),
    *(ready(made, f'the request of {label} reads {x:08x}', 'power_mode', nth=nth(label, 'gr_fe_pwr_mode', 1, x))
      for label, made in (('A3', 3), ('A6', 6)) for x in (*ERRORS, 0xbad0fb01)),
    *(ready(5, f'the reset reads {x:08x} after {label}', nth=nth(label, 'fecs_ctxsw_reset_ctl', 1, x)) for label in ('A4', 'A5') for x in ERRORS),
    done('prepare: the reset shows other bits', extra=dict(fecs_ctxsw_reset_ctl=0x100)),
    done('prepare: the reset does not read back', mask=dict(fecs_ctxsw_reset_ctl=0)),
    # ---- 辛: the list
    *(ready(7, f'{n} is up before the list', nth=nth('A7', n, 1, 8)) for n in TRIO),
    *(ready(7 + n, f'store {n} of the list is refused', 'list', raises={('list', n)}) for n in (1, 2, 16, 85, 169, 170)),
    ready(8, 'store 1 of the list is refused, and that takes long', 'list', raises={('list', 1)}, slow=SLOW),
    *(ready(7 + k, f'{n} is up after store {k} of the list', 'list', nth=nth(f'A8.{k - 1}', n, 1, 1)) for k, n in ((3, 'bus_intr_0'), (99, 'save_0'), (170, 'save_1'))),
    # ---- 辛: cleared, idle, large enough
    *(ready(MADE, f'the {what} is never cleared', never={(what, 1)}) for what in ('fecs data', 'fecs program', 'gpccs data', 'gpccs program')),
    *(ready(MADE, f'the {what} is cleared one round too late', busy={what: LONG}) for what in ('fecs data', 'fecs program', 'gpccs data', 'gpccs program')),
    *(done(f'prepare: the {what} is cleared in the last allowed round', busy={what: LONG - 1}) for what in ('fecs data', 'fecs program', 'gpccs data', 'gpccs program')),
    *(ready(MADE, f'{n} reads {x:08x} while it is cleared', nth=nth(LAST, n, 1, x)) for n in CLEAR_WORDS for x in (*ERRORS, 0xbad00000)),
    ready(MADE, 'never idle', quiet=0, never={('graphics', 1)}),
    ready(MADE, 'a context switch never ends', quiet=0, never={('switch', 1)}),
    done('prepare: idle in the last allowed round', busy=dict(graphics=LONG)),                                 # one load before the wait
    ready(MADE, 'idle one round too late', busy=dict(graphics=LONG + 1)),
    done('prepare: the context switch ends in the last allowed round', busy=dict(switch=LONG - 1)),
    ready(MADE, 'the context switch ends one round too late', busy=dict(switch=LONG)),
    *(ready(MADE, f'{n} reads {x:08x} in the wait for idle', nth=nth(LAST, n, 1, x)) for n in QUIET_WORDS for x in ERRORS),
    done('prepare: the unit shows up as on only in the fourth round', nth={k: w for n in range(1, 4) for k, w in nth(LAST, 'mc_enable', n, EN_OPEN).items()}),
    ready(MADE, 'room for 59 blocks in FECS', words=dict(fecs_cfg=0x0030203b)),
    ready(MADE, 'room for 31 blocks in GPCCS', words=dict(gpc0_cfg=0x0020101f)),
    ready(MADE, 'no room at all', words=dict(fecs_cfg=0x00302000, gpc0_cfg=0x00201000)),
    *(ready(MADE, f'the size of {n} reads {x:08x}', nth=nth(LAST, n, 1, x)) for n in SIZE_WORDS[:2] for x in (0xbadf3040, 0xffffffff)),
    done('prepare: the sizes that are only recorded read as errors', nth={**nth(LAST, 'fecs_falcon_hwcfg', 1, 0xffffffff), **nth(LAST, 'gpc0_hwcfg', 1, 0xbadf3000)}),
    *(ready(MADE, f'{n} is up before the firmware', nth=nth(LAST, n, 1 + (n in TRIO), 0x10)) for n in FLAGS),
    ready(MADE, 'an MMU fault', up_listed=dict(fifo_intr_0=MMU_FAULT, mmu_fault_id=1)),
    *(done(f'prepare: room for {fecs} blocks in FECS and {gpccs} in GPCCS', rooms=(min(gpccs, 33), min(fecs, 61)), words=dict(
        fecs_cfg=0x00302000 | fecs, gpc0_cfg=0x00201000 | gpccs)) for fecs, gpccs in ((60, 32), (61, 32), (60, 33), (61, 33), (128, 64), (255, 255))),
    # ---- 壬: the ports
    *(firmware(f'store {n} of {label} is refused', 'port', seen_after(label, n), raises={(f'store {NAME[PORT_DATA[k]]}', n)}) for k, label, n in (
        (0, 'D1', 1), (0, 'D1', 16), (0, 'D1', 17), (0, 'D1', 449), (1, 'D2', 1), (1, 'D2', 479), (2, 'D3', 1), (2, 'D3', 65), (2, 'D3', 2048), (3, 'D4', 2000))),
    firmware('the very last store is refused', 'port', read=(), raises={('store fecs_imemd', 3904)}),
    *(firmware(f'load {n} from port {port} is refused', 'port', read=READ_ORDER[:READ_ORDER.index(port) + 1], raises={(f'load {NAME[PORT_DATA[port]]}', n)}) for port, n in (
        (4, 1), (4, 16), (4, 449), (1, 20), (5, 1), (5, 2048), (3, 1), (3, 3904))),
    firmware('a load is refused when GPCCS is read again', 'port', read=(*READ_ORDER, 0), reads=dict(gpc0_dmemd='zeros'), raises={('load gpccs_dmemd', 40)}),
    firmware('a load is refused when the program of GPCCS is read again', 'port', read=(*READ_ORDER, 2), reads=dict(gpc0_imemd='ones'), raises={('load gpccs_imemd', 2048)}),
    *(firmware(f'the ports at {first:06x} do not answer, and each access takes long', 'port', stored, read, dead=(first, first + size), slow=SLOW) for first, size, stored, read in (
        (0x41a1c0, 8, seen_after('D1', 1), ()), (0x4091c0, 8, seen_after('D2', 1), ()), (0x41a180, 12, seen_after('D3', 1), ()), (0x409180, 12, seen_after('D4', 1), ()),
        (0x5021c0, 8, None, (4,)), (0x502180, 12, None, (4, 1, 5)))),
    # ---- 壬: what comes back
    *(firmware(f'all ports give {how}', 'way', read=(*READ_ORDER, 0, 2), reads=dict.fromkeys(PORTS, how)) for how in ('zeros', 'ones', 'error', 'stuck', 'before', 'behind')),
    firmware('all ports give other words', 'partial', read=(*READ_ORDER, 0, 2), reads=dict.fromkeys(PORTS, 'other')),
    firmware('nothing arrives', 'partial', read=(*READ_ORDER, 0, 2), lost_from={(who, kind): 0 for who in ('fecs', 'gpccs') for kind in ('dmem', 'imem')}),
    firmware('nothing arrives, and the memories are zero', 'way', read=(*READ_ORDER, 0, 2), there=0,
             lost_from={(who, kind): 0 for who in ('fecs', 'gpccs') for kind in ('dmem', 'imem')}),
    done('firmware: the memories are zero at first', there=0),
    firmware('nothing arrives in GPCCS', 'gpccs', read=(*READ_ORDER, 0, 2), lost_from={('gpccs', 'dmem'): 0, ('gpccs', 'imem'): 0}),
    *(firmware(f'both ways to GPCCS give {how}', 'gpccs', read=(*READ_ORDER, 0, 2), reads=dict.fromkeys(GPCCS_PORTS + GPC0_PORTS, how)) for how in ('zeros', 'error', 'other')),
    *(done(f'firmware: GPCCS gives {how} by its own address, but is right by the other', read=(*READ_ORDER, 0, 2), reads=dict.fromkeys(GPC0_PORTS, how))
      for how in ('zeros', 'ones', 'error', 'stuck', 'before', 'behind', 'other')),
    *(done(f'firmware: only {name} gives errors', read=(*READ_ORDER, again), reads={name: 'error'}) for name, again in (('gpc0_dmemd', 0), ('gpc0_imemd', 2))),
    *(firmware(f'only {name} gives zeros', 'partial', reads={name: 'zeros'}) for name in FECS_PORTS),
    *(firmware(f'only the {kind} of GPCCS gives zeros', 'partial', read=(*READ_ORDER, again), reads={f'gpc0_{kind}d': 'zeros', f'gpccs_{kind}d': 'zeros'})
      for kind, again in (('dmem', 0), ('imem', 2))),
    *(firmware(f'word {n} of the {kind} of {who} is wrong', 'partial', read=READ_ORDER if who == 'fecs' else (*READ_ORDER, 0 if kind == 'dmem' else 2),
               wrong_at={(who, kind, n): bits}) for who, kind, n, bits in (
        ('gpccs', 'dmem', 0, 1), ('gpccs', 'dmem', 448, 1 << 31), ('fecs', 'dmem', 0, 1 << 5), ('fecs', 'dmem', 478, 1), ('gpccs', 'imem', 0, 1), ('gpccs', 'imem', 2014, 1 << 9),
        ('gpccs', 'imem', 2015, 1), ('gpccs', 'imem', 2047, 1 << 31), ('fecs', 'imem', 0, 1), ('fecs', 'imem', 3813, 1 << 12), ('fecs', 'imem', 3814, 1 << 4), ('fecs', 'imem', 3840, 1), ('fecs', 'imem', 3903, 1))),
    *(firmware(f'from word {n} on nothing arrives in the {kind} of {who}', 'partial', read=READ_ORDER if who == 'fecs' else (*READ_ORDER, 0 if kind == 'dmem' else 2),
               lost_from={(who, kind): n}) for who, kind, n in (('gpccs', 'dmem', 256), ('fecs', 'dmem', 1), ('gpccs', 'imem', 1024), ('fecs', 'imem', 3840))),
    # ---- 壬: the mailbox
    firmware('the mailbox cannot be cleared', 'mailbox', said=1, ignore=['box_clear']),
    *(firmware(f'the mailbox reads {x:08x} after V1', 'mailbox', said=1, nth=nth('V1', 'fecs_box_0', 1, x)) for x in (1, 0x80000000, *ERRORS)),
    *(firmware(f'{n} is up before the start', 'mailbox', said=1, nth=nth('V1', n, 1, 0x10)) for n in FLAGS),
    done('firmware: the mailbox is empty already', words=dict(fecs_box_0=0)),
    # ---- 癸: started. SHORT ends the wait at once, so that not each of these has to go through all looks
    mute('FECS stops at once', 'halted', halts=dict(fecs='started')),
    mute('both processors stop at once', 'halted', halts=dict(fecs='started', gpccs='started'), **SHORT),
    mute('FECS stops, as only the second look shows', 'halted', nth={**SHORT['nth'], **nth('V5', 'fecs_cpuctl', 2, HALTED)}),
    mute('it goes on without a word', never={('ready', 1)}),
    mute('it waits for GPCCS, which has stopped', halts=dict(gpccs='started'), never={('ready', 1)}),
    mute('"ready" comes one look too late', busy=dict(ready=BOX_LOOKS)),
    mute('the graphics unit stays busy', 'other', quiet=0, never={('graphics2', 1)}, **SHORT),
    *(mute(f'the mailbox shows {x:08x}', 'other', says=dict(ready=x)) for x in (2, 0x80000001, *ERRORS)),
    *(mute(f'cpuctl reads {x:08x}', 'other', at_started=dict(fecs_cpuctl=x, gpc0_cpuctl=x), **SHORT) for x in (*ERRORS, 0xbadf3010)),
    mute('a new error record of the memory controller', 'memory', mc_words=((0x200, 0, 0), (0x240, 0x00010058, 0x00001000)), **SHORT),
    mute('the firmware changes a word', 'guard', off_ram={0x50000: 0x55}, **SHORT),
    *(mute(f'an MMU fault of unit {u:02x}', 'other', up_started=dict(fifo_intr_0=MMU_FAULT, mmu_fault_id=1 << u), **SHORT) for u in (*FAULT_UNITS, 5)),
    mute('two units with an MMU fault', 'other', up_started=dict(fifo_intr_0=MMU_FAULT, mmu_fault_id=1 << 4 | 1 << 6 | 1), **SHORT),
    *(mute(f'the fault register reads {x:08x}', 'other', up_started=dict(fifo_intr_0=MMU_FAULT), at_started=dict(mmu_fault_id=x), **SHORT) for x in (0xbadf30ff, 0xffffffff)),
    mute('the registers of FECS do not answer, and each access takes long', 'other', debug=0, bad=dict.fromkeys(MORE_WORDS[:7], 0xbadf3000), slow=SLOW, **SHORT),
    mute('the debug port does not answer, and that takes long', 'other', debug=8, bad=dict(fecs_icd_rdata=0xbadf3000), slow=SLOW, **SHORT),
    mute('hardly any register answers, and each access takes long', 'other', debug=0, slow=SLOW, **SHORT, bad=dict.fromkeys(
        ['fecs_cpuctl', 'gpc0_cpuctl', 'fecs_error', 'fecs_intr', 'fecs_current_ctx', 'fecs_new_ctx', *(f'gpc0_box_{i}' for i in range(8))], 0xbadf3000)),
    done('waits: all looks at the mailbox are needed', busy=dict(ready=40000, answer1=30000, answer2=20000, answer3=9999)),
    done('waits: "ready" comes with the last look', busy=dict(ready=BOX_LOOKS - 1, answer1=0, answer2=0, answer3=0)),
    # ---- ready, but
    *(unanswered(n, 'no answer', never={(f'answer{n}', 1)}) for n in (1, 2, 3)),
    unanswered(1, 'FECS stops after "ready"', halts=dict(fecs='ready')),
    unanswered(1, '"ready" has used up the looks', busy=dict(ready=BOX_LOOKS - 1, answer1=1)),
    unanswered(3, 'the answer comes one look too late', busy=dict(ready=40000, answer1=30000, answer2=20000, answer3=10000)),
    *(unanswered(n, f'the mailbox reads {x:08x}', says={f'answer{n}': x}) for n in (1, 2, 3) for x in ERRORS),
    unanswered(2, 'a new error record of the memory controller', 'memory', says=dict(answer2=0xffffffff), mc_words=((0, 0, 0), (0x40, 0x59, 0xf4030000))),
    unanswered(2, 'the graphics unit stays busy', quiet=0, says=dict(answer2=0xffffffff), never={('switch2', 1)}),
    # ---- all answered, but
    *(done(f'answer: number {n} is the 1 of "ready"', 'answer', says={f'answer{n}': 1}) for n in (1, 2, 3)),
    done('answer: other numbers', says=dict(answer1=2, answer2=0xfffffffe, answer3=0x80000000)),
    *(done(f'flag: {who} has stopped with the last answer', 'flag', halts={who: 'answered'}) for who in ('fecs', 'gpccs')),
    done('flag: GPCCS has stopped before "ready"', 'flag', halts=dict(gpccs='started')),
    *(done(f'flag: {n} is {x:08x} at look {k}', 'flag', nth=nth('X9', n, k, x)) for k in (1, 2) for n, x in (
        *((n, x) for n in ('fecs_cpuctl', 'gpc0_cpuctl') for x in (HALTED, *ERRORS)), *(('fecs_error', x) for x in (1 << 16, 1 << 19, *ERRORS)),
        ('gr_intr', 1), *(('gr_intr', x) for x in ERRORS))),
    *(done(f'flag: {n} is {x:08x}', 'flag', nth=nth('X9', n, 1, x)) for n, x in (('fecs_intr', 1), ('fecs_intr', 1 << 31), *(('fecs_intr', x) for x in ERRORS), ('gr_intr_en', 0xbadf3000))),
    done('flag: FECS complains, but not of these', nth={**nth('X9', 'fecs_error', 1, 0x0010ffff), **nth('X9', 'fecs_error', 2, 0x4ff0ffff)}),
    done('flag: all interrupts are enabled, and none is up', nth=nth('X9', 'gr_intr_en', 1, 0xffffffff)),
    done('flag: all interrupts are enabled, and the last one is up', 'flag', nth={**nth('X9', 'gr_intr_en', 1, 0xffffffff), **nth('X9', 'gr_intr', 1, 1 << 31)}),
    done('flag: an interrupt that is not enabled', mask=dict(gr_intr_en=0xffefffff), at_answered=dict(gr_intr=1 << 20)),
    done('flag: an interrupt that is enabled', 'flag', mask=dict(gr_intr_en=1 << 20), at_answered=dict(gr_intr=1 << 20)),
    done('flag: the words that are only recorded are odd', at_answered=dict.fromkeys(['gr_exception', 'fecs_current_ctx', 'fecs_new_ctx', *(f'gpc0_box_{i}' for i in range(8))], 0xffffffff)),
    *(done(f'flag: {n} is up with the last answer', 'flag', **comes_up('answered', n)) for n in FLAGS),
    *(done(f'flag: {n} comes up after 10 ms', 'flag', late={n: 0x10}) for n in FLAGS),
    *(done(f'flag: an MMU fault of unit {u:02x} with the last answer', 'flag', up_answered=dict(fifo_intr_0=MMU_FAULT, mmu_fault_id=1 << u)) for u in (*FAULT_UNITS, 5)),
    done('flag: an MMU fault comes up after 10 ms', 'flag', late=dict(fifo_intr_0=MMU_FAULT), words=dict(mmu_fault_id=1 << 6)),
    done('flag: an MMU fault at the first look only', 'flag', nth=nth('X9', 'fifo_intr_0', 1, MMU_FAULT), words=dict(mmu_fault_id=1 << 6)),
    done('flag: the sum of the flags reads as an error at the first look', 'flag', nth=nth('X9', 'fifo_intr_0', 1, 0xbadf3000)),
    done('flag: the sum of the flags reads ones at the first look', 'flag', nth=nth('X9', 'fifo_intr_0', 1, 0xffffffff)),
    done('flag: the graphics unit goes off with the last answer', 'flag', quiet=0, at_answered=dict(mc_enable=EN_OPEN)),
    done('flag: the registers of both processors do not answer, and each access takes long', 'flag', slow=SLOW,
         bad=dict.fromkeys(['fecs_cpuctl', 'gpc0_cpuctl', 'fecs_error', *(f'fecs_box_{i}' for i in range(1, 8)), *(f'gpc0_box_{i}' for i in range(8))], 0xbadf3000)),
    # ---- the memory controller
    done('memory controller: a new error by the GPU', 'memory', mc_words=((0x200, 0, 0), (0x240, 0x00010059, 0xf4030000))),
    done('memory controller: another error by the GPU', 'memory', mc_words=((0x40, 0x58, 0x1000), (0x40, 0x58, 0x2000))),
    done('memory controller: an error of another kind', 'memory', mc_words=((0, 0, 0), (0x1000, 0, 0))),
    done('memory controller: an old error, nothing new', mc_words=((0x40, 0x00010059, 0xf4030000),) * 2),
    done('memory controller: a new error by someone else', mc_words=((0, 0, 0), (0x40, 0x16, 0x1000))),
    done('memory controller: only arbitration is new', mc_words=((0, 0, 0), (0x200, 0, 0))),
    # ---- the way back
    done('graphics off: never idle', 'busy', quiet=0, never={('graphics2', 1)}),
    done('graphics off: a context switch never ends', 'busy', quiet=0, never={('switch2', 1)}),
    done('graphics off: idle in the last allowed round', busy=dict(graphics2=LONG - 1, switch2=LONG - 1)),
    done('graphics off: one round too late', 'busy', quiet=0, busy=dict(graphics2=LONG)),
    *(done(f'graphics off: {n} reads {x:08x}', 'busy', quiet=0, nth=nth('X9', n, 1, x)) for n in QUIET_WORDS for x in ERRORS),
    done('graphics off: the unit shows up as on only in the fourth round', nth={k: w for n in range(1, 4) for k, w in nth('X9', 'mc_enable', n, EN_OPEN).items()}),
    done('close: the L2 is never written back', 'close', never={('elpg', 1)}),
    done('close: the L2 one load too late', 'close', busy=dict(elpg=LIMIT['elpg'])),
    done('close: the L2 reads as an error', 'close', bad=dict(ltc0_g_elpg=0xbadf3000)),
    done('close: the L2 is through, but its register reads as an error', 'close', at_answered=dict(ltc0_g_elpg=0xbad00000), l2='through'),
    done('hold: the memory controller needs three rounds', drains_after=1300),
    done('hold: at the last allowed try', drains_after=HOLD_ROUNDS * 600 - 6),
    done('hold: one load too late', 'hold', drains_after=HOLD_ROUNDS * 600 - 5),
    done('hold: never', 'hold', stat='never at the end'),
    done('end: a clock enable word differs', 'power', restored=0, enable_word_moves=True),
    # ---- registers that do not read back
    done('back: access timeout did not take', 'word', ignore=['timer_pri_timeout']),
    done('back: PFIFO off reads otherwise', 'word', nth=nth('F1', 'mc_enable', 1, EN_FIFO)),
    done('back: PFIFO on reads as an error once', 'word', nth=nth('F2', 'mc_enable', 1, 0xbadf3000)),
    done('back: M1 reads otherwise', 'word', nth=nth('M1', 'mc_enable', 1, EN_FOUND)),
    done('back: P1 reads otherwise', 'word', nth=nth('P1', 'mc_enable', 1, EN_ALL)),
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
        self.firmware = [a for a, _, n in rows if n == FIRMWARE_SYMBOL]
        need(len(self.firmware) == 1, f'{FIRMWARE_SYMBOL}: {len(self.firmware)} definitions')
        self.firmware = self.firmware[0]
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
   The calls that compare the block of RAM, one for each word that differs: while "compare" is set they are only written down, and done
   here if the routine is not to run itself. And the calls that sum up the firmware: they are counted as long as each takes the next word.
   And the accesses of "script", which the model has said beforehand, "ahead" of them: each must be the next one, made by gpu-graphics.c.
   Everything else is for Python, which then puts into the model what has passed (Run.catch_up). */
enum { WAIT, LOAD, STORE, CALLS = 8192 };
struct access { uint32_t kind, pc, what, answer; };
struct quick {
	int (*reg_read)(void *, int, void *), (*reg_write)(void *, int, const void *);
	void (*code)(void *, uint64_t, uint32_t, void *);
	const uint32_t *ram, *want;
	const struct access *script;
	struct access round[8];
	uint32_t length, at, left, passed, r0, r1, lr, pc, words, itself, compare, calls, summed, ahead, done, first, end, called[CALLS];
};
struct page {
	struct quick *quick;
	uint64_t (*load)(void *, uint64_t, unsigned, void *);
	void (*store)(void *, uint64_t, unsigned, uint64_t, void *);
	uint32_t address;
};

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

/* The first instruction of udelay(). It goes back at once. */
void entry(void *uc, uint64_t pc, uint32_t size, struct quick *q)
{
	uint32_t r0 = 0, lr = 0;

	q->reg_read(uc, q->r0, &r0);
	if (again(q, WAIT, pc, r0)) {
		q->reg_read(uc, q->lr, &lr);
		q->reg_write(uc, q->pc, &lr);
	} else
		q->code(uc, pc, size, 0);
}

/* The first instruction of mocha_firmware_sum(sum, n), which runs. */
void sums(void *uc, uint64_t pc, uint32_t size, struct quick *q)
{
	uint32_t n = 0;

	q->reg_read(uc, q->r1, &n);
	if (q->summed && n == q->summed)
		++q->summed;
	else
		q->code(uc, pc, size, 0);
}

/* The first instruction of mocha_ram_differs(from). */
void differs(void *uc, uint64_t pc, uint32_t size, struct quick *q)
{
	uint32_t at = 0, lr = 0;

	if (!q->compare || q->calls == CALLS) {
		q->code(uc, pc, size, 0);
		return;
	}
	q->reg_read(uc, q->r0, &at);
	q->called[q->calls++] = at;
	if (q->itself)
		return;
	for (at /= 4; at < q->words && q->ram[at] == q->want[at]; ++at)
		;
	at = at < q->words ? 4 * at : 4 * q->words;
	q->reg_write(uc, q->r0, &at);
	q->reg_read(uc, q->lr, &lr);
	q->reg_write(uc, q->pc, &lr);
}

static int scripted(struct quick *q, uint32_t kind, uint32_t pc, uint32_t what)
{
	return q->ahead && q->script[q->done].kind == kind && q->script[q->done].what == what && pc >= q->first && pc < q->end;
}

/* A load from one of the register pages. */
uint64_t load(void *uc, uint64_t off, unsigned size, struct page *page)
{
	struct quick *q = page->quick;
	uint32_t pc = 0, answer = q->round[q->at].answer;

	q->reg_read(uc, q->pc, &pc);
	if (size == 4 && scripted(q, LOAD, pc, page->address + off)) {
		--q->ahead;
		return q->script[q->done++].answer;
	}
	return size == 4 && again(q, LOAD, pc, page->address + off) ? answer : page->load(uc, off, size, 0);
}

/* A store to one of them. */
void store(void *uc, uint64_t off, unsigned size, uint64_t value, struct page *page)
{
	struct quick *q = page->quick;
	uint32_t pc = 0;

	q->reg_read(uc, q->pc, &pc);
	if (size == 4 && scripted(q, STORE, pc, page->address + off) && q->script[q->done].answer == value) {
		--q->ahead;
		++q->done;
	} else
		page->store(uc, off, size, value, 0);
}
'''


class To(ctypes.Structure):
    _fields_ = [(n, ctypes.c_void_p) for n in ('reg_read', 'code', 'seen', 'times')] + [(n, ctypes.c_uint32) for n in ('first', 'cpsr')]


class Access(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint32) for n in ('kind', 'pc', 'what', 'answer')]


class Quick(ctypes.Structure):
    _fields_ = [(n, ctypes.c_void_p) for n in ('reg_read', 'reg_write', 'code', 'ram', 'filled', 'script')] + [('round', Access * 8)] + \
               [(n, ctypes.c_uint32) for n in ('length', 'at', 'left', 'passed', 'r0', 'r1', 'lr', 'pc', 'words', 'itself', 'compare', 'calls', 'summed',
                                               'ahead', 'done', 'first', 'end')] + [('called', ctypes.c_uint32 * 8192)]


class Page(ctypes.Structure):
    _fields_ = [('quick', ctypes.c_void_p), ('load', ctypes.c_void_p), ('store', ctypes.c_void_p), ('address', ctypes.c_uint32)]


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
                           r0=arm.UC_ARM_REG_R0, r1=arm.UC_ARM_REG_R1, lr=arm.UC_ARM_REG_LR, pc=arm.UC_ARM_REG_PC,
                           words=BLOCK_SIZE // 4, itself=loops)
        self.pages = []
        for page in PAGES:
            load = binding.uccallback(m, binding.MMIO_READ_CFUNC)(lambda m, off, size, _, page=page: self.run.mmio_read(m, off, size, page))
            store = binding.uccallback(m, binding.MMIO_WRITE_CFUNC)(lambda m, off, size, value, _, page=page: self.run.mmio_write(m, off, size, value, page))
            self.python += load, store
            self.pages.append(Page(pointer(ctypes.byref(self.quick)), pointer(load), pointer(store), page))
            mine = pointer(ctypes.byref(self.pages[-1]))
            need(uclib.uc_mmio_map(m._uch, page, 0x1000, pointer(helpers().load), mine, pointer(helpers().store), mine) == 0, 'uc_mmio_map')
        self.soc = linked.pcs(SOC_FUNCTIONS, exact=True)
        self.quick.first, self.quick.end = min(self.soc), max(self.soc) + 4
        need(self.quick.end - self.quick.first == 4 * len(self.soc), 'something else stands among the routines of gpu-graphics.c')
        inside = self.soc | linked.pcs(PROBE_FUNCTIONS, exact=False)
        self.stubs = {linked.addr(n): 'stub_' + n for n in (*STUBS, *(() if loops else RAM_LOOPS))}
        self.ram_entries = {linked.addr(n): n.removeprefix('mocha_ram_') for n in RAM_FUNCTIONS}
        # Every instruction that is not the probe's own stops the run, unless a stub stands there; and the entries of the four routines
        # for the block are looked at. Those that run ten thousand times have a hook in C.
        waiting = {linked.addr('udelay'): 'entry', linked.addr('mocha_firmware_sum'): 'sums', linked.addr('mocha_ram_differs'): 'differs'}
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
        self.given = None                  # what the model has said about the next accesses
        self.key = loops, id(seen)
        if self.key not in linked.engines:
            linked.engines[self.key] = Engine(linked, seen, loops)
        self.engine = linked.engines[self.key]
        self.m, self.soc = self.engine.m, self.engine.soc

    def image(self, wrong):
        """The firmware of this scenario: other bits in some words of the image, or back as it was."""
        for n, bits in self.sc.get('image', {}).items():
            at = self.l.firmware + 4 * n
            self.m.mem_write(at, struct.pack('<I', self.l.word(at) ^ bits * wrong))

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
        self.image(1)
        try:
            self.m.emu_start(self.l.addr(PROBE), SENTINEL, timeout=60 * 1000000)      # us; no scenario takes 5 s
            good = self.done
        except self.uc.UcError as exc:
            self.faults.append(f'unicorn: {exc} at 0x{self.m.reg_read(self.arm.UC_ARM_REG_PC):08x}')
        finally:
            self.catch_up()
            self.image(0)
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
            self.b.many([('ram', 'differs', at) for at in quick.called[:quick.calls]])
            self.now.append(None)
            quick.calls = 0
        if self.given:
            given, n, self.given, quick.ahead, quick.done = self.given, quick.done, None, 0, 0
            self.b.follow(given, n)
            self.now.append(None)
        if quick.summed:
            if quick.summed != len(NETB) // 4 and not self.faults:
                self.fault(f'only {quick.summed} words of the firmware were summed up')
            quick.summed = 0
        if quick.length:
            (rounds, more), quick.length, quick.left, quick.passed, quick.at = divmod(quick.passed, quick.length), 0, 0, 0, 0
            self.b.repeat(before, rounds)
            for access in before[:more]:                                 # a round that goes on in another way
                self.now.append(access)
                need(self.b.load(access[2] - BOOT0) == access[3], 'quiet()')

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
        self.b.ram_use('differs', self.reg(0))
        self.comparing()
        self.ret(next(differing(self.b.ram, self.reg(0) & ~3), BLOCK_SIZE))

    def entered(self, m, pc):
        """udelay(), mocha_firmware_sum() or mocha_ram_differs(), if C did not answer it."""
        if pc == self.l.addr('mocha_firmware_sum'):
            return self.sum_entry()
        return self.ram_entry(m, pc) if pc in self.engine.ram_entries else self.outside(m, pc)

    def sum_entry(self):
        """The first word of the firmware is taken into the sum. C counts the others."""
        self.catch_up()
        self.now.append(None)
        if self.reg(1):
            return self.fault(f'word {self.reg(1)} of the firmware is summed up out of turn')
        self.b.sums()
        self.engine.quick.summed = 1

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
        self.now.append(None)
        self.b.ram_use(what, 0 if what == 'fill' else self.reg(0))
        if what == 'differs':
            self.comparing()

    def mmio_read(self, m, off, size, page):
        self.catch_up()
        address, pc = page + off, self.value(self.arm.UC_ARM_REG_PC)
        if pc not in self.soc:
            self.fault('register read outside gpu-graphics.c')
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
        address, pc = page + off, self.value(self.arm.UC_ARM_REG_PC)
        if pc not in self.soc:
            self.fault('register write outside gpu-graphics.c')
        if size == 4 and address in STORED:
            self.b.poke(address - BOOT0, value)
            if address - BOOT0 in PORT_BY_CONTROL:
                self.given = self.b.part(address - BOOT0)
                if self.given:
                    quick = self.engine.quick
                    quick.script, quick.ahead, quick.done = ctypes.addressof(self.given.script), len(self.given.script), 0
            return None
        if size == 4 and address in (MC_CTRL, RST_SET, RST_CLR, CLAMP, PLLP_OUTC):
            return self.b.write(address, value)
        who = self.l.function_at(pc)
        self.fault(f'unexpected write by {who}' + ('' if who in PORT_FUNCTIONS else f': 0x{address:08x}/{size}={value:#x}'))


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

    def polled(first, name, us, total, gave_up, what):
        """Loads of one register, right after access first: us apart, and at least total before giving up."""
        start, wanted = bisect.bisect_right(acts, first), ('g', OFF[name])
        run = acts[start:next((k for k in range(start, len(acts)) if log[acts[k]] != wanted), len(acts))]
        all_apart(run, us, what)
        need(run and (not gave_up or when[after(run[-1])] - when[first] >= total), f'{what}: gave up early')
        return run[-1]

    def stock_wait(first, name, slot, limit):
        """The same for a wait of the stock code: at least its shorter pause, and its number of loads before giving up."""
        need(STOCK_MEMORY['longest_waits'][limit]['pause_us'][0] == PAUSE, 'stock pause')
        return polled(first, name, PAUSE, PAUSE * LIMIT[limit], v[slot + '_LOADS'] == LIMIT[limit], slot)

    def new_wait(first, name, slot):
        """The same for a wait that is not as long as in the stock code: 250 ms, by README.md."""
        return polled(first, name, PAUSE, 250000, v[slot] == NEW_LOADS, slot)

    def rounds(run, names, gave_up, what):
        """The same for a wait that loads several registers in each round. run: the loads of the last of them."""
        need(all(log[i - k][0] == 'g' for i in run for k in range(len(names))), f'{what}: a pause within a round')
        all_apart(run, PAUSE, what)
        need(run and (not gave_up or when[after(run[-1])] - when[run[0]] >= 250000), f'{what}: gave up early')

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
        a, b_ = g('mc_intr_0')[-2:]
        apart(a + len(FLAGS) - 1, b_, 10000, 'second reading of the flags')
    if phase >= 8:
        both_ways(stores_and_waits(STOCK_MEMORY['accesses'])[:4], gw('mc_enable', EN_FIFO)[1], gw('mc_enable', EN_OPEN)[0], 'units')
    for i, slot in zip(gw('flush_fb_flush', 1), ('M5', 'M6', 'B_FLUSH')):
        stock_wait(i, 'flush_fb_flush', slot, 'fb_flush')
    if phase >= 9:
        stock_wait(gw('ltcs_g_elpg', 1)[0], 'ltc0_g_elpg', 'L1', 'elpg')
    if phase >= 10:
        last = stock_wait(gw('flush_l2_system_invalidate', 1)[0], 'flush_l2_system_invalidate', 'M7', 'l2_system_invalidate')
        if v['SPACE_LOADS'] != NOT_READ:
            stock_wait(last, 'fb_mmu_ctrl', 'SPACE', 'space')
        if v['M9_LOADS'] != NOT_READ:
            stock_wait(gw('fb_mmu_invalidate', OPEN[8][3])[0], 'fb_mmu_ctrl', 'M9', 'empty')
    stock = STOCK['accesses']
    if phase >= 13:
        both_ways([a for a in stores_and_waits(stock) if a['part'] == 'prepare'][:4], gw('mc_enable', EN_OPEN)[1], gw('mc_enable', EN_ALL)[0], 'graphics unit')
        idle_rounds = g('gr_engine_status')[1:]                          # the first load belongs to the look after P3
        before = min(v['CALM_ROUNDS'] + 1, NEW_LOADS) if v['CALM_ROUNDS'] != NOT_READ else 0
        if before:
            rounds(idle_rounds[:before], QUIET_WORDS, v['CALM_ROUNDS'] == NEW_LOADS, 'idle before the firmware')
        rounds(idle_rounds[before:], QUIET_WORDS, v['QUIET_ROUNDS'] == NEW_LOADS, 'idle before Q1')
    if phase >= 14:
        store = lambda label: gw(NAME[NEW[label][0]], NEW[label][2])[0]
        for label in ('A3', 'A6'):
            if v[label + '_LOADS'] != NOT_READ:
                new_wait(store(label), 'gr_fe_pwr_mode', label + '_LOADS')
        if v['A4_reset_ctl'] != NOT_READ:
            pauses = [stock[k + 2]['us'] for k, a in enumerate(stock) if a.get('label') in ('A4', 'A5')]
            for label, us in zip(('A4', 'A5'), pauses):
                back = after(store(label))
                apart(back, after(back), us, label)
        if v['CLEAR_ROUNDS'] != NOT_READ:
            rounds(g('gpccs_dmactl'), CLEAR_WORDS, v['CLEAR_ROUNDS'] == NEW_LOADS, 'clearing')
    if phase >= 16:
        asked = [store('V5')] + [store(label) for label, n in (('X3', 1), ('X6', 2), ('X9', 3)) if v[f'SAID{n}'] != NOT_READ]
        ends = [polled(i, 'fecs_box_0', PAUSE, 0, False, 'mailbox') for i in asked]
        need(phase == 18 or silent(v[f'SAID{len(asked) - 1}']) or when[ends[-1]] - when[asked[0]] >= PAUSE * (BOX_LOOKS - 1), 'mailbox: gave up early')
        need(sum(when[end] - when[i] for i, end in zip(asked, ends)) <= PAUSE * BOX_LOOKS, 'mailbox: waited for more than 2 s')
    need(b.longest < SILENCE, f'nothing new on the screen for {b.longest} us')


def key_of(v):
    """What whole() needs to say which stores a run with these printed values has made."""
    phase, there = v['PHASE'], lambda name: v[name] != NOT_READ
    opened = {8: 2, 9: 6 if there('M6_LOADS') else 5, 10: 9 if there('M9_LOADS') else 7}.get(phase, 9 if phase > 10 else 0)
    made, rooms, stored, read, said = 0, None, 0, (), 0
    if phase >= 14:
        made = 7 + v['A8_STORES'] if there('A8_STORES') else 6 if there('A6_LOADS') else 5 if there('A4_reset_ctl') else 3
    if phase >= 15:
        rooms, stored = rooms_of(v), v['D_STORED']
        read = tuple(n for n in (*READ_ORDER, *AGAIN.values()) if there(f'BACK{n}_WRONG'))
        said = int(there('V1_box')) if phase == 15 else 5 if phase == 16 else 8 + 3 * sum(there(f'SAID{n}') for n in (1, 2, 3))
    return (phase, v['STORES'], opened, v['STEPS'], made, rooms, stored, read, said, sum(map(there, DEBUG_NAMES)), int(v['Q_STORES'] == len(QUIET)))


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
        part = lambda entries, n: [hidden(e) for e in entries[n:n + 3]]
        if b.log != ref.log:
            n = next((i for i, (x, y) in enumerate(zip(b.log, ref.log)) if x != y), min(len(b.log), len(ref.log)))
            raise Failure(f'access {n} differs from the reference: {part(b.log, n)}, wanted {part(ref.log, n)}')
        need(b.at == ref.at, 'an access ran under another line')
        need(all(getattr(b, name) == getattr(ref, name) for name in ('when', 'us', 'loads', 'left', 'word_loads', 'vco_loads', 'looks', 'longest')),
             'the model has counted otherwise than the reference')
        need(bytes(b.ram) == bytes(ref.ram), 'the block of RAM ends otherwise than in the reference')
        need({'flip', 'bind_to', 'moved', 'wild'} & sc.keys() or not b.outside, f'the GPU looked outside the block: {b.outside[:3]}')
        need(not b.stray, f'the GPU wrote outside the block: {b.stray[:3]}')
        need(run.i2c == [('chip', BUS, CHIP, OFFSET_LEN)], f'chip lookup {run.i2c}')
        got, stage = changes(b.log), sc['stage']
        want = expected_log(v, sc, ref)
        if got != want:
            n = next((i for i, (x, y) in enumerate(zip(got, want)) if x != y), min(len(got), len(want)))
            raise Failure(f'change {n} is not in the list: {part(got, n)}, wanted {part(want, n)}')
        if stage is None:
            need(not any(e[0] in ('w', 'pw', 'gw') for e in b.log) and v['STAGE'] == v['PHASE'] == v['STORES'] == v['STEPS'] == 0,
                 'nothing may be switched on')
            need(v['RAM_BEFORE'] == (len(sc['ram_bad']) if 'ram_bad' in sc else 0 if 'image' in sc else NOT_READ), f'words that do not hold: {v["RAM_BEFORE"]}')
            need((v['FIRMWARE_SUM'] != NOT_READ) == ('image' in sc), 'the sum of the firmware')
            # a failed read is not equal to a later good one
            need(v['RESTORED'] == int('pmic_read_fails' not in sc), f'restored flag {v["RESTORED"]}')
        else:
            found = (v['STAGE'], v['RESTORED'], key_of(v))
            need(found == (stage, sc['restored'], sc['key']), f'stage, restored, key: {found}, wanted {(stage, sc["restored"], sc["key"])}')
            made = whole(key_of(v))
            need(made is not None and len(b.stores) == len(made) and
                 all(store == (off, b.kept.get(k, 0) & keep | bits) for k, (store, (off, keep, bits)) in enumerate(zip(b.stores, made))),
                 f'{len(b.stores)} GPU stores, wanted {made and len(made)}')
            need((b.state() == Board(sc).state()) == bool(sc['restored']), 'restored flag disagrees with the model')
            need(b.boot0_reads == (stage == 8), f'BOOT_0 loads {b.boot0_reads}')
            need(b.r28 == 0 and b.clamp == 1, 'rail or clamp left open')
            need(b.started == (v['PHASE'] >= 16), f'FECS was started {b.started} times')
            waits(b, v)
    except Failure as exc:
        raise Failure(f'{label}: {exc}') from None
    given = Values((n, v[n]) for n in shown(v['PHASE']))
    return dict(fixture=label, stage=v['STAGE'], restored=v['RESTORED'], phase=v['PHASE'], fifo_stores=v['STORES'], steps=v['STEPS'],
                soc_writes=sum(e[0] == 'w' for e in b.log), pmic_writes=sum(e[0] == 'pw' for e in b.log), boot0_loads=b.boot0_reads,
                gpu_loads=b.word_loads, gpu_stores=len(b.stores), window_loads=b.window_loads, window_stores=b.window_stores,
                list_stores=b.uses['list'], firmware_words=sum(b.uses[f'store {NAME[off]}'] for off in set(PORT_DATA.values())), started=b.started,
                longest_silence_us=b.longest,
                words_changed=sum(1 for _ in differing(b.ram)) if v['RAM_BEFORE'] != NOT_READ else None, result=judge(given)['kind'],
                screen_lines=len(lines), **flushes(b), sum='%08x' % checksum(given.values()))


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
    found = hashlib.sha256(marshal.dumps((run.faults, run.i2c, b.problems, b.shown, b.log, b.at, b.when, b.outside, b.stray, b.stores, sorted(b.state().items()),
                                          b.boot0_reads, b.started, b.us, b.longest, sorted(b.loads.items()), sorted(b.looks.items()), sorted(b.uses.items()),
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


# The fixed operations of gpu-graphics.c by number, from README.md and the READMEs of the steps before: (address, keep, set).
at_gpu = lambda seq: [(BOOT0 + off, keep, bits) for off, keep, bits in seq]
controls = lambda ports, what: [(PORT_CONTROL[n], 0, FORWARD[what]) for n in ports]
STORES = {
    'mocha_gpu_put': [(MC_CTRL, ~MC_GPU & 0xffffffff, MC_GPU), (MC_CTRL, ~MC_GPU & 0xffffffff, 0), (RST_SET, 0, GPU), (RST_CLR, 0, GPU),
                      (CLAMP, 0, 1), (CLAMP, 0, 0), (PLLP_OUTC, 0, PLLP_HALF), (PLLP_OUTC, 0, PLLP_FOUND)],
    'mocha_gpu_poke': at_gpu(RING + const(('gpc2clk_out', CLK_HALF), ('sel_vco', 0), ('sel_vco', 1), ('gpcpll_cfg', 0), ('gpcpll_cfg', 1),
                                          ('gpcpll_coeff', COEFF_SET)) + COUNT + bare(FIFO + OPEN[:5] + OPEN[6:] + CLOSE) + ON + QUIET +
                             new(*numbered('A', 7), *READY, 'W2', 'W3', 'X2', 'X3', 'X6', 'X9') + DEBUG[:7] + controls(range(4), 'store') +
                             controls(range(6), 'load')),
    'mocha_window_put': at_gpu([WINDOW_STORES[0][1], WINDOW_STORES[2][1]])}
LOADS = {'mocha_gpu_get': [*GET, OSC_CTRL, *MC_ERROR], 'mocha_gpu_word': [BOOT0 + off for off in TABLE],
         'mocha_window_get': [BOOT0 + off for off in WINDOWS]}
CONTENTS = [lambda a: a ^ 0x5a5a5a5a, lambda a: a ^ 0xa5a5a5a5,        # every bit is seen as 0 and as 1
            *(lambda a, p=p: p for p in (0, 0xffffffff, 0x80000100, 0xbadf3000))]
ARGUMENTS = (*range(256), *(1 << k for k in range(8, 32)), 0xffffffff)
LARGEST = max(ROOMS)                     # as many blocks as are ever stored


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
    """gpu-graphics.c alone in Unicorn: its registers log what is done to them, there is no stack, and the block of RAM has nothing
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
    """gpu-graphics.c alone: every routine with every small and some large arguments. The scenarios use only the designed numbers;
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
    calls += sweep_firmware(alone)
    need(bytes(alone.ram) == clean, 'a register routine wrote to the block')
    return calls + sweep_ram(alone)


def sweep_firmware(alone):
    """The routines that use the firmware in the image: which word goes where, for every word of it, and nothing for any other number. The
    messages name positions, not words."""
    calls = 0
    beyond = lambda end: (end, end + 1, *(n for n in ARGUMENTS if n > end))
    need(alone.linked.head[alone.linked.firmware - alone.linked.base:][:len(NETB)] == NETB, 'the firmware in the image is not the one from the stock file')

    def call(name, first, second, want, value=None, answer=None):
        nonlocal calls
        calls += 1
        alone.answer = answer or (lambda address: 0)                     # a load where none is designed is found in the log
        got, found = alone.call(name, first, second)
        said = f'{name}({"the sum so far" if name == "mocha_firmware_sum" else hex(first)}, {second:#x})'
        need(got == want, f'{said} does something else than designed: {len(got)} accesses, wanted {len(want)}')
        need(value is None or found == value, f'{said} returns another value')

    with alone.watched('mocha_firmware_sum'):
        state = 0xffffffff
        for n in range(len(NETB) // 4):
            word = NETB[4 * n:4 * n + 4]
            after = ~zlib.crc32(word, ~state & 0xffffffff) & 0xffffffff
            call('mocha_firmware_sum', state, n, [], after)
            state = after
        need(~state & 0xffffffff == PACKED_SUM, 'the sum of the firmware')
        for start in (0, 1, 1 << 31, 0x12345678):
            call('mocha_firmware_sum', start, 0, [], ~zlib.crc32(NETB[:4], ~start & 0xffffffff) & 0xffffffff)
        for n in beyond(len(NETB) // 4):
            call('mocha_firmware_sum', 0x12345678, n, [], 0)
    with alone.watched('mocha_list_put'):
        for n, (off, value) in enumerate(LIST):
            call('mocha_list_put', n, 0, [('w', BOOT0 + off, 4, value)])
        for n in beyond(len(LIST)):
            call('mocha_list_put', n, 0, [])
        for n in (0, 77, len(LIST) - 1):                                 # with another address in the image: only the graphics unit is allowed
            at, value = alone.linked.firmware + 8 * n, LIST[n][1]
            for off in (0, 0x200, 0x3ffffc, 0x420000, 0x500000, 0x800000, 0x1400100, 0x10400100, 0x80400100, 0xfffffffc, *(0x400100 + k for k in (1, 2, 3))):
                alone.m.mem_write(at, struct.pack('<I', off))
                call('mocha_list_put', n, 0, [])
            for off in (0x400100, 0x404170, 0x409504, 0x41a10c):
                alone.m.mem_write(at, struct.pack('<I', off))
                call('mocha_list_put', n, 0, [('w', BOOT0 + off, 4, value)])
            alone.m.mem_write(at, struct.pack('<I', LIST[n][0]))
        at = alone.linked.firmware + 8 * len(LIST)                       # an address of the unit right behind the list is not an entry of it
        alone.m.mem_write(at, struct.pack('<I', 0x400100))
        call('mocha_list_put', len(LIST), 0, [])
        alone.m.mem_write(at, NETB[8 * len(LIST):][:4])
    with alone.watched('mocha_port_block'):
        for port in ARGUMENTS:
            blocks = LARGEST[port - 2] if port in (2, 3) else 0
            for n in ARGUMENTS if port < 6 else (0, 1):
                call('mocha_port_block', port, n, [('w', BOOT0 + int(PART[PARTS[port]]['tag'], 16), 4, n)] if n < blocks else [])
    with alone.watched('mocha_port_put'):
        for port, label in enumerate(PARTS):
            words = stored_words(label, LARGEST)
            for n, word in enumerate(words):
                call('mocha_port_put', port, n, [('w', BOOT0 + PORT_DATA[port], 4, word)])
            for n in beyond(len(words)):
                call('mocha_port_put', port, n, [])
        for port in beyond(len(PARTS)):
            for n in (0, 1, 448):
                call('mocha_port_put', port, n, [])
    with alone.watched('mocha_port_check'):
        for port, label in PORT_PART.items():
            words, given = stored_words(label, LARGEST), len(IMAGE[label])
            places = {0, 1, 2, 63, 64, 65, *(given + d for d in range(-3, 3)), len(words) - 2, len(words) - 1, *range(5, len(words), 397)}
            for n, word in enumerate(words):
                one = [('r', BOOT0 + PORT_DATA[port], 4)]
                call('mocha_port_check', port, n, one, 0, lambda _: word)
                for found in () if n not in places else (
                        0, 0xffffffff, 0xbad00000, 0xbadfffff, 0xbacfffff, 0xbae00000, 0xfffffffe, words[0], words[max(n - 1, 0)], words[min(n + 1, len(words) - 1)],
                        *(word ^ 1 << bit for bit in (0, 15, 31))):
                    call('mocha_port_check', port, n, one, 0 if found == word else wrong_how(found, words, n), lambda _: found)
            for n in beyond(len(words)):
                call('mocha_port_check', port, n, [], 8)
        for port in beyond(len(PORT_PART)):
            for n in (0, 1, 448):
                call('mocha_port_check', port, n, [], 8)
    return calls


def sweep_ram(alone):
    """The routines that work on the block, on a block of their own: exactly its 262144 words, each once; what they find and where."""
    ram, calls = alone.ram, 0

    def call(name, *args):
        nonlocal calls
        calls += 1
        got, value = alone.call(name, *args)
        need(not got, f'{name}{args} touches registers: {got[:3]}')
        return value

    ends = [in_block(piece) + d for piece, size in TABLE_SIZE.items() for d in (0, size)]
    places = sorted({at + d for at in (*ends, *TABLE_WORDS) for d in (-8, -4, 0, 4, 8)} | {0, 4, BLOCK_SIZE - 4} | set(range(0x5c, BLOCK_SIZE, 0x3334)))
    with alone.writes() as written, alone.watched('mocha_ram_fill'):
        call('mocha_ram_fill')
    need(bytes(ram) == FILLED, 'the block is not filled as described')
    need(sorted(written) == [(BLOCK + at, 4) for at in range(0, BLOCK_SIZE, 4)], 'not every word of the block is written once')
    with alone.writes() as written:                                      # these only look
        with alone.watched('mocha_ram_differs'):
            find = lambda start: call('mocha_ram_differs', start)
            for start in (0, BLOCK_SIZE - 4, BLOCK_SIZE, BLOCK_SIZE + 4, 0x7ffffffc, 0xfffffffc):
                need(find(start) == BLOCK_SIZE, f'mocha_ram_differs({start:#x}) finds something in a good block')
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

PROGRESS = ('ram: ', 'power: ', 'ring: ', 'pll: ', 'fifo: ', 'mem: ', 'window: ', 'graphics: ', 'prepare: ', 'firmware: ', 'start: ', 'look: ', 'off: ',
            'restoring', 'reading ', 'start state differs')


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
    hold, and what judge() looks at besides; README.md puts them as nine conditions."""
    every = [1 << bit for bit in range(32)]

    def exact(kind, want, *slots):
        return [(kind, s, '%08x' % want, lambda w: w == want, lambda w: [w ^ x for x in every]) for s in slots]

    def fewer(kind, limit, *slots):
        return [(kind, s, f'less than {limit}', lambda w: w < limit, lambda w: [limit, limit + 1]) for s in slots]

    def fits(kind, text, *slots, clear=0):
        """Read, no error word and not ones, these bits clear."""
        return [(kind, s, 'no error word' + text, lambda w: w != NOT_READ and not silent(w) and not w & clear,
                 lambda w: [0xffffffff, *(w | x for x in every if clear & x)]) for s in slots]

    def room(slot, least):
        return ('prepare', slot, f'no error word, bits 7:0 at least {least}', lambda w: w != NOT_READ and not silent(w) and w % 256 >= least,
                lambda w: [0xffffffff, w & ~0xff | least - 1, w & ~0xff])

    def total(slot, words):
        return 'port', slot, 'one of ' + str(sorted(words)), lambda w: w in words, lambda w: [w - 1, w + 1, w - 16]
    flags = lambda prefix: [prefix + n for n in FLAGS]
    looks = lambda *names: [p + n for p in ('FIRST_', 'SECOND_') for n in names]
    flush = LIMIT['fb_flush']
    read_twice = [sum(len(stored_words(PORT_PART[n], rooms)) for n in more) for rooms in ROOMS for more in ((), (0,), (2,), (0, 2))]
    return [
        *exact('ram', 0, 'RAM_BEFORE'), *exact('image', PACKED_SUM, 'FIRMWARE_SUM'),
        *exact('word', FIFO_ON[0][3], 'T1_timer_pri_timeout'), *exact('word', EN_FOUND, 'F1_mc_enable'),
        *exact('word', EN_FIFO, 'F2_mc_enable', 'M1_mc_enable'),
        *exact('earlier', 17, 'STORES'), *exact('earlier', EN_OPEN, 'M2_mc_enable'), *exact('earlier', 0, *flags('OPEN_')),
        *fits('earlier', '', 'OPEN_fb_mmu_ctrl'), *fits('earlier', ', bit 16 clear', 'OPEN_fb_mmu_debug_ctrl', clear=1 << 16),
        *fits('word', ', bit 0 clear', 'M3_fb_mmu_ctrl', clear=1),
        *exact('earlier', OPEN[3][3], 'M4_bus_bar1_block'), *fewer('earlier', flush, 'M5_LOADS', 'M6_LOADS'),
        *fewer('earlier', LIMIT['l2_system_invalidate'], 'M7_LOADS'), *fewer('earlier', LIMIT['space'], 'SPACE_LOADS'),
        *fewer('earlier', LIMIT['empty'], 'M9_LOADS'), *exact('earlier', 0, *flags('BOUND_')),
        *exact('earlier', 0, 'B1', 'B5', 'SEEN_fifo_intr_0', *flags('READY_')), *exact('earlier', 0x33, 'B2'), *exact('earlier', 0x55, 'B4', 'B4_cpu'),
        *fewer('earlier', flush, 'B_FLUSH_LOADS'), *exact('earlier', STEPS, 'STEPS'),
        *exact('word', NEW['P1'][2], 'P1_mc_enable'), *exact('earlier', EN_ALL, 'P2_mc_enable'),
        *exact('earlier', NEW['P3'][2], 'P3_gr_gpfifo_ctl'), *fits('earlier', '', *('ON_' + n for n in ON_WORDS)), *exact('earlier', 0, *flags('ON_')),
        *fewer('power_mode', NEW_LOADS, 'A3_LOADS', 'A6_LOADS'), *fits('power_mode', ', bit 4 clear', 'A3_last', 'A6_last', clear=REQUEST),
        *fits('prepare', '', 'A4_reset_ctl', 'A5_reset_ctl'), *exact('list', len(LIST), 'A8_STORES'),
        *fewer('prepare', NEW_LOADS, 'CLEAR_ROUNDS', 'CALM_ROUNDS'), *fits('prepare', ', bits 2:1 clear', *('CLEAR_' + n for n in CLEAR_WORDS), clear=CLEARING),
        *fits('prepare', ', bit 15 clear', 'CALM_engine_status_0', clear=0x8000), *fits('prepare', ', bit 0 clear', 'CALM_gr_engine_status', clear=1),
        room('SIZE_fecs_cfg', ROOMS[0][1]), room('SIZE_gpc0_cfg', ROOMS[0][0]), *exact('prepare', 0, *flags('BEFORE_')),
        *exact('port', 0, *('TRIO_' + n for n in TRIO)), total('D_STORED', set(ALL_WORDS)), total('D_CHECKED', {a + b for a in ALL_WORDS for b in read_twice}),
        *exact('partial', 0, *(f'BACK{n}_WRONG' for n in READ_ORDER)),
        *exact('mailbox', 0, 'V1_box', *flags('START_')),
        *exact('other', 1, 'SAID0'), *fewer('question', BOX_LOOKS, 'BOX_LOOKS'),
        *(('answer', f'SAID{n}', 'a number above 1, no error word', lambda w: w > 1 and w != NOT_READ and not silent(w), lambda w: [0, 1, 0xffffffff]) for n in (1, 2, 3)),
        *fits('flag', ', bit 4 clear', *looks('fecs_cpuctl', 'gpc0_cpuctl'), clear=HALTED), *fits('flag', ', bits 19:16 clear', *looks('fecs_error'), clear=0x000f0000),
        *exact('flag', 0, 'FIRST_fecs_intr', *flags('FLAG1_'), *flags('FLAG2_')), *fits('flag', '', *looks('gr_intr')),
        ('flag', 'FIRST_gr_intr_en', 'no error word', lambda w: w != NOT_READ and not error_word(w), lambda w: [0xbad00000]),       # all bits can be set: A2
        *exact('guard', 0, 'RAM_AFTER', 'RAM_WORD'), *exact('guard', BLOCK_SIZE, 'RAM_FIRST'),
        *fewer('busy', NEW_LOADS, 'QUIET_ROUNDS'), *fits('busy', ', bit 15 clear', 'QUIET_engine_status_0', clear=0x8000),
        *fits('busy', ', bit 0 clear', 'QUIET_gr_engine_status', clear=1), *exact('busy', len(QUIET), 'Q_STORES'),
        *fewer('close', LIMIT['elpg'], 'L1_LOADS'), *fits('close', ', bit 0 clear', 'L1_last', clear=1),
        *exact('close', 0, 'S2_fifo_intr_en_0', 'S3_fifo_intr_en_1'),
        ('hold', 'HELD_STAT1', 'bit 2 set', lambda w: w != UNSTABLE and w >> 2 & 1, lambda w: [UNSTABLE, w & ~4]),
        *fewer('hold', HOLD_ROUNDS, 'HELD_ROUNDS'),
        *exact('power', 1, 'RESTORED')]


ALL_WORDS = [sum(len(stored_words(label, rooms)) for label in PARTS) for rooms in ROOMS]
RULES = rules()
# Values that no rule looks at: for the record, or already behind a gate that PHASE shows as passed, or looked at by judge() together with others.
RECORDED = {'F_SUM', *('OPEN_' + n for n in UNIT_WORDS[2:]), 'B4_cpu_at_once', 'N1_fifo_bar1_base', *(s + '_last' for s in ('M5', 'M6', 'M7', 'SPACE', 'M9', 'B_FLUSH')),
            *(p + n for p in ('MC1_', 'MC2_') for n in MC_NAMES), *('SIZE_' + n for n in SIZE_WORDS[2:]), *(f'SAID{n}_us' for n in range(4)),
            *(name for n in range(6) for name in back(n)[n in READ_ORDER:]), *('FIRST_' + n for n in FIRST_WORDS[6:]), *('MORE_' + n for n in MORE_WORDS),
            *DEBUG_NAMES, *FAULT_NAMES, 'OFF_LOADS', 'OFF_sel_vco', 'OFF_gpcpll_cfg', 'RAIL_US', 'PLL_US', 'PHASE'}
RESULTS = dict(
    ram='the block of RAM does not hold what the CPU writes: nothing was switched on',
    image='the firmware in this image is not the one that was packed: nothing was switched on',
    earlier='a part that worked on 2026-12-24 did not work this time',
    power_mode='the graphics unit did not grant a request for its clocks: no firmware was stored',
    list='a store of the list raised an error flag: no firmware was stored',
    prepare='the graphics unit is not ready for its firmware: nothing was stored',
    port='an access went wrong while the firmware was stored or read back: it was not started',
    way='none of the four parts comes back right, and all look as if the reading were wrong and not the storing: not started',
    gpccs='only the two parts of GPCCS are not right, by both of its addresses: not started',
    partial='some words of the firmware are not in place: not started',
    mailbox='the firmware is in place, but the mailbox or a flag is not 0: not started',
    halted='FECS was started and has stopped without saying "ready"',
    silent='FECS was started and has not stopped, but it said nothing within 2 s',
    other='FECS was started, but the mailbox shows something else than "ready"',
    question='FECS is ready, but a question was not answered',
    answer='all three questions were answered, but an answer is not a size',
    flag='all three questions were answered, but a processor has stopped or an error flag is set',
    guard='words of the block have changed that should not',
    memory='the memory controller has a new error by the GPU',
    busy='all three questions were answered, but the graphics unit did not get idle: Q1 to Q9 were left out',
    word='all three questions were answered, but a register does not read back as expected',
    close='all three questions were answered, but shutting down did not go as expected',
    hold='all three questions were answered, but the memory controller never reported the GPU as held before the rail went off',
    power='all three questions were answered, but the power end state differs')
PASSED = 'the firmware of the graphics unit runs and has answered all three questions'
# What a word that is not right looks like: wrong_how() and mocha_port_check() give the number.
LOOKS_LIKE = ['', 'zero', 'all ones', 'an error word', 'the first word of the part', 'the word before', 'the word behind', 'none of these']


def early(v):
    """Why the probe stopped in a part that has worked before."""
    if v['STAGE'] < 8:
        return 'stopped at: ' + ('start state check' if v['T_STAT1'] == NOT_READ else STAGE_TEXT[v['STAGE']])
    lost = v['LOADS_WITHOUT_LOCK'] >= LOCK_LOADS
    test = f'step {v["STEPS"] + 1} of {STEPS + 1} of the window test did not go well: {STEP_NAMES[min(v["STEPS"], STEPS)]}'
    return ['BOOT_0 does not select GK20A: the GPU was not written', 'first gate refused: GPU not written',
            'second gate refused: priv ring reset, PLL not touched',
            ('PLL did not lock' if lost else 'PLL locked but the coefficients read back differently') + '; clock stayed on bypass',
            f'sel_vco never read 1 (last {v["PLL7_sel_vco"]:08x}): FIFO not touched', 'third gate refused: FIFO not touched',
            'first look refused: PFIFO did not come up as expected, or holds something; F3-F16 not written',
            f'a FIFO register reads as an error ({v["F_LAST"]:08x}) after {v["STORES"]} of 17 stores',
            'the units between the GPU and the memory did not come up as expected: the GPU was not given any address',
            'the window is not bound, or a flush does not end: the window was not used',
            'an invalidation does not end, or an error flag came up: the window was not used', test, test,
            'the graphics unit did not come up as expected: it was not prepared'][v['PHASE']]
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
            (v['RAM_AFTER'], v['RAM_FIRST']) == (1, TEST_AT) and v['RAM_WORD'] in (0x33, 0x55))


def bits_of(word):
    """The bits of a register that answered; 0 for one that did not, or was not read."""
    return 0 if word == NOT_READ or silent(word) else word


@functools.lru_cache(maxsize=None)
def wrong_if_all(label, rooms, kind):
    """How many words of a part would be wrong if each came back like this: LOOKS_LIKE."""
    words = stored_words(label, rooms)
    given = [None, lambda k: 0, lambda k: 0xffffffff, lambda k: None, lambda k: words[0], lambda k: words[max(k - 1, 0)], lambda k: words[min(k + 1, len(words) - 1)]]
    return sum(given[kind](k) != word for k, word in enumerate(words))


def all_like(v, n):
    """How every word from this port came back, if the number of wrong ones says that it was so for all of them; one more or less at an end
    does not matter. None if it is not so. Then it is the reading that is wrong, or nothing at all is in the memory."""
    wrong, _, *kinds = (v[name] for name in back(n))
    return next((kind for kind in kinds if 1 <= kind < 7 and abs(wrong - wrong_if_all(PORT_PART[n], rooms_of(v), kind)) <= 1), None)


def wrong_parts(v):
    """The parts that did not come back right, GPCCS by none of its two addresses, and the ports they were read from."""
    ports = {PORT_PART[n]: (n, *([AGAIN[n]] if n in AGAIN else [])) for n in READ_ORDER}
    return {label: which for label, which in sorted(ports.items()) if all(v[f'BACK{n}_WRONG'] not in (0, NOT_READ) for n in which)}


def why_not(v):
    """The rows of README.md for the phases 14 to 17: what was the first thing that was not right."""
    phase, up = v['PHASE'], any(v['TRIO_' + n] not in (0, NOT_READ) for n in TRIO)
    if phase == 14:
        if v['A4_reset_ctl'] == NOT_READ or v['A6_LOADS'] != NOT_READ and v['A8_STORES'] == NOT_READ:          # it did not get past A3, or A6
            return 'power_mode'
        return 'list' if up and v['A8_STORES'] else 'prepare'
    if phase == 15:
        wrong = wrong_parts(v)
        if up or not wrong:
            return 'port' if up else 'mailbox'
        if len(wrong) == len(PARTS) and all(all_like(v, n) for ports in wrong.values() for n in ports):
            return 'way'
        return 'gpccs' if list(wrong) == ['D1', 'D3'] else 'partial'
    if phase == 16:
        stopped = any(bits_of(v[look + 'fecs_cpuctl']) & HALTED for look in ('FIRST_', 'SECOND_'))
        return 'halted' if stopped else 'silent' if v['SAID0'] == 0 else 'other'
    return 'question'


def where(v, kind):
    """How far it came, for one of the kinds of why_not(). None if the rule that is broken says enough."""
    if kind == 'list':
        return f'a flag was up after store {v["A8_STORES"]} of {len(LIST)}'
    if kind == 'port':
        return f'a flag came up when {v["D_STORED"]} words were stored and {v["D_CHECKED"]} read back'
    if kind in ('way', 'gpccs', 'partial'):
        return '; '.join(f'{label} at {PORT_DATA[n]:06x}: {v[f"BACK{n}_WRONG"]} words wrong, the first is word {v[f"BACK{n}_FIRST"]}'
                         for label, ports in wrong_parts(v).items() for n in ports)
    if kind == 'prepare' and v['CALM_ROUNDS'] < NEW_LOADS and v['SIZE_fecs_cfg'] == NOT_READ:
        return 'a register did not answer in the wait for an idle graphics unit'
    if v['PHASE'] in (16, 17):
        n = max(n for n in range(4) if v[f'SAID{n}'] != NOT_READ)
        return f'{f"question {n}" if n else "start"}: the mailbox shows {v[f"SAID{n}"]:08x}, {v[f"SAID{n}_us"]} us after the start'
    return None


def enabled(v):
    """The interrupts of the graphics unit that are enabled. That can be all of them: the probe has stored so (A2)."""
    word = v['FIRST_gr_intr_en']
    return 0 if word == NOT_READ or error_word(word) else word


def judge(v):
    """The criteria table of README.md. passed is true for its first row only."""
    phase = v['PHASE']
    right = {f'BACK{n}_WRONG' for n, again in AGAIN.items() if v[f'BACK{again}_WRONG'] == 0}                 # GPCCS, by its other address

    def applies(slot):
        if slot in WAY_NAMES and phase >= 11 or slot in right:
            return False                                                 # the first are not printed then: their gate is passed
        if slot in ('RAM_AFTER', 'RAM_FIRST', 'RAM_WORD') and (left_by_the_test(v) or v['RAM_BEFORE'] != 0):
            return False                                                 # the block did not even hold before
        return phase == 18 or v[slot] != NOT_READ and slot not in ('STORES', 'STEPS')
    broken = [(kind, slot, want) for kind, slot, want, test, _ in RULES if applies(slot) and not test(v[slot])]
    problems = [f'{slot} is {v[slot]:08x}, wanted {want}' for _, slot, want in broken]
    kinds, record = {kind for kind, _, _ in broken}, error_word_of_mc(v)
    for look in ('FIRST_gr_intr', 'SECOND_gr_intr'):
        up = bits_of(v[look]) & enabled(v)
        if up:
            kinds.add('flag')
            problems.append(f'{look} is {v[look]:08x}, and {up:08x} of that is enabled')
    if record and record['new_error_of_the_gpu']:
        kinds.add('memory')
        problems.append('the memory controller has a new error record: ' + ' '.join(record['after']))
    first = ('ram', 'image', 'guard') + ('memory',) * (phase >= 16)      # before the start that can only be another part's error
    kind = next((k for k in first if k in kinds), None)
    if kind is None:
        kind = 'earlier' if phase < 14 else why_not(v) if phase < 18 else next((k for k in RESULTS if k in kinds), 'pass')
    came = early(v) if kind == 'earlier' and phase < 14 else where(v, why_not(v)) if 14 <= phase < 18 else None
    if came:
        problems.insert(0, came)
    result = PASSED if kind == 'pass' else problems[0] if kind == 'earlier' else RESULTS[kind]
    if kind == 'guard':
        result += '; the GPU was never given an address' if phase < 9 else '' if phase >= 16 else '; the firmware was not started'
    return dict(passed=kind == 'pass', kind=kind, result=result, problems=problems)
def save_word(word):
    """timer_pri_timeout_save_0 split as the GV100 manual does: supporting evidence only."""
    return None if not word else dict(word='%08x' % word, error=bool(word & 1), access='store' if word & 2 else 'load',
                                      address='%06x' % (word & 0xfffffc), target_fecs=bool(word >> 31))


def belongs(word):
    """Which word of the block this is, if it is one of the pattern: no two of those are equal."""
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


def preparation(v):
    """What A1..A8 and the waits behind them found."""
    known = lambda word: None if word == NOT_READ else word
    over = lambda count, *words: v[count] < NEW_LOADS and not any(silent(v[word]) for word in words)
    room = lambda word: None if word == NOT_READ or silent(word) else word % 256
    return dict(requests_granted_after_at_least_us={k: PAUSE * v[k + '_LOADS'] for k in ('A3', 'A6') if over(k + '_LOADS', k + '_last')},
                stores_of_the_list=known(v['A8_STORES']), cleared_after_at_least_us=PAUSE * v['CLEAR_ROUNDS'] if over('CLEAR_ROUNDS', *('CLEAR_' + n for n in CLEAR_WORDS)) else None,
                idle_after_at_least_us=PAUSE * v['CALM_ROUNDS'] if over('CALM_ROUNDS') and v['SIZE_fecs_cfg'] != NOT_READ else None,
                room_for_blocks=dict(fecs=room(v['SIZE_fecs_cfg']), gpccs=room(v['SIZE_gpc0_cfg'])),
                bytes_of_the_memories={who: None if word == NOT_READ or silent(word) else dict(program=256 * (word & 0x1ff), data=256 * (word >> 9 & 0x1ff))
                                       for who, word in (('fecs', v['SIZE_fecs_falcon_hwcfg']), ('gpccs', v['SIZE_gpc0_hwcfg']))})


def came_back(v):
    """What was read back from the ports, in the order of the reading. Which words the firmware has is not told, only how many were not
    right and where."""
    looks_like = lambda kind: LOOKS_LIKE[kind] if 0 < kind < len(LOOKS_LIKE) else None
    out = []
    for n in (*READ_ORDER, *AGAIN.values()):
        wrong, first, kind, last = (v[name] for name in back(n))
        if wrong == NOT_READ:
            continue
        label = PORT_PART[n]
        out.append(dict(part=label, by=f'{PORT_DATA[n]:06x}', words=len(stored_words(label, rooms_of(v))), wrong=wrong))
        if wrong:
            alike = all_like(v, n)
            out[-1].update(first=first, first_is=looks_like(kind), last_is=looks_like(last), as_if_every_word_were=looks_like(alike) if alike else None)
    return out


def reasons():
    """{bit: name} of what FECS complains about, from the register of the stock header that lets the same bits through as interrupts."""
    text = (COMMAND_STEP / 'reference/hw_gr_gk20a.h').read_text()
    rows = re.findall(r'gr_fecs_host_int_enable_(\w+?)_enable_f\(void\)\n\{\n\treturn (0x[0-9a-f]+);', text)
    return {int(bits, 16).bit_length() - 1: name for name, bits in rows}


def answers(v):
    """When FECS was ready, and what it answered: how many bytes each of the three states needs. The least are those of the registers that
    the lists in the firmware file name for it (stock-sequence.json)."""
    said, at = ([v[f'SAID{n}{what}'] for n in range(4)] for what in ('', '_us'))
    good = lambda n: said[n] != NOT_READ and not silent(said[n]) and said[n] > (n > 0) and (n > 0 or said[n] == 1)
    return dict(ready_after_us=at[0] if good(0) else None, looks_without_an_end=v['BOX_LOOKS'], asked=[
        dict(size_of=what, bytes=said[n] if good(n) else None, answered_after_us=at[n] - at[n - 1] if good(n) else None, not_less_than=least,
             looks_like_a_size=good(n) and said[n] >= least) for n, (what, least) in enumerate(STOCK['least_context_bytes'].items(), 1) if said[n] != NOT_READ])


def processors(v):
    """What both looks tell about FECS and GPCCS, and without an answer what the debug port of FECS gave."""
    state = lambda word: None if word == NOT_READ or silent(word) else 'halted' if word & HALTED else 'runs'
    out = {who: dict(first_look=state(v[f'FIRST_{who}_cpuctl']), second_look=state(v[f'SECOND_{who}_cpuctl']),
                     mailboxes=['%08x' % v[f'FIRST_{who}_box_{i}'] for i in range(8)]) for who in ('fecs', 'gpc0')}
    out['fecs']['complains_about'] = [name for bit, name in reasons().items() if any(bits_of(v[look + 'fecs_error']) >> bit & 1 for look in ('FIRST_', 'SECOND_'))]
    out['graphics_interrupts'] = dict(up='%08x' % v['FIRST_gr_intr'], enabled='%08x' % v['FIRST_gr_intr_en'], both='%08x' % (bits_of(v['FIRST_gr_intr']) & enabled(v)),
                                      both_later='%08x' % (bits_of(v['SECOND_gr_intr']) & enabled(v)))
    if v['PHASE'] < 18:
        read = {asked: [v[name] for name, (_, _, value) in zip(DEBUG_NAMES, DEBUG) if value == asked and v[name] != NOT_READ] for asked in (DEBUG[5][2], DEBUG[6][2])}
        out['stock_dump'] = {n: '%08x' % v['MORE_' + n] for n in MORE_WORDS if v['MORE_' + n] != NOT_READ}
        out['debug_port'] = dict(inside={f'{value:04x}': '%08x' % v[name] for name, (_, _, value) in zip(DEBUG_NAMES[:5], DEBUG) if v[name] != NOT_READ},
                                 **{what: ['%08x' % w for w in read[asked]] for what, asked in (('program_counter', DEBUG[5][2]), ('stack_pointer', DEBUG[6][2]))},
                                 program_moves=len(set(read[DEBUG[5][2]])) > 1 if len(read[DEBUG[5][2]]) > 1 else None)
    return out


def decode(v):
    stage, boot0, phase = v['STAGE'], v['BOOT0'], v['PHASE']
    need(stage <= 8 and v['RESTORED'] <= 1 and phase <= 18 and whole(key_of(v)) is not None, 'stage, restored flag, phase, stores or steps out of range')
    wrote = v['T_STAT1'] != NOT_READ
    stopped = 'ram check' if v['RAM_BEFORE'] not in (0, NOT_READ) else 'check of the firmware' if v['FIRMWARE_SUM'] != NOT_READ else 'start state check'
    out = dict(values={n: '%08x' % v[n] for n in shown(phase)}, wrote_anything=wrote, steps_completed=stage,
               stopped_at=None if stage == 8 else STAGE_TEXT[stage] if wrote else stopped, restored=bool(v['RESTORED']), judgement=judge(v))
    if v['RAM_BEFORE'] != NOT_READ:
        out['ram'] = dict(differed_before=v['RAM_BEFORE'], differ_after=v['RAM_AFTER'] if wrote else None,
                          first=None if v['RAM_FIRST'] >= BLOCK_SIZE else dict(
                              address='%08x' % (BLOCK + v['RAM_FIRST']), holds='%08x' % v['RAM_WORD'], is_=belongs(v['RAM_WORD']),
                              wanted='%08x' % WANT[v['RAM_FIRST'] // 4]))
    if v['FIRMWARE_SUM'] != NOT_READ:
        out['firmware_in_the_image'] = dict(crc32='%08x' % v['FIRMWARE_SUM'], as_packed=v['FIRMWARE_SUM'] == PACKED_SUM)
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
        if phase >= 13:
            out['graphics_unit'] = {n: '%08x' % v['ON_' + n] for n in ON_WORDS}
        if phase >= 14:
            out['preparation'] = preparation(v)
        if phase >= 15:
            out['firmware'] = dict(words_stored=v['D_STORED'], of=sum(len(stored_words(label, rooms_of(v))) for label in PARTS),
                                   words_read_back=v['D_CHECKED'], read_back=came_back(v))
        if phase >= 16:
            out['answers'], out['processors'] = answers(v), processors(v)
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
        if log[i - 1] == ('g', OFF['fecs_box_0']):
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
            raise Failure(f'{name}: nobody misses the {e[1]} us before {hidden(near)}')
    return tried


def one_bit(change):
    """One wrong bit in a word of the tables; or in the address the window is bound to. The run ends after the window test, which is the
    only one that uses them: the graphics unit reads as an error."""
    at, bit = change
    wrong = dict(bind_to=OPEN[3][3] ^ 1 << bit) if at is None else dict(flip={at: 1 << bit})
    v, b = reference(unit('', 0, at_on=dict(gr_status=0xffffffff), **wrong))
    kind = judge(Values((n, v[n]) for n in shown(v['PHASE'])))['kind']
    place = f'bit {bit} of ' + ('the binding' if at is None else f'{at:05x}')
    need(not b.problems and v['PHASE'] in (11, 12, 13), f'{place}: {b.problems[:2]}, phase {v["PHASE"]}')
    need(kind == ('earlier' if at is None else 'guard'), f'{place}: judged {kind}')
    changed = {x for x in differing(b.ram)} - {at, TEST_AT}
    if b.stray or changed:
        found = 'the GPU wrote ' + ('outside the block' if b.stray else 'to a wrong place in the block')
    else:
        found = 'the window test ' + ('went well' if v['PHASE'] == 13 else 'stopped') + ', and nothing was written to a wrong place'
    return found, (at, bit)


def table_bits(pool):
    """Every single wrong bit in the words that the tables of the window have, and in the address the window is bound to: what the model
    makes of it. A wrong bit is there from the moment the window is bound, that is after the CPU has compared the block."""
    found = list(pool.map(one_bit, [(at, bit) for at in (*TABLE_WORDS, None) for bit in range(32)], chunksize=8))
    return dict(tried=len(found), **dict(sorted(Counter(what for what, _ in found).items())))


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
    # what is told about a wrong word, a fault, the memory controller, the FIFO words of an earlier step, the firmware and its answers
    need(told('way: the GPU takes the first page of the block')['window'][0]['words'] == {'B1': '5a53c5a4 (the word of f4000000)'}, 'place of a wrong word')
    fault = told('way: bit 0 of the table word at 40008 is wrong')
    need({k: fault['mmu_fault'][k] for k in ('taken_apart', 'address', 'instance_block', 'type', 'side', 'client_name')} ==
         dict(taken_apart='04', address='1000', instance_block='f4010000', type='pte', side='hub', client_name='host cpu') and
         fault['ram']['first'] == dict(address='f4040008', holds='00f40300', is_=None, wanted='00f40301'), f'fault: {fault["mmu_fault"]}')
    stolen = told('memory controller: a new error by the GPU')['memory_controller']
    need((stolen['client'], stolen['access'], stolen['address'], stolen['new_bits']) == (0x59, 'write', 'f4030000', '00000040'), f'record: {stolen}')
    need(told('back: as on 2026-12-23')['fifo_words']['same_as_on_2026_12_23'] and
         not told('all steps, all clear')['fifo_words']['same_as_on_2026_12_23'], 'comparison with the FIFO words of 2026-12-23')
    ran = told('all steps, all clear')
    need([(a['bytes'], a['looks_like_a_size']) for a in ran['answers']['asked']] == [(SAYS[f'answer{n}'], True) for n in (1, 2, 3)] and
         0 < ran['answers']['ready_after_us'] < 1000 and ran['preparation']['stores_of_the_list'] == len(LIST) and
         ran['preparation']['room_for_blocks'] == dict(fecs=WORDS['fecs_cfg'] % 256, gpccs=WORDS['gpc0_cfg'] % 256) and
         ran['preparation']['bytes_of_the_memories']['fecs'] == dict(program=0x4000, data=0x1000) and
         ran['processors']['fecs']['first_look'] == ran['processors']['gpc0']['second_look'] == 'runs', f'{ran["answers"]}, {ran["preparation"]}')
    small = told('answer: other numbers')['answers']['asked']
    need([a['looks_like_a_size'] for a in small] == [False, True, True], f'{small}')
    stopped = told('no "ready": both processors stop at once')
    need(stopped['processors']['fecs']['first_look'] == stopped['processors']['gpc0']['first_look'] == 'halted' and
         stopped['processors']['debug_port']['program_moves'] is False and len(stopped['processors']['stock_dump']) == 22, f'{stopped["processors"]}')
    need(told('no "ready": the graphics unit stays busy')['processors']['debug_port']['program_moves'] is True, 'a program that runs')
    need(told(f'flag: fecs_error is {1 << 19:08x} at look 2')['processors']['fecs']['complains_about'] == ['watchdog'], 'what FECS complains about')
    lines = lambda name: {(row['part'], row['by']): row for row in told(name)['firmware']['read_back']}
    for how, text in (('zeros', 1), ('ones', 2), ('error', 3), ('stuck', 4), ('before', 5), ('behind', 6)):
        rows = lines(f'firmware: all ports give {how}')
        need(len(rows) == 6 and all(row['as_if_every_word_were'] == LOOKS_LIKE[text] for row in rows.values()), f'all ports give {how}: {rows}')
    row = lines('firmware: word 2047 of the imem of gpccs is wrong')
    need({key: (r['wrong'], r.get('first'), r.get('as_if_every_word_were')) for key, r in row.items()} == {
        ('D1', '5021c4'): (0, None, None), ('D2', '4091c4'): (0, None, None), ('D3', '502184'): (1, 2047, None), ('D4', '409184'): (0, None, None),
        ('D3', '41a184'): (1, 2047, None)}, f'{row}')
    clean, body = transcript(CLEAN)
    # any single wrong value in the new part of a clean run must be noticed by the criteria, or is known to be only recorded
    ruled = [slot for _, slot, *_ in RULES]
    slots, known = set(ruled), {'RESTORED', *WAY_NAMES, *B_NAMES, *C_NAMES}
    need(len(ruled) == len(slots) and not slots & RECORDED and slots | RECORDED == known,
         f'a value has no rule or two: {(slots | RECORDED) ^ known or slots & RECORDED or [s for s, n in Counter(ruled).items() if n > 1]}')
    need(judge(clean)['passed'], 'a clean run does not pass')
    on_the_way = transcript(by['invalidate: the queue never empties'])[0]                # these print what is not on the screen of a clean run
    tried = 0
    for _, slot, _, _, wrong in RULES:
        run = on_the_way if slot in WAY_NAMES else clean
        for word in (0xbadf3000, *([NOT_READ] if run is clean else []), *wrong(run[slot])):
            said = judge(Values(run, **{slot: word}))
            need(not said['passed'] and any(slot in problem for problem in said['problems']) or slot == 'RAM_BEFORE' and not said['passed'], f'{slot} = {word:08x} passes')
            tried += 1
    for bit in range(32):                                                # an interrupt of the graphics unit counts if it is enabled
        both = Values(clean, FIRST_gr_intr=1 << bit, SECOND_gr_intr=1 << bit)
        need(judge(Values(both, FIRST_gr_intr_en=1 << bit))['kind'] == 'flag' and judge(Values(both, FIRST_gr_intr_en=0xffffffff ^ 1 << bit))['passed'],
             f'interrupt {bit} of the graphics unit')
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
        'all steps, all clear', 'sel_vco: takes three loads to go back', 'question 2: the mailbox reads badf3000')]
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
