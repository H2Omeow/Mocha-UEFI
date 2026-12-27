#!/usr/bin/python3 -B
"""Offline link of the GK20A memory probe (../gpu-fifo-enable plus the way from the GPU to one block of RAM). Never packs a boot
image or media.

Starts from the identity control link that ../cpu-mp-field reproduces byte for
byte and makes the two changes ../gpu-board-facts made: the launcher is
recompiled so that observe.h runs right before do_bootefi_exec, and one object,
gpu-memory.o, is added right after it. Then:
  - stock checks: stock_sequence.py runs the stock code again and gives exactly
    stock-sequence.json; every GK20A offset of replay.py is that of the stock header,
    and so are the three words of the memory controller's error record;
  - against the stock code: the linked probe and the compiled stock C code, with the same
    random register contents and the same length of all waits, make the same stores of
    this step, put the same words into the tables, use the window the same way, load as
    often in every wait, and the probe never waits shorter;
  - object checks: gpu-memory.o has no imports and exports its twelve routines only;
  - link checks: only the launcher is replaced and gpu-memory.o added; every
    other input is the control's; no AP component or MP query;
  - linked checks: the Windows dispatch reaches the probe once; the probe calls
    only puts, printf, video_sync_all, udelay, timer_get_us,
    i2c_get_chip_for_busnum, dm_i2c_reg_read, dm_i2c_reg_write, flush_dcache_range,
    mmu_set_region_dcache_behaviour and the twelve gpu-memory.c routines, with no
    indirect call; gpu-memory.c calls nothing and uses only the plain instructions in
    ALLOWED; its literals are in LITERALS; a dsb stands between the RAM stores of the CPU
    and every return, and before each single look at the RAM, which Unicorn cannot show;
    the physical block write and erase stubs still return 0;
  - cache setting: the firmware's own mmu_set_region_dcache_behaviour, run in Unicorn on
    a table, changes the entry of the block and no other;
  - replay.py runs the linked probe in Unicorn against its board model;
  - replay.sweep() runs each gpu-memory.c routine alone with every small argument:
    the literals above only bound the page, this shows the exact addresses;
  - coverage: every instruction of the probe executed in a scenario or the sweep;
  - mutations of gpu-memory.c and observe.h, each relinked, must fail the replay;
  - controls: additions that the scenarios never reach, and barriers left out. The scenarios
    that execute every instruction of the probe do not notice them; each must be refused by
    one of the other layers.
    Mutations and controls run in separate processes (--jobs) and are linked with
    a hole in place of the 256 MB RAM disk. quick_inputs() first shows that this
    link gives the same code and symbols. The receipt does not depend on --jobs.
--write creates receipt.json once; --verify compares a fresh run with it.
"""
import argparse
import concurrent.futures
import contextlib
import hashlib
import importlib.util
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

SCRIPTS = {TRIAD / 'cpu-mp-field/build.py': '9d45b0e58b1ba4656a10392e789d6d8fd7e6144ab1734d2c38adacdf1edf13c3',
           TRIAD / 'gpu-fifo-enable/stock_sequence.py': '4ac2aa7c274fcbd19af2195c691972f02d1cd76af0f9a611c8f22e7bf14ec91a'}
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
before = load('mocha_gpu_fifo_stock_sequence', TRIAD / 'gpu-fifo-enable/stock_sequence.py')

RECEIPT = HERE / 'receipt.json'
SOC_SIDE, OBSERVER = HERE / 'gpu-memory.c', HERE / 'observe.h'
C, H = SOC_SIDE.name, OBSERVER.name
SOC_FLAGS = ('-march=armv7-a', '-marm', '-mabi=aapcs', '-mfloat-abi=soft', '-ffixed-r9', '-fno-pie',
             '-fno-pic', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables', '-fno-jump-tables',
             '-fno-move-loop-invariants',      # the loops over the block then need no stack; replay.sweep() gives them none
             '-ffreestanding', '-Werror')
SOC = replay.SOC_FUNCTIONS
OBSERVER_CALLS = (*replay.STUBS, *SOC)
# Wide constants the compiler may materialise: the designed addresses or their page bases, and the designed values.
LITERALS = {0x7000e6d4, 0x60006280, 0x6000628c, 0x60006290, 0x60006294, 0x6000667c, 0x70019970, 0x70019974, 0x60006050,
            0x7000e000, 0x60006000, 0x70019000, 0x57000000, 0x02030000, 0x00030000, 0x01000000, 0xdead0000,
            # the GK20A stores of the steps before: addresses or their page bases, and values
            0x57137250, 0x57137100, 0x57137000, 0x57137004, 0x57137fff,   # the compiler reaches 0x57137xxx as 0x57137fff - n
            0x57000200, 0x5712004c, 0x57120000, 0x57122204, 0x57122000, 0x57134124, 0x57134000,
            0x81100000, 0x81100200, 0xc0010000, 0xc0010020, 0x00015401, 0x00110064,
            0x57009000, 0x57002000, 0x57040000, 0xc0210120, 0x800186a0, 0x7fffffff, 0x80000000, 0xfffffeff, 0xffffffff,
            0xc0000000, 0x3fffffff,
            # this step: the units, the window, the block
            0x57100000, 0x57001000, 0x57070000, 0x5717efff, 0xe031012c, 0xfffffffe, 0x800f4010, 0x00f40200, 0x80000001,
            0x58001000, 0xf4000000, 0xf4030000, 0xf4020004, 0x08000fff, 0x00f40405, 0x00f40301, 0xae53c5a4,
            *replay.WAS, *replay.FLIPPED, replay.BLOCK_SIZE, *replay.TABLE_WORDS}
# Everything gpu-memory.c may be made of, with any condition: no call, no byte or multiple store, no coprocessor. A dsb only in the
# routines and places that barriers() checks.
ALLOWED = re.compile(r'dsb|(add|and|b|bics?|bx|cmn|cmp|eor|ldr|mov|movt|movw|mvn|orr|str|sub)(eq|ne|cs|cc|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)?')
MARKERS = (b'begin schema=gpu-memory/1\n\0', b'\nram: f4000000-f40fffff fill, check\0', b'\nram: does not hold, nothing switched on\0',
           b'\npower: 1 hold\0', b' 4 rail\0', b' 8 BOOT_0\0', b'\nrestoring\0', b'\nram: check\0',
           b'\nring: state differs, GPU not written\0', b'\npll: state differs, PLL not written\0',
           b'\npll: not used, clock left on bypass\0', b'\npll: sel_vco does not read 1, FIFO not written\0',
           b'\nfifo: state differs, FIFO not written\0', b'\nfifo: not as expected, F3-F16 not written\0',
           b'\nfifo: error word, stores stopped\0', b'\nmem: not as expected, window not bound\0',
           b'\nmem: not bound or not flushed, window not used\0', b'\nmem: not invalidated, window not used\0',
           b'\nwindow: not as expected, stopped\0', b'\nflags, and again after 10 ms\0', b'\noff:\0', b' S1-S3\0', b'\npll: off\0',
           b'w %08x %08x %08x %08x %08x %08x %08x %08x\n\0', b'end sum=%08x\n\0',
           b'Mocha R7 | not continuing | hold POWER to switch off\n\0')


def stock_checks():
    """What replay.py takes for the stock code is what the stock code does, and its offsets are those of the stock headers."""
    derived, name, limits, _ = stock_sequence.fresh()
    rows, _ = derived['physical']
    require(stock_sequence.DATA.read_text() == stock_sequence.as_json(derived['physical'], name, limits),
            'stock-sequence.json is not what the stock code does')
    headers = {n: text for source in (before, stock_sequence) for n, text in source.load_sources().items() if n.startswith('hw_')}
    offsets = {n: (int(base, 16), int(stride or 0)) for n, base, stride in re.findall(
        r'static inline u32 (\w+)_r\((?:void|u32 i)\)\s*\{\s*return (0x[0-9a-f]+)U?(?: \+ i\*(\d+))?;', ''.join(headers.values()))}
    for short, off, full, index in replay.REGS:
        base, stride = offsets[full]
        require((index is None) == (stride == 0) and base + (index or 0) * stride == off, f'{short} is not at {off:06x} in the stock header')
    units = before.constants(headers, *('mc_enable_%s_enabled_f' % u for u in ('pfb', 'l2', 'xbar', 'hub')))
    require(sum(units) == replay.MEMORY_PATH, 'memory path bits')
    record = (HERE / 'reference/mc-errors/mcerr.h').read_text()
    at = [int(re.search(r'^#define %s\s+(0x[0-9a-fA-F]+)$' % n, record, re.M)[1], 16) for n in ('MC_INT_STATUS', 'MC_ERR_STATUS', 'MC_ERR_ADR')]
    require([replay.MC_CTRL & ~0xfff | a for a in at] == list(replay.MC_ERROR), 'error record of the memory controller')
    clients = re.search(r'mc_clients\[\] = \{\n(.*?)\n\};', (HERE / 'reference/mc-errors/mcerr-t12.c').read_text(), re.S)[1].split('\n')
    require([n for n, line in enumerate(clients) if '"gpu"' in line] == list(replay.MC_GPU_CLIENTS), 'client numbers of the GPU')
    return dict(stock_accesses=len(rows), stock_stores=len(replay.MEMORY), words_in_the_tables=len(derived['physical'][1]),
                offsets_from_stock_headers=len(replay.REGS))


# Registers whose loads are counted against the stock code: the four that a stock wait looks at.
WAITED = (0x070000, 0x070004, 0x100c80, 0x140828)
ROUNDS = 60
# Waits that never end: name in replay.py, register looked at, the store it follows, parts of the stock harness. In the order of its stuckN.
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
        elif out and what[0] in WAITED:
            out[-1][2].append(what[0])
    return out


