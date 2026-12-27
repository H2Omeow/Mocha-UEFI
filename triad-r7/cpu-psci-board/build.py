#!/usr/bin/python3 -B
"""Offline link of the PSCI CPU1-3 board configuration. Never packs a boot image or media.

The pipeline is ../cpu-ap-board/build.py, imported and hash-pinned: the same identity control link
(../cpu-mp-field), the same replacement of the CPU0-only publisher object, the same ap-early.c object
right after it. Staged instead of the registration-call files: ../cpu-psci-launch/ap-psci.c,
../cpu-psci-retain/ap-retain-psci.c, ap-board-psci.c and ap-publisher-psci.c (as ap-publisher.c),
compiled with -DCONFIG_MOCHA_AP_PSCI=1 in addition. Then:
  - compile refusals: the PSCI publisher without either option, ap-early.c without the owner option,
    and the CPU0-only publisher with them, must stop at #error;
  - object checks against the CPU0-only publisher object: new imports, exports, SMC only in
    mab_psci, no CP15 write added, register-range constants only in the mab_* glue (listed
    non-addresses aside), no PMC-page constant and no registration call number anywhere in it;
    ap-early.o with ../cpu-ap-board's checks;
  - linked checks: one SMC added to the whole firmware, inside mab_psci; the only added MCR is the
    ACTLR write in mach_cpu_init; D-cache enable path and SCTLR writers as in the control link; the
    glue is called only from functions of the publisher object; images embedded byte for byte;
  - psci_replay.py runs the linked mach_cpu_init, then install/remove, in Unicorn with CPU1-3 started
    by the PSCI fixture and executing the real entry and resident code;
  - mutations of ap-board-psci.c and ap-early.c, each relinked, must fail.
--write creates receipt.json once; --verify compares a fresh run with it.
"""
import argparse
import contextlib
import hashlib
import importlib.util
import json
import re
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
AB_DIR = TRIAD / 'cpu-ap-board'
SCRIPTS = {
    AB_DIR / 'build.py': '1060a2d60d164d684f3795ed5792bf2a52c1229dd3d45f026b86c00685361205',
    AB_DIR / 'replay.py': '0144bdfde8f417c623d2a2717537856c293158950b843577442a001328ee3509',
    TRIAD / 'cpu-psci-entry/check.py': '6457e652f31a74b487b4552dc68e6dab6dc1d444c7b140247a871e0ac2448159',
}
SOURCES_PINNED = {
    AB_DIR / 'ap-board.c': '80c5b7c7dd6e05d618655080ca0dbf7a2e913325faf2117f5e06326041d355a0',
    AB_DIR / 'ap-publisher.c': 'f51b3a3afad55839fe96fc0436d7d88c4ab55ca928ce982ac80b25370212de89',
    AB_DIR / 'ap-early.c': 'db26ed210baff707dadc5d84d0842f5ee59ce2950f19ef8208873a962d23e970',
    AB_DIR / 'receipt.json': '8f1c5047f082575979acbe720a7d296c36ce40a7ecb48214760701bf6b519201',
    TRIAD / 'cpu-psci-launch/ap-psci.c': '54b9e686075d943e542b52d34d549459003c4a8d2fc9a3d53bbd7d5294f03063',
    TRIAD / 'cpu-psci-launch/receipt.json': '7d7f584b5b014bd815d6674cdcca33f82750157ac65584e40bd5d9c3b96f6229',
    TRIAD / 'cpu-psci-retain/ap-retain-psci.c': 'b782f3fd28169af9eac91151a76d55c2698a4945481977e580f4cd94a6a631f1',
    TRIAD / 'cpu-psci-retain/check.py': '7f566ed748b4911dfa8fe6d674c6fb67e8692873296691f0237bef8b523293b9',
    TRIAD / 'cpu-psci-retain/receipt.json': '51913356ba9335b45cc0400f0bd74ab47336bdbb2040d2a800d90d71ee861d6f',
}
for _path, _digest in {**SCRIPTS, **SOURCES_PINNED}.items():
    if hashlib.sha256(_path.read_bytes()).hexdigest() != _digest:
        raise SystemExit(f'FAIL: pinned input changed: {_path}')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ab = load('mocha_ap_board_build', AB_DIR / 'build.py')        # imports ../cpu-ap-board/replay.py as 'replay'
pe = load('mocha_psci_entry_check', TRIAD / 'cpu-psci-entry/check.py')
sys.path.insert(0, str(HERE))
import psci_replay  # noqa: E402

