#!/usr/bin/python3 -B
"""Offline link of the pre-OS SDIO probe observer. Never packs a boot image or media.

Starts from the identity control link that ../cpu-mp-field reproduces byte for
byte (the base of ../gpu-board-facts and ../cpu-board-facts) and makes two
changes: the launcher is recompiled so that observe.h runs right before
do_bootefi_exec, and the unchanged ../../wifi-board mocha_wifi.c and probe.c,
compiled with the unmodified U-Boot recipe, are added right after it. Then:
  - object checks: mocha_wifi.o exports mocha_wifi_prepare and imports
    nothing; probe.o exports mocha_wifi_probe and imports only
    mocha_wifi_prepare; no system, coprocessor or exclusive instruction;
    indirect calls only through a register (the delay pointer);
  - link checks: only the launcher is replaced and the two objects added;
    every other input is the control's; no AP component or MP query;
  - linked checks: the Windows dispatch reaches the observer once, where
    do_bootefi_exec was; the compiler drops that call because the observer
    never returns, and no other caller of do_bootefi_exec is added or lost
    against the control link; the observer calls only puts, printf,
    video_sync_all and mocha_wifi_probe, takes the address of udelay, writes
    no pc and ends in its single WFI loop; the probe functions branch only
    among themselves; the physical block write and erase stubs still return 0;
    the CPU0-only table is embedded;
  - replay.py runs the linked observer and probe in Unicorn against
    ../../wifi-board/verify.py's card model and compares each variant with the
    pinned reference objects; then its judge and transcription self-checks;
  - mutations of observe.h and of the staged probe sources, each relinked,
    must fail the replay.
--write creates receipt.json once; --verify compares a fresh run with it.
"""
import argparse
import contextlib
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
WIFI = ROOT / 'wifi-board'

SCRIPTS = {TRIAD / 'cpu-mp-field/build.py': '9d45b0e58b1ba4656a10392e789d6d8fd7e6144ab1734d2c38adacdf1edf13c3'}
SOURCES = {
    WIFI / 'mocha_wifi.c': 'dc3ba81ac268c3bc68f64c9342a5b2d3c2083716e60394356e8b11891cbddc39',
    WIFI / 'probe.c': 'fe7014ee8d4968a6c4ba84e1963772e4402e7f3a228c4a9a21224ecdcffc43a6',
    WIFI / 'mocha_wifi.h': '3d0864ab7401b4a5b836d8aeeafb8205792372dba5c5cfe80e317decacbd54f2',
    WIFI / 'io.h': '818fde40d3d7db9afa39f8b105f8b1d7129d56f684b2f646a4ae0b3b4756413d',
}
for _path, _digest in {**SCRIPTS, **SOURCES}.items():
    if hashlib.sha256(_path.read_bytes()).hexdigest() != _digest:
        raise SystemExit(f'FAIL: pinned input changed: {_path}')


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
OBSERVER = HERE / 'observe.h'
STAGED = ('mocha_wifi.c', 'probe.c', 'mocha_wifi.h', 'io.h')
# The U-Boot recipe as it is, as ../../windows-desktop/avwifi-board/build_board.py compiles mocha_wifi.c for
# the R6 desktop firmware: -mabi=aapcs-linux keeps int-sized enums like the rest of the link (the -mabi=aapcs
# of ../gpu-board-facts would mark these objects as small-enum).
PROBE_FLAGS = ('-Werror',)
OBJECTS = {'mocha_wifi.o': ({'mocha_wifi_prepare'}, set(), {'bits32', 'set_pad', 'mocha_wifi_prepare'}),
           'probe.o': ({'mocha_wifi_probe'}, {'mocha_wifi_prepare'},
                       {'cis', 'command', 'direct', 'wait_event', 'mocha_wifi_probe'})}
