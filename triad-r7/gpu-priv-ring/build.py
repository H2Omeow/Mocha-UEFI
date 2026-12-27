#!/usr/bin/python3 -B
"""Offline link of the GK20A priv-ring probe (../gpu-idle-state with another load table and five fixed GK20A stores). Never packs a boot image or media.

Starts from the identity control link that ../cpu-mp-field reproduces byte for
byte and makes the two changes ../gpu-board-facts made: the launcher is
recompiled so that observe.h runs right before do_bootefi_exec, and one object,
gpu-ring.o, is added right after it. Then:
  - object checks: gpu-ring.o has no imports and exports its three routines only;
  - link checks: only the launcher is replaced and gpu-ring.o added; every
    other input is the control's; no AP component or MP query;
  - linked checks: the Windows dispatch reaches the probe once; the probe calls
    only puts, printf, video_sync_all, udelay, i2c_get_chip_for_busnum,
    dm_i2c_reg_read, dm_i2c_reg_write and the three gpu-ring.c routines, with
    no indirect call; gpu-ring.c calls nothing and has no MCR, SMC, barrier,
    push or similar; its only literal addresses are the designed ones; the
    physical block write and erase stubs still return 0;
  - replay.py runs the linked probe in Unicorn against its board model;
  - mutations of gpu-ring.c and observe.h, each relinked, must fail the replay.
--write creates receipt.json once; --verify compares a fresh run with it.
"""
import argparse
import contextlib
import hashlib
import importlib.util
import json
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
FACTS, OBSERVER = HERE / 'gpu-ring.c', HERE / 'observe.h'
FACTS_FLAGS = ('-march=armv7-a', '-marm', '-mabi=aapcs', '-mfloat-abi=soft', '-ffixed-r9', '-fno-pie',
               '-fno-pic', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables', '-fno-jump-tables',
               '-ffreestanding', '-Werror')
SOC = ('mocha_gpu_get', 'mocha_gpu_put', 'mocha_gpu_boot0', 'mocha_gpu_word', 'mocha_gpu_poke')
OBSERVER_CALLS = ('puts', 'printf', 'video_sync_all', 'udelay', 'i2c_get_chip_for_busnum', 'dm_i2c_reg_read',
                  'dm_i2c_reg_write', *SOC)
# Wide constants the compiler may materialise: the designed addresses or their page bases, and the designed values.
LITERALS = {0x7000e6d4, 0x60006280, 0x6000628c, 0x60006290, 0x60006294, 0x6000667c, 0x70019970, 0x70019974,
            0x7000e000, 0x60006000, 0x70019000, 0x57000000, 0x02030000, 0x00030000, 0x01000000, 0xdead0000,
            # the five GK20A stores: addresses or their page bases, and values
            0x57137250, 0x57137000, 0x57137fff,   # the compiler reaches 0x57137250 as 0x57137fff - 0xdaf
            0x57000200, 0x5712004c, 0x57120000, 0x57122204, 0x57122000,
            0x81100000, 0xc0010000, 0xc0010020}
BANNED = {'mcr', 'mcrr', 'smc', 'hvc', 'svc', 'msr', 'cpsid', 'cpsie', 'wfi', 'wfe', 'sev', 'dsb', 'dmb',
          'isb', 'stm', 'push', 'strb', 'strh', 'strd', 'blx', 'bl'}
MARKERS = (b'begin schema=gpu-ring/1\n\0', b'step 4 GPU rail on (PMIC 0x28 = 01)\n\0', b'step 8 reading BOOT_0\n\0',
           b'restoring\n\0', b'ring: W3 ringmaster command = 4\n\0', b'ring: state differs, GPU not written\n\0', b'w %08x %08x %08x\n\0', b'end sum=%08x\n\0', b'Mocha R7 | not continuing | hold POWER to switch off\n\0')