psci_replay.Session.PsciAP = pe.PsciAP
lc, wc, fw, mp = ab.lc, ab.wc, ab.fw, ab.mp
require, sha, run, pfx = ab.require, ab.sha, ab.run, ab.pfx
replay = ab.replay

RECEIPT = HERE / 'receipt.json'
PUBLISHER, BOARD_C, EARLY = HERE / 'ap-publisher-psci.c', HERE / 'ap-board-psci.c', AB_DIR / 'ap-early.c'
PSCI_C, RETAIN_C = TRIAD / 'cpu-psci-launch/ap-psci.c', TRIAD / 'cpu-psci-retain/ap-retain-psci.c'
STAGED = {  # staged name -> source
    'witness-gate.c': lc.GATE_C, 'witness-fill.c': lc.FILL_C, 'ap-psci.c': PSCI_C,
    'ap-retain-psci.c': RETAIN_C, 'ap-board-psci.c': BOARD_C, 'ap-publisher.c': PUBLISHER, 'ap-early.c': EARLY,
}
FLAGS = ('-DCONFIG_MOCHA_R7=1', '-DCONFIG_MOCHA_AP_OWNER=1', '-DCONFIG_MOCHA_AP_PSCI=1')
ab.STAGED, ab.FLAGS = STAGED, FLAGS            # ab.stage() and ab.link() read these
PINS = {**ab.PINS, **SCRIPTS, **SOURCES_PINNED}
GLUE = ('mab_now_ms', 'mab_flush', 'mab_clean', 'mab_invalidate', 'mab_barrier', 'mab_non_secure', 'mab_psci',
        'mab_itargetsr0', 'mab_sgir', 'mab_boot_smp')
NOT_ADDRESSES = {
    ('winprobe_install_acpi', 0x52370000): 'MAR_GENERATION, ap-retain-psci.c (generation tag | CPU number)',
    ('winprobe_install_acpi', 0x71efffff): 'MPL_PAGE_HIGH 0xf1f00000 in ap-psci.c, compiled as '
                                           'page + 0x80000000 <= 0x71efffff (page in DRAM below the limit)',
}
PMC_PAGE = (0x7000e000, 0x7000f000)
REGISTRATION = 0x82000001


def all_constants(funcs):
    """(function, value) for every literal word, immediate and MOVW/MOVT half."""
    found = set()
    for f, ins in funcs.items():
        for _, w, op, args in ins:
            if op == '.word':
                found.add((f, w))
                continue
            for x in re.findall(r'#(-?(?:0x[0-9a-f]+|\d+))', args):
                v = int(x, 0) & 0xffffffff
                found.add((f, v << 16 if op == 'movt' else v))
    return found


def object_checks(obj, control):
    """ap-publisher.o (PSCI) against the CPU0-only publisher object it replaces."""
    def undefined(o):
        return set(run([pfx + 'nm', '-u', o]).split()[1::2])

    def exports(o):
        return sorted(run([pfx + 'nm', '--defined-only', '-g', o]).split()[2::3])
    funcs, base = ab.objdump_functions(obj), ab.objdump_functions(control)
    new_imports = sorted(undefined(obj) - undefined(control))
    require(new_imports == ['get_timer', 'memcmp', 'mocha_ap_early', 'ofnode_first_subnode', 'ofnode_next_subnode'],
            f'new imports {new_imports}')   # clock; page compare; ap-early.c record; DT /cpus walk
    require(not undefined(control) - undefined(obj), 'an import of the CPU0-only publisher disappeared')
    require(exports(obj) == exports(control) == ['winprobe_install_acpi', 'winprobe_remove_acpi'], 'exports')
    smc, mcr, actlr = ab.privileged(funcs)
    bsmc, bmcr, bactlr = ab.privileged(base)
    require(not bsmc and not bactlr, 'the CPU0-only publisher already has SMC or ACTLR writes')
    require(smc == ['mab_psci'] and mcr == bmcr and not actlr, f'SMC in {smc}, MCR in {mcr}')
    require(sum(i[2] == 'smc' for i in funcs['mab_psci']) == 1, 'mab_psci has one SMC')
    require(ab.cp15(funcs['mab_boot_smp'], 'mrc') == [(1, 0, 1)], 'mab_boot_smp reads ACTLR only')
    same = sorted(f for f in set(funcs) & set(base) if [i[1:] for i in funcs[f]] == [i[1:] for i in base[f]])
    changed = sorted(set(funcs) & set(base) - set(same))
    added = ab.mmio_constants(funcs) - ab.mmio_constants(base)
    outside = {(f, v) for f, v in added if not f.startswith('mab_')}
    require(outside == set(NOT_ADDRESSES), f'register-range constant outside the board glue: {outside}')
    consts = all_constants(funcs)
    pmc = sorted({(f, v) for f, v in consts if PMC_PAGE[0] <= v < PMC_PAGE[1] or (v >> 16 == 0x7000 and v)})
    require(not pmc, f'PMC-page constant in the PSCI publisher: {pmc}')
    reg = sorted({f for f, v in consts if v in (REGISTRATION, REGISTRATION & 0xffff0000)})
    require(not reg, f'registration call number formed in {reg}')
    return dict(new_imports=new_imports, exports=exports(obj), smc_in=smc, cp15_write_in=mcr,
                functions_identical_to_cpu0_publisher=same, functions_changed=changed,
                functions_added=sorted(set(funcs) - set(base)), functions_dropped=sorted(set(base) - set(funcs)),
                actlr_write_in=actlr, mab_boot_smp_cp15_reads=['ACTLR'],
                added_register_range_constants=sorted(f'{f}: 0x{v:08x}' for f, v in added),
                not_addresses={f'{f}: 0x{v:08x}': why for (f, v), why in sorted(NOT_ADDRESSES.items())},
                pmc_page_constants='none (0x7000e000-0x7000efff, and no MOVT 0x7000)',
                registration_call_number='not formed (0x82000001, MOVT 0x8200)'), funcs


