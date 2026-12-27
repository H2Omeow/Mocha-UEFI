#!/usr/bin/python3 -B
"""Offline link of the GK20A FIFO probe (../gpu-clock-init plus the stock FIFO reset and enable). Never packs a boot image or media.

Starts from the identity control link that ../cpu-mp-field reproduces byte for
byte and makes the two changes ../gpu-board-facts made: the launcher is
recompiled so that observe.h runs right before do_bootefi_exec, and one object,
gpu-fifo.o, is added right after it. Then:
  - stock checks: stock_sequence.py runs the stock code again and gives exactly
    stock-sequence.json; every GK20A offset of replay.py is that of the stock header;
  - against the stock code: the linked probe and the compiled stock C code, from the same
    random register contents, make the same stores of this step with no shorter wait;
  - object checks: gpu-fifo.o has no imports and exports its five routines only;
  - link checks: only the launcher is replaced and gpu-fifo.o added; every
    other input is the control's; no AP component or MP query;
  - linked checks: the Windows dispatch reaches the probe once; the probe calls
    only puts, printf, video_sync_all, udelay, timer_get_us,
    i2c_get_chip_for_busnum, dm_i2c_reg_read, dm_i2c_reg_write and the five
    gpu-fifo.c routines, with no indirect call; gpu-fifo.c calls nothing and
    uses only the plain instructions in ALLOWED; its literals are in LITERALS;
    the physical block write and erase stubs still return 0;
  - replay.py runs the linked probe in Unicorn against its board model;
  - replay.sweep() runs each gpu-fifo.c routine alone with every small argument:
    the literals above only bound the page, this shows the exact addresses;
  - coverage: every instruction of the probe executed in a scenario or the sweep;
  - mutations of gpu-fifo.c and observe.h, each relinked, must fail the replay;
  - controls: additions that the scenarios never reach, which the replay cannot
    see. Each must be refused by one of the other layers.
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

SCRIPTS = {TRIAD / 'cpu-mp-field/build.py': '9d45b0e58b1ba4656a10392e789d6d8fd7e6144ab1734d2c38adacdf1edf13c3'}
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

RECEIPT = HERE / 'receipt.json'
SOC_SIDE, OBSERVER = HERE / 'gpu-fifo.c', HERE / 'observe.h'
SOC_FLAGS = ('-march=armv7-a', '-marm', '-mabi=aapcs', '-mfloat-abi=soft', '-ffixed-r9', '-fno-pie',
             '-fno-pic', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables', '-fno-jump-tables',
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
            # the stores of this step
            0x57009000, 0x57002000, 0x57040000, 0xc0210120, 0x800186a0, 0x7fffffff, 0x80000000, 0xfffffeff, 0xffffffff,
            0xc0000000, 0x3fffffff}
# Everything gpu-fifo.c may be made of, with any condition: no call, no byte or multiple store, no coprocessor or barrier.
ALLOWED = re.compile(r'(add|and|b|bic|bx|cmp|ldr|mov|movt|movw|mvn|orr|str|sub)(eq|ne|cs|cc|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)?')
MARKERS = (b'begin schema=gpu-fifo/1\n\0', b'\npower: 1 hold\0', b' 4 rail\0', b' 8 BOOT_0\0', b'\nrestoring\0',
           b'\nring: state differs, GPU not written\0', b'\npll: state differs, PLL not written\0',
           b'\npll: not used, clock left on bypass\0', b'\npll: sel_vco does not read 1, FIFO not written\0',
           b'\nfifo: state differs, FIFO not written\0', b'\nfifo: not as expected, F3-F16 not written\0',
           b'\nfifo: error word, stores stopped\0', b'\nfifo: S1-S3 PFIFO shut down\0', b'\npll: off\0',
           b'w %08x %08x %08x %08x %08x %08x\n\0', b'end sum=%08x\n\0',
           b'Mocha R7 | not continuing | hold POWER to switch off\n\0')


def stock_checks():
    """What replay.py takes for the stock code is what the stock code does, and its offsets are those of the stock headers."""
    rows, name = stock_sequence.fresh()
    require(stock_sequence.DATA.read_text() == stock_sequence.as_json(rows, name), 'stock-sequence.json is not what the stock code does')
    tree = json.loads(stock_sequence.TREE.read_text())['files']
    bus = stock_sequence.IDLE / 'hw_bus_gk20a.h'                      # the one header stock_sequence.py does not use
    data = bus.read_bytes()
    require(tree[bus.name]['blob'] == hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest(), 'hw_bus_gk20a.h is not the stock file')
    headers = data.decode() + ''.join(t for n, t in stock_sequence.load_sources().items() if n.startswith('hw_'))
    offsets = {n: (int(base, 16), int(stride or 0)) for n, base, stride in re.findall(
        r'static inline u32 (\w+)_r\((?:void|u32 i)\)\s*\{\s*return (0x[0-9a-f]+)U?(?: \+ i\*(\d+))?;', headers)}
    for short, off, full, index in replay.REGS:
        base, stride = offsets[full]
        require((index is None) == (stride == 0) and base + (index or 0) * stride == off, f'{short} is not at {off:06x} in the stock header')
    units = stock_sequence.constants(dict(hw_=headers), *('mc_enable_%s_enabled_f' % u for u in ('pfb', 'l2', 'xbar', 'hub')))
    require(sum(units) == replay.MEMORY_PATH, 'memory path bits')
    return dict(stock_accesses=len(rows), stock_stores=len(replay.FIFO), offsets_from_stock_headers=len(replay.REGS))


def against_stock(work, image, nm, rounds=60):
    """The linked probe and the stock C code from the same random register contents: the same stores, and no wait shorter.
    Neither the reference in replay.py nor stock-sequence.json has a part in this."""
    linked, pick = replay.Linked(image, nm), random.Random(rounds)
    folder = work / 'stock'
    folder.mkdir()
    exe = stock_sequence.build(folder, stock_sequence.load_sources())
    names = [replay.NAME[off] for _, off, _, _ in replay.FIFO_ON[3:]] + ['timer_pri_timeout']
    stores, derived = 0, set()
    for _ in range(rounds):
        words = {n: next(w for w in iter(lambda: pick.getrandbits(32), None) if not replay.error_word(w)) for n in names}
        words['mc_enable_pb'] = pick.getrandbits(1)
        run = replay.Run(linked, dict(name='random words', words=words)).go()
        require(not run.faults and not run.b.problems, f'random words: {run.faults or run.b.problems[:3]}')
        log = run.b.log
        first = next(i for i, e in enumerate(log) if e[:2] == ('gw', replay.OFF['timer_pri_timeout']))
        last = next(i for i, e in enumerate(log) if i > first and e == ('gw', replay.OFF['sel_vco'], 0))
        ours = [('W', *e[1:]) if e[0] == 'gw' else ('D', e[1]) for e in log[first:last] if e[0] in ('gw', 'd')]
        regs = {**stock_sequence.READ, **{off: words[n] for off, n in stock_sequence.UNKNOWN.items()}}
        stock = [e[1:] if e[1] == 'W' else ('D', e[2]) for e in stock_sequence.run(exe, regs, 'timeout', 'fifo', 'suspend') if e[1] != 'R']
        made, wanted = ([(e[1:], sum(x[1] for x in seq[prev + 1:i])) for prev, i, e in store_steps(seq)] for seq in (ours, stock))
        require([m[0] for m in made] == [w[0] for w in wanted], f'not the stock stores: {made}, {wanted}')
        require(all(m[1] >= w[1] for m, w in zip(made, wanted)), f'a wait is shorter than in the stock code: {made}, {wanted}')
        stores += len(made)
        derived |= {value for (off, value), _ in made if off in stock_sequence.UNKNOWN}
    return dict(rounds=rounds, stores=stores, values_that_depend_on_the_register=len(derived - {0xffffffff}))


def store_steps(seq):
    """(index of the store before, index, store) for every store of a list of stores and waits."""
    prev = -1
    for i, e in enumerate(seq):
        if e[0] == 'W':
            yield prev, i, e
            prev = i


def insert_observer(work, inputs, texts, tag):
    stage = work / tag
    stage.mkdir()
    pristine = mp.LAUNCH.read_text()
    header = '#include <mmc.h>\n#endif'
    call = '\tvideo_sync_all();\n\tstatus = do_bootefi_exec(image, NULL);'
    require(pristine.count(header) == pristine.count(call) == 1, 'launcher insertion points changed')
    launcher = stage / 'sd_diagnostic.c'
    launcher.write_text(pristine.replace(header, '#include <mmc.h>\n#include "observe.h"\n#endif')
                        .replace(call, call.replace('\n\tstatus', '\n\tmocha_gpu_fifo_probe();\n\tstatus')))
    for name, text in texts.items():
        (stage / name).write_text(text)
    link = list(inputs)
    obj = stage / 'diagnostic-observer.o'
    fw.compile_object(mp.RECIPE, launcher, obj, ('-DMOCHA_SD_BOARD_PE', '-Werror'))
    fw.replace(link, work / 'diagnostic.o', obj)
    soc = stage / 'gpu-fifo.o'
    fw.compile_object(mp.RECIPE, stage / 'gpu-fifo.c', soc, SOC_FLAGS)
    require(not run([pfx + 'nm', '-u', soc]).strip(), 'gpu-fifo.o depends on an external routine')
    require(sorted(run([pfx + 'nm', '--defined-only', '-g', soc]).split()[2::3]) == sorted(SOC),
            'gpu-fifo.o must export its five routines only')
    at = link.index(str(obj))
    link.insert(at + 1, str(soc))
    require(link[:at] == inputs[:at] and link[at + 2:] == inputs[at + 1:] and
            inputs[at] == str(work / 'diagnostic.o') and len(link) == len(inputs) + 1,
            'more than one replaced launcher and one added object')
    require(not any(re.search(r'(ap_entry|parking_v1|resident|tegra124_late|query)[.]o$', x) for x in link),
            'AP component or MP query in the link')
    return link, dict(staged_launcher_sha256=sha(launcher), launcher_object_sha256=sha(obj),
                      soc_object_sha256=sha(soc))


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
    chain = sequence('__wrap_main_loop', (*mp.SOURCE_CHAIN[:-1], 'video_sync_all', 'mocha_gpu_fifo_probe'))
    targets = [t for _, _, t in branches('__wrap_main_loop')]
    require(targets.count('mocha_gpu_fifo_probe') == 1 and targets.count('do_bootefi_exec') <= 1, 'ambiguous dispatch')
    locals_ = probe_functions(sym)
    callees = []
    for fn in locals_:
        text = dis(fn)
        callees += [t for _, _, t in branches(fn) if t not in locals_]
        require(not re.search(r'\t(blx\w*\s+r|bx\w*\s+(?!lr\b)|\w+\s+pc,)', text), 'indirect branch in ' + fn)
        require(fn != 'mocha_gpu_fifo_probe' or not re.search(r'\t(ldm|pop)\w*\s+[^\n]*pc|\tbx', text), 'the probe can return')
    require(set(callees) == set(OBSERVER_CALLS), f'probe calls {sorted(set(callees))}')
    ops, literals = [], set()
    for fn in SOC:
        text = dis(fn)
        require(not branches(fn), fn + ' branches out')
        ops += re.findall(r'^\s*[\da-f]+:\s+[\da-f]{8}\s+(\w+)', text, re.M)
        literals |= {int(w, 16) for w in re.findall(r'^\s*[\da-f]+:\s+([\da-f]{8})\s+[.]word', text, re.M)}
        immediate = lambda op: {int(w) & 0xffffffff for w in re.findall(r'\t%s\w*\s+r\d+, #(-?\d+)' % op, text)}
        require(not immediate('movt'), 'a literal split over movw and movt')         # the check below would not see it whole
        literals |= immediate('mov') | {~w & 0xffffffff for w in immediate('mvn')}
    odd = sorted(op for op in set(ops) if not ALLOWED.fullmatch(op))
    require(ops and not odd, f'gpu-fifo.c uses {odd}')
    require('mgp_word_at' in sym, 'the offset table has no symbol')
    wide = {v for v in literals if v > 0xffff} - {sym['mgp_word_at']}                # the table's own address
    require(wide <= LITERALS, f'gpu-fifo.c literal outside the designed set: {sorted(map(hex, wide - LITERALS))}')
    return chain, sorted(set(callees)), sorted(set(ops)), sorted('%08x' % v for v in wide) + ['&mgp_word_at']


def coverage(work, sym, name, seen):
    """Every instruction of the probe and of gpu-fifo.c is in seen: it executed, condition true, at least once."""
    total, missed = 0, []
    for fn in (*probe_functions(sym), *SOC):
        text = run([pfx + 'objdump', '--disassemble=' + fn, work / (name + '.elf')])
        rows = [int(a, 16) for a, rest in re.findall(r'^\s*([\da-f]+):\s+[\da-f]{8}\s+(\S+)', text, re.M) if rest != '.word']
        require(rows, 'no code for ' + fn)
        total += len(rows)
        missed += [f'{fn}+{a - sym[fn]:#x}' for a in rows if a not in seen]
    require(not missed, f'never executed: {missed}')
    return total


def link(work, inputs, wrappers, texts, tag, how=fw.link):
    staged, objects = insert_observer(work, inputs, texts, 'stage-' + tag)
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

C, H = 'gpu-fifo.c', 'observe.h'


def generated(texts):
    """The same few mistakes for every store of this step and for every line of text."""
    out = []
    body = texts[C][texts[C].index('void mocha_gpu_poke('):]
    for op, label in enumerate(replay.LABELS, 13):
        found = re.findall(r'\tcase %d:\t/\* %s [^\n]*\n\t\tMGP_REG\(0x57([0-9a-f]{6})\) = ([^\n;]+);\n' % (op, label), body)
        require(len(found) == 1, f'{label} is not store {op}')
        at, value = found[0]
        case = re.search(r'\tcase %d:[^\n]*\n[^\n]*\n' % op, body)[0]
        fixed = re.fullmatch(r'(?:0x)?[0-9a-f]+', value)
        out += [(f'{label}: the next word is written', C, case, case.replace(f'MGP_REG(0x57{at}) =', f'MGP_REG(0x57{int(at, 16) + 4:06x}) =')),
                (f'{label}: one bit differs', C, case, case.replace(f'= {value};', f'= {int(value, 0) ^ 0x100:#x};' if fixed else f'= ({value}) ^ 0x100;')),
                (f'{label}: not written', C, case, case.replace(f'MGP_REG(0x57{at}) = {value};', ';'))]
    for text in re.findall(r'mgp_say\("((?:[^"\\]|\\.)*)"\);', texts[H]):
        out.append((f'not on the screen before it runs: {text}', H, f'mgp_say("{text}");', f'puts("{text}");'))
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
    ('table: PBDMA map of PBDMA 1', C, '\t0x002390,\t\t/* 26 ', '\t0x002394,\t\t/* 26 '),
    ('table: runlist of engine 1', C, '\t0x002284,\t\t/* 25 ', '\t0x00228c,\t\t/* 25 '),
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
    ('F2 also switches on the memory path', C, '= 0xc0210120;', '= 0xe031012c;'),
    ('F2 also switches on the graphics engine', C, '= 0xc0210120;', '= 0xc0211120;'),
    ('F2 without CE2', C, '= 0xc0210120;', '= 0xc0010120;'),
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
    ('stores after the restore', H, '\tmocha_gpu_put(1);\n\nshow:', '\tmocha_gpu_put(1);\n\tmocha_gpu_poke(0);\n\nshow:'),
    ('restored flag ignores the registers', H,
     '\tfor (i = 0; i < 6; ++i)\n\t\tif (v[MGP_E + i] != v[MGP_S + i])\n\t\t\tr = 0;\n', ''),
    ('restored flag ignores the PMIC bytes', H,
     '\tfor (i = 6; i < 9; ++i)\n\t\tif (v[MGP_E + i] != v[MGP_S + 1 + i])\n\t\t\tr = 0;\n', ''),
    ('checksum skips the BOOT_0 word', H, '\tfor (i = 0; i < MGP_VALUES; ++i)\n\t\tsum',
     '\tfor (i = 0; i < MGP_VALUES; ++i)\n\t\tif (i != MGP_BOOT0)\n\t\t\tsum'),
    ('last word row not shown', H, 'for (i = MGP_W; i < MGP_VALUES; i += 6)', 'for (i = MGP_W; i < MGP_VALUES - 6; i += 6)'),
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
    ('number of sel_vco loads not recorded', H, '\tdst[0] = i;', '\tdst[0] = 0;'),
    ('last sel_vco word not recorded', H, '\tdst[1] = now;', '\tdst[1] = want;'),
    # ---- F3..F16
    ('a register that reads as an error is written', H, '\t\tif (v[MGP_F + 2 * i] >> 20 == 0xbad)\n\t\t\treturn 0;\n', ''),
    ('only badfxxxx taken for an error', H, 'if (v[MGP_F + 2 * i] >> 20 == 0xbad)', 'if (v[MGP_F + 2 * i] >> 16 == 0xbadf)'),
    ('error noticed only after the store', H,
     '\t\tif (v[MGP_F + 2 * i] >> 20 == 0xbad)\n\t\t\treturn 0;\n\t\tmocha_gpu_poke(16 + i);\n',
     '\t\tmocha_gpu_poke(16 + i);\n\t\tif (v[MGP_F + 2 * i] >> 20 == 0xbad)\n\t\t\treturn 0;\n'),
    ('goes on with the next register after an error', H, '== 0xbad)\n\t\t\treturn 0;\n', '== 0xbad)\n\t\t\tcontinue;\n'),
    ('stores shifted by one', H, 'mocha_gpu_poke(16 + i);', 'mocha_gpu_poke(17 + i);'),
    ('found word read from the next register', H, 'v[MGP_F + 2 * i] = mocha_gpu_word(30 + i);', 'v[MGP_F + 2 * i] = mocha_gpu_word(31 + i);'),
    ('read-back from the next register', H, 'v[MGP_F + 2 * i + 1] = mocha_gpu_word(30 + i);', 'v[MGP_F + 2 * i + 1] = mocha_gpu_word(31 + i);'),
    ('found word loaded after the store', H,
     '\t\tmocha_gpu_poke(16 + i);\n\t\tv[MGP_F + 2 * i + 1] = mocha_gpu_word(30 + i);\n',
     '\t\tmocha_gpu_poke(16 + i);\n\t\tv[MGP_F + 2 * i] = mocha_gpu_word(30 + i);\n\t\tv[MGP_F + 2 * i + 1] = v[MGP_F + 2 * i];\n'),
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
    ('no wait between ring off and on', H, '\tv[MGP_WR + 1] = mocha_gpu_word(0);\n\tudelay(20);\n', '\tv[MGP_WR + 1] = mocha_gpu_word(0);\n'),
    ('no wait after ring on', H, '\tv[MGP_WR + 2] = mocha_gpu_word(0);\n\tudelay(20);\n', '\tv[MGP_WR + 2] = mocha_gpu_word(0);\n'),
    ('ring command before the ring is enabled again', H,
     '\tmocha_gpu_poke(1);\n\tv[MGP_WR + 1] = mocha_gpu_word(0);', '\tmocha_gpu_poke(1);\n\tmocha_gpu_poke(3);\n\tv[MGP_WR + 1] = mocha_gpu_word(0);'),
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
    ('PFIFO registers read before PFIFO is on', H, '\tmocha_gpu_poke(14);\n', '\tmgp_read(v + MGP_LOOK + 4, 25, 27);\n\tmocha_gpu_poke(14);\n'),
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
    ('F7-F11 although F3-F6 stopped', H, '\tif (i) {\n\t\tmgp_say("\\nfifo: F7', '\tif (i >= 0) {\n\t\tmgp_say("\\nfifo: F7'),
    ('F12-F16 although F7-F11 stopped', H, '\tif (i) {\n\t\tmgp_say("\\nfifo: F12', '\tif (i >= 0) {\n\t\tmgp_say("\\nfifo: F12'),
    ('stopped stores reported as complete', H, '\tif (i)\n\t\tv[MGP_PHASE] = 8;\n\telse\n', '\tv[MGP_PHASE] = 8;\n\tif (!i)\n'),
    ('stopped stores not told on the screen', H, '\telse\n\t\tputs("\\nfifo: error word, stores stopped");\n', ''),
    ('a flag left out of the first reading', H, 'mgp_read(v + MGP_AFTER + 4, 17, 26);', 'mgp_read(v + MGP_AFTER + 4, 17, 25);'),
    ('no wait before the second reading of the flags', H, '\tudelay(10000);\n', ''),
    ('short wait before the second reading of the flags', H, '\tudelay(10000);\n', '\tudelay(9999);\n'),
    ('flags read once and shown twice', H, '\tudelay(10000);\n\tmgp_read(v + MGP_AFTER + 13, 17, 26);\n',
     '\tudelay(10000);\n\tfor (i = 0; i < 9; ++i)\n\t\tv[MGP_AFTER + 13 + i] = v[MGP_AFTER + 4 + i];\n'),
    ('S1 left out', H, '\tmocha_gpu_poke(30);\n', ''),
    ('S2 left out', H, '\tmocha_gpu_poke(31);\n', ''),
    ('S3 left out', H, '\tmocha_gpu_poke(32);\n', ''),
    ('S2 before S1', H, '\tmocha_gpu_poke(30);\n\tmocha_gpu_poke(31);\n', '\tmocha_gpu_poke(31);\n\tmocha_gpu_poke(30);\n'),
    ('S2 read back from the wrong word', H, 'v[MGP_S2] = mocha_gpu_word(32);', 'v[MGP_S2] = mocha_gpu_word(33);'),
    ('FIFO shut down before the last reading', H, '\tudelay(10000);\n', '\tudelay(10000);\n\tmocha_gpu_poke(30);\n'),
    ('PLL off before the FIFO is shut down', H, '\tmocha_gpu_poke(30);\n', '\tmocha_gpu_poke(6);\n\tmocha_gpu_poke(8);\n\tmocha_gpu_poke(30);\n'),
    # ---- switching the PLL off
    ('clock not put back on bypass at the end', H, '\tmocha_gpu_poke(6);\n\t(void)mgp_vco', '\t(void)mgp_vco'),
    ('sel_vco not waited for at the end', H, '\t(void)mgp_vco(v + MGP_OFF, 0);\n', '\tv[MGP_OFF] = 0;\n\tv[MGP_OFF + 1] = mocha_gpu_word(2);\n'),
    ('PLL left enabled at the end', H, '\tmocha_gpu_poke(8);\n\tv[MGP_OFF + 2]', '\tv[MGP_OFF + 2]'),
    ('PLL disabled while it drives the clock', H, '\tmocha_gpu_poke(6);\n\t(void)mgp_vco(v + MGP_OFF, 0);\n\tmocha_gpu_poke(8);\n',
     '\tmocha_gpu_poke(8);\n\tmocha_gpu_poke(6);\n\t(void)mgp_vco(v + MGP_OFF, 0);\n'),
    ('time with the PLL on not recorded', H, 'v[MGP_PLL_US] = timer_get_us() - pll_at;', 'v[MGP_PLL_US] = 0;'),
]
PHASES = [('ring', 1), ('pll', 2), ('pll', 3), ('pll', 4), ('fifo', 5), ('fifo', 6), ('fifo', 7), ('fifo', 8)]
MUTATIONS += [(f'phase {n} not recorded', H, f'v[MGP_PHASE] = {n};', ';') for _, n in PHASES]

# Additions on paths no scenario takes: the replay passes them all, so each shows that another layer works.
LAST = '\tmgp_say("\\npll: off");\n'
UNREACHED = '\tif (v[MGP_PHASE] == 77)\n\t\t%s;\n' + LAST
CASE_33 = '\tcase 33: %s break;\n\tcase 32:\t/* S3'
CONTROLS = [
    ('call to another firmware routine', H, LAST, UNREACHED % 'run_command("version", 0)'),
    ('indirect call', H, LAST, UNREACHED % '((void (*)(void))v[5])()'),
    ('one more designed store', H, LAST, UNREACHED % 'mocha_gpu_poke(9)'),
    ('direct store in observe.h', H, LAST, UNREACHED % '*(volatile u32 *)0x57002270 = 1'),
    ('store to another GK20A page', C, '\tcase 32:\t/* S3', CASE_33 % 'MGP_REG(0x57100c80) = 1;'),
    ('store to another word of a known GK20A page', C, '\tcase 32:\t/* S3', CASE_33 % 'MGP_REG(0x57002270) = 1;'),
    ('store to another word of a known SoC page', C, '\tcase 32:\t/* S3', CASE_33 % 'MGP_REG(0x60006008) = 1;'),
    ('byte store', C, '\tcase 32:\t/* S3', CASE_33 % '*(volatile unsigned char *)0x57000200 = 1;'),
    ('barrier instruction', C, '\tcase 32:\t/* S3', CASE_33 % '__asm__ volatile("dsb sy");'),
    ('call out of gpu-fifo.c', C, '\tcase 32:\t/* S3', CASE_33 % '{ extern void udelay(unsigned long); udelay(1); }'),
    ('sixth exported routine', C, 'void mocha_gpu_poke(unsigned int op)\n',
     'void mocha_gpu_extra(void)\n{\n\tMGP_REG(0x57000200) = 0xc0010020;\n}\n\nvoid mocha_gpu_poke(unsigned int op)\n'),
]


def relink_one(work, inputs, wrappers, texts, tag, kind, entry, layers):
    """Relink one changed source and run the layers on it. Runs in a worker process; every file it makes carries the tag."""
    label, name, old, new = entry
    verdict, seen = {kind: label, 'file': name}, set() if 'coverage' in layers else None
    image = work / (tag + '.bin')
    checks = dict(replay=lambda: replay.replay_all(image, nm, seen), linked_checks=lambda: linked_checks(work, sym, tag),
                  sweep=lambda: replay.sweep(image, nm, seen), coverage=lambda: coverage(work, sym, tag, seen))
    try:
        try:
            _, _, sym, nm = link(work, inputs, wrappers, dict(texts, **{name: texts[name].replace(old, new)}), tag, quick_link)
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
    finally:
        for leftover in work.glob(tag + '.*'):
            leftover.unlink()
        shutil.rmtree(work / ('stage-' + tag), ignore_errors=True)
    return verdict


def relinks(work, inputs, wrappers, texts, jobs):
    """(mutations, controls). The replay alone must reject a mutation; a control passes it and another layer must refuse it."""
    mutations = MUTATIONS + generated(texts)
    for label, name, old, new in mutations + CONTROLS:
        require(texts[name].count(old) == 1 and new != old, f'{texts[name].count(old)} anchors: {label}')
    require(len({m[0] for m in mutations + CONTROLS}) == len(mutations + CONTROLS), 'two entries share a name')
    todo = [(f'mut{i}', 'mutation', m, ('replay', 'linked_checks')) for i, m in enumerate(mutations)] + \
           [(f'ctl{i}', 'control', c, ('replay', 'linked_checks', 'sweep', 'coverage')) for i, c in enumerate(CONTROLS)]
    with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context('fork')) as pool:
        out = [f.result() for f in [pool.submit(relink_one, work, inputs, wrappers, texts, *t) for t in todo]]    # list order
    done, controls = out[:len(mutations)], out[len(mutations):]
    broken = [v for v in out if 'broken' in v or 'mutation' in v and 'objects' in v]
    survivors = [v['mutation'] for v in done if v.get('replay', '') is None]
    missed = [v for v in controls if 'broken' not in v and (v.get('replay') is not None or
              not any(v.get(k) for k in ('objects', 'linked_checks', 'sweep', 'coverage')))]
    if broken or survivors or missed:
        raise SystemExit(f'FAIL: no test, because it does not build: {broken}\nmutations survived the replay: {survivors}\n'
                         f'controls seen by the replay or refused by no layer: {missed}')
    return done, controls


LIMITS = [
    'Host linker, symbol and Unicorn checks only. No boot image was packed. Packing a field image is a '
    'separate step and needs the owner\'s consent, and so does any board run.',
    'The power-on and restore parts ran four times on the board, the priv ring reset twice and the clock setting '
    'once (2026-12-22 and 2026-12-23); the start state was restored each time. That does not show that it always is.',
    'The twenty stores of this step are new on this board. They are what the stock code does when it is run from the '
    'words read on this tablet (stock_sequence.py). The replay shows that only these can be stored, only after three '
    'gates and a first look, in the stock order and with the stock waits. What the hardware does was not verified.',
    'The model\'s FIFO registers are invented: their contents before and after the stores are the question of the run. '
    'Every row of the criteria table has fixtures.',
    'That the GPU does not reach memory in this step is an inference from the stock code and the unit bits, stated in '
    'README.md; the replay only shows that no unit between the GPU and the memory is switched on.',
    'Unlike the stock code the probe loads every register before and after it stores to it, stops at an error word, '
    'waits for sel_vco, and does not enable the interrupts of the GPU towards the CPU.',
    'The GPU rail voltage is the regulator setting (nominal 1.10 V), not a measurement; the clock is that of '
    '../gpu-clock-init, whose voltage.py compares that setting with the stock voltage table.',
    'Waits are counted by the model as requested, not measured. The two time words are the firmware timer.',
    'GK20A state is not undone register by register: the restore clamps, resets and switches the rail off.',
]


def replay_part(image, nm, part):
    seen = set()
    return replay.replay_all(image, nm, seen, part), seen


def replays(work, sym, nm, jobs):
    """(scenarios in their order, sweep calls, instructions covered, other checks) of firmware.bin, side by side."""
    image, parts = work / 'firmware.bin', [slice(k, None, jobs) for k in range(jobs)]
    cases, seen = [None] * len(replay.SCENARIOS), set()
    with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context('fork')) as pool:
        runs = [pool.submit(replay_part, image, nm, part) for part in parts]
        stock, own = pool.submit(against_stock, work, image, nm), pool.submit(replay.selftest)
        calls = replay.sweep(image, nm, seen)
        for part, done in zip(parts, runs):
            cases[part], covered = done.result()
            seen |= covered
        checks = dict(own.result(), against_stock=stock.result())
    require(None not in cases, 'a scenario did not run')
    return cases, calls, coverage(work, sym, 'firmware', seen), checks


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
    cases, calls, executed, checks = replays(work, sym, nm, jobs)
    names = ('_start', 'diagnostic_media', '__wrap_main_loop', 'mocha_gpu_fifo_probe', *SOC, *replay.STUBS, 'do_bootefi_exec')
    idle, ring = TRIAD / 'gpu-idle-state/reference', TRIAD / 'gpu-priv-ring/reference'
    result = dict(
        format='mocha-gpu-fifo-enable-1',
        scope='Offline link and replay of a GK20A probe that writes power state, the priv ring reset, the first clock setting '
              'and the stock FIFO reset and enable; no image, no device.',
        physical_boot=False, image_packed=False, physical_values=None,
        sources={str(p.relative_to(ROOT)): sha(p) for p in
                 (Path(__file__).resolve(), SOC_SIDE, OBSERVER, HERE / 'replay.py', HERE / 'stock_sequence.py', stock_sequence.DATA,
                  mp.LAUNCH, TRIAD / 'cpu-mp-field/build.py', TRIAD / 'gpu-power-on/reference/palmas-regulator.c',
                  TRIAD / 'gpu-clock-init/voltage.py', idle / 'clk_gk20a.c', idle / 'hw_bus_gk20a.h', stock_sequence.TREE,
                  *stock_sequence.SOURCES)},
        stock=stock,
        link=dict(control_inputs=len(inputs), inputs=len(staged), replaced=['diagnostic.o'], added=['gpu-fifo.o'],
                  control_raw_sha256=mp.RAW_HASH, raw_sha256=sha(work / 'firmware.bin'),
                  map_sha256=hashlib.sha256(nm.encode()).hexdigest(), **objects),
        symbols={k: hex(sym[k]) for k in names},
        linked_calls=chain, probe_callees=callees, soc_opcodes=soc_ops, soc_literals=literals,
        replay=cases, **checks, sweep_calls=calls, instructions_all_executed=executed)
    quick = quick_inputs(work, inputs, wrappers, texts, nm)
    for big in (*work.glob('control.*'), *work.glob('firmware.*'), work / 'media.o'):        # the relinks do not need them
        big.unlink()
    result['mutations'], result['controls'] = relinks(work, quick, wrappers, texts, jobs) if mutate else ([], [])
    return dict(result, limits=LIMITS)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--no-mutations', action='store_true')
    ap.add_argument('--jobs', type=int, default=8, help='relinks at the same time')
    ap.add_argument('--scratch', default='/var/tmp', help='where the temporary files go; /dev/shm is much faster if 3 GB of memory are free')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-fifo-', dir=args.scratch) as tmp, \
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