def against_stock(exe, image, nm, numbers):
    """The linked probe and the stock C code side by side: in the rounds before ROUNDS a random word in the one register of which the
    stock code keeps bits, and waits of random length; in the rounds after that, one each of ENDLESS. Neither the reference in replay.py
    nor stock-sequence.json has a part in this. (stores compared, table words compared, words M3 stored, loads before giving up)"""
    linked, window = replay.Linked(image, nm), replay.WINDOW
    where = [(stock_sequence.PLACE[n],) * 2 for n in stock_sequence.PIECES]

    def ours(**knobs):
        """(events, printed values, RAM at the end) of the linked probe; a window access is ('r', va) or ('w', va, value)."""
        run = replay.Run(linked, dict(name='against the stock code', **knobs)).go()
        require(not run.faults and not run.b.problems, f'{knobs}: {run.faults or run.b.problems[:3]}')
        rename = {'g': lambda off: ('R', off) if off < window else ('r', off - window), 'd': lambda us: ('D', us),
                  'gw': lambda off, value: ('W', off, value) if off < window else ('w', off - window, value)}
        lines = run.b.shown.split('\n')
        return ([rename[e[0]](*e[1:]) for e in run.b.log if e[0] in rename],
                replay.parse(lines[lines.index(replay.BEGIN):lines.index(replay.TAIL)]), bytes(run.b.ram))

    def stock(word, *parts):
        log, memory = stock_sequence.run(exe, where, *parts, regs={0x100c80: word})
        return [(part, {'U': 'D'}.get(kind, kind), a, *([b] if kind in 'Wrw' else [])) for part, kind, a, b in log if kind in 'WRUDrw'], memory

    def split(events):
        """Our setup, from M1 to the first use of the window, and our shutdown, from L1 to the next store."""
        m1 = [i for i, e in enumerate(events) if e[:2] == ('W', 0x000200)][4]                 # ring off, ring on, F1, F2, M1
        used = [i for i, e in enumerate(events) if e[0] in 'rw']
        rest = events[used[-1] + 1:] if used else events[m1:]
        l1 = next(i for i, e in enumerate(rest) if e[:2] == ('W', 0x17e828))
        end = next(i for i, e in enumerate(rest) if i > l1 and e[0] == 'W')
        return store_steps(events[m1:used[0] if used else len(events)]), store_steps(rest[l1:end])

    stores, tables, seen, limits = 0, 0, set(), {}
    for n in (n for n in numbers if n < ROUNDS):
        pick = random.Random(n)
        # As this model and the stock harness both answer: the queue has room and is empty until the first store.
        word = next(w for w in iter(lambda: pick.getrandbits(32) & 0xff007fff | 0x00208000, None) if not replay.error_word(w))
        busy = (0, 1, 100)[n] if n < 3 else pick.randrange(100)
        events, v, ram = ours(words=dict(fb_mmu_ctrl=word), busy=busy)
        log, memory = stock(word, f'busy{busy}', *stock_sequence.PARTS)
        of = lambda *parts: [e[1:] for e in log if e[0] in parts]
        ours_steps, stock_steps = split(events), (store_steps(of('mm', 'page')), store_steps(of('suspend')))
        for made, wanted in zip(ours_steps, stock_steps):
            require([m[0] for m in made] == [w[0] for w in wanted], f'not the stock stores: {made}, {wanted}')
            require(all(m[1] >= w[1] for m, w in zip(made, wanted)), f'a wait is shorter than in the stock code: {made}, {wanted}')
            first = 3 if len(made) > 3 else 0                            # before M4 the probe looks at the units, the stock code does not
            require([m[2] for m in made[first:]] == [w[2] for w in wanted[first:]], f'other loads while waiting: {made}, {wanted}')
            stores += len(made)
        seen.add(ours_steps[0][2][0][1])
        # The window: the probe reads its four words first. Then the self-test of the stock code; the word found is put back.
        used, self_test = [e for e in events if e[0] in 'rw'][4:9], [e for e in of('test') if e[0] in 'rw']
        found = self_test[0][2]
        swap = lambda w: v['B1'] if w == found else w
        require(used == [e[:2] if e[0] == 'r' else (*e[:2], swap(e[2])) for e in self_test], f'another self-test: {used}, {self_test}')
        require([v[s] for s in ('B1', 'B2', 'B4')] == [swap(e[2]) for e in self_test if e[0] == 'r'], 'the self-test reads other words')
        # The tables, word for word, and nothing left behind in the data page.
        require(not any(piece == 'data' for piece, _ in memory), 'the stock code left the data page changed')
        for piece, size in dict(inst=0x1000, pd=0x1000, pt=0x40000).items():
            first = stock_sequence.PLACE[piece] - stock_sequence.BLOCK
            want = b''.join(memory.get((piece, off), 0).to_bytes(4, 'little') for off in range(0, size, 4))
            require(ram[first:first + size] == want, f'{piece}: not the words of the stock code')
            tables += size // 4
    # A wait that never ends: as many loads as the stock code makes.
    for n in (n - ROUNDS for n in numbers if n >= ROUNDS):
        wait, at, after, *parts = ENDLESS[n]
        events, _, _ = ours(never={(wait, 1)})
        loads = lambda steps: next(s[2].count(at) for s in steps if s[0][0] == after)
        want = loads(store_steps([e[1:] for e in stock(0, f'stuck{n + 1}', *parts)[0]]))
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
                        .replace(call, call.replace('\n\tstatus', '\n\tmocha_gpu_memory_probe();\n\tstatus')))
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
    soc = compiled('gpu-memory.o', (C,), SOC_FLAGS)
    require(not run([pfx + 'nm', '-u', soc]).strip(), 'gpu-memory.o depends on an external routine')
    require(sorted(run([pfx + 'nm', '--defined-only', '-g', soc]).split()[2::3]) == sorted(SOC),
            'gpu-memory.o must export its twelve routines only')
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
    chain = sequence('__wrap_main_loop', (*mp.SOURCE_CHAIN[:-1], 'video_sync_all', 'mocha_gpu_memory_probe'))
    targets = [t for _, _, t in branches('__wrap_main_loop')]
    require(targets.count('mocha_gpu_memory_probe') == 1 and targets.count('do_bootefi_exec') <= 1, 'ambiguous dispatch')
    locals_ = probe_functions(sym)
    callees = []
    for fn in locals_:
        text = dis(fn)
        callees += [t for _, _, t in branches(fn) if t not in locals_]
        require(not re.search(r'\t(blx\w*\s+r|bx\w*\s+(?!lr\b)|\w+\s+pc,)', text), 'indirect branch in ' + fn)
        require(fn != 'mocha_gpu_memory_probe' or not re.search(r'\t(ldm|pop)\w*\s+[^\n]*pc|\tbx', text), 'the probe can return')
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
    require(ops and not odd, f'gpu-memory.c uses {odd}')
    require(barriers(dis) == ops.count('dsb'), 'a dsb outside the routines that need one')
    require('mgp_word_at' in sym, 'the offset table has no symbol')
    wide = {v for v in literals if v > 0xffff} - {sym['mgp_word_at']}                # the table's own address
    require(wide <= LITERALS, f'gpu-memory.c literal outside the designed set: {sorted(map(hex, wide - LITERALS))}')
    return chain, sorted(set(callees)), sorted(set(ops)), sorted('%08x' % v for v in wide) + ['&mgp_word_at']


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


# ---------------------------------------------------------------------------
# Mutations: one wrong thing each. The replay alone must reject every one.

def generated(texts):
    """The same few mistakes for every store from T1 on, for every use of the window, every table word and every line of text."""
    out, whole = [], texts[C]
    body = lambda name: whole[whole.index(name + '('):whole.index('\n}\n', whole.index(name + '('))]

    def store(label, case, at, value):
        """case: the lines from the case on; at, value: address and value in them."""
        fixed = re.fullmatch(r'(?:0x)?[0-9a-f]+', value)
        return [(f'{label}: the next word is written', C, case, case.replace(f'MGP_REG(0x{at}) =', f'MGP_REG(0x{int(at, 16) + 4:08x}) =')),
                (f'{label}: one bit differs', C, case,
                 case.replace(f'= {value};', f'= {int(value, 0) ^ 0x100:#x};' if fixed else f'= ({value}) ^ 0x100;')),
                (f'{label}: not written', C, case, case.replace(f'MGP_REG(0x{at}) = {value};', ';'))]
    for op, label in enumerate([*replay.LABELS, 'M1', 'M2', 'M3', 'M4', 'M5, M6', 'M7', 'M8', 'M9', 'L1'], 13):
        found = re.findall(r'(\tcase %d:\t/\* %s [^\n]*\n\t\tMGP_REG\(0x(57[0-9a-f]{6})\) = ([^\n;]+);\n)' % (op, label), body('void mocha_gpu_poke'))
        require(len(found) == 1, f'{label} is not store {op}')
        out += store(label, *found[0])
    puts_ = re.findall(r'(\tcase (\d):[^\n]*\n\t\tMGP_REG\(0x(58[0-9a-f]{6})\) = (0x[0-9a-f]+);\n)', body('void mocha_window_put'))
    gets = re.findall(r'(\tcase (\d): return MGP_REG\(0x(58[0-9a-f]{6})\);)', body('mgp_u32 mocha_window_get'))
    require([n for _, n, _, _ in puts_] == list('012345678') and [n for _, n, _ in gets] == list('0123'), 'uses of the window')
    for case, n, at, value in puts_:
        out += store(f'window store {n}', case, at, value)
    for case, n, at in gets:
        out.append((f'window load {n}: the next word', C, case, case.replace(at, f'{int(at, 16) + 4:08x}')))
    words = re.findall(r'(\tcase 0x([0-9a-f]{5}): return 0x([0-9a-f]{8});)', whole)
    require(len(words) == 5, 'five words in the tables')
    for case, at, word in words:
        out += [(f'table word {at}: one bit differs', C, case, case.replace(word, f'{int(word, 16) ^ 0x100:08x}')),
                (f'table word {at}: four words further on', C, case, case.replace(at, f'{int(at, 16) + 16:x}'))]
    texts_ = re.findall(r'(\t*mgp_say\("((?:[^"\\]|\\.)*)"\);\n[^\n]*\n[^\n]*\n)', texts[H].replace('\n\n', '\n \n'))
    require(len(texts_) == texts[H].count('mgp_say("'), 'a line of text is not found')
    for n, (lines, text) in enumerate(texts_):
        lines = lines.replace('\n \n', '\n\n')
        out.append((f'text {n} not on the screen before it runs: {text}', H, lines, lines.replace('mgp_say(', 'puts(', 1)))
    return out


