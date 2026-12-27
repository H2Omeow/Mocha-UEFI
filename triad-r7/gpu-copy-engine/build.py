#!/usr/bin/python3 -B
"""Offline link of the GK20A copy engine probe (../gpu-first-command plus one job for the copy engine in front of its command).
Never packs a boot image or media.

Starts from the identity control link that ../cpu-mp-field reproduces byte for
byte and makes the two changes ../gpu-board-facts made: the launcher is
recompiled so that observe.h runs right before do_bootefi_exec, and one object,
gpu-copy.o, is added right after it. Then:
  - stock checks: stock_sequence.py runs the stock code again, with the job a program would
    bring, and gives exactly stock-sequence.json; every GK20A offset of replay.py is that of
    the stock header, and so are the bits of the units and the three words of the memory
    controller's error record;
  - against the stock code: the linked probe and the compiled stock C code, with the same
    random register contents and the same length of all waits, make the same stores from
    M1 to the end apart from one flush this project adds to the window test, put the same
    words into the tables, the runlist, the ring, the job and the command, use the window the
    same way, load as often in every wait, and the probe never waits shorter;
  - object checks: gpu-copy.o has no imports and exports its twelve routines only;
  - link checks: only the launcher is replaced and gpu-copy.o added; every
    other input is the control's; no AP component or MP query;
  - linked checks: the Windows dispatch reaches the probe once; the probe calls
    only puts, printf, video_sync_all, udelay, timer_get_us,
    i2c_get_chip_for_busnum, dm_i2c_reg_read, dm_i2c_reg_write, flush_dcache_range,
    mmu_set_region_dcache_behaviour and the twelve gpu-copy.c routines, with no
    indirect call; gpu-copy.c calls nothing and uses only the plain instructions in
    ALLOWED; its literals are designed addresses and values (designed_literals()); a dsb stands
    between the RAM stores of the CPU and every return, and before each single look at the
    RAM, which Unicorn cannot show; the physical block write and erase stubs still return 0;
  - cache setting: the firmware's own mmu_set_region_dcache_behaviour, run in Unicorn on
    a table, changes the entry of the block and no other;
  - replay.py runs the linked probe in Unicorn against its board model;
  - replay.sweep() runs each gpu-copy.c routine alone with every small argument:
    the literals above only bound the page, this shows the exact addresses;
  - coverage: every instruction of the probe executed in a scenario or the sweep;
  - mutations of gpu-copy.c and observe.h, each relinked, must fail the replay. Those of
    ../gpu-memory-path/build.py and ../gpu-first-command/build.py whose place is still the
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
MEMORY, FIRST = TRIAD / 'gpu-memory-path', TRIAD / 'gpu-first-command'

SCRIPTS = {TRIAD / 'cpu-mp-field/build.py': '9d45b0e58b1ba4656a10392e789d6d8fd7e6144ab1734d2c38adacdf1edf13c3',
           TRIAD / 'gpu-fifo-enable/stock_sequence.py': '4ac2aa7c274fcbd19af2195c691972f02d1cd76af0f9a611c8f22e7bf14ec91a',
           MEMORY / 'stock_sequence.py': 'a8f7a242a91dd3ad1a23252f34bdae4cbcebc685941e3aaa942f9081257c33bd',
           FIRST / 'stock_sequence.py': '6be00e64ce0b5e21da612dae5887952aba3f3ed70bd9dd2c31d1eeee7a4e1bd4',
           # read, not run: see mutations() and rejected_by()
           MEMORY / 'receipt.json': '0362ee787c4220ad02fa5a275a85d83a5e50b4b4488fe9dc20317e9a60211a28',
           FIRST / 'receipt.json': 'e8b9cfe35dccfb46b6d04d68b7c7a45636e72c0ba8616ebeb034ae63e25ee18a',
           MEMORY / 'build.py': '35526ffd203413a4ba8b260b2032fda3543f79b812e9250a1a0a069808e63046',
           FIRST / 'build.py': 'ba18165ace16df38f55d6a791dc72ccfd13f6e1e4a468261b5a4f5fae2c8cce2'}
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
# The scripts of ../gpu-first-command and ../gpu-memory-path. The first runs the stock code with the job: this step's script has changed its tables.
step7, step6 = stock_sequence.step7, stock_sequence.step6
before = load('mocha_gpu_fifo_stock_sequence', TRIAD / 'gpu-fifo-enable/stock_sequence.py')

RECEIPT = HERE / 'receipt.json'
SOC_SIDE, OBSERVER = HERE / 'gpu-copy.c', HERE / 'observe.h'
C, H = SOC_SIDE.name, OBSERVER.name
OBJECTS = {C: 'gpu-copy.o', H: 'diagnostic-observer.o'}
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
    addresses = {replay.BOOT0, *loads, *(address for address, _, _ in stores), replay.BOOT0 + replay.WINDOW}
    values = {w for _, keep, bits in stores for w in (keep, bits)}
    # What the compiler makes of mgp_want() and mgp_source(): the words for the pages of the USERD follow from their places, counted from the
    # start of the block or from address 0; the first of the new entries of the page table; and where the lines of source 2 begin and end.
    entry, more, two = replay.PLACE['pt'] - replay.BLOCK + 8, replay.PLACE['pt'] + (replay.JOB_VA >> 9), sorted(replay.LANDS[1].values())
    folded = {replay.WANT[entry // 4] - 2 * entry, replay.WANT[entry // 4] - 2 * (replay.BLOCK + entry), -(replay.BLOCK + entry), -more,
              two[0], two[0] + replay.COPIES[1]['lines'] * replay.COPIES[1]['pitch_in']}
    return {*addresses, *(a & ~0xfff for a in addresses), *values, *(~w & 0xffffffff for w in values),
            0x57137fff, 0x5717efff,                                      # the compiler reaches 0x57137xxx as 0x57137fff - n
            0xdead0000, 0xffffffff,                                      # what an unknown number returns
            replay.BLOCK, replay.BLOCK_SIZE, replay.PATTERN, replay.BLOCK + replay.TEST_AT, *(w & 0xffffffff for w in folded),
            *replay.TABLE_WORDS, *(replay.WANT[at // 4] for at in replay.TABLE_WORDS)}


# Everything gpu-copy.c may be made of, with any condition: no call, no byte or multiple store, no coprocessor. A dsb only in the
# routines and places that barriers() checks.
ALLOWED = re.compile(r'dsb|(add|and|ands|asr|b|bics?|bx|cmn|cmp|eor|ldr|lsl|lsr|mov|movt|movw|mvn|orr|str|sub|tst|ubfx)'
                     r'(eq|ne|cs|cc|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)?')
TABLES = ('mgp_word_at', 'mgp_window_at', 'mgp_job', 'mgp_pages')
MARKERS = (b'begin schema=gpu-copy-engine/1\n\0', b'\nram: f4000000-f40fffff fill, check\0', b'\nram: does not hold, nothing switched on\0',
           b'\npower: 1 hold\0', b' 4 rail\0', b' 8 BOOT_0\0', b'\nrestoring\0', b'\nram: check\0',
           b'\nring: state differs, GPU not written\0', b'\npll: state differs, PLL not written\0',
           b'\npll: not used, clock left on bypass\0', b'\npll: sel_vco does not read 1, FIFO not written\0',
           b'\nfifo: state differs, FIFO not written\0', b'\nfifo: not as expected, F3-F16 not written\0',
           b'\nfifo: error word, stores stopped\0', b'\nmem: not as expected, window not bound\0',
           b'\nmem: not bound or not flushed, window not used\0', b'\nmem: not invalidated, window not used\0',
           b'\nwindow: not as expected, stopped\0', b'\nchannel: graphics unit or copy engine not as expected, no channel\0',
           b'\nchannel: not bound as expected, runlist not submitted\0', b'\nchannel: runlist not taken as expected, not started\0',
           b'\nstart: place in the ring is not 0, not started\0', b' G3\0', b' E3\0', b' no result: flush\0',
           b'\noff:\0', b' Q1-Q9\0', b' S1-S3\0', b'\npll: off\0', b' %08x\0', b'end sum=%08x\n\0',
           b'Mocha R7 | not continuing | hold POWER to switch off\n\0')


NEW_HEADERS = (stock_sequence.THERM, step7.NEWER / 'hw_timer_gk20a.h', stock_sequence.NEWER / 'hw_ce2_gk20a.h')       # what is loaded here for the first time


def stock_checks():
    """What replay.py takes for the stock code is what the stock code does, and its offsets and bits are those of the stock headers."""
    base, _, name, limits, first, each, _ = stock_sequence.fresh()
    require(stock_sequence.DATA.read_text() == stock_sequence.as_json(base, name, limits, first, each),
            'stock-sequence.json is not what the stock code does')
    headers = {n: text for source in (before, step6, step7) for n, text in source.load_sources().items() if n.startswith('hw_')}
    offsets = {}
    for text in (*headers.values(), *(p.read_text() for p in NEW_HEADERS)):
        for n, at, stride in re.findall(r'static inline u32 (\w+)_r\((?:void|u32 i)\)\s*\{\s*return (0x[0-9a-f]+)U?(?: \+ i\*(\d+))?;', text):
            place = int(at, 16), int(stride or 0)
            require(offsets.setdefault(n, place) == place, f'{n}_r is not the same in all headers')
    for short, off, full, index in replay.REGS:
        start, stride = offsets[full]
        require((index is None) == (stride == 0) and start + (index or 0) * stride == off, f'{short} is not at {off:06x} in the stock header')
    for units, bits in ((('pfb', 'l2', 'xbar', 'hub'), replay.MEMORY_PATH), (('pgraph', 'blg', 'perfmon'), replay.GRAPHICS)):
        require(sum(before.constants(headers, *(f'mc_enable_{u}_enabled_f' for u in units))) == bits, f'mc_enable bits of {units}')
    record = (MEMORY / 'reference/mc-errors/mcerr.h').read_text()
    at = [int(re.search(r'^#define %s\s+(0x[0-9a-fA-F]+)$' % n, record, re.M)[1], 16) for n in ('MC_INT_STATUS', 'MC_ERR_STATUS', 'MC_ERR_ADR')]
    require([replay.MC_CTRL & ~0xfff | a for a in at] == list(replay.MC_ERROR), 'error record of the memory controller')
    clients = re.search(r'mc_clients\[\] = \{\n(.*?)\n\};', (MEMORY / 'reference/mc-errors/mcerr-t12.c').read_text(), re.S)[1].split('\n')
    require([n for n, line in enumerate(clients) if '"gpu"' in line] == list(replay.MC_GPU_CLIENTS), 'client numbers of the GPU')
    engine = (stock_sequence.NOUVEAU / 'engine_ce_gk104.c').read_text()
    interrupt, error = (int(re.search(r'nvkm_rd32\(device, (0x\w+) \+ base\)%s' % after, engine)[1], 16) for after in (' & mask;', ';'))
    require(replay.LAUNCH_ERROR - replay.OFF['ce2_intr_status'] == error - interrupt, 'the error word of the copy engine is somewhere else')
    return dict(stock_accesses=len(base[0]), stock_stores=len(replay.WHOLE), words_in_the_tables=len(replay.TABLE_WORDS),
                words_copied=each, offsets_from_stock_headers=len(replay.REGS))


# Registers whose loads are counted against the stock code: those that a stock wait looks at, besides the two that show the graphics unit.
WAITED = (0x070000, 0x070004, 0x100c80, 0x140828, 0x002284, 0x002634, 0x002640, 0x002648)
ROUNDS = 60
# Waits of step 6 that never end: name in replay.py, register looked at, the store it follows, parts of that step's harness. In the order
# of its stuckN. How long the stock code waits for what is new here is in stock-sequence.json: 10 s; the probe gives up after 250 ms.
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


LATE_ANSWERS = (0x002284, 0x002634, 0x002640, 0x002648)                  # the waits that are new here: the stock code pauses longer and longer
AGAIN = (0x100c80, 0x100cb8, 0x100cbc)                                   # stored once more for each page that the stock code adds later
LOOKED = (0x000200, 0x100c80, 0x002270)                                  # after these the probe looks at registers the stock code leaves alone
FLAG_STORES = (0x002a00, 0x002100)                                       # E1, E2, E3: the stock code makes them whenever the interrupt comes


def against_stock(exe, exe6, image, nm, numbers):
    """The linked probe and the stock C code side by side: in the rounds before ROUNDS a random word in every register of which the
    stock code keeps bits, and waits of random length; in the rounds after that, one each of ENDLESS. Neither the reference in replay.py
    nor stock-sequence.json has a part in this. (stores compared, table words compared, words stored that depend on what was loaded,
    loads before giving up)"""
    linked, window, block = replay.Linked(image, nm), replay.WINDOW, stock_sequence.BLOCK
    where = [(stock_sequence.PLACE.get(n, block + 0xdd000),) * 2 for n in stock_sequence.PIECES]              # the spare runlist stays empty

    def ours(**knobs):
        """(events, printed values, what the GPU finds in the block at "start") of the linked probe; a window access is ('r', va) or
        ('w', va, value)."""
        run = replay.Run(linked, dict(name='against the stock code', **knobs))
        board, go, found = run.b, run.b.go, []

        def started(channel):
            now = bytearray(bytes(board.ram))
            for address, word in board.dirty.items():                    # the L2 is in front of the RAM
                struct.pack_into('<I', now, address - block, word)
            found.append(bytes(now))
            go(channel)
        board.go = started
        run.go()
        require(not run.faults and not board.problems, f'{knobs}: {run.faults or board.problems[:3]}')
        rename = {'g': lambda off: ('R', off) if off < window else ('r', off - window), 'd': lambda us: ('D', us),
                  'gw': lambda off, value: ('W', off, value) if off < window else ('w', off - window, value)}
        lines = board.shown.split('\n')
        return ([rename[e[0]](*e[1:]) for e in board.log if e[0] in rename],
                replay.parse(lines[lines.index(replay.BEGIN):lines.index(replay.TAIL)]), found)

    def stock(noise, busy, word):
        """(events without the repeated invalidations and without the pauses of the new waits, stores of the interrupt code, words loaded
        from ccsr_channel, contents)"""
        log, memory = step7.run(exe, where, f'noise{noise:x}', f'busy{busy}', *step7.PARTS, regs={0x100c80: word})
        require(not any(kind == 'E' or kind == '=' and a for _, kind, a, _ in log), 'the stock code reports an error')
        events, flags, last = [], [], None
        for part, kind, a, b in log:
            if part == 'isr':
                flags += [(a, b)] if kind == 'W' else []
                continue
            if kind in 'RWrw':
                last = None if part in ('ring', 'result') and kind in 'RW' and a in AGAIN else a
            if kind in 'RWUDrw' and last is not None and not (kind == 'U' and last in LATE_ANSWERS):
                events.append(({'U': 'D'}.get(kind, kind), a, *([b] if kind in 'Ww' else [])))
        return events, flags, [b for _, kind, a, b in log if (kind, a) == ('R', step7.BUSY)], memory

    def tail(events):
        """Ours, from M1 to S3: without E1..E3, without the flush in the window test, which this project adds between B3 and B5, and
        without what the probe loads for the record between "start" and the pause of 10 ms."""
        first = [i for i, e in enumerate(events) if e[:2] == ('W', 0x000200)][4]              # ring off, ring on, F1, F2, M1
        last = next(i for i, e in enumerate(events) if i > first and e[0] == 'W' and e[1] >> 12 == 0x137)     # the PLL
        start = next(i for i, e in enumerate(events) if e == ('w', replay.PUT_VA, 2))
        looked = next(i for i, e in enumerate(events) if i > start and e == ('D', 10000))
        b3, b5 = (next(i for i, e in enumerate(events) if e == ('w', replay.TEST_VA, word)) for word in (0x55, 0))
        flush = [i for i in range(b3, b5) if events[i][:2] in (('W', 0x070000), ('R', 0x070000))]
        require([events[i] for i in flush if events[i][0] == 'W'] == [('W', 0x070000, 1)], 'not one flush between B3 and B5')
        kept = ([e for i, e in enumerate(events[first:start + 1], first) if i not in flush] +
                [e for e in events[start + 1:looked] if e[0] != 'R'] + events[looked:last])
        return ([e for e in kept if e[0] != 'W' or e[1] not in FLAG_STORES], [e[1:] for e in kept if e[0] == 'W' and e[1] in FLAG_STORES])

    def seed(pick):
        """A seed with which the second random word of ccsr_channel in the stock program has 0 in bits 19:16, as C1 leaves them, and the
        third has 0 in bit 10, which only takes orders. With other words the probe would stop at a gate."""
        wide = 0xffffffffffffffff
        while True:
            number, words = pick.getrandbits(32), []
            noise = 0x9e3779b97f4a7c15 ^ number * 0x2545f4914f6cdd1d & wide
            for _ in range(3):
                noise ^= noise << 13 & wide
                noise ^= noise >> 7
                noise ^= noise << 17 & wide
                words.append(noise >> 20 & 0xffffffff)
            if not words[1] >> 16 & 15 and not words[2] >> 10 & 1:
                return number, words

    stores, tables, seen, limits = 0, 0, set(), {}
    for n in (n for n in numbers if n < ROUNDS):
        pick = random.Random(n)
        # As this model and the stock harness both answer: the queue has room and is empty until the first store.
        word = next(w for w in iter(lambda: pick.getrandbits(32) & 0xff007fff | 0x00208000, None) if not replay.error_word(w))
        busy = (0, 1, 100)[n] if n < 3 else pick.randrange(100)
        noise, expected = seed(pick)
        wanted, flags, channel, memory = stock(noise, busy, word)
        require(channel == expected, f'ccsr_channel was loaded as {channel}, expected {expected}')
        answers = {}
        for label, found in zip(('C1', 'C3', 'K1'), channel):
            answers.update(replay.nth(label, 'ccsr_channel', 0, found))    # the load that belongs to the store
        waits = dict.fromkeys(('fb_flush', 'l2', 'space', 'empty', 'elpg', 'runlist', 'preempt'), busy)
        events, v, block_at_start = ours(words=dict(fb_mmu_ctrl=word), nth=answers,
                                         busy=dict(waits, **dict.fromkeys(('engine0', 'engine1', 'switch', 'graphics'), 0)))
        require(v['PHASE'] == 18, 'the probe did not go through')
        kept, made_flags = tail(events)
        require(made_flags == flags, f'other flags are cleared: {made_flags}, {flags}')
        made, stock_steps = store_steps(kept), store_steps(wanted)
        for k, (m, w) in enumerate(itertools.zip_longest(made, stock_steps, fillvalue=((0, 0), 0, []))):
            what = 'store %d is %06x=%08x, stock %06x=%08x' % (k, *m[0], *w[0])
            require(m[0] == w[0], what)
            require(m[1] >= w[1], f'{what}: {m[1]} us after the one before, stock {w[1]}')
            require(m[0][0] in LOOKED or m[2] == w[2], f'{what}: loads after it {m[2][:4]}..., {len(m[2])}; stock {w[2][:4]}..., {len(w[2])}')
        stores += len(made) + len(flags)
        seen |= {m[0] for m in made if m[0][0] in (0x100c80, step7.BUSY)}
        # The window: the stock self-test, then the probe only reads, then the stock way to start, then it only reads.
        used, stock_used = [e for e in kept if e[0] in 'rw'], [e for e in wanted if e[0] in 'rw']
        again = 5 + 1 + len(replay.PAGES_READ)
        require([used[:5], used[again:again + 3]] == [stock_used[:5], stock_used[5:]] and
                not any(e[0] == 'w' for e in used[5:again] + used[again + 3:]), f'another use of the window: {used}, {stock_used}')
        # Every word of the tables, the USERD, the runlist, the ring, the job and the command, as the GPU finds them at "start".
        require(len(block_at_start) == 1, 'not started once')
        require({piece for piece, _ in memory} <= replay.TABLE_SIZE.keys(), 'the stock code fills the result page, a source, a target or a second runlist')
        for piece, size in replay.TABLE_SIZE.items():
            words = {off: w for (p, off), w in memory.items() if p == piece}
            for (p, off), (found, here) in step7.OWN.items():
                if p == piece:
                    require(words.get(off) == found, f'{piece} {off:x}: not the stock word that this project replaces')
                    words[off] = here
            first = stock_sequence.PLACE[piece] - block
            require(block_at_start[0][first:first + size] == b''.join(words.get(off, 0).to_bytes(4, 'little') for off in range(0, size, 4)),
                    f'{piece}: not the words of the stock code')
            tables += size // 4
    # A wait of step 6 that never ends: as many loads as the stock code makes.
    for n in (n - ROUNDS for n in numbers if n >= ROUNDS):
        wait, at, after, *parts = ENDLESS[n]
        events, _, _ = ours(never={(wait, 1)})
        loads = lambda steps: next(s[2].count(at) for s in steps if s[0][0] == after)
        log, _ = step6.run(exe6, [(step6.PLACE[p],) * 2 for p in step6.PIECES], f'stuck{n + 1}', *parts)
        want = loads(store_steps([(kind, a, *([b] if kind == 'W' else [])) for _, kind, a, b in log if kind in 'WR']))
        got = loads(store_steps(events))
        require(got == want, f'{wait}: {got} loads before giving up, stock {want}')
        limits[wait] = got
    return stores, tables, seen, limits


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

    def compiled(name, sources, flags):
        if done and all((work / done / s).read_bytes() == (stage / s).read_bytes() for s in sources):
            return work / done / name
        fw.compile_object(mp.RECIPE, stage / sources[0], stage / name, flags)
        return stage / name

    link = list(inputs)
    obj = compiled('diagnostic-observer.o', ('sd_diagnostic.c', H), ('-DMOCHA_SD_BOARD_PE', '-Werror'))
    fw.replace(link, work / 'diagnostic.o', obj)
    soc = compiled('gpu-copy.o', (C,), SOC_FLAGS)
    require(not run([pfx + 'nm', '-u', soc]).strip(), 'gpu-copy.o depends on an external routine')
    require(sorted(run([pfx + 'nm', '--defined-only', '-g', soc]).split()[2::3]) == sorted(SOC),
            'gpu-copy.o must export its twelve routines only')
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
    require(ops and not odd, f'gpu-copy.c uses {odd}')
    require(barriers(dis) == ops.count('dsb'), 'a dsb outside the routines that need one')
    require(all(t in sym for t in TABLES), 'an offset table has no symbol')
    wide = {v for v in literals if v > 0xffff} - {sym[t] for t in TABLES}            # their own addresses
    odd = sorted('%08x' % v for v in wide - designed_literals())
    require(not odd, f'gpu-copy.c literal outside the designed set: {odd}')
    return chain, sorted(set(callees)), sorted(set(ops)), sorted('%08x' % v for v in wide) + ['&' + t for t in TABLES]


def coverage(work, sym, name, seen):
    """Every instruction of the probe and of gpu-copy.c is in seen: it executed, condition true, at least once."""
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


# What the list of ../gpu-first-command/build.py is made of. That of ../gpu-memory-path/build.py has everything in it.
LISTED = {'ways', 'limit', 'GATE_7', 'GATE_8', 'GATE_9', 'GATE_10', 'RESULT', 'EVENT', 'IDLE', 'QUIET', 'WANT_ENTRY', 'WANT_HEADER',
          'WANT_ZERO', 'PHASES', 'MUTATIONS'}
KEPT = {MEMORY / 'build.py': 316, FIRST / 'build.py': 237}               # hand-written mutations of theirs whose place is the same text here, each once
CHANGED = {'G3 read back at once',                                       # the same text, but its word 18 of the window is another one here
           'block compared before the rail is off',                      # mgp_ram() is given more here
           'MMU fault that comes late not recorded', 'MMU fault that goes away not recorded'}     # the later list has both as "has no record"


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
    rows = re.search(r'%s\[\d+\] = \{\n(.*?)\n\};' % table, whole, re.S)[1]
    return rows, list(re.finditer(entries, re.sub(r'/\*.*?\*/', lambda m: ' ' * len(m[0]), rows, flags=re.S)))


def generated(texts):
    """The same few mistakes for every number in the tables, every store from T1 on, every use of the window, every word that is filled in
    and every line of text."""
    out, whole = [], texts[C]
    body = lambda name: whole[whole.index(name + '('):whole.index('\n}\n', whole.index(name + '('))]

    def store(label, case, at, value):
        """case: the lines from the case on; at, value: address and value in them."""
        fixed = re.fullmatch(r'(?:0x)?[0-9a-f]+', value)
        return [(f'{label}: the next word is written', C, case, case.replace(f'MGP_REG(0x{at}) =', f'MGP_REG(0x{int(at, 16) + 4:08x}) =')),
                (f'{label}: one bit differs', C, case,
                 case.replace(f'= {value};', f'= {int(value, 0) ^ 0x100:#x};' if fixed else f'= ({value}) ^ 0x100;')),
                (f'{label}: not written', C, case, case.replace(f'MGP_REG(0x{at}) = {value};', ';'))]

    def other(file, table, count, entries, *changes):
        """One mutation for each number written in a table and each of the changes: (what it says about it, what stands there instead)."""
        rows, found = written(texts[file], table, entries)
        require(len(found) == count, f'{table}: {len(found)} numbers found')
        for n, m in enumerate(found):
            out.extend((f'{table}: number {n} {what}', file, rows, rows[:m.start()] + new(int(m[0], 16)) + rows[m.end():])
                       for what, new in changes if new(int(m[0], 16)) != m[0])
    # A number with a macro around it stands for 2, 4 or 16 words. The last word of the "job done" command and the one behind it are both 0.
    word_on = ('is that of the next word', lambda at: f'{at + (4 if at != 0xb0024 else -4):#07x}')
    other(C, 'mgp_word_at', 115, r'0x[0-9a-f]{6}(?=,)', word_on)
    other(C, 'mgp_window_at', 41, r'0x[0-9a-f]{5}\b', word_on)
    other(H, 'mgp_page_at', 38, r'0x[0-9a-f]{5}\b', word_on)
    other(C, 'mgp_job', 64, r'0x[0-9a-f]{8}\b', ('has another bit', lambda word: f'{word ^ 0x100:#010x}'))
    other(C, 'mgp_pages', 30, r'0x[0-9a-f]{8}\b|(?<= )0(?=,)', ('shows another page', lambda word: f'{word + 0x10 if word else 0xf40c01:#010x}'),
          ('is not valid', lambda word: f'{word & ~1:#010x}' if word else '0'))
    for file in (C, H):                                                      # the macros around those numbers
        lines = ''.join(re.findall(r'#define MGP_(?:4|16|ENDS)\(a\)[^\n]*\n', texts[file]))
        for old, new in (('(a) + 4,', '(a),'), ('(a) + 8,', '(a) + 4,'), ('(a) + 12', '(a) + 8'), ('(a) + 0x10', '(a)'), ('(a) + 0x20', '(a) + 0x10'),
                         ('(a) + 0x30', '(a) + 0x20'), ('(a) + 0xffc', '(a) + 0xff8'), ('MGP_ENDS(a)\t(a)', 'MGP_ENDS(a)\t(a) + 4')):
            require(lines.count(old) == 1, f'{file}: {old} in the macros')
            out.append((f'macros of {file}: {old.strip(",")} is {new.strip(",")}', file, lines, lines.replace(old, new)))
    for op, label in enumerate([*replay.LABELS, 'M1', 'M2', 'M3', 'M4', 'M5, M6', 'M7', 'M8', 'M9', 'L1', *replay.NEW_LABELS], 13):
        found = re.findall(r'(\tcase %d:\t/\* %s [^\n]*\n\t\tMGP_REG\(0x(57[0-9a-f]{6})\) = ([^\n;]+);\n)' % (op, label), body('void mocha_gpu_poke'))
        require(len(found) == 1, f'{label} is not store {op}')
        out += store(label, *found[0])
    puts_ = re.findall(r'(\tcase (\d):[^\n]*\n\t\tMGP_REG\(0x(58[0-9a-f]{6})\) = (0x[0-9a-f]+|0);\n)', body('void mocha_window_put'))
    require([n for _, n, _, _ in puts_] == list('012'), 'stores through the window')
    for (case, _, at, value), label in zip(puts_, ('B3', 'B5', 'G3')):
        out += store(label, case, at, value)
    words = re.findall(r'(\tcase 0x([0-9a-f]{5}): return 0x([0-9a-f]{8});)', whole)
    require(len(words) == 28, f'{len(words)} words in the tables')
    for case, at, word in words:
        out += [(f'table word {at}: one bit differs', C, case, case.replace(word, f'{int(word, 16) ^ 0x100:08x}')),
                (f'table word {at}: 64 words further on', C, case, case.replace(at, f'{int(at, 16) + 256:x}'))]
    texts_ = re.findall(r'(\t*mgp_say\("((?:[^"\\]|\\.)*)"\);\n[^\n]*\n[^\n]*\n)', texts[H].replace('\n\n', '\n \n'))
    require(len(texts_) == texts[H].count('mgp_say("'), 'a line of text is not found')
    for n, (lines, text) in enumerate(texts_):
        lines = lines.replace('\n \n', '\n\n')
        out.append((f'text {n} not on the screen before it runs: {text}', H, lines, lines.replace('mgp_say(', 'puts(', 1)))
    # Every store that observe.h asks for by its number in one place.
    for op, label in enumerate([*replay.LABELS, 'M1', 'M2', 'M3', 'M4', 'M5, M6', 'M7', 'M8', 'M9', 'L1', *replay.NEW_LABELS], 13):
        call = f'mocha_gpu_poke({op});'
        if texts[H].count(call):
            out.append((f'{label} not asked for', H, call, ';'))
    return out


def ways(file, old, *changes):
    """Mutations of one place. Each change is its label, a piece of old, and what stands there instead."""
    for label, piece, _ in changes:
        require(old.count(piece) == 1, f'{label}: {old.count(piece)} times in its place')
    return [(label, file, old, old.replace(piece, new)) for label, piece, new in changes]


def limit(what, old, before, after='', name='MGP_LOADS'):
    """One load or round more and one less than old allows. before, after: what stands around the name of the limit in it."""
    return ways(H, old, (f'{what}: one too few', f'{before}{name}{after}', f'{before}{name} - 1{after}'),
                (f'{what}: one too many', f'{before}{name}{after}', f'{before}{name} + 1{after}'))


UNITS = '''	if (i || v[MGP_M2] != 0xe031012c || mgp_error(v[MGP_OPEN + 5]) || mgp_error(v[MGP_OPEN + 6]) ||
	    (v[MGP_OPEN + 6] & (1u << 16))) {
'''
PAGES = '''	if (mgp_flagged(v) || v[MGP_TEST + 7])
		return;
	++v[MGP_STEPS];
	mgp_say(" pages");
	for (i = 0; i < 145; ++i) {
		v[MGP_PAGE] = mocha_window_get(1 + i);
		if (mgp_flagged(v) || v[MGP_PAGE] != mocha_ram_want(mgp_page_at[i], 0))
			return;
		++v[MGP_STEPS];
	}
	if (!mgp_flags(v + MGP_READY))
		mgp_channel(v);
'''
READY = '''	mgp_read(v + MGP_GR + 6, 108, 110);
	for (i = 0; i < 8; ++i)
		if (mgp_error(v[MGP_GR + i]))
			break;
	if (mgp_flags(v + MGP_GR + 8) || i < 8 || v[MGP_P + 2] != 0xf831112c || v[MGP_P + 3] != 0x00010001 ||
	    (v[MGP_GR + 4] & 1) || v[MGP_GR + 5] >> 31 || (v[MGP_GR + 6] & 4) || (v[MGP_GR + 7] & 3) == 2) {
'''
REFUSED = '\t\tputs("\\nchannel: graphics unit or copy engine not as expected, no channel");\n'
START = '''	mgp_times(v + MGP_TIME);
	mocha_window_put(2);
	for (i = 0; i < MGP_WAIT; ++i) {
		if (mocha_ram_look(MGP_RESULT_AT) == MGP_PAYLOAD)
			break;
		udelay(20);
	}
	v[MGP_DONE] = i;
	if (i < MGP_WAIT) {
		v[MGP_PHASE] = 18;
		(void)mgp_poll(seen, 21, 1u << 31, 1, MGP_LOADS);
		v[MGP_DONE + 1] = seen[0];
	}
	mgp_live(v);
}
'''
LIVE = '''	(void)mgp_ram(now, 0xd4000, 1);
	for (i = 0; i < 3; ++i)
		v[MGP_LIVE + i] = now[1 + i];
	v[MGP_LIVE + 3] = now[11];
	v[MGP_LIVE + 4] = now[12];
	for (i = 0; i < 20; ++i)
		v[MGP_RESULT + i] = mocha_ram_look(mgp_mark_at[i >> 2] + 4 * (i & 3));
'''
LOOK = '''	(void)mgp_flags(v + MGP_FLAGS);
	if (v[MGP_PHASE] >= 17) {
		v[MGP_FIRST] = mocha_window_get(147);
		v[MGP_FIRST + 1] = mocha_window_get(146);
		mgp_read(v + MGP_FIRST + 2, 60, 68);
		mgp_read(v + MGP_FIRST + 10, 108, 109);
		mgp_times(v + MGP_TIME + 4);
'''
LOOK_AGAIN = '''	(void)mgp_flags(v + MGP_FLAGS + 5);
	if (v[MGP_PHASE] >= 17)
		mgp_times(v + MGP_TIME + 8);
	if (none) {
		mgp_say(" no result: flush");
		(void)mgp_flush(v + MGP_MORE);
		v[MGP_MORE + 2] = mocha_ram_look(MGP_RESULT_AT);
		v[MGP_MORE + 3] = mocha_window_get(95);
		mgp_say(" more");
'''
COUNT = '''	for (i = 0; i < 13; ++i)
		dst[i] = 0;
	dst[9] = MGP_BLOCK_SIZE;
	dst[11] = MGP_BLOCK_SIZE;
	for (at = mocha_ram_differs(from, copied); at < MGP_BLOCK_SIZE; at = mocha_ram_differs(at + 4, copied)) {
'''
SORT = '''		i = 9;
		if (mocha_ram_want(at, 1) != mocha_ram_want(at, 0)) {
			place = at < 0xd9000 ? 1 : at < 0xe0000 ? 2 : 3;
			i = 11;
		} else if (at >= 0xd9000 && at < 0xdc000) {
			place = 4;
		} else if (at >> 12 == 0xd2 || at >> 13 == 0xd6000 >> 13 || at >> 15 == 0xe0000 >> 15) {
			place = 5;
		} else if (at >= 0xc0100 && at < 0xc0600 && !(at & 0xf0)) {
			place = 0;
			i = 0;
		} else if (at >> 9 == 0x30a00 >> 9) {
			place = 6;
			i = 0;
		} else if (at >> 9 == 0x80000 >> 9) {
			place = 7;
			i = 0;
		} else {
			place = 8;
		}
		if (i && dst[i] == MGP_BLOCK_SIZE) {
			dst[i] = at;
			dst[i + 1] = mocha_ram_look(at);
		}
		++dst[place];
		++all;
	}
	return all;
'''
MARKS = 'mgp_mark_at[5] = { 0xc0200, 0xc0300, 0xc0400, 0xc0500, MGP_RESULT_AT };'
LAST_AT = 'mgp_last_at[9] = { 0x30a8c, 0x30a88, 0x80000, 0x80014, 0xc0200, 0xc0300, 0xc0400, 0xc0500, MGP_RESULT_AT };'
LINES = '''	if (v[MGP_PHASE] >= 11)
		sum = mgp_print("b", v, MGP_B, MGP_CC, sum);
	else if (v[MGP_PHASE] >= 8)
		sum = mgp_print("m", v, MGP_M, MGP_TEST, sum);
	else if (v[MGP_PHASE])
		sum = mgp_print("a", v, MGP_A, MGP_M, sum);
	sum = mgp_print("c", v, MGP_CC, MGP_VALUES, sum);
'''
ZERO = '''	if (piece >= 3 && piece < 8)		/* USERD, page table */
		return 0;
	if ((piece == 1 || piece == 2 || piece == 8 || piece == 11 || piece == 13) && !(at & 0xf000))
		return 0;			/* instance block, page directory, channel, command, job: a page each */
	if ((piece == 9 || piece == 10) && !(at & 0xfc00))
'''
TABLE = '''	if (at >= 0x400a0 && at < 0x40190)
		return at & 4 ? mgp_pages[(at - 0x400a0) / 8] & 1 : mgp_pages[(at - 0x400a0) / 8];
	if (at >= 0xd0000 && at < 0xd0100)
		return mgp_job[(at - 0xd0000) / 4];
'''
SOURCE = '''	if (at >> 12 == 0xd4)			/* copy 1: a page */
		return at - 0x2000;
	if (at >> 15 == 0xe8000 >> 15)		/* copy 3: 8 pages; the first one the GPU sees is the last one here */
		return 0xe0000 | ((at ^ 0x7000) & 0x7fff);
	if (at - 0xd9000 < 0x3000)		/* copy 2: 32 lines of 0xf0 bytes, 0x180 apart here and 0x100 in the source */
		for (from = 0xd600c, at -= 0xd9024; from < 0xd800c; from += 0x100, at -= 0x180)
			if (at < 0xf0)
				return from + at;
'''
DIFFERS = '''	for (at &= ~3u; at < MGP_RAM_SIZE; at += 4) {
		must = mgp_must(at, copied);	/* before the load: the loop then needs no stack */
		if (MGP_REG(MGP_RAM + at) != must)
			return at;
	}
	return MGP_RAM_SIZE;
'''
MUTATIONS = [
    # ---- what those two scripts change as well, as it is written here
    *ways(H, UNITS, ('units: gate ignores the flags', 'i || ', ''), ('units: gate ignores mc_enable', 'v[MGP_M2] != 0xe031012c || ', ''),
          ('units: gate ignores an fb_mmu_ctrl that does not answer', 'mgp_error(v[MGP_OPEN + 5]) || ', ''),
          ('units: gate ignores an fb_mmu_debug_ctrl that does not answer', 'mgp_error(v[MGP_OPEN + 6]) ||\n', '\n'),
          ('units: gate ignores bit 16 of fb_mmu_debug_ctrl', '(v[MGP_OPEN + 6] & (1u << 16))', '0')),
    *ways(H, '\tif (!i || v[MGP_M4] != 0x800f4010) {\n', ('window used although a flush did not end', '!i || ', ''),
          ('window used although it is not bound', ' || v[MGP_M4] != 0x800f4010', '')),
    *ways(H, PAGES, ('B5 not judged', ' || v[MGP_TEST + 7]', ''), ('flag at B5 let through', 'mgp_flagged(v) || v[MGP_TEST', '(mgp_flagged(v), 0) || v[MGP_TEST'),
          ('B5 not counted', '\t++v[MGP_STEPS];\n\tmgp_say(" pages");', '\tmgp_say(" pages");'),
          ('pages: the last word not read', 'i < 145', 'i < 144'), ('pages: the first word not read', 'i = 0;', 'i = 1;'),
          ('pages: only the ring, the job and the command', 'i < 145', 'i < 78'),
          ('pages: nothing judged', ' || v[MGP_PAGE] != mocha_ram_want(mgp_page_at[i], 0)', ''),
          ('pages: flag let through', 'mgp_flagged(v) || v[MGP_PAGE]', '(mgp_flagged(v), 0) || v[MGP_PAGE]'),
          ('pages: compared with what the CPU sees now', 'mocha_ram_want(mgp_page_at[i], 0)', 'mocha_ram_look(mgp_page_at[i])'),
          ('pages: compared with what the copies leave', '(mgp_page_at[i], 0)', '(mgp_page_at[i], 1)'),
          ('pages: a wrong word does not stop it', '\t\t\treturn;\n\t\t++v[MGP_STEPS];', '\t\t\tcontinue;\n\t\t++v[MGP_STEPS];'),
          ('flags before the channel not judged', '\tif (!mgp_flags(v + MGP_READY))\n\t\tmgp_channel(v);',
           '\t(void)mgp_flags(v + MGP_READY);\n\tmgp_channel(v);'),
          ('flags before the channel not read', 'if (!mgp_flags(v + MGP_READY))', 'if (v[MGP_PHASE] == 12)')),
    # ---- the gate before the channel: graphics unit and copy engine
    *ways(H, READY, ('graphics unit: gate ignores the flags', 'mgp_flags(v + MGP_GR + 8) ||', '(mgp_flags(v + MGP_GR + 8), 0) ||'),
          ('graphics unit: gate ignores error words', ' || i < 8', ''), ('graphics unit: gate ignores mc_enable', ' || v[MGP_P + 2] != 0xf831112c', ''),
          ('graphics unit: gate ignores gr_gpfifo_ctl', ' || v[MGP_P + 3] != 0x00010001', ''),
          ('graphics unit: gate ignores a channel that is on', '(v[MGP_GR + 4] & 1) || ', ''),
          ('graphics unit: gate ignores a channel that is bound', ' || v[MGP_GR + 5] >> 31', ''),
          ('copy engine: gate ignores an old error', ' || (v[MGP_GR + 6] & 4)', ''), ('copy engine: gate looks at another error bit', '(v[MGP_GR + 6] & 4)', '(v[MGP_GR + 6] & 2)'),
          ('copy engine: gate ignores that its clock is off', ' || (v[MGP_GR + 7] & 3) == 2', ''),
          ('copy engine: gate wants another setting of the clock', '& 3) == 2', '& 3) == 1'),
          ('copy engine: its clock not looked at', '108, 110', '108, 109')),
    ('copy engine: both words may read as an error', H, READY, READY.replace('i < 8', 'i < 6')),
    *((f'copy engine: word {n} may read as an error', H, 'if (mgp_error(v[MGP_GR + i]))', f'if (i != {n} && mgp_error(v[MGP_GR + i]))') for n in (6, 7)),
    ('graphics unit: refused, but goes on', H, REFUSED + '\t\treturn;\n', REFUSED),
    # ---- start, and what is looked at right behind it
    *ways(H, '\tv[MGP_G] = mocha_window_get(146);\n\tv[MGP_G + 1] = mocha_window_get(147);\n',
          ('G1 left out', '\tv[MGP_G] = mocha_window_get(146);\n', ''), ('G2 left out', '\tv[MGP_G + 1] = mocha_window_get(147);\n', ''),
          ('G1 looks at GP_GET', 'mocha_window_get(146)', 'mocha_window_get(147)'), ('G2 looks at GP_PUT', 'mocha_window_get(147)', 'mocha_window_get(146)')),
    ('G3 before the gate', H, '\tv[MGP_G] = mocha_window_get(146);\n', '\tmocha_window_put(2);\n\tv[MGP_G] = mocha_window_get(146);\n'),
    ('block compared before the rail is off', H, '\t(void)mgp_rail(pmic, 0);\n',
     '\t(void)mgp_ram(v + MGP_RAM + 1, 0, v[MGP_PHASE] >= 17);\n\t(void)mgp_rail(pmic, 0);\n'),
    ('G3 read back at once', H, '\tmocha_window_put(2);\n', '\tmocha_window_put(2);\n\t(void)mocha_window_get(146);\n'),
    *limit('looks for the last mark', START, '(i = 0; i < ', ';', 'MGP_WAIT'), *limit('wait for the interrupt', START, '1, '),
    ('last mark: looked for as long as a command alone', H, START, START.replace('MGP_WAIT', 'MGP_LOADS')),
    *ways(H, START, ('last mark: another word', 'mocha_ram_look(MGP_RESULT_AT)', 'mocha_ram_look(MGP_RESULT_AT + 4)'),
          ('last mark: the one of copy 3 looked for', 'mocha_ram_look(MGP_RESULT_AT) == MGP_PAYLOAD', 'mocha_ram_look(0xc0500) == 0x600d0004'),
          ('last mark: any change taken for it', '== MGP_PAYLOAD', '!= mocha_ram_want(MGP_RESULT_AT, 0)'),
          ('last mark: looked for without pauses', '\t\tudelay(20);\n', ''), ('last mark: looks not recorded', 'v[MGP_DONE] = i;', 'v[MGP_DONE] = 0;'),
          ('last mark: taken as there although it is not', 'if (i < MGP_WAIT) {', 'if (i <= MGP_WAIT) {'),
          ('interrupt not waited for', '\t\t(void)mgp_poll(seen, 21, 1u << 31, 1, MGP_LOADS);\n', '\t\tseen[0] = 0;\n'),
          ('interrupt: another bit', '1u << 31', '1u << 30'), ('interrupt: loads not recorded', 'seen[0];', '0;'),
          ('clocks not read before "start"', '\tmgp_times(v + MGP_TIME);\n', ''),
          ('clocks read after "start"', '\tmgp_times(v + MGP_TIME);\n\tmocha_window_put(2);\n', '\tmocha_window_put(2);\n\tmgp_times(v + MGP_TIME);\n'),
          ('at once: not compared', '\tmgp_live(v);\n', '\tif (v[MGP_PHASE] < 17)\n\t\tmgp_live(v);\n'), ('at once: compared only with the last mark', '\t}\n\tmgp_live(v);\n', '\t\tmgp_live(v);\n\t}\n'),
          ('at once: compared before the interrupt is waited for', '\tv[MGP_DONE] = i;\n', '\tv[MGP_DONE] = i;\n\tmgp_live(v);\n')),
    ('at once: a flush before the comparison', H, '\tmgp_live(v);\n', '\t(void)mgp_flush(seen);\n\tmgp_live(v);\n'),
    *ways(H, '\tmgp_read(dst, 112, 115);\n\tdst[3] = timer_get_us();\n', ('clocks: the high half not read again', '112, 115', '112, 114'),
          ('clocks: that of the firmware not read', '\tdst[3] = timer_get_us();\n', ''),
          ('clocks: that of the firmware read first', '\tmgp_read(dst, 112, 115);\n\tdst[3] = timer_get_us();\n', '\tdst[3] = timer_get_us();\n\tmgp_read(dst, 112, 115);\n')),
    *ways(H, LIVE, ('at once: compared from the start of the block on', '0xd4000', '0'), ('at once: compared from the second word on', '0xd4000', '0xd4004'),
          ('at once: compared with the block as it was filled in', '0xd4000, 1', '0xd4000, 0'), ('at once: copy 3 not recorded', 'i < 3', 'i < 2'),
          ('at once: counts of the wrong copies', 'now[1 + i]', 'now[i]'), ('at once: place of the first wrong word not recorded', '\tv[MGP_LIVE + 3] = now[11];\n', ''),
          ('at once: place of a word that must never change', 'now[11]', 'now[9]'), ('at once: what the first wrong word holds not recorded', '\tv[MGP_LIVE + 4] = now[12];\n', ''),
          ('at once: what a word holds that must never change', 'now[12]', 'now[10]'),
          ('marks: the last word not looked at', 'i < 20', 'i < 19'), ('marks: four times the first word of each', ' + 4 * (i & 3)', ''),
          ('marks: the first one five times', 'mgp_mark_at[i >> 2]', 'mgp_mark_at[0]')),
    *((f'marks: another place for mark {n}', H, MARKS, MARKS.replace(at, new)) for n, (at, new) in enumerate((
        ('0xc0200', '0xc0210'), ('0xc0300', '0xc0310'), ('0xc0400', '0xc0410'), ('0xc0500', '0xc0510'), ('RESULT_AT }', 'RESULT_AT + 16 }')), 1)),
    # ---- the looks
    *ways(H, LOOK, ('look: flags not read', '\t(void)mgp_flags(v + MGP_FLAGS);\n', ''), ('look: nothing more when the last mark is late', '>= 17', '>= 18'),
          ('look: more although nothing started', '>= 17', '>= 16'), ('look: GP_PUT twice', 'mocha_window_get(147)', 'mocha_window_get(146)'),
          ('look: GP_GET twice', 'mocha_window_get(146)', 'mocha_window_get(147)'), ('look: the channel left out', '60, 68', '60, 67'),
          ('look: the copy engine left out', '\t\tmgp_read(v + MGP_FIRST + 10, 108, 109);\n', ''), ('look: clocks not read', '\t\tmgp_times(v + MGP_TIME + 4);\n', '')),
    *ways(H, LOOK_AGAIN, ('look: flags not read again', '\t(void)mgp_flags(v + MGP_FLAGS + 5);\n', ''),
          ('look: clocks not read again', '\tif (v[MGP_PHASE] >= 17)\n\t\tmgp_times(v + MGP_TIME + 8);\n', ''),
          ('look: clocks read again although nothing started', '>= 17', '>= 16'), ('look: clocks read again only with the last mark', '>= 17', '>= 18'),
          ('look: more words although the last mark came', 'if (none)', 'if (v[MGP_PHASE] >= 17)'),
          ('look: no more words without the last mark', 'if (none)', 'if (v[MGP_PHASE] > 90)'),
          ('no result: no flush', '\t\t(void)mgp_flush(v + MGP_MORE);\n', ''), ('no result: not looked at again', 'mocha_ram_look(MGP_RESULT_AT)', '0'),
          ('no result: looked at only by the CPU', 'mocha_window_get(95)', 'mocha_ram_look(MGP_RESULT_AT)'),
          ('no result: another mark looked at through the window', 'mocha_window_get(95)', 'mocha_window_get(91)')),
    *ways(H, '\t\tmgp_read(v + MGP_MORE + 19, 110, 112);\n', ('no result: why a copy was refused left out', '110, 112', '110, 111'),
          ('no result: what the command unit may do left out', 'MORE + 19, 110', 'MORE + 20, 111')),
    # ---- the block: what is compared, and which kind of word a difference is
    *ways(H, COUNT, ('place of a change is 0 if nothing changed that must not', '\tdst[9] = MGP_BLOCK_SIZE;\n', '\tdst[9] = 0;\n'),
          ('place of a wrong copy is 0 if there is none', '\tdst[11] = MGP_BLOCK_SIZE;\n', '\tdst[11] = 0;\n'), ('counts do not start at 0', 'i < 13', 'i < 8'),
          ('comparison starts one word later', 'mocha_ram_differs(from, copied)', 'mocha_ram_differs(from + 4, copied)'),
          ('comparison always starts at the first word', 'mocha_ram_differs(from, copied)', 'mocha_ram_differs(0, copied)'),
          ('comparison leaves out the word behind each find', 'at + 4', 'at + 8'), ('comparison ends with the first find', 'mocha_ram_differs(at + 4, copied)', 'MGP_BLOCK_SIZE'),
          ('comparison goes on with the block as it was filled in', '(at + 4, copied)', '(at + 4, 0)'),
          ('comparison begins with the block as it was filled in', '(from, copied)', '(from, 0)')),
    *ways(H, SORT, ('a word between the lines counted as copied', 'mocha_ram_want(at, 1) != mocha_ram_want(at, 0)', '(at >> 12 >= 0xd4 && at >> 12 < 0xdc && at >> 13 != 0xd6000 >> 13) || at >= 0xe8000'),
          ('target 1 counted as target 2', 'at < 0xd9000 ? 1', 'at < 0xd4000 ? 1'), ('target 2 counted as target 3', 'at < 0xe0000 ? 2', 'at < 0xd9000 ? 2'),
          ('target 2 counted as target 1', 'at < 0xd9000 ? 1', 'at < 0xe0000 ? 1'), ('target 3 counted as target 2', '? 2 : 3', '? 2 : 2'),
          ('a wrong copy taken for a word that must never change', '\t\t\ti = 11;\n', ''),
          ('between the lines: the first page left out', 'at >= 0xd9000 &&', 'at >= 0xda000 &&'), ('between the lines: the last page left out', 'at < 0xdc000', 'at < 0xdb000'),
          ('between the lines: a page too many', 'at < 0xdc000', 'at < 0xdd000'), ('between the lines: a page too many in front', 'at >= 0xd9000 &&', 'at >= 0xd8000 &&'),
          ('changes between the lines counted with the sources', 'place = 4;', 'place = 5;'),
          ('source 1 not known', 'at >> 12 == 0xd2 || ', ''), ('source 2 not known', ' || at >> 13 == 0xd6000 >> 13', ''), ('source 3 not known', ' || at >> 15 == 0xe0000 >> 15', ''),
          ('source 1: a page too many', 'at >> 12 == 0xd2', 'at >> 13 == 0xd2000 >> 13'), ('source 2: only one page', 'at >> 13 == 0xd6000 >> 13', 'at >> 12 == 0xd6000 >> 12'),
          ('source 3: only four pages', 'at >> 15 == 0xe0000 >> 15', 'at >> 14 == 0xe0000 >> 14'), ('changes of the sources counted with those elsewhere', 'place = 5;', 'place = 8;'),
          ('marks: the last one not known', 'at >= 0xc0100', 'at >= 0xc0200'), ('marks: the one of copy 3 not known', 'at < 0xc0600', 'at < 0xc0500'),
          ('marks: a line in front of them allowed to change', 'at >= 0xc0100', 'at >= 0xc0000'), ('marks: a line behind them allowed to change', 'at < 0xc0600', 'at < 0xc0700'),
          ('marks: 32 bytes allowed to change', '(at & 0xf0)', '(at & 0xe0)'), ('marks: 8 bytes allowed to change', '(at & 0xf0)', '(at & 0xf8)'),
          ('USERD: two channels allowed to change', 'at >> 9 == 0x30a00 >> 9', 'at >> 10 == 0x30a00 >> 10'),
          ('USERD: half of the channel allowed to change', 'at >> 9 == 0x30a00 >> 9', 'at >> 8 == 0x30a00 >> 8'),
          ('instance block: 1 KB allowed to change', 'at >> 9 == 0x80000 >> 9', 'at >> 10 == 0x80000 >> 10'),
          ('instance block: 256 bytes allowed to change', 'at >> 9 == 0x80000 >> 9', 'at >> 8 == 0x80000 >> 8'),
          *((f'a change of {what} recorded as the first that must not be', f'place = {n};\n\t\t\ti = 0;\n', f'place = {n};\n') for what, n in (
              ('a mark', 0), ('the USERD', 6), ('the instance block', 7))),
          ('changes of the USERD counted with the marks', 'place = 6;', 'place = 0;'), ('changes of the instance block counted with the USERD', 'place = 7;', 'place = 6;'),
          ('changes elsewhere counted with the instance block', 'place = 8;', 'place = 7;'), ('changes elsewhere counted with the sources', 'place = 8;', 'place = 5;'),
          ('the last change recorded instead of the first', 'if (i && dst[i] == MGP_BLOCK_SIZE)', 'if (i)'), ('place of the first change not recorded', '\t\t\tdst[i] = at;\n', ''),
          ('what the first change holds not recorded', 'mocha_ram_look(at)', '0'), ('changes not counted', '++dst[place];', 'dst[place] = 1;'),
          ('block that does not hold let through', '\t\t++all;\n', '')),
    ('block not compared before the power comes on', H, '\tv[MGP_RAM] = mgp_ram(v + MGP_RAM + 1, 0, 0);\n', '\tv[MGP_RAM] = 0;\n'),
    ('block compared before the power comes on as if it were copied', H, 'mgp_ram(v + MGP_RAM + 1, 0, 0)', 'mgp_ram(v + MGP_RAM + 1, 0, 1)'),
    ('block not compared at the end', H, '\t(void)mgp_ram(v + MGP_RAM + 1, 0, v[MGP_PHASE] >= 17);', '\t;'),
    *((f'end: {what}', H, '0, v[MGP_PHASE] >= 17)', f'0, {new})') for what, new in (
        ('copies wanted although nothing started', 'v[MGP_PHASE] >= 16'), ('copies wanted only with the last mark', 'v[MGP_PHASE] >= 18'),
        ('copies never wanted', '0'), ('copies always wanted', '1'))),
    *ways(H, LAST_AT, ('end: GP_GET twice', '0x30a8c', '0x30a88'), ('end: GP_PUT twice', '0x30a88', '0x30a8c'),
          ('end: another word instead of GP_PUT in the instance block', '0x80000', '0x80004'), ('end: another word instead of GP_GET in the instance block', '0x80014', '0x80010'),
          *((f'end: another word instead of mark {n}', f'0xc0{n + 1}00', f'0xc0{n + 1}04') for n in range(1, 5)), ('end: another word instead of the last mark', '_AT }', '_AT + 4 }')),
    ('end: the last word not looked at', H, '\tfor (i = 0; i < 9; ++i)\n\t\tv[MGP_LAST + i]', '\tfor (i = 0; i < 8; ++i)\n\t\tv[MGP_LAST + i]'),
    # ---- what is printed
    *ways(H, LINES, ('b lines missing when the window failed at once', '>= 11)', '>= 12)'), ('b lines instead of m lines after the invalidation', '>= 11)', '>= 10)'),
          ('m lines missing when the first gate behind the FIFO refused', '>= 8)', '>= 9)'), ('m lines instead of a lines when the FIFO stopped', '>= 8)', '>= 7)'),
          ('a lines although nothing ran', 'else if (v[MGP_PHASE])', 'else'), ('last b value not shown', 'MGP_B, MGP_CC, sum', 'MGP_B, MGP_CC - 1, sum'),
          ('last m value not shown', 'MGP_M, MGP_TEST, sum', 'MGP_M, MGP_TEST - 1, sum'), ('m lines without the read-backs of M1 and M3', 'MGP_M, MGP_TEST, sum', 'MGP_M, MGP_B, sum'),
          ('last a value not shown', 'MGP_A, MGP_M, sum', 'MGP_A, MGP_M - 1, sum'), ('last c value not shown', 'MGP_VALUES, sum', 'MGP_VALUES - 1, sum'),
          ('checksum of the b lines lost', 'sum = mgp_print("b"', '(void)mgp_print("b"'), ('checksum of the m lines lost', 'sum = mgp_print("m"', '(void)mgp_print("m"')),
    # ---- gpu-copy.c, besides generated() and what is the same as before
    *ways(C, 'MGP_REG(0x58001a8c) = 0x00000002;', ('G3 for the next channel', '1a8c', '1c8c'), ('G3 with one entry, as for a command alone', '0x00000002', '1'),
          ('G3 with three entries', '0x00000002', '3')),
    *ways(C, ZERO, ('USERD not cleared', 'piece >= 3', 'piece >= 4'), ('last quarter of the page table not cleared', 'piece < 8', 'piece < 7'),
          ('a piece more cleared before the USERD', 'piece >= 3', 'piece >= 2'), ('instance block of the window not cleared', 'piece == 1 || ', ''),
          ('page directory not cleared', 'piece == 2 || ', ''), ('instance block of the channel not cleared', 'piece == 8 || ', ''),
          ('command page not cleared', ' || piece == 11', ''), ('job page not cleared', ' || piece == 13', ''), ('result page cleared', 'piece == 11 || piece == 13', 'piece >= 11'),
          ('first page of source 3 cleared', 'piece == 13', 'piece >= 13'), ('tables: two pages cleared', '0xf000', '0xe000'), ('tables: half a page cleared', '0xf000', '0xf800'),
          ('runlist not cleared', 'piece == 9 || ', ''), ('ring not cleared', ' || piece == 10', ''), ('runlist and ring: 2 KB cleared', '0xfc00', '0xf800'),
          ('runlist and ring: 512 bytes cleared', '0xfc00', '0xfe00')),
    *ways(C, TABLE, ('page table: the entry of the job missing', 'at >= 0x400a0', 'at >= 0x400a8'), ('page table: the last entry missing', 'at < 0x40190', 'at < 0x40188'),
          ('page table: second words of the new entries 0', '/ 8] & 1', '/ 8] & 0'), ('page table: an entry for each page between two pieces', 'mgp_pages[(at - 0x400a0) / 8] & 1', '1'),
          ('page table: the new entries one place on', ': mgp_pages[(at - 0x400a0) / 8]', ': mgp_pages[(at - 0x400a0) / 8 ^ 1]'),
          ('job: the first word missing', 'at >= 0xd0000', 'at >= 0xd0004'), ('job: the last word missing', 'at < 0xd0100', 'at < 0xd00fc'),
          ('job: a word one place on', '/ 4]', '/ 4 ^ 1]')),
    *ways(C, SOURCE, ('copy 1 not expected', '== 0xd4)', '== 0xd5)'), ('copy 1 expected from the page behind', 'at - 0x2000', 'at - 0x1000'),
          ('copy 3 expected forwards', '(at ^ 0x7000)', 'at'), ('copy 3: only four pages expected', 'at >> 15 == 0xe8000 >> 15', 'at >> 14 == 0xe8000 >> 14'),
          ('copy 3 expected in pairs of pages', '0x7000', '0x6000'), ('copy 2: the last page not expected', '< 0x3000', '< 0x2000'),
          ('copy 2 expected from the start of a page', 'from = 0xd600c', 'from = 0xd6000'), ('copy 2 expected at the start of a page', '0xd9024', '0xd9000'),
          ('copy 2: 31 lines expected', 'from < 0xd800c', 'from < 0xd7f0c'), ('copy 2: lines of the source closer', 'from += 0x100', 'from += 0xf0'),
          ('copy 2: lines of the target closer', 'at -= 0x180', 'at -= 0x100'), ('copy 2: lines one word shorter', 'at < 0xf0', 'at < 0xec'),
          ('copy 2: lines one word longer', 'at < 0xf0', 'at < 0xf4')),
    *ways(C, '\tmgp_u32 from = copied ? mgp_source(at) : 0;\n\n\treturn from ? (MGP_RAM + from) ^ 0xae53c5a4 : mgp_want(at);\n',
          ('targets always expected to be copied', 'copied ? mgp_source(at) : 0', 'mgp_source(at)'), ('targets never expected to be copied', 'copied ? mgp_source(at) : 0', '0'),
          ('copies expected with another pattern', '0xae53c5a4', '0xae53c5a0'), ('copies expected to bring their own address', 'MGP_RAM + from', 'MGP_RAM + at')),
    ('single words never expected to be copied', C, '\treturn mgp_must(at, copied);\n', '\treturn mgp_must(at, 0);\n'),
    *ways(C, DIFFERS, ('comparison leaves out the last word', 'at < MGP_RAM_SIZE; at += 4', 'at < MGP_RAM_SIZE - 4; at += 4'),
          ('comparison leaves out every second word', 'at += 4', 'at += 8'), ('comparison of the lowest byte only', 'if (MGP_REG(MGP_RAM + at) != must)',
                                                                                 'if ((MGP_REG(MGP_RAM + at) ^ must) & 0xff)'),
          ('comparison always finds nothing', '\t\t\treturn at;\n', '\t\t\tcontinue;\n'), ('comparison never wants a copy', 'mgp_must(at, copied)', 'mgp_must(at, 0)'),
          ('comparison always wants the copies', 'mgp_must(at, copied)', 'mgp_must(at, 1)')),
]


def mutations(texts):
    """All of them: what still fits of the lists in ../gpu-memory-path/build.py and ../gpu-first-command/build.py; the list above;
    generated()."""
    out = []
    for path, count in KEPT.items():
        kept = [m for m in earlier(path) if texts[m[1]].count(m[2]) == 1 and m[0] not in CHANGED and m not in out]
        require(len(kept) == count, f'{len(kept)} mutations of {path.parent.name} fit')
        out += kept
    made, found = {}, out + MUTATIONS + generated(texts)
    for entry in found:                                                     # two of generated() stand in the lists as well
        made.setdefault((entry[1], texts[entry[1]].replace(*entry[2:])), entry)
    require(len(made) == len(found) - 2, f'{len(found) - len(made)} changes are there twice')
    return list(made.values())


# Additions on paths no scenario takes, and barriers left out: the replay passes them all, so each shows that another layer works.
LAST = '\tmgp_say("\\npll: off");\n'
UNREACHED = '\tif (v[MGP_PHASE] == 77)\n\t\t%s;\n' + LAST
CASE_66 = '\tcase 66:\t/* Q9'
CASE_67 = '\tcase 67: %s break;\n' + CASE_66
CONTROLS = [
    ('call to another firmware routine', H, LAST, UNREACHED % 'run_command("version", 0)'),
    ('indirect call', H, LAST, UNREACHED % '((void (*)(void))v[5])()'),
    ('one more designed store', H, LAST, UNREACHED % 'mocha_gpu_poke(9)'),
    ('one more start', H, LAST, UNREACHED % 'mocha_window_put(2)'),
    ('direct store in observe.h', H, LAST, UNREACHED % '*(volatile u32 *)0x57002270 = 1'),
    ('store to another GK20A page', C, CASE_66, CASE_67 % 'MGP_REG(0x57022400) = 1;'),
    ('store to another word of a known GK20A page', C, CASE_66, CASE_67 % 'MGP_REG(0x57002278) = 1;'),
    ('store to the registers of another channel', C, CASE_66, CASE_67 % 'MGP_REG(0x57800030) = 0x800f4080;'),
    ('store to another word of the graphics unit', C, CASE_66, CASE_67 % 'MGP_REG(0x57400504) = 1;'),
    ('store to the copy engine', C, CASE_66, CASE_67 % 'MGP_REG(0x57106908) = 4;'),
    ('store to another word of a known SoC page', C, CASE_66, CASE_67 % 'MGP_REG(0x60006008) = 1;'),
    ('store that clears the memory controller record', C, CASE_66, CASE_67 % 'MGP_REG(0x70019000) = 0x40;'),
    ('store through another page of the window', C, CASE_66, CASE_67 % 'MGP_REG(0x58002000) = 1;'),
    ('store through another word of the window page', C, CASE_66, CASE_67 % 'MGP_REG(0x58001a88) = 1;'),
    ('store to another word of the block', C, CASE_66, CASE_67 % 'MGP_REG(0xf40a0008) = 1;'),
    ('store to RAM outside the block', C, CASE_66, CASE_67 % 'MGP_REG(0xf4100000) = 1;'),
    ('look without its limit', C, '\tif (at >= MGP_RAM_SIZE)\n\t\treturn 0xdead0000u;\n', ''),
    ('one load behind the table', C, 'if (n < 115)', 'if (n < 116)'),
    ('one load behind the table of the window', C, 'if (n < 148)', 'if (n < 149)'),
    ('byte store', C, CASE_66, CASE_67 % '*(volatile unsigned char *)0x57000200 = 1;'),
    ('barrier in another routine', C, CASE_66, CASE_67 % '__asm__ volatile("dsb sy");'),
    ('no barrier after the fill', C, '\t\tMGP_REG(MGP_RAM + at) = mgp_want(at);\n\tMGP_DSB();\n',
     '\t\tMGP_REG(MGP_RAM + at) = mgp_want(at);\n'),
    ('no barrier before a look', C, '\tMGP_DSB();\n\treturn MGP_REG(MGP_RAM', '\treturn MGP_REG(MGP_RAM'),
    ('no barrier after 33', C, '= 0x33;\n\t\tMGP_DSB();\n', '= 0x33;\n'),
    ('no barrier after the word put back', C, 'MGP_REG(0xf4030000) = 0;\n\t\tMGP_DSB();\n', 'MGP_REG(0xf4030000) = 0;\n'),
    ('weaker barrier', C, '"dsb sy" : : : "memory"', '"dsb ishst" : : : "memory"'),
    ('call out of gpu-copy.c', C, CASE_66, CASE_67 % '{ extern void udelay(unsigned long); udelay(1); }'),
    ('thirteenth exported routine', C, 'void mocha_gpu_poke(unsigned int op)\n',
     'void mocha_gpu_extra(void)\n{\n\tMGP_REG(0x57000200) = 0xc0010020;\n}\n\nvoid mocha_gpu_poke(unsigned int op)\n'),
]
REFUSE = ('objects', 'linked_checks', 'sweep', 'coverage')                   # the layers of which one must refuse a control
ORDER = {}                               # what nearest_first() needs; set before the worker processes start, which inherit it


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
    """{mutation: the scenario that has rejected it before}: by the receipts of the earlier steps, and by that of this step when it is
    verified. What was right there is only tried first here."""
    names, known = {sc['name']: n for n, sc in enumerate(replay.SCENARIOS)}, {}
    for receipt in (MEMORY / 'receipt.json', FIRST / 'receipt.json', RECEIPT):
        for m in json.loads(receipt.read_text())['mutations'] if receipt.is_file() else ():
            parts = m['replay'].split(': ')                                  # the name of the scenario, in which there may be a colon, and why
            found = [names[name] for name in (': '.join(parts[:k]) for k in range(len(parts), 0, -1)) if name in names]
            known.update({m['mutation']: n for n in found[:1]})
    return known


def replay_changed(image, nm, seen, texts, entry, order, obj):
    """The replay of a changed source: the first scenario as it is, the others without the two loops over the block unless the change is
    in the part of gpu-copy.c that is about the block. A mutation counts as rejected only if one of these scenarios rejects it. A run that
    is the same in everything as the one of the unchanged probe is not checked again.
    order: the numbers of the scenarios; None: all, first the one that rejected_by() names, then by nearest_first()."""
    label, name, old, _ = entry
    loops, tried = name == C and texts[C].index(old) > texts[C].index('mgp_job[64]'), [0]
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
                verdict[layer] = str(exc)[:300]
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
    'Everything before "start" except the four new loads there, the way back, and a command that needs no engine ran on the board on '
    '2026-12-24 (../gpu-first-command); the power-on and restore parts ran seven times. The start state was restored each time. That does '
    'not show that it always is.',
    'The copy engine is new on this board: it has been reset and switched on since step 5, but nothing ever used it, and none of the six '
    'registers that this step adds has been loaded there. No register is stored to that was not stored to before. The job is written by '
    'functions of nouveau and nvgpu, the way to hand it over is the stock kernel\'s, run from the words read on this tablet without an SMMU '
    '(stock_sequence.py). The replay shows that only these words can be stored, only after the gates and in the stock order. What the '
    'hardware does with them was not verified.',
    'The model executes the ring, the job and the command by my reading of the class headers, the GV100 manual and nouveau v4.9. Its command '
    'unit, copy engine, L2, caches, faults, errors and times are simplified. Every row of the criteria table has scenarios, except the two '
    'that only the board can show: that the tablet restarts by itself or the screen breaks up, and that an access never returns.',
    'That the copy engine works without firmware, on a channel without a graphics context, is what the run is to show. The replay cannot '
    'show it.',
    'After "start" the GPU works on its own. The page table shows it 43 pages of this block and nothing else, and the job uses only GPU '
    'addresses; the instance block, the runlist and the USERD are given to it as physical addresses, constants that are compared before '
    'power-on, two of which are read back from their registers.',
    'What stands in the window test besides the five accesses of the stock self-test is this project\'s own: the flush between them and the 145 '
    'words of the ring, the job, the command, the marks and the pages of the copies.',
    'Unlike the stock code the probe loads most registers after it stores to them, gives up after 250 ms or 500 ms instead of 10 s, ends a '
    'wait when the register does not answer, resets no engine, takes the channel back even if an engine stays busy, and does not enable the '
    'interrupts of the GPU towards the CPU.',
    'A wait of the probe that goes on unchanged is answered by a few lines of C instead of the model, for as many rounds as the model says '
    'that nothing changes (Board.quiet); so are the calls that only compare the block. The reference goes through every round. The '
    'accesses, the times and the counts of both must be the same.',
    'Unicorn has no caches and no write buffers. That the CPU sees the memory itself rests on the cache setting of the firmware '
    '(cache_setting) and on the dsb instructions (barriers), not on the replay.',
    'The error record of the memory controller is read and never cleared: it keeps the first error until someone clears it.',
    'The GPU rail voltage is the regulator setting (nominal 1.10 V), not a measurement; the clock is that of '
    '../gpu-clock-init, whose voltage.py compares that setting with the stock voltage table.',
    'Waits are counted by the model as requested, not measured. That the clock of the GPU runs 384 times a microsecond is an expectation '
    'which the run is to confirm; nothing is judged by it.',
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
    parts, rounds = [range(k, len(replay.SCENARIOS), 80) for k in range(80)], range(ROUNDS + len(ENDLESS))
    exes = []
    for script, folder in ((step7, work / 'stock'), (step6, work / 'stock-6')):
        folder.mkdir()
        exes.append(script.compile_all(folder, script.load_sources())['physical'])
    with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context('fork')) as pool, \
            concurrent.futures.ThreadPoolExecutor(1) as beside:
        runs = [pool.submit(replay_part, image, nm, part) for part in parts]
        stock = [pool.submit(against_stock, *exes, image, nm, rounds[k::2 * jobs]) for k in range(2 * jobs)]
        own = beside.submit(replay.selftest, pool)
        calls = replay.sweep(image, nm, seen)
        for done in runs:
            for out, part in zip((told, traces, passed), done.result()):
                out.update(part)
        seen = seen.union(*(t[0] for t in traces.values()))
        stores, tables, words, limits = zip(*(done.result() for done in stock))
        compared = dict(rounds=ROUNDS, stores=sum(stores), stores_that_depend_on_a_register=len(set().union(*words)),
                        table_words_compared=sum(tables), loads_before_giving_up={k: v for part in limits for k, v in sorted(part.items())})
        checks = dict(own.result(), against_stock=compared, cache_setting=cache_setting(image, nm))
    require(told.keys() == traces.keys() == set(range(len(replay.SCENARIOS))), 'a scenario did not run')
    require(compared['loads_before_giving_up'].keys() == {wait for wait, *_ in ENDLESS}, 'a wait was not compared')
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
        format='mocha-gpu-copy-engine-1',
        scope='Offline link and replay of a GK20A probe that writes power state, the priv ring reset, the first clock setting, the '
              'stock FIFO reset and enable, the stock setup of the way to the memory, the graphics unit without firmware, one channel '
              'with one job for the copy engine and one command, and one block of RAM; no image, no device.',
        physical_boot=False, image_packed=False, physical_values=None,
        sources={str(p.relative_to(ROOT)): sha(p) for p in dict.fromkeys(
                 (Path(__file__).resolve(), SOC_SIDE, OBSERVER, HERE / 'replay.py', HERE / 'stock_sequence.py', stock_sequence.DATA,
                  mp.LAUNCH, *SCRIPTS, replay.FIFO_STEP / 'stock-sequence.json', replay.MEMORY_STEP / 'stock-sequence.json', replay.FIELD_FIFO,
                  stock_sequence.STEP7_DATA, stock_sequence.STEP7_FIELD, stock_sequence.GUARD_SOURCE, FIRST / 'README.md',
                  step7.IDLE_FIELD, step7.MEMORY_FIELD, step7.KCONFIG, step7.OLD_NOUVEAU, *NEW_HEADERS, *stock_sequence.CITED,
                  TRIAD / 'gpu-power-on/reference/palmas-regulator.c', TRIAD / 'gpu-clock-init/voltage.py',
                  TRIAD / 'gpu-idle-state/reference/clk_gk20a.c', step6.TREE, step6.UBOOT_CONFIG,
                  *before.SOURCES, *step6.SOURCES, *step7.SOURCES, *step7.MANUAL, *references))},
        stock=stock,
        link=dict(control_inputs=len(inputs), inputs=len(staged), replaced=['diagnostic.o'], added=['gpu-copy.o'],
                  control_raw_sha256=mp.RAW_HASH, raw_sha256=sha(work / 'firmware.bin'),
                  map_sha256=hashlib.sha256(nm.encode()).hexdigest(), **objects),
        symbols={k: hex(sym[k]) for k in names},
        linked_calls=chain, probe_callees=callees, soc_opcodes=soc_ops, soc_literals=literals,
        replay=cases, **checks, sweep_calls=calls, instructions_all_executed=executed,
        executed_by_scenarios=dict(all_of_them=len(cases), a_few_that_execute_as_much=len(few({n: t[0].keys() for n, t in traces.items()}))))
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
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-copy-', dir=args.scratch) as tmp, \
            contextlib.redirect_stdout(sys.stderr):           # the firmware helpers print progress
        result = build(Path(tmp), mutate=not args.no_mutations, jobs=args.jobs)
    text = json.dumps(result, indent=2) + '\n'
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
