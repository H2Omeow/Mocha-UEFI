#!/usr/bin/python3 -B
"""Offline link of the gated, read-only GK20A BOOT_0 observer. Never packs a boot image or media.

Starts from the identity control link that ../cpu-mp-field reproduces byte for
byte, as ../gpu-board-facts does, and makes the same kind of change: the
launcher is recompiled so that observe.h runs right before do_bootefi_exec,
and three objects are added right after it: the snapshot reader
(../gpu-board-facts/gpu-facts.c, unchanged), the gate (gate.c) and the BOOT_0
reader (boot0-read.c). Then:
  - object checks: each added object has no imports and exports one name;
  - link checks: only the launcher is replaced and the three objects added;
    every other input is the control's; no AP component or MP query;
  - linked checks: the Windows dispatch reaches the observer once, right
    before do_bootefi_exec; the observer calls only the console, delay and
    I2C routines and the three added functions, with no indirect branch; the
    gate and both readers call nothing; the snapshot reader has no MCR, SMC,
    barrier, store or similar; the BOOT_0 reader is one load and a return,
    and the image calls it once and holds no pointer to it; the physical
    block write and erase stubs still return 0; the CPU0-only table is there;
  - replay.py runs the linked gate against the host decoders on more than
    70,000 value sets, runs the linked observer in Unicorn on synthetic
    fixtures, then its decoder and transcription self-checks;
  - mutations of gate.c, boot0-read.c and observe.h, each relinked, must fail
    the replay.
--write creates receipt.json once; --verify compares a fresh run with it.
"""
import argparse
import contextlib
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import struct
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
import replay  # noqa: E402  (checks its own pinned inputs on import)

RECEIPT = HERE / 'receipt.json'
FACTS = TRIAD / 'gpu-board-facts/gpu-facts.c'
GATE, BOOT0, OBSERVER = HERE / 'gate.c', HERE / 'boot0-read.c', HERE / 'observe.h'
FLAGS = ('-march=armv7-a', '-marm', '-mabi=aapcs', '-mfloat-abi=soft', '-ffixed-r9', '-fno-pie',
         '-fno-pic', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables', '-fno-jump-tables',
         '-ffreestanding', '-Werror')
ADDED = (('gpu-facts.c', 'gpu-facts.o', 'mocha_gpu_facts'), ('gate.c', 'gate.o', 'mocha_gpu_gate'),
         ('boot0-read.c', 'boot0-read.o', 'mocha_gpu_boot0'))
OBSERVER_CALLS = ('puts', 'printf', 'video_sync_all', 'udelay', 'mocha_gpu_facts', 'i2c_get_chip_for_busnum',
                  'dm_i2c_reg_read', 'mocha_gpu_gate', 'mocha_gpu_boot0')
BANNED = {'mcr', 'mcrr', 'smc', 'hvc', 'svc', 'msr', 'cpsid', 'cpsie', 'wfi', 'wfe', 'sev', 'dsb', 'dmb',
          'isb', 'stm', 'push', 'strb', 'strh', 'strd', 'blx', 'bl'}
GATE_BANNED = BANNED - {'push'}      # the gate may keep a frame; replay.py checks where it stores
BOOT0_OPS = {'mov', 'movw', 'movt', 'ldr', 'bx'}
MARKERS = (b'reading 6 registers\n\0', b'begin schema=gpu-boot0/1\n\0', b'reading PMIC 0x58 on I2C bus 0\n\0',
           b'gate=%08x\n\0', b'reading GK20A BOOT_0 at 57000000\n\0', b'gk20a boot0=%08x\n\0',
           b'end result=read sum=%08x\n\0', b'end result=skipped sum=%08x\n\0',
           b'Mocha R7 | read only | Windows continues in 30 seconds\n\0')