def linked_checks(work, img, control_elf, publisher_funcs):
    """The whole linked firmware: one SMC added (mab_psci), MCR only in mach_cpu_init, glue called only
    from functions of the publisher object."""
    elf = work / 'firmware.elf'
    raw = (work / 'firmware.bin').read_bytes()
    sizes = {}
    for line in run([pfx + 'nm', '-n', '-S', '--defined-only', elf]).splitlines():
        f = line.split()
        if len(f) == 4:
            sizes.setdefault(f[3], []).append((int(f[0], 16), int(f[1], 16)))
    one = {}
    for name in (*GLUE, 'mab_resident', 'mab_entry', 'winprobe_install_acpi', 'winprobe_remove_acpi',
                 'mach_cpu_init'):
        entries = sizes.get(name, [])
        if name == 'mab_flush' and not entries:                      # may be inlined into the glue
            continue
        require(len(entries) == 1, f'linked symbol {name}: {entries}')
        one[name] = entries[0]
    funcs, base = ab.objdump_functions(elf), ab.objdump_functions(control_elf)
    smc, mcr, actlr = ab.privileged(funcs)
    bsmc, bmcr, _ = ab.privileged(base)
    require(smc == sorted([*bsmc, 'mab_psci']) and 'mab_psci' not in bsmc, f'SMC in {smc}')
    require(sum(i[2] == 'smc' for i in funcs['mab_psci']) == 1, 'mab_psci has one SMC')
    require(mcr == sorted([*bmcr, 'mach_cpu_init']) and actlr == ['mach_cpu_init'], f'MCR in {mcr}')
    order = dict(mach_cpu_init=ab.callers_of(funcs, 'mach_cpu_init'),
                 dcache_enable=ab.callers_of(funcs, 'dcache_enable'),
                 enable_caches=ab.callers_of(funcs, 'enable_caches'))
    require(order['mach_cpu_init'] == ['board_init_f'], f'mach_cpu_init called from {order["mach_cpu_init"]}')
    require(all(order[k] == ab.callers_of(base, k) for k in ('dcache_enable', 'enable_caches')),
            'D-cache enable path changed')
    require(ab.sctlr_writers(funcs) == ab.sctlr_writers(base), 'SCTLR writers changed')
    before = ab.entry_path(funcs)
    callers = {}
    for f, ins in funcs.items():
        for _, _, op, args in ins:
            m = re.search(r'<(mab_[a-z0-9_]+)(?:\+0x[0-9a-f]+)?>', args)
            if m and op in ('bl', 'b', 'blx') and m[1] != f:
                callers.setdefault(m[1], set()).add(f)
    outside = {k: sorted(v - set(publisher_funcs)) for k, v in callers.items() if v - set(publisher_funcs)}
    require(not outside, f'glue reached from outside the publisher: {outside}')
    data = {}
    for line in run([pfx + 'objdump', '-h', elf]).splitlines():
        f = line.split()
        if len(f) >= 6 and f[1].startswith('.'):
            data[f[1]] = (int(f[3], 16), int(f[5], 16), int(f[2], 16))
    elf_bytes = elf.read_bytes()
    for name, image in (('mab_resident', img['resident']), ('mab_entry', img['entry'])):
        addr, size = one[name]
        require(size == len(image), f'{name} size')
        loc = next(((vma, off) for vma, off, sz in data.values() if vma <= addr < vma + sz), None)
        require(loc is not None, f'{name} section')
        at = loc[1] + addr - loc[0]
        require(elf_bytes[at:at + size] == image, f'{name} bytes in the ELF')
        require(raw.count(image) == 1, f'{name} once in the raw image')
    return dict(smc_functions=smc, control_smc_functions=bsmc, mcr_functions=mcr, actlr_write_in=actlr,
                callers=order, sctlr_write_in=ab.sctlr_writers(funcs), before_mach_cpu_init=before,
                glue_callers={k: sorted(v) for k, v in sorted(callers.items())}, embedded_images_exact=True,
                symbols={k: hex(v[0]) for k, v in sorted(one.items())}), one