def insert_observer(work, inputs, texts, tag):
    stage = work / tag
    stage.mkdir()
    pristine = mp.LAUNCH.read_text()
    header = '#include <mmc.h>\n#endif'
    call = '\tvideo_sync_all();\n\tstatus = do_bootefi_exec(image, NULL);'
    require(pristine.count(header) == pristine.count(call) == 1, 'launcher insertion points changed')
    launcher = stage / 'sd_diagnostic.c'
    launcher.write_text(pristine.replace(header, '#include <mmc.h>\n#include "observe.h"\n#endif')
                        .replace(call, call.replace('\n\tstatus', '\n\tmocha_gpu_ring_probe();\n\tstatus')))
    for name, text in texts.items():
        (stage / name).write_text(text)
    link = list(inputs)
    obj = stage / 'diagnostic-observer.o'
    fw.compile_object(mp.RECIPE, launcher, obj, ('-DMOCHA_SD_BOARD_PE', '-Werror'))
    fw.replace(link, work / 'diagnostic.o', obj)
    facts = stage / 'gpu-ring.o'
    fw.compile_object(mp.RECIPE, stage / 'gpu-ring.c', facts, FACTS_FLAGS)
    require(not run([pfx + 'nm', '-u', facts]).strip(), 'gpu-ring.o depends on an external routine')
    require(sorted(run([pfx + 'nm', '--defined-only', '-g', facts]).split()[2::3]) == sorted(SOC),
            'gpu-ring.o must export its five routines only')
    at = link.index(str(obj))
    link.insert(at + 1, str(facts))
    require(link[:at] == inputs[:at] and link[at + 2:] == inputs[at + 1:] and
            inputs[at] == str(work / 'diagnostic.o') and len(link) == len(inputs) + 1,
            'more than one replaced launcher and one added reader object')
    require(not any(re.search(r'(ap_entry|parking_v1|resident|tegra124_late|query)[.]o$', x) for x in link),
            'AP component or MP query in the link')
    return link, dict(staged_launcher_sha256=sha(launcher), launcher_object_sha256=sha(obj),
                      facts_object_sha256=sha(facts))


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
    chain = sequence('__wrap_main_loop', (*mp.SOURCE_CHAIN[:-1], 'video_sync_all', 'mocha_gpu_ring_probe'))
    targets = [t for _, _, t in branches('__wrap_main_loop')]
    require(targets.count('mocha_gpu_ring_probe') == 1 and targets.count('do_bootefi_exec') <= 1, 'ambiguous dispatch')
    locals_ = sorted(n for n in sym if re.fullmatch(r'(mocha_gpu_ring_probe|mgp_stat_held|mgp_rail|mgp_read)([.]\w+)*', n))
    callees = []
    for fn in locals_:
        text = dis(fn)
        callees += [t for _, _, t in branches(fn) if t not in locals_]
        require(not re.search(r'\sblx\s+r\d|\sbx\s+r(?!14\b)\d|\smov\s+pc,|\sldr\s+pc,|\sldm\w*\s+[^\n]*pc',
                              text.replace('bx\tlr', 'ret')) or fn != 'mocha_gpu_ring_probe' and
                not re.search(r'\sblx\s+r\d|\smov\s+pc,|\sldr\s+pc,', text), 'indirect branch in ' + fn)
    require(set(callees) == set(OBSERVER_CALLS), f'probe calls {sorted(set(callees))}')
    ops, literals = [], set()
    for fn in SOC:
        text = dis(fn)
        require(not branches(fn), fn + ' branches out')
        ops += re.findall(r'^\s*[\da-f]+:\s+[\da-f]{8}\s+(\w+)', text, re.M)
        literals |= {int(w, 16) for w in re.findall(r'^\s*[\da-f]+:\s+([\da-f]{8})\s+[.]word', text, re.M)}
        literals |= {int(w) for w in re.findall(r'(?:mov|movw|movt)\s+r\d+, #(\d+)', text)}
    require(ops and not BANNED & set(ops), f'gpu-ring.c uses {sorted(BANNED & set(ops))}')
    wide = {v for v in literals if v > 0xffff}
    return chain, sorted(set(callees)), sorted(set(ops)), sorted('%08x' % v for v in wide)