OBSERVER_CALLS = ('puts', 'printf', 'video_sync_all', 'mocha_wifi_probe')
BANNED = {'mcr', 'mcr2', 'mcrr', 'mrc', 'mrc2', 'mrrc', 'cdp', 'ldc', 'stc', 'smc', 'hvc', 'svc', 'msr', 'mrs',
          'cps', 'cpsid', 'cpsie', 'wfi', 'wfe', 'sev', 'setend', 'ldrex', 'strex', 'ldrexd', 'strexd', 'clrex',
          'bkpt', 'udf', 'srsdb', 'rfeia', 'vmrs', 'vmsr'}
MARKERS = (b'probing SDMMC1 0x700b0000: power cycle, CMD0/5/3/7, CMD52/53\n\0',
           b'begin schema=wifi-probe/1\n\0', b'end result=probed sum=%08x\n\0',
           b'Mocha R7 | SDIO probe done | module power cycled | Windows will not start | hold power to turn off\n\0')


def opcodes(text):
    return re.findall(r'^[ \t]*[\da-f]+:[ \t]+[\da-f]{8}[ \t]+(\S+)(?:[ \t]+([^\n;@]*))?', text, re.M)


def object_checks(obj, name):
    exports, imports, defined = OBJECTS[name]
    require(set(run([pfx + 'nm', '-u', obj]).split()[1::2]) == imports, name + ': imports changed')
    require(set(run([pfx + 'nm', '--defined-only', '-g', obj]).split()[2::3]) == exports, name + ': exports changed')
    require(set(run([pfx + 'nm', '--defined-only', obj]).split()[2::3]) == defined, name + ': functions changed')
    dis = run([pfx + 'objdump', '-dr', obj])
    relocs = set(re.findall(r'R_ARM_\w+\s+(\S+)', dis))
    require(relocs <= defined | imports, f'{name}: relocations against {sorted(relocs - defined - imports)}')
    ops = opcodes(dis)
    names = {op for op, _ in ops}
    require(not BANNED & names, f'{name}: uses {sorted(BANNED & names)}')
    bad = [f'{op} {arg}' for op, arg in ops if (op == 'bx' and arg.strip() != 'lr') or
           (op.startswith(('mov', 'ldr', 'add', 'sub')) and re.match(r'pc\b', arg or ''))]
    require(not bad, f'{name}: writes pc {bad}')
    return dict(opcodes=sorted(names), indirect_calls=sum(1 for op, _ in ops if op == 'blx'),
                relocations=sorted(relocs))


def insert_observer(work, inputs, texts, tag):
    stage = work / tag
    stage.mkdir()
    pristine = mp.LAUNCH.read_text()
    header = '#include <mmc.h>\n#endif'
    call = '\tvideo_sync_all();\n\tstatus = do_bootefi_exec(image, NULL);'
    require(pristine.count(header) == pristine.count(call) == 1, 'launcher insertion points changed')
    launcher = stage / 'sd_diagnostic.c'
    launcher.write_text(pristine.replace(header, '#include <mmc.h>\n#include "observe.h"\n#endif')
                        .replace(call, call.replace('\n\tstatus', '\n\tmocha_show_wifi_probe();\n\tstatus')))
    for name, text in texts.items():
        (stage / name).write_text(text)
    link = list(inputs)
    obj = stage / 'diagnostic-observer.o'
    fw.compile_object(mp.RECIPE, launcher, obj, ('-DMOCHA_SD_BOARD_PE', '-I' + str(stage), '-Werror'))
    fw.replace(link, work / 'diagnostic.o', obj)
    added, checks = [], {}
    for source in ('mocha_wifi.c', 'probe.c'):
        out = stage / source.replace('.c', '.o')
        fw.compile_object(mp.RECIPE, stage / source, out, PROBE_FLAGS + ('-I' + str(stage),))
        checks[out.name] = dict(object_checks(out, out.name), sha256=sha(out))
        added.append(str(out))
    at = link.index(str(obj))
    link[at + 1:at + 1] = added
    require(link[:at] == inputs[:at] and link[at + 3:] == inputs[at + 1:] and
            inputs[at] == str(work / 'diagnostic.o') and len(link) == len(inputs) + 2,
            'more than one replaced launcher and two added probe objects')
    require(not any(re.search(r'(ap_entry|parking_v1|resident|tegra124_late|query)[.]o$', x) for x in link),
            'AP component or MP query in the link')
    return link, dict(staged_launcher_sha256=sha(launcher), launcher_object_sha256=sha(obj), objects=checks)