MUTATIONS = [
    # ---- power, registers
    ('clamp removed by the hold-client operation', C,
     '\t\tMGP_REG(0x70019970) = MGP_REG(0x70019970) | MGP_MC_GPU;', '\t\tMGP_REG(0x7000e6d4) = 0;'),
    ('reset asserted through the clear register', C,
     '\tcase 2:\t/* RST_DEVICES_SET_X: assert GPU reset */\n\t\tMGP_REG(0x60006290)',
     '\tcase 2:\t/* RST_DEVICES_SET_X: assert GPU reset */\n\t\tMGP_REG(0x60006294)'),
    ('whole X reset bank written', C, '\t\tMGP_REG(0x60006290) = MGP_GPU_BIT;', '\t\tMGP_REG(0x60006290) = 0xffffffff;'),
    ('memory controller word overwritten instead of one bit', C,
     'MGP_REG(0x70019970) = MGP_REG(0x70019970) | MGP_MC_GPU;', 'MGP_REG(0x70019970) = MGP_MC_GPU | 1;'),
    ('pwr clock divider 1 instead of 2', C, '= 0x02030000;', '= 0x01030000;'),
    ('BOOT_0 routine stores to the aperture', C, '\treturn MGP_REG(0x57000000);',
     '\tMGP_REG(0x57000000) = 0;\n\treturn MGP_REG(0x57000000);'),
    ('BOOT_0 routine loads offset 4', C, 'return MGP_REG(0x57000000);', 'return MGP_REG(0x57000004);'),
    ('OSC_CTRL written', C, '\tcase 6: return MGP_REG(0x60006050);',
     '\tcase 6: MGP_REG(0x60006050) = 0x80000011; return MGP_REG(0x60006050);'),
    ('another clock word instead of OSC_CTRL', C, 'MGP_REG(0x60006050)', 'MGP_REG(0x60006054)'),
    # ---- GK20A loads
    ('GK20A word routine stores to the aperture', C, '\t\treturn MGP_REG(0x57000000 + mgp_word_at[n]);',
     '\t\tMGP_REG(0x57000000 + mgp_word_at[n]) = 0;'),
    ('table entry moved by one word', C, '\t0x137250, 0x137100,', '\t0x137254, 0x137100,'),
    ('table entry in another block', C, '\t0x120050,\t\t/* 8 ', '\t0x130050,\t\t/* 8 '),
    ('table: interrupt enables swapped', C, '\t0x000140, 0x000144,', '\t0x000144, 0x000140,'),
    ('table: PBDMA map of PBDMA 1', C, '\t0x002284, 0x002390,', '\t0x002284, 0x002394,'),
    ('table: runlist of engine 1', C, '\t0x002284, 0x002390,', '\t0x00228c, 0x002390,'),
    ('table: fb_mmu_ctrl and _debug_ctrl swapped', C, '\t0x100c80, 0x100cc4,', '\t0x100cc4, 0x100c80,'),
    ('table: another word instead of the big page size', C, '\t0x141104, 0x140820,', '\t0x141100, 0x140820,'),
    ('table: the two flushes swapped', C, '\t0x070000, 0x070004,', '\t0x070004, 0x070000,'),
    ('table: the L2 looked at through its broadcast register', C, '\t0x140828,\t\t/* 46 ', '\t0x17e828,\t\t/* 46 '),
    ('table: MMU fault of the next unit', C, '\t0x002840, 0x002844, 0x002848, 0x00284c,', '\t0x002850, 0x002854, 0x002858, 0x00285c,'),
    ('table: two FIFO registers swapped', C, '\t0x04013c, 0x040108, 0x04010c,', '\t0x040108, 0x04013c, 0x04010c,'),
    ('table: last FIFO register is another', C, '0x04012c, 0x002a08, 0x002a0c,', '0x04012c, 0x002a08, 0x002a08,'),
    # ---- GK20A stores of the steps before
    ('gpc2clk_out store with the slow divider kept', C, 'MGP_REG(0x57137250) = 0x81100000;', 'MGP_REG(0x57137250) = 0x8110003c;'),
    ('gpc2clk_out store clears sdiv14 too', C, 'MGP_REG(0x57137250) = 0x81100000;', 'MGP_REG(0x57137250) = 0x01100000;'),
    ('mc_enable off store clears another unit', C, 'MGP_REG(0x57000200) = 0xc0010000;', 'MGP_REG(0x57000200) = 0xc0000000;'),
    ('mc_enable on store enables another unit', C, '\tcase 2:\t/* mc_enable: priv_ring enabled */\n\t\tMGP_REG(0x57000200) = 0xc0010020;',
     '\tcase 2:\t/* mc_enable: priv_ring enabled */\n\t\tMGP_REG(0x57000200) = 0xc0010120;'),
    ('ring command 1 instead of 4', C, 'MGP_REG(0x5712004c) = 0x4;', 'MGP_REG(0x5712004c) = 0x1;'),
    ('command stored to the data register', C, 'MGP_REG(0x5712004c) = 0x4;', 'MGP_REG(0x57120048) = 0x4;'),
    ('decode config 1 instead of 2', C, 'MGP_REG(0x57122204) = 0x2;', 'MGP_REG(0x57122204) = 0x1;'),
    ('coefficients with N 85', C, '= 0x00015401;', '= 0x00015501;'),
    ('coefficients without the post divider (504 MHz)', C, '= 0x00015401;', '= 0x00005401;'),
    ('coefficients with M 0', C, '= 0x00015401;', '= 0x00015400;'),
    ('coefficients stored to cfg2', C, 'MGP_REG(0x57137004) = 0x00015401;', 'MGP_REG(0x5713700c) = 0x00015401;'),
    ('output divider code 4 instead of 2', C, '= 0x81100200;', '= 0x81100400;'),
    ('output divider store sets the bypass divider again', C, '= 0x81100200;', '= 0x8110023c;'),
    ('bypass operation selects the PLL', C, '\t\tMGP_REG(0x57137100) = 0;', '\t\tMGP_REG(0x57137100) = 1;'),
    ('PLL operation selects bypass', C, '\t\tMGP_REG(0x57137100) = 1;', '\t\tMGP_REG(0x57137100) = 0;'),
    ('PLL enabled and powered down (IDDQ) at once', C, '\t\tMGP_REG(0x57137000) = 1;', '\t\tMGP_REG(0x57137000) = 3;'),
    ('PLL enabled with lock detection off', C, '\t\tMGP_REG(0x57137000) = 1;', '\t\tMGP_REG(0x57137000) = 0x11;'),
    ('disable operation leaves the PLL enabled', C, '\t\tMGP_REG(0x57137000) = 0;', '\t\tMGP_REG(0x57137000) = 1;'),
    ('counter over 101 reference cycles', C, '= 0x00110064;', '= 0x00110065;'),
    ('counter start stored to the count register', C, 'MGP_REG(0x57134124) = 0x00110064;', 'MGP_REG(0x57134128) = 0x00110064;'),
    # ---- GK20A stores of this step: besides generated()
    ('F2 also switches on the memory path', C, '\tcase 15:\t/* F2 mc_enable: PFIFO and CE2 on */\n\t\tMGP_REG(0x57000200) = 0xc0210120;',
     '\tcase 15:\t/* F2 mc_enable: PFIFO and CE2 on */\n\t\tMGP_REG(0x57000200) = 0xe031012c;'),
    ('F2 also switches on the graphics engine', C, '\tcase 15:\t/* F2 mc_enable: PFIFO and CE2 on */\n\t\tMGP_REG(0x57000200) = 0xc0210120;',
     '\tcase 15:\t/* F2 mc_enable: PFIFO and CE2 on */\n\t\tMGP_REG(0x57000200) = 0xc0211120;'),
    ('F2 without CE2', C, '\tcase 15:\t/* F2 mc_enable: PFIFO and CE2 on */\n\t\tMGP_REG(0x57000200) = 0xc0210120;',
     '\tcase 15:\t/* F2 mc_enable: PFIFO and CE2 on */\n\t\tMGP_REG(0x57000200) = 0xc0010120;'),
    ('F7 overwrites the bits it must keep', C, '= MGP_REG(0x5704013c) & 0xfffffeff;', '= 0xfffffeff;'),
    ('F7 also clears bit 28, as nouveau does', C, '= MGP_REG(0x5704013c) & 0xfffffeff;', '= MGP_REG(0x5704013c) & 0xeffffeff;'),
    ('F7 keeps the bits of another register', C, '= MGP_REG(0x5704013c) & 0xfffffeff;', '= MGP_REG(0x5704012c) & 0xfffffeff;'),
    ('F11 without the hole at bit 8, as nouveau does', C, '\t\tMGP_REG(0x5704014c) = 0xfffffeff;', '\t\tMGP_REG(0x5704014c) = 0xffffffff;'),
    ('F13 overwrites the bits it must keep', C, '= (MGP_REG(0x57002a04) & 0xc0000000) | 0x3fffffff;', '= 0x3fffffff;'),
    ('F13 sets the bits it must keep', C, '= (MGP_REG(0x57002a04) & 0xc0000000) | 0x3fffffff;', '= 0xffffffff;'),
    ('F13 clears one bit it must keep', C, '= (MGP_REG(0x57002a04) & 0xc0000000) | 0x3fffffff;',
     '= (MGP_REG(0x57002a04) & 0x80000000) | 0x3fffffff;'),
    ('F15 overwrites the bits it must keep', C, '= MGP_REG(0x57002a08) & 0x7fffffff;', '= 0x7fffffff;'),
    ('F15 leaves the detection on', C, '= MGP_REG(0x57002a08) & 0x7fffffff;', '= MGP_REG(0x57002a08) | 0x80000000;'),
    ('S1 makes the address valid', C, 'MGP_REG(0x57002254) = 0;', 'MGP_REG(0x57002254) = 0x10000000;'),
    # ---- power, steps
    ('rail written with mode 3', H, 'on ? 0x01 : 0x00', 'on ? 0x03 : 0x00'),
    ('voltage register written', H, 'return dm_i2c_reg_write(pmic, 0x28,', 'return dm_i2c_reg_write(pmic, 0x2b,'),
    ('PMIC looked up on bus 1', H, 'i2c_get_chip_for_busnum(0, 0x58, 1, &pmic)', 'i2c_get_chip_for_busnum(1, 0x58, 1, &pmic)'),
    ('start check ignores the clamp', H, 'if (v[0] != 1 || !(v[1]', 'if (!(v[1]'),
    ('start check ignores gpu_ref', H, ' || !(v[1] & (1u << 24)) || (v[2]', ' || (v[2]'),
    ('start check ignores the GPU reset', H, ' || (v[2] & (1u << 24)) || v[3]', ' || v[3]'),
    ('start check ignores the pwr clock word', H, ' || v[3] != 0x00030000 || (v[4] & 4) ||', ' || (v[4] & 4) ||'),
    ('start check ignores the memory client', H, ' || v[3] != 0x00030000 || (v[4] & 4) ||', ' || v[3] != 0x00030000 ||'),
    ('start check ignores the combined rail', H, ' || (v[7] & 0x20) || v[8] != 0x00 ||', ' || v[8] != 0x00 ||'),
    ('start check ignores a failed topology read', H, 'v[6] || v[7] > 0xff || (v[7] & 0x20)', '((int)v[7] >= 0 && (v[7] & 0x20))'),
    ('start check ignores the rail control byte', H, ' || v[8] != 0x00 || v[9] != 0x42)', ' || v[9] != 0x42)'),
    ('start check ignores the voltage code', H, ' || v[8] != 0x00 || v[9] != 0x42)', ' || v[8] != 0x00)'),
    # Not a mutation: dropping the chip test alone changes nothing, because a failed lookup also leaves r44 unread.
    ('hold request not read back', H, ' || !(mocha_gpu_get(4) & 4))\n\t\tgoto restore;', ')\n\t\tgoto restore;'),
    ('went on although the status never held', H, 'v[MGP_T_STAT] == MGP_UNSTABLE || !(mocha', '!(mocha'),
    ('went on although the reset did not assert', H, '\tif (!(v[MGP_T_RST] & (1u << 24)))\n\t\tgoto restore;\n', ''),
    ('rail status not required', H, " || !(v[MGP_T_R28] & 0x30) ||", " ||"),
    ('rail mode not required', H, ' || (v[MGP_T_R28] & 0x03) != 0x01 ||', ' ||'),
    ('voltage code not required after the rail comes on', H, ' ||\n\t    v[MGP_T_R2B] != 0x42)\n', ')\n'),
    # Not a mutation: a failed rail write leaves the mode bits at 0, which the read-back test refuses anyway.
    ('no wait after the rail comes on', H, '\tr = mgp_rail(pmic, 1);\n\tmdelay(5);', '\tr = mgp_rail(pmic, 1);'),
    ('clamp removed before the rail', H,
     '\tr = mgp_rail(pmic, 1);\n\tmdelay(5);', '\tmocha_gpu_put(5);\n\tr = mgp_rail(pmic, 1);\n\tmdelay(5);'),
    ('reset released before the clamp is removed', H, '\tudelay(10);\n\tmocha_gpu_put(5);', '\tudelay(10);\n\tmocha_gpu_put(3);'),
    ('went on although the clamp stayed', H, '\tif (v[MGP_T_CLAMP] != 0)\n\t\tgoto restore;\n', ''),
    ('went on although the reset stayed', H, '\tif (v[MGP_T_RST2] & (1u << 24))\n\t\tgoto restore;\n', ''),
    ('BOOT_0 read although the client is still held', H, '\tif (v[MGP_T_CTRL] & 4)\n\t\tgoto restore;\n', ''),
    ('stores although BOOT_0 is not GK20A', H, '\tif ((v[MGP_BOOT0] >> 20 & 0x1ff) != 0x0ea)\n\t\tgoto restore;\n', ''),
    ('restore leaves the rail on', H, '\t(void)mgp_rail(pmic, 0);\n', ''),
    ('restore leaves the clamp off', H, '\tudelay(10);\n\tmocha_gpu_put(4);\n', ''),
    ('restore does not put the clock word back', H, '\tmocha_gpu_put(7);\n', ''),
    ('restore switches the rail off before clamping', H,
     '\tmocha_gpu_put(4);\n\tudelay(10);\n\tmocha_gpu_put(2);\n\tudelay(10);\n\t(void)mgp_rail(pmic, 0);',
     '\t(void)mgp_rail(pmic, 0);\n\tudelay(10);\n\tmocha_gpu_put(4);\n\tudelay(10);\n\tmocha_gpu_put(2);'),
    ('no wait after the rail goes off', H, '\tmdelay(5);\n\tmocha_gpu_put(7);', '\tmocha_gpu_put(7);'),
    ('a failed step skips the restore', H, '\tif (v[MGP_T_PLLP] != 0x02030000)\n\t\tgoto restore;',
     '\tif (v[MGP_T_PLLP] != 0x02030000)\n\t\tgoto show;'),
    ('stores after the restore', H, '\tmocha_gpu_put(1);\n\n\tmgp_say("\\nram: check");',
     '\tmocha_gpu_put(1);\n\tmocha_gpu_poke(0);\n\n\tmgp_say("\\nram: check");'),
    ('restored flag ignores the registers', H,
     '\tfor (i = 0; i < 6; ++i)\n\t\tif (v[MGP_E + i] != v[MGP_S + i])\n\t\t\tr = 0;\n', ''),
    ('restored flag ignores the PMIC bytes', H,
     '\tfor (i = 6; i < 9; ++i)\n\t\tif (v[MGP_E + i] != v[MGP_S + 1 + i])\n\t\t\tr = 0;\n', ''),
    ('checksum skips the BOOT_0 word', H, '\tfor (i = 0; i < MGP_VALUES; ++i)\n\t\tsum',
     '\tfor (i = 0; i < MGP_VALUES; ++i)\n\t\tif (i != MGP_BOOT0)\n\t\t\tsum'),
    ('last word row not shown', H, 'for (i = MGP_W; i < MGP_VALUES; i += 8)', 'for (i = MGP_W; i < MGP_VALUES - 8; i += 8)'),
    ('time with the rail on lost when the rail step fails', H, 'if (v[MGP_STAGE] >= 3)\n\t\tv[MGP_RAIL_US]',
     'if (v[MGP_STAGE] >= 4)\n\t\tv[MGP_RAIL_US]'),
    ('probe returns and Windows starts', H, '\tfor (;;)\n\t\tudelay(1000000);', '\tudelay(1000000);'),
    # ---- helpers
    ('text is never flushed', H, '\tputs(text);\n\tvideo_sync_all();', '\tputs(text);'),
    ('screen flushed before the text is drawn', H, '\tputs(text);\n\tvideo_sync_all();', '\tvideo_sync_all();\n\tputs(text);'),
    ('readings shifted by one word', H, 'dst[i - from] = mocha_gpu_word(i);', 'dst[i - from] = mocha_gpu_word(i + 1);'),
    ('readings one word short', H, '\tfor (i = from; i < to; ++i)\n\t\tdst', '\tfor (i = from; i < to - 1; ++i)\n\t\tdst'),
    ('sel_vco polled without waiting', H, '\t\t\tbreak;\n\t\tudelay(2);\n\t}\n\tdst[0]', '\t\t\tbreak;\n\t}\n\tdst[0]'),
    ('one sel_vco load too few', H, 'i < MGP_VCO_LOADS; ++i', 'i < MGP_VCO_LOADS - 1; ++i'),
    ('one sel_vco load too many', H, 'i < MGP_VCO_LOADS; ++i', 'i <= MGP_VCO_LOADS; ++i'),
    ('sel_vco judged by its lowest bit', H, 'if (now == want)', 'if ((now & 1) == want)'),
    ('any sel_vco word taken', H, 'if (now == want)', 'if (now == want || i == 3)'),
    ('a sel_vco that never changes taken for good', H, 'return i < MGP_VCO_LOADS;', 'return 1;'),
    ('number of sel_vco loads not recorded', H, '\tdst[0] = i;\n\tdst[1] = now;\n\treturn i < MGP_VCO_LOADS;',
     '\tdst[0] = 0;\n\tdst[1] = now;\n\treturn i < MGP_VCO_LOADS;'),
    ('last sel_vco word not recorded', H, '\tdst[0] = i;\n\tdst[1] = now;\n\treturn i < MGP_VCO_LOADS;',
     '\tdst[0] = i;\n\tdst[1] = want;\n\treturn i < MGP_VCO_LOADS;'),
    # ---- F3..F16
    ('a register that reads as an error is written', H, '\t\t\tif (v[MGP_F] >> 20 == 0xbad)\n\t\t\t\treturn 0;\n', ''),
    ('only badfxxxx taken for an error', H, 'if (v[MGP_F] >> 20 == 0xbad)', 'if (v[MGP_F] >> 16 == 0xbadf)'),
    ('error noticed only after the store', H, 'if (v[MGP_F] >> 20 == 0xbad)', 'if (k && v[MGP_F] >> 20 == 0xbad)'),
    ('error noticed only before the store', H, 'if (v[MGP_F] >> 20 == 0xbad)', 'if (!k && v[MGP_F] >> 20 == 0xbad)'),
    ('goes on with the next register after an error', H, '>> 20 == 0xbad)\n\t\t\t\treturn 0;\n', '>> 20 == 0xbad)\n\t\t\t\tbreak;\n'),
    ('stores shifted by one', H, 'mocha_gpu_poke(16 + i);', 'mocha_gpu_poke(17 + i);'),
    ('FIFO words read from the next register', H, 'v[MGP_F] = mocha_gpu_word(24 + i);', 'v[MGP_F] = mocha_gpu_word(25 + i);'),
    ('read-back from the next register', H, 'v[MGP_F] = mocha_gpu_word(24 + i);', 'v[MGP_F] = mocha_gpu_word(24 + i + k);'),
    ('F3-F16 not read back', H, 'for (k = 0; k < 2; ++k) {', 'for (k = 0; k < 1; ++k) {'),
    ('checksum of the FIFO words does not depend on the order', H, '(v[MGP_F + 1] << 1 | v[MGP_F + 1] >> 31) ^ v[MGP_F]',
     'v[MGP_F + 1] ^ v[MGP_F]'),
    ('checksum of the FIFO words does not start at 0', H, '\tv[MGP_F + 1] = 0;\n', ''),
    ('stores not counted', H, '\t\t++v[MGP_STORES];\n', ''),
    # ---- first gate and ring
    ('gate 1 ignores mc_enable', H, 'if (v[MGP_PRE] != 0xc0010020 || v[MGP_PRE + 1]', 'if (v[MGP_PRE + 1]'),
    ('gate 1 ignores gpc2clk_out', H, ' || v[MGP_PRE + 1] != 0x8110003c || ', ' || '),
    ('gate 1 ignores the error flag', H, ' || v[MGP_PRE + 2] != 0) {', ') {'),
    ('gate 1 refusal continues to the stores', H, '\t\tputs("\\nring: state differs, GPU not written");\n\t\treturn;\n',
     '\t\tputs("\\nring: state differs, GPU not written");\n'),
    ('gpcpll loaded before the ring reset', H, '\tmgp_read(v + MGP_PRE + 2, 5, 8);\n',
     '\tmgp_read(v + MGP_PRE + 2, 5, 8);\n\tmgp_read(v + MGP_GATE, 3, 5);\n'),
    ('priv ring toggled before the clock store', H,
     '\tmocha_gpu_poke(0);\n\tv[MGP_WR] = mocha_gpu_word(1);', '\tmocha_gpu_poke(1);\n\tv[MGP_WR] = mocha_gpu_word(1);'),
    ('priv ring left disabled', H, '\tudelay(20);\n\tmocha_gpu_poke(2);\n', '\tudelay(20);\n'),
    ('no wait between ring off and on', H, '\tv[MGP_WR + 1] = mocha_gpu_word(0);\n\tudelay(20);\n',
     '\tv[MGP_WR + 1] = mocha_gpu_word(0);\n'),
    ('no wait after ring on', H, '\tv[MGP_WR + 2] = mocha_gpu_word(0);\n\tudelay(20);\n', '\tv[MGP_WR + 2] = mocha_gpu_word(0);\n'),
    ('ring command before the ring is enabled again', H,
     '\tmocha_gpu_poke(1);\n\tv[MGP_WR + 1] = mocha_gpu_word(0);',
     '\tmocha_gpu_poke(1);\n\tmocha_gpu_poke(3);\n\tv[MGP_WR + 1] = mocha_gpu_word(0);'),
    ('decode store before the command', H, '\tmocha_gpu_poke(3);\n\tv[MGP_WR + 3]', '\tmocha_gpu_poke(4);\n\tv[MGP_WR + 3]'),
    ('a ring store repeated', H, '\tmocha_gpu_poke(4);\n\tv[MGP_WR + 4]', '\tmocha_gpu_poke(4);\n\tmocha_gpu_poke(4);\n\tv[MGP_WR + 4]'),
    ('ring read-back from the wrong word', H, 'v[MGP_WR + 4] = mocha_gpu_word(10);', 'v[MGP_WR + 4] = mocha_gpu_word(9);'),
    # ---- second gate and PLL
    ('gate 2 ignores the reference clock', H, 'if (v[MGP_SET] >> 26 != 0x20 || v[MGP_SET + 1]', 'if (v[MGP_SET + 1]'),
    ('gate 2 ignores the reference divider', H, 'v[MGP_SET] >> 26 != 0x20', 'v[MGP_SET] >> 28 != 0x8'),
    ('gate 2 ignores the ring result', H, ' || v[MGP_SET + 1] != 1 ||', ' ||'),
    ('gate 2 ignores gpc2clk_out', H, ' || v[MGP_SET + 2] != 0x81100000 ||', ' ||'),
    ('gate 2 ignores the clock switch', H, 'v[MGP_SET + 3] != 0 || ', ''),
    ('gate 2 ignores cfg', H, 'v[MGP_SET + 4] != 0 || ', ''),
    ('gate 2 ignores the coefficients', H, 'v[MGP_SET + 5] != 0x00014201 || ', ''),
    ('gate 2 ignores the error flag', H, ' || v[MGP_SET + 6] != 0) {', ') {'),
    ('gate 2 refusal continues to the stores', H, '\t\tputs("\\npll: state differs, PLL not written");\n\t\treturn;\n',
     '\t\tputs("\\npll: state differs, PLL not written");\n'),
    ('first clock store left out', H, '\tmocha_gpu_poke(0);\n\tv[MGP_C] =', '\tv[MGP_C] ='),
    ('output divider not set before the switch', H, '\tmocha_gpu_poke(5);\n', ''),
    ('bypass not selected first', H, '\tmocha_gpu_poke(6);\n\tv[MGP_C + 2]', '\tv[MGP_C + 2]'),
    ('no wait before bypass', H, '\tv[MGP_C + 1] = mocha_gpu_word(1);\n\tudelay(2);\n', '\tv[MGP_C + 1] = mocha_gpu_word(1);\n'),
    ('PLL not disabled before the coefficients', H, '\tmocha_gpu_poke(8);\n\tv[MGP_C + 3]', '\tv[MGP_C + 3]'),
    ('coefficients changed while the PLL is enabled', H, '\tmocha_gpu_poke(9);\n', '\tmocha_gpu_poke(9);\n\tmocha_gpu_poke(10);\n'),
    ('PLL enabled before the coefficients', H, '\tmocha_gpu_poke(10);\n\tv[MGP_C + 4]',
     '\tmocha_gpu_poke(9);\n\tmocha_gpu_poke(10);\n\tv[MGP_C + 4]'),
    ('one lock load too few', H, 'i < 151; ++i', 'i < 150; ++i'),
    ('one lock load too many', H, 'i < 151; ++i', 'i < 152; ++i'),
    ('lock polled without waiting', H, '\t\tudelay(2);\n\t}\n\tv[MGP_C + 6]', '\t}\n\tv[MGP_C + 6]'),
    ('any word with the lock bit taken for lock', H, '(cfg & 0xfff20001) == 0x00020001', 'cfg & 0x00020000'),
    ('lock taken without the enable bit', H, '(cfg & 0xfff20001) == 0x00020001', '(cfg & 0xfff20000) == 0x00020000'),
    ('error words not told from lock', H, '(cfg & 0xfff20001) == 0x00020001', '(cfg & 0x00020001) == 0x00020001'),
    ('wait for lock not recorded', H, 'v[MGP_C + 6] = i;', 'v[MGP_C + 6] = 0;'),
    ('clock switched to a PLL that did not lock', H, 'if (i == 151 || v[MGP_C + 4]', 'if (v[MGP_C + 4]'),
    ('clock switched although the coefficients differ', H, 'if (i == 151 || v[MGP_C + 4] != 0x00015401) {', 'if (i == 151) {'),
    ('PLL left on when it did not lock', H, '\t\tputs("\\npll: not used, clock left on bypass");\n\t\tgoto off;\n',
     '\t\tputs("\\npll: not used, clock left on bypass");\n\t\treturn;\n'),
    ('output divider restored before the switch', H, '\tmocha_gpu_poke(7);\n', '\tmocha_gpu_poke(0);\n\tmocha_gpu_poke(7);\n'),
    ('went on although sel_vco never read 1', H, 'if (!mgp_vco(v + MGP_C + 8, 1)) {', 'if (mgp_vco(v + MGP_C + 8, 1) > 1) {'),
    ('PLL left on when sel_vco never read 1', H, '\t\tputs("\\npll: sel_vco does not read 1, FIFO not written");\n\t\tgoto off;\n',
     '\t\tputs("\\npll: sel_vco does not read 1, FIFO not written");\n\t\treturn;\n'),
    ('sel_vco not waited for, as before', H, 'if (!mgp_vco(v + MGP_C + 8, 1)) {\n',
     'v[MGP_C + 8] = 0;\n\tv[MGP_C + 9] = mocha_gpu_word(2);\n\tif (v[MGP_C + 9] > 1) {\n'),
    ('no wait before the output divider is restored', H, '\tudelay(2);\n\tmocha_gpu_poke(0);\n', '\tmocha_gpu_poke(0);\n'),
    ('output divider not restored', H, '\tudelay(2);\n\tmocha_gpu_poke(0);\n', '\tudelay(2);\n'),
    ('counter not reset first', H, '\tmocha_gpu_poke(11);\n', ''),
    ('counter read before it is done', H, '\tudelay(2000);\n', '\tudelay(20);\n'),
    ('no wait before the second count', H, '\tudelay(100);\n', ''),
    ('second count copied from the first', H, 'v[MGP_CNT + 2] = mocha_gpu_word(12);', 'v[MGP_CNT + 2] = v[MGP_CNT + 1];'),
    # ---- third gate
    ('gate 3 ignores a moving counter', H, 'if (v[MGP_CNT + 1] != v[MGP_CNT + 2] || v[MGP_CNT + 2] < 2079', 'if (v[MGP_CNT + 2] < 2079'),
    ('gate 3 lets a count of 2078 pass', H, 'v[MGP_CNT + 2] < 2079', 'v[MGP_CNT + 2] < 2078'),
    ('gate 3 refuses a count of 2079', H, 'v[MGP_CNT + 2] < 2079', 'v[MGP_CNT + 2] <= 2079'),
    ('gate 3 lets a count of 2122 pass', H, 'v[MGP_CNT + 2] > 2121', 'v[MGP_CNT + 2] > 2122'),
    ('gate 3 refuses a count of 2121', H, 'v[MGP_CNT + 2] > 2121', 'v[MGP_CNT + 2] >= 2121'),
    ('gate 3 ignores mc_enable', H, 'v[MGP_GATE] != 0xc0010020 || ', ''),
    ('gate 3 ignores gpc2clk_out', H, 'v[MGP_GATE + 1] != 0x81100000 || ', ''),
    ('gate 3 ignores sel_vco', H, ' || v[MGP_GATE + 2] != 1 ||', ' ||'),
    ('gate 3 ignores the lock', H, 'v[MGP_GATE + 3] != 0x00020001 || ', ''),
    ('gate 3 ignores the error flag', H, ' || v[MGP_GATE + 5] != 0 ||', ' ||'),
    ('gate 3 ignores mc_intr_en_0', H, 'v[MGP_GATE + 10] != 0 || ', ''),
    ('gate 3 ignores mc_intr_en_1', H, 'v[MGP_GATE + 11] != 0 || ', ''),
    ('gate 3 ignores mc_intr_0', H, ' || v[MGP_GATE + 12] != 0) {', ') {'),
    ('gate 3 refusal continues to the stores', H, '\t\tputs("\\nfifo: state differs, FIFO not written");\n\t\tgoto off;\n',
     '\t\tputs("\\nfifo: state differs, FIFO not written");\n'),
    ('gate 3 refusal leaves the PLL on', H, '\t\tputs("\\nfifo: state differs, FIFO not written");\n\t\tgoto off;\n',
     '\t\tputs("\\nfifo: state differs, FIFO not written");\n\t\treturn;\n'),
    # ---- T1, F1, F2 and the first look
    ('T1 left out', H, '\tmocha_gpu_poke(13);\n', ''),
    ('T1 after F1', H, '\tmocha_gpu_poke(13);\n', '\tmocha_gpu_poke(14);\n\tmocha_gpu_poke(13);\n'),
    ('F1 left out', H, '\tmocha_gpu_poke(14);\n', ''),
    ('F2 left out', H, '\tmocha_gpu_poke(15);\n', ''),
    ('no wait between PFIFO off and on', H, '\tudelay(20);\n\tmocha_gpu_poke(15);\n', '\tmocha_gpu_poke(15);\n'),
    ('no wait after PFIFO on', H, '\tudelay(20);\n\tv[MGP_STORES] = 3;\n', '\tv[MGP_STORES] = 3;\n'),
    ('shorter wait after PFIFO on', H, '\tudelay(20);\n\tv[MGP_STORES] = 3;\n', '\tudelay(10);\n\tv[MGP_STORES] = 3;\n'),
    ('PFIFO registers read before PFIFO is on', H, '\tmocha_gpu_poke(14);\n',
     '\tmgp_read(v + MGP_LOOK + 4, 25, 27);\n\tmocha_gpu_poke(14);\n'),
    ('look ignores mc_enable', H, 'if (v[MGP_LOOK] != 0xc0210120 || ', 'if ('),
    ('look ignores the error flag', H, ' || v[MGP_LOOK + 1] != 0 || ', ' || '),
    ('look ignores the runlist', H, ' || v[MGP_LOOK + 4] != 0 ||', ' ||'),
    ('look ignores only a pending runlist', H, ' || v[MGP_LOOK + 4] != 0 ||', ' || (v[MGP_LOOK + 4] & 0xffff) != 0 ||'),
    ('look takes an error word for a map', H, 'v[MGP_LOOK + 5] >> 20 == 0xbad || ', ''),
    ('look takes ones for a map', H, 'v[MGP_LOOK + 5] == 0xffffffff || ', ''),
    ('look accepts any runlist', H, ' || !(v[MGP_LOOK + 5] & 1)) {', ') {'),
    ('look accepts PBDMA 0 with another runlist', H, ' || !(v[MGP_LOOK + 5] & 1)) {', ' || !v[MGP_LOOK + 5]) {'),
    ('look refusal continues to the stores', H, '\t\tputs("\\nfifo: not as expected, F3-F16 not written");\n\t\tgoto off;\n',
     '\t\tputs("\\nfifo: not as expected, F3-F16 not written");\n'),
    ('look refusal leaves the PLL on', H, '\t\tputs("\\nfifo: not as expected, F3-F16 not written");\n\t\tgoto off;\n',
     '\t\tputs("\\nfifo: not as expected, F3-F16 not written");\n\t\treturn;\n'),
    ('look refusal writes S1', H, '\t\tputs("\\nfifo: not as expected, F3-F16 not written");\n\t\tgoto off;\n',
     '\t\tputs("\\nfifo: not as expected, F3-F16 not written");\n\t\tmocha_gpu_poke(30);\n\t\tgoto off;\n'),
    # ---- F3..F16 in groups, readings, shutdown
    ('F6 left out', H, 'mgp_stores(v, 0, 4)', 'mgp_stores(v, 0, 3)'),
    ('F7 left out', H, 'mgp_stores(v, 4, 9)', 'mgp_stores(v, 5, 9)'),
    ('F16 left out', H, 'mgp_stores(v, 9, 14)', 'mgp_stores(v, 9, 13)'),
    ('F3-F6 twice', H, 'mgp_stores(v, 4, 9)', 'mgp_stores(v, 0, 9)'),
    ('one operation too many after F16', H, 'mgp_stores(v, 9, 14)', 'mgp_stores(v, 9, 15)'),
    ('F7-F11 although F3-F6 stopped', H, '\tif (i) {\n\t\tmgp_say(" F7-F11");', '\tif (i >= 0) {\n\t\tmgp_say(" F7-F11");'),
    ('F12-F16 although F7-F11 stopped', H, '\tif (i) {\n\t\tmgp_say(" F12-F16");', '\tif (i >= 0) {\n\t\tmgp_say(" F12-F16");'),
    ('memory part although the FIFO stores stopped', H, '\tif (i)\n\t\tmgp_memory(v);\n\telse\n', '\tmgp_memory(v);\n\tif (!i)\n'),
    ('memory part left out', H, '\t\tmgp_memory(v);\n', '\t\t{ if (v[MGP_PHASE] > 90) mgp_memory(v); }\n'),
    ('stopped stores not told on the screen', H, '\telse\n\t\tputs("\\nfifo: error word, stores stopped");\n', ''),
    ('a flag left out of the first reading', H, 'mgp_read(v + MGP_FLAGS, 17, 22);', 'mgp_read(v + MGP_FLAGS, 17, 21);'),
    ('no wait before the second reading of the flags', H, '\tudelay(10000);\n', ''),
    ('short wait before the second reading of the flags', H, '\tudelay(10000);\n', '\tudelay(9999);\n'),
    ('flags read once and shown twice', H, '\tudelay(10000);\n\tmgp_read(v + MGP_FLAGS + 5, 17, 22);\n',
     '\tudelay(10000);\n\tfor (i = 0; i < 5; ++i)\n\t\tv[MGP_FLAGS + 5 + i] = v[MGP_FLAGS + i];\n'),
    ('S1 left out', H, '\tmocha_gpu_poke(30);\n', ''),
    ('S2 left out', H, '\tmocha_gpu_poke(31);\n', ''),
    ('S3 left out', H, '\tmocha_gpu_poke(32);\n', ''),
    ('S2 before S1', H, '\tmocha_gpu_poke(30);\n\tmocha_gpu_poke(31);\n', '\tmocha_gpu_poke(31);\n\tmocha_gpu_poke(30);\n'),
    ('S2 read back from the wrong word', H, 'v[MGP_S2] = mocha_gpu_word(26);', 'v[MGP_S2] = mocha_gpu_word(27);'),
    ('FIFO shut down before the last reading', H, '\tudelay(10000);\n', '\tudelay(10000);\n\tmocha_gpu_poke(30);\n'),
    ('PLL off before the FIFO is shut down', H, '\tmocha_gpu_poke(30);\n',
     '\tmocha_gpu_poke(6);\n\tmocha_gpu_poke(8);\n\tmocha_gpu_poke(30);\n'),
    # ---- switching the PLL off
    ('clock not put back on bypass at the end', H, '\tmocha_gpu_poke(6);\n\t(void)mgp_vco', '\t(void)mgp_vco'),
    ('sel_vco not waited for at the end', H, '\t(void)mgp_vco(v + MGP_OFF, 0);\n',
     '\tv[MGP_OFF] = 0;\n\tv[MGP_OFF + 1] = mocha_gpu_word(2);\n'),
    ('PLL left enabled at the end', H, '\tmocha_gpu_poke(8);\n\tv[MGP_OFF + 2]', '\tv[MGP_OFF + 2]'),
    ('PLL disabled while it drives the clock', H, '\tmocha_gpu_poke(6);\n\t(void)mgp_vco(v + MGP_OFF, 0);\n\tmocha_gpu_poke(8);\n',
     '\tmocha_gpu_poke(8);\n\tmocha_gpu_poke(6);\n\t(void)mgp_vco(v + MGP_OFF, 0);\n'),
    ('time with the PLL on not recorded', H, 'v[MGP_PLL_US] = timer_get_us() - pll_at;', 'v[MGP_PLL_US] = 0;'),
    # ---- the stores of this step, the block: besides generated()
    ('M1 also switches PFIFO off', C, '\t\tMGP_REG(0x57000200) = 0xc0210120;\n\t\tbreak;\n\tcase 34:',
     '\t\tMGP_REG(0x57000200) = 0xc0010020;\n\t\tbreak;\n\tcase 34:'),
    *((f'M2 without {unit}', C, '= 0xe031012c;', f'= {0xe031012c & ~bit:#x};') for unit, bit in (
        ('hub', 1 << 29), ('pfb', 1 << 20), ('l2', 1 << 3), ('xbar', 1 << 2))),
    ('M2 also switches on the graphics engine', C, '= 0xe031012c;', '= 0xe031112c;'),
    ('M3 overwrites the bits it must keep', C, '= MGP_REG(0x57100c80) & 0xfffffffe;', '= 0;'),
    ('M3 sets the bit instead of clearing it', C, '= MGP_REG(0x57100c80) & 0xfffffffe;', '= MGP_REG(0x57100c80) | 1;'),
    ('M3 keeps the bits of another register', C, '= MGP_REG(0x57100c80) & 0xfffffffe;', '= MGP_REG(0x57100cc4) & 0xfffffffe;'),
    ('M4 without page tables', C, '= 0x800f4010;', '= 0x000f4010;'),
    ('M4 with the block in system memory', C, '= 0x800f4010;', '= 0xb00f4010;'),
    ('M4 with the page directory', C, '= 0x800f4010;', '= 0x800f4020;'),
    ('M9 for the hub only, as nouveau does', C, '= 0x80000001;', '= 0x80000005;'),
    ('memory controller record: status and address swapped', C, 'case 8: return MGP_REG(0x70019008);',
     'case 8: return MGP_REG(0x7001900c);'),
    ('memory controller record cleared', C, '\tcase 7: return MGP_REG(0x70019000);',
     '\tcase 7: MGP_REG(0x70019000) = 0x40; return MGP_REG(0x70019000);'),
    ('page table not cleared', C, ' || (at & 0xc0000) == 0x40000)', ')'),
    ('page directory not cleared', C, ' || (at & 0xff000) == 0x20000 ||', ' ||'),
    ('instance block not cleared', C, '(at & 0xff000) == 0x10000 || ', ''),
    ('last page of the page table not cleared', C, '(at & 0xc0000) == 0x40000)', '((at & 0xc0000) == 0x40000 && at < 0x7f000))'),
    ('pattern does not depend on the place', C, 'return (MGP_RAM + at) ^ 0xae53c5a4;', 'return MGP_RAM ^ 0xae53c5a4;'),
    ('pattern is the offset only', C, 'return (MGP_RAM + at) ^ 0xae53c5a4;', 'return at ^ 0xae53c5a4;'),
    ('fill leaves out the last word', C, '\tfor (at = 0; at < MGP_RAM_SIZE; at += 4)\n\t\tMGP_REG',
     '\tfor (at = 0; at < MGP_RAM_SIZE - 4; at += 4)\n\t\tMGP_REG'),
    ('fill starts at the second word', C, '\tfor (at = 0; at < MGP_RAM_SIZE; at += 4)\n\t\tMGP_REG',
     '\tfor (at = 4; at < MGP_RAM_SIZE; at += 4)\n\t\tMGP_REG'),
    ('fill goes one word too far', C, '\tfor (at = 0; at < MGP_RAM_SIZE; at += 4)\n\t\tMGP_REG',
     '\tfor (at = 0; at <= MGP_RAM_SIZE; at += 4)\n\t\tMGP_REG'),
    ('fill of the neighbouring megabyte', C, '\t\tMGP_REG(MGP_RAM + at) = mgp_want(at);',
     '\t\tMGP_REG(MGP_RAM + MGP_RAM_SIZE + at) = mgp_want(at);'),
    ('comparison leaves out the last word', C, 'at < MGP_RAM_SIZE; at += 4)\n\t\tif', 'at < MGP_RAM_SIZE - 4; at += 4)\n\t\tif'),
    ('comparison leaves out every second word', C, 'at < MGP_RAM_SIZE; at += 4)\n\t\tif', 'at < MGP_RAM_SIZE; at += 8)\n\t\tif'),
    ('comparison of the lowest byte only', C, 'if (MGP_REG(MGP_RAM + at) != mgp_want(at))',
     'if ((MGP_REG(MGP_RAM + at) ^ mgp_want(at)) & 0xff)'),
    ('comparison always finds nothing', C, '\t\t\treturn at;\n\treturn MGP_RAM_SIZE;', '\t\t\tcontinue;\n\treturn MGP_RAM_SIZE;'),
    ('look at the wrong word', C, 'return MGP_REG(MGP_RAM + (at & ~3u));', 'return MGP_REG(MGP_RAM + (at & ~7u));'),
    ('look gives what should be there', C, 'return MGP_REG(MGP_RAM + (at & ~3u));', 'return mgp_want(at);'),
    ('the CPU puts another word', C, 'MGP_REG(0xf4030000) = 0x33;', 'MGP_REG(0xf4030000) = 0x32;'),
    ('the CPU puts its word elsewhere', C, 'MGP_REG(0xf4030000) = 0x33;', 'MGP_REG(0xf4030004) = 0x33;'),
    ('the CPU puts another word back', C, 'MGP_REG(0xf4030000) = 0x5a50c5a4;', 'MGP_REG(0xf4030000) = 0x5a50c5a0;'),
    # ---- the block before the power comes on
    ('caches not emptied before the change', H, '\tflush_dcache_range(MGP_BLOCK, MGP_BLOCK + MGP_BLOCK_SIZE);\n\tmmu_set_region',
     '\tmmu_set_region'),
    ('caches not emptied after the change', H, 'DCACHE_OFF);\n\tflush_dcache_range(MGP_BLOCK, MGP_BLOCK + MGP_BLOCK_SIZE);\n',
     'DCACHE_OFF);\n'),
    ('block left in the cache', H, '\tmmu_set_region_dcache_behaviour(MGP_BLOCK, MGP_BLOCK_SIZE, DCACHE_OFF);\n', ''),
    ('block cached, written through', H, 'MGP_BLOCK_SIZE, DCACHE_OFF);', 'MGP_BLOCK_SIZE, DCACHE_WRITETHROUGH);'),
    ('two megabytes taken out of the cache', H, 'MGP_BLOCK_SIZE, DCACHE_OFF);', '2 * MGP_BLOCK_SIZE, DCACHE_OFF);'),
    ('block filled while it is cached', H, '\tflush_dcache_range(MGP_BLOCK, MGP_BLOCK + MGP_BLOCK_SIZE);\n\tmmu_set_region',
     '\tmocha_ram_fill();\n\tflush_dcache_range(MGP_BLOCK, MGP_BLOCK + MGP_BLOCK_SIZE);\n\tmmu_set_region'),
    ('block not filled', H, '\tmocha_ram_fill();\n', '\tif (v[MGP_S + 5] > 0xfffff000)\n\t\tmocha_ram_fill();\n'),
    ('block not compared before the power comes on', H, '\tmgp_ram(v + MGP_RAM + 1);\n\tv[MGP_RAM] = v[MGP_RAM + 1];\n',
     '\tv[MGP_RAM] = 0;\n'),
    ('one word that does not hold is let through', H, 'if (v[MGP_RAM]) {', 'if (v[MGP_RAM] > 1) {'),
    ('switched on although the block does not hold', H, '\t\tputs("\\nram: does not hold, nothing switched on");\n\t\tgoto show;\n',
     '\t\tputs("\\nram: does not hold, nothing switched on");\n'),
    ('words that differ not counted', H, '\t\t++dst[0];\n', '\t\tdst[0] = 1;\n'),
    ('words outside the test words not counted', H, '\t\t\t++dst[1];\n', '\t\t\tdst[1] = 1;\n'),
    *((f'test word {n} counted as outside', H, old, new) for n, old, new in (
        (1, 'at != mgp_test_at[0] && ', ''), (2, 'at != mgp_test_at[1] && ', ''), (3, 'at != mgp_test_at[2] && ', ''),
        (4, ' && at != mgp_test_at[3])', ')'))),
    ('place of the first word that differs not recorded', H, '\tdst[2] = at;\n', '\tdst[2] = MGP_BLOCK_SIZE;\n'),
    ('what the first word that differs holds not recorded', H, 'dst[3] = at < MGP_BLOCK_SIZE ? mocha_ram_look(at) : 0;', 'dst[3] = 0;'),
    ('comparison starts at the second word', H, 'u32 at = mocha_ram_differs(0);', 'u32 at = mocha_ram_differs(4);'),
    ('comparison leaves out the word behind each find', H, 'at = mocha_ram_differs(at + 4)) {', 'at = mocha_ram_differs(at + 8)) {'),
    ('comparison ends with the first find', H, 'at = mocha_ram_differs(at + 4)) {', 'at = MGP_BLOCK_SIZE) {'),
    # ---- the stock waits
    ('a wait without pauses', H, '\t\tudelay(20);\n\t}\n\tdst[0]', '\t}\n\tdst[0]'),
    ('a wait with shorter pauses', H, '\t\tudelay(20);\n\t}\n\tdst[0]', '\t\tudelay(19);\n\t}\n\tdst[0]'),
    ('an error word ends a wait', H, 'now >> 20 != 0xbad && ', ''),
    ('ones end a wait', H, 'now != 0xffffffff && ', ''),
    ('a wait that never ends taken for good', H, 'return i < loads;', 'return 1;'),
    ('loads of a wait not recorded', H, '\tdst[0] = i;\n\tdst[1] = now;\n\treturn i < loads;',
     '\tdst[0] = 0;\n\tdst[1] = now;\n\treturn i < loads;'),
    ('last word of a wait not recorded', H, '\tdst[0] = i;\n\tdst[1] = now;\n\treturn i < loads;',
     '\tdst[0] = i;\n\tdst[1] = 0;\n\treturn i < loads;'),
    *((f'{wait}: {what}', H, old, new) for wait, old, news in (
        ('flush', 'mgp_poll(dst, 44, 3, 0, 101)', (
            ('one load too few', 'mgp_poll(dst, 44, 3, 0, 100)'), ('one load too many', 'mgp_poll(dst, 44, 3, 0, 102)'),
            ('only its first bit judged', 'mgp_poll(dst, 44, 1, 0, 101)'), ('only its second bit judged', 'mgp_poll(dst, 44, 2, 0, 101)'),
            ('judged by the other register', 'mgp_poll(dst, 45, 3, 0, 101)'), ('waits for the bits to be set', 'mgp_poll(dst, 44, 3, 1, 101)'))),
        ('L2 invalidation', 'mgp_poll(v + MGP_INV, 45, 3, 0, 201)', (
            ('one load too few', 'mgp_poll(v + MGP_INV, 45, 3, 0, 200)'), ('one load too many', 'mgp_poll(v + MGP_INV, 45, 3, 0, 202)'),
            ('only its first bit judged', 'mgp_poll(v + MGP_INV, 45, 1, 0, 201)'),
            ('only its second bit judged', 'mgp_poll(v + MGP_INV, 45, 2, 0, 201)'))),
        ('room in the queue', 'mgp_poll(v + MGP_INV + 2, 38, 0x00ff0000, 1, 201)', (
            ('one load too few', 'mgp_poll(v + MGP_INV + 2, 38, 0x00ff0000, 1, 200)'),
            ('one load too many', 'mgp_poll(v + MGP_INV + 2, 38, 0x00ff0000, 1, 202)'),
            ('lowest bit not judged', 'mgp_poll(v + MGP_INV + 2, 38, 0x00fe0000, 1, 201)'),
            ('highest bit not judged', 'mgp_poll(v + MGP_INV + 2, 38, 0x007f0000, 1, 201)'))),
        ('empty queue', 'mgp_poll(v + MGP_INV + 4, 38, 0x8000, 1, 201)', (
            ('one load too few', 'mgp_poll(v + MGP_INV + 4, 38, 0x8000, 1, 200)'),
            ('one load too many', 'mgp_poll(v + MGP_INV + 4, 38, 0x8000, 1, 202)'),
            ('judged by other bits too', 'mgp_poll(v + MGP_INV + 4, 38, 0xffff, 1, 201)'))),
        ('L2 write-back', 'mgp_poll(v + MGP_L1, 46, 1, 0, 101)', (
            ('one load too few', 'mgp_poll(v + MGP_L1, 46, 1, 0, 100)'), ('one load too many', 'mgp_poll(v + MGP_L1, 46, 1, 0, 102)'))))
      for what, new in news),
    ('flush not started', H, '\tmocha_gpu_poke(37);\n', ''),
    ('flush not waited for', H, 'return mgp_poll(dst, 44, 3, 0, 101);', 'return 1;'),
    # ---- M1..M9 and their three gates
    ('M1 left out', H, '\tmocha_gpu_poke(33);\n', ''),
    ('M2 left out', H, '\tmocha_gpu_poke(34);\n', ''),
    ('no wait between M1 and M2', H, '\tudelay(20);\n\tmocha_gpu_poke(34);\n', '\tmocha_gpu_poke(34);\n'),
    ('no wait after M2', H, '\tudelay(20);\n\tmgp_say(" look");\n\tmgp_read(v + MGP_OPEN,',
     '\tmgp_say(" look");\n\tmgp_read(v + MGP_OPEN,'),
    ('units looked at before they are on', H, '\tmocha_gpu_poke(33);\n', '\tmgp_read(v + MGP_OPEN + 5, 38, 44);\n\tmocha_gpu_poke(33);\n'),
    ('memory controller record before the window not read', H, '\t\tv[MGP_MC + i] = mocha_gpu_get(7 + i);\n', '\t\t;\n'),
    ('memory controller record before the window: first word three times', H, 'v[MGP_MC + i] = mocha_gpu_get(7 + i);',
     'v[MGP_MC + i] = mocha_gpu_get(7);'),
    *((f'units: gate ignores {what}', H, old, new) for what, old, new in (
        ('mc_enable', 'if (v[MGP_M + 1] != 0xe031012c || v[MGP_OPEN] ||', 'if (v[MGP_OPEN] ||'),
        ('mc_intr_0', ' || v[MGP_OPEN] || ', ' || '), ('bus_intr_0', 'v[MGP_OPEN + 1] || ', ''), ('save_0', 'v[MGP_OPEN + 2] || ', ''),
        ('save_1', ' || v[MGP_OPEN + 3] ||', ' ||'), ('fifo_intr_0', 'v[MGP_OPEN + 4] || ', ''),
        ('an error word in fb_mmu_ctrl', 'v[MGP_OPEN + 5] >> 20 == 0xbad || ', ''),
        ('ones in fb_mmu_ctrl', ' || v[MGP_OPEN + 5] == 0xffffffff ||', ' ||'),
        ('an error word in fb_mmu_debug_ctrl', 'v[MGP_OPEN + 6] >> 20 == 0xbad || ', ''),
        ('bit 16 of fb_mmu_debug_ctrl', ' || (v[MGP_OPEN + 6] & (1u << 16)))', ')'))),
    ('units: gate wants all other bits of fb_mmu_debug_ctrl clear', H, '(v[MGP_OPEN + 6] & (1u << 16))', '(v[MGP_OPEN + 6] & 0xffff0000)'),
    ('units: refused, but the window is bound', H, '\t\tputs("\\nmem: not as expected, window not bound");\n\t\treturn;\n',
     '\t\tputs("\\nmem: not as expected, window not bound");\n'),
    ('M3 left out', H, '\tmocha_gpu_poke(35);\n', ''),
    ('M4 left out', H, '\tmocha_gpu_poke(36);\n', ''),
    ('M4 before M3', H, '\tmocha_gpu_poke(35);\n', '\tmocha_gpu_poke(36);\n\tmocha_gpu_poke(35);\n'),
    ('M6 left out', H, '\t\ti = mgp_flush(v + MGP_FB + 2);\n', ''),
    ('M6 although M5 did not end', H, '\tif (i) {\n\t\tmgp_say(" M6");', '\tif (i >= 0) {\n\t\tmgp_say(" M6");'),
    ('window used although a flush did not end', H, 'if (!i || v[MGP_BIND + 1] != 0x800f4010) {', 'if (v[MGP_BIND + 1] != 0x800f4010) {'),
    ('window used although it is not bound', H, 'if (!i || v[MGP_BIND + 1] != 0x800f4010) {', 'if (!i) {'),
    ('not bound or not flushed, but goes on', H, '\t\tputs("\\nmem: not bound or not flushed, window not used");\n\t\treturn;\n',
     '\t\tputs("\\nmem: not bound or not flushed, window not used");\n'),
    ('window used before the invalidation', H, '\tmgp_say(" M7");\n', '\tmgp_say(" M7");\n\t(void)mocha_window_get(0);\n'),
    ('M7 left out', H, '\tmocha_gpu_poke(38);\n', ''),
    ('M8 and M9 although the L2 is not through', H, '\tif (i) {\n\t\tmgp_say(" M8 M9");', '\tif (i >= 0) {\n\t\tmgp_say(" M8 M9");'),
    ('M8 and M9 without room in the queue', H, '\tif (i) {\n\t\tmocha_gpu_poke(39);', '\tif (i >= 0) {\n\t\tmocha_gpu_poke(39);'),
    ('room in the queue not waited for', H, '\t\ti = mgp_poll(v + MGP_INV + 2, 38, 0x00ff0000, 1, 201);\n', ''),
    ('M8 left out', H, '\t\tmocha_gpu_poke(39);\n', ''),
    ('M9 left out', H, '\t\tmocha_gpu_poke(40);\n', ''),
    ('M9 before M8', H, '\t\tmocha_gpu_poke(39);\n\t\tmocha_gpu_poke(40);\n', '\t\tmocha_gpu_poke(40);\n\t\tmocha_gpu_poke(39);\n'),
    ('M9 not waited for', H, '\t\ti = mgp_poll(v + MGP_INV + 4, 38, 0x8000, 1, 201);\n', ''),
    ('a flag after M9 not read', H, 'mgp_read(v + MGP_BOUND, 17, 22);', 'mgp_read(v + MGP_BOUND, 17, 21);'),
    *((f'invalidation: gate ignores {what}', H, old, new) for what, old, new in (
        ('a wait that did not end', 'if (!i || v[MGP_BOUND] ||', 'if (v[MGP_BOUND] ||'), ('mc_intr_0', '(!i || v[MGP_BOUND] || ', '(!i || '),
        ('bus_intr_0', 'v[MGP_BOUND + 1] || ', ''), ('save_0', 'v[MGP_BOUND + 2] || ', ''), ('save_1', 'v[MGP_BOUND + 3] || ', ''),
        ('fifo_intr_0', ' || v[MGP_BOUND + 4]) {', ') {'))),
    ('not invalidated, but goes on', H, '\t\tputs("\\nmem: not invalidated, window not used");\n\t\treturn;\n',
     '\t\tputs("\\nmem: not invalidated, window not used");\n'),
    ('stop of the window test not told', H, '\tif (v[MGP_PHASE] != 13)\n\t\tputs("\\nwindow: not as expected, stopped");\n', ''),
    # ---- the window test
    ('flags of the window not read', H, 'v[MGP_SEEN] = mocha_gpu_word(21);', 'v[MGP_SEEN] = 0;'),
    ('only an MMU fault counts as a flag', H, 'return v[MGP_SEEN] != 0;', 'return v[MGP_SEEN] >> 28 & 1;'),
    ('an MMU fault does not count as a flag', H, 'return v[MGP_SEEN] != 0;', 'return (v[MGP_SEEN] & ~(1u << 28)) != 0;'),
    ('first word changed before the others are read', H, '\t\t\tmgp_say(" 2-4");\n', '\t\t\tmocha_window_put(0);\n'),
    ('only the first word read', H, '\tfor (i = 0; i < 4; ++i) {\n\t\tif (i == 1)', '\tfor (i = 0; i < 1; ++i) {\n\t\tif (i == 1)'),
    ('words read in another order', H, 'v[MGP_R + i] = mocha_window_get(i);', 'v[MGP_R + i] = mocha_window_get(i ^ 1);'),
    ('a wrong word read through the window let through', H, 'if (mgp_flagged(v) || v[MGP_R + i] != mocha_ram_want(mgp_test_at[i]))',
     'if (mgp_flagged(v))'),
    ('a flag while reading let through', H, 'if (mgp_flagged(v) || v[MGP_R + i]', 'if ((mgp_flagged(v), 0) || v[MGP_R + i]'),
    ('words compared with what the CPU sees now', H, 'v[MGP_R + i] != mocha_ram_want(mgp_test_at[i])',
     'v[MGP_R + i] != mocha_ram_look(mgp_test_at[i])'),
    ('good reads not counted', H, '\t\t\treturn;\n\t\t++v[MGP_STEPS];\n', '\t\t\treturn;\n'),
    ('B1 not judged', H, 'if (mgp_flagged(v) || v[MGP_B] != mocha_ram_want(mgp_test_at[0]))', 'if (mgp_flagged(v))'),
    ('flag at B1 let through', H, 'if (mgp_flagged(v) || v[MGP_B] !=', 'if ((mgp_flagged(v), 0) || v[MGP_B] !='),
    ('the CPU does not change the word before B2', H, '\tmocha_ram_put(0);\n', ''),
    ('B2 not judged', H, 'if (mgp_flagged(v) || v[MGP_B + 1] != 0x33) {', 'if (mgp_flagged(v)) {'),
    ('flag at B2 let through', H, 'if (mgp_flagged(v) || v[MGP_B + 1] != 0x33) {', 'if ((mgp_flagged(v), 0) || v[MGP_B + 1] != 0x33) {'),
    ('33 left behind when B2 is wrong', H, '\t\tmocha_ram_put(1);\t\t/* the GPU has written nothing: the CPU puts its own word back */\n',
     ''),
    ('went on although B2 is wrong', H, 'the CPU puts its own word back */\n\t\treturn;\n', 'the CPU puts its own word back */\n'),
    ('B3 left out', H, '\tmocha_window_put(0);\n', ''),
    ('B3 before B2', H, '\tv[MGP_B + 1] = mocha_window_get(0);\n', '\tmocha_window_put(0);\n\tv[MGP_B + 1] = mocha_window_get(0);\n'),
    ('B4 from the CPU instead of the window', H, 'v[MGP_B + 2] = mocha_window_get(0);', 'v[MGP_B + 2] = mocha_ram_look(mgp_test_at[0]);'),
    ('B4 not judged', H, 'if (mgp_flagged(v) || v[MGP_B + 2] != 0x55)', 'if (mgp_flagged(v))'),
    ('flag at B4 let through', H, 'if (mgp_flagged(v) || v[MGP_B + 2] != 0x55)', 'if ((mgp_flagged(v), 0) || v[MGP_B + 2] != 0x55)'),
    ('what the CPU sees at once is judged', H, 'v[MGP_B + 2] != 0x55)', 'v[MGP_B + 2] != 0x55 || v[MGP_B + 3] != 0x55)'),
    ('what the CPU sees at once not recorded', H,
     '\tv[MGP_B + 3] = mocha_ram_look(mgp_test_at[0]);\t/* for the record: the stock code only warns here */\n',
     ''),
    ('no flush after B4', H, '\tif (!mgp_flush(v + MGP_B + 4))\n\t\treturn;\n', ''),
    ('flush after B4 not judged', H, '\tif (!mgp_flush(v + MGP_B + 4))\n\t\treturn;\n', '\t(void)mgp_flush(v + MGP_B + 4);\n'),
    ('what the CPU sees after B4 not judged', H, '\tif (v[MGP_B + 6] != 0x55)\n\t\treturn;\n', ''),
    ('B5 left out', H, '\tmocha_window_put(1);\n', ''),
    ('B5 writes the complement', H, '\tmocha_window_put(1);\n', '\tmocha_window_put(5);\n'),
    ('B5 not judged', H, 'if (mgp_flagged(v) || v[MGP_B + 7] != mocha_ram_want(mgp_test_at[0]))', 'if (mgp_flagged(v))'),
    ('flag at B5 let through', H, 'if (mgp_flagged(v) || v[MGP_B + 7] !=', 'if ((mgp_flagged(v), 0) || v[MGP_B + 7] !='),
    ('four words not changed', H, '\tif (!mgp_four(v, v + MGP_X, 5, 0xffffffff))\n\t\treturn;\n', ''),
    ('four words changed to themselves', H, 'mgp_four(v, v + MGP_X, 5, 0xffffffff)', 'mgp_four(v, v + MGP_X, 1, 0)'),
    ('went on although a changed word is wrong', H, '\tif (!mgp_four(v, v + MGP_X, 5, 0xffffffff))\n\t\treturn;\n',
     '\t(void)mgp_four(v, v + MGP_X, 5, 0xffffffff);\n'),
    ('four words not put back', H, '\tif (!mgp_four(v, v + MGP_O, 1, 0))\n\t\treturn;\n', ''),
    ('done although a word was not put back', H, '\tif (!mgp_four(v, v + MGP_O, 1, 0))\n\t\treturn;\n',
     '\t(void)mgp_four(v, v + MGP_O, 1, 0);\n'),
    ('only three of the four words changed', H, '\tfor (i = 0; i < 4; ++i) {\n\t\tmocha_window_put(op + i);',
     '\tfor (i = 0; i < 3; ++i) {\n\t\tmocha_window_put(op + i);'),
    ('changed words not read back', H, 'dst[i] = mocha_window_get(i);', 'dst[i] = mocha_ram_want(mgp_test_at[i]) ^ flip;'),
    ('changed words not judged', H, 'if (mgp_flagged(v) || dst[i] != (mocha_ram_want(mgp_test_at[i]) ^ flip))', 'if (mgp_flagged(v))'),
    ('flag at a changed word let through', H, 'if (mgp_flagged(v) || dst[i] !=', 'if ((mgp_flagged(v), 0) || dst[i] !='),
    ('changed words not counted', H, '\t\t\treturn 0;\n\t\t++v[MGP_STEPS];\n', '\t\t\treturn 0;\n'),
    ('no flush after the four words', H, '\tif (!mgp_flush(dst + 4))\n\t\treturn 0;\n', ''),
    ('flush after the four words not judged', H, '\tif (!mgp_flush(dst + 4))\n\t\treturn 0;\n', '\t(void)mgp_flush(dst + 4);\n'),
    ('the CPU does not look at the four words', H, 'dst[6 + i] = mocha_ram_look(mgp_test_at[i]);',
     'dst[6 + i] = mocha_ram_want(mgp_test_at[i]) ^ flip;'),
    ('what the CPU sees of the four words not judged', H,
     '\t\tif (dst[6 + i] != (mocha_ram_want(mgp_test_at[i]) ^ flip))\n\t\t\treturn 0;\n',
     ''),
    ('flush of the four words not counted', H, '\t++v[MGP_STEPS];\n\treturn 1;\n', '\treturn 1;\n'),
    # ---- the end
    ('record of an MMU fault read without one', H, '\tif ((v[MGP_FLAGS + 4] | v[MGP_FLAGS + 9]) & (1u << 28))\n', ''),
    ('record of an MMU fault not read', H,
     '\tif ((v[MGP_FLAGS + 4] | v[MGP_FLAGS + 9]) & (1u << 28))\n\t\tmgp_read(v + MGP_FAULT, 47, 52);\n',
     ''),
    ('MMU fault that comes late not recorded', H, '(v[MGP_FLAGS + 4] | v[MGP_FLAGS + 9])', 'v[MGP_FLAGS + 4]'),
    ('MMU fault that goes away not recorded', H, '(v[MGP_FLAGS + 4] | v[MGP_FLAGS + 9])', 'v[MGP_FLAGS + 9]'),
    ('L1 although the L2 may not answer', H, 'if (v[MGP_PHASE] >= 9) {', 'if (v[MGP_PHASE] >= 8) {'),
    ('L1 only after a flush that ended', H, 'if (v[MGP_PHASE] >= 9) {', 'if (v[MGP_PHASE] >= 10) {'),
    ('L1 left out', H, '\t\tmocha_gpu_poke(41);\n', ''),
    ('L1 not waited for', H, '\t\t(void)mgp_poll(v + MGP_L1, 46, 1, 0, 101);\n', ''),
    ('L1 before the last reading of the flags', H, '\tudelay(10000);\n\tmgp_read(v + MGP_FLAGS + 5, 17, 22);\n',
     '\tudelay(10000);\n\tmocha_gpu_poke(41);\n\tmgp_read(v + MGP_FLAGS + 5, 17, 22);\n'),
    ('memory controller record at the end not read', H, '\t\tv[MGP_MC2 + i] = mocha_gpu_get(7 + i);\n', '\t\t;\n'),
    ('memory controller record at the end is the first one', H, 'v[MGP_MC2 + i] = mocha_gpu_get(7 + i);',
     'v[MGP_MC2 + i] = v[MGP_MC + i];'),
    ('hold: one round too few', H, 'for (i = 0; i < 50; ++i) {', 'for (i = 0; i < 49; ++i) {'),
    ('hold: one round too many', H, 'for (i = 0; i < 50; ++i) {', 'for (i = 0; i < 51; ++i) {'),
    ('hold: only one round', H, 'for (i = 0; i < 50; ++i) {', 'for (i = 0; i < 1; ++i) {'),
    ('hold: goes on after the first good round', H, '\t\tif (v[MGP_HELD] != MGP_UNSTABLE)\n\t\t\tbreak;\n', ''),
    ('hold: rounds not recorded', H, '\tv[MGP_HELD + 1] = i;\n', '\tv[MGP_HELD + 1] = 0;\n'),
    ('block not compared at the end', H, '\tmgp_say("\\nram: check");\n\tmgp_ram(v + MGP_RAM + 1);\n', '\tmgp_say("\\nram: check");\n'),
    ('block compared before the rail is off', H, '\t(void)mgp_rail(pmic, 0);\n',
     '\tmgp_ram(v + MGP_RAM + 1);\n\t(void)mgp_rail(pmic, 0);\n'),
]
PHASES = range(1, 14)
MUTATIONS += [(f'phase {n} not recorded', H, f'v[MGP_PHASE] = {n};', ';') for n in PHASES]

