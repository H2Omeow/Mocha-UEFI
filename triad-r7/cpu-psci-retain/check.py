#!/usr/bin/python3 -B
"""Host replay of parking-page lifetime around the PSCI CPU_ON launch (ap-retain-psci.c).

The harness is ../cpu-ap-retain/check.py, imported and hash-pinned: its U-Boot session (page arena
allocator, configuration table, before-ExitBootServices event, cache cleaning to a separate DRAM view),
the "reuse" step that fills every free page with 0xde, and the spurious wake of every started AP. Two
of its classes are replaced here (rc.Session and rc.LaunchWorld are rebound for this process only):
  - the launch platform is ../cpu-psci-launch's: a PSCI conduit instead of the registration call and
    the PMC. Its PSCI callback answers PSCI_VERSION from the fixture and, when CPU_ON returns 0, starts
    that AP at the given entry with r0 = context_id in the CPU_ON entry state (../cpu-psci-entry);
  - each install also checks that no PSCI call comes before the boot CPU SMP step, and that every
    CPU_ON names CPU0's parking page +0x800 and the target's own page.

Mutated copies of ap-retain-psci.c must each fail; the control build frees the pages as the
CPU0-only publisher would and must be caught by the spurious wake. The fragment is cross-compiled for
ARMv7-A and scanned with ../cpu-ap-retain's scan. Prints a JSON receipt; --verify compares it with
receipt.json, --write creates it once. Nothing here touches a device.
"""
import argparse
import ctypes
import difflib
import hashlib
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = HERE.parents[1]
OWN_PINS = {
    TRIAD / 'cpu-ap-retain/check.py': '97edf845a5983c7e58b50e6514ac91bbdf7e6227c29e443c71ff12b2a36eca11',
    TRIAD / 'cpu-ap-retain/ap-retain.c': '6ffdf6f7e213d919fc03336e06e572466237e276c7616762fe7efb06f58a9d1d',
    TRIAD / 'cpu-ap-retain/receipt.json': '5e9b78ea017ab1fc657deba12fea6cde75a4a147a9aec4866a908bfb318501a7',
    TRIAD / 'cpu-psci-launch/check.py': '83a3525893762fe82626c044fe0dc123c248575117c1fe57a9da8760a3d3efc6',
    TRIAD / 'cpu-psci-launch/ap-psci.c': '54b9e686075d943e542b52d34d549459003c4a8d2fc9a3d53bbd7d5294f03063',
    TRIAD / 'cpu-psci-launch/receipt.json': '7d7f584b5b014bd815d6674cdcca33f82750157ac65584e40bd5d9c3b96f6229',
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


for _path, _digest in OWN_PINS.items():
    if sha(_path) != _digest:
        raise SystemExit(f'pinned input changed: {_path.relative_to(ROOT)}')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rc = load('ap_retain_check', TRIAD / 'cpu-ap-retain/check.py')
pl = load('psci_launch_check', TRIAD / 'cpu-psci-launch/check.py')
lc, wc, hg, require = rc.lc, rc.wc, rc.hg, rc.require

RETAIN = HERE / 'ap-retain-psci.c'
RETAIN_OLD = TRIAD / 'cpu-ap-retain/ap-retain.c'
PSCI_C = TRIAD / 'cpu-psci-launch/ap-psci.c'
RECEIPT = HERE / 'receipt.json'
VERSION, CPU_ON = pl.VERSION, pl.CPU_ON

HOST_API = rc.HOST_API
for _old, _new in (('const struct mal_platform *l', 'const struct mpl_platform *l'),
                   ('const struct mal_entry *e', 'const struct mpl_entry *e')):
    require(HOST_API.count(_old) == 1, f'host API anchor missing: {_old}')
    HOST_API = HOST_API.replace(_old, _new)


def build(work, tag, texts):
    shim = 'static uintptr_t origin;\n#define nomap_to_sysmem(p) (0x84000000u + (u32)((uintptr_t)(p)-origin))'
    source = '\n'.join([hg.ENV, *wc.production(shim), *rc.u_boot_parts(), rc.HOST_PRE, texts['gate'],
                        texts['fill'], texts['psci'], texts['retain'], HOST_API])
    lib = ctypes.CDLL(str(hg.native(work, 'psci-retain-' + tag, source, flags=('-shared', '-fPIC'))))
    P = ctypes.POINTER
    lib.host_reset.argtypes, lib.host_reset.restype = [P(rc.HostEfi)], ctypes.c_size_t
    lib.host_setup.argtypes = [P(pl.MplPlatform), P(wc.Platform), P(wc.Resident), P(pl.MplEntry),
                               ctypes.c_uint32, rc.SMP]
    lib.host_install.argtypes, lib.host_install.restype = [P(rc.WinprobeAcpi), ctypes.c_uint32], ctypes.c_uint64
    lib.host_remove.argtypes, lib.host_remove.restype = [P(rc.WinprobeAcpi)], ctypes.c_uint64
    lib.host_kept.restype = ctypes.c_uint64
    lib.host_abi.restype = ctypes.c_uint32
    abi = lib.host_abi()
    require((abi & 0xff, abi >> 8) == (ctypes.sizeof(rc.HostEfi), ctypes.sizeof(rc.WinprobeAcpi)), 'ctypes ABI')
    return lib


class PsciWorld(rc.LaunchWorld):
    """rc.LaunchWorld with ../cpu-psci-launch's PSCI conduit as the launch platform."""

    psci = pl.World.psci

    def __init__(self, session, case):
        super().__init__(session, case)
        self.entry = pl.MplEntry(ctypes.addressof(self.ecode), len(self.entry_raw), session.pages_offset)
        g = self.guard
        self.pkeep = [lc.CLEAN(g(self.clean)), wc.BAR(g(self.l_barrier)), lc.NS(g(self.non_secure, False)),
                      pl.PSCI(g(self.psci, pl.INVALID))]
        self.lplat = pl.MplPlatform(*self.pkeep, None)


class PsciSession(rc.Session):
    def do_install(self, opts, names):
        first = len(self.events)
        acpi, out = super().do_install(opts, names)
        ev = self.events[first:]
        kinds = [e[0] for e in ev]
        require('psci' not in kinds or 'boot_smp' in kinds[:kinds.index('psci')],
                'PSCI call before the boot CPU SMP step')
        calls = []
        for e in ev:
            if e[0] != 'psci':
                continue
            if e[1] == VERSION:
                require(e[2:] == (0, 0, 0), f'PSCI_VERSION arguments {e[2:]}')
                calls.append('VERSION')
            else:
                w = self.world
                require(e[1] == CPU_ON and e[3] == w.page_pa[0] + 0x800 and e[4] == w.page_pa[e[2]],
                        f'CPU_ON arguments {e[1:]}')
                calls.append(f'ON {e[2]}')
        out['psci'] = calls
        return acpi, out


rc.LaunchWorld, rc.Session = PsciWorld, PsciSession      # rc.run_scenario builds these

S, REF, OK3 = 'STARTED', 'ON_REFUSED', ['OK'] * 3
ALL_ON = ['VERSION', 'ON 1', 'ON 2', 'ON 3']
LAUNCHED = dict(status='SUCCESS', smc=0, toggles=[], psci=ALL_ON, launch=[S] * 3, gate=OK3, sgis=3,
                cpus=[0, 1, 2, 3], kept='parking#1', freed=[], aps=dict(CPU1='wait', CPU2='wait', CPU3='wait'))
CPU0_ONLY = dict(status='SUCCESS', smc=0, toggles=[], psci=[], launch=None, gate=None, sgis=0, cpus=[0],
                 kept=None, freed=[], aps={})
install, remove, expect = rc.install, rc.remove, rc.expect

SCENARIOS = [
    dict(name='launch, image returns, second run in the same session',
         steps=[install(LAUNCHED), remove(1, ['tables#1']),
                install(expect(CPU0_ONLY, kept='parking#1')), remove(2, ['parking#2', 'tables#2'])],
         live=['parking#1']),
    dict(name='PSCI 1.0',
         steps=[install(LAUNCHED, fx=dict(version=0x10000)), remove(1, ['tables#1'])],
         live=['parking#1']),
    dict(name='boot CPU in secure state',
         steps=[install(expect(CPU0_ONLY, launch=['SECURE_STATE'] * 3, gate=['-'] * 3), fx=dict(non_secure=False)),
                remove(1, ['parking#1', 'tables#1'])],
         live=[]),
    dict(name='PSCI_VERSION returns -1: no CPU_ON, pages freed',
         steps=[install(expect(CPU0_ONLY, psci=['VERSION'], launch=['NO_PSCI_0_2'] * 3, gate=['-'] * 3),
                        fx=dict(version=0xffffffff)),
                remove(1, ['parking#1', 'tables#1'])],
         live=[]),
    dict(name='PSCI 0.1: no CPU_ON, pages freed, then a later run is still allowed',
         steps=[install(expect(CPU0_ONLY, psci=['VERSION'], launch=['NO_PSCI_0_2'] * 3, gate=['-'] * 3),
                        fx=dict(version=1)),
                remove(1, ['parking#1', 'tables#1']),
                install(expect(LAUNCHED, kept='parking#2')), remove(2, ['tables#2'])],
         live=['parking#2']),
    dict(name='every CPU_ON refused: pages still kept',
         steps=[install(expect(CPU0_ONLY, psci=ALL_ON, launch=[REF] * 3, gate=['-'] * 3, kept='parking#1'),
                        fx=dict(on_ret={1: pl.DENIED, 2: pl.DENIED, 3: pl.DENIED})),
                remove(1, ['tables#1'])],
         live=['parking#1']),
    dict(name='DT reports one CPU, then a run with four',
         steps=[install(CPU0_ONLY, cpu_count=1), remove(1, ['parking#1', 'tables#1']),
                install(expect(LAUNCHED, kept='parking#2')), remove(2, ['tables#2'])],
         live=['parking#2']),
    dict(name='configuration table refused after the launch',
         steps=[install(expect(LAUNCHED, status='OUT_OF_RESOURCES', cpus=None, freed=['tables#1']),
                        fail=['install'])],
         live=['parking#1']),
    dict(name='before-ExitBootServices event refused',
         steps=[install(expect(CPU0_ONLY, status='OUT_OF_RESOURCES', cpus=None,
                               freed=['parking#1', 'tables#1']), fail=['event'])],
         live=[]),
    dict(name='parking allocation refused',
         steps=[install(expect(CPU0_ONLY, status='OUT_OF_RESOURCES', cpus=None, freed=['tables#1']),
                        fail=['parking'])],
         live=[]),
    dict(name='ACPI table already installed',
         steps=[install(expect(CPU0_ONLY, status='ALREADY_STARTED', cpus=None), table_present=True)],
         live=[]),
    dict(name='boot CPU reads ITARGETSR0 = 0x02020202',
         steps=[install(CPU0_ONLY, fx=dict(itargets=0x02020202)), remove(1, ['parking#1', 'tables#1'])],
         live=[]),
    dict(name='boot CPU ACTLR.SMP is clear',
         steps=[install(expect(CPU0_ONLY, boot_smp=1), fx=dict(boot_smp=False)),
                remove(1, ['parking#1', 'tables#1'])],
         live=[]),
    dict(name='CPU2 CPU_ON returns ALREADY_ON',
         steps=[install(expect(LAUNCHED, launch=[S, REF, S], gate=['OK', 'BAD_CONFIG', 'OK'], sgis=2,
                               cpus=[0, 1, 3], aps=dict(CPU1='wait', CPU3='wait')),
                        fx=dict(on_ret={2: pl.ALREADY_ON})),
                remove(1, ['tables#1'])],
         live=['parking#1']),
    dict(name='CPU1 CPU_ON returns 0 but the core never runs',
         steps=[install(expect(LAUNCHED, gate=['NO_ARM', 'OK', 'OK'], sgis=2, cpus=[0, 2, 3],
                               aps=dict(CPU2='wait', CPU3='wait')), fx=dict(never_runs=(1,))),
                remove(1, ['tables#1'])],
         live=['parking#1']),
    dict(name='SGI to CPU3 lost',
         steps=[install(expect(LAUNCHED, gate=['OK', 'OK', 'NO_READY'], cpus=[0, 1, 2]), drop_sgi=(3,)),
                remove(1, ['tables#1'])],
         live=['parking#1']),
    dict(name='CPU2 enters in Hyp mode and holds in the entry',
         steps=[install(expect(LAUNCHED, gate=['OK', 'NO_ARM', 'OK'], sgis=2, cpus=[0, 1, 3],
                               aps=dict(CPU1='wait', CPU2='hold in entry', CPU3='wait')),
                        ap={2: dict(mrs_cpsr=0x1da)}),
                remove(1, ['tables#1'])],
         live=['parking#1']),
]


def names_of(texts):
    return (lc.enum(texts['psci'], 'mpl_result', 'MPL_'), lc.enum(texts['gate'], 'mwg_result', 'MWG_'))


def suite(work, tag, texts, images):
    lib = build(work, tag, texts)
    out = [rc.run_scenario(lib, images, names_of(texts), sc) for sc in SCENARIOS]
    for sc in out:                                  # the PSCI line is printed after every launch attempt
        for step in sc['steps']:
            lines = [x for x in step.get('log', []) if x.startswith('WINPROBE PSCI ')]
            require(len(lines) == (step.get('launch') is not None), f"{sc['scenario']}: PSCI line {lines}")
    return out


RC_MUT = dict((label, (old, new)) for label, old, new in rc.MUTATIONS)
MUTATIONS = [
    ('remove returns the parking pages as before', *RC_MUT['remove returns the parking pages as before']),
    ('install error path returns the parking pages', *RC_MUT['install error path returns the parking pages']),
    ('keep only when some CPU_ON returned 0', '\tif (mar_cpu_on_issued(launch))',
     '\tif (launched && mar_cpu_on_issued(launch))'),
    ('keep also when no CPU_ON was issued (registration-call rule)',
     'if (result[n] == MPL_STARTED || result[n] == MPL_ON_REFUSED)',
     'if (result[n] != MPL_BAD_CONFIG && result[n] != MPL_SECURE_STATE)'),
    ('forget the kept pages once remove has kept them',
     *RC_MUT['forget the kept pages once remove has kept them']),
    ('launch again in a later install', *RC_MUT['launch again in a later install']),
    ('skip the boot interface check', *RC_MUT['skip the boot interface check']),
    ('skip the boot CPU SMP check', *RC_MUT['skip the boot CPU SMP check']),
    ('check the boot CPU SMP bit after the launch',
     '\tif (!b->boot_smp()) {\n\t\tputs("WINPROBE boot CPU ACTLR.SMP is clear, CPU0 only\\n");\n\t\treturn 0;\n\t}\n'
     '\tlaunched = mpl_launch(cores, &b->resident, &b->entry, b->launch, launch, raw);\n',
     '\tlaunched = mpl_launch(cores, &b->resident, &b->entry, b->launch, launch, raw);\n'
     '\tif (!b->boot_smp()) {\n\t\tputs("WINPROBE boot CPU ACTLR.SMP is clear, CPU0 only\\n");\n\t\treturn 0;\n\t}\n'),
    ('gate also examines CPUs whose CPU_ON did not return 0',
     '\tfor (u32 n = 1; n < MWG_CORES; ++n)\n\t\tif (!(launched & BIT(n)))\n\t\t\tcores[n].generation = 0;\n', ''),
    ('page n uses interface n+1', *RC_MUT['page n uses interface n+1']),
    ('no PSCI line', '\tprintf("WINPROBE PSCI version=%08x cpu_on=%08x/%08x/%08x\\n",\n'
     '\t       raw[0], raw[1], raw[2], raw[3]);\n', ''),
]


def mutations(work, texts, images):
    out = []
    for i, (label, old, new) in enumerate(MUTATIONS):
        require(texts['retain'].count(old) == 1, f'mutation anchor missing: {label}')
        changed = dict(texts, retain=texts['retain'].replace(old, new))
        try:
            suite(work, f'mut{i}', changed, images)
        except ValueError as exc:
            out.append(dict(mutation=label, rejected_by=str(exc)))
            continue
        raise SystemExit(f'FAIL: mutation survived: {label}')
    return out


def control(work, texts, images):
    """The same launch with remove and the install error path freeing the pages."""
    retain = texts['retain']
    for _, old, new in MUTATIONS[:2]:
        retain = retain.replace(old, new)
    retain += 'static efi_status_t (*const unused_keep)(u64) __attribute__((unused)) = mar_free_parking;\n'
    lib = build(work, 'control', dict(texts, retain=retain))
    out = rc.run_scenario(lib, images, names_of(texts), SCENARIOS[0], enforce=False)
    require(any(a != b for b, a in out['spurious_wake'].values()), 'control: freeing the pages went unnoticed')
    out['steps'] = [dict(step=step['step'], status=step['status'], freed=step['freed']) for step in out['steps']]
    return out


def derivation_diff(old, new):
    lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(), '../cpu-ap-retain/ap-retain.c',
                                      'ap-retain-psci.c', n=0, lineterm=''))
    code = [x for x in lines if x[:1] in '+-' and x[:3] not in ('---', '+++') and not x[1:].startswith((' *', '/*'))]
    return dict(removed=sum(x[:1] == '-' for x in code), added=sum(x[:1] == '+' for x in code),
                code_lines=code, unified_sha256=hashlib.sha256('\n'.join(lines).encode()).hexdigest())


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--verify', action='store_true')
    p.add_argument('--write', action='store_true')
    args = p.parse_args()
    for path, digest in rc.PINS.items():
        require(sha(path) == digest, f'pinned input changed: {rc.rel(path)}')
    raw = wc.RESIDENT.read_bytes()
    sym = {n: int(a, 16) for a, _, n in (line.split() for line in wc.RESIDENT_NM.read_text().splitlines())}
    texts = dict(gate=lc.GATE_C.read_text(), fill=lc.FILL_C.read_text(), psci=PSCI_C.read_text(),
                 retain=RETAIN.read_text())
    with tempfile.TemporaryDirectory(prefix='mocha-psci-retain-', dir='/var/tmp') as tmp:
        work = Path(tmp)
        entry_raw, entry_sym = lc.build_entry(work, lc.ENTRY_S.read_text(), 'prod')
        images = (entry_raw, raw, sym['resident_wait'], entry_sym['mocha_ap_pages'])
        scenarios = suite(work, 'prod', texts, images)
        receipt = dict(
            schema='mocha-cpu-psci-retain/1',
            status='Host-only replay. Not linked into any board build; no device, VM or Windows was used.',
            sources={f.name: sha(f) for f in (RETAIN, Path(__file__))},
            pinned_inputs={rc.rel(k): v for k, v in {**OWN_PINS, **rc.PINS}.items()},
            derivation=derivation_diff(RETAIN_OLD.read_text(), texts['retain']),
            entry_image=dict(bytes=len(entry_raw), sha256=hashlib.sha256(entry_raw).hexdigest()),
            fixture=dict(harness='../cpu-ap-retain/check.py session (arena, reuse, spurious wake)',
                         launch='../cpu-psci-launch/check.py PSCI conduit; APs in the CPU_ON entry state '
                                'of ../cpu-psci-entry'),
            scenarios=scenarios,
            control=control(work, texts, images),
            mutations=mutations(work, texts, images),
            arm=rc.arm_check(work, dict(texts, launch=texts['psci'])),
            limits=[
                'The PSCI implementation is a fixture: the version the tablet reports and what its '
                'CPU_ON returns are unknown until read on the board.',
                'EFI services, cache maintenance and the AP side are the models of ../cpu-ap-retain and '
                '../cpu-psci-launch, with their limits.',
                'No board glue and no link: the PSCI conduit in U-Boot is not written yet.',
                'Not integrated; EXPERIMENT-HOLDS.md still applies to any board use.',
            ])
    text = json.dumps(receipt, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        print('OK: %d scenarios, %d mutations rejected, control caught; retain %s' % (
            len(scenarios), len(receipt['mutations']), receipt['sources'][RETAIN.name][:16]))
    elif args.write:
        require(not RECEIPT.exists(), 'receipt.json exists')
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