def callers(elf, target):
    """Functions of elf with a direct branch to target."""
    out, fn = set(), None
    for line in run([pfx + 'objdump', '-d', elf]).splitlines():
        m = re.match(r'^[\da-f]+ <([^>]+)>:$', line)
        if m:
            fn = m[1]
        elif re.search(r'\s(?:bl|b|blx)\w*\s+[\da-f]+ <%s>' % re.escape(target), line):
            out.add(fn)
    return sorted(out)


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

    require(not any(re.search(r'mocha_(ap_|smc|mp_|gpu_)|parking_v1|cpu_extra_aml|^resident_|^mocha_late', k)
                    for k in sym) and all('__wrap_' + x in sym for x in fw.WRAP) and not {
                'legacy_card_main_loop', 'start_windows', 'start_checked_sd', 'probe_write'} & sym.keys(),
            'unexpected AP, MP query or physical-media entry')
    for guard in ('__wrap_blk_dwrite', '__wrap_blk_derase'):
        require(at(guard, 8) == bytes.fromhex('0000a0e31eff2fe1'), 'physical block guard differs')
    aml = (mp.BASE / 'dsdt-1cpu.aml').read_bytes()[36:]
    require(at('cpu_aml', len(aml)) == aml and all(m in raw for m in MARKERS) and
            b'/EFI/BOOT/BOOTARM.EFI\0' in raw and b'blkmap %d:1\0' in raw,
            'CPU0 table, observer text or guarded boot path missing')
    chain = sequence('__wrap_main_loop', (*mp.SOURCE_CHAIN[:-1], 'video_sync_all', replay.OBSERVER))
    targets = [t for _, _, t in branches('__wrap_main_loop')]
    require(targets.count(replay.OBSERVER) == 1 and 'do_bootefi_exec' not in targets,
            'the launcher still reaches do_bootefi_exec or calls the observer twice')
    control = callers(work / 'control.elf', 'do_bootefi_exec')
    boot_callers = callers(elf, 'do_bootefi_exec')
    require('__wrap_main_loop' in control and boot_callers == sorted(set(control) - {'__wrap_main_loop'}),
            f'do_bootefi_exec called from {boot_callers}')
    require(callers(elf, replay.OBSERVER) == ['__wrap_main_loop'] and
            callers(elf, 'mocha_wifi_probe') == [replay.OBSERVER], 'observer or probe callers')

    observer = dis(replay.OBSERVER)
    edges = branches(replay.OBSERVER)
    calls = [t for _, op, t in edges if op == 'bl']
    require(len(calls) == len(edges) and set(calls) == set(OBSERVER_CALLS), f'observer calls {calls}')
    require(calls == ['puts', 'puts', 'video_sync_all', 'mocha_wifi_probe', 'puts'] + ['printf'] * 11 +
            ['puts', 'video_sync_all'], f'observer call order {calls}')
    chain += sequence(replay.OBSERVER, ('video_sync_all', 'mocha_wifi_probe'))
    code = [(int(a, 16), op, (arg or '').strip()) for a, op, arg in re.findall(
        r'^[ \t]*([\da-f]+):[ \t]+[\da-f]{8}[ \t]+(\S+)(?:[ \t]+([^\n;@]*))?', observer, re.M)]
    insns = [i for i in code if i[1] != '.word']
    ops = {i[1] for i in insns}
    writes_pc = [i for i in insns if re.match(r'pc\b', i[2]) or (i[1].startswith(('ldm', 'pop')) and
                                                                 re.search(r'\bpc\b', i[2]))]
    require(not (BANNED - {'wfi'}) & ops and not writes_pc and not {'blx', 'bx'} & ops,
            f'observer uses {sorted((BANNED - {"wfi"}) & ops)}, an indirect branch or writes pc')
    wfi = [i for i in insns if i[1] == 'wfi']
    end = insns[-1]
    require(len(wfi) == 1 and insns[-2] is wfi[0] and end[1] == 'b' and int(end[2].split()[0], 16) == wfi[0][0],
            'the observer does not end in its single WFI loop')
    pool = [int(arg.split()[0], 16) for _, op, arg in code if op == '.word']
    require(sym['udelay'] in pool, 'udelay is not the delay passed to the probe')

    funcs = {}
    for fn in replay.PROBE_FUNCS:
        text = dis(fn)
        out = {t for _, _, t in branches(fn)}
        require(out <= set(replay.PROBE_FUNCS), f'{fn} branches to {sorted(out - set(replay.PROBE_FUNCS))}')
        fops = {op for op, _ in opcodes(text) if op != '.word'}
        require(fops and not BANNED & fops, f'{fn} uses {sorted(BANNED & fops)}')
        funcs[fn] = dict(address=hex(sym[fn]), callees=sorted(out), indirect_calls=text.count('\tblx\t'))
    halt = dict(wfi=hex(wfi[0][0]), branch=hex(end[0]), do_bootefi_exec_callers=boot_callers,
                do_bootefi_exec_callers_in_control=control)
    return chain, calls, halt, sorted(ops), funcs