# Additions on paths no scenario takes, and barriers left out: the replay passes them all, so each shows that another layer works.
LAST = '\tmgp_say("\\npll: off");\n'
UNREACHED = '\tif (v[MGP_PHASE] == 77)\n\t\t%s;\n' + LAST
CASE_42 = '\tcase 42: %s break;\n\tcase 41:\t/* L1'
CONTROLS = [
    ('call to another firmware routine', H, LAST, UNREACHED % 'run_command("version", 0)'),
    ('indirect call', H, LAST, UNREACHED % '((void (*)(void))v[5])()'),
    ('one more designed store', H, LAST, UNREACHED % 'mocha_gpu_poke(9)'),
    ('one more window store', H, LAST, UNREACHED % 'mocha_window_put(5)'),
    ('direct store in observe.h', H, LAST, UNREACHED % '*(volatile u32 *)0x57002270 = 1'),
    ('store to another GK20A page', C, '\tcase 41:\t/* L1', CASE_42 % 'MGP_REG(0x57022400) = 1;'),
    ('store to another word of a known GK20A page', C, '\tcase 41:\t/* L1', CASE_42 % 'MGP_REG(0x57002270) = 1;'),
    ('store to another word of a known SoC page', C, '\tcase 41:\t/* L1', CASE_42 % 'MGP_REG(0x60006008) = 1;'),
    ('store that clears the memory controller record', C, '\tcase 41:\t/* L1', CASE_42 % 'MGP_REG(0x70019000) = 0x40;'),
    ('store through another page of the window', C, '\tcase 41:\t/* L1', CASE_42 % 'MGP_REG(0x58002000) = 1;'),
    ('store through another word of the window page', C, '\tcase 41:\t/* L1', CASE_42 % 'MGP_REG(0x58001008) = 1;'),
    ('store to RAM outside the block', C, '\tcase 41:\t/* L1', CASE_42 % 'MGP_REG(0xf4100000) = 1;'),
    ('look without its limit', C, '\tif (at >= MGP_RAM_SIZE)\n\t\treturn 0xdead0000u;\n', ''),
    ('byte store', C, '\tcase 41:\t/* L1', CASE_42 % '*(volatile unsigned char *)0x57000200 = 1;'),
    ('barrier in another routine', C, '\tcase 41:\t/* L1', CASE_42 % '__asm__ volatile("dsb sy");'),
    ('no barrier after the fill', C, '\t\tMGP_REG(MGP_RAM + at) = mgp_want(at);\n\tMGP_DSB();\n',
     '\t\tMGP_REG(MGP_RAM + at) = mgp_want(at);\n'),
    ('no barrier before a look', C, '\tMGP_DSB();\n\treturn MGP_REG(MGP_RAM', '\treturn MGP_REG(MGP_RAM'),
    ('no barrier after 33', C, '= 0x33;\n\t\tMGP_DSB();\n', '= 0x33;\n'),
    ('no barrier after the word put back', C, 'MGP_REG(0xf4030000) = 0x5a50c5a4;\n\t\tMGP_DSB();\n', 'MGP_REG(0xf4030000) = 0x5a50c5a4;\n'),
    ('weaker barrier', C, '"dsb sy" : : : "memory"', '"dsb ishst" : : : "memory"'),
    ('call out of gpu-memory.c', C, '\tcase 41:\t/* L1', CASE_42 % '{ extern void udelay(unsigned long); udelay(1); }'),
    ('thirteenth exported routine', C, 'void mocha_gpu_poke(unsigned int op)\n',
     'void mocha_gpu_extra(void)\n{\n\tMGP_REG(0x57000200) = 0xc0010020;\n}\n\nvoid mocha_gpu_poke(unsigned int op)\n'),
]