def insert_observer(work, inputs, texts, tag):
    stage = work / tag
    stage.mkdir()
    pristine = mp.LAUNCH.read_text()
    header = '#include <mmc.h>\n#endif'
    call = '\tvideo_sync_all();\n\tstatus = do_bootefi_exec(image, NULL);'
    require(pristine.count(header) == pristine.count(call) == 1, 'launcher insertion points changed')
    launcher = stage / 'sd_diagnostic.c'
    launcher.write_text(pristine.replace(header, '#include <mmc.h>\n#include "observe.h"\n#endif')
                        .replace(call, call.replace('\n\tstatus', '\n\tmocha_show_gpu_boot0();\n\tstatus')))
    for name, text in texts.items():
        (stage / name).write_text(text)
    link = list(inputs)
    obj = stage / 'diagnostic-observer.o'
    fw.compile_object(mp.RECIPE, launcher, obj, ('-DMOCHA_SD_BOARD_PE', '-Werror'))
    fw.replace(link, work / 'diagnostic.o', obj)
    objects = dict(staged_launcher_sha256=sha(launcher), launcher_object_sha256=sha(obj))
    added = []
    for source, name, export in ADDED:
        o = stage / name
        fw.compile_object(mp.RECIPE, stage / source, o, FLAGS)
        require(not run([pfx + 'nm', '-u', o]).strip(), f'{name} depends on an external routine')
        require(run([pfx + 'nm', '--defined-only', '-g', o]).split()[2::3] == [export],
                f'{name} must export {export} only')
        objects[name.replace('.o', '').replace('-', '_') + '_object_sha256'] = sha(o)
        added.append(str(o))
    at = link.index(str(obj))
    link[at + 1:at + 1] = added
    require(link[:at] == inputs[:at] and link[at + 1 + len(added):] == inputs[at + 1:] and
            inputs[at] == str(work / 'diagnostic.o') and len(link) == len(inputs) + len(added),
            'more than one replaced launcher and three added objects')
    require(not any(re.search(r'(ap_entry|parking_v1|resident|tegra124_late|query)[.]o$', x) for x in link),
            'AP component or MP query in the link')
    return link, objects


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

    def opcodes(fn):
        return re.findall(r'^\s*[\da-f]+:\s+[\da-f]{8}\s+(\w+)', dis(fn), re.M)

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
    chain = sequence('__wrap_main_loop', (*mp.SOURCE_CHAIN[:-1], 'video_sync_all', 'mocha_show_gpu_boot0',
                                         mp.SOURCE_CHAIN[-1]))
    targets = [t for _, _, t in branches('__wrap_main_loop')]
    require(targets.count('mocha_show_gpu_boot0') == targets.count('do_bootefi_exec') == 1, 'ambiguous dispatch')
    observer = dis('mocha_show_gpu_boot0')
    callees = [t for _, _, t in branches('mocha_show_gpu_boot0')]
    require(set(callees) == set(OBSERVER_CALLS), f'observer calls {sorted(set(callees))}')
    require(callees.count('mocha_gpu_gate') == callees.count('mocha_gpu_boot0') == 1,
            'observer must call the gate and the BOOT_0 reader once each')
    require(not re.search(r'\sblx\s+r\d|\sbx\s+r(?!14\b)\d|\smov\s+pc,|\sldr\s+pc,|\sldm\w*\s+[^\n]*pc',
                          observer.replace('bx\tlr', 'ret')), 'indirect branch in the observer')
    chain += sequence('mocha_show_gpu_boot0', ('puts', 'video_sync_all', 'mocha_gpu_facts', 'puts', 'printf',
                                               'puts', 'video_sync_all', 'i2c_get_chip_for_busnum',
                                               'dm_i2c_reg_read', 'printf', 'mocha_gpu_gate', 'printf', 'puts',
                                               'video_sync_all', 'mocha_gpu_boot0', 'printf', 'puts',
                                               'video_sync_all', 'udelay'))
    for fn in ('mocha_gpu_facts', 'mocha_gpu_gate', 'mocha_gpu_boot0'):
        require(not branches(fn), fn + ' branches out')
    facts_ops, gate_ops, boot0_ops = (opcodes(fn) for fn in ('mocha_gpu_facts', 'mocha_gpu_gate',
                                                              'mocha_gpu_boot0'))
    require(facts_ops and not BANNED & set(facts_ops), f'snapshot reader uses {sorted(BANNED & set(facts_ops))}')
    require(gate_ops and not GATE_BANNED & set(gate_ops), f'gate uses {sorted(GATE_BANNED & set(gate_ops))}')
    require(set(boot0_ops) <= BOOT0_OPS and boot0_ops.count('ldr') == 1 and boot0_ops[-1] == 'bx',
            f'BOOT_0 reader is {boot0_ops}')
    # Whole image: the BOOT_0 reader and the gate have one caller, the observer, and no stored address.
    whole = run([pfx + 'objdump', '-d', '--no-show-raw-insn', elf])
    for fn in ('mocha_gpu_gate', 'mocha_gpu_boot0'):
        refs = re.findall(r'^\s*[\da-f]+:\s+(\w+)\s+[\da-f]+ <' + fn + r'>$', whole, re.M)
        require(refs == ['bl'], f'{fn} referenced by {refs}')
        require(struct.pack('<I', sym[fn]) not in raw and struct.pack('<I', sym[fn] | 1) not in raw,
                f'an address of {fn} is stored in the image')
    return chain, callees, dict(snapshot_reader=sorted(set(facts_ops)), gate=sorted(set(gate_ops)),
                                boot0_reader=boot0_ops)