def replay_linked(work, nm, dt, img, one):
    names = (lc.enum(PSCI_C.read_text(), 'mpl_result', 'MPL_'), lc.enum(lc.GATE_C.read_text(), 'mwg_result', 'MWG_'))
    one = dict(one, mab_smc=one['mab_psci'])      # the base session hooks the one SMC of the glue by this name
    return psci_replay.Linked(work / 'firmware.bin', nm, dt.read_bytes(), img, one, lc, wc, names)


def link_and_check(work, control_inputs, wrappers, img, dt, texts=None, tag='firmware'):
    staged, (obj, early), inputs, _ = ab.link(work, control_inputs, wrappers, img, texts, tag=tag)
    objects, pfuncs = object_checks(obj, work / 'ownerless-acpi.o')
    objects['ap_early'] = ab.early_checks(early)
    linked, one = linked_checks(work, img, work / 'control.elf', pfuncs)
    nm = run([pfx + 'nm', '-n', '--defined-only', work / 'firmware.elf'])
    cases = replay_linked(work, nm, dt, img, one).run_all()
    return staged, (obj, early), inputs, nm, objects, linked, cases


def derivation(old, new, label):
    import difflib
    lines = list(difflib.unified_diff(old.read_text().splitlines(), new.read_text().splitlines(),
                                      label, new.name, n=0, lineterm=''))
    code = [x for x in lines if x[:1] in '+-' and x[:3] not in ('---', '+++')
            and not x[1:].lstrip().startswith(('*', '/*'))]
    return dict(removed=sum(x[:1] == '-' for x in code), added=sum(x[:1] == '+' for x in code), code_lines=code)


def build(work, mutate=True):
    for path, digest in PINS.items():
        require(sha(path) == digest, f'pinned input changed: {path}')
    img = ab.images(work)
    control_inputs, wrappers, dt, _ = mp.prepare_control(work)
    ab.stage(work, img)                                  # for the refusal compiles
    inc = ab.include_flags(work)
    refusals = dict(
        psci_publisher_without_psci_option=ab.refused(
            work, work / 'ap-publisher.c', ('-DCONFIG_MOCHA_R7=1', '-DCONFIG_MOCHA_AP_OWNER=1', *inc)),
        psci_publisher_without_owner_option=ab.refused(
            work, work / 'ap-publisher.c', ('-DCONFIG_MOCHA_R7=1', '-DCONFIG_MOCHA_AP_PSCI=1', *inc)),
        ap_early_without_option=ab.refused(work, work / 'ap-early.c', ('-DCONFIG_MOCHA_R7=1', *inc)),
        cpu0_entry_with_options=ab.refused(work, ab.CPU0_ENTRY, (*FLAGS, *inc)),
    )
    staged, (obj, early), inputs, nm, objects, linked, cases = link_and_check(
        work, control_inputs, wrappers, img, dt)
    result = dict(
        schema='mocha-psci-board/1',
        status='Host link and replay only. No boot image was packed; nothing ran on a device.',
        sources={str(p.relative_to(ROOT)): sha(p) for p in (PUBLISHER, BOARD_C, HERE / 'build.py',
                                                            HERE / 'psci_replay.py', HERE / 'PLAN.md')},
        pinned_inputs={str(p.relative_to(ROOT)): d for p, d in sorted(PINS.items(), key=lambda x: str(x[0]))},
        derivation={'ap-board-psci.c': derivation(AB_DIR / 'ap-board.c', BOARD_C, '../cpu-ap-board/ap-board.c'),
                    'ap-publisher-psci.c': derivation(AB_DIR / 'ap-publisher.c', PUBLISHER,
                                                      '../cpu-ap-board/ap-publisher.c')},
        staged=staged, compile_flags=list(FLAGS), compile_refusals=refusals,
        images=dict(resident_sha256=hashlib.sha256(img['resident']).hexdigest(), resident_bytes=len(img['resident']),
                    resident_wait=hex(img['wait']), entry_sha256=hashlib.sha256(img['entry']).hexdigest(),
                    entry_bytes=len(img['entry']), entry_pages_offset=hex(img['pages'])),
        link=dict(control_inputs=len(control_inputs), inputs=len(inputs), replaced=['ownerless-acpi.o'],
                  added=['ap-early.o, right after the publisher'], object_sha256=sha(obj),
                  early_object_sha256=sha(early), raw_sha256=sha(work / 'firmware.bin'),
                  map_sha256=hashlib.sha256(nm.encode()).hexdigest()),
        object_checks=objects, linked_checks=linked, replay=cases, limits=LIMITS)
    if mutate:
        result['mutations'] = mutations(work, control_inputs, wrappers, img, dt)
    return result