REFUSE = ('objects', 'linked_checks', 'sweep', 'coverage')                   # the layers of which one must refuse a control
# Routines that do not set a stage or a phase, and the stages and phases, added up, of the scenarios that end in them.
NEAR = dict(mgp_vco={12}, mgp_stores={15}, mgp_flush={17}, mgp_poll={17, 18}, mgp_flagged={19, 20}, mgp_four={20})


def nearest_first(texts, entry, cases):
    """The numbers of all scenarios in the order in which they are tried on a change: the first, those that end where the change is,
    those that go through to the end, the others, and last what takes ten thousand loads elsewhere. Only the time depends on this order,
    and which scenario the receipt names. cases: what the replay said about the unchanged probe."""
    _, name, old, _ = entry
    before, _, after = texts[name].partition(old)
    routine = re.findall(r'^static noinline \w+ (\w+)\(', before + old, re.M)[-1:]
    inside = before[before.rindex('\nstatic noinline'):] + old if routine else ''
    marks = dict(re.findall(r'v\[MGP_(STAGE|PHASE)\] = (\d+);', inside))                        # the last of each
    following = re.search(r'v\[MGP_(STAGE|PHASE)\] = (\d+);', after.partition('\n}\n')[0])
    places = {int(marks.get('STAGE', 8)) + int(marks.get('PHASE', 0))} if marks else NEAR.get(*routine, set()) if routine else set()
    if following and routine:
        places.add(int(following[2]) + 8 * (following[1] == 'PHASE'))
    ends = [c['stage'] + c['phase'] for c in cases]
    far = [min((abs(end - place) for place in places), default=0) for end in ends]
    rank = [d and (1 if end == max(ends) else d + 1) for d, end in zip(far, ends)]
    return sorted(range(len(cases)), key=lambda n: (n > 0, rank[n] > 0 and cases[n]['gpu_loads'] > 9999, rank[n], n))