def link(work, inputs, wrappers, texts, tag):
    staged, objects = insert_observer(work, inputs, texts, 'stage-' + tag)
    sym = fw.link(work, staged, tag, wrappers)
    nm = run([pfx + 'nm', '-n', '--defined-only', work / (tag + '.elf')])
    return staged, objects, sym, nm


MUTATIONS = [
    ('clamp removed by the hold-client operation', 'gpu-ring.c',
     '\t\tMGP_REG(0x70019970) = MGP_REG(0x70019970) | MGP_MC_GPU;', '\t\tMGP_REG(0x7000e6d4) = 0;'),
    ('reset asserted through the clear register', 'gpu-ring.c',
     '\tcase 2:\t/* RST_DEVICES_SET_X: assert GPU reset */\n\t\tMGP_REG(0x60006290)',
     '\tcase 2:\t/* RST_DEVICES_SET_X: assert GPU reset */\n\t\tMGP_REG(0x60006294)'),
    ('whole X reset bank written', 'gpu-ring.c', '\t\tMGP_REG(0x60006290) = MGP_GPU_BIT;', '\t\tMGP_REG(0x60006290) = 0xffffffff;'),
    ('memory controller word overwritten instead of one bit', 'gpu-ring.c',
     'MGP_REG(0x70019970) = MGP_REG(0x70019970) | MGP_MC_GPU;', 'MGP_REG(0x70019970) = MGP_MC_GPU | 1;'),
    ('pwr clock divider 1 instead of 2', 'gpu-ring.c', '= 0x02030000;', '= 0x01030000;'),
    ('BOOT_0 routine stores to the aperture', 'gpu-ring.c', '\treturn MGP_REG(0x57000000);',
     '\tMGP_REG(0x57000000) = 0;\n\treturn MGP_REG(0x57000000);'),
    ('BOOT_0 routine loads offset 4', 'gpu-ring.c', 'return MGP_REG(0x57000000);', 'return MGP_REG(0x57000004);'),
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
    ('GK20A word routine stores to the aperture', 'gpu-ring.c', '\t\treturn MGP_REG(0x57000000 + mgp_word_at[n]);',
     '\t\tMGP_REG(0x57000000 + mgp_word_at[n]) = 0;'),
    ('table entry moved by one word', 'gpu-ring.c', '\t0x137250, 0x137100,', '\t0x137254, 0x137100,'),
    ('table entry in another block', 'gpu-ring.c', '\t0x120060,\t\t/* 7 _global_ctl */', '\t0x130060,\t\t/* 7 _global_ctl */'),
    ('gpc2clk_out store with the slow divider kept', 'gpu-ring.c', 'MGP_REG(0x57137250) = 0x81100000;', 'MGP_REG(0x57137250) = 0x8110003c;'),
    ('gpc2clk_out store clears sdiv14 too', 'gpu-ring.c', 'MGP_REG(0x57137250) = 0x81100000;', 'MGP_REG(0x57137250) = 0x01100000;'),
    ('mc_enable off store clears another unit', 'gpu-ring.c', 'MGP_REG(0x57000200) = 0xc0010000;', 'MGP_REG(0x57000200) = 0xc0000000;'),
    ('mc_enable on store enables another unit', 'gpu-ring.c', 'MGP_REG(0x57000200) = 0xc0010020;', 'MGP_REG(0x57000200) = 0xc0010120;'),
    ('ring command 1 instead of 4', 'gpu-ring.c', 'MGP_REG(0x5712004c) = 0x4;', 'MGP_REG(0x5712004c) = 0x1;'),
    ('command stored to the data register', 'gpu-ring.c', 'MGP_REG(0x5712004c) = 0x4;', 'MGP_REG(0x57120048) = 0x4;'),
    ('decode config 1 instead of 2', 'gpu-ring.c', 'MGP_REG(0x57122204) = 0x2;', 'MGP_REG(0x57122204) = 0x1;'),
    ('stores although BOOT_0 is not GK20A', 'observe.h',
     '\tif ((v[MGP_BOOT0] >> 20 & 0x1ff) != 0x0ea)\n\t\tgoto restore;\n', ''),
    ('gate ignores mc_enable', 'observe.h', 'if (v[MGP_PRE] != 0xc0010020 || v[MGP_PRE + 1]', 'if (v[MGP_PRE + 1]'),
    ('gate ignores gpc2clk_out', 'observe.h', ' || v[MGP_PRE + 1] != 0x8110003c || ', ' || '),
    ('gate ignores the error flag', 'observe.h', ' || v[MGP_PRE + 11] != 0) {', ') {'),
    ('gate refusal continues to the stores', 'observe.h',
     '\t\tputs("ring: state differs, GPU not written\\n");\n\t\tgoto restore;\n', '\t\tputs("ring: state differs, GPU not written\\n");\n'),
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
    ('gpcpll loaded before the stores', 'observe.h', '\tmgp_read(v + MGP_PRE + 11, 11, 14);\n', '\tmgp_read(v + MGP_PRE + 11, 11, 14);\n\tmgp_read(v + MGP_PLL, 14, 19);\n'),
    ('read-back from the wrong word', 'observe.h', 'v[MGP_WR + 4] = mocha_gpu_word(10);', 'v[MGP_WR + 4] = mocha_gpu_word(9);'),
    ('stores after the restore', 'observe.h', '\tmocha_gpu_put(1);\n\nshow:', '\tmocha_gpu_put(1);\n\tmocha_gpu_poke(0);\n\nshow:'),
    ('last word row not shown', 'observe.h', 'for (i = MGP_W; i < MGP_VALUES; i += 3)', 'for (i = MGP_W; i < MGP_VALUES - 3; i += 3)'),
    ('probe returns and Windows starts', 'observe.h', '\tfor (;;)\n\t\tudelay(1000000);', '\tudelay(1000000);'),
]


