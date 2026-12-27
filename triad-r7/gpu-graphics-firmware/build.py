#!/usr/bin/python3 -B
"""Offline link of the GK20A graphics firmware probe (../gpu-first-command up to its graphics unit, then NVIDIA's firmware in place of a channel).
Never packs a boot image or media.

The firmware is cut out of the stock file of this tablet, where stock-sequence.json says it stands, after its hashes were found right. It
lies only in the folder for temporary files and in the firmware linked there. Nothing here takes it apart; no message, and not the receipt,
shows one of its words.

Starts from the identity control link that ../cpu-mp-field reproduces byte for
byte and makes the two changes ../gpu-board-facts made: the launcher is
recompiled so that observe.h runs right before do_bootefi_exec, and one object,
gpu-graphics.o, is added right after it. Then:
  - stock checks: stock_sequence.py runs the stock code again and gives exactly stock-sequence.json; every GK20A offset of
    replay.py is that of the stock header, or that of the same register of the other processor; so are the bits of the units and of the
    waits, and the three words of the memory controller's error record;
  - against the stock code: the linked probe and the compiled stock C code, with the same random register contents, the same sizes of
    the memories of both processors and the same length of all waits, make the same stores from M1 to the end apart from what this
    project adds (one flush in the window test, and the reading back), put the same words into the tables and into both processors, use
    the window the same way, load as often in every wait, and the probe never waits shorter. The reading back is that of the latest
    nvgpu, compiled the same way. Without "ready" both record the same;
  - object checks: gpu-graphics.o has no imports and exports its sixteen routines only;
  - link checks: only the launcher is replaced and gpu-graphics.o added; every
    other input is the control's; no AP component or MP query;
  - linked checks: the Windows dispatch reaches the probe once; the probe calls
    only puts, printf, video_sync_all, udelay, timer_get_us,
    i2c_get_chip_for_busnum, dm_i2c_reg_read, dm_i2c_reg_write, flush_dcache_range,
    mmu_set_region_dcache_behaviour and the sixteen gpu-graphics.c routines, with no
    indirect call; gpu-graphics.c calls nothing and uses only the plain instructions in
    ALLOWED; its literals are designed addresses and values (designed_literals()); the firmware in it is that of the stock file; a dsb
    stands between the RAM stores of the CPU and every return, and before each single look at the
    RAM, which Unicorn cannot show; the physical block write and erase stubs still return 0;
  - cache setting: the firmware's own mmu_set_region_dcache_behaviour, run in Unicorn on
    a table, changes the entry of the block and no other;
  - replay.py runs the linked probe in Unicorn against its board model;
  - replay.sweep() runs each gpu-graphics.c routine alone with every small argument:
    the literals above only bound the page, this shows the exact addresses, and for every word of the firmware where it goes;
  - coverage: every instruction of the probe executed in a scenario or the sweep;
  - mutations of gpu-graphics.c and observe.h, each relinked, must fail the replay. Those of ../gpu-memory-path/build.py,
    ../gpu-first-command/build.py and ../gpu-copy-engine/build.py whose place is still the
    same text are taken from there. The first scenario that notices the change ends it. Those
    come first that did so in an earlier receipt or are likely to. A run that is in
    everything the one of the unchanged probe (replay.fingerprint()) is not checked again;
  - controls: additions that the scenarios never reach, and barriers left out. The scenarios
    that execute every instruction of the probe do not notice them; each must be refused by
    one of the other layers.
    Mutations and controls run in separate processes (--jobs) and are linked with
    a hole in place of the 256 MB RAM disk. quick_inputs() first shows that this
    link gives the same code and symbols. The receipt does not depend on --jobs.
--write creates receipt.json once; --verify compares a fresh run with it.
"""
import argparse
import ast
import collections
import concurrent.futures
import contextlib
import difflib
import hashlib
import importlib.util
import itertools
import json
import multiprocessing
from pathlib import Path
import random
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
MEMORY, FIRST, COPY = TRIAD / 'gpu-memory-path', TRIAD / 'gpu-first-command', TRIAD / 'gpu-copy-engine'

SCRIPTS = {TRIAD / 'cpu-mp-field/build.py': '9d45b0e58b1ba4656a10392e789d6d8fd7e6144ab1734d2c38adacdf1edf13c3',
           TRIAD / 'gpu-fifo-enable/stock_sequence.py': '4ac2aa7c274fcbd19af2195c691972f02d1cd76af0f9a611c8f22e7bf14ec91a',
           MEMORY / 'stock_sequence.py': 'a8f7a242a91dd3ad1a23252f34bdae4cbcebc685941e3aaa942f9081257c33bd',
           FIRST / 'stock_sequence.py': '6be00e64ce0b5e21da612dae5887952aba3f3ed70bd9dd2c31d1eeee7a4e1bd4',
           # read, not run: see mutations() and rejected_by()
           MEMORY / 'receipt.json': '0362ee787c4220ad02fa5a275a85d83a5e50b4b4488fe9dc20317e9a60211a28',
           FIRST / 'receipt.json': 'e8b9cfe35dccfb46b6d04d68b7c7a45636e72c0ba8616ebeb034ae63e25ee18a',
           COPY / 'receipt.json': 'c85c2e4b575f7f64beb25ac3033ee44e1449b41054ae753821c0f9ea400bf325',
           MEMORY / 'build.py': '35526ffd203413a4ba8b260b2032fda3543f79b812e9250a1a0a069808e63046',
           FIRST / 'build.py': 'ba18165ace16df38f55d6a791dc72ccfd13f6e1e4a468261b5a4f5fae2c8cce2',
           COPY / 'build.py': '73599c9150cd381387d3559418478ccb87fe2297c0b37a56645a1eded0ae5a19'}
for _path, _digest in SCRIPTS.items():
    if hashlib.sha256(_path.read_bytes()).hexdigest() != _digest:
        raise SystemExit(f'FAIL: pinned script changed: {_path}')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mp = load('mocha_cpu_mp_field_build', TRIAD / 'cpu-mp-field/build.py')
fw, owner, require, sha, run, pfx = mp.fw, mp.owner, mp.require, mp.sha, mp.run, mp.pfx
sys.path.insert(0, str(HERE))
import replay  # noqa: E402
import stock_sequence  # noqa: E402
# The scripts of ../gpu-first-command and ../gpu-memory-path.
step7, step6 = stock_sequence.step7, stock_sequence.step6
before = load('mocha_gpu_fifo_stock_sequence', TRIAD / 'gpu-fifo-enable/stock_sequence.py')

RECEIPT = HERE / 'receipt.json'
SOC_SIDE, OBSERVER = HERE / 'gpu-graphics.c', HERE / 'observe.h'
C, H = SOC_SIDE.name, OBSERVER.name
OBJECTS = {C: 'gpu-graphics.o', H: 'diagnostic-observer.o'}
WORDS = 'netb.bin'                                                   # the firmware for .incbin in gpu-graphics.c; only in the folder for temporary files
SOC_FLAGS = ('-march=armv7-a', '-marm', '-mabi=aapcs', '-mfloat-abi=soft', '-ffixed-r9', '-fno-pie',
             '-fno-pic', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables', '-fno-jump-tables',
             '-fno-move-loop-invariants',      # the loops over the block then need no stack; replay.sweep() gives them none
             '-ffreestanding', '-Werror')
SOC = replay.SOC_FUNCTIONS
OBSERVER_CALLS = (*replay.STUBS, *SOC)