def replay_changed(image, nm, seen, texts, entry, order):
    """The replay of a changed source: the first scenario as it is, the others without the two loops over the block unless the change is
    in the part of gpu-memory.c that is about the block. A mutation counts as rejected only if one of these scenarios rejects it."""
    _, name, old, _ = entry
    replay.replay_all(image, nm, seen, order[:1])
    replay.replay_all(image, nm, seen, order[1:], loops=name == C and texts[C].index(old) > texts[C].index(' mgp_want('))


def relink_one(work, inputs, wrappers, texts, tag, kind, entry, layers, order):
    """Relink one changed source and run the layers on it, up to the first that refuses it. Runs in a worker process; every file it makes
    carries the tag."""
    label, name, old, new = entry
    verdict, seen = {kind: label, 'file': name}, set() if 'coverage' in layers else None
    image = work / (tag + '.bin')
    others = sorted(set(range(len(replay.SCENARIOS))) - set(order))
    checks = dict(replay=lambda: replay_changed(image, nm, seen, texts, entry, order),       # with seen: what executes, for coverage
                  linked_checks=lambda: linked_checks(work, sym, tag), sweep=lambda: replay.sweep(image, nm, seen),
                  other_scenarios=lambda: replay.replay_all(image, nm, seen, others, loops=False),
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
                break
    finally:
        for leftover in work.glob(tag + '.*'):
            leftover.unlink()
        shutil.rmtree(work / ('stage-' + tag), ignore_errors=True)
    return verdict


def relinks(work, inputs, wrappers, texts, jobs, cases, enough):
    """(mutations, controls). The replay alone must reject a mutation. A control passes the replay of the scenarios in enough, which
    execute every instruction of the unchanged probe, and another layer must refuse it. Before the coverage may refuse one, all other
    scenarios have run on it and passed."""
    mutations = MUTATIONS + generated(texts)
    for label, name, old, new in mutations + CONTROLS:
        require(texts[name].count(old) == 1 and new != old, f'{texts[name].count(old)} anchors: {label}')
    require(len({m[0] for m in mutations + CONTROLS}) == len(mutations + CONTROLS), 'two entries share a name')
    todo = [(f'mut{i}', 'mutation', m, ('replay',)) for i, m in enumerate(mutations)] + \
           [(f'ctl{i}', 'control', c, ('replay', *REFUSE[1:3], 'other_scenarios', REFUSE[3])) for i, c in enumerate(CONTROLS)]
    with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context('fork')) as pool:
        runs = [pool.submit(relink_one, work, inputs, wrappers, texts, *t, enough if t[1] == 'control' else nearest_first(texts, t[2], cases))
                for t in reversed(todo)]                                                                 # the controls take the longest
        out = [f.result() for f in reversed(runs)]
    done, controls = out[:len(mutations)], out[len(mutations):]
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
    'Everything up to the store F16 ran on the board on 2026-12-23 (../gpu-fifo-enable), the power-on and restore parts five times; '
    'the start state was restored each time. That does not show that it always is.',
    'The ten stores that open and close the way to the memory and the window are new on this board. The block of RAM was tested there '
    'by the CPU, never by the GPU. The register stores and the table words are what the stock code gives when it is run from the '
    'words read on this tablet, without an SMMU (stock_sequence.py). The replay shows that only these can be stored, only after the '
    'gates and in the stock order, with the stock waits. What the hardware does with them was not verified.',
    'The model translates a window address by my reading of the page table format, which nouveau v4.9 and the GV100 manual share as '
    'far as README.md says. Its L2, its caches and its faults are simplified; the words of the units between the GPU and the memory are '
    'invented. Every row of the criteria table has scenarios, except the two that only the board can show: that the tablet restarts by '
    'itself or the screen breaks up, and that an access never returns.',
    'That the GPU reaches physical addresses without an SMMU mapping is what the run is to show. The replay cannot show it.',
    'What stands in the window test besides the five accesses of the stock self-test is this project\'s own: the four words read first, '
    'the four words changed and put back, the flushes in between.',
    'Unlike the stock code the probe loads most registers after it stores to them, stops at an error word, gives up when an invalidation '
    'does not end, waits for sel_vco, and does not enable the interrupts of the GPU towards the CPU.',
    'Unicorn has no caches and no write buffers. That the CPU sees the memory itself rests on the cache setting of the firmware '
    '(cache_setting) and on the dsb instructions (barriers), not on the replay.',
    'The error record of the memory controller is read and never cleared: it keeps the first error until someone clears it.',
    'The GPU rail voltage is the regulator setting (nominal 1.10 V), not a measurement; the clock is that of '
    '../gpu-clock-init, whose voltage.py compares that setting with the stock voltage table.',
    'Waits are counted by the model as requested, not measured. The two time words are the firmware timer.',
    'GK20A state is not undone register by register: the restore clamps, resets and switches the rail off.',
]