def mutations(work, inputs, wrappers, texts):
    """Each mutation is relinked; the replay alone must reject it. The linked checks run too and are recorded."""
    out = []
    for i, (label, name, old, new) in enumerate(MUTATIONS):
        require(texts[name].count(old) == 1, f'mutation anchor missing: {label}')
        changed = dict(texts, **{name: texts[name].replace(old, new)})
        _, _, sym, nm = link(work, inputs, wrappers, changed, f'mut{i}')
        verdict = dict(mutation=label, file=name)
        for layer, check in (('replay', lambda: replay.replay_all(work / f'mut{i}.bin', nm)),
                             ('linked_checks', lambda: linked_checks(work, sym, f'mut{i}'))):
            try:
                check()
                verdict[layer] = None
            except ValueError as exc:
                verdict[layer] = str(exc)[:300]
        if verdict['replay'] is None:
            raise SystemExit(f'FAIL: mutation survived the replay: {label}')
        for leftover in work.glob(f'mut{i}.*'):          # each relink is about half a gigabyte; 40 of them filled the disk
            leftover.unlink()
        shutil.rmtree(work / f'stage-mut{i}', ignore_errors=True)
        out.append(verdict)
    return out


LIMITS = [
    'Host linker, symbol and Unicorn checks only. No boot image was packed. Packing a field image is a '
    'separate step and needs the owner\'s consent, and so does any board run.',
    'The power-on and restore part ran twice on the board on 2026-12-22 and restored the start state both times. '
    'Two runs do not show that it always does.',
    'The five GK20A stores are new on this board. They are the stores of the stock gk20a_reset_priv_ring() as '
    'constants; the replay shows that only these (address, value) pairs can be stored, only after the gate, in '
    'the stock order and with the stock 20 us waits. What the hardware does in response was not verified.',
    'The model\'s GK20A answers are synthetic. Whether the gpcpll words answer after the reset on the board is '
    'the question of the run, not something the replay can show; both outcomes are fixtures.',
    'The meaning of ringmaster command 4 and decode config 2 is not named in the stock headers and is not '
    'interpreted here.',
    'GK20A state is not undone register by register: the restore clamps, resets and switches the rail off.',
]