LIMITS = [
    'The PSCI side is a fixture: which version the tablet reports and what its CPU_ON returns are unknown '
    'until read on the board. The fixture overwrites r1-r3, ip and lr on return; what the real earlier '
    'firmware preserves is unknown.',
    'Unicorn replay with the models of ../cpu-ap-board/replay.py (EFI services, console, clock, cache '
    'maintenance, HIDREV, MC, GICD); CPU1-3 enter in the CPU_ON state of ../cpu-psci-entry; power-up, SGI '
    'delivery, coherency and timing are models.',
    'The CPU0 ACTLR.SMP limits of ../cpu-ap-board apply unchanged (ap-early.c is the same file).',
    'No boot image was packed. Packing a field image is a separate step and needs the owner\'s consent '
    'before any board run; EXPERIMENT-HOLDS.md applies.',
]

AB_MUT = {label: (name, old, new) for label, name, old, new in ab.MUTATIONS}
MUTATIONS = [
    ('PSCI call with r1 and r2 swapped', 'ap-board-psci.c',
     '\tregister u32 r1 asm("r1") = arg1;\n\tregister u32 r2 asm("r2") = arg2;',
     '\tregister u32 r1 asm("r1") = arg2;\n\tregister u32 r2 asm("r2") = arg1;'),
    ('PSCI call without r3 (context_id)', 'ap-board-psci.c',
     '\tregister u32 r3 asm("r3") = arg3;', '\tregister u32 r3 asm("r3") = 0;\n\t(void)arg3;'),
    ('lr not declared as changed by the call', 'ap-board-psci.c',
     '\t\t     : : "ip", "lr", "memory", "cc");', '\t\t     : : "ip", "memory", "cc");'),
    ('result taken from r1', 'ap-board-psci.c', '\treturn r0;\n}', '\treturn r1;\n}'),
    ('gate invalidates an empty range', 'ap-board-psci.c', *AB_MUT['gate invalidates an empty range'][1:]),
    ('clean without widening to cache lines', 'ap-board-psci.c',
     *AB_MUT['clean without widening to cache lines'][1:]),
    ('publisher ignores the ACTLR.SMP it reads', 'ap-board-psci.c',
     *AB_MUT['publisher ignores the ACTLR.SMP it reads'][1:]),
    ('SGI through GICD_SGIR + 4', 'ap-board-psci.c', *AB_MUT['SGI through GICD_SGIR + 4'][1:]),
    ('publisher prints the record out of order', 'ap-board-psci.c',
     *AB_MUT['publisher prints the record out of order'][1:]),
    *[(label, name, old, new) for label, name, old, new in ab.MUTATIONS if name == 'ap-early.c'],
]


def mutations(work, control_inputs, wrappers, img, dt):
    out = []
    for i, (label, name, old, new) in enumerate(MUTATIONS):
        text = STAGED[name].read_text()
        require(text.count(old) == 1, f'mutation anchor missing: {label}')
        try:
            link_and_check(work, control_inputs, wrappers, img, dt, {name: text.replace(old, new)}, tag=f'mut{i}')
        except (ValueError, replay.Failure) as exc:
            out.append(dict(mutation=label, file=name, rejected_by=str(exc)[:300]))
            continue
        raise SystemExit(f'FAIL: mutation survived: {label}')
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--no-mutations', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-psci-board-', dir='/var/tmp') as tmp, \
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