def replay_part(image, nm, numbers):
    """What the replay says about these scenarios, and which instructions each of them was the first of these to execute."""
    linked, seen, told, new = replay.Linked(image, nm), set(), {}, {}
    for n in numbers:
        had, sc = set(seen), replay.SCENARIOS[n]
        told[n] = replay.check(replay.Run(linked, sc, seen).go(), sc)
        new[n] = seen - had
    return told, new


def few(new):
    """The first scenario and a few others that execute whatever any scenario does. new: {number: instructions}."""
    chosen, left = [0], set().union(*new.values()) - new[0]
    while left:
        chosen.append(max(new, key=lambda n: (len(new[n] & left), -n)))
        left -= new[chosen[-1]]
    return chosen


def replays(work, sym, nm, jobs):
    """(scenarios in their order, a few that execute as much as all, sweep calls, instructions covered, other checks) of firmware.bin,
    side by side. The parts are the same for any number of jobs."""
    image, told, new, seen = work / 'firmware.bin', {}, {}, set()
    parts, rounds = [range(k, len(replay.SCENARIOS), 40) for k in range(40)], range(ROUNDS + len(ENDLESS))
    (work / 'stock').mkdir()
    exe = stock_sequence.compile_all(work / 'stock', stock_sequence.load_sources())['physical']
    with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context('fork')) as pool:
        own = pool.submit(replay.selftest)
        runs = [pool.submit(replay_part, image, nm, part) for part in parts]
        stock = [pool.submit(against_stock, exe, image, nm, rounds[k::2 * jobs]) for k in range(2 * jobs)]
        calls = replay.sweep(image, nm, seen)
        for done in runs:
            for out, part in zip((told, new), done.result()):
                out.update(part)
        seen |= set().union(*new.values())
        stores, tables, words, limits = zip(*(done.result() for done in stock))
        compared = dict(rounds=ROUNDS, stores=sum(stores), values_that_depend_on_the_register=len(set().union(*words)),
                        table_words_compared=sum(tables), loads_before_giving_up={k: v for part in limits for k, v in sorted(part.items())})
        checks = dict(own.result(), against_stock=compared, cache_setting=cache_setting(image, nm))
    require(told.keys() == new.keys() == set(range(len(replay.SCENARIOS))), 'a scenario did not run')
    require(compared['loads_before_giving_up'].keys() == {wait for wait, *_ in ENDLESS}, 'a wait was not compared')
    compared['loads_before_giving_up'] = {wait: compared['loads_before_giving_up'][wait] for wait, *_ in ENDLESS}
    return [told[n] for n in sorted(told)], few(new), calls, coverage(work, sym, 'firmware', seen), checks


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
    cases, enough, calls, executed, checks = replays(work, sym, nm, jobs)
    names = ('_start', 'diagnostic_media', '__wrap_main_loop', 'mocha_gpu_memory_probe', *SOC, *replay.STUBS, 'do_bootefi_exec')
    references = [p for p in sorted((HERE / 'reference').rglob('*')) if p.is_file()]
    result = dict(
        format='mocha-gpu-memory-path-1',
        scope='Offline link and replay of a GK20A probe that writes power state, the priv ring reset, the first clock setting, the '
              'stock FIFO reset and enable, the stock setup of the way to the memory, and one block of RAM; no image, no device.',
        physical_boot=False, image_packed=False, physical_values=None,
        sources={str(p.relative_to(ROOT)): sha(p) for p in dict.fromkeys(
                 (Path(__file__).resolve(), SOC_SIDE, OBSERVER, HERE / 'replay.py', HERE / 'stock_sequence.py', stock_sequence.DATA,
                  mp.LAUNCH, *SCRIPTS, replay.BEFORE / 'stock-sequence.json', replay.FIELD_BEFORE, stock_sequence.IDLE_FIELD,
                  TRIAD / 'gpu-power-on/reference/palmas-regulator.c', TRIAD / 'gpu-clock-init/voltage.py',
                  TRIAD / 'gpu-idle-state/reference/clk_gk20a.c', stock_sequence.TREE, stock_sequence.UBOOT_CONFIG,
                  *before.SOURCES, *stock_sequence.SOURCES, *references))},
        stock=stock,
        link=dict(control_inputs=len(inputs), inputs=len(staged), replaced=['diagnostic.o'], added=['gpu-memory.o'],
                  control_raw_sha256=mp.RAW_HASH, raw_sha256=sha(work / 'firmware.bin'),
                  map_sha256=hashlib.sha256(nm.encode()).hexdigest(), **objects),
        symbols={k: hex(sym[k]) for k in names},
        linked_calls=chain, probe_callees=callees, soc_opcodes=soc_ops, soc_literals=literals,
        replay=cases, **checks, sweep_calls=calls, instructions_all_executed=executed,
        executed_by_scenarios=dict(all_of_them=len(cases), a_few_that_execute_as_much=len(enough)))
    quick = quick_inputs(work, inputs, wrappers, texts, nm)
    for big in (*work.glob('control.*'), *work.glob('firmware.*'), work / 'media.o'):        # the relinks do not need them
        big.unlink()
    result['mutations'], result['controls'] = relinks(work, quick, wrappers, texts, jobs, cases, enough) if mutate else ([], [])
    return dict(result, limits=LIMITS)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--no-mutations', action='store_true')
    ap.add_argument('--jobs', type=int, default=8, help='relinks at the same time')
    ap.add_argument('--scratch', default='/var/tmp', help='where the temporary files go; /dev/shm is much faster if 3 GB of memory are free')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-memory-', dir=args.scratch) as tmp, \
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