def link(work, inputs, wrappers, texts, tag):
    staged, objects = insert_observer(work, inputs, texts, 'stage-' + tag)
    sym = fw.link(work, staged, tag, wrappers)
    nm = run([pfx + 'nm', '-n', '--defined-only', work / (tag + '.elf')])
    return staged, objects, sym, nm


MUTATIONS = [
    ('a value printed twice, its neighbour left out', 'observe.h', 'v[27], v[28]);', 'v[27], v[27]);'),
    ('manufacturer and product swapped on the screen', 'observe.h', 'v[12], v[13], v[14]);',
     'v[12], v[14], v[13]);'),
    ('checksum without the rotation', 'observe.h', 'sum = (sum << 1 | sum >> 31) ^ v[i];', 'sum ^= v[i];'),
    ('Windows started after the probe', 'observe.h', '\tfor (;;)\n\t\tasm volatile("wfi");\n', ''),
    ('only the preparation, no probe', 'observe.h', 'v[0] = mocha_wifi_probe(udelay, &r);',
     '__builtin_memset(&r, 0, sizeof(r));\n\tv[0] = mocha_wifi_prepare(udelay);'),
    ('no delay passed to the probe', 'observe.h', 'mocha_wifi_probe(udelay, &r)', 'mocha_wifi_probe(NULL, &r)'),
    ('probing line not flushed before the probe', 'observe.h',
     'CMD52/53\\n");\n\tvideo_sync_all();\n', 'CMD52/53\\n");\n'),
    ('probe aimed at SDMMC3', 'io.h', '#define WIFI_SD 0x700b0000u', '#define WIFI_SD 0x700b0400u'),
    ('exit cold restart skipped', 'probe.c', 'r->restore_status = mocha_wifi_prepare(delay);',
     'r->restore_status = 0;'),
    ('WLAN power-on settling cut to 1 ms', 'mocha_wifi.c', 'delay(100000); /* OEM WLAN_PWR on settling time. */',
     'delay(1000); /* OEM WLAN_PWR on settling time. */'),
    ('CMD53 compare dropped', 'probe.c', 'if (r->cmd52_value != r->cmd53_value) return WIFI_DATA_MISMATCH;', ''),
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
            except (ValueError, SystemExit) as exc:
                verdict[layer] = str(exc)[:300]
        if verdict['replay'] is None:
            raise SystemExit(f'FAIL: mutation survived the replay: {label}')
        out.append(verdict)
    return out


LIMITS = [
    'Host linker, symbol and Unicorn checks only. No boot image was packed: ../cpu-mp-field '
    'prepare_control() checks the control link exterior in memory only. Packing a field image is a '
    'separate step and needs the owner\'s consent before any board run.',
    'The card, the SDHCI controller and the pad, clock, reset and GPIO registers are ../../wifi-board/verify.py '
    'models; identities, CIS bytes and interrupt levels are synthetic, not predictions. The replay shows the '
    'access sequence, the screen and the judge; it cannot show how the BCM4354 module or the Tegra124 '
    'registers behave on this board.',
    'The reference for each variant is the clang build that ../../wifi-board replays; the linked probe is the '
    'U-Boot GCC build of the same pinned sources. They are compared by peripheral access sequence, delays and '
    'result, not by instruction.',
    'puts, printf, video_sync_all and udelay are stubs. udelay timing on the board is not modelled; the delay '
    'arguments are checked, not the elapsed time.',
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
    texts = {'observe.h': mp.regular(OBSERVER).read_text(),
             **{n: mp.regular(WIFI / n).read_text() for n in STAGED}}
    require(all(hashlib.sha256(texts[p.name].encode()).hexdigest() == d for p, d in SOURCES.items()),
            'staged probe sources differ from the pinned files')
    inputs, wrappers, _, _ = mp.prepare_control(work)
    staged, objects, sym, nm = link(work, inputs, wrappers, texts, 'firmware')
    chain, calls, halt, observer_ops, funcs = linked_checks(work, sym, 'firmware')
    cases = replay.replay_all(work / 'firmware.bin', nm)
    checks = replay.selftest()
    names = ('_start', 'diagnostic_media', '__wrap_main_loop', replay.OBSERVER, *replay.PROBE_FUNCS, 'puts',
             'printf', 'video_sync_all', 'udelay', 'do_bootefi_exec')
    return dict(
        format='mocha-wifi-sdio-probe-1',
        scope='Offline link and replay of a pre-OS SDIO probe observer; no image, no device.',
        physical_boot=False, image_packed=False, physical_values=None,
        sources={str(p.relative_to(ROOT)): sha(p) for p in
                 (Path(__file__).resolve(), OBSERVER, HERE / 'replay.py', mp.LAUNCH,
                  TRIAD / 'cpu-mp-field/build.py', *SOURCES, *replay.PINS)},
        link=dict(control_inputs=len(inputs), inputs=len(staged), replaced=['diagnostic.o'],
                  added=['mocha_wifi.o', 'probe.o'], control_raw_sha256=mp.RAW_HASH,
                  raw_sha256=sha(work / 'firmware.bin'), map_sha256=hashlib.sha256(nm.encode()).hexdigest(),
                  **objects),
        symbols={k: hex(sym[k]) for k in names},
        linked_calls=chain, observer_calls=calls, observer_halt=halt, observer_opcodes=observer_ops,
        probe_functions=funcs,
        written_registers=[hex(a) for a in replay.WRITES],
        replay=cases, judge=checks['judge'], transcription_errors_rejected=checks['transcription_errors_rejected'],
        mutations=mutations(work, inputs, wrappers, texts) if mutate else [],
        limits=LIMITS)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--no-mutations', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-wifi-probe-', dir='/var/tmp') as tmp, \
            contextlib.redirect_stdout(sys.stderr):           # the firmware helpers print progress
        result = build(Path(tmp), mutate=not args.no_mutations)
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(not args.no_mutations, '--verify runs the mutations')
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        print('OK: %d replay variants, %d mutations rejected; raw %s' % (
            len(result['replay']), len(result['mutations']), result['link']['raw_sha256'][:16]))
    elif args.write:
        require(not args.no_mutations and not RECEIPT.exists(), 'receipt.json exists or mutations skipped')
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
