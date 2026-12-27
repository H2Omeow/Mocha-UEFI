#!/usr/bin/python3 -B
"""Offline link of the GK20A first command probe (../gpu-memory-path plus the graphics unit without firmware, one channel and one
command). Never packs a boot image or media.

Starts from the identity control link that ../cpu-mp-field reproduces byte for
byte and makes the two changes ../gpu-board-facts made: the launcher is
recompiled so that observe.h runs right before do_bootefi_exec, and one object,
gpu-command.o, is added right after it. Then:
  - stock checks: stock_sequence.py runs the stock code again and gives exactly
    stock-sequence.json; every GK20A offset of replay.py is that of the stock header,
    and so are the bits of the units and the three words of the memory controller's
    error record;
  - against the stock code: the linked probe and the compiled stock C code, with the same
    random register contents and the same length of all waits, make the same stores from
    M1 to the end apart from one flush this project adds to the window test, put the same
    words into the tables, the runlist, the ring and the command, use the window the same
    way, load as often in every wait, and the probe never waits shorter;
  - object checks: gpu-command.o has no imports and exports its twelve routines only;
  - link checks: only the launcher is replaced and gpu-command.o added; every
    other input is the control's; no AP component or MP query;
  - linked checks: the Windows dispatch reaches the probe once; the probe calls
    only puts, printf, video_sync_all, udelay, timer_get_us,
    i2c_get_chip_for_busnum, dm_i2c_reg_read, dm_i2c_reg_write, flush_dcache_range,
    mmu_set_region_dcache_behaviour and the twelve gpu-command.c routines, with no
    indirect call; gpu-command.c calls nothing and uses only the plain instructions in
    ALLOWED; its literals are designed addresses and values (designed_literals()); a dsb stands
    between the RAM stores of the CPU and every return, and before each single look at the
    RAM, which Unicorn cannot show; the physical block write and erase stubs still return 0;
  - cache setting: the firmware's own mmu_set_region_dcache_behaviour, run in Unicorn on
    a table, changes the entry of the block and no other;
  - replay.py runs the linked probe in Unicorn against its board model;
  - replay.sweep() runs each gpu-command.c routine alone with every small argument:
    the literals above only bound the page, this shows the exact addresses;
  - coverage: every instruction of the probe executed in a scenario or the sweep;
  - mutations of gpu-command.c and observe.h, each relinked, must fail the replay. Those of
    ../gpu-memory-path/build.py whose place is still the same text are taken from there;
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
MEMORY = TRIAD / 'gpu-memory-path'

SCRIPTS = {TRIAD / 'cpu-mp-field/build.py': '9d45b0e58b1ba4656a10392e789d6d8fd7e6144ab1734d2c38adacdf1edf13c3',
           TRIAD / 'gpu-fifo-enable/stock_sequence.py': '4ac2aa7c274fcbd19af2195c691972f02d1cd76af0f9a611c8f22e7bf14ec91a',
           MEMORY / 'stock_sequence.py': 'a8f7a242a91dd3ad1a23252f34bdae4cbcebc685941e3aaa942f9081257c33bd',
           MEMORY / 'build.py': '35526ffd203413a4ba8b260b2032fda3543f79b812e9250a1a0a069808e63046'}   # read, not run: see mutations()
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
step6 = stock_sequence.step6                                             # ../gpu-memory-path/stock_sequence.py
before = load('mocha_gpu_fifo_stock_sequence', TRIAD / 'gpu-fifo-enable/stock_sequence.py')

RECEIPT = HERE / 'receipt.json'
SOC_SIDE, OBSERVER = HERE / 'gpu-command.c', HERE / 'observe.h'
C, H = SOC_SIDE.name, OBSERVER.name
OBJECTS = {C: 'gpu-command.o', H: 'diagnostic-observer.o'}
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
    # What the compiler makes of mgp_want(): the words for the pages of the USERD follow from their places, counted from the start of the
    # block or from address 0; and a bit for each 64 KB of which only the first page is a table.
    entry, one_page = replay.PLACE['pt'] - replay.BLOCK + 8, sum(1 << (replay.PLACE[p] - replay.BLOCK >> 16) - 1 for p in ('inst', 'pd', 'channel', 'commands'))
    folded = {replay.WANT[entry // 4] - 2 * entry, replay.WANT[entry // 4] - 2 * (replay.BLOCK + entry), -(replay.BLOCK + entry), ~one_page}
    return {*addresses, *(a & ~0xfff for a in addresses), *values, *(~w & 0xffffffff for w in values),
            0x57137fff, 0x5717efff,                                      # the compiler reaches 0x57137xxx as 0x57137fff - n
            0xdead0000, 0xffffffff,                                      # what an unknown number returns
            replay.BLOCK, replay.BLOCK_SIZE, replay.PATTERN, replay.BLOCK + replay.TEST_AT, *(w & 0xffffffff for w in folded),
            *replay.TABLE_WORDS, *(replay.WANT[at // 4] for at in replay.TABLE_WORDS)}


# Everything gpu-command.c may be made of, with any condition: no call, no byte or multiple store, no coprocessor. A dsb only in the
# routines and places that barriers() checks.
ALLOWED = re.compile(r'dsb|(add|and|ands|asr|b|bics?|bx|cmn|cmp|eor|ldr|lsr|mov|movt|movw|mvn|orr|str|sub|tst)'
                     r'(eq|ne|cs|cc|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)?')
TABLES = ('mgp_word_at', 'mgp_window_at')
MARKERS = (b'begin schema=gpu-first-command/1\n\0', b'\nram: f4000000-f40fffff fill, check\0', b'\nram: does not hold, nothing switched on\0',
           b'\npower: 1 hold\0', b' 4 rail\0', b' 8 BOOT_0\0', b'\nrestoring\0', b'\nram: check\0',
           b'\nring: state differs, GPU not written\0', b'\npll: state differs, PLL not written\0',
           b'\npll: not used, clock left on bypass\0', b'\npll: sel_vco does not read 1, FIFO not written\0',
           b'\nfifo: state differs, FIFO not written\0', b'\nfifo: not as expected, F3-F16 not written\0',
           b'\nfifo: error word, stores stopped\0', b'\nmem: not as expected, window not bound\0',
           b'\nmem: not bound or not flushed, window not used\0', b'\nmem: not invalidated, window not used\0',
           b'\nwindow: not as expected, stopped\0', b'\nchannel: graphics unit not as expected, no channel\0',
           b'\nchannel: not bound as expected, runlist not submitted\0', b'\nchannel: runlist not taken as expected, not started\0',
           b'\nstart: place in the ring is not 0, not started\0', b' G3\0', b' E3\0', b' no result: flush\0',
           b'\noff:\0', b' Q1-Q9\0', b' S1-S3\0', b'\npll: off\0', b' %08x\0', b'end sum=%08x\n\0',
           b'Mocha R7 | not continuing | hold POWER to switch off\n\0')


def stock_checks():
    """What replay.py takes for the stock code is what the stock code does, and its offsets and bits are those of the stock headers."""
    derived, name, limits, _ = stock_sequence.fresh()
    rows, _ = derived['physical']
    require(stock_sequence.DATA.read_text() == stock_sequence.as_json(derived['physical'], name, limits),
            'stock-sequence.json is not what the stock code does')
    headers = {n: text for source in (before, step6, stock_sequence) for n, text in source.load_sources().items() if n.startswith('hw_')}
    offsets = {n: (int(base, 16), int(stride or 0)) for n, base, stride in re.findall(
        r'static inline u32 (\w+)_r\((?:void|u32 i)\)\s*\{\s*return (0x[0-9a-f]+)U?(?: \+ i\*(\d+))?;', ''.join(headers.values()))}
    for short, off, full, index in replay.REGS:
        base, stride = offsets[full]
        require((index is None) == (stride == 0) and base + (index or 0) * stride == off, f'{short} is not at {off:06x} in the stock header')
    for units, bits in ((('pfb', 'l2', 'xbar', 'hub'), replay.MEMORY_PATH), (('pgraph', 'blg', 'perfmon'), replay.GRAPHICS)):
        require(sum(before.constants(headers, *(f'mc_enable_{u}_enabled_f' for u in units))) == bits, f'mc_enable bits of {units}')
    record = (MEMORY / 'reference/mc-errors/mcerr.h').read_text()
    at = [int(re.search(r'^#define %s\s+(0x[0-9a-fA-F]+)$' % n, record, re.M)[1], 16) for n in ('MC_INT_STATUS', 'MC_ERR_STATUS', 'MC_ERR_ADR')]
    require([replay.MC_CTRL & ~0xfff | a for a in at] == list(replay.MC_ERROR), 'error record of the memory controller')
    clients = re.search(r'mc_clients\[\] = \{\n(.*?)\n\};', (MEMORY / 'reference/mc-errors/mcerr-t12.c').read_text(), re.S)[1].split('\n')
    require([n for n, line in enumerate(clients) if '"gpu"' in line] == list(replay.MC_GPU_CLIENTS), 'client numbers of the GPU')
    return dict(stock_accesses=len(rows), stock_stores=len(replay.WHOLE), words_in_the_tables=len(replay.TABLE_WORDS),
                offsets_from_stock_headers=len(replay.REGS))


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
    where = [(stock_sequence.PLACE.get(n, block + 0xd0000),) * 2 for n in stock_sequence.PIECES]              # the spare runlist stays empty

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
        log, memory = stock_sequence.run(exe, where, f'noise{noise:x}', f'busy{busy}', *stock_sequence.PARTS, regs={0x100c80: word})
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
        return events, flags, [b for _, kind, a, b in log if (kind, a) == ('R', stock_sequence.BUSY)], memory

    def tail(events):
        """Ours, from M1 to S3: without E1..E3, without the flush in the window test, which this project adds between B3 and B5, and
        without what the probe loads for the record right after "start"."""
        first = [i for i, e in enumerate(events) if e[:2] == ('W', 0x000200)][4]              # ring off, ring on, F1, F2, M1
        last = next(i for i, e in enumerate(events) if i > first and e[0] == 'W' and e[1] >> 12 == 0x137)     # the PLL
        start = next(i for i, e in enumerate(events) if e == ('w', replay.PUT_VA, 1))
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
        seen |= {m[0] for m in made if m[0][0] in (0x100c80, stock_sequence.BUSY)}
        # The window: the stock self-test, then the probe only reads, then the stock way to start, then it only reads.
        used, stock_used = [e for e in kept if e[0] in 'rw'], [e for e in wanted if e[0] in 'rw']
        again = 5 + 1 + len(replay.PAGES_READ)
        require([used[:5], used[again:again + 3]] == [stock_used[:5], stock_used[5:]] and
                not any(e[0] == 'w' for e in used[5:again] + used[again + 3:]), f'another use of the window: {used}, {stock_used}')
        # Every word of the tables, the USERD, the runlist, the ring and the command, as the GPU finds them at "start".
        require(len(block_at_start) == 1, 'not started once')
        require(not any(piece in ('result', 'spare') for piece, _ in memory), 'the stock code fills the result page or a second runlist')
        for piece, size in replay.TABLE_SIZE.items():
            words = {off: w for (p, off), w in memory.items() if p == piece}
            for (p, off), (found, here) in stock_sequence.OWN.items():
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
    soc = compiled('gpu-command.o', (C,), SOC_FLAGS)
    require(not run([pfx + 'nm', '-u', soc]).strip(), 'gpu-command.o depends on an external routine')
    require(sorted(run([pfx + 'nm', '--defined-only', '-g', soc]).split()[2::3]) == sorted(SOC),
            'gpu-command.o must export its twelve routines only')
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
    require(ops and not odd, f'gpu-command.c uses {odd}')
    require(barriers(dis) == ops.count('dsb'), 'a dsb outside the routines that need one')
    require(all(t in sym for t in TABLES), 'an offset table has no symbol')
    wide = {v for v in literals if v > 0xffff} - {sym[t] for t in TABLES}            # their own addresses
    odd = sorted('%08x' % v for v in wide - designed_literals())
    require(not odd, f'gpu-command.c literal outside the designed set: {odd}')
    return chain, sorted(set(callees)), sorted(set(ops)), sorted('%08x' % v for v in wide) + ['&' + t for t in TABLES]


def coverage(work, sym, name, seen):
    """Every instruction of the probe and of gpu-memory.c is in seen: it executed, condition true, at least once."""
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


def generated(texts):
    """The same few mistakes for every entry of the two offset tables, every store from T1 on, every use of the window, every table word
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
    for table, entries in (('mgp_word_at', 108), ('mgp_window_at', 20)):
        rows = re.search(r'%s\[%d\] = \{\n(.*?)\n\};' % (table, entries), whole, re.S)[1]
        found = [m for m in re.finditer(r'0x[0-9a-f]{5,6}(?=,)', re.sub(r'/\*.*?\*/', lambda m: ' ' * len(m[0]), rows))]
        require(len(found) == entries, f'{table}: {len(found)} entries found')
        out += [(f'{table}: entry {n} is the next word', C, rows, rows[:m.start()] + f'{int(m[0], 16) + 4:#08x}' + rows[m.end():])
                for n, m in enumerate(found)]
    for op, label in enumerate([*replay.LABELS, 'M1', 'M2', 'M3', 'M4', 'M5, M6', 'M7', 'M8', 'M9', 'L1', *replay.NEW_LABELS], 13):
        found = re.findall(r'(\tcase %d:\t/\* %s [^\n]*\n\t\tMGP_REG\(0x(57[0-9a-f]{6})\) = ([^\n;]+);\n)' % (op, label), body('void mocha_gpu_poke'))
        require(len(found) == 1, f'{label} is not store {op}')
        out += store(label, *found[0])
    puts_ = re.findall(r'(\tcase (\d):[^\n]*\n\t\tMGP_REG\(0x(58[0-9a-f]{6})\) = (0x[0-9a-f]+|0);\n)', body('void mocha_window_put'))
    require([n for _, n, _, _ in puts_] == list('012'), 'stores through the window')
    for (case, _, at, value), label in zip(puts_, ('B3', 'B5', 'G3')):
        out += store(label, case, at, value)
    words = re.findall(r'(\tcase 0x([0-9a-f]{5}): return 0x([0-9a-f]{8});)', whole)
    require(len(words) == 26, 'words in the tables')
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