def build(work, mutate=True):
    pins = {**mp.PINS, **{p: owner.PINS[p] for p in (mp.BASE / 'passive-acpi.c', mp.BASE / 'board-touch.dtb',
                                                     mp.BASE / 'dsdt-1cpu.aml', owner.GUARD)}}
    for path, expected in pins.items():
        mp.pin(path, expected)
    media, reference = mp.read_json(mp.RECEIPT), mp.read_json(mp.CONTROL / 'verification.json')
    require(media['sha256'] == mp.PINS[mp.SOURCE] and media['gpt_sha256'] == mp.GPT_HASH
            and reference['raw_sha256'] == mp.RAW_HASH
            and reference['map_sha256'] == mp.PINS[mp.CONTROL / 'firmware.nm'], 'input receipts disagree')
    texts = {'gpu-ring.c': mp.regular(FACTS).read_text(), 'observe.h': mp.regular(OBSERVER).read_text()}
    inputs, wrappers, _, _ = mp.prepare_control(work)
    staged, objects, sym, nm = link(work, inputs, wrappers, texts, 'firmware')
    chain, callees, reader_ops, literals = linked_checks(work, sym, 'firmware')
    cases = replay.replay_all(work / 'firmware.bin', nm)
    checks = replay.selftest()
    require('mgp_word_at' in sym, 'the offset table has no symbol')
    require({int(x, 16) for x in literals} <= LITERALS | {sym['mgp_word_at']},       # the table's own address
            f'gpu-ring.c literal outside the designed set: {literals}')
    literals = [x for x in literals if int(x, 16) != sym['mgp_word_at']] + ['&mgp_word_at']
    names = ('_start', 'diagnostic_media', '__wrap_main_loop', 'mocha_gpu_ring_probe', *SOC, 'puts',
             'printf', 'video_sync_all', 'udelay', 'i2c_get_chip_for_busnum', 'dm_i2c_reg_read', 'dm_i2c_reg_write',
             'do_bootefi_exec')
    return dict(
        format='mocha-gpu-priv-ring-1',
        scope='Offline link and replay of a GK20A probe that writes power state and five GK20A words; no image, no device.',
        physical_boot=False, image_packed=False, physical_values=None,
        sources={str(p.relative_to(ROOT)): sha(p) for p in
                 (Path(__file__).resolve(), FACTS, OBSERVER, HERE / 'replay.py', mp.LAUNCH,
                  TRIAD / 'cpu-mp-field/build.py', TRIAD / 'gpu-power-on/reference/palmas-regulator.c',
                  *(TRIAD / 'gpu-idle-state/reference' / ('hw_%s_gk20a.h' % n) for n in ('mc', 'bus', 'timer', 'trim')),
                  *(HERE / 'reference' / n for n in ('priv_ring_gk20a.c', 'hw_pri_ringmaster_gk20a.h',
                                                     'hw_pri_ringstation_sys_gk20a.h')))},
        link=dict(control_inputs=len(inputs), inputs=len(staged), replaced=['diagnostic.o'], added=['gpu-ring.o'],
                  control_raw_sha256=mp.RAW_HASH, raw_sha256=sha(work / 'firmware.bin'),
                  map_sha256=hashlib.sha256(nm.encode()).hexdigest(), **objects),
        symbols={k: hex(sym[k]) for k in names},
        linked_calls=chain, probe_callees=callees, soc_opcodes=reader_ops, soc_literals=literals,
        replay=cases, transcription=checks['transcription'],
        mutations=mutations(work, inputs, wrappers, texts) if mutate else [],
        limits=LIMITS)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--no-mutations', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-ring-', dir='/var/tmp') as tmp, \
            contextlib.redirect_stdout(sys.stderr):           # the firmware helpers print progress
        result = build(Path(tmp), mutate=not args.no_mutations)
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(not args.no_mutations, '--verify runs the mutations')
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        print('OK: %d replay cases, %d mutations rejected; raw %s' % (
            len(result['replay']), len(result['mutations']), result['link']['raw_sha256'][:16]))
    elif args.write:
        require(not args.no_mutations and not RECEIPT.exists(), 'receipt.json exists or mutations skipped')
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