def link(work, inputs, wrappers, texts, tag):
    staged, objects = insert_observer(work, inputs, texts, 'stage-' + tag)
    sym = fw.link(work, staged, tag, wrappers)
    nm = run([pfx + 'nm', '-n', '--defined-only', work / (tag + '.elf')])
    return staged, objects, sym, nm


MUTATIONS = [
    ('BOOT_0 read whatever the gate says', 'observe.h', '\tif (!gate) {\n', '\tif (1) {\n'),
    ('gate inverted', 'observe.h', '\tif (!gate) {\n', '\tif (gate) {\n'),
    ('gate not called', 'observe.h', '\tgate = mocha_gpu_gate(f);\n', '\tgate = 0;\n'),
    ('BOOT_0 read twice', 'observe.h', '\t\tboot0 = mocha_gpu_boot0();\n',
     '\t\tboot0 = mocha_gpu_boot0();\n\t\tboot0 ^= mocha_gpu_boot0();\n'),
    ('BOOT_0 read before its line is flushed', 'observe.h', '\t\tvideo_sync_all();\n\t\tboot0 = mocha_gpu_boot0();\n',
     '\t\tboot0 = mocha_gpu_boot0();\n\t\tvideo_sync_all();\n'),
    ('BOOT_0 read at offset 4', 'boot0-read.c', '*(volatile const mgb_u32 *)0x57000000;',
     '*(volatile const mgb_u32 *)0x57000004;'),
    ('BOOT_0 reader writes the aperture', 'boot0-read.c', '\treturn *(volatile const mgb_u32 *)0x57000000;',
     '\t*(volatile mgb_u32 *)0x57000000 = 0;\n\treturn *(volatile const mgb_u32 *)0x57000000;'),
    ('gate ignores the hot reset status', 'gate.c', '\tif (f[MGG_HOTRST_STAT1] >> 2 & 1)\n\t\tgate |= 1u << 7;\n',
     ''),
    ('gate ignores the rail clamp', 'gate.c', '\tif (f[MGG_RG] & 1)\n\t\tgate |= 1u << 2;\n', ''),
    ('gate reads the reset bit one place off', 'gate.c', 'f[MGG_RST_X] >> 24 & 1', 'f[MGG_RST_X] >> 23 & 1'),
    ('gate takes one pll_p_out5 bit for both', 'gate.c', '(f[MGG_PLLP_OUTC] >> 16 & 3) != 3',
     '!(f[MGG_PLLP_OUTC] >> 17 & 1)'),
    ('gate ignores a failed PMIC lookup', 'gate.c', '\tif (f[MGG_CHIP])\t\t\t/* lookup failed: nothing was read */\n'
     '\t\treturn 0;\n', ''),
    ('gate checks the first topology byte only', 'gate.c', '(f[MGG_R44] | f[MGG_R44_AGAIN]) & 0x20',
     'f[MGG_R44] & 0x20'),
    ('gate ignores voltage drift between samples', 'gate.c',
     'f[MGG_R28] != f[MGG_R28_AGAIN] || f[MGG_R2B] != f[MGG_R2B_AGAIN]', 'f[MGG_R28] != f[MGG_R28_AGAIN]'),
    ('gate voltage window up to 1.5 V', 'gate.c', 'uv <= 1400000', 'uv <= 1500000'),
    ('gate reads ACTIVE from the sleep bits', 'gate.c', '!(f[MGG_R28] & 0x03)', '!(f[MGG_R28] & 0x0c)'),
    ('gate value not printed', 'observe.h', '\tprintf("gate=%08x\\n", gate);\n', ''),
    ('checksum skips BOOT_0', 'observe.h', '\tsum = (sum << 1 | sum >> 31) ^ boot0;\n', ''),
    ('end words swapped', 'observe.h', 'printf("end result=skipped sum=%08x\\n", sum);',
     'printf("end result=read sum=%08x\\n", sum);'),
    ('registers line flushed after the loads', 'observe.h',
     '\tputs("reading 6 registers\\n");\n\tvideo_sync_all();\n\tmocha_gpu_facts(f);',
     '\tputs("reading 6 registers\\n");\n\tmocha_gpu_facts(f);\n\tvideo_sync_all();'),
    ('delay shortened to 3 seconds', 'observe.h', 'mdelay(30000);', 'mdelay(3000);'),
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
        out.append(verdict)
    return out


LIMITS = [
    'Host linker, symbol and Unicorn checks only. No boot image was packed: ../cpu-mp-field '
    'prepare_control() checks the control link exterior in memory only. Packing a field image is a '
    'separate step and needs the owner\'s consent before any board run.',
    'Replay values are synthetic, not predictions. The replay shows which addresses are read, in which '
    'order, under which printed values, and how they are shown; it cannot show that any address is '
    'readable in non-secure state on this board.',
    'The gate is a necessary condition taken from the stock order (power_on, then the gpu_ref and '
    'pll_p_out5 clocks, then gk20a_pm_finalize_poweron), not a proof that the BOOT_0 load completes. '
    'Before its BOOT_0 read the stock driver also writes the GK20A interrupt masks and resets the PRI '
    'ring (gk20a.c:821-843); this observer does neither. A load that does not complete stops the CPU '
    'with the flushed "reading GK20A BOOT_0" line last on the screen.',
    'The gate sees one snapshot. Nothing holds the state between the snapshot and the load, and the '
    'firmware running before Windows is not known to touch the GPU partition in that interval.',
    'The I2C path below dm_i2c_reg_read() is the unmodified control object code; it is stubbed in the '
    'replay, not emulated.',
    'Register meanings come from the stock kernel source and the decoders of ../gpu-pwr-clock, '
    '../gpu-smps45-state and ../gpu-upstream; the Tegra124 TRM was not checked here.',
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
    require(sha(mp.regular(FACTS)) == replay.PINNED[FACTS], 'snapshot reader changed')
    texts = {'gpu-facts.c': FACTS.read_text(), 'gate.c': mp.regular(GATE).read_text(),
             'boot0-read.c': mp.regular(BOOT0).read_text(), 'observe.h': mp.regular(OBSERVER).read_text()}
    inputs, wrappers, _, _ = mp.prepare_control(work)
    staged, objects, sym, nm = link(work, inputs, wrappers, texts, 'firmware')
    chain, callees, ops = linked_checks(work, sym, 'firmware')
    cases = replay.replay_all(work / 'firmware.bin', nm)
    checks = replay.selftest()
    names = ('_start', 'diagnostic_media', '__wrap_main_loop', 'mocha_show_gpu_boot0', 'mocha_gpu_facts',
             'mocha_gpu_gate', 'mocha_gpu_boot0', 'puts', 'printf', 'video_sync_all', 'udelay',
             'i2c_get_chip_for_busnum', 'dm_i2c_reg_read', 'dm_i2c_read', 'do_bootefi_exec')
    return dict(
        format='mocha-gpu-boot0-read-1',
        scope='Offline link and replay of a gated read-only GK20A BOOT_0 observer; no image, no device.',
        physical_boot=False, image_packed=False, physical_values=None,
        sources={str(p.relative_to(ROOT)): sha(p) for p in
                 (Path(__file__).resolve(), GATE, BOOT0, OBSERVER, HERE / 'replay.py', FACTS,
                  TRIAD / 'gpu-board-facts/replay.py', mp.LAUNCH, TRIAD / 'cpu-mp-field/build.py',
                  *replay.DECODERS)},
        link=dict(control_inputs=len(inputs), inputs=len(staged), replaced=['diagnostic.o'],
                  added=[o for _, o, _ in ADDED], control_raw_sha256=mp.RAW_HASH,
                  raw_sha256=sha(work / 'firmware.bin'), map_sha256=hashlib.sha256(nm.encode()).hexdigest(),
                  **objects),
        symbols={k: hex(sym[k]) for k in names},
        linked_calls=chain, observer_callees=callees, opcodes=ops,
        replay=cases['observer'], gate_crosscheck=cases['gate'],
        decoder=checks['decoder'], transcription=checks['transcription'],
        mutations=mutations(work, inputs, wrappers, texts) if mutate else [],
        limits=LIMITS)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--no-mutations', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-boot0-', dir='/var/tmp') as tmp, \
            contextlib.redirect_stdout(sys.stderr):           # the firmware helpers print progress
        result = build(Path(tmp), mutate=not args.no_mutations)
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(not args.no_mutations, '--verify runs the mutations')
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        print('OK: %d replay cases, %d gate cases, %d mutations rejected; raw %s' % (
            len(result['replay']), result['gate_crosscheck']['cases'], len(result['mutations']),
            result['link']['raw_sha256'][:16]))
    elif args.write:
        require(not args.no_mutations and not RECEIPT.exists(), 'receipt.json exists or mutations skipped')
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