def limit(what, old, before, after=''):
    """One load or round more and one less than old allows. before: what precedes MGP_LOADS in it."""
    return ways(H, old, (f'{what}: one too few', f'{before}MGP_LOADS{after}', f'{before}MGP_LOADS - 1{after}'),
                (f'{what}: one too many', f'{before}MGP_LOADS{after}', f'{before}MGP_LOADS + 1{after}'))


GATE_7 = '''	if (mgp_flags(v + MGP_GR + 6) || i < 6 || v[MGP_P + 2] != 0xf831112c || v[MGP_P + 3] != 0x00010001 ||
	    (v[MGP_GR + 4] & 1) || v[MGP_GR + 5] >> 31) {
'''
GATE_8 = '''	if (mgp_flags(v + MGP_CH + 7) || v[MGP_CH + 1] != 0x800f4080 || v[MGP_CH + 3] != 0x000f4090 ||
	    mgp_error(v[MGP_CH + 2]) || (v[MGP_CH + 2] & 0x000f0001) != 1 || v[MGP_CH + 4] || v[MGP_CH + 5] ||
	    mgp_error(v[MGP_CH + 6]) || (v[MGP_CH + 6] & 0xe000)) {
'''
GATE_9 = '	if (mgp_event(v + MGP_RUN + 2, i) || !i || (v[MGP_RUN + 3] & ~(1u << 30))) {\n'
GATE_10 = '	if (v[MGP_G] || v[MGP_G + 1]) {\n'
RESULT = '''	for (i = 0; i < MGP_LOADS; ++i) {
		if (mocha_ram_look(MGP_RESULT_AT) == MGP_PAYLOAD)
			break;
		udelay(20);
	}
	v[MGP_DONE] = i;
	if (i == MGP_LOADS)
		return;
	v[MGP_PHASE] = 18;
	(void)mgp_poll(seen, 21, 1u << 31, 1, MGP_LOADS);
	v[MGP_DONE + 1] = seen[0];
'''
EVENT = '''	if (taken && mgp_poll(dst, 21, 1u << 30, 1, MGP_LOADS)) {
		mocha_gpu_poke(51);
		mocha_gpu_poke(52);
		(void)mocha_gpu_word(21);	/* the store has arrived; then time for mc_intr_0 to follow */
		udelay(20);
	}
	return mgp_flags(dst + 2);
'''
IDLE = '''	(void)mgp_poll(v + MGP_IDLE, 65, 1u << 31, 0, MGP_LOADS);
	(void)mgp_poll(v + MGP_IDLE + 2, 66, 1u << 31, 0, MGP_LOADS);
'''
QUIET = '''	for (i = 0; i < MGP_LOADS; ++i) {
		mgp_read(now, 104, 108);
		for (k = 0; k < 4; ++k)
			if (mgp_error(now[k]))
				break;
		if (k < 4 || ((now[1] & (1u << 12)) && !(now[2] & 0x8000) && !(now[3] & 1)))
			break;
		udelay(20);
	}
	v[MGP_QUIET] = i;
	v[MGP_QUIET + 1] = now[2];
	v[MGP_QUIET + 2] = now[3];
	if (i == MGP_LOADS || k < 4)
		return;
'''
WANT_ENTRY = '''	if (at >= 0x40008 && at < 0x400a0)
		return at & 4 ? 0x00000001 : 0x00f40301 + (at - 0x40008) * 2;
'''
WANT_HEADER = '''	if (at >= 0xb0000 && at < 0xb0028 && !(at & 4))
		return 0x20010004 + (at - 0xb0000) / 8;
'''
WANT_ZERO = '''	if (piece >= 3 && piece < 8)		/* USERD, page table */
		return 0;
	if ((piece == 1 || piece == 2 || piece == 8 || piece == 11) && !(at & 0xf000))
		return 0;			/* instance block, page directory, channel, command: a page each */
	if ((piece == 9 || piece == 10) && !(at & 0xfc00))
'''
KEPT = 314                               # hand-written mutations of ../gpu-memory-path whose place is the same text here
MUTATIONS = [
    # ---- helpers
    *ways(H, 'return word >> 20 == 0xbad || word == 0xffffffff;',
          ('only badfxxxx taken for a register that does not answer', 'word >> 20 == 0xbad', 'word >> 16 == 0xbadf'),
          ('bad words not taken for a register that does not answer', 'word >> 20 == 0xbad || ', ''),
          ('ones not taken for a register that does not answer', ' || word == 0xffffffff', ''),
          ('any word with bit 31 taken for a register that does not answer', 'word == 0xffffffff', 'word >> 31')),
    *ways(H, '\tmgp_read(dst, 17, 22);\n\treturn (dst[0] | dst[1] | dst[2] | dst[3] | dst[4]) != 0;\n',
          ('flags: the last one not read', '17, 22', '17, 21'), ('flags never judged', '(dst[0] | dst[1] | dst[2] | dst[3] | dst[4]) != 0', '0'),
          ('flags: mc_intr_0 not judged', 'dst[0] | ', ''), ('flags: bus_intr_0 not judged', 'dst[1] | ', ''),
          ('flags: save_0 not judged', 'dst[2] | ', ''), ('flags: save_1 not judged', 'dst[3] | ', ''),
          ('flags: fifo_intr_0 not judged', ' | dst[4]', '')),
    *ways(H, '''	for (dst[0] = 0; dst[0] < MGP_VCO_LOADS; ++dst[0]) {
		dst[1] = mocha_gpu_word(2);
		if (dst[1] == want)
			return 1;
		if (mgp_error(dst[1]))
			return 0;
		udelay(2);
	}
	return 0;
''', ('sel_vco polled without waiting', '\t\tudelay(2);\n', ''),
          ('one sel_vco load too few', 'dst[0] < MGP_VCO_LOADS;', 'dst[0] < MGP_VCO_LOADS - 1;'),
          ('one sel_vco load too many', 'dst[0] < MGP_VCO_LOADS;', 'dst[0] <= MGP_VCO_LOADS;'),
          ('sel_vco judged by its lowest bit', 'if (dst[1] == want)', 'if ((dst[1] & 1) == want)'),
          ('any sel_vco word taken', 'if (dst[1] == want)', 'if (dst[1] == want || dst[0] == 3)'),
          ('a sel_vco that never changes taken for good', '\t}\n\treturn 0;\n', '\t}\n\treturn 1;\n'),
          ('sel_vco waited for although it does not answer', '\t\tif (mgp_error(dst[1]))\n\t\t\treturn 0;\n', ''),
          ('a sel_vco that does not answer taken for good', '\t\t\treturn 0;\n', '\t\t\treturn 1;\n')),
    *ways(H, '''		dst[1] = mocha_gpu_word(n);
		if (mgp_error(dst[1]))
			return 0;
		if (!(dst[1] & mask) == !set)
			return 1;
		udelay(20);
	}
	return 0;
''', ('a wait without pauses', '\t\tudelay(20);\n', ''), ('a wait with shorter pauses', 'udelay(20)', 'udelay(19)'),
          ('a wait goes on although the register does not answer', '\t\tif (mgp_error(dst[1]))\n\t\t\treturn 0;\n', ''),
          ('a wait for a register that does not answer taken for good', '\t\t\treturn 0;\n', '\t\t\treturn 1;\n'),
          ('a wait that never ends taken for good', '\t}\n\treturn 0;\n', '\t}\n\treturn 1;\n'),
          ('all bits of a mask wanted instead of one', 'if (!(dst[1] & mask) == !set)', 'if ((dst[1] & mask) == (set ? mask : 0))')),
    *ways(H, 'for (dst[0] = 0; dst[0] < loads; ++dst[0]) {', ('every wait: one load too few', '< loads', '< loads - 1'),
          ('every wait: one load too many', '< loads', '<= loads')),
    ('checksum of the FIFO words does not depend on the order', H, '(v[MGP_FSUM] << 1 | v[MGP_FSUM] >> 31) ^ v[MGP_F]', 'v[MGP_FSUM] ^ v[MGP_F]'),
    ('checksum of the FIFO words does not start at 0', H, '\tv[MGP_FSUM] = 0;\n', ''),
    # ---- the way to the memory: read-backs and gates of ../gpu-memory-path as they are written here
    *((f'M2 without {unit}', C, 'four units on */\n\t\tMGP_REG(0x57000200) = 0xe031012c;',
       f'four units on */\n\t\tMGP_REG(0x57000200) = {0xe031012c & ~bit:#x};') for unit, bit in (
        ('hub', 1 << 29), ('pfb', 1 << 20), ('l2', 1 << 3), ('xbar', 1 << 2))),
    ('no wait after M2', H, '\tudelay(20);\n\tmgp_say(" look");\n\ti = mgp_flags(v + MGP_OPEN);', '\tmgp_say(" look");\n\ti = mgp_flags(v + MGP_OPEN);'),
    *((f'memory controller record before the window: word {n} not read', H, f'\tv[MGP_MC{plus}] = mocha_gpu_get({7 + n});\n', '')
      for n, plus in enumerate(('', ' + 1', ' + 2'))),
    *ways(H, '''	if (i || v[MGP_M + 1] != 0xe031012c || mgp_error(v[MGP_OPEN + 5]) || mgp_error(v[MGP_OPEN + 6]) ||
	    (v[MGP_OPEN + 6] & (1u << 16))) {
''', ('units: gate ignores the flags', 'i || ', ''), ('units: gate ignores mc_enable', 'v[MGP_M + 1] != 0xe031012c || ', ''),
          ('units: gate ignores an fb_mmu_ctrl that does not answer', 'mgp_error(v[MGP_OPEN + 5]) || ', ''),
          ('units: gate ignores an fb_mmu_debug_ctrl that does not answer', 'mgp_error(v[MGP_OPEN + 6]) ||\n', '\n'),
          ('units: gate ignores bit 16 of fb_mmu_debug_ctrl', '(v[MGP_OPEN + 6] & (1u << 16))', '0')),
    *ways(H, 'if (mgp_flags(v + MGP_BOUND) || !i) {',
          ('invalidation: gate ignores the flags', 'mgp_flags(v + MGP_BOUND) || !i', '(mgp_flags(v + MGP_BOUND), !i)'),
          ('invalidation: gate ignores a wait that did not end', ' || !i', '')),
    ('stop of the window test not told', H, '\tif (v[MGP_PHASE] < 13)\n\t\tputs("\\nwindow: not as expected, stopped");\n', ''),
    # ---- the window test
    *ways(H, '\tif (mgp_flagged(v) || v[MGP_TEST])\n\t\treturn;\n\t++v[MGP_STEPS];\n', ('B1 not judged', ' || v[MGP_TEST]', ''),
          ('flag at B1 let through', 'mgp_flagged(v) ||', '(mgp_flagged(v), 0) ||'), ('B1 not counted', '\t++v[MGP_STEPS];\n', '')),
    *ways(H, '''	if (mgp_flagged(v) || v[MGP_TEST + 1] != 0x33) {
		mocha_ram_put(1);		/* the GPU has written nothing: the CPU puts its own word back */
		return;
	}
	++v[MGP_STEPS];
	mgp_say(" B3 B4");
	mocha_window_put(0);
''', ('B2 not judged', ' || v[MGP_TEST + 1] != 0x33', ''), ('flag at B2 let through', 'mgp_flagged(v) ||', '(mgp_flagged(v), 0) ||'),
          ('B2 not counted', '\t++v[MGP_STEPS];\n', ''),
          ('33 left in the memory when B2 is wrong', '\t\tmocha_ram_put(1);', '\t\t;'),
          ('B3 made twice', '\tmocha_window_put(0);\n', '\tmocha_window_put(0);\n\tmocha_window_put(0);\n')),
    ('B3 before B2', H, '\tv[MGP_TEST + 1] = mocha_window_get(0);\n', '\tmocha_window_put(0);\n\tv[MGP_TEST + 1] = mocha_window_get(0);\n'),
    *ways(H, '''	v[MGP_TEST + 2] = mocha_window_get(0);
	v[MGP_TEST + 3] = mocha_ram_look(0x30000);	/* for the record: the stock code only warns here */
	if (mgp_flagged(v) || v[MGP_TEST + 2] != 0x55)
		return;
	++v[MGP_STEPS];
	mgp_say(" flush");
	if (!mgp_flush(v + MGP_TEST + 4))
		return;
	v[MGP_TEST + 6] = mocha_ram_look(0x30000);
	if (v[MGP_TEST + 6] != 0x55)
		return;
	++v[MGP_STEPS];
	mgp_say(" B5");
''', ('B4 from the CPU instead of the window', 'v[MGP_TEST + 2] = mocha_window_get(0);', 'v[MGP_TEST + 2] = mocha_ram_look(0x30000);'),
          ('B4 not judged', ' || v[MGP_TEST + 2] != 0x55', ''), ('flag at B4 let through', 'mgp_flagged(v) ||', '(mgp_flagged(v), 0) ||'),
          ('what the CPU sees at once is judged', 'v[MGP_TEST + 2] != 0x55)', 'v[MGP_TEST + 2] != 0x55 || v[MGP_TEST + 3] != 0x55)'),
          ('what the CPU sees at once not recorded', '\tv[MGP_TEST + 3] = mocha_ram_look(0x30000);', '\t;'),
          ('no flush after B4', '\tif (!mgp_flush(v + MGP_TEST + 4))\n\t\treturn;\n', ''),
          ('flush after B4 not judged', '\tif (!mgp_flush(v + MGP_TEST + 4))\n\t\treturn;\n', '\t(void)mgp_flush(v + MGP_TEST + 4);\n'),
          ('what the CPU sees after B4 not judged', '\tif (v[MGP_TEST + 6] != 0x55)\n\t\treturn;\n', ''),
          ('B4 not counted', '\t++v[MGP_STEPS];\n\tmgp_say(" flush");', '\tmgp_say(" flush");'),
          ('flush after B4 not counted', '\t++v[MGP_STEPS];\n\tmgp_say(" B5");', '\tmgp_say(" B5");')),
    *ways(H, '''	if (mgp_flagged(v) || v[MGP_TEST + 7])
		return;
	++v[MGP_STEPS];
	mgp_say(" pages");
	for (i = 0; i < 17; ++i) {
		v[MGP_PAGE] = mocha_window_get(1 + i);
		if (mgp_flagged(v) || v[MGP_PAGE] != mocha_ram_want(mgp_page_at[i]))
			return;
		++v[MGP_STEPS];
	}
	if (!mgp_flags(v + MGP_READY))
		mgp_channel(v);
''', ('B5 not judged', ' || v[MGP_TEST + 7]', ''), ('flag at B5 let through', 'mgp_flagged(v) || v[MGP_TEST', '(mgp_flagged(v), 0) || v[MGP_TEST'),
          ('B5 not counted', '\t++v[MGP_STEPS];\n\tmgp_say(" pages");', '\tmgp_say(" pages");'),
          ('pages: the last word not read', 'i < 17', 'i < 16'), ('pages: the first word not read', 'i = 0;', 'i = 1;'),
          ('pages: nothing judged', ' || v[MGP_PAGE] != mocha_ram_want(mgp_page_at[i])', ''),
          ('pages: flag let through', 'mgp_flagged(v) || v[MGP_PAGE]', '(mgp_flagged(v), 0) || v[MGP_PAGE]'),
          ('pages: compared with what the CPU sees now', 'mocha_ram_want(mgp_page_at[i])', 'mocha_ram_look(mgp_page_at[i])'),
          ('pages: a wrong word does not stop it', '\t\t\treturn;\n\t\t++v[MGP_STEPS];', '\t\t\tcontinue;\n\t\t++v[MGP_STEPS];'),
          ('flags before the channel not judged', '\tif (!mgp_flags(v + MGP_READY))\n\t\tmgp_channel(v);',
           '\t(void)mgp_flags(v + MGP_READY);\n\tmgp_channel(v);'),
          ('flags before the channel not read', 'if (!mgp_flags(v + MGP_READY))', 'if (v[MGP_PHASE] == 12)')),
    # One word on; for the last word of the command one back, because the word behind it is 0 as well.
    *((f'pages: another place in the memory for word {n}', H, row, row.replace(f'{at:#x}', f'{at + (4 if n != 12 else -4):#x}')) for row, places in (
        ('\t0xa0000, 0xa0004,\n', {1: 0xa0000, 2: 0xa0004}),
        ('\t0xb0000, 0xb0004, 0xb0008, 0xb000c, 0xb0010, 0xb0014, 0xb0018, 0xb001c, 0xb0020, 0xb0024,\n', {3 + k: 0xb0000 + 4 * k for k in range(10)}),
        ('\t0xc0100, 0xc0104, 0xc0108, 0xc010c, 0xc0ffc,\n', dict(zip(range(13, 18), (0xc0100, 0xc0104, 0xc0108, 0xc010c, 0xc0ffc)))))
      for n, at in places.items()),
    # ---- graphics unit, channel, runlist: stores, read-backs, waits
    *((f'{what} before {label}', H, f'\tmocha_gpu_poke({op});\n', f'\tmocha_gpu_poke({other});\n\tmocha_gpu_poke({op});\n') for what, label, op, other in (
        ('P1', 'N1', 42, 43), ('P2', 'P1', 43, 44), ('P3', 'P2', 44, 45), ('C2', 'C1', 46, 47), ('C3', 'C2', 47, 48), ('R1', 'C3', 48, 49),
        ('R2', 'R1', 49, 50), ('K2', 'K1', 54, 55), ('K3', 'K2', 55, 56), ('K4', 'K3', 56, 57))),
    *((f'{label} read back from another word', H, f'v[{slot}] = mocha_gpu_word({n});', f'v[{slot}] = mocha_gpu_word({n - 1});') for label, slot, n in (
        ('N1', 'MGP_P', 47), ('P1', 'MGP_P + 1', 0), ('P2', 'MGP_P + 2', 0), ('P3', 'MGP_P + 3', 48), ('C1', 'MGP_CH', 53), ('C2', 'MGP_CH + 1', 54),
        ('C3', 'MGP_CH + 2', 53), ('R1', 'MGP_CH + 3', 55), ('K1', 'MGP_K', 53), ('K4', 'MGP_K + 5', 54))),
    *((f'{what} after {label}', H, f'\tv[MGP_P + {n}] = mocha_gpu_word(0);\n\tudelay(20);\n', f'\tv[MGP_P + {n}] = mocha_gpu_word(0);\n{wait}')
      for n, label in ((1, 'P1'), (2, 'P2')) for what, wait in (('no wait', ''), ('shorter wait', '\tudelay(19);\n'))),
    ('graphics unit: one word not looked at', H, 'mgp_read(v + MGP_GR, 49, 55);', 'mgp_read(v + MGP_GR, 49, 54);'),
    # Not a mutation: word 5, whose error words all have bit 31 set, so that the test of that bit refuses them.
    *((f'graphics unit: word {n} may read as an error', H, 'if (mgp_error(v[MGP_GR + i]))', f'if (i != {n} && mgp_error(v[MGP_GR + i]))')
      for n in range(5)),
    *ways(H, GATE_7, ('graphics unit: gate ignores the flags', 'mgp_flags(v + MGP_GR + 6) ||', '(mgp_flags(v + MGP_GR + 6), 0) ||'),
          ('graphics unit: gate ignores error words', ' || i < 6', ''), ('graphics unit: gate ignores mc_enable', ' || v[MGP_P + 2] != 0xf831112c', ''),
          ('graphics unit: gate ignores gr_gpfifo_ctl', ' || v[MGP_P + 3] != 0x00010001', ''),
          ('graphics unit: gate ignores a channel that is on', '(v[MGP_GR + 4] & 1) || ', ''),
          ('graphics unit: gate ignores a channel that is bound', ' || v[MGP_GR + 5] >> 31', '')),
    ('channel: a word not looked at', H, 'mgp_read(v + MGP_CH + 4, 56, 59);', 'mgp_read(v + MGP_CH + 4, 56, 58);'),
    *ways(H, GATE_8, ('channel: gate ignores the flags', 'mgp_flags(v + MGP_CH + 7) ||', '(mgp_flags(v + MGP_CH + 7), 0) ||'),
          ('channel: gate ignores where it is bound', ' || v[MGP_CH + 1] != 0x800f4080', ''),
          ('channel: gate ignores the place of the runlist', ' || v[MGP_CH + 3] != 0x000f4090', ''),
          ('channel: gate ignores a ccsr_channel that does not answer', 'mgp_error(v[MGP_CH + 2]) || ', ''),
          ('channel: gate ignores its runlist', '0x000f0001) != 1', '0x00000001) != 1'),
          ('channel: gate ignores that it is not on', '0x000f0001) != 1', '0x000f0000) != 0'),
          ('channel: gate ignores fifo_sched_disable', 'v[MGP_CH + 4] || ', ''), ('channel: gate ignores a runlist that is there', ' || v[MGP_CH + 5]', ''),
          ('channel: gate ignores an fifo_pbdma_status that does not answer', 'mgp_error(v[MGP_CH + 6]) || ', ''),
          *((f'channel: gate ignores bit {bit} of fifo_pbdma_status', '0xe000', f'{0xe000 & ~(1 << bit):#x}') for bit in (13, 14, 15))),
    *limit('wait for the runlist', '\ti = mgp_poll(v + MGP_RUN, 57, 1u << 20, 0, MGP_LOADS);\n', '0, '),
    ('wait for the runlist: another bit', H, 'mgp_poll(v + MGP_RUN, 57, 1u << 20, 0,', 'mgp_poll(v + MGP_RUN, 57, 1u << 21, 0,'),
    ('runlist not waited for', H, '\ti = mgp_poll(v + MGP_RUN, 57, 1u << 20, 0, MGP_LOADS);\n', '\ti = 1;\n'),
    *limit('wait for bit 30', EVENT, '1, '),
    *ways(H, EVENT, ('bit 30 waited for although the runlist was not taken', 'taken && ', ''), ('bit 28 waited for instead of bit 30', '1u << 30', '1u << 28'),
          ('bit 30 looked at once only', 'MGP_LOADS', '1'), ('E1 and E2 without bit 30', 'mgp_poll(dst, 21, 1u << 30, 1, MGP_LOADS)',
                                                             '(mgp_poll(dst, 21, 1u << 30, 1, MGP_LOADS), 1)'),
          ('E2 before E1', '\t\tmocha_gpu_poke(51);\n', '\t\tmocha_gpu_poke(52);\n\t\tmocha_gpu_poke(51);\n'),
          ('no load after E2', '\t\t(void)mocha_gpu_word(21);', '\t\t;'), ('no pause after E2', '\t\tudelay(20);\n', ''),
          ('flags after a runlist not judged', 'return mgp_flags(dst + 2);', 'return mgp_flags(dst + 2) > 1;')),
    # Not a mutation: without "!i" the last word of the wait for bit 30, which then was not loaded, refuses all the same.
    *ways(H, GATE_9, ('runlist: gate ignores the flags', 'mgp_event(v + MGP_RUN + 2, i) ||', '(mgp_event(v + MGP_RUN + 2, i), 0) ||'),
          ('runlist: gate ignores other bits before E2', ' || (v[MGP_RUN + 3] & ~(1u << 30))', '')),
    *((f'{name}: refused, but goes on', H, f'\t\tputs("\\n{text}");\n\t\treturn;\n', f'\t\tputs("\\n{text}");\n') for name, text in (
        ('graphics unit', 'channel: graphics unit not as expected, no channel'), ('channel', 'channel: not bound as expected, runlist not submitted'),
        ('runlist', 'channel: runlist not taken as expected, not started'), ('start', 'start: place in the ring is not 0, not started'))),
    # ---- start and result
    *ways(H, '\tv[MGP_G] = mocha_window_get(18);\n\tv[MGP_G + 1] = mocha_window_get(19);\n', ('G1 left out', '\tv[MGP_G] = mocha_window_get(18);\n', ''),
          ('G2 left out', '\tv[MGP_G + 1] = mocha_window_get(19);\n', ''), ('G1 looks at GP_GET', 'mocha_window_get(18)', 'mocha_window_get(19)')),
    *ways(H, GATE_10, ('start: gate ignores GP_PUT', 'v[MGP_G] || ', ''), ('start: gate ignores GP_GET', ' || v[MGP_G + 1]', '')),
    *ways(H, '\tmocha_window_put(2);\n', ('G3 left out', 'mocha_window_put(2)', '(void)0'), ('G3 made twice', '(2);\n', '(2);\n\tmocha_window_put(2);\n'),
          ('G3 read back at once', '(2);\n', '(2);\n\t(void)mocha_window_get(18);\n')),
    ('G3 before the gate', H, '\tv[MGP_G] = mocha_window_get(18);\n', '\tmocha_window_put(2);\n\tv[MGP_G] = mocha_window_get(18);\n'),
    *limit('looks for the result', RESULT, 'i < ', ';'), *limit('wait for the interrupt', RESULT, '1, '),
    *ways(H, RESULT, ('result: another word', 'mocha_ram_look(MGP_RESULT_AT)', 'mocha_ram_look(MGP_RESULT_AT + 4)'),
          ('result: any change taken for it', '== MGP_PAYLOAD', '!= mocha_ram_want(MGP_RESULT_AT)'),
          ('result: looked for without pauses', '\t\tudelay(20);\n', ''), ('result: looks not recorded', 'v[MGP_DONE] = i;', 'v[MGP_DONE] = 0;'),
          ('result: taken as there although it is not', '\tif (i == MGP_LOADS)\n\t\treturn;\n', ''),
          ('interrupt not waited for', '\t(void)mgp_poll(seen, 21, 1u << 31, 1, MGP_LOADS);\n', '\tseen[0] = 0;\n'),
          ('interrupt: another bit', '1u << 31', '1u << 30'), ('interrupt: loads not recorded', 'seen[0];', '0;')),
    # ---- the looks
    *ways(H, '\tif (v[MGP_PHASE] >= 17)\n\t\tfor (i = 0; i < 4; ++i)\n\t\t\tv[MGP_RESULT + i] = mocha_ram_look(MGP_RESULT_AT + 4 * i);\n',
          ('look: result not looked at when it is late', '>= 17', '>= 18'), ('look: result looked at although nothing started', '>= 17', '>= 16'),
          ('look: three words of the result', 'i < 4', 'i < 3'), ('look: four times the first word of the result', ' + 4 * i', '')),
    *ways(H, '\t(void)mgp_flags(v + MGP_FLAGS);\n\tif (v[MGP_PHASE] >= 17) {\n\t\tv[MGP_FIRST] = mocha_window_get(19);\n'
             '\t\tv[MGP_FIRST + 1] = mocha_window_get(18);\n\t\tmgp_read(v + MGP_FIRST + 2, 60, 68);\n',
          ('look: flags not read', '\t(void)mgp_flags(v + MGP_FLAGS);\n', ''), ('look: nothing more when the result is late', '>= 17', '>= 18'),
          ('look: more although nothing started', '>= 17', '>= 16'), ('look: GP_PUT twice', 'mocha_window_get(19)', 'mocha_window_get(18)'),
          ('look: GP_GET twice', 'mocha_window_get(18)', 'mocha_window_get(19)'), ('look: the last word left out', '60, 68', '60, 67')),
    *ways(H, 'if (v[MGP_FLAGS + 4] >> 31 && !mgp_error(v[MGP_FLAGS + 4])) {', ('E3 without the interrupt', 'v[MGP_FLAGS + 4] >> 31 && ', ''),
          ('E3 although fifo_intr_0 does not answer', ' && !mgp_error(v[MGP_FLAGS + 4])', '')),
    *ways(H, '\t(void)mgp_flags(v + MGP_FLAGS + 5);\n\tif (none) {\n', ('look: flags not read again', '\t(void)mgp_flags(v + MGP_FLAGS + 5);\n', ''),
          ('look: more words although the result came', 'if (none)', 'if (v[MGP_PHASE] >= 17)'),
          ('look: no more words without a result', 'if (none)', 'if (v[MGP_PHASE] > 90)')),
    ('look: flags read once and shown twice', H, '\tudelay(10000);\n\t(void)mgp_flags(v + MGP_FLAGS + 5);\n',
     '\tudelay(10000);\n\tfor (i = 0; i < 5; ++i)\n\t\tv[MGP_FLAGS + 5 + i] = v[MGP_FLAGS + i];\n'),
    ('look: L1 before the last reading of the flags', H, '\tudelay(10000);\n\t(void)mgp_flags(v + MGP_FLAGS + 5);\n',
     '\tudelay(10000);\n\tmocha_gpu_poke(41);\n\t(void)mgp_flags(v + MGP_FLAGS + 5);\n'),
    *ways(H, '\t\t(void)mgp_flush(v + MGP_MORE);\n\t\tv[MGP_MORE + 2] = mocha_ram_look(MGP_RESULT_AT);\n\t\tv[MGP_MORE + 3] = mocha_window_get(13);\n',
          ('no result: no flush', '\t\t(void)mgp_flush(v + MGP_MORE);\n', ''), ('no result: not looked at again', 'mocha_ram_look(MGP_RESULT_AT)', '0'),
          ('no result: looked at only by the CPU', 'mocha_window_get(13)', 'mocha_ram_look(MGP_RESULT_AT)')),
    ('no result: the last word left out', H, 'mgp_read(v + MGP_MORE + 4, 68, 83);', 'mgp_read(v + MGP_MORE + 4, 68, 82);'),
    *ways(H, 'if (none || ((v[MGP_FLAGS + 4] | v[MGP_FLAGS + 9]) & (1u << 28))) {', ('fault record not read without a result', 'none || ', ''),
          ('fault record not read after an MMU fault', ' || ((v[MGP_FLAGS + 4] | v[MGP_FLAGS + 9]) & (1u << 28))', ''),
          ('fault record read without a fault', '(1u << 28)', '~0u'), ('MMU fault that comes late has no record', 'v[MGP_FLAGS + 4] | v[MGP_FLAGS + 9]',
                                                                       'v[MGP_FLAGS + 4]'),
          ('MMU fault that goes away has no record', 'v[MGP_FLAGS + 4] | v[MGP_FLAGS + 9]', 'v[MGP_FLAGS + 9]')),
    *ways(H, '''		for (i = 0; i < 5; ++i)
			if (!mgp_error(v[MGP_FAULT]) && (v[MGP_FAULT] >> mgp_fault_unit[i] & 1)) {
				mgp_read(v + MGP_FAULT + 1, 84 + 4 * i, 88 + 4 * i);
				break;
''', ('fault record: the last unit left out', 'i < 5', 'i < 4'), ('fault record: an error word taken for units', '!mgp_error(v[MGP_FAULT]) && ', ''),
          ('fault record: of the first unit in any case', ' && (v[MGP_FAULT] >> mgp_fault_unit[i] & 1)', ''),
          ('fault record: always of the first unit', '84 + 4 * i, 88 + 4 * i', '84, 88'), ('fault record: of the last unit instead of the first',
                                                                                           '\t\t\t\tbreak;\n', '\t\t\t\tcontinue;\n')),
    *((f'fault record: another unit for words {84 + 4 * n}', H, '{ 0x07, 0x1b, 0x06, 0x00, 0x04 }', new) for n, new in enumerate((
        '{ 0x08, 0x1b, 0x06, 0x00, 0x04 }', '{ 0x07, 0x1a, 0x06, 0x00, 0x04 }', '{ 0x07, 0x1b, 0x05, 0x00, 0x04 }',
        '{ 0x07, 0x1b, 0x06, 0x01, 0x04 }', '{ 0x07, 0x1b, 0x06, 0x00, 0x03 }'))),
    # ---- the way back
    *limit('wait for engine 0', IDLE.split('\n')[0], '0, '), *limit('wait for engine 1', IDLE.split('\n')[1], '0, '),
    *ways(H, IDLE, ('engine 0 not waited for', IDLE.split('\n')[0] + '\n', ''), ('engine 1 not waited for', IDLE.split('\n')[1] + '\n', ''),
          ('engine 0 waited for twice', 'v + MGP_IDLE + 2, 66', 'v + MGP_IDLE + 2, 65')),
    *((f'gives up when engine {n} stays busy, as the stock code does', H, line, line.replace('(void)mgp_poll', 'if (!mgp_poll').replace(');', '))\n\t\treturn;'))
      for n, line in enumerate(IDLE.split('\n')[:2])),
    *limit('wait for the preemption', '\t(void)mgp_poll(v + MGP_K + 1, 59, 1u << 20, 0, MGP_LOADS);\n', '0, '),
    ('preemption not waited for', H, '\t(void)mgp_poll(v + MGP_K + 1, 59, 1u << 20, 0, MGP_LOADS);\n', ''),
    ('gives up when the preemption does not end', H, '\t(void)mgp_poll(v + MGP_K + 1, 59, 1u << 20, 0, MGP_LOADS);\n',
     '\tif (!mgp_poll(v + MGP_K + 1, 59, 1u << 20, 0, MGP_LOADS))\n\t\treturn;\n'),
    *limit('wait for the empty runlist', '\ti = mgp_poll(v + MGP_K + 3, 57, 1u << 20, 0, MGP_LOADS);\n', '0, '),
    ('empty runlist not waited for', H, '\ti = mgp_poll(v + MGP_K + 3, 57, 1u << 20, 0, MGP_LOADS);\n', '\ti = 1;\n'),
    *ways(H, '\t(void)mgp_event(v + MGP_K + 6, i);\n', ('E1 and E2 left out after the empty runlist', '\t(void)mgp_event(v + MGP_K + 6, i);\n', ''),
          ('bit 30 waited for although the empty runlist was not taken', ', i)', ', 1)')),
    *limit('wait for the graphics unit', QUIET, 'i < ', ';'),
    *ways(H, QUIET, *((f'graphics unit off: word {n} may read as an error', 'if (mgp_error(now[k]))', f'if (k != {n} && mgp_error(now[k]))') for n in range(4)),
          ('graphics unit off: error words do not end the wait', 'if (k < 4 || (', 'if (('),
          ('graphics unit off: does not matter whether it is on', '(now[1] & (1u << 12)) && ', ''),
          ('graphics unit off: a context switch ignored', '!(now[2] & 0x8000) && ', ''), ('graphics unit off: judged by the whole engine status',
                                                                                          '!(now[2] & 0x8000)', '!now[2]'),
          ('graphics unit off: busy ignored', ' && !(now[3] & 1)', ''), ('graphics unit off: judged by the whole gr_engine_status', '!(now[3] & 1)', '!now[3]'),
          ('graphics unit off: no pauses', '\t\tudelay(20);\n', ''), ('graphics unit off: rounds not recorded', 'v[MGP_QUIET] = i;', 'v[MGP_QUIET] = 0;'),
          ('graphics unit off: engine status not recorded', 'v[MGP_QUIET + 1] = now[2];', 'v[MGP_QUIET + 1] = 0xdead0000;'),
          ('graphics unit off: gr_engine_status not recorded', 'v[MGP_QUIET + 2] = now[3];', 'v[MGP_QUIET + 2] = 0xdead0000;'),
          ('Q1-Q9 although the graphics unit stays busy', 'i == MGP_LOADS || ', ''), ('Q1-Q9 although a register does not answer', ' || k < 4)\n', ')\n')),
    *ways(H, '\tfor (; v[MGP_Q] < 9; ++v[MGP_Q])\n\t\tmocha_gpu_poke(58 + v[MGP_Q]);\n', ('Q9 left out', '< 9', '< 8'),
          ('one operation too many after Q9', '< 9', '< 10'), ('Q1 left out', '58 + v[MGP_Q]', '59 + v[MGP_Q]')),
    ('Q1-Q9 left out are not told', H, '\tv[MGP_Q] = 0;\n', ''),
    *ways(H, '\tif (v[MGP_PHASE] >= 14)\t\t\t/* C1 was written */\n\t\tmgp_unbind(v);\n\tif (v[MGP_PHASE] >= 13)\t\t\t/* P1 was written */\n\t\tmgp_quiet(v);\n',
          ('channel not taken back when its gate refused', '>= 14)', '>= 15)'), ('channel taken back although there is none', '>= 14)', '>= 13)'),
          ('graphics unit left as it is when its gate refused', '>= 13)', '>= 14)'), ('graphics unit switched off although it never was on', '>= 13)', '>= 12)'),
          ('graphics unit before the channel', '\tif (v[MGP_PHASE] >= 14)\t', '\tif (v[MGP_PHASE] >= 13)\n\t\tmgp_quiet(v);\n\tif (v[MGP_PHASE] >= 14)\t'),
          ('channel never taken back', '>= 14)', '>= 90)'), ('graphics unit never switched off', '>= 13)', '>= 90)')),
    ('the looks left out', H, '\n\tmgp_look(v);\n', '\n\tif (v[MGP_PHASE] > 90)\n\t\tmgp_look(v);\n'),
    # ---- the block
    ('block not compared before the power comes on', H, '\tv[MGP_RAM] = mgp_ram(v + MGP_RAM + 1);\n', '\tv[MGP_RAM] = 0;\n'),
    ('block not compared at the end', H, '\tmgp_say("\\nram: check");\n\t(void)mgp_ram(v + MGP_RAM + 1);\n', '\tmgp_say("\\nram: check");\n'),
    *ways(H, 'for (at = mocha_ram_differs(0); at < MGP_BLOCK_SIZE;', ('comparison starts at the second word', 'mocha_ram_differs(0)', 'mocha_ram_differs(4)')),
    *ways(H, '''		if (at >> 4 == MGP_RESULT_AT >> 4)
			place = 0;
		else if (at >> 9 == 0x30a00 >> 9)
			place = 1;
		else if (at >> 9 == 0x80000 >> 9)
			place = 2;
		else
			place = 3;
		if (place == 3 && !dst[3]) {
			dst[4] = at;
			dst[5] = mocha_ram_look(at);
		}
		++dst[place];
	}
	return dst[0] + dst[1] + dst[2] + dst[3];
''', ('result: 32 bytes allowed to change', 'at >> 4 == MGP_RESULT_AT >> 4', 'at >> 5 == MGP_RESULT_AT >> 5'),
          ('result: 8 bytes allowed to change', 'at >> 4 == MGP_RESULT_AT >> 4', 'at >> 3 == MGP_RESULT_AT >> 3'),
          ('USERD: two channels allowed to change', 'at >> 9 == 0x30a00 >> 9', 'at >> 10 == 0x30a00 >> 10'),
          ('USERD: half of the channel allowed to change', 'at >> 9 == 0x30a00 >> 9', 'at >> 8 == 0x30a00 >> 8'),
          ('instance block: 1 KB allowed to change', 'at >> 9 == 0x80000 >> 9', 'at >> 10 == 0x80000 >> 10'),
          ('instance block: 256 bytes allowed to change', 'at >> 9 == 0x80000 >> 9', 'at >> 8 == 0x80000 >> 8'),
          ('changes of the USERD counted as results', 'place = 1;', 'place = 0;'), ('changes elsewhere counted with the instance block', 'place = 3;', 'place = 2;'),
          ('the last change elsewhere recorded instead of the first', ' && !dst[3]', ''), ('the first change recorded wherever it is', 'place == 3 && ', ''),
          ('place of the first change elsewhere not recorded', '\t\t\tdst[4] = at;\n', ''),
          ('what the first change elsewhere holds not recorded', 'mocha_ram_look(at)', '0'), ('changes not counted', '++dst[place];', 'dst[place] = 1;'),
          *((f'block that does not hold let through: {what}', piece, new) for what, piece, new in (
              ('at the result', 'dst[0] + ', ''), ('in the USERD of the channel', 'dst[1] + ', ''), ('in its instance block', 'dst[2] + ', ''),
              ('elsewhere', ' + dst[3];', ';')))),
    ('place of a change elsewhere is 0 if there is none', H, '\tdst[4] = MGP_BLOCK_SIZE;\n', '\tdst[4] = 0;\n'),
    *ways(H, 'mgp_last_at[5] = { 0x30a8c, 0x30a88, 0x80000, 0x80014, MGP_RESULT_AT };', ('end: GP_GET twice', '0x30a8c', '0x30a88'),
          ('end: GP_PUT twice', '0x30a88', '0x30a8c'), ('end: another word instead of GP_PUT in the instance block', '0x80000', '0x80004'),
          ('end: another word instead of GP_GET in the instance block', '0x80014', '0x80010'), ('end: another word instead of the result', '_AT }', '_AT + 4 }')),
    ('end: the last word not looked at', H, '\tfor (i = 0; i < 5; ++i)\n\t\tv[MGP_LAST + i]', '\tfor (i = 0; i < 4; ++i)\n\t\tv[MGP_LAST + i]'),
    # ---- what is printed
    *ways(H, '\t\tsum = (sum << 1 | sum >> 31) ^ v[i];\n\t\tif (!--left || i == to - 1)\n\t\t\tputs("\\n");\n',
          ('checksum does not depend on the order', '(sum << 1 | sum >> 31) ^ v[i]', 'sum ^ v[i]'), ('last line not ended', ' || i == to - 1', '')),
    ('eleven values on a line', H, 'left = 10;', 'left = 11;'),
    ('checksum leaves out the first values', H, '\tfor (i = 0; i < MGP_A; ++i)\n\t\tsum', '\tfor (i = 1; i < MGP_A; ++i)\n\t\tsum'),
    *ways(H, '''	if (v[MGP_PHASE] >= 8)
		sum = mgp_print("b", v, MGP_B, MGP_CC, sum);
	else if (v[MGP_PHASE])
		sum = mgp_print("a", v, MGP_A, MGP_B, sum);
	sum = mgp_print("c", v, MGP_CC, MGP_VALUES, sum);
''', ('b lines missing when the first gate behind the FIFO refused', '>= 8)', '>= 9)'), ('b lines instead of a lines when the FIFO stopped', '>= 8)', '>= 7)'),
          ('a lines although nothing ran', 'else if (v[MGP_PHASE])', 'else'), ('last b value not shown', 'MGP_B, MGP_CC, sum', 'MGP_B, MGP_CC - 1, sum'),
          ('last a value not shown', 'MGP_A, MGP_B, sum', 'MGP_A, MGP_B - 1, sum'), ('last c value not shown', 'MGP_VALUES, sum', 'MGP_VALUES - 1, sum'),
          ('checksum of the b lines lost', 'sum = mgp_print("b"', '(void)mgp_print("b"')),
    ('number of stores does not start at 0', H, '\tv[MGP_STORES] = 0;\n', ''), ('number of steps does not start at 0', H, '\tv[MGP_STEPS] = 0;\n', ''),
    # ---- gpu-command.c, besides generated() and what is the same as before
    ('P2 also switches on what the stock code leaves off', C, '\t\tMGP_REG(0x57000200) = 0xf831112c;', '\t\tMGP_REG(0x57000200) = 0xffffffff;'),
    *((f'P2 without {unit}', C, '\t\tMGP_REG(0x57000200) = 0xf831112c;', f'\t\tMGP_REG(0x57000200) = {0xf831112c & ~bit:#x};') for unit, bit in (
        ('graphics', 1 << 12), ('blg', 1 << 27), ('perfmon', 1 << 28))),
    *((f'{label} overwrites the bits it must keep', C, f'= MGP_REG(0x5780002c) {rest};', f'= {value};') for label, rest, value in (
        ('C1', '& 0xfff0ffff', '0'), ('C3', '| 0x00000400', '0x00000400'), ('K1', '| 0x00000800', '0x00000800'))),
    ('C1 leaves bit 19', C, '& 0xfff0ffff;', '& 0xfff8ffff;'), ('C2 not bound', C, '= 0x800f4080;', '= 0x000f4080;'),
    ('C2 to a block in system memory', C, '= 0x800f4080;', '= 0xb00f4080;'), ('C2 to the instance block of the window', C, '= 0x800f4080;', '= 0x800f4010;'),
    ('R1 to a list in system memory', C, '= 0x000f4090;', '= 0x300f4090;'), ('R2 with two entries', C, 'MGP_REG(0x57002274) = 0x00000001;', 'MGP_REG(0x57002274) = 2;'),
    ('R2 to runlist 1', C, 'MGP_REG(0x57002274) = 0x00000001;', 'MGP_REG(0x57002274) = 0x00100001;'),
    ('E2 clears everything', C, 'MGP_REG(0x57002100) = 0x40000000;', 'MGP_REG(0x57002100) = 0xffffffff;'),
    ('E3 clears everything', C, 'MGP_REG(0x57002100) = 0x80000000;', 'MGP_REG(0x57002100) = 0xffffffff;'),
    ('K2 for the group instead of the channel', C, '= 0x00000005;\n\t\tbreak;\n\tcase 56:', '= 0x01000005;\n\t\tbreak;\n\tcase 56:'),
    ('G3 for the next channel', C, 'MGP_REG(0x58001a8c) = 0x00000001;', 'MGP_REG(0x58001c8c) = 0x00000001;'),
    ('G3 with two entries', C, 'MGP_REG(0x58001a8c) = 0x00000001;', 'MGP_REG(0x58001a8c) = 2;'),
    ('the CPU puts another word back', C, 'MGP_REG(0xf4030000) = 0;', 'MGP_REG(0xf4030000) = 4;'),
    ('USERD in the 40-bit address of the stock tablet', C, '\tcase 0x80010: return 0x0000face;', '\tcase 0x8000c: return 4;\n\tcase 0x80010: return 0x0000face;'),
    *ways(C, WANT_ENTRY, ('page table: entry 1 missing', 'at >= 0x40008', 'at >= 0x40010'), ('page table: entry 0 there', 'at >= 0x40008', 'at >= 0x40000'),
          ('page table: entry 19 only half', 'at < 0x400a0', 'at < 0x4009c'), ('page table: high half of entry 20', 'at < 0x400a0', 'at < 0x400a8'),
          ('page table: entries not volatile', '? 0x00000001', '? 0x00000000'), ('page table: entries not valid', '0x00f40301', '0x00f40300'),
          ('page table: every second page', '* 2', '* 4'), ('page table: one page for all', ' + (at - 0x40008) * 2', '')),
    *ways(C, WANT_HEADER, ('command: first header missing', 'at >= 0xb0000', 'at >= 0xb0008'), ('command: last header missing', 'at < 0xb0028', 'at < 0xb0020'),
          ('command: one header too many', 'at < 0xb0028', 'at < 0xb0030'), ('command: headers instead of zeros', ' && !(at & 4)', ''),
          ('command: every second method', '/ 8', '/ 4'), ('command: one method further on', '0x20010004', '0x20010005')),
    *ways(C, WANT_ZERO, ('USERD not cleared', 'piece >= 3', 'piece >= 4'), ('last quarter of the page table not cleared', 'piece < 8', 'piece < 7'),
          ('a piece more cleared before the USERD', 'piece >= 3', 'piece >= 2'), ('instance block of the window not cleared', 'piece == 1 || ', ''),
          ('page directory not cleared', 'piece == 2 || ', ''), ('instance block of the channel not cleared', 'piece == 8 || ', ''),
          ('command page not cleared', ' || piece == 11', ''), ('result page cleared', 'piece == 11', 'piece >= 11'),
          ('tables: two pages cleared', '0xf000', '0xe000'), ('tables: half a page cleared', '0xf000', '0xf800'),
          ('runlist not cleared', 'piece == 9 || ', ''), ('ring not cleared', ' || piece == 10', ''), ('runlist and ring: 2 KB cleared', '0xfc00', '0xf800'),
          ('runlist and ring: 512 bytes cleared', '0xfc00', '0xfe00')),
]
PHASES = range(1, 19)
MUTATIONS += [(f'phase {n} not recorded', H, f'v[MGP_PHASE] = {n};', ';') for n in PHASES]


