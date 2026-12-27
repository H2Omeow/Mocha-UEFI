#!/usr/bin/python3 -B
"""Offline link of the GK20A clock probe (../gpu-priv-ring plus the stock first clock setting). Never packs a boot image or media.

Starts from the identity control link that ../cpu-mp-field reproduces byte for
byte and makes the two changes ../gpu-board-facts made: the launcher is
recompiled so that observe.h runs right before do_bootefi_exec, and one object,
gpu-clock.o, is added right after it. Then:
  - object checks: gpu-clock.o has no imports and exports its five routines only;
  - link checks: only the launcher is replaced and gpu-clock.o added; every
    other input is the control's; no AP component or MP query;
  - linked checks: the Windows dispatch reaches the probe once; the probe calls
    only puts, printf, video_sync_all, udelay, timer_get_us,
    i2c_get_chip_for_busnum, dm_i2c_reg_read, dm_i2c_reg_write and the five
    gpu-clock.c routines, with no indirect call; gpu-clock.c calls nothing and
    uses only the plain instructions in ALLOWED; its literals are in LITERALS;
    the physical block write and erase stubs still return 0;
  - replay.py runs the linked probe in Unicorn against its board model;
  - replay.sweep() runs each gpu-clock.c routine alone with every small argument:
    the literals above only bound the page, this shows the exact addresses;
  - coverage: every instruction of the probe executed in a scenario or the sweep;
  - mutations of gpu-clock.c and observe.h, each relinked, must fail the replay;
  - controls: additions that the scenarios never reach, which the replay cannot
    see. Each must be refused by one of the other layers.
    Mutations and controls run in separate processes (--jobs) and need about
    0.5 GB each in --scratch; the receipt depends on neither.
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
import re
import shutil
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

RECEIPT = HERE / 'receipt.json'
FACTS, OBSERVER = HERE / 'gpu-clock.c', HERE / 'observe.h'
FACTS_FLAGS = ('-march=armv7-a', '-marm', '-mabi=aapcs', '-mfloat-abi=soft', '-ffixed-r9', '-fno-pie',
               '-fno-pic', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables', '-fno-jump-tables',
               '-ffreestanding', '-Werror')
SOC = ('mocha_gpu_get', 'mocha_gpu_put', 'mocha_gpu_boot0', 'mocha_gpu_word', 'mocha_gpu_poke')
OBSERVER_CALLS = ('puts', 'printf', 'video_sync_all', 'udelay', 'timer_get_us', 'i2c_get_chip_for_busnum', 'dm_i2c_reg_read',
                  'dm_i2c_reg_write', *SOC)
# Wide constants the compiler may materialise: the designed addresses or their page bases, and the designed values.
LITERALS = {0x7000e6d4, 0x60006280, 0x6000628c, 0x60006290, 0x60006294, 0x6000667c, 0x70019970, 0x70019974, 0x60006050,
            0x7000e000, 0x60006000, 0x70019000, 0x57000000, 0x02030000, 0x00030000, 0x01000000, 0xdead0000,
            # the GK20A stores: addresses or their page bases, and values
            0x57137250, 0x57137100, 0x57137000, 0x57137004, 0x57137fff,   # the compiler reaches 0x57137xxx as 0x57137fff - n
            0x57000200, 0x5712004c, 0x57120000, 0x57122204, 0x57122000, 0x57134124, 0x57134000,
            0x81100000, 0x81100200, 0xc0010000, 0xc0010020, 0x00015401, 0x00110064}
# Everything gpu-clock.c may be made of, with any condition: no call, no byte or multiple store, no coprocessor or barrier.
ALLOWED = re.compile(r'(add|and|b|bic|bx|cmp|ldr|mov|movt|movw|orr|str|sub)(eq|ne|cs|cc|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)?')
MARKERS = (b'begin schema=gpu-clock/1\n\0', b'step 4 GPU rail on (PMIC 0x28 = 01)\n\0', b'step 8 reading BOOT_0\n\0',
           b'restoring\n\0', b'ring: W3 ringmaster command = 4\n\0', b'ring: state differs, GPU not written\n\0',
           b'pll: state differs, PLL not written\n\0', b'pll: C6 enable, waiting for lock\n\0', b'pll: off\n\0',
           b'pll: not used, clock left on bypass\n\0', b'w %08x %08x %08x %08x %08x\n\0', b'end sum=%08x\n\0',
           b'Mocha R7 | not continuing | hold POWER to switch off\n\0')


def insert_observer(work, inputs, texts, tag):
    stage = work / tag
    stage.mkdir()
    pristine = mp.LAUNCH.read_text()
    header = '#include <mmc.h>\n#endif'
    call = '\tvideo_sync_all();\n\tstatus = do_bootefi_exec(image, NULL);'
    require(pristine.count(header) == pristine.count(call) == 1, 'launcher insertion points changed')
    launcher = stage / 'sd_diagnostic.c'
    launcher.write_text(pristine.replace(header, '#include <mmc.h>\n#include "observe.h"\n#endif')
                        .replace(call, call.replace('\n\tstatus', '\n\tmocha_gpu_clock_probe();\n\tstatus')))
    for name, text in texts.items():
        (stage / name).write_text(text)
    link = list(inputs)
    obj = stage / 'diagnostic-observer.o'
    fw.compile_object(mp.RECIPE, launcher, obj, ('-DMOCHA_SD_BOARD_PE', '-Werror'))
    fw.replace(link, work / 'diagnostic.o', obj)
    facts = stage / 'gpu-clock.o'
    fw.compile_object(mp.RECIPE, stage / 'gpu-clock.c', facts, FACTS_FLAGS)
    require(not run([pfx + 'nm', '-u', facts]).strip(), 'gpu-clock.o depends on an external routine')
    require(sorted(run([pfx + 'nm', '--defined-only', '-g', facts]).split()[2::3]) == sorted(SOC),
            'gpu-clock.o must export its five routines only')
    at = link.index(str(obj))
    link.insert(at + 1, str(facts))
    require(link[:at] == inputs[:at] and link[at + 2:] == inputs[at + 1:] and
            inputs[at] == str(work / 'diagnostic.o') and len(link) == len(inputs) + 1,
            'more than one replaced launcher and one added reader object')
    require(not any(re.search(r'(ap_entry|parking_v1|resident|tegra124_late|query)[.]o$', x) for x in link),
            'AP component or MP query in the link')
    return link, dict(staged_launcher_sha256=sha(launcher), launcher_object_sha256=sha(obj),
                      facts_object_sha256=sha(facts))


def probe_functions(sym):
    return sorted(n for n in sym if re.fullmatch(r'(mocha_gpu_clock_probe|mgp_clock|mgp_stat_held|mgp_rail|mgp_read)([.]\w+)*', n))


def linked_checks(work, sym, name):
    elf = work / (name + '.elf')
    raw = (work / (name + '.bin')).read_bytes()
    start = sym['_start']

    def at(symbol, n):
        off = sym[symbol] - start
        require(0 <= off <= len(raw) - n, 'symbol outside the raw image: ' + symbol)
        return raw[off:off + n]

    def dis(fn):
        return run([pfx + 'objdump', '--disassemble=' + fn, elf])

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
    require(at('cpu_aml', len(aml)) == aml and all(m in raw for m in MARKERS) and
            b'/EFI/BOOT/BOOTARM.EFI\0' in raw and b'blkmap %d:1\0' in raw,
            'CPU0 table, observer text or guarded boot path missing')
    chain = sequence('__wrap_main_loop', (*mp.SOURCE_CHAIN[:-1], 'video_sync_all', 'mocha_gpu_clock_probe'))
    targets = [t for _, _, t in branches('__wrap_main_loop')]
    require(targets.count('mocha_gpu_clock_probe') == 1 and targets.count('do_bootefi_exec') <= 1, 'ambiguous dispatch')
    locals_ = probe_functions(sym)
    callees = []
    for fn in locals_:
        text = dis(fn)
        callees += [t for _, _, t in branches(fn) if t not in locals_]
        require(not re.search(r'\t(blx\w*\s+r|bx\w*\s+(?!lr\b)|\w+\s+pc,)', text), 'indirect branch in ' + fn)
        require(fn != 'mocha_gpu_clock_probe' or not re.search(r'\t(ldm|pop)\w*\s+[^\n]*pc|\tbx', text), 'the probe can return')
    require(set(callees) == set(OBSERVER_CALLS), f'probe calls {sorted(set(callees))}')
    ops, literals = [], set()
    for fn in SOC:
        text = dis(fn)
        require(not branches(fn), fn + ' branches out')
        ops += re.findall(r'^\s*[\da-f]+:\s+[\da-f]{8}\s+(\w+)', text, re.M)
        literals |= {int(w, 16) for w in re.findall(r'^\s*[\da-f]+:\s+([\da-f]{8})\s+[.]word', text, re.M)}
        literals |= {int(w) for w in re.findall(r'(?:mov|movw|movt)\s+r\d+, #(\d+)', text)}
    odd = sorted(op for op in set(ops) if not ALLOWED.fullmatch(op))
    require(ops and not odd, f'gpu-clock.c uses {odd}')
    require('mgp_word_at' in sym, 'the offset table has no symbol')
    wide = {v for v in literals if v > 0xffff} - {sym['mgp_word_at']}                # the table's own address
    require(wide <= LITERALS, f'gpu-clock.c literal outside the designed set: {sorted(map(hex, wide - LITERALS))}')
    return chain, sorted(set(callees)), sorted(set(ops)), sorted('%08x' % v for v in wide) + ['&mgp_word_at']


def coverage(work, sym, name, seen):
    """Every instruction of the probe and of gpu-clock.c is in seen: it executed, condition true, at least once."""
    total, missed = 0, []
    for fn in (*probe_functions(sym), *SOC):
        text = run([pfx + 'objdump', '--disassemble=' + fn, work / (name + '.elf')])
        rows = [int(a, 16) for a, rest in re.findall(r'^\s*([\da-f]+):\s+[\da-f]{8}\s+(\S+)', text, re.M) if rest != '.word']
        require(rows, 'no code for ' + fn)
        total += len(rows)
        missed += [f'{fn}+{a - sym[fn]:#x}' for a in rows if a not in seen]
    require(not missed, f'never executed: {missed}')
    return total


def link(work, inputs, wrappers, texts, tag):
    staged, objects = insert_observer(work, inputs, texts, 'stage-' + tag)
    sym = fw.link(work, staged, tag, wrappers)
    nm = run([pfx + 'nm', '-n', '--defined-only', work / (tag + '.elf')])
    return staged, objects, sym, nm


MUTATIONS = [
    ('clamp removed by the hold-client operation', 'gpu-clock.c',
     '\t\tMGP_REG(0x70019970) = MGP_REG(0x70019970) | MGP_MC_GPU;', '\t\tMGP_REG(0x7000e6d4) = 0;'),
    ('reset asserted through the clear register', 'gpu-clock.c',
     '\tcase 2:\t/* RST_DEVICES_SET_X: assert GPU reset */\n\t\tMGP_REG(0x60006290)',
     '\tcase 2:\t/* RST_DEVICES_SET_X: assert GPU reset */\n\t\tMGP_REG(0x60006294)'),
    ('whole X reset bank written', 'gpu-clock.c', '\t\tMGP_REG(0x60006290) = MGP_GPU_BIT;', '\t\tMGP_REG(0x60006290) = 0xffffffff;'),
    ('memory controller word overwritten instead of one bit', 'gpu-clock.c',
     'MGP_REG(0x70019970) = MGP_REG(0x70019970) | MGP_MC_GPU;', 'MGP_REG(0x70019970) = MGP_MC_GPU | 1;'),
    ('pwr clock divider 1 instead of 2', 'gpu-clock.c', '= 0x02030000;', '= 0x01030000;'),
    ('BOOT_0 routine stores to the aperture', 'gpu-clock.c', '\treturn MGP_REG(0x57000000);',
     '\tMGP_REG(0x57000000) = 0;\n\treturn MGP_REG(0x57000000);'),
    ('BOOT_0 routine loads offset 4', 'gpu-clock.c', 'return MGP_REG(0x57000000);', 'return MGP_REG(0x57000004);'),
    ('rail written with mode 3', 'observe.h', 'on ? 0x01 : 0x00', 'on ? 0x03 : 0x00'),
    ('voltage register written', 'observe.h', 'return dm_i2c_reg_write(pmic, 0x28,', 'return dm_i2c_reg_write(pmic, 0x2b,'),
    ('PMIC looked up on bus 1', 'observe.h', 'i2c_get_chip_for_busnum(0, 0x58, 1, &pmic)',
     'i2c_get_chip_for_busnum(1, 0x58, 1, &pmic)'),
    ('start check ignores the clamp', 'observe.h', 'if (v[0] != 1 || !(v[1]', 'if (!(v[1]'),
    ('start check ignores the rail control byte', 'observe.h', '(v[7] & 0x20) || v[8] != 0x00 || v[9] != 0x42)', '(v[7] & 0x20) || v[9] != 0x42)'),
    ('start check ignores the voltage code', 'observe.h', '(v[7] & 0x20) || v[8] != 0x00 || v[9] != 0x42)', '(v[7] & 0x20) || v[8] != 0x00)'),
    # Not a mutation: dropping the chip test alone changes nothing, because a failed lookup also leaves r44 unread.
    ('rail status not required', 'observe.h', " || !(v[MGP_T_R28] & 0x30) ||", " ||"),
    # Not a mutation: a failed rail write leaves the mode bits at 0, which the read-back test refuses anyway.
    ('no wait after the rail comes on', 'observe.h', '\tr = mgp_rail(pmic, 1);\n\tmdelay(5);', '\tr = mgp_rail(pmic, 1);'),
    ('clamp removed before the rail', 'observe.h',
     '\tr = mgp_rail(pmic, 1);\n\tmdelay(5);', '\tmocha_gpu_put(5);\n\tr = mgp_rail(pmic, 1);\n\tmdelay(5);'),
    ('reset released before the clamp is removed', 'observe.h', '\tudelay(10);\n\tmocha_gpu_put(5);', '\tudelay(10);\n\tmocha_gpu_put(3);'),
    ('BOOT_0 read although the client is still held', 'observe.h', '\tif (v[MGP_T_CTRL] & 4)\n\t\tgoto restore;\n', ''),
    ('BOOT_0 read although the clamp stayed', 'observe.h', '\tif (v[MGP_T_CLAMP] != 0)\n\t\tgoto restore;\n', ''),
    ('BOOT_0 line not flushed before the load', 'observe.h',
     '\tputs("step 8 reading BOOT_0\\n");\n\tvideo_sync_all();\n', '\tputs("step 8 reading BOOT_0\\n");\n'),
    ('rail line not flushed before the write', 'observe.h',
     '\tputs("step 4 GPU rail on (PMIC 0x28 = 01)\\n");\n\tvideo_sync_all();\n', '\tputs("step 4 GPU rail on (PMIC 0x28 = 01)\\n");\n'),
    ('restore leaves the rail on', 'observe.h', '\t(void)mgp_rail(pmic, 0);\n', ''),
    ('restore leaves the clamp off', 'observe.h', '\tudelay(10);\n\tmocha_gpu_put(4);\n', ''),
    ('restore does not put the clock word back', 'observe.h', '\tmocha_gpu_put(7);\n', ''),
    ('restore switches the rail off before clamping', 'observe.h',
     '\tmocha_gpu_put(4);\n\tudelay(10);\n\tmocha_gpu_put(2);\n\tudelay(10);\n\t(void)mgp_rail(pmic, 0);',
     '\t(void)mgp_rail(pmic, 0);\n\tudelay(10);\n\tmocha_gpu_put(4);\n\tudelay(10);\n\tmocha_gpu_put(2);'),
    ('a failed step skips the restore', 'observe.h', '\tif (v[MGP_T_PLLP] != 0x02030000)\n\t\tgoto restore;', '\tif (v[MGP_T_PLLP] != 0x02030000)\n\t\tgoto show;'),
    ('restored flag ignores the PMIC bytes', 'observe.h', '\tfor (i = 6; i < 9; ++i)\n\t\tif (v[MGP_E + i] != v[MGP_S + 1 + i])\n\t\t\tr = 0;\n', ''),
    ('checksum skips the BOOT_0 word', 'observe.h', '\tfor (i = 0; i < MGP_VALUES; ++i)\n\t\tsum',
     '\tfor (i = 0; i < MGP_VALUES; ++i)\n\t\tif (i != MGP_BOOT0)\n\t\t\tsum'),
    ('GK20A word routine stores to the aperture', 'gpu-clock.c', '\t\treturn MGP_REG(0x57000000 + mgp_word_at[n]);',
     '\t\tMGP_REG(0x57000000 + mgp_word_at[n]) = 0;'),
    ('table entry moved by one word', 'gpu-clock.c', '\t0x137250, 0x137100,', '\t0x137254, 0x137100,'),
    ('table entry in another block', 'gpu-clock.c', '\t0x120050,\t\t/* 11 ', '\t0x130050,\t\t/* 11 '),
    ('gpc2clk_out store with the slow divider kept', 'gpu-clock.c', 'MGP_REG(0x57137250) = 0x81100000;', 'MGP_REG(0x57137250) = 0x8110003c;'),
    ('gpc2clk_out store clears sdiv14 too', 'gpu-clock.c', 'MGP_REG(0x57137250) = 0x81100000;', 'MGP_REG(0x57137250) = 0x01100000;'),
    ('mc_enable off store clears another unit', 'gpu-clock.c', 'MGP_REG(0x57000200) = 0xc0010000;', 'MGP_REG(0x57000200) = 0xc0000000;'),
    ('mc_enable on store enables another unit', 'gpu-clock.c', 'MGP_REG(0x57000200) = 0xc0010020;', 'MGP_REG(0x57000200) = 0xc0010120;'),
    ('ring command 1 instead of 4', 'gpu-clock.c', 'MGP_REG(0x5712004c) = 0x4;', 'MGP_REG(0x5712004c) = 0x1;'),
    ('command stored to the data register', 'gpu-clock.c', 'MGP_REG(0x5712004c) = 0x4;', 'MGP_REG(0x57120048) = 0x4;'),
    ('decode config 1 instead of 2', 'gpu-clock.c', 'MGP_REG(0x57122204) = 0x2;', 'MGP_REG(0x57122204) = 0x1;'),
    ('stores although BOOT_0 is not GK20A', 'observe.h',
     '\tif ((v[MGP_BOOT0] >> 20 & 0x1ff) != 0x0ea)\n\t\tgoto restore;\n', ''),
    ('gate ignores mc_enable', 'observe.h', 'if (v[MGP_PRE] != 0xc0010020 || v[MGP_PRE + 1]', 'if (v[MGP_PRE + 1]'),
    ('gate ignores gpc2clk_out', 'observe.h', ' || v[MGP_PRE + 1] != 0x8110003c || ', ' || '),
    ('gate ignores the error flag', 'observe.h', ' || v[MGP_PRE + 2] != 0) {', ') {'),
    ('gate refusal continues to the stores', 'observe.h',
     '\t\tputs("ring: state differs, GPU not written\\n");\n\t\treturn;\n', '\t\tputs("ring: state differs, GPU not written\\n");\n'),
    ('priv ring toggled before the clock store', 'observe.h',
     '\tmocha_gpu_poke(0);\n\tv[MGP_WR] = mocha_gpu_word(1);', '\tmocha_gpu_poke(1);\n\tv[MGP_WR] = mocha_gpu_word(1);'),
    ('priv ring left disabled', 'observe.h', '\tudelay(20);\n\tmocha_gpu_poke(2);\n', '\tudelay(20);\n'),
    ('no wait between ring off and on', 'observe.h', '\tv[MGP_WR + 1] = mocha_gpu_word(0);\n\tudelay(20);\n', '\tv[MGP_WR + 1] = mocha_gpu_word(0);\n'),
    ('no wait after ring on', 'observe.h', '\tv[MGP_WR + 2] = mocha_gpu_word(0);\n\tudelay(20);\n', '\tv[MGP_WR + 2] = mocha_gpu_word(0);\n'),
    ('ring command before the ring is enabled again', 'observe.h',
     '\tmocha_gpu_poke(1);\n\tv[MGP_WR + 1] = mocha_gpu_word(0);', '\tmocha_gpu_poke(1);\n\tmocha_gpu_poke(3);\n\tv[MGP_WR + 1] = mocha_gpu_word(0);'),
    ('decode store before the command', 'observe.h', '\tmocha_gpu_poke(3);\n\tv[MGP_WR + 3]', '\tmocha_gpu_poke(4);\n\tv[MGP_WR + 3]'),
    ('a store repeated', 'observe.h', '\tmocha_gpu_poke(4);\n\tv[MGP_WR + 4]', '\tmocha_gpu_poke(4);\n\tmocha_gpu_poke(4);\n\tv[MGP_WR + 4]'),
    ('W1 line not flushed', 'observe.h', '\tputs("ring: W1 gpc2clk_out bypass divider = 0\\n");\n\tvideo_sync_all();\n',
     '\tputs("ring: W1 gpc2clk_out bypass divider = 0\\n");\n'),
    ('W3 line not flushed', 'observe.h', '\tputs("ring: W3 ringmaster command = 4\\n");\n\tvideo_sync_all();\n',
     '\tputs("ring: W3 ringmaster command = 4\\n");\n'),
    ('gpcpll loaded before the ring reset', 'observe.h', '\tmgp_read(v + MGP_PRE + 2, 8, 11);\n', '\tmgp_read(v + MGP_PRE + 2, 8, 11);\n\tmgp_read(v + MGP_POST + 3, 3, 8);\n'),
    ('read-back from the wrong word', 'observe.h', 'v[MGP_WR + 4] = mocha_gpu_word(16);', 'v[MGP_WR + 4] = mocha_gpu_word(15);'),
    ('stores after the restore', 'observe.h', '\tmocha_gpu_put(1);\n\nshow:', '\tmocha_gpu_put(1);\n\tmocha_gpu_poke(0);\n\nshow:'),
    ('last word row not shown', 'observe.h', 'for (i = MGP_W; i < MGP_VALUES; i += 5)', 'for (i = MGP_W; i < MGP_VALUES - 5; i += 5)'),
    ('restored flag ignores the registers', 'observe.h', '\tfor (i = 0; i < 6; ++i)\n\t\tif (v[MGP_E + i] != v[MGP_S + i])\n\t\t\tr = 0;\n', ''),
    ('hold request not read back', 'observe.h', ' || !(mocha_gpu_get(4) & 4))\n\t\tgoto restore;', ')\n\t\tgoto restore;'),
    ('rail mode not required', 'observe.h', ' || (v[MGP_T_R28] & 0x03) != 0x01 ||', ' ||'),
    # ---- the clock part
    ('coefficients with N 85', 'gpu-clock.c',
     '= 0x00015401;',
     '= 0x00015501;'),
    ('coefficients without the post divider (504 MHz)', 'gpu-clock.c',
     '= 0x00015401;',
     '= 0x00005401;'),
    ('coefficients with M 0', 'gpu-clock.c',
     '= 0x00015401;',
     '= 0x00015400;'),
    ('coefficients stored to cfg2', 'gpu-clock.c',
     'MGP_REG(0x57137004) = 0x00015401;',
     'MGP_REG(0x5713700c) = 0x00015401;'),
    ('output divider code 4 instead of 2', 'gpu-clock.c',
     '= 0x81100200;',
     '= 0x81100400;'),
    ('output divider store sets the bypass divider again', 'gpu-clock.c',
     '= 0x81100200;',
     '= 0x8110023c;'),
    ('bypass operation selects the PLL', 'gpu-clock.c',
     '\t\tMGP_REG(0x57137100) = 0;',
     '\t\tMGP_REG(0x57137100) = 1;'),
    ('PLL operation selects bypass', 'gpu-clock.c',
     '\t\tMGP_REG(0x57137100) = 1;',
     '\t\tMGP_REG(0x57137100) = 0;'),
    ('PLL enabled and powered down (IDDQ) at once', 'gpu-clock.c',
     '\t\tMGP_REG(0x57137000) = 1;',
     '\t\tMGP_REG(0x57137000) = 3;'),
    ('PLL enabled with lock detection off', 'gpu-clock.c',
     '\t\tMGP_REG(0x57137000) = 1;',
     '\t\tMGP_REG(0x57137000) = 0x11;'),
    ('disable operation leaves the PLL enabled', 'gpu-clock.c',
     '\t\tMGP_REG(0x57137000) = 0;',
     '\t\tMGP_REG(0x57137000) = 1;'),
    ('counter over 101 reference cycles', 'gpu-clock.c',
     '= 0x00110064;',
     '= 0x00110065;'),
    ('counter start stored to the count register', 'gpu-clock.c',
     'MGP_REG(0x57134124) = 0x00110064;',
     'MGP_REG(0x57134128) = 0x00110064;'),
    ('OSC_CTRL written', 'gpu-clock.c',
     '\tcase 6: return MGP_REG(0x60006050);',
     '\tcase 6: MGP_REG(0x60006050) = 0x80000011; return MGP_REG(0x60006050);'),
    ('another clock word instead of OSC_CTRL', 'gpu-clock.c',
     'MGP_REG(0x60006050)',
     'MGP_REG(0x60006054)'),
    ('PLL gate ignores the reference clock', 'observe.h',
     'if (v[MGP_SET] >> 26 != 0x20 || v[MGP_SET + 1]',
     'if (v[MGP_SET + 1]'),
    ('PLL gate ignores the reference divider', 'observe.h',
     'v[MGP_SET] >> 26 != 0x20',
     'v[MGP_SET] >> 28 != 0x8'),
    ('PLL gate ignores the ring result', 'observe.h',
     ' || v[MGP_SET + 1] != 1 ||',
     ' ||'),
    ('PLL gate ignores gpc2clk_out', 'observe.h',
     ' || v[MGP_SET + 2] != 0x81100000 ||',
     ' ||'),
    ('PLL gate ignores the clock switch', 'observe.h',
     'v[MGP_SET + 3] != 0 || ',
     ''),
    ('PLL gate ignores cfg', 'observe.h',
     'v[MGP_SET + 4] != 0 || ',
     ''),
    ('PLL gate ignores the coefficients', 'observe.h',
     'v[MGP_SET + 5] != 0x00014201 || ',
     ''),
    ('PLL gate ignores the error flag', 'observe.h',
     ' || v[MGP_SET + 9] != 0) {',
     ') {'),
    ('PLL gate refusal continues to the stores', 'observe.h',
     '\t\tputs("pll: state differs, PLL not written\\n");\n\t\treturn;\n',
     '\t\tputs("pll: state differs, PLL not written\\n");\n'),
    ('first clock store left out', 'observe.h',
     '\tmocha_gpu_poke(0);\n\tv[MGP_C] =',
     '\tv[MGP_C] ='),
    ('output divider not set before the switch', 'observe.h',
     '\tmocha_gpu_poke(5);\n',
     ''),
    ('bypass not selected first', 'observe.h',
     '\tmocha_gpu_poke(6);\n\tv[MGP_C + 2]',
     '\tv[MGP_C + 2]'),
    ('no wait before bypass', 'observe.h',
     '\tv[MGP_C + 1] = mocha_gpu_word(1);\n\tudelay(2);\n',
     '\tv[MGP_C + 1] = mocha_gpu_word(1);\n'),
    ('PLL not disabled before the coefficients', 'observe.h',
     '\tmocha_gpu_poke(8);\n\tv[MGP_C + 3]',
     '\tv[MGP_C + 3]'),
    ('coefficients changed while the PLL is enabled', 'observe.h',
     '\tmocha_gpu_poke(9);\n',
     '\tmocha_gpu_poke(9);\n\tmocha_gpu_poke(10);\n'),
    ('PLL enabled before the coefficients', 'observe.h',
     '\tmocha_gpu_poke(10);\n\tv[MGP_C + 4]',
     '\tmocha_gpu_poke(9);\n\tmocha_gpu_poke(10);\n\tv[MGP_C + 4]'),
    ('one lock load too few', 'observe.h',
     'i < 151; ++i',
     'i < 150; ++i'),
    ('one lock load too many', 'observe.h',
     'i < 151; ++i',
     'i < 152; ++i'),
    ('lock polled without waiting', 'observe.h',
     '\t\tudelay(2);\n\t}\n',
     '\t}\n'),
    ('any word with the lock bit taken for lock', 'observe.h',
     '(cfg & 0xfff20001) == 0x00020001',
     'cfg & 0x00020000'),
    ('lock taken without the enable bit', 'observe.h',
     '(cfg & 0xfff20001) == 0x00020001',
     '(cfg & 0xfff20000) == 0x00020000'),
    ('error words not told from lock', 'observe.h',
     '(cfg & 0xfff20001) == 0x00020001',
     '(cfg & 0x00020001) == 0x00020001'),
    ('clock switched to a PLL that did not lock', 'observe.h',
     'if (i < 151 && v[MGP_C + 4]',
     'if (v[MGP_C + 4]'),
    ('clock switched although the coefficients differ', 'observe.h',
     'if (i < 151 && v[MGP_C + 4] == 0x00015401) {',
     'if (i < 151) {'),
    ('output divider restored before the switch', 'observe.h',
     '\t\tmocha_gpu_poke(7);\n\t\tv[MGP_C + 8]',
     '\t\tmocha_gpu_poke(0);\n\t\tmocha_gpu_poke(7);\n\t\tv[MGP_C + 8]'),
    ('no wait before the output divider is restored', 'observe.h',
     '\t\tudelay(2);\n\t\tmocha_gpu_poke(0);\n',
     '\t\tmocha_gpu_poke(0);\n'),
    ('output divider not restored', 'observe.h',
     '\t\tudelay(2);\n\t\tmocha_gpu_poke(0);\n',
     '\t\tudelay(2);\n'),
    ('counter not reset first', 'observe.h',
     '\t\tmocha_gpu_poke(11);\n',
     ''),
    ('counter read before it is done', 'observe.h',
     '\t\tudelay(2000);\n',
     '\t\tudelay(20);\n'),
    ('no wait before the second count', 'observe.h',
     '\t\tudelay(100);\n',
     ''),
    ('second count copied from the first', 'observe.h',
     'v[MGP_CNT + 2] = mocha_gpu_word(14);',
     'v[MGP_CNT + 2] = v[MGP_CNT + 1];'),
    ('clock not put back on bypass at the end', 'observe.h',
     '\tmocha_gpu_poke(6);\n\tv[MGP_OFF]',
     '\tv[MGP_OFF]'),
    ('PLL left enabled at the end', 'observe.h',
     '\tmocha_gpu_poke(8);\n\tv[MGP_OFF + 1]',
     '\tv[MGP_OFF + 1]'),
    ('PLL disabled while it drives the clock', 'observe.h',
     '\tmocha_gpu_poke(6);\n\tv[MGP_OFF]',
     '\tmocha_gpu_poke(8);\n\tv[MGP_OFF]'),
    ('PLL left on when it did not lock', 'observe.h',
     '\t\tputs("pll: not used, clock left on bypass\\n");\n',
     '\t\tputs("pll: not used, clock left on bypass\\n");\n\t\treturn;\n'),
    ('line not flushed: pll: reading before', 'observe.h',
     '\tputs("pll: reading before\\n");\n\tvideo_sync_all();\n',
     '\tputs("pll: reading before\\n");\n'),
    ('line not flushed: pll: C1-C3 output 1:2, bypass', 'observe.h',
     '\tputs("pll: C1-C3 output 1:2, bypass\\n");\n\tvideo_sync_all();\n',
     '\tputs("pll: C1-C3 output 1:2, bypass\\n");\n'),
    ('line not flushed: pll: C4-C5 off, coeff = 00015401 (M1 N84 PL1)', 'observe.h',
     '\tputs("pll: C4-C5 off, coeff = 00015401 (M1 N84 PL1)\\n");\n\tvideo_sync_all();\n',
     '\tputs("pll: C4-C5 off, coeff = 00015401 (M1 N84 PL1)\\n");\n'),
    ('line not flushed: pll: C6 enable, waiting for lock', 'observe.h',
     '\tputs("pll: C6 enable, waiting for lock\\n");\n\tvideo_sync_all();\n',
     '\tputs("pll: C6 enable, waiting for lock\\n");\n'),
    ('line not flushed: pll: reading after', 'observe.h',
     '\tputs("pll: reading after\\n");\n\tvideo_sync_all();\n',
     '\tputs("pll: reading after\\n");\n'),
    ('line not flushed: pll: off', 'observe.h',
     '\tputs("pll: off\\n");\n\tvideo_sync_all();\n',
     '\tputs("pll: off\\n");\n'),
    ('line not flushed: pll: C7 GPU clock from the PLL', 'observe.h',
     '\t\tputs("pll: C7 GPU clock from the PLL\\n");\n\t\tvideo_sync_all();\n',
     '\t\tputs("pll: C7 GPU clock from the PLL\\n");\n'),
    ('line not flushed: pll: C8 output 1:1', 'observe.h',
     '\t\tputs("pll: C8 output 1:1\\n");\n\t\tvideo_sync_all();\n',
     '\t\tputs("pll: C8 output 1:1\\n");\n'),
    ('line not flushed: pll: counting the GPU clock', 'observe.h',
     '\t\tputs("pll: counting the GPU clock\\n");\n\t\tvideo_sync_all();\n',
     '\t\tputs("pll: counting the GPU clock\\n");\n'),
    ('wait for lock not recorded', 'observe.h',
     'v[MGP_C + 6] = i;',
     'v[MGP_C + 6] = 0;'),
    ('switch not recorded in the phase', 'observe.h',
     '\t\tv[MGP_PHASE] = 4;\n',
     ''),
    ('time with the PLL on not recorded', 'observe.h',
     'v[MGP_PLL_US] = timer_get_us() - pll_at;',
     'v[MGP_PLL_US] = 0;'),
    ('time with the rail on lost when the rail step fails', 'observe.h',
     'if (v[MGP_STAGE] >= 3)\n\t\tv[MGP_RAIL_US]',
     'if (v[MGP_STAGE] >= 4)\n\t\tv[MGP_RAIL_US]'),
    ('probe returns and Windows starts', 'observe.h', '\tfor (;;)\n\t\tudelay(1000000);', '\tudelay(1000000);'),
]


# Additions on paths no scenario takes: the replay passes them all, so each shows that another layer works.
UNREACHED = '\tif (v[MGP_PHASE] == 77)\n\t\t%s;\n\tputs("pll: off\\n");\n'
CASE_13 = '\tcase 13: %s break;\n\tcase 12:\t/* the same:'
CONTROLS = [
    ('call to another firmware routine', 'observe.h', '\tputs("pll: off\\n");\n', UNREACHED % 'run_command("version", 0)'),
    ('indirect call', 'observe.h', '\tputs("pll: off\\n");\n', UNREACHED % '((void (*)(void))v[5])()'),
    ('one more designed store', 'observe.h', '\tputs("pll: off\\n");\n', UNREACHED % 'mocha_gpu_poke(9)'),
    ('store to another GK20A page', 'gpu-clock.c', '\tcase 12:\t/* the same:', CASE_13 % 'MGP_REG(0x57002140) = 1;'),
    ('store to another word of a known GK20A page', 'gpu-clock.c', '\tcase 12:\t/* the same:', CASE_13 % 'MGP_REG(0x57137010) = 1;'),
    ('store to another word of a known SoC page', 'gpu-clock.c', '\tcase 12:\t/* the same:', CASE_13 % 'MGP_REG(0x60006008) = 1;'),
    ('byte store', 'gpu-clock.c', '\tcase 12:\t/* the same:', CASE_13 % '*(volatile unsigned char *)0x57000200 = 1;'),
    ('barrier instruction', 'gpu-clock.c', '\tcase 12:\t/* the same:', CASE_13 % '__asm__ volatile("dsb sy");'),
    ('call out of gpu-clock.c', 'gpu-clock.c', '\tcase 12:\t/* the same:', CASE_13 % '{ extern void udelay(unsigned long); udelay(1); }'),
    ('sixth exported routine', 'gpu-clock.c', 'void mocha_gpu_poke(unsigned int op)\n',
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
            _, _, sym, nm = link(work, inputs, wrappers, dict(texts, **{name: texts[name].replace(old, new)}), tag)
        except ValueError as exc:
            require(kind == 'control', f'{label}: {exc}')
            return dict(verdict, objects=str(exc)[:300])
        for layer in layers:
            try:
                checks[layer]()
                verdict[layer] = None
            except ValueError as exc:
                verdict[layer] = str(exc)[:300]
    finally:
        for leftover in work.glob(tag + '.*'):           # each relink is about half a gigabyte
            leftover.unlink()
        shutil.rmtree(work / ('stage-' + tag), ignore_errors=True)
    return verdict


def relinks(work, inputs, wrappers, texts, jobs):
    """(mutations, controls). The replay alone must reject a mutation; a control passes it and another layer must refuse it."""
    for label, name, old, _ in MUTATIONS + CONTROLS:
        require(texts[name].count(old) == 1, f'anchor missing: {label}')
    require(len({m[0] for m in MUTATIONS + CONTROLS}) == len(MUTATIONS + CONTROLS), 'two entries share a name')
    todo = [(f'mut{i}', 'mutation', m, ('replay', 'linked_checks')) for i, m in enumerate(MUTATIONS)] + \
           [(f'ctl{i}', 'control', c, ('replay', 'linked_checks', 'sweep', 'coverage')) for i, c in enumerate(CONTROLS)]
    with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context('fork')) as pool:
        out = [f.result() for f in [pool.submit(relink_one, work, inputs, wrappers, texts, *t) for t in todo]]    # list order
    done, controls = out[:len(MUTATIONS)], out[len(MUTATIONS):]
    survivors = [v['mutation'] for v in done if v['replay'] is None]
    if survivors:
        raise SystemExit(f'FAIL: mutations survived the replay: {survivors}')
    for v in controls:
        if v.get('replay') is not None or not any(v.get(k) for k in ('objects', 'linked_checks', 'sweep', 'coverage')):
            raise SystemExit(f'FAIL: control seen by the replay or refused by no layer: {v}')
    return done, controls


LIMITS = [
    'Host linker, symbol and Unicorn checks only. No boot image was packed. Packing a field image is a '
    'separate step and needs the owner\'s consent, and so does any board run.',
    'The power-on and restore parts ran three times on the board (2026-12-22 twice, 2026-12-23 once) and the '
    'priv ring reset once; the start state was restored each time. That does not show that it always is.',
    'The PLL and counter stores are new on this board. They are those of the stock clk_gk20a.c as constants; '
    'the replay shows that only these (address, value) sequences can be stored, only after both gates, in the '
    'stock order and with the stock waits. What the hardware does in response was not verified.',
    'The model\'s PLL, lock and counter are synthetic: whether the PLL locks and what the counter shows is the '
    'question of the run. Lock, no lock and every counter outcome of the criteria table are fixtures.',
    'Unlike the stock code the probe does not stop the machine when the PLL does not lock, and its stores are '
    'constants instead of read-modify-write; the second gate makes both give the same words.',
    'The GPU rail voltage is the regulator setting (nominal 1.10 V), not a measurement. voltage.py compares that '
    'setting with the stock voltage table and is not part of this receipt beyond its hash.',
    'Waits are counted by the model as requested, not measured. The two time words are the firmware timer.',
    'GK20A state is not undone register by register: the restore clamps, resets and switches the rail off.',
]


def build(work, mutate=True, jobs=4):
    pins = {**mp.PINS, **{p: owner.PINS[p] for p in (mp.BASE / 'passive-acpi.c', mp.BASE / 'board-touch.dtb',
                                                     mp.BASE / 'dsdt-1cpu.aml', owner.GUARD)}}
    for path, expected in pins.items():
        mp.pin(path, expected)
    media, reference = mp.read_json(mp.RECEIPT), mp.read_json(mp.CONTROL / 'verification.json')
    require(media['sha256'] == mp.PINS[mp.SOURCE] and media['gpt_sha256'] == mp.GPT_HASH
            and reference['raw_sha256'] == mp.RAW_HASH
            and reference['map_sha256'] == mp.PINS[mp.CONTROL / 'firmware.nm'], 'input receipts disagree')
    texts = {'gpu-clock.c': mp.regular(FACTS).read_text(), 'observe.h': mp.regular(OBSERVER).read_text()}
    inputs, wrappers, _, _ = mp.prepare_control(work)
    staged, objects, sym, nm = link(work, inputs, wrappers, texts, 'firmware')
    chain, callees, reader_ops, literals = linked_checks(work, sym, 'firmware')
    seen = set()
    cases = replay.replay_all(work / 'firmware.bin', nm, seen)
    calls = replay.sweep(work / 'firmware.bin', nm, seen)
    executed = coverage(work, sym, 'firmware', seen)
    checks = replay.selftest()
    names = ('_start', 'diagnostic_media', '__wrap_main_loop', 'mocha_gpu_clock_probe', *SOC, 'puts',
             'printf', 'video_sync_all', 'udelay', 'timer_get_us', 'i2c_get_chip_for_busnum', 'dm_i2c_reg_read',
             'dm_i2c_reg_write', 'do_bootefi_exec')
    result = dict(
        format='mocha-gpu-clock-init-1',
        scope='Offline link and replay of a GK20A probe that writes power state, the priv ring reset and the first clock setting; no image, no device.',
        physical_boot=False, image_packed=False, physical_values=None,
        sources={str(p.relative_to(ROOT)): sha(p) for p in
                 (Path(__file__).resolve(), FACTS, OBSERVER, HERE / 'replay.py', HERE / 'voltage.py', mp.LAUNCH,
                  TRIAD / 'cpu-mp-field/build.py', TRIAD / 'gpu-power-on/reference/palmas-regulator.c',
                  TRIAD / 'gpu-idle-state/reference/clk_gk20a.c',
                  *(TRIAD / 'gpu-idle-state/reference' / ('hw_%s_gk20a.h' % n) for n in ('mc', 'bus', 'timer', 'trim')),
                  *(TRIAD / 'gpu-priv-ring/reference' / n for n in ('priv_ring_gk20a.c', 'hw_pri_ringmaster_gk20a.h',
                                                                    'hw_pri_ringstation_sys_gk20a.h')))},
        link=dict(control_inputs=len(inputs), inputs=len(staged), replaced=['diagnostic.o'], added=['gpu-clock.o'],
                  control_raw_sha256=mp.RAW_HASH, raw_sha256=sha(work / 'firmware.bin'),
                  map_sha256=hashlib.sha256(nm.encode()).hexdigest(), **objects),
        symbols={k: hex(sym[k]) for k in names},
        linked_calls=chain, probe_callees=callees, soc_opcodes=reader_ops, soc_literals=literals,
        replay=cases, transcription=checks['transcription'], sweep_calls=calls, instructions_all_executed=executed)
    for tag in ('control', 'firmware'):                  # a gigabyte the relinks do not need
        for big in work.glob(tag + '.*'):
            big.unlink()
    result['mutations'], result['controls'] = relinks(work, inputs, wrappers, texts, jobs) if mutate else ([], [])
    return dict(result, limits=LIMITS)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--no-mutations', action='store_true')
    ap.add_argument('--jobs', type=int, default=3, help='relinks at the same time')
    ap.add_argument('--scratch', default='/var/tmp', help='where the temporary files go; /dev/shm is much faster if 4 GB of memory are free')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-clock-', dir=args.scratch) as tmp, \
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