def designed_literals():
    """Wide constants the compiler may materialise: the designed addresses or their page bases, the designed values, and masks."""
    stores = [s for of in replay.STORES.values() for s in of]
    loads = [address for of in replay.LOADS.values() for address in of]
    ports = [replay.BOOT0 + int(p['tag'], 16) for p in replay.PART.values() if 'tag' in p]
    addresses = {replay.BOOT0, *loads, *(address for address, _, _ in stores), replay.BOOT0 + replay.WINDOW, *ports}
    values = {w for _, keep, bits in stores for w in (keep, bits)}
    # What the compiler makes of mgp_want(): the words for the pages of the USERD follow from their places, counted from the start of the
    # block or from address 0.
    entry = replay.PLACE['pt'] - replay.BLOCK + 8
    folded = {replay.WANT[entry // 4] - 2 * entry, replay.WANT[entry // 4] - 2 * (replay.BLOCK + entry), -(replay.BLOCK + entry)}
    room = replay.LIST_ROOM
    return {*addresses, *(a & ~0xfff for a in addresses), *values, *(~w & 0xffffffff for w in values),
            0x57137fff, 0x5717efff,                                      # the compiler reaches 0x57137xxx as 0x57137fff - n
            0xdead0000, 0xffffffff,                                      # what an unknown number returns
            0xedb88320,                                                  # the polynomial of the sum: that of zlib
            room.start, ~(len(room) - 4) & 0xffffffff,                   # where the list may store: these bits of an offset must be those of the first
            replay.BLOCK, replay.BLOCK_SIZE, replay.PATTERN, replay.BLOCK + replay.TEST_AT, *(w & 0xffffffff for w in folded),
            *replay.TABLE_WORDS, *(replay.WANT[at // 4] for at in replay.TABLE_WORDS)}


# Everything gpu-graphics.c may be made of, with any condition: no call, no byte or multiple store, no coprocessor. A dsb only in the
# routines and places that barriers() checks.
ALLOWED = re.compile(r'dsb|(add|and|ands|asr|b|bics?|bx|cmn|cmp|eor|ldr|lsl|lsr|mov|movt|movw|mvn|orr|sbfx|str|sub|subs|tst|ubfx)'
                     r'(eq|ne|cs|cc|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)?')
TABLES = ('mgp_word_at', 'mgp_port', replay.FIRMWARE_SYMBOL)
MARKERS = (b'begin schema=gpu-graphics-firmware/1\n\0', b'\nram: f4000000-f40fffff fill, check\0', b'\nram: does not hold, nothing switched on\0',
           b' firmware\0', b'\nfirmware: not the one that was packed, nothing switched on\0',
           b'\npower: 1 hold\0', b' 4 rail\0', b' 8 BOOT_0\0', b'\nrestoring\0', b'\nram: check\0',
           b'\nring: state differs, GPU not written\0', b'\npll: state differs, PLL not written\0',
           b'\npll: not used, clock left on bypass\0', b'\npll: sel_vco does not read 1, FIFO not written\0',
           b'\nfifo: state differs, FIFO not written\0', b'\nfifo: not as expected, F3-F16 not written\0',
           b'\nfifo: error word, stores stopped\0', b'\nmem: not as expected, window not bound\0',
           b'\nmem: not bound or not flushed, window not used\0', b'\nmem: not invalidated, window not used\0',
           b'\nwindow: not as expected, stopped\0', b'\ngraphics: not as expected, not prepared\0',
           b'\nprepare: A1-A3\0', b'\nprepare: stopped, firmware not stored\0', b'\nfirmware: D1-D4\0', b' read back\0',
           b'\nfirmware: stopped, not started\0', b'\nstart: V2-V5 W1-W3 X1-X9\0', b' no answer: more\0',
           b'\noff:\0', b' Q1-Q9\0', b' S1-S3\0', b'\npll: off\0', b' %08x\0', b'end sum=%08x\n\0',
           b'Mocha R7 | not continuing | hold POWER to switch off\n\0')


def same_place(name):
    """The register of FECS, in the stock header, that has the place of this register of the GPCCS of GPC 0, which that header does not have."""
    what = name.removeprefix('gpc0_')
    return 'fecs_falcon_hwcfg' if what == 'hwcfg' else 'fecs_' + what


def stock_checks():
    """What replay.py takes for the stock code is what the stock code does, and its offsets and bits are those of the stock headers."""
    stock, rows, raw, name, found, _ = stock_sequence.fresh()
    require(stock_sequence.DATA.read_text() == stock_sequence.as_json(stock, rows, raw, name, found), 'stock-sequence.json is not what the stock code does')
    headers = {n: text for source in (before, step6, step7) for n, text in source.load_sources().items() if n.startswith('hw_')}
    offsets = {}
    for text in headers.values():
        for n, at, stride in re.findall(r'static inline u32 (\w+)_r\((?:void|u32 i)\)\s*\{\s*return (0x[0-9a-f]+)U?(?: \+ i\*(\d+))?;', text):
            place = int(at, 16), int(stride or 0)
            require(offsets.setdefault(n, place) == place, f'{n}_r is not the same in all headers')
    for short, off, full, index in replay.REGS:
        start, stride = offsets[full]
        require((index is None) == (stride == 0) and start + (index or 0) * stride == off, f'{short} is not at {off:06x} in the stock header')
    nouveau = (stock_sequence.NOUVEAU / 'engine_gr_gf100.c').read_text()
    require(int(re.search(r'u32 stat = nvkm_rd32\(device, (0x\w+)\);', nouveau[nouveau.index('gf100_gr_ctxctl_isr('):])[1], 16) == replay.OFF['fecs_error'],
            'why FECS complains stands somewhere else')
    alone = {n: off for n, off in replay.OWN_REGS.items() if n != 'fecs_error'}
    require(all(off - stock_sequence.GPCCS_ALONE == replay.OFF[same_place(n)] - stock_sequence.FECS for n, off in alone.items()),
            'a register of the GPCCS of GPC 0 is not where FECS has it')
    for units, bits in ((('pfb', 'l2', 'xbar', 'hub'), replay.MEMORY_PATH), (('pgraph', 'blg', 'perfmon'), replay.GRAPHICS)):
        require(sum(before.constants(headers, *(f'mc_enable_{u}_enabled_f' for u in units))) == bits, f'mc_enable bits of {units}')
    mask = lambda n, text: (lambda m: int(m[1], 16) << int(m[2]))(re.search(r'\b%s\((?:void)?\)\s*(?:\{\s*return )?\(?(?:U32\()?(0x\w+?)U?\)? << (\d+)' % n, text))
    graphics, falcon = headers['hw_gr_gk20a.h'], (stock_sequence.LATEST / 'hw_falcon_gk20a.h').read_text()
    for who in ('fecs', 'gpccs'):
        require(sum(mask(f'gr_{who}_dmactl_{m}mem_scrubbing_m', graphics) for m in 'di') == replay.CLEARING, f'bits of {who} while its memories are cleared')
    require(before.constants(headers, 'gr_fe_pwr_mode_req_send_f') == [replay.REQUEST] and
            mask('falcon_falcon_cpuctl_halt_intr_m', falcon) == replay.HALTED, 'bits of the power mode or of a halted processor')
    record = (MEMORY / 'reference/mc-errors/mcerr.h').read_text()
    at = [int(re.search(r'^#define %s\s+(0x[0-9a-fA-F]+)$' % n, record, re.M)[1], 16) for n in ('MC_INT_STATUS', 'MC_ERR_STATUS', 'MC_ERR_ADR')]
    require([replay.MC_CTRL & ~0xfff | a for a in at] == list(replay.MC_ERROR), 'error record of the memory controller')
    clients = re.search(r'mc_clients\[\] = \{\n(.*?)\n\};', (MEMORY / 'reference/mc-errors/mcerr-t12.c').read_text(), re.S)[1].split('\n')
    require([n for n, line in enumerate(clients) if '"gpu"' in line] == list(replay.MC_GPU_CLIENTS), 'client numbers of the GPU')
    return dict(stock_accesses=len(replay.STOCK['accesses']), stock_stores={'%d/%d' % (s['fecs_blocks'], s['gpccs_blocks']): s['stores'] for s in found['stores']},
                firmware_words=len(replay.NETB) // 4, list_stores=len(replay.LIST), words_in_the_tables=len(replay.TABLE_WORDS),
                offsets_from_stock_headers=len(replay.REGS), offsets_of_the_other_processor=len(alone))


# Registers whose loads are counted against the stock code: those that a stock wait looks at, and the read-backs of A4 and A5.
WAITED = (0x070000, 0x070004, 0x100c80, 0x140828, 0x404170, 0x409614, 0x40910c, 0x41a10c, 0x400700, 0x002640, 0x40060c, 0x409800)
ROUNDS = 60
# Waits of step 6 that never end: name in replay.py, register looked at, the store it follows, parts of that step's harness. In the order
# of its stuckN. How long the stock code waits for what is new here is in stock-sequence.json: 10 s; the probe gives up after 250 ms or 2 s.
ENDLESS = (('fb_flush', 0x070000, 0x070000, 'mm'), ('l2', 0x070004, 0x070004, 'mm', 'page'), ('space', 0x100c80, 0x070004, 'mm', 'page'),
           ('empty', 0x100c80, 0x100cbc, 'mm', 'page'), ('elpg', 0x140828, 0x17e828, 'mm', 'suspend'))


def store_steps(events):
    """[(store, us between it and the store before, loads of WAITED registers after it)] of a list of ('W', offset, value),
    ('R', offset) and ('D', us)."""
    out, us = [], 0
    for kind, *what in events:
        if kind == 'W':
            out.append([tuple(what), us, []])
            us = 0
        elif kind == 'D':
            us += what[0]
        elif kind == 'R' and out and what[0] in WAITED:
            out[-1][2].append(what[0])
    return out


# The waits that are new here: the stock code pauses longer and longer, and once more after an answer in the mailbox, which nouveau does not.
LATE_ANSWERS = (0x404170, 0x40060c, 0x409800)
CLEARED = 38                                                             # it looks 20 times whether the memories are cleared, and its harness counts both registers together
LOOKED = (0x000200, 0x100c80, 0x400500, 0x409840)                        # after these the probe looks at registers the stock code leaves alone
TRIO = (0x001100, 0x009084, 0x009088)
TEST_VA = replay.WINDOW_VA[0]
PARTS = ('mm', 'fifo', 'test', 'graphics', 'dump', 'leave', 'suspend')   # of the harness of ../gpu-first-command: everything but the channel
SIZES = ((0x40, 0x20), *stock_sequence.OTHER_SIZES)                      # in the first rounds; after them any that has room for the programs


def against_stock(exes, image, nm, numbers):
    """The linked probe and the stock C code side by side: in the rounds before ROUNDS a random word in every register of which the
    stock code keeps bits, random sizes of the memories of the processors, and waits of random length; in the rounds after that, one
    each of ENDLESS, and "ready" that does not come. Neither the reference in replay.py nor stock-sequence.json has a part in this.
    exes: the compiled stock code of ../gpu-first-command, of ../gpu-memory-path and of this step, and the reading back of the latest nvgpu.
    (stores compared, words of the tables compared, words in the processors compared, words stored that depend on what was loaded, loads
    before giving up, accesses compared without "ready")"""
    linked, window, block = replay.Linked(image, nm), replay.WINDOW, step7.BLOCK
    exe7, exe6, exe9, reader = exes
    where = [(step7.PLACE.get(n, block + 0xd0000),) * 2 for n in step7.PIECES]                               # what a channel needs stays empty
    side = {stock_sequence.FECS: 'fecs', stock_sequence.GPCCS: 'gpccs'}
    told = lambda store: replay.hidden(('gw', *store))[1:]               # no message shows a word of the firmware

    def ours(**knobs):
        """(events, printed values, the block and the memories of both processors when FECS is started) of the linked probe; a window
        access is ('r', va) or ('w', va, value)."""
        run = replay.Run(linked, dict(name='against the stock code', **knobs))
        board, start, found = run.b, run.b.start, []

        def started(who):
            if who == 'fecs':
                now = bytearray(bytes(board.ram))
                for address, word in board.dirty.items():                # the L2 is in front of the RAM
                    struct.pack_into('<I', now, address - block, word)
                found.append((bytes(now), {n: ({k: list(m) for k, m in f.memory.items()}, dict(f.tags)) for n, f in board.falcons.items()}))
            start(who)
        board.start = started
        run.go()
        require(not run.faults and not board.problems, f'{list(knobs)}: {run.faults or board.problems[:3]}')
        rename = {'g': lambda off: ('R', off) if off < window else ('r', off - window), 'd': lambda us: ('D', us),
                  'gw': lambda off, value: ('W', off, value) if off < window else ('w', off - window, value)}
        lines = board.shown.split('\n')
        return ([rename[e[0]](*e[1:]) for e in board.log if e[0] in rename],
                replay.parse(lines[lines.index(replay.BEGIN):lines.index(replay.TAIL)]), found)

    def stock(noise, busy, late, word, sizes, stuck=''):
        """(events without the pauses of the waits in LATE_ANSWERS, contents of the block): the stock code up to the graphics unit, then
        that which gives it its firmware, then that which switches off. busy, late: loads before the end of a wait, of those of the
        steps before and of those of this step."""
        log, memory = step7.run(exe7, where, f'noise{noise:x}', f'busy{busy}', *PARTS, regs={0x100c80: word})
        own = [r for r in stock_sequence.run(exe9, stock_sequence.FIRMWARE, *(f'{size:x}' for size in sizes), late, stuck) if r[0] == 'load']
        require(not any(kind == 'E' or kind == '=' and a for _, kind, a, _ in log) and (stuck or not any(r[1] == 'E' or r[1] == '=' and r[2] for r in own)),
                'the stock code reports an error')
        at = next(i for i, r in enumerate(log) if r[0] == 'leave')
        events, last = [], None
        for _, kind, a, b in (*log[:at], *(r for r in own if r[1] in 'RWU'), *log[at:]):
            if kind in 'RWrw':
                last = a
            if kind in 'RWUDrw' and not (kind == 'U' and last in LATE_ANSWERS):
                events.append(({'U': 'D'}.get(kind, kind), a, *([b] if kind in 'Ww' else [])))
        return events, memory

    def tail(events):
        """(ours, from M1 to S3: without the flush in the window test, which this project adds between B3 and B5, without the reading back
        of the firmware, and without what the probe loads for the record between the last answer and the pause of 10 ms; the reading back)"""
        find = lambda what, after=0: next(i for i in range(after, len(events)) if what(events[i]))
        first = [i for i, e in enumerate(events) if e[:2] == ('W', 0x000200)][4]              # ring off, ring on, F1, F2, M1
        last = find(lambda e: e[0] == 'W' and e[1] >> 12 == 0x137, first)                     # the PLL
        b3, b5 = (find(lambda e: e == ('w', TEST_VA, word)) for word in (0x55, 0))
        flush = [i for i in range(b3, b5) if events[i][:2] in (('W', 0x070000), ('R', 0x070000))]
        require([events[i] for i in flush if events[i][0] == 'W'] == [('W', 0x070000, 1)], 'not one flush between B3 and B5')
        v1 = find(lambda e: e[:2] == ('W', 0x409840))
        back = find(lambda e: e == ('W', stock_sequence.GPCCS_ALONE + 0x1c0, 0x02000000))
        question = [i for i, e in enumerate(events) if e[:2] == ('W', 0x409504)][-1]
        look = find(lambda e: e == ('R', 0x000100), question)
        looked = find(lambda e: e == ('D', 10000), look)
        kept = [e for i, e in enumerate(events[first:last], first) if i not in flush and not back <= i < v1 and not (look <= i < looked and e[0] == 'R')]
        return kept, [e for e in events[back:v1] if e[0] != 'R' or e[1] not in TRIO]

    def registers(pick, sizes):
        """Random words of the registers that say how much the memories hold, with these sizes, and of fb_mmu_ctrl."""
        some = lambda keep, bits: next(w for w in iter(lambda: pick.getrandbits(32) & keep | bits, None) if not replay.error_word(w))
        # As this model and the stock harness both answer: the queue has room and is empty until the first store.
        return some(0xff007fff, 0x00208000), some(0xffffff00, sizes[0]), some(0xffffff00, sizes[1])

    stores, tables, filled, seen, limits, record = 0, 0, 0, set(), {}, 0
    for n in (n for n in numbers if n < ROUNDS):
        pick = random.Random(n)
        busy, late = (0, 1, 100)[n] if n < 3 else pick.randrange(100), (0, 1, CLEARED)[n] if n < 3 else pick.randrange(CLEARED + 1)
        sizes = SIZES[n] if n < len(SIZES) else (pick.randrange(60, 256), pick.randrange(32, 256))
        word, *cfg = registers(pick, sizes)
        wanted, memory = stock(n, busy, late, word, cfg)
        waits = dict(dict.fromkeys(('fb_flush', 'l2', 'space', 'empty', 'elpg'), busy), **dict.fromkeys(('power', *replay.SAYS), late))
        # The stock harness counts the loads of both dmactl together; gr_engine_status is loaded once before the wait.
        waits.update(dict.fromkeys((w for w, name, *_ in replay.COUNTED if name in replay.CLEAR_WORDS), (late + 1) // 2), graphics=late + 1)
        there = pick.getrandbits(32)                                     # what the memories of the processors hold before
        events, v, found = ours(words=dict(fb_mmu_ctrl=word, fecs_cfg=cfg[0], gpc0_cfg=cfg[1]), there=there,
                                busy=dict(waits, **dict.fromkeys(('switch', 'switch2', 'graphics2'), 0)))
        require(v['PHASE'] == 18, 'the probe did not go through')
        kept, back = tail(events)
        made, stock_steps = store_steps(kept), store_steps(wanted)
        for k, (m, w) in enumerate(itertools.zip_longest(made, stock_steps, fillvalue=((0, 0), 0, []))):
            if m[0] == w[0] and m[1] >= w[1] and (m[0][0] in LOOKED or m[2] == w[2]):
                continue
            what = f'round {n}: store {k} is {told(m[0])}, stock {told(w[0])}'
            require(m[0] == w[0], what)
            require(m[1] >= w[1], f'{what}: {m[1]} us after the one before, stock {w[1]}')
            require(False, f'{what}: loads after it {m[2][:4]}..., {len(m[2])}; stock {w[2][:4]}..., {len(w[2])}')
        stores += len(made)
        seen |= {m[0] for m in made if m[0][0] == 0x100c80}
        # The window: the stock self-test, and one look after it.
        used, stock_used = [e for e in kept if e[0] in 'rw'], [e for e in wanted if e[0] in 'rw']
        require(used == [*stock_used, ('r', TEST_VA)], f'another use of the window: {used}, {stock_used}')
        # Every word of the tables and of the USERD, as the GPU finds them when FECS is started.
        require(len(found) == 1, 'FECS is not started once')
        (block_then, processors), = found
        require({piece for piece, _ in memory} <= replay.TABLE_SIZE.keys(), 'the stock code fills another piece')
        for piece, size in replay.TABLE_SIZE.items():
            words, first = {off: w for (p, off), w in memory.items() if p == piece}, step7.PLACE[piece] - block
            require(block_then[first:first + size] == b''.join(words.get(off, 0).to_bytes(4, 'little') for off in range(0, size, 4)),
                    f'{piece}: not the words of the stock code')
            tables += size // 4
        # The memories of both processors at that moment: the words the stock code leaves there, and what was there in the rest.
        ports = {base + at for base in side for at in (0x180, 0x184, 0x188, 0x1c0, 0x1c4)}
        held = stock_sequence.memories([e[1:] for e in wanted if e[0] == 'W' and e[1] in ports])
        for (base, kind), words in held.items():
            memories, tags = processors[side[base]]
            if kind == 'tag':
                require(tags == words, f'{side[base]}: other numbers of the blocks')
                continue
            now = memories[dict(code='imem', data='dmem')[kind]]
            require(all(w == words.get(4 * k, there) for k, w in enumerate(now)), f'{side[base]}: other words in its {kind}')
            filled += len(words)
        require(len(held) == 6, 'the stock code leaves a memory out')
        # The reading back, as the latest nvgpu does it: as many words as were stored.
        count = {k: len(words) for k, words in held.items()}
        wants = [('data', stock_sequence.GPCCS), ('data', stock_sequence.FECS), ('code', stock_sequence.GPCCS), ('code', stock_sequence.FECS)]
        rows = stock_sequence.run(reader, *(x for kind, base in wants for x in (
            kind, f'{stock_sequence.GPCCS_ALONE if base == stock_sequence.GPCCS else base:x}', 4 * count[base, kind])))
        require(back == [(kind, a, b) if kind == 'W' else (kind, a) for _, kind, a, b in rows], 'the firmware is read back in another way')
    # A wait of step 6 that never ends: as many loads as the stock code makes.
    for n in (n - ROUNDS for n in numbers if ROUNDS <= n < ROUNDS + len(ENDLESS)):
        wait, at, after, *parts = ENDLESS[n]
        events, _, _ = ours(never={(wait, 1)})
        loads = lambda steps: next(s[2].count(at) for s in steps if s[0][0] == after)
        log, _ = step6.run(exe6, [(step6.PLACE[p],) * 2 for p in step6.PIECES], f'stuck{n + 1}', *parts)
        want = loads(store_steps([(kind, a, *([b] if kind == 'W' else [])) for _, kind, a, b in log if kind in 'WR']))
        got = loads(store_steps(events))
        require(got == want, f'{wait}: {got} loads before giving up, stock {want}')
        limits[wait] = got
    # Without "ready": what the stock code then prints, the same registers in the same order.
    if ROUNDS + len(ENDLESS) in numbers:
        events, v, _ = ours(never={('ready', 1)})
        rows = [r for r in stock_sequence.run(exe9, stock_sequence.FIRMWARE, *(f'{size:x}' for size in SIZES[0]), 0, 'ready') if r[0] == 'load']
        rows = rows[next(i for i, r in enumerate(rows) if r[1] == 'E'):]
        want = [(kind, a, b) if kind == 'W' else (kind, a) for _, kind, a, b in (r for r in rows if r[1] in 'RW')]
        got = events[next(i for i, e in enumerate(events) if e == ('D', 10000) and ('W', 0x409100, 2) in events[:i]):]
        got = got[next(i for i, e in enumerate(got) if e == want[0]):][:len(want)]
        require(v['PHASE'] == 16 and len(want) > 40 and got == want, 'something else is recorded without "ready"')
        record = len(want)
    return stores, tables, filled, seen, limits, record


def insert_observer(work, inputs, texts, tag, done=None):
    """done: another stage, whose object is taken for a source that is the same there, with what it includes."""
    stage = work / tag
    stage.mkdir()
    pristine = mp.LAUNCH.read_text()
    header = '#include <mmc.h>\n#endif'
    call = '\tvideo_sync_all();\n\tstatus = do_bootefi_exec(image, NULL);'
    require(pristine.count(header) == pristine.count(call) == 1, 'launcher insertion points changed')
    launcher = stage / 'sd_diagnostic.c'
    launcher.write_text(pristine.replace(header, '#include <mmc.h>\n#include "observe.h"\n#endif')
                        .replace(call, call.replace('\n\tstatus', f'\n\t{replay.PROBE}();\n\tstatus')))
    for name, text in texts.items():
        (stage / name).write_text(text)
    (stage / WORDS).write_bytes(replay.NETB)

    def compiled(name, sources, flags):
        if done and all((work / done / s).read_bytes() == (stage / s).read_bytes() for s in sources):
            return work / done / name
        fw.compile_object(mp.RECIPE, stage / sources[0], stage / name, flags)
        return stage / name

    link = list(inputs)
    obj = compiled('diagnostic-observer.o', ('sd_diagnostic.c', H), ('-DMOCHA_SD_BOARD_PE', '-Werror'))
    fw.replace(link, work / 'diagnostic.o', obj)
    soc = compiled(OBJECTS[C], (C,), (*SOC_FLAGS, f'-I{stage}'))
    require(not run([pfx + 'nm', '-u', soc]).strip(), 'gpu-graphics.o depends on an external routine')
    require(sorted(run([pfx + 'nm', '--defined-only', '-g', soc]).split()[2::3]) == sorted(SOC),
            'gpu-graphics.o must export its sixteen routines only')
    at = link.index(str(obj))
    link.insert(at + 1, str(soc))
    require(link[:at] == inputs[:at] and link[at + 2:] == inputs[at + 1:] and
            inputs[at] == str(work / 'diagnostic.o') and len(link) == len(inputs) + 1,
            'more than one replaced launcher and one added object')
    require(not any(re.search(r'(ap_entry|parking_v1|resident|tegra124_late|query)[.]o$', x) for x in link),
            'AP component or MP query in the link')
    return link, dict(staged_launcher_sha256=sha(launcher), launcher_object_sha256=sha(obj),
                      soc_object_sha256=sha(soc))


def barriers(dis):
    """The dsb instructions of the routines for the block, counted. Unicorn executes them without effect, so their places are looked
    at here: none of the CPU's stores may reach a return without one, and no load of mocha_ram_look may be reached without one."""
    count = 0
    for fn, op in (('mocha_ram_fill', 'str'), ('mocha_ram_put', 'str'), ('mocha_ram_look', 'ldr')):
        rows = [(int(a, 16), *rest.split(None, 1)) for a, rest in re.findall(r'^\s*([\da-f]+):\s+[\da-f]{8}\s+(\S[^\n]*)$', dis(fn), re.M)]
        code = {a: (name, more[0] if more else '') for a, name, *more in rows if name != '.word'}
        plain = lambda name: re.sub('(eq|ne|cs|cc|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)$', '', name) if name not in ('b', 'bic', 'dsb') else name

        def after(a):
            """Where the instruction at a can lead: addresses, or None for the return."""
            name, more = code[a]
            if name.startswith('bx'):
                require(more.startswith('lr'), f'{fn}: {name} {more}')
                return [None] if name == 'bx' else [None, a + 4]
            jump = re.fullmatch('b(eq|ne|cs|cc|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)?', name)
            return [a + 4] if not jump else [int(more.split()[0], 16)] + ([a + 4] if jump[1] else [])

        def reached(start):
            """Everything that can run from the instructions of start on, up to the next dsb."""
            todo, seen = list(start), set()
            while todo:
                a = todo.pop()
                if a in seen or a is not None and code[a][0] == 'dsb':
                    continue
                seen.add(a)
                todo += after(a) if a is not None else []
            return seen

        touch = [a for a, (name, more) in code.items() if plain(name) == op and '[pc' not in more]
        require(touch, f'{fn}: no {op}')
        if op == 'str':
            require(None not in reached([n for a in touch for n in after(a)]), f'{fn}: returns without a dsb after its stores')
        else:
            require(not reached([min(code)]) & set(touch), f'{fn}: looks at the memory without a dsb before')
        fences = [more for name, more in code.values() if name == 'dsb']
        require(set(fences) == {'sy'}, f'{fn}: dsb {fences}')
        count += len(fences)
    return count


def cache_setting(image, nm):
    """The firmware's own mmu_set_region_dcache_behaviour, run in Unicorn on a first-level table of its own with the call that the
    probe makes: it must change the entry of the block and no other, to strongly ordered memory that is never executed."""
    import unicorn as uc
    from unicorn import arm_const as arm
    linked = replay.Linked(image, nm)
    m = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    m.ctl_set_cpu_model(arm.UC_CPU_ARM_CORTEX_A15)
    m.mem_map(linked.base, (len(linked.head) + 0xfff) & ~0xfff, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
    m.mem_write(linked.base, linked.head)
    table, data, stack = 0x20000000, 0x21000000, 0x22000000            # not the addresses of the tablet
    for at in (table, data, stack, replay.SENTINEL):
        m.mem_map(at, 0x10000)
    entries = [n << 20 | 0xc0e for n in range(4096)]                   # all of it cached: section, access allowed, write back
    m.mem_write(table, struct.pack('<4096I', *entries))
    m.mem_write(data, struct.pack('<I', table) * 1024)                 # wherever the global data keeps the address of the table
    for reg, value in ((arm.UC_ARM_REG_CPSR, 0x1d3), (arm.UC_ARM_REG_SP, stack + 0x8000), (arm.UC_ARM_REG_LR, replay.SENTINEL),
                       (arm.UC_ARM_REG_R9, data), (arm.UC_ARM_REG_R0, replay.BLOCK), (arm.UC_ARM_REG_R1, replay.BLOCK_SIZE),
                       (arm.UC_ARM_REG_R2, replay.UNCACHED)):
        m.reg_write(reg, value)
    m.emu_start(linked.addr('mmu_set_region_dcache_behaviour'), replay.SENTINEL, timeout=10 * 1000000)
    require(m.reg_read(arm.UC_ARM_REG_PC) == replay.SENTINEL, 'mmu_set_region_dcache_behaviour does not return')
    now = struct.unpack('<4096I', m.mem_read(table, 0x4000))
    changed = {n: '%08x' % w for n, w in enumerate(now) if w != entries[n]}
    # hardware: bits 1:0 section, 3:2 (C, B) and 14:12 (TEX) all 0 strongly ordered, bit 4 never executed, 11:10 access allowed
    require(changed == {replay.BLOCK >> 20: '%08x' % (replay.BLOCK | 0xc12)}, f'the cache setting changes {changed}')
    return {'%03x' % n: w for n, w in changed.items()}


def probe_functions(sym):
    return sorted(n for n in sym if re.fullmatch('(%s)([.]\\w+)*' % '|'.join(replay.PROBE_FUNCTIONS), n))


def linked_checks(work, sym, name):
    elf, start, texts = work / (name + '.elf'), sym['_start'], {}
    with (work / (name + '.bin')).open('rb') as image:           # the firmware itself; the RAM disk follows
        raw = image.read(sym['diagnostic_media'] - start)

    def at(symbol, n):
        off = sym[symbol] - start
        require(0 <= off <= len(raw) - n, 'symbol outside the raw image: ' + symbol)
        return raw[off:off + n]

    def dis(fn):
        if fn not in texts:
            texts[fn] = run([pfx + 'objdump', '--disassemble=' + fn, elf])
        return texts[fn]

    def branches(fn):
        """Branches that leave fn: (pc, mnemonic, target)."""
        return [(int(a, 16), op, target) for a, op, target in re.findall(
            r'^\s*([\da-f]+):\s+[\da-f]{8}\s+(b\w*)\s+[\da-f]+ <([^>+]+)>', dis(fn), re.M) if target != fn]

    def sequence(fn, expected):
        edges, out, idx = branches(fn), [], 0
        for target in expected:
            while idx < len(edges) and edges[idx][2] != target:
                idx += 1
            require(idx < len(edges), 'missing linked ' + fn + ' -> ' + target)
            out.append(dict(caller=fn, pc=hex(edges[idx][0]), callee=target, target=hex(sym[target])))
            idx += 1
        return out

    require(not any(re.search(r'mocha_(ap_|smc|mp_)|parking_v1|cpu_extra_aml|^resident_|^mocha_late', k)
                    for k in sym) and all('__wrap_' + x in sym for x in fw.WRAP) and not {
                'legacy_card_main_loop', 'start_windows', 'start_checked_sd', 'probe_write'} & sym.keys(),
            'unexpected AP, MP query or physical-media entry')
    for guard in ('__wrap_blk_dwrite', '__wrap_blk_derase'):
        require(at(guard, 8) == bytes.fromhex('0000a0e31eff2fe1'), 'physical block guard differs')
    aml = (mp.BASE / 'dsdt-1cpu.aml').read_bytes()[36:]
    absent = [m for m in MARKERS if m not in raw]
    require(at('cpu_aml', len(aml)) == aml and not absent and
            b'/EFI/BOOT/BOOTARM.EFI\0' in raw and b'blkmap %d:1\0' in raw,
            f'CPU0 table, observer text or guarded boot path missing {absent}')
    chain = sequence('__wrap_main_loop', (*mp.SOURCE_CHAIN[:-1], 'video_sync_all', replay.PROBE))
    targets = [t for _, _, t in branches('__wrap_main_loop')]
    require(targets.count(replay.PROBE) == 1 and targets.count('do_bootefi_exec') <= 1, 'ambiguous dispatch')
    locals_ = probe_functions(sym)
    callees = []
    for fn in locals_:
        text = dis(fn)
        callees += [t for _, _, t in branches(fn) if t not in locals_]
        require(not re.search(r'\t(blx\w*\s+r|bx\w*\s+(?!lr\b)|\w+\s+pc,)', text), 'indirect branch in ' + fn)
        require(fn != replay.PROBE or not re.search(r'\t(ldm|pop)\w*\s+[^\n]*pc|\tbx', text), 'the probe can return')
    require(set(callees) == set(OBSERVER_CALLS), f'probe calls {sorted(set(callees))}')
    ops, literals = [], set()
    for fn in SOC:
        text = dis(fn)
        require(not branches(fn), fn + ' branches out')
        require(not re.search(r'\b(sp|r9)\b', text), fn + ' uses the stack or the global data')
        ops += re.findall(r'^\s*[\da-f]+:\s+[\da-f]{8}\s+(\w+)', text, re.M)
        literals |= {int(w, 16) for w in re.findall(r'^\s*[\da-f]+:\s+([\da-f]{8})\s+[.]word', text, re.M)}
        immediate = lambda op: {int(w) & 0xffffffff for w in re.findall(r'\t%s\w*\s+r\d+, #(-?\d+)' % op, text)}
        require(not immediate('movt'), 'a literal split over movw and movt')         # the check below would not see it whole
        literals |= immediate('mov') | {~w & 0xffffffff for w in immediate('mvn')}
    odd = sorted(op for op in set(ops) if not ALLOWED.fullmatch(op))
    require(ops and not odd, f'gpu-graphics.c uses {odd}')
    require(barriers(dis) == ops.count('dsb'), 'a dsb outside the routines that need one')
    require(all(t in sym for t in TABLES), 'a table has no symbol')
    require(at(replay.FIRMWARE_SYMBOL, len(replay.NETB)) == replay.NETB and raw.count(replay.NETB[:256]) == 1, 'the firmware is not in the image once, as it is')
    wide = {v for v in literals if v > 0xffff} - {sym[t] for t in TABLES}            # their own addresses
    odd = sorted('%08x' % v for v in wide - designed_literals())
    require(not odd, f'gpu-graphics.c literal outside the designed set: {odd}')
    return chain, sorted(set(callees)), sorted(set(ops)), sorted('%08x' % v for v in wide) + ['&' + t for t in TABLES]


def coverage(work, sym, name, seen):
    """Every instruction of the probe and of gpu-graphics.c is in seen: it executed, condition true, at least once."""
    total, missed = 0, []
    for fn in (*probe_functions(sym), *SOC):
        text = run([pfx + 'objdump', '--disassemble=' + fn, work / (name + '.elf')])
        rows = [int(a, 16) for a, rest in re.findall(r'^\s*([\da-f]+):\s+[\da-f]{8}\s+(\S+)', text, re.M) if rest != '.word']
        require(rows, 'no code for ' + fn)
        total += len(rows)
        missed += [f'{fn}+{a - sym[fn]:#x}' for a in rows if a not in seen]
    require(not missed, f'never executed: {missed}')
    return total


def link(work, inputs, wrappers, texts, tag, how=fw.link, done=None):
    staged, objects = insert_observer(work, inputs, texts, 'stage-' + tag, done)
    sym = how(work, staged, tag, wrappers)
    nm = run([pfx + 'nm', '-n', '--defined-only', work / (tag + '.elf')])
    return staged, objects, sym, nm


def quick_link(work, inputs, name, extra_wrap):
    """The linker call of fw.link() for quick_inputs(). name.bin holds only what precedes the RAM disk."""
    args = shlex.split((fw.BOARD / '.u-boot.cmd').read_text().split(';')[1])
    flags, elf = args[:args.index('arch/arm/cpu/armv7/start.o')], work / (name + '.elf')
    flags[flags.index('-o') + 1] = elf
    run([flags[0], *(f'--wrap={s}' for s in (*fw.WRAP, *extra_wrap)), *flags[1:], inputs[0], '--whole-archive',
         *inputs[1:-2], '--no-whole-archive', *inputs[-2:]])
    sym = {p[2]: int(p[0], 16) for p in map(str.split, run([pfx + 'nm', '-n', '--defined-only', elf]).splitlines()) if len(p) == 3}
    start = sym['_start']
    raw = bytearray(b'\xff') * (sym['diagnostic_media'] - start)          # objcopy fills the room between two sections with ff
    with elf.open('rb') as image:
        header = image.read(52)
        table, (size, count) = struct.unpack_from('<I', header, 32)[0], struct.unpack_from('<2H', header, 46)
        for k in range(count):
            image.seek(table + k * size)
            _, kind, flags, address, offset, length = struct.unpack('<6I', image.read(24))
            if flags & 2 and kind != 8 and 0 <= address - start < len(raw):         # in memory, with contents
                image.seek(offset)
                part = image.read(min(length, len(raw) - (address - start)))
                raw[address - start:address - start + len(part)] = part
    (work / (name + '.bin')).write_bytes(raw)
    return sym


def quick_inputs(work, inputs, wrappers, texts, nm):
    """The inputs with a hole for the RAM disk: an object with the same section, symbols, size and alignment, but without the
    256 MB of zeros that every relink would copy twice. The unchanged sources must give the same symbols and the same code."""
    asm = (work / 'media.S').read_text()
    require(asm.count('%progbits') == 1, 'media.S has changed')
    (work / 'hole.S').write_text(asm.replace('%progbits', '%nobits'))
    fw.compile_object('arch/arm/lib/.crt0.o.cmd', work / 'hole.S', work / 'hole.o')
    quick = list(inputs)
    fw.replace(quick, work / 'media.o', work / 'hole.o')
    _, _, _, same = link(work, quick, wrappers, texts, 'quick', quick_link)
    require(same == nm and replay.Linked(work / 'quick.bin', nm).head == replay.Linked(work / 'firmware.bin', nm).head,
            'the quick link does not give the firmware')
    return quick



# What the lists of the earlier build scripts are made of.
LISTED = {'ways', 'limit', 'GATE_7', 'GATE_8', 'GATE_9', 'GATE_10', 'RESULT', 'EVENT', 'IDLE', 'QUIET', 'WANT_ENTRY', 'WANT_HEADER',
          'WANT_ZERO', 'PHASES', 'UNITS', 'PAGES', 'READY', 'REFUSED', 'START', 'LIVE', 'LOOK', 'LOOK_AGAIN', 'COUNT', 'SORT', 'MARKS',
          'LAST_AT', 'LINES', 'ZERO', 'TABLE', 'SOURCE', 'DIFFERS', 'MUTATIONS'}
KEPT = {MEMORY / 'build.py': 323, FIRST / 'build.py': 96, COPY / 'build.py': 19}     # hand-written mutations of theirs whose place is the same text here, each once
CHANGED = {('gpu-copy-engine', 'block compared before the rail is off'),                # the same place, but mgp_ram() is given more there
           ('gpu-first-command', 'graphics unit: word 4 may read as an error'),         # and these are about words the loop does not have here
           *(('gpu-copy-engine', f'copy engine: word {n} may read as an error') for n in (6, 7))}


def earlier(path):
    """The hand-written mutations of an earlier build script, for the files of this step. That script is read and not run, except for the
    list and what it is made of."""
    def name(node):
        first = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, 'target', None)
        return node.name if isinstance(node, ast.FunctionDef) else getattr(first, 'id', None)
    space = dict(C=C, H=H, require=require)
    listed = [node for node in ast.parse(path.read_text()).body if name(node) in LISTED]
    exec(compile(ast.Module(listed, []), str(path), 'exec'), space)                                      # noqa: S102, a pinned file
    return space['MUTATIONS']


def written(whole, table, entries):
    """The text of a table between its braces, and every number of the given kind that is written in it, outside the comments."""
    rows = re.search(r'%s(?:\[\d+\])+ = \{\n(.*?)\n\};' % table, whole, re.S)[1]
    return rows, list(re.finditer(entries, re.sub(r'/\*.*?\*/', lambda m: ' ' * len(m[0]), rows, flags=re.S)))


def routine(whole, name):
    """The text of one routine, from the line with its name to the brace that ends it."""
    found = re.findall(r'^[a-z][^\n]*\b%s\([^\n]*\)\n\{\n.*?^\}\n' % name, whole, re.M | re.S)
    require(len(found) == 1, f'{name}: {len(found)} routines')
    return found[0]


# The labels of the fixed stores 13..89 as gpu-graphics.c names them; without its own comment there: the debug port.
POKES = [*replay.LABELS, 'M1', 'M2', 'M3', 'M4', 'M5, M6', 'M7', 'M8', 'M9', 'L1', 'N1', 'P1', 'P2', 'P3', *replay.numbered('Q', 9), *replay.numbered('A', 7),
         'V1, W1, X1, X4, X7', 'V2', 'V3', 'V4', 'V5', 'W2', 'W3', 'X2, X5, X8', 'X3', 'X6', 'X9', *(f'debug port {n}' for n in range(1, 8)), 'D1', 'D2', 'D3', 'D4',
         'D1 back by the address of all GPCs', 'D2 back', 'D3 back by the address of all GPCs', 'D4 back', 'D1 back', 'D3 back']


def generated(texts):
    """The same few mistakes for every number in the tables, every store from T1 on, both stores through the window, every word that is
    filled in and every line of text."""
    out, whole = [], texts[C]

    def store(label, case, at, value):
        """case: the lines from the case on; at, value: address and value in them."""
        fixed = re.fullmatch(r'(?:0x)?[0-9a-f]+', value)
        return [(f'{label}: the next word is written', C, case, case.replace(f'MGP_REG(0x{at}) =', f'MGP_REG(0x{int(at, 16) + 4:08x}) =')),
                (f'{label}: one bit differs', C, case,
                 case.replace(f'= {value};', f'= {int(value, 0) ^ 0x100:#x};' if fixed else f'= ({value}) ^ 0x100;')),
                (f'{label}: not written', C, case, case.replace(f'MGP_REG(0x{at}) = {value};', ';'))]

    rows, found = written(whole, 'mgp_word_at', r'0x[0-9a-f]{6}(?=,)')
    require(len(found) == 131, f'mgp_word_at: {len(found)} numbers')
    out += [(f'mgp_word_at: number {n} is that of the next word', C, rows, f'{rows[:m.start()]}{int(m[0], 16) + 4:#08x}{rows[m.end():]}') for n, m in enumerate(found)]
    rows, found = written(whole, 'mgp_port', r'0x[0-9a-f]{6}|\b\d+\b')
    require(len(found) == 24, f'mgp_port: {len(found)} numbers')
    for n, m in enumerate(found):
        is_, data = int(m[0], 0), n // 4 in (0, 1, 4)
        what, new = (('starts one word later', is_ + 1), ('has only 100 words', 100) if data else ('has one word less', is_ - 1),
                     ('ends one word earlier', is_ - 1), ('is the next word', f'{is_ + 4:#x}'))[n % 4]
        out.append((f'mgp_port: port {n // 4} {what}', C, rows, f'{rows[:m.start()]}{new}{rows[m.end():]}'))
    pokes = re.findall(r'(\tcase (\d+):([^\n]*)\n\t\tMGP_REG\(0x(57[0-9a-f]{6})\) = ([^\n;]+);\n)', routine(whole, 'mocha_gpu_poke'))
    require([int(n) for _, n, *_ in pokes] == list(range(13 + len(POKES))), 'fixed stores')
    for (case, n, comment, at, value), label in zip(pokes[13:], POKES):
        require(f'/* {label}' in comment or label.startswith('debug port'), f'{label} is not store {n}')
        out += store(label, case, at, value)
        call = f'mocha_gpu_poke({n});'                                       # every store that observe.h asks for by its number in one place
        if texts[H].count(call) == 1:
            out.append((f'{label} not asked for', H, call, ';'))
    puts_ = re.findall(r'(\tcase (\d):[^\n]*\n\t\tMGP_REG\(0x(58[0-9a-f]{6})\) = (0x[0-9a-f]+|0);\n)', routine(whole, 'mocha_window_put'))
    require([n for _, n, _, _ in puts_] == list('01'), 'stores through the window')
    for (case, _, at, value), label in zip(puts_, ('B3', 'B5')):
        out += store(label, case, at, value)
    words = re.findall(r'(\tcase 0x([0-9a-f]{5}): return 0x([0-9a-f]{8});)', whole)
    require(len(words) == 3, f'{len(words)} words in the tables')
    for case, at, word in words:
        out += [(f'table word {at}: one bit differs', C, case, case.replace(word, f'{int(word, 16) ^ 0x100:08x}')),
                (f'table word {at}: 64 words further on', C, case, case.replace(at, f'{int(at, 16) + 256:x}'))]
    texts_ = re.findall(r'(\t*mgp_say\("((?:[^"\\]|\\.)*)"\);\n[^\n]*\n[^\n]*\n)', texts[H].replace('\n\n', '\n \n'))
    require(len(texts_) == texts[H].count('mgp_say("'), 'a line of text is not found')
    for n, (lines, text) in enumerate(texts_):
        lines = lines.replace('\n \n', '\n\n')
        out.append((f'text {n} not on the screen before it runs: {text}', H, lines, lines.replace('mgp_say(', 'puts(', 1)))
    return out


def at(file, name, *changes):
    """Mutations of one routine. Each change is its label, a piece of the routine that is in it once, and what stands there instead."""
    return [(label, file, name, piece, new) for label, piece, new in changes]


def limits(file, name, what, before, after='', macro='MGP_LOADS'):
    """One load or round more and one less than the routine allows. before, after: what stands around the name of the limit."""
    return at(file, name, (f'{what}: one too few', f'{before}{macro}{after}', f'{before}{macro} - 1{after}'),
              (f'{what}: one too many', f'{before}{macro}{after}', f'{before}{macro} + 1{after}'))


def without(file, name, *rows):
    """Mutations of one routine: a label and a piece that is left out."""
    return at(file, name, *((label, piece, '') for label, piece in rows))


IN_ROUTINES = [
    # ---- gpu-graphics.c: the firmware, its list and its ports
    *at(C, 'mocha_firmware_sum', ('sum: the last word left out', 'n >= 7097', 'n >= 7096'), ('sum: 31 bits of each word', 'bit < 32', 'bit < 31'),
        ('sum: another polynomial', '0xedb88320', '0x82f63b78'), ('sum: the firmware not looked at', 'sum ^= mgp_firmware[n];', 'sum ^= n;'),
        ('sum: always the first word', 'mgp_firmware[n]', 'mgp_firmware[0]')),
    *at(C, 'mocha_list_put', ('list: the last store missing', 'n >= 170', 'n >= 169'), ('list: only up to 0x40ffff', '0xfffe0003', '0xffff0003'),
        ('list: only from 0x410000 on', '(at & 0xfffe0003) == 0x00400000', '(at & 0xffff0003) == 0x00410000'),
        ('list: the value of the next store', '2 * n + 1', '2 * n + 3'), ('list: the address as its value', 'mgp_firmware[2 * n + 1]', 'at'),
        ('list: the next word of the unit', '0x57000000 + at', '0x57000004 + at')),
    *at(C, 'mocha_port_block', ('D3: the block of zeros without its number', 'block < 33', 'block < 32'), ('D4: the block of zeros without its number', 'block < 61', 'block < 60'),
        ('D3: no numbers of blocks', 'port == 2', 'port == 6'), ('D4: no numbers of blocks', 'port == 3', 'port == 6'),
        ('D3: numbers of blocks given to FECS', '0x5741a188', '0x57409188'), ('D4: numbers of blocks given to GPCCS', '0x57409188', '0x5741a188'),
        ('D3: blocks numbered from 1 on', '(0x5741a188) = block', '(0x5741a188) = block + 1'), ('D4: blocks numbered from 1 on', '(0x57409188) = block', '(0x57409188) = block + 1')),
    *at(C, 'mocha_port_put', ('parts: what is behind them instead of zeros', 'n < p[1] ? mgp_firmware[p[0] + n] : 0', 'mgp_firmware[p[0] + n]'),
        ('parts: no zeros behind them', 'n < p[2]', 'n < p[1]'), ('parts: from the second word on', 'p[0] + n]', 'p[0] + n + 1]'), ('parts: D4 not stored', 'port > 3', 'port > 2'),
        ('parts: stored to the word before the port', '0x57000000 + p[3]', '0x56fffffc + p[3]'), ('parts: always the first one', 'mgp_port[port]', 'mgp_port[0]')),
    *at(C, 'mocha_port_check', ('check: zeros behind a part not looked at', 'n >= p[2]', 'n >= p[1]'), ('check: what is behind a part wanted instead of zeros', '(n < words ? *at : 0)', '*at'),
        ('check: every word is right', 'if (word == (n < words ? *at : 0))', 'if (words)'), ('check: only the low half of a word looked at', 'if (word == (n < words ? *at : 0))', 'if (!((word ^ (n < words ? *at : 0)) & 0xffff))'),
        ('check: always the first part', 'mgp_port[port > 5 ? 0 : port]', 'mgp_port[0]'), ('check: another number for all other words', 'return 7;', 'return 8;')),
    *without(C, 'mocha_port_check', ('check: 0 not told', '\tif (!word)\n\t\treturn 1;\n'), ('check: all bits set not told', '\tif (word == 0xffffffff)\n\t\treturn 2;\n'),
             ('check: an error word not told', '\tif (word >> 20 == 0xbad)\n\t\treturn 3;\n'), ('check: the first word not told', '\tif (word == *(at - n))\n\t\treturn 4;\n'),
             ('check: the word before not told', '\tif (n && n <= words && word == at[-1])\n\t\treturn 5;\n'), ('check: the word behind not told', '\tif (n + 1 < words && word == at[1])\n\t\treturn 6;\n')),
    # ---- the block: tables, pattern, comparison
    *at(C, 'mgp_want', ('page table: the first entry missing', 'at >= 0x40008', 'at >= 0x40010'), ('page table: an entry 0', 'at >= 0x40008', 'at >= 0x40000'), ('page table: the last entry missing', 'at < 0x40088', 'at < 0x40080'),
        ('page table: an entry too many', 'at < 0x40088', 'at < 0x40090'), ('page table: the two words of an entry the wrong way round', 'at & 4 ? 0x00000001 : 0x00f40301 + (at - 0x40008) * 2', 'at & 4 ? 0x00f40301 + (at - 0x4000c) * 2 : 0x00000001'),
        ('page table: always the same page', ' + (at - 0x40008) * 2', ''), ('page table: every second page', '(at - 0x40008) * 2', '(at - 0x40008) * 4'), ('page table: entries not volatile', '? 0x00000001', '? 0'),
        ('page table: entries not valid', '0x00f40301', '0x00f40300'), ('USERD not cleared', 'piece >= 3', 'piece >= 4'), ('last quarter of the page table not cleared', 'piece < 8', 'piece < 7'),
        ('a piece more cleared before the USERD', 'piece >= 3', 'piece >= 2'), ('a piece more cleared behind the page table', 'piece < 8', 'piece < 9'), ('instance block not cleared', 'piece == 1 || ', ''),
        ('page directory not cleared', ' || piece == 2', ''), ('tables: two pages cleared', '0xf000', '0xe000'), ('tables: half a page cleared', '0xf000', '0xf800'), ('pattern: the same word everywhere', '(MGP_RAM + at) ^', '')),
    *at(C, 'mocha_ram_differs', ('comparison leaves out the last word', 'at < MGP_RAM_SIZE; at += 4', 'at < MGP_RAM_SIZE - 4; at += 4'), ('comparison leaves out every second word', 'at += 4', 'at += 8'),
        ('comparison of the lowest byte only', 'if (MGP_REG(MGP_RAM + at) != want)', 'if ((MGP_REG(MGP_RAM + at) ^ want) & 0xff)'), ('comparison always finds nothing', '\t\t\treturn at;\n', '\t\t\tcontinue;\n')),
    # ---- observe.h: the small routines
    *at(H, 'mgp_trio', ('trio: the last word not looked at', '18, 21', '18, 20'), ('trio: the words before it', '18, 21', '17, 20'), ('trio: bus_intr_0 not judged', '(v[MGP_TRIO] | ', '('),
        ('trio: save_0 not judged', 'v[MGP_TRIO + 1] | ', ''), ('trio: save_1 not judged', ' | v[MGP_TRIO + 2]', '')),
    *at(H, 'mgp_record', ('record: goes on however long it takes', ' && timer_get_us() - at < MGP_LOOKING', ''), ('record: half of the time', 'MGP_LOOKING', 'MGP_LOOKING / 2'), ('record: twice the time', 'MGP_LOOKING', '2 * MGP_LOOKING'),
        ('record: the first word left out', 'i = from', 'i = from + 1'), ('record: always the first word', 'mocha_gpu_word(i)', 'mocha_gpu_word(from)')),
    *at(H, 'mgp_ram', ('block: words that differ not counted from 0', '\tdst[0] = 0;\n', ''),
        ('block: place of the first word not recorded', 'dst[1] = at;', 'dst[1] = 0;'), ('block: what no word holds not set to 0', '\tdst[2] = 0;\n', ''), ('block: what the first word holds not recorded', 'mocha_ram_look(at)', '0'),
        ('block: looked at behind its end', '\tif (at < MGP_BLOCK_SIZE)\n\t\tdst[2]', '\tdst[2]'), ('block: the word behind each find left out', 'at + 4', 'at + 8'),
        ('block: comparison ends with the first find', 'mocha_ram_differs(at + 4)', 'MGP_BLOCK_SIZE')),
    *limits(H, 'mgp_idle', 'wait for the graphics unit', '(i = 0; i < ', ';'),
    *at(H, 'mgp_idle', *((f'graphics unit busy: word {n} may read as an error', 'if (mgp_error(now[k]))', f'if (k != {n} && mgp_error(now[k]))') for n in range(4)),
        ('graphics unit busy: one register not loaded', '53, 57', '53, 56'), ('graphics unit busy: other registers loaded', '53, 57', '49, 53'),
        ('graphics unit busy: error words do not end the wait', 'k < 4 || ', ''), ('graphics unit busy: does not matter whether it is on', '(now[1] & (1u << 12)) && ', ''),
        ('graphics unit busy: a context switch ignored', '!(now[2] & 0x8000) && ', ''), ('graphics unit busy: judged by the whole engine status', '!(now[2] & 0x8000)', '!now[2]'),
        ('graphics unit busy: ignored', ' && !(now[3] & 1)', ''), ('graphics unit busy: judged by the whole gr_engine_status', '!(now[3] & 1)', '!now[3]'), ('graphics unit busy: rounds not recorded', 'dst[0] = i;', 'dst[0] = 0;'), ('graphics unit busy: engine status not recorded', '\tdst[1] = now[2];\n', ''), ('graphics unit busy: gr_engine_status not recorded', '\tdst[2] = now[3];\n', ''),
        ('graphics unit busy: a wait that ended without it taken for good', 'i < MGP_LOADS && k == 4', 'k == 4'), ('graphics unit busy: an error word taken for good', 'i < MGP_LOADS && k == 4', 'i < MGP_LOADS')),
    # ---- N1, P1..P3
    *at(H, 'mgp_unit', ('P1 and P2 the wrong way round', 'mocha_gpu_poke(43);\n\tv[MGP_P + 1] = mocha_gpu_word(0);\n\tudelay(20);\n\tmocha_gpu_poke(44);', 'mocha_gpu_poke(44);\n\tv[MGP_P + 1] = mocha_gpu_word(0);\n\tudelay(20);\n\tmocha_gpu_poke(43);'),
        ('P1 not read back', 'v[MGP_P + 1] = mocha_gpu_word(0);', ';'), ('P2 not read back', 'v[MGP_P + 2] = mocha_gpu_word(0);', 'v[MGP_P + 2] = 0xf831112c;'),
        ('graphics unit: one word not looked at', '49, 53', '49, 52'), ('graphics unit: gate ignores the flags', 'mgp_flags(v + MGP_GR + 4) || ', '(mgp_flags(v + MGP_GR + 4), 0) || '),
        ('graphics unit: gate ignores error words', ' || i < 4', ''), ('graphics unit: gate ignores mc_enable', ' || v[MGP_P + 2] != 0xf831112c', ''), ('graphics unit: gate ignores gr_gpfifo_ctl', ' || v[MGP_P + 3] != 0x00010001', ''),
        ('graphics unit: refused, but goes on', 'return 0;', 'return 1;')),
    # ---- A1..A8 and the waits behind them
    *limits(H, 'mgp_prepare', 'wait for A3', 'MGP_A3, 74, 0x10, 0, '), *limits(H, 'mgp_prepare', 'wait for A6', 'MGP_A6, 74, 0x10, 0, '), *limits(H, 'mgp_prepare', 'wait for the memories', '(i = 0; i < ', ';'),
    *at(H, 'mgp_prepare', ('A2 before A1', 'mocha_gpu_poke(55);\n\tmocha_gpu_poke(56);', 'mocha_gpu_poke(56);\n\tmocha_gpu_poke(55);'), ('A3 before A2', 'mocha_gpu_poke(56);\n\tmocha_gpu_poke(57);', 'mocha_gpu_poke(57);\n\tmocha_gpu_poke(56);'),
        ('A5 before A4', 'mocha_gpu_poke(58);\n\tv[MGP_A4] = mocha_gpu_word(75);\n\tudelay(20);\n\tmocha_gpu_poke(59);', 'mocha_gpu_poke(59);\n\tv[MGP_A4] = mocha_gpu_word(75);\n\tudelay(20);\n\tmocha_gpu_poke(58);'),
        *((f'{label} not waited for', f'\tif (!mgp_poll(v + MGP_{label}, 74, 0x10, 0, MGP_LOADS))\n\t\treturn 0;\n', '') for label in ('A3', 'A6')),
        *((f'{label}: a request that is not granted taken for good', f'if (!mgp_poll(v + MGP_{label}, 74, 0x10, 0, MGP_LOADS))\n\t\treturn 0;', f'(void)mgp_poll(v + MGP_{label}, 74, 0x10, 0, MGP_LOADS);') for label in ('A3', 'A6')),
        *((f'{label}: another bit waited for', f'MGP_{label}, 74, 0x10,', f'MGP_{label}, 74, 0x02,') for label in ('A3', 'A6')), *((f'{label}: another register waited for', f'MGP_{label}, 74,', f'MGP_{label}, 75,') for label in ('A3', 'A6')),
        ('A4 read back from another word', 'v[MGP_A4] = mocha_gpu_word(75)', 'v[MGP_A4] = mocha_gpu_word(74)'), ('A5 read back from another word', 'v[MGP_A4 + 1] = mocha_gpu_word(75)', 'v[MGP_A4 + 1] = mocha_gpu_word(74)'),
        ('no pause after A4', '\tudelay(20);\n\tmocha_gpu_poke(59);', '\tmocha_gpu_poke(59);'), ('no pause after A5', '\tudelay(20);\n\tif (mgp_error(v[MGP_A4])', '\tif (mgp_error(v[MGP_A4])'),
        ('A4: an error word let through', 'mgp_error(v[MGP_A4]) || ', ''), ('A5: an error word let through', ' || mgp_error(v[MGP_A4 + 1])', ''),
        ('A7 before A6', '\tmocha_gpu_poke(60);\n', '\tmocha_gpu_poke(61);\n\tmocha_gpu_poke(60);\n'),
        ('list: number of stores does not start at 0', '\tv[MGP_LIST] = 0;\n', ''), ('list: the first store left out', 'v[MGP_LIST] = 0;', 'v[MGP_LIST] = 1;'), ('list: the last store not asked for', '< MGP_PAIRS', '< MGP_PAIRS - 1'),
        ('list: one number too many', '< MGP_PAIRS', '< MGP_PAIRS + 1'), ('list: goes on after an access that went wrong', '!mgp_trio(v) && ', ''), ('list: looked at the trio only at the end', 'while (!mgp_trio(v) && v[MGP_LIST] < MGP_PAIRS)\n\t\tmocha_list_put(v[MGP_LIST]++);',
         'while (v[MGP_LIST] < MGP_PAIRS)\n\t\tmocha_list_put(v[MGP_LIST]++);\n\t(void)mgp_trio(v);'), ('list: every store twice', 'mocha_list_put(v[MGP_LIST]++);', '{\n\t\tmocha_list_put(v[MGP_LIST]);\n\t\tmocha_list_put(v[MGP_LIST]++);\n\t}'),
        ('list: what went wrong not judged', '\tif (v[MGP_TRIO] | v[MGP_TRIO + 1] | v[MGP_TRIO + 2])\n\t\treturn 0;\n', ''), ('list: bus_intr_0 not judged', 'if (v[MGP_TRIO] | ', 'if ('),
        ('list: save_0 not judged', 'if (v[MGP_TRIO] | v[MGP_TRIO + 1] | ', 'if (v[MGP_TRIO] | '), ('list: save_1 not judged', ' | v[MGP_TRIO + 2])', ')'),
        ('memories: only that of FECS waited for', '76, 78', '76, 77'), ('memories: the wait does not look at FECS', '(v[MGP_CLEAR + 1] | v[MGP_CLEAR + 2]) & 6', 'v[MGP_CLEAR + 2] & 6'),
        ('memories: the wait does not look at GPCCS', '(v[MGP_CLEAR + 1] | v[MGP_CLEAR + 2]) & 6', 'v[MGP_CLEAR + 1] & 6'), ('memories: only bit 1', '& 6', '& 2'), ('memories: only bit 2', '& 6', '& 4'), ('memories: any bit', ' & 6)', ')'),
        ('memories: an error word of FECS does not end the wait', '\t\tif (mgp_error(v[MGP_CLEAR + 1]) || ', '\t\tif ('), ('memories: an error word of GPCCS does not end the wait', ' || mgp_error(v[MGP_CLEAR + 2]) ||\n', ' ||\n'),
        ('memories: no pauses', '\t\tudelay(20);\n\t}\n\tv[MGP_CLEAR] = i;', '\t}\n\tv[MGP_CLEAR] = i;'), ('memories: rounds not recorded', 'v[MGP_CLEAR] = i;', 'v[MGP_CLEAR] = 0;'), ('memories: not cleared, but goes on', 'i == MGP_LOADS || ', ''),
        ('memories: an error word of FECS let through', 'i == MGP_LOADS || mgp_error(v[MGP_CLEAR + 1]) || ', 'i == MGP_LOADS || '), ('memories: an error word of GPCCS let through', ' || mgp_error(v[MGP_CLEAR + 2]))\n\t\treturn 0;', ')\n\t\treturn 0;'),
        ('before D1: the unit not waited for', '\tif (!mgp_idle(v + MGP_CALM))\n\t\treturn 0;\n', ''), ('before D1: a busy unit let through', 'if (!mgp_idle(v + MGP_CALM))\n\t\treturn 0;', '(void)mgp_idle(v + MGP_CALM);'),
        ('sizes: one word not looked at', '78, 82', '78, 81'), ('before D1: flags not judged', '!mgp_flags(v + MGP_BEFORE) && ', '(mgp_flags(v + MGP_BEFORE), 1) && '),
        ('sizes: an error word of FECS let through', '!mgp_error(v[MGP_SIZE]) && ', ''), ('sizes: an error word of GPCCS let through', ' && !mgp_error(v[MGP_SIZE + 1])', ''),
        ('sizes: 59 blocks are enough for FECS', '>= 60', '>= 59'), ('sizes: 60 blocks are not enough for FECS', '>= 60', '>= 61'), ('sizes: 31 blocks are enough for GPCCS', '>= 32', '>= 31'), ('sizes: 32 blocks are not enough for GPCCS', '>= 32', '>= 33'),
        ('sizes: that of FECS not judged', ' &&\n\t       (v[MGP_SIZE] & 0xff) >= 60', ''), ('sizes: that of GPCCS not judged', ' && (v[MGP_SIZE + 1] & 0xff) >= 32', ''),
        ('sizes: other bits taken for blocks of FECS', '(v[MGP_SIZE] & 0xff)', 'v[MGP_SIZE]'), ('sizes: other bits taken for blocks of GPCCS', '(v[MGP_SIZE + 1] & 0xff)', 'v[MGP_SIZE + 1]')),
    # ---- D1..D4, reading back, V1
    *at(H, 'mgp_load', ('parts: the port not opened', '\tmocha_gpu_poke(80 + port);\n', ''), ('parts: the port opened for loads', '80 + port', '84 + port'), ('parts: every second block numbered', 'i & 63', 'i & 127'), ('parts: a number for every 32 words', 'i & 63', 'i & 31'),
        ('parts: blocks numbered by 128 words', 'i >> 6', 'i >> 7'), ('parts: the number behind the first word of a block', '\t\tif (!(i & 63))\n\t\t\tmocha_port_block(port, i >> 6);\n\t\tmocha_port_put(port, i++);\n',
         '\t\tmocha_port_put(port, i++);\n\t\tif ((i & 63) == 1)\n\t\t\tmocha_port_block(port, i >> 6);\n'), ('parts: words stored not counted', '\t\t++v[MGP_LOADED];\n', ''), ('parts: the trio looked at after every 32 words', 'i & 15', 'i & 31'),
        ('parts: the trio looked at after every 8 words', 'i & 15', 'i & 7'), ('parts: the trio not looked at behind the last word', '(!(i & 15) || i == words)', '!(i & 15)'), ('parts: the trio looked at only behind the last word', '(!(i & 15) || i == words)', 'i == words'),
        ('parts: goes on after an access that went wrong', 'return 0;', ';')),
    *at(H, 'mgp_back', ('read back: the port not opened', '\tmocha_gpu_poke(84 + port);\n', ''), ('read back: the port opened for stores', '84 + port', '80 + (port & 3)'), ('read back: the last word left out', 'i < words;', 'i < words - 1;'),
        ('read back: number of wrong words does not start at 0', '\tdst[0] = 0;\n', ''), ('read back: place of the first wrong word is 0 if there is none', 'dst[1] = words;', 'dst[1] = 0;'), ('read back: kind of the first wrong word not set to 0', '\tdst[2] = 0;\n', ''),
        ('read back: kind of the last wrong word not set to 0', '\tdst[3] = 0;\n', ''), ('read back: place of the first wrong word not recorded', '\t\t\t\tdst[1] = i;\n', ''), ('read back: kind of the first wrong word not recorded', '\t\t\t\tdst[2] = wrong;\n', ''),
        ('read back: kind of the last wrong word not recorded', '\t\t\tdst[3] = wrong;\n', ''), ('read back: the last wrong word taken for the first', 'if (!dst[0]++)', 'if (++dst[0])'), ('read back: wrong words not counted', 'if (!dst[0]++)', 'if (!dst[0] && (dst[0] = 1))'),
        ('read back: words not counted', '\t\t++v[MGP_CHECKED];\n', ''), ('read back: the trio looked at after every 32 words', '++i & 15', '++i & 31'), ('read back: the trio not looked at behind the last word', '(!(++i & 15) || i == words)', '!(++i & 15)'),
        ('read back: goes on after an access that went wrong', '&& mgp_trio(v))\n\t\t\treturn 0;', '&& mgp_trio(v))\n\t\t\t;'), ('read back: one port in the place of the next', '4 * port, wrong', '4 * (port ^ 1), wrong')),
    *at(H, 'mgp_install', *((f'{label}: the last word not {what}', old, new) for label, what, old, new in (
            ('D1', 'stored', '{ 449,', '{ 448,'), ('D2', 'stored', ' 479,', ' 478,'), ('D3', 'stored', '479, 64 * 32,', '479, 64 * 32 - 1,'), ('D4', 'stored', '64 * 60,', '64 * 60 - 1,'), ('D1', 'read back', '449, 64 * 32 }', '448, 64 * 32 }'),
            ('D3', 'read back', '64 * 32 }', '64 * 32 - 1 }'))),
        ('D3: a block of zeros without room for it', '& 0xff) > 32', '& 0xff) >= 32'), ('D4: a block of zeros without room for it', '& 0xff) > 60', '& 0xff) >= 60'), ('D3: no block of zeros with room for just one', '& 0xff) > 32', '& 0xff) > 33'),
        ('D4: no block of zeros with room for just one', '& 0xff) > 60', '& 0xff) > 61'), ('D3: block of zeros not read back', 'words[2] = words[5] = 64 * 33;', 'words[2] = 64 * 33;'), ('D3: block of zeros only read back', 'words[2] = words[5] = 64 * 33;', 'words[5] = 64 * 33;'),
        ('D3: room looked for in the other bits', '(v[MGP_SIZE + 1] & 0xff) > 32', 'v[MGP_SIZE + 1] > 32'), ('D4: room looked for in the other bits', '(v[MGP_SIZE] & 0xff) > 60', 'v[MGP_SIZE] > 60'),
        ('D3: room of the other processor', '(v[MGP_SIZE + 1] & 0xff) > 32', '(v[MGP_SIZE] & 0xff) > 60'), ('D4: room of the other processor', '(v[MGP_SIZE] & 0xff) > 60', '(v[MGP_SIZE + 1] & 0xff) > 32'),
        ('parts: number of words stored does not start at 0', '\tv[MGP_LOADED] = 0;\n', ''), ('read back: number of words does not start at 0', '\tv[MGP_CHECKED] = 0;\n', ''), ('D4 not stored', 'i < 4;', 'i < 3;'), ('D1 not stored', '(i = 0; i < 4;', '(i = 1; i < 4;'),
        ('parts: D4 first', 'mgp_load(v, i, words[i])', 'mgp_load(v, 3 - i, words[3 - i])'), ('parts: an access that went wrong let through', 'if (!mgp_load(v, i, words[i]))\n\t\t\treturn 0;', '(void)mgp_load(v, i, words[i]);'),
        *((f'{label} not read back', piece, new) for label, piece, new in (('D1', '!mgp_back(v, 4, words[4]) || ', ''), ('D2', '!mgp_back(v, 1, words[1]) || ', ''), ('D3', '!mgp_back(v, 5, words[5]) || ', ''), ('D4', ' || !mgp_back(v, 3, words[3])', ''))),
        *((f'{label}: an access that went wrong while reading back let through', f'!mgp_back(v, {port}, words[{port}])', f'(mgp_back(v, {port}, words[{port}]), 0)') for label, port in (('D1', 4), ('D2', 1), ('D3', 5), ('D4', 3))),
        ('read back: FECS first', '!mgp_back(v, 4, words[4]) || !mgp_back(v, 1, words[1])', '!mgp_back(v, 1, words[1]) || !mgp_back(v, 4, words[4])'),
        ('D1 always read again', 'v[MGP_BACK + 16] && !mgp_back(v, 0,', '!mgp_back(v, 0,'), ('D3 always read again', 'v[MGP_BACK + 20] && !mgp_back(v, 2,', '!mgp_back(v, 2,'),
        ('D1 never read again', '\tif (v[MGP_BACK + 16] && !mgp_back(v, 0, words[0]))\n\t\treturn 0;\n', ''), ('D3 never read again', '\tif (v[MGP_BACK + 20] && !mgp_back(v, 2, words[2]))\n\t\treturn 0;\n', ''),
        ('D1 again: an access that went wrong let through', '!mgp_back(v, 0, words[0])', '(mgp_back(v, 0, words[0]), 0)'), ('D3 again: an access that went wrong let through', '!mgp_back(v, 2, words[2])', '(mgp_back(v, 2, words[2]), 0)'),
        ('D1 wrong, but V1', '(v[MGP_BACK + 16] && v[MGP_BACK]) || ', ''), ('D2 wrong, but V1', ' || v[MGP_BACK + 4]', ''), ('D3 wrong, but V1', ' || (v[MGP_BACK + 20] && v[MGP_BACK + 8])', ''), ('D4 wrong, but V1', ' || v[MGP_BACK + 12])', ')'),
        ('D1 must be right by both addresses', '(v[MGP_BACK + 16] && v[MGP_BACK])', 'v[MGP_BACK + 16]'), ('D3 must be right by both addresses', '(v[MGP_BACK + 20] && v[MGP_BACK + 8])', 'v[MGP_BACK + 20]'),
        ('V1 before the firmware is read back', '\tmgp_say(" read back");\n', '\tmocha_gpu_poke(62);\n\tmgp_say(" read back");\n'), ('V1 left out', '\tmocha_gpu_poke(62);\n', ''), ('V1 read back from another word', 'mocha_gpu_word(82)', 'mocha_gpu_word(81)'),
        ('before the start: flags not judged', '!mgp_flags(v + MGP_START) && ', '(mgp_flags(v + MGP_START), 1) && '), ('before the start: flags not read', '!mgp_flags(v + MGP_START) && ', ''), ('before the start: the mailbox not judged', ' && !v[MGP_V1]', '')),
    # ---- the start and the answers
    *limits(H, 'mgp_answer', 'looks at the mailbox', '== ', macro='MGP_WAIT'),
    *at(H, 'mgp_answer', ('any word taken for "ready"', '(n ? word != 0 : word == 1)', 'word != 0'), ('only 1 taken for an answer', '(n ? word != 0 : word == 1)', 'word == 1'), ('"ready" judged by its lowest bit', 'word == 1', '(word & 1)'),
        ('an error word taken for an answer', '!mgp_error(word) && ', ''), ('an error word does not end the wait', ' || mgp_error(word)', ''), ('looks at the mailbox not counted', '++v[MGP_LOOKS] == MGP_WAIT', '++v[MGP_LOOKS] == 0'),
        ('every answer has its own 2 s', '\tfor (;;) {\n', '\tfor (v[MGP_LOOKS] = 0;;) {\n'), ('mailbox looked at without pauses', '\t\tudelay(20);\n', ''), ('mailbox looked at every 10 us', 'udelay(20)', 'udelay(10)'), ('another mailbox', 'mocha_gpu_word(82)', 'mocha_gpu_word(93)'),
        ('answers not recorded', '\tv[MGP_ANSWER + 2 * n] = word;\n', ''), ('time of an answer not recorded', '\tv[MGP_ANSWER + 2 * n + 1] = timer_get_us() - at;\n', ''), ('time of an answer without its start', 'timer_get_us() - at', 'timer_get_us()'),
        ('a wait without an answer taken for good', 'return said;', 'return 1;')),
    *at(H, 'mgp_start', ('looks at the mailbox do not start at 0', '\tv[MGP_LOOKS] = 0;\n', ''), ('clock read after the start', '\tat = timer_get_us();\n\tfor (i = 63; i < 67; ++i)\n\t\tmocha_gpu_poke(i);\n', '\tfor (i = 63; i < 67; ++i)\n\t\tmocha_gpu_poke(i);\n\tat = timer_get_us();\n'),
        ('FECS not started', 'i < 67', 'i < 66'), ('V2 left out', 'i = 63', 'i = 64'), ('FECS started before GPCCS', 'mocha_gpu_poke(i);', 'mocha_gpu_poke(i < 65 ? i : 131 - i);'), ('V3 before V2', 'mocha_gpu_poke(i);', 'mocha_gpu_poke(i > 64 ? i : 127 - i);'),
        ('both started twice', '\tif (!mgp_answer(v, 0, at))', '\tmocha_gpu_poke(65);\n\tmocha_gpu_poke(66);\n\tif (!mgp_answer(v, 0, at))'), ('goes on without "ready"', 'if (!mgp_answer(v, 0, at))\n\t\treturn;', '(void)mgp_answer(v, 0, at);'),
        ('started again without "ready"', 'if (!mgp_answer(v, 0, at))\n\t\treturn;', 'if (!mgp_answer(v, 0, at)) {\n\t\tmocha_gpu_poke(66);\n\t\treturn;\n\t}'),
        ('W1 left out', '\tmocha_gpu_poke(62);\n\tmocha_gpu_poke(67);\n', '\tmocha_gpu_poke(67);\n'), ('W3 before W2', 'mocha_gpu_poke(67);\n\tmocha_gpu_poke(68);', 'mocha_gpu_poke(68);\n\tmocha_gpu_poke(67);'), ('an answer to W3 waited for', '\tmocha_gpu_poke(68);\n', '\tmocha_gpu_poke(68);\n\t(void)mgp_answer(v, 1, at);\n'),
        ('the third question not asked', 'i < 4', 'i < 3'), ('the first question not asked', 'i = 1', 'i = 2'), ('a fourth question', 'i < 4', 'i < 5'), ('X1, X4, X7 left out', '\t\tmocha_gpu_poke(62);\n', ''), ('X2, X5, X8 left out', '\t\tmocha_gpu_poke(69);\n', ''),
        ('the same question three times', '69 + i', '70'), ('questions in another order', '69 + i', '73 - i'), ('X3 before X2', 'mocha_gpu_poke(69);\n\t\tmocha_gpu_poke(69 + i);', 'mocha_gpu_poke(69 + i);\n\t\tmocha_gpu_poke(69);'),
        ('next question without an answer', 'if (!mgp_answer(v, i, at))\n\t\t\treturn;', '(void)mgp_answer(v, i, at);')),
    # ---- the window test, as in ../gpu-memory-path but with one word, and what comes behind it
    *at(H, 'mgp_window', ('the CPU puts its word back, but goes on', '/* the GPU has written nothing: the CPU puts its own word back */\n\t\treturn;', '\n'),
        ('B5 not judged', ' || v[MGP_TEST + 7]', ''), ('flag at B5 let through', 'mgp_flagged(v) || v[MGP_TEST + 7]', '(mgp_flagged(v), 0) || v[MGP_TEST + 7]'),
        ('B5 not counted', '\t++v[MGP_STEPS];\n\tif (mgp_flags(v + MGP_READY)', '\tif (mgp_flags(v + MGP_READY)'), ('flags before N1 not judged', 'mgp_flags(v + MGP_READY) || ', '(mgp_flags(v + MGP_READY), 0) || '), ('flags before N1 not read', 'mgp_flags(v + MGP_READY) || ', ''),
        ('graphics unit refused, but A1 follows', ' || !mgp_unit(v))', ' || (mgp_unit(v), 0))'), ('not ready for the firmware, but D1 follows', 'if (!mgp_prepare(v))\n\t\tputs("\\nprepare: stopped, firmware not stored");\n\telse if', '(void)mgp_prepare(v);\n\tif'),
        ('firmware not right, but started', 'else if (!mgp_install(v))\n\t\tputs("\\nfirmware: stopped, not started");\n\telse\n\t\tmgp_start(v);', 'else {\n\t\t(void)mgp_install(v);\n\t\tmgp_start(v);\n\t}'), ('never started', '\t\tmgp_start(v);\n', '\t\t{ if (v[MGP_PHASE] == 77) mgp_start(v); }\n')),
    *at(H, 'mgp_memory', ('stop of the window test behind B1 not told', '< 13)', '< 12)'), ('a refused graphics unit told as a stop of the window test', '< 13)', '< 14)')),
    # ---- the looks, Q1..Q9 and the end
    *at(H, 'mgp_look', ('look: flags not read', '\t(void)mgp_flags(v + MGP_FLAGS);\n', ''), ('look: registers although nothing was started', '>= 16)\n\t\tmgp_record(v + MGP_FIRST', '>= 15)\n\t\tmgp_record(v + MGP_FIRST'),
        ('look: no registers without "ready"', '>= 16)\n\t\tmgp_record(v + MGP_FIRST', '>= 17)\n\t\tmgp_record(v + MGP_FIRST'), ('look: the last mailbox left out', '83, 108', '83, 107'), ('look: flags not read again', '\t(void)mgp_flags(v + MGP_FLAGS + 5);\n', ''), ('look: registers again although nothing was started', '>= 16)\n\t\tmgp_record(v + MGP_SECOND', '>= 15)\n\t\tmgp_record(v + MGP_SECOND'),
        ('look: no registers again without "ready"', '>= 16)\n\t\tmgp_record(v + MGP_SECOND', '>= 17)\n\t\tmgp_record(v + MGP_SECOND'), ('look: one register less again', '83, 87', '83, 86'), ('look: its time starts again', '\tudelay(10000);\n', '\tudelay(10000);\n\tat = timer_get_us();\n'),
        ('no answer: nothing more without "ready"', 'v[MGP_PHASE] == 16 || ', ''), ('no answer: nothing more without an answer to a question', ' || v[MGP_PHASE] == 17', ''), ('no answer: more although all were answered', 'v[MGP_PHASE] == 17)', 'v[MGP_PHASE] >= 17)'),
        ('no answer: more although nothing was started', 'v[MGP_PHASE] == 16 ||', 'v[MGP_PHASE] == 15 || v[MGP_PHASE] == 16 ||'), ('no answer: one register less', '108, 130', '108, 129'), ('no answer: the debug port asked 12 times', 'i < 13', 'i < 12'),
        ('no answer: the debug port asked however long it takes', 'i < 13 && timer_get_us() - at < MGP_LOOKING', 'i < 13'), ('no answer: one register inside less', 'i < 5', 'i < 4'), ('no answer: the registers inside from the second one on', '73 + i', '74 + i'),
        ('no answer: stack and program the wrong way round', '79 - (i & 1)', '78 + (i & 1)'), ('no answer: the debug port not read', 'mocha_gpu_word(130)', 'mocha_gpu_word(129)'), ('no answer: the debug port not asked', '\t\t\tmocha_gpu_poke(i < 5 ? 73 + i : 79 - (i & 1));\n', ''),
        ('fault record: for another bit', '1u << 28', '1u << 27'),
        ('fault record: always read', 'if ((v[MGP_FLAGS + 4] | v[MGP_FLAGS + 9]) & (1u << 28)) {', '{'), ('fault record: an error word taken for units', '!mgp_error(v[MGP_FAULT]) && ', ''), ('fault record: of the first unit in any case', '(v[MGP_FAULT] >> mgp_fault_unit[i] & 1)', '1'),
        ('fault record: always of the first unit', '58 + 4 * i, 62 + 4 * i', '58, 62'), ('fault record: the last unit left out', '(i = 0; i < 4;', '(i = 0; i < 3;'), ('fault record: of the last unit instead of the first', '\t\t\t\tbreak;\n', ''), ('fault record: which unit not recorded', 'mocha_gpu_word(57)', '1')),
    *at(H, 'mgp_quiet', ('Q1-Q9 although the graphics unit stays busy', 'if (!mgp_idle(v + MGP_QUIET))\n\t\treturn;', '(void)mgp_idle(v + MGP_QUIET);'), ('Q1-Q9 without a wait', '\tif (!mgp_idle(v + MGP_QUIET))\n\t\treturn;\n', ''), ('Q9 left out', '< 9', '< 8'),
        ('A1 after Q9', '< 9', '< 10'), ('Q1 left out', 'v[MGP_Q] = 0;', 'v[MGP_Q] = 1;'), ('Q1-Q9 in another order', '46 + v[MGP_Q]', '54 - v[MGP_Q]')),
    *at(H, 'mgp_gpu', ('graphics unit left as it is when its gate refused', '>= 13)', '>= 14)'), ('graphics unit switched off although it never was on', '>= 13)', '>= 12)'),
        ('L2 written back before Q1-Q9', '\tif (v[MGP_PHASE] >= 13)', '\tif (v[MGP_PHASE] >= 13)\n\t\tmocha_gpu_poke(41);\n\tif (v[MGP_PHASE] >= 13)'), ('look left out', '\tmgp_look(v);\n', '\tif (v[MGP_PHASE] == 77)\n\t\tmgp_look(v);\n')),
    # ---- the firmware before anything is switched on
    *at(H, 'mocha_gpu_graphics_probe', ('sum: starts at 0', 'v[MGP_SUM] = ~0u;', 'v[MGP_SUM] = 0;'), ('sum: the last word not asked for', 'i < MGP_WORDS', 'i < MGP_WORDS - 1'), ('sum: the first word not asked for', '(i = 0; i < MGP_WORDS', '(i = 1; i < MGP_WORDS'),
        ('sum: the first word again and again', 'mocha_firmware_sum(v[MGP_SUM], i)', 'mocha_firmware_sum(v[MGP_SUM], 0)'), ('sum: not inverted', '\tv[MGP_SUM] = ~v[MGP_SUM];\n', ''), ('sum: not judged', 'if (v[MGP_SUM] != MGP_CRC) {', 'if (0) {'), ('sum: another one wanted', '!= MGP_CRC', '!= (MGP_CRC ^ 1)'),
        ('another firmware, but goes on', 'nothing switched on");\n\t\tgoto show;\n\t}\n\n\t/* 1:', 'nothing switched on");\n\t}\n\n\t/* 1:'), ('another firmware: the power-down order runs', 'nothing switched on");\n\t\tgoto show;\n\t}\n\n\t/* 1:', 'nothing switched on");\n\t\tgoto restore;\n\t}\n\n\t/* 1:'),
        ('block: words that differ before the power comes on let through', 'if (v[MGP_RAM]) {', 'if (0) {')),
]
MUTATIONS = [
    *((f'fault record: another unit for words {58 + 4 * n}', H, 'mgp_fault_unit[4] = { 0x00, 0x04, 0x07, 0x06 };', f'mgp_fault_unit[4] = {{ {", ".join(units)} }};')
      for n, units in enumerate((('0x01', '0x04', '0x07', '0x06'), ('0x00', '0x05', '0x07', '0x06'), ('0x00', '0x04', '0x08', '0x06'), ('0x00', '0x04', '0x07', '0x05')))),
]


def placed(texts, entry):
    """A mutation of IN_ROUTINES with the text of the whole routine before and after."""
    label, file, name, piece, new = entry
    whole = routine(texts[file], name)
    require(whole.count(piece) == 1, f'{label}: {whole.count(piece)} times in {name}()')
    return label, file, whole, whole.replace(piece, new)


def mutations(texts):
    """All of them: what still fits of the lists in the build scripts of the three steps before; the two lists above; generated()."""
    out = []
    for path, count in KEPT.items():
        kept = [m for m in earlier(path) if texts[m[1]].count(m[2]) == 1 and (path.parent.name, m[0]) not in CHANGED and m not in out]
        require(len(kept) == count, f'{len(kept)} mutations of {path.parent.name} fit')
        out += [(m[0] + f' ({path.parent.name})' * (m[0] in {o[0] for o in out}), *m[1:]) for m in kept]
    made, found = {}, out + MUTATIONS + [placed(texts, entry) for entry in IN_ROUTINES] + generated(texts)
    for entry in found:                                                     # three of generated() stand in the lists as well
        made.setdefault((entry[1], texts[entry[1]].replace(*entry[2:])), entry)
    require(len(made) == len(found) - 3, f'{len(found) - len(made)} changes are there twice')
    return list(made.values())


# Additions on paths no scenario takes, and barriers left out: the replay passes them all, so each shows that another layer works.
LAST = '\tmgp_say("\\npll: off");\n'
UNREACHED = '\tif (v[MGP_PHASE] == 77)\n\t\t%s;\n' + LAST
CASE_89 = '\tcase 89:\t/* D3 back */'
CASE_90 = '\tcase 90: %s break;\n' + CASE_89
CONTROLS = [
    ('call to another firmware routine', H, LAST, UNREACHED % 'run_command("version", 0)'),
    ('indirect call', H, LAST, UNREACHED % '((void (*)(void))v[5])()'),
    ('one more designed store', H, LAST, UNREACHED % 'mocha_gpu_poke(9)'),
    ('one more start of a processor', H, LAST, UNREACHED % 'mocha_gpu_poke(66)'),
    ('one more store of the list', H, LAST, UNREACHED % 'mocha_list_put(0)'),
    ('direct store in observe.h', H, LAST, UNREACHED % '*(volatile u32 *)0x57002270 = 1'),
    ('store to another GK20A page', C, CASE_89, CASE_90 % 'MGP_REG(0x57022400) = 1;'),
    ('store to another word of a known GK20A page', C, CASE_89, CASE_90 % 'MGP_REG(0x57002278) = 1;'),
    ('store to the registers of a channel', C, CASE_89, CASE_90 % 'MGP_REG(0x57800030) = 0x800f4080;'),
    ('store to another word of the graphics unit', C, CASE_89, CASE_90 % 'MGP_REG(0x57400504) = 1;'),
    ('store to another word of FECS', C, CASE_89, CASE_90 % 'MGP_REG(0x57409104) = 0;'),
    ('store to another port of a processor', C, CASE_89, CASE_90 % 'MGP_REG(0x574091c8) = 0x01000000;'),
    ('store to the PMU', C, CASE_89, CASE_90 % 'MGP_REG(0x5710a100) = 2;'),
    ('store to another word of a known SoC page', C, CASE_89, CASE_90 % 'MGP_REG(0x60006008) = 1;'),
    ('store that clears the memory controller record', C, CASE_89, CASE_90 % 'MGP_REG(0x70019000) = 0x40;'),
    ('store through another page of the window', C, CASE_89, CASE_90 % 'MGP_REG(0x58002000) = 1;'),
    ('store through another word of the window page', C, CASE_89, CASE_90 % 'MGP_REG(0x58001a88) = 1;'),
    ('store to another word of the block', C, CASE_89, CASE_90 % 'MGP_REG(0xf40a0008) = 1;'),
    ('store to RAM outside the block', C, CASE_89, CASE_90 % 'MGP_REG(0xf4100000) = 1;'),
    ('look without its limit', C, '\tif (at >= MGP_RAM_SIZE)\n\t\treturn 0xdead0000u;\n', ''),
    ('one load behind the table', C, 'if (n < 131)', 'if (n < 132)'),
    ('list: one store behind its end', C, 'if (n >= 170)', 'if (n >= 171)'),
    ('list: any address of the GPU', C, 'if ((at & 0xfffe0003) == 0x00400000)', 'if (at < 0x01000000)'),
    ('sum: one word behind the firmware', C, 'if (n >= 7097)', 'if (n >= 7098)'),
    ('one block of a program too many', C, 'block < 61', 'block < 62'),
    ('stores through the ports for reading back', C, 'if (port > 3)', 'if (port > 5)'),
    ('a seventh port', C, 'if (port > 5 ||', 'if (port > 6 ||'),
    ('byte store', C, CASE_89, CASE_90 % '*(volatile unsigned char *)0x57000200 = 1;'),
    ('barrier in another routine', C, CASE_89, CASE_90 % '__asm__ volatile("dsb sy");'),
    ('no barrier after the fill', C, '\t\tMGP_REG(MGP_RAM + at) = mgp_want(at);\n\tMGP_DSB();\n',
     '\t\tMGP_REG(MGP_RAM + at) = mgp_want(at);\n'),
    ('no barrier before a look', C, '\tMGP_DSB();\n\treturn MGP_REG(MGP_RAM', '\treturn MGP_REG(MGP_RAM'),
    ('no barrier after 33', C, '= 0x33;\n\t\tMGP_DSB();\n', '= 0x33;\n'),
    ('no barrier after the word put back', C, 'MGP_REG(0xf4030000) = 0;\n\t\tMGP_DSB();\n', 'MGP_REG(0xf4030000) = 0;\n'),
    ('weaker barrier', C, '"dsb sy" : : : "memory"', '"dsb ishst" : : : "memory"'),
    ('call out of gpu-graphics.c', C, CASE_89, CASE_90 % '{ extern void udelay(unsigned long); udelay(1); }'),
    ('seventeenth exported routine', C, 'void mocha_gpu_poke(unsigned int op)\n',
     'void mocha_gpu_extra(void)\n{\n\tMGP_REG(0x57000200) = 0xc0010020;\n}\n\nvoid mocha_gpu_poke(unsigned int op)\n'),
]
REFUSE = ('objects', 'linked_checks', 'sweep', 'coverage')                   # the layers of which one must refuse a control
ORDER = {}                               # what nearest_first() needs; set before the worker processes start, which inherit it
TRIED = []                               # --tried


def listing(obj):
    """{routine: [[instruction, its offset, as it is printed]]} of an object file. In the first a jump has no target, a call names the
    routine and a literal its value, so that two versions differ there only where they do something else."""
    out = {}
    for line in run([pfx + 'objdump', '-dr', '--no-show-raw-insn', obj]).splitlines():
        if head := re.fullmatch(r'[\da-f]+ <(\S+)>:', line):
            rows = out[head[1]] = []
        elif symbol := re.fullmatch(r'\s+[\da-f]+: R_ARM_\w+\s+(\S+)', line):
            rows[-1][0] += ' ' + symbol[1]
        elif code := re.fullmatch(r'\s+([\da-f]+):\t(.*)', line):
            rows.append([re.sub(r'^(bl?\w*)\t[\da-f]+ <.*', r'\1', code[2]), int(code[1], 16), code[2]])
    for rows in out.values():
        at = {offset: text for text, offset, _ in rows}
        for row in rows:
            row[0] = re.sub(r'\[pc, #-?\d+\]\s*@ ([\da-f]+) <.*', lambda m: at.get(int(m[1], 16), m[0]), row[0])
    return out


def made_different(name, obj):
    """The addresses, in the unchanged link, of the instructions that are not in the object of a changed source or have others next to them."""
    places, after = set(), listing(obj)
    for routine, rows in ORDER['listings'][name].items():
        for k in (0, 2):                                                     # if only the target of a jump is another, 0 shows nothing
            a, b = [row[k] for row in rows], [row[k] for row in after.get(routine, [])]
            if a != b:
                break
        for kind, i, j, *_ in difflib.SequenceMatcher(None, a, b, False).get_opcodes() if a != b else ():
            if kind != 'equal':
                places |= {ORDER['sym'][routine] + row[1] for row in rows[max(0, i - (i == j)):j + (i == j)]}
    return places


def nearest_first(entry, obj):
    """The numbers of all scenarios in the order in which they are tried on a change: the first, then the others by how much they execute
    of what the compiler made different and few others execute, and by how short they are; in turn with the same order in which one of
    every way to end comes before the second of any. If a line about the number of loads has changed, those come first that go through the
    most rounds there or load a register of that line most often, long ones before short ones. If no instruction is different, an entry of
    a table is: then those that load what it was. Only the time depends on this order, and which scenario the receipt names."""
    _, name, old, new = entry
    lines = set(old.split('\n')) ^ set(new.split('\n'))
    traces, limit = ORDER['traces'], any(re.search('loads|mgp_wait', line, re.I) for line in lines)
    named = {replay.TABLE[int(n)] for line in lines for n in re.findall(r'\b\d+\b', line) if int(n) < len(replay.TABLE)}
    numbers = lambda text: collections.Counter(int(x, 16) for x in re.findall(r'0x[0-9a-f]+', text))
    changed, kind = made_different(name, obj), 0
    if not any(changed & t[0].keys() for t in traces.values()):
        changed, kind, limit = set(numbers(old) - numbers(new)), 1, False
    how_many = collections.Counter(x for t in traces.values() for x in changed & t[kind].keys())
    if limit:
        weight = {n: (max([0, *(t[0][x] for x in changed & t[0].keys()), *(t[1][x] for x in named)]), t[2]) for n, t in traces.items()}
    else:
        weight = {n: (sum(1 / how_many[x] for x in changed & t[kind].keys()) / t[2], -t[2]) for n, t in traces.items()}
    ranked, met, turn = sorted(traces, key=lambda n: (n == 0, weight[n], -n), reverse=True), collections.Counter(), {}
    for n in ranked:
        sc = replay.SCENARIOS[n]
        way = sc['stage'], sc.get('key', '-')[0], sc['verdict']
        turn[n], met[way] = met[way], met[way] + 1
    return ranked if limit else list(dict.fromkeys(itertools.chain(*zip(ranked, sorted(ranked, key=turn.get)))))


def rejected_by():
    """{mutation: the scenario that has rejected it before}: by the receipts of the earlier steps, by that of this step when it is verified,
    and by those of --tried. What was right there is only tried first here."""
    names, known = {sc['name']: n for n, sc in enumerate(replay.SCENARIOS)}, {}
    for receipt in (MEMORY / 'receipt.json', FIRST / 'receipt.json', COPY / 'receipt.json', RECEIPT, *TRIED):
        for m in json.loads(receipt.read_text())['mutations'] if receipt.is_file() else ():
            parts = m['replay'].split(': ')                                  # the name of the scenario, in which there may be a colon, and why
            found = [names[name] for name in (': '.join(parts[:k]) for k in range(len(parts), 0, -1)) if name in names]
            known.update({m['mutation']: n for n in found[:1]})
    return known


def replay_changed(image, nm, seen, texts, entry, order, obj):
    """The replay of a changed source: the first scenario as it is, the others without the two loops over the block unless the change is
    in the part of gpu-graphics.c that is about the block. A mutation counts as rejected only if one of these scenarios rejects it. A run that
    is the same in everything as the one of the unchanged probe is not checked again.
    order: the numbers of the scenarios; None: all, first the one that rejected_by() names, then by nearest_first()."""
    label, name, old, _ = entry
    loops, tried = name == C and texts[C].index(old) > texts[C].index(' * What must be at an offset of the block'), [0]
    replay.replay_all(image, nm, seen, tried, passed=ORDER['passed'])
    if order is None:
        if label in ORDER['known']:
            tried.append(ORDER['known'][label])
            replay.replay_all(image, nm, seen, tried[1:], loops, ORDER['passed'])
        order = nearest_first(entry, obj)
    replay.replay_all(image, nm, seen, [n for n in order if n not in tried], loops, ORDER['passed'])


def relink_one(work, inputs, wrappers, texts, tag, kind, entry, layers, order):
    """Relink one changed source and run the layers on it, up to the first that refuses it. Runs in a worker process; every file it makes
    carries the tag.
    order: see replay_changed()."""
    label, name, old, new = entry
    verdict, seen = {kind: label, 'file': name}, set() if 'coverage' in layers else None
    image = work / (tag + '.bin')
    checks = dict(replay=lambda: replay_changed(image, nm, seen, texts, entry, order, work / ('stage-' + tag) / OBJECTS[name]),
                  linked_checks=lambda: linked_checks(work, sym, tag), sweep=lambda: replay.sweep(image, nm, seen),
                  other_scenarios=lambda: replay.replay_all(image, nm, seen, sorted(set(range(len(replay.SCENARIOS))) - set(order)), False,
                                                            ORDER['passed']),
                  coverage=lambda: coverage(work, sym, tag, seen))
    try:
        try:
            _, _, sym, nm = link(work, inputs, wrappers, dict(texts, **{name: texts[name].replace(old, new)}), tag, quick_link, 'stage-quick')
        except ValueError as exc:
            return dict(verdict, objects=str(exc)[:300])
        except subprocess.CalledProcessError as exc:         # the compiler has said why on stderr
            return dict(verdict, broken=f'{Path(str(exc.cmd[0])).name} ended with {exc.returncode}')
        for layer in layers:
            try:
                checks[layer]()
                verdict[layer] = None
            except ValueError as exc:
                verdict[layer] = replay.masked(str(exc))
                if verdict[layer].startswith('symbol '):     # the change has made the compiler drop a function: nothing has run
                    return dict(verdict, broken=verdict.pop(layer))
                break
    finally:
        for leftover in work.glob(tag + '.*'):
            leftover.unlink()
        shutil.rmtree(work / ('stage-' + tag), ignore_errors=True)
    return verdict


def relinks(work, inputs, wrappers, texts, jobs, sym, traces, passed):
    """(mutations, controls). The replay alone must reject a mutation. A control passes the replay of a few scenarios that execute every
    instruction of the unchanged probe, and another layer must refuse it. Before the coverage may refuse one, all other scenarios
    have run on it and passed. sym, traces, passed: of the unchanged probe; the last are the fingerprints of its runs."""
    changes = mutations(texts)
    for label, name, old, new in changes + CONTROLS:
        require(texts[name].count(old) == 1 and new != old, f'{texts[name].count(old)} anchors: {label}')
    require(len({m[0] for m in changes + CONTROLS}) == len(changes + CONTROLS), 'two entries share a name')
    todo = [(f'mut{i}', 'mutation', m, ('replay',)) for i, m in enumerate(changes)] + \
           [(f'ctl{i}', 'control', c, ('replay', *REFUSE[1:3], 'other_scenarios', REFUSE[3])) for i, c in enumerate(CONTROLS)]
    ORDER.update(sym=sym, traces=traces, passed=passed, known=rejected_by(), listings={name: listing(work / 'stage-quick' / obj) for name, obj in OBJECTS.items()})
    enough = few({n: t[0].keys() for n, t in traces.items()})
    with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context('fork')) as pool:
        runs = [pool.submit(relink_one, work, inputs, wrappers, texts, *t, enough if t[1] == 'control' else None)
                for t in reversed(todo)]                                                                 # the controls take the longest
        out = [f.result() for f in reversed(runs)]
    done, controls = out[:len(changes)], out[len(changes):]
    broken = [v for v in out if 'broken' in v or 'mutation' in v and 'objects' in v]
    survivors = [v['mutation'] for v in done if v.get('replay', '') is None]
    missed = [v for v in controls if 'broken' not in v and (v.get('replay') is not None or v.get('other_scenarios') is not None or
              not any(v.get(k) for k in REFUSE))]
    if broken or survivors or missed:
        raise SystemExit(f'FAIL: no test, because it does not build: {broken}\nmutations survived the replay: {survivors}\n'
                         f'controls seen by the replay or refused by no layer: {missed}')
    return done, controls


LIMITS = [
    'Host linker, symbol and Unicorn checks only. No boot image was packed. Packing a field image is a '
    'separate step and needs the owner\'s consent, and so does any board run.',
    'NVIDIA\'s firmware is in the linked image and, while this script runs, in the folder for temporary files; it is nowhere else in this '
    'folder. An image with it is for this tablet only and must not leave this computer.',
    'Everything up to P3 and the way back from Q1 on ran on the board on 2026-12-24 (../gpu-first-command, ../gpu-copy-engine); the power-on '
    'and restore parts ran eight times. The start state was restored each time. That does not show that it always is.',
    'The firmware never ran on this tablet under this project. What it does after its start is not known from its words: they were not taken '
    'apart. From "start" on both processors work on their own, and FECS can change any register of the GPU. Nothing stops them before the '
    'rail goes off.',
    'The model of the two processors is my reading of three register headers and of the stock and nouveau drivers. It answers "ready" and '
    'three invented numbers. That the real one does so, when, and what its numbers are, is what the run is to show; the replay cannot.',
    'The stock kernel of this tablet lets the processors fetch their programs from memory through a boot loader, because its configuration '
    'has the PMU. Taken here is the other way of the same driver, in which the CPU stores every word. The replay shows that the words are '
    'the ones that way leaves in both processors; that it works on this tablet was not verified.',
    'The model executes nothing of the firmware. Its caches, L2, faults, errors and times are simplified. Every row of the criteria table '
    'has scenarios, except the two that only the board can show: that the tablet restarts by itself or the screen breaks up, and that an '
    'access never returns.',
    'No context is bound and no address of memory is given to the graphics unit. The page table shows the GPU the 16 pages of the USERD and '
    'nothing else, and the block of RAM is compared after the rail is off.',
    'What stands between the stock stores is this project\'s own: the flush in the window test, the reading back of all words before the '
    'start, the looks at the three error registers while the list and the firmware are stored, and the sizes of the memories being read '
    'before the first word instead of after the data.',
    'Unlike the stock code the probe loads most registers after it stores to them, gives up after 250 ms for each wait or 2 s from the '
    'start to the last answer instead of 10 s, ends a wait when the register does not answer, starts nothing when a word was read back '
    'wrong, and does not enable the interrupts of the GPU towards the CPU.',
    'A wait of the probe that goes on unchanged is answered by a few lines of C instead of the model, for as many rounds as the model says '
    'that nothing changes (Board.quiet). In the same way the accesses that store a part of the firmware or read it back are compared with those '
    'that the model has said beforehand (Board.part), up to the first other one; so are the calls that only compare the block. Of the calls '
    'that sum up the firmware the model only counts how many there are; the routine itself runs each time. The reference goes through every '
    'round and every word. The accesses, the times and the counts of both must be the same.',
    'Unicorn has no caches and no write buffers. That the CPU sees the memory itself rests on the cache setting of the firmware '
    '(cache_setting) and on the dsb instructions (barriers), not on the replay.',
    'The error record of the memory controller is read and never cleared: it keeps the first error until someone clears it.',
    'The GPU rail voltage is the regulator setting (nominal 1.10 V), not a measurement; the clock is that of '
    '../gpu-clock-init, whose voltage.py compares that setting with the stock voltage table.',
    'Waits are counted by the model as requested, not measured.',
    'GK20A state is not undone register by register: the restore clamps, resets and switches the rail off.',
]


def replay_part(image, nm, numbers):
    """What the replay says about these scenarios; for each how often it comes to which instruction, how often it loads which GK20A
    word, and how long it is; and the fingerprint of its run."""
    linked, seen, told, traces, passed = replay.Linked(image, nm), set(), {}, {}, {}
    for n in numbers:
        sc = replay.SCENARIOS[n]
        done = replay.Run(linked, sc, seen).go()
        told[n] = replay.check(done, sc)
        traces[n] = done.executed, collections.Counter(e[1] for e in done.b.log if e[0] == 'g'), len(done.b.log)
        passed[n] = replay.fingerprint(done)
    return told, traces, passed


def few(new):
    """The first scenario and a few others that execute whatever any scenario does. new: {number: the instructions it executes}."""
    chosen, left = [0], set().union(*new.values()) - new[0]
    while left:
        chosen.append(max(new, key=lambda n: (len(new[n] & left), -n)))
        left -= new[chosen[-1]]
    return chosen


def replays(work, sym, nm, jobs):
    """(scenarios in their order, their traces and fingerprints, sweep calls, instructions covered, other checks) of firmware.bin, side by
    side. The parts are the same for any number of jobs."""
    image, told, traces, passed, seen = work / 'firmware.bin', {}, {}, {}, set()
    parts, rounds = [range(k, len(replay.SCENARIOS), 80) for k in range(80)], range(ROUNDS + len(ENDLESS) + 1)
    exes = []
    for script, names in ((step7, ['physical']), (step6, ['physical']), (stock_sequence, ['stock', 'read'])):
        folder = work / f'stock-{len(exes)}'
        folder.mkdir()
        made = script.compile_all(folder, script.load_sources())
        exes += [made[n] for n in names]
    with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context('fork')) as pool, \
            concurrent.futures.ThreadPoolExecutor(1) as beside:
        runs = [pool.submit(replay_part, image, nm, part) for part in parts]
        stock = [pool.submit(against_stock, exes, image, nm, rounds[k::2 * jobs]) for k in range(2 * jobs)]
        own = beside.submit(replay.selftest, pool)
        calls = replay.sweep(image, nm, seen)
        for done in runs:
            for out, part in zip((told, traces, passed), done.result()):
                out.update(part)
        seen = seen.union(*(t[0] for t in traces.values()))
        stores, tables, filled, words, limits, record = zip(*(done.result() for done in stock))
        compared = dict(rounds=ROUNDS, stores=sum(stores), stores_that_depend_on_a_register=len(set().union(*words)),
                        table_words_compared=sum(tables), words_in_the_processors_compared=sum(filled), accesses_without_ready=sum(record),
                        loads_before_giving_up={k: v for part in limits for k, v in sorted(part.items())})
        checks = dict(own.result(), against_stock=compared, cache_setting=cache_setting(image, nm))
    require(told.keys() == traces.keys() == set(range(len(replay.SCENARIOS))), 'a scenario did not run')
    require(compared['loads_before_giving_up'].keys() == {wait for wait, *_ in ENDLESS} and compared['accesses_without_ready'], 'a wait was not compared')
    compared['loads_before_giving_up'] = {wait: compared['loads_before_giving_up'][wait] for wait, *_ in ENDLESS}
    return [told[n] for n in sorted(told)], traces, passed, calls, coverage(work, sym, 'firmware', seen), checks


def build(work, mutate=True, jobs=8):
    pins = {**mp.PINS, **{p: owner.PINS[p] for p in (mp.BASE / 'passive-acpi.c', mp.BASE / 'board-touch.dtb',
                                                     mp.BASE / 'dsdt-1cpu.aml', owner.GUARD)}}
    for path, expected in pins.items():
        mp.pin(path, expected)
    media, reference = mp.read_json(mp.RECEIPT), mp.read_json(mp.CONTROL / 'verification.json')
    require(media['sha256'] == mp.PINS[mp.SOURCE] and media['gpt_sha256'] == mp.GPT_HASH
            and reference['raw_sha256'] == mp.RAW_HASH
            and reference['map_sha256'] == mp.PINS[mp.CONTROL / 'firmware.nm'], 'input receipts disagree')
    stock = stock_checks()
    texts = {C: mp.regular(SOC_SIDE).read_text(), H: mp.regular(OBSERVER).read_text()}
    inputs, wrappers, _, _ = mp.prepare_control(work)
    staged, objects, sym, nm = link(work, inputs, wrappers, texts, 'firmware')
    chain, callees, soc_ops, literals = linked_checks(work, sym, 'firmware')
    cases, traces, passed, calls, executed, checks = replays(work, sym, nm, jobs)
    names = ('_start', 'diagnostic_media', '__wrap_main_loop', replay.PROBE, *SOC, *replay.STUBS, 'do_bootefi_exec')
    references = [p for folder in (HERE, FIRST, MEMORY) for p in sorted((folder / 'reference').rglob('*')) if p.is_file()]
    result = dict(
        format='mocha-gpu-graphics-firmware-1',
        scope='Offline link and replay of a GK20A probe that writes power state, the priv ring reset, the first clock setting, the '
              'stock FIFO reset and enable, the stock setup of the way to the memory, the graphics unit with the firmware of the stock file, its '
              'start and three questions to it, and one block of RAM; no image, no device.',
        physical_boot=False, image_packed=False, physical_values=None,
        firmware=dict(file=str(replay.FIRMWARE.relative_to(ROOT)), sha256=stock_sequence.FIRMWARE_SHA, words=len(replay.NETB) // 4,
                      words_sha256=hashlib.sha256(replay.NETB).hexdigest(), crc32='%08x' % replay.PACKED_SUM),
        sources={str(p.relative_to(ROOT)): sha(p) for p in dict.fromkeys(
                 (Path(__file__).resolve(), SOC_SIDE, OBSERVER, HERE / 'replay.py', HERE / 'stock_sequence.py', stock_sequence.DATA,
                  mp.LAUNCH, *SCRIPTS, replay.FIFO_STEP / 'stock-sequence.json', replay.MEMORY_STEP / 'stock-sequence.json',
                  replay.COMMAND_STEP / 'stock-sequence.json', replay.FIELD_FIFO, stock_sequence.CONFIG, FIRST / 'README.md',
                  step7.IDLE_FIELD, step7.MEMORY_FIELD, step7.KCONFIG, step7.OLD_NOUVEAU, *stock_sequence.CITED,
                  TRIAD / 'gpu-power-on/reference/palmas-regulator.c', TRIAD / 'gpu-clock-init/voltage.py',
                  TRIAD / 'gpu-idle-state/reference/clk_gk20a.c', step6.TREE, step6.UBOOT_CONFIG,
                  *before.SOURCES, *step6.SOURCES, *step7.SOURCES, *stock_sequence.SOURCES, *step7.MANUAL, *references))},
        stock=stock,
        link=dict(control_inputs=len(inputs), inputs=len(staged), replaced=['diagnostic.o'], added=[OBJECTS[C]],
                  control_raw_sha256=mp.RAW_HASH, raw_sha256=sha(work / 'firmware.bin'),
                  map_sha256=hashlib.sha256(nm.encode()).hexdigest(), **objects),
        symbols={k: hex(sym[k]) for k in names},
        linked_calls=chain, probe_callees=callees, soc_opcodes=soc_ops, soc_literals=literals,
        replay=cases, **checks, sweep_calls=calls, instructions_all_executed=executed,
        executed_by_scenarios=dict(all_of_them=len(cases), a_few_that_execute_as_much=len(few({n: t[0].keys() for n, t in traces.items()}))))
    require(not replay.tells(json.dumps(result)), 'words of the firmware in the receipt')          # before the part that takes long
    quick = quick_inputs(work, inputs, wrappers, texts, nm)
    for big in (*work.glob('control.*'), *work.glob('firmware.*'), work / 'media.o'):        # the relinks do not need them
        big.unlink()
    result['mutations'], result['controls'] = relinks(work, quick, wrappers, texts, jobs, sym, traces, passed) if mutate else ([], [])
    return dict(result, limits=LIMITS)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--no-mutations', action='store_true')
    ap.add_argument('--jobs', type=int, default=8, help='relinks at the same time')
    ap.add_argument('--scratch', default='/var/tmp', help='where the temporary files go; /dev/shm is much faster if 3 GB of memory are free')
    ap.add_argument('--tried', type=Path, action='append', default=[], metavar='RECEIPT',
                    help='an earlier receipt of this step: the scenario that rejected a mutation there is tried first, which saves time')
    args = ap.parse_args()
    TRIED.extend(args.tried)
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-graphics-', dir=args.scratch) as tmp, \
            contextlib.redirect_stdout(sys.stderr):           # the firmware helpers print progress
        result = build(Path(tmp), mutate=not args.no_mutations, jobs=args.jobs)
    text = json.dumps(result, indent=2) + '\n'
    require(not replay.tells(text), 'words of the firmware in the receipt')
    if args.verify:
        require(not args.no_mutations, '--verify runs the mutations')
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        print('OK: %d replay cases, %d mutations rejected, %d controls refused; raw %s' % (
            len(result['replay']), len(result['mutations']), len(result['controls']), result['link']['raw_sha256'][:16]))
    elif args.write:
        require(not args.no_mutations and not RECEIPT.exists(), 'receipt.json exists or mutations skipped')
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