def mutations(texts):
    """All of them: what still fits of the list in ../gpu-memory-path/build.py, which is read, not run; the list above; generated()."""
    tree = ast.parse((MEMORY / 'build.py').read_text())
    listed = next(n.value for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '') == 'MUTATIONS')
    before_ = eval(compile(ast.Expression(listed), 'MUTATIONS', 'eval'), dict(C=C, H=H))                  # noqa: S307, a pinned file
    kept = [m for m in before_ if texts[m[1]].count(m[2]) == 1]
    require(len(kept) == KEPT, f'{len(kept)} mutations of ../gpu-memory-path fit')
    return kept + MUTATIONS + generated(texts)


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
    ('store to another word of a known SoC page', C, CASE_66, CASE_67 % 'MGP_REG(0x60006008) = 1;'),
    ('store that clears the memory controller record', C, CASE_66, CASE_67 % 'MGP_REG(0x70019000) = 0x40;'),
    ('store through another page of the window', C, CASE_66, CASE_67 % 'MGP_REG(0x58002000) = 1;'),
    ('store through another word of the window page', C, CASE_66, CASE_67 % 'MGP_REG(0x58001a88) = 1;'),
    ('store to another word of the block', C, CASE_66, CASE_67 % 'MGP_REG(0xf40a0008) = 1;'),
    ('store to RAM outside the block', C, CASE_66, CASE_67 % 'MGP_REG(0xf4100000) = 1;'),
    ('look without its limit', C, '\tif (at >= MGP_RAM_SIZE)\n\t\treturn 0xdead0000u;\n', ''),
    ('one load behind the table', C, 'if (n < 108)', 'if (n < 109)'),
    ('one load behind the table of the window', C, 'if (n < 20)', 'if (n < 21)'),
    ('byte store', C, CASE_66, CASE_67 % '*(volatile unsigned char *)0x57000200 = 1;'),
    ('barrier in another routine', C, CASE_66, CASE_67 % '__asm__ volatile("dsb sy");'),
    ('no barrier after the fill', C, '\t\tMGP_REG(MGP_RAM + at) = mgp_want(at);\n\tMGP_DSB();\n',
     '\t\tMGP_REG(MGP_RAM + at) = mgp_want(at);\n'),
    ('no barrier before a look', C, '\tMGP_DSB();\n\treturn MGP_REG(MGP_RAM', '\treturn MGP_REG(MGP_RAM'),
    ('no barrier after 33', C, '= 0x33;\n\t\tMGP_DSB();\n', '= 0x33;\n'),
    ('no barrier after the word put back', C, 'MGP_REG(0xf4030000) = 0;\n\t\tMGP_DSB();\n', 'MGP_REG(0xf4030000) = 0;\n'),
    ('weaker barrier', C, '"dsb sy" : : : "memory"', '"dsb ishst" : : : "memory"'),
    ('call out of gpu-command.c', C, CASE_66, CASE_67 % '{ extern void udelay(unsigned long); udelay(1); }'),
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
    of what the compiler made different and few others execute, and by how short they are. If a line about the number of loads has
    changed, those come first that go through the most rounds there or load a register of that line most often, long ones before short
    ones. If no instruction is different, an entry of a table is: then those that load what it was. Only the time depends on this order,
    and which scenario the receipt names."""
    _, name, old, new = entry
    lines = set(old.split('\n')) ^ set(new.split('\n'))
    traces, limit = ORDER['traces'], any('loads' in line.lower() for line in lines)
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
    return sorted(traces, key=lambda n: (n == 0, weight[n], -n), reverse=True)


def replay_changed(image, nm, seen, texts, entry, order):
    """The replay of a changed source: the first scenario as it is, the others without the two loops over the block unless the change is
    in the part of gpu-command.c that is about the block. A mutation counts as rejected only if one of these scenarios rejects it."""
    _, name, old, _ = entry
    replay.replay_all(image, nm, seen, order[:1])
    replay.replay_all(image, nm, seen, order[1:], loops=name == C and texts[C].index(old) > texts[C].index(' mgp_want('))


def relink_one(work, inputs, wrappers, texts, tag, kind, entry, layers, order):
    """Relink one changed source and run the layers on it, up to the first that refuses it. Runs in a worker process; every file it makes
    carries the tag.
    order: the numbers of the scenarios for the replay; None: all, by nearest_first()."""
    label, name, old, new = entry
    verdict, seen = {kind: label, 'file': name}, set() if 'coverage' in layers else None
    image = work / (tag + '.bin')
    checks = dict(replay=lambda: replay_changed(image, nm, seen, texts, entry, order),       # with seen: what executes, for coverage
                  linked_checks=lambda: linked_checks(work, sym, tag), sweep=lambda: replay.sweep(image, nm, seen),
                  other_scenarios=lambda: replay.replay_all(image, nm, seen, sorted(set(range(len(replay.SCENARIOS))) - set(order)), loops=False),
                  coverage=lambda: coverage(work, sym, tag, seen))
    try:
        try:
            _, _, sym, nm = link(work, inputs, wrappers, dict(texts, **{name: texts[name].replace(old, new)}), tag, quick_link, 'stage-quick')
        except ValueError as exc:
            return dict(verdict, objects=str(exc)[:300])
        except subprocess.CalledProcessError as exc:         # the compiler has said why on stderr
            return dict(verdict, broken=f'{Path(str(exc.cmd[0])).name} ended with {exc.returncode}')
        order = order or nearest_first(entry, work / ('stage-' + tag) / OBJECTS[name])
        for layer in layers:
            try:
                checks[layer]()
                verdict[layer] = None
            except ValueError as exc:
                verdict[layer] = str(exc)[:300]
                break
    finally:
        for leftover in work.glob(tag + '.*'):
            leftover.unlink()
        shutil.rmtree(work / ('stage-' + tag), ignore_errors=True)
    return verdict


def relinks(work, inputs, wrappers, texts, jobs, sym, traces):
    """(mutations, controls). The replay alone must reject a mutation. A control passes the replay of a few scenarios that execute every
    instruction of the unchanged probe, and another layer must refuse it. Before the coverage may refuse one, all other scenarios
    have run on it and passed. sym, traces: of the unchanged probe."""
    changes = mutations(texts)
    for label, name, old, new in changes + CONTROLS:
        require(texts[name].count(old) == 1 and new != old, f'{texts[name].count(old)} anchors: {label}')
    require(len({m[0] for m in changes + CONTROLS}) == len(changes + CONTROLS), 'two entries share a name')
    todo = [(f'mut{i}', 'mutation', m, ('replay',)) for i, m in enumerate(changes)] + \
           [(f'ctl{i}', 'control', c, ('replay', *REFUSE[1:3], 'other_scenarios', REFUSE[3])) for i, c in enumerate(CONTROLS)]
    ORDER.update(sym=sym, traces=traces, listings={name: listing(work / 'stage-quick' / obj) for name, obj in OBJECTS.items()})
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
    'Everything up to the self-test of the window ran on the board on 2026-12-23 (../gpu-memory-path), the power-on and restore parts six '
    'times; the start state was restored each time. That does not show that it always is.',
    'The graphics unit, the channel, the runlist and the command are new on this board: none of their registers has been loaded there '
    'except the state of the command unit. The register stores and the words in memory are what the stock code gives when it is run from '
    'the words read on this tablet, without an SMMU (stock_sequence.py), apart from the high half of the USERD address and the command '
    'itself, see README.md. The replay shows that only these can be stored, only after the gates and in the stock order. What the hardware '
    'does with them was not verified.',
    'The model executes the ring and the command by my reading of the class headers, the GV100 manual and nouveau v4.9. Its command unit, L2, '
    'caches, faults and times are simplified; the words of the graphics unit and of the channel are invented. Every row of the criteria table '
    'has scenarios, except the two that only the board can show: that the tablet restarts by itself or the screen breaks up, and that an '
    'access never returns.',
    'That the command runs without firmware, and that the GPU takes the instance block, the runlist and the USERD by physical address, is what '
    'the run is to show. The replay cannot show it.',
    'After "start" the GPU works on its own. The page tables limit only what goes through GPU addresses; the three physical addresses are '
    'constants that are compared before power-on, and two of them are read back from their registers.',
    'What stands in the window test besides the five accesses of the stock self-test is this project\'s own: the flush between them and the 17 '
    'words of the ring, the command and the result page.',
    'Unlike the stock code the probe loads most registers after it stores to them, gives up what is new in this step after 250 ms instead of '
    '10 s, ends a wait when the register does not answer, resets no engine, takes the channel back even if an engine stays busy, and does not '
    'enable the interrupts of the GPU towards the CPU.',
    'Unicorn has no caches and no write buffers. That the CPU sees the memory itself rests on the cache setting of the firmware '
    '(cache_setting) and on the dsb instructions (barriers), not on the replay.',
    'The error record of the memory controller is read and never cleared: it keeps the first error until someone clears it.',
    'The GPU rail voltage is the regulator setting (nominal 1.10 V), not a measurement; the clock is that of '
    '../gpu-clock-init, whose voltage.py compares that setting with the stock voltage table.',
    'Waits are counted by the model as requested, not measured. The two time words are the firmware timer.',
    'GK20A state is not undone register by register: the restore clamps, resets and switches the rail off.',
]


def replay_part(image, nm, numbers):
    """What the replay says about these scenarios, and for each how often it comes to which instruction, how often it
    loads which GK20A word, and how long it is."""
    linked, seen, told, traces = replay.Linked(image, nm), set(), {}, {}
    for n in numbers:
        sc = replay.SCENARIOS[n]
        done = replay.Run(linked, sc, seen).go()
        told[n] = replay.check(done, sc)
        traces[n] = done.executed, collections.Counter(e[1] for e in done.b.log if e[0] == 'g'), len(done.b.log)
    return told, traces


def few(new):
    """The first scenario and a few others that execute whatever any scenario does. new: {number: the instructions it executes}."""
    chosen, left = [0], set().union(*new.values()) - new[0]
    while left:
        chosen.append(max(new, key=lambda n: (len(new[n] & left), -n)))
        left -= new[chosen[-1]]
    return chosen


def replays(work, sym, nm, jobs):
    """(scenarios in their order, their traces, sweep calls, instructions covered, other checks) of firmware.bin, side by side. The parts
    are the same for any number of jobs."""
    image, told, traces, seen = work / 'firmware.bin', {}, {}, set()
    parts, rounds = [range(k, len(replay.SCENARIOS), 40) for k in range(40)], range(ROUNDS + len(ENDLESS))
    exes = []
    for script, folder in ((stock_sequence, work / 'stock'), (step6, work / 'stock-6')):
        folder.mkdir()
        exes.append(script.compile_all(folder, script.load_sources())['physical'])
    with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context('fork')) as pool, \
            concurrent.futures.ThreadPoolExecutor(1) as beside:
        runs = [pool.submit(replay_part, image, nm, part) for part in parts]
        stock = [pool.submit(against_stock, *exes, image, nm, rounds[k::2 * jobs]) for k in range(2 * jobs)]
        own = beside.submit(replay.selftest, pool)
        calls = replay.sweep(image, nm, seen)
        for done in runs:
            for out, part in zip((told, traces), done.result()):
                out.update(part)
        seen = seen.union(*(t[0] for t in traces.values()))
        stores, tables, words, limits = zip(*(done.result() for done in stock))
        compared = dict(rounds=ROUNDS, stores=sum(stores), stores_that_depend_on_a_register=len(set().union(*words)),
                        table_words_compared=sum(tables), loads_before_giving_up={k: v for part in limits for k, v in sorted(part.items())})
        checks = dict(own.result(), against_stock=compared, cache_setting=cache_setting(image, nm))
    require(told.keys() == traces.keys() == set(range(len(replay.SCENARIOS))), 'a scenario did not run')
    require(compared['loads_before_giving_up'].keys() == {wait for wait, *_ in ENDLESS}, 'a wait was not compared')
    compared['loads_before_giving_up'] = {wait: compared['loads_before_giving_up'][wait] for wait, *_ in ENDLESS}
    return [told[n] for n in sorted(told)], traces, calls, coverage(work, sym, 'firmware', seen), checks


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
    cases, traces, calls, executed, checks = replays(work, sym, nm, jobs)
    names = ('_start', 'diagnostic_media', '__wrap_main_loop', replay.PROBE, *SOC, *replay.STUBS, 'do_bootefi_exec')
    references = [p for folder in (HERE, MEMORY) for p in sorted((folder / 'reference').rglob('*')) if p.is_file()]
    result = dict(
        format='mocha-gpu-first-command-1',
        scope='Offline link and replay of a GK20A probe that writes power state, the priv ring reset, the first clock setting, the '
              'stock FIFO reset and enable, the stock setup of the way to the memory, the graphics unit without firmware, one channel '
              'with one command, and one block of RAM; no image, no device.',
        physical_boot=False, image_packed=False, physical_values=None,
        sources={str(p.relative_to(ROOT)): sha(p) for p in dict.fromkeys(
                 (Path(__file__).resolve(), SOC_SIDE, OBSERVER, HERE / 'replay.py', HERE / 'stock_sequence.py', stock_sequence.DATA,
                  mp.LAUNCH, *SCRIPTS, replay.FIFO_STEP / 'stock-sequence.json', replay.MEMORY_STEP / 'stock-sequence.json', replay.FIELD_FIFO,
                  stock_sequence.IDLE_FIELD, stock_sequence.MEMORY_FIELD, stock_sequence.KCONFIG, stock_sequence.OLD_NOUVEAU,
                  TRIAD / 'gpu-power-on/reference/palmas-regulator.c', TRIAD / 'gpu-clock-init/voltage.py',
                  TRIAD / 'gpu-idle-state/reference/clk_gk20a.c', step6.TREE, step6.UBOOT_CONFIG,
                  *before.SOURCES, *step6.SOURCES, *stock_sequence.SOURCES, *stock_sequence.MANUAL, *references))},
        stock=stock,
        link=dict(control_inputs=len(inputs), inputs=len(staged), replaced=['diagnostic.o'], added=['gpu-command.o'],
                  control_raw_sha256=mp.RAW_HASH, raw_sha256=sha(work / 'firmware.bin'),
                  map_sha256=hashlib.sha256(nm.encode()).hexdigest(), **objects),
        symbols={k: hex(sym[k]) for k in names},
        linked_calls=chain, probe_callees=callees, soc_opcodes=soc_ops, soc_literals=literals,
        replay=cases, **checks, sweep_calls=calls, instructions_all_executed=executed,
        executed_by_scenarios=dict(all_of_them=len(cases), a_few_that_execute_as_much=len(few({n: t[0].keys() for n, t in traces.items()}))))
    quick = quick_inputs(work, inputs, wrappers, texts, nm)
    for big in (*work.glob('control.*'), *work.glob('firmware.*'), work / 'media.o'):        # the relinks do not need them
        big.unlink()
    result['mutations'], result['controls'] = relinks(work, quick, wrappers, texts, jobs, sym, traces) if mutate else ([], [])
    return dict(result, limits=LIMITS)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--no-mutations', action='store_true')
    ap.add_argument('--jobs', type=int, default=8, help='relinks at the same time')
    ap.add_argument('--scratch', default='/var/tmp', help='where the temporary files go; /dev/shm is much faster if 3 GB of memory are free')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-command-', dir=args.scratch) as tmp, \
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
