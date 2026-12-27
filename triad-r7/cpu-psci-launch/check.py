#!/usr/bin/python3 -B
"""Host replay of the PSCI CPU_ON boot-CPU side (ap-psci.c). Nothing here touches a device.

Boot CPU: mpl_launch() (ap-psci.c), mwg_qualify() and winacpi_fill_witnessed() (../cpu-witness-gate)
run natively. Cache clean, barrier, security state and the PSCI conduit are recording callbacks; the
PSCI callback answers PSCI_VERSION from the fixture and, when the fixture lets CPU_ON return 0, starts
that CPU in Unicorn at the given entry with r0 = context_id in the state PSCI 0.2 section 6.4 gives
(../cpu-psci-entry PsciAP), running the linked ap-entry.S and the pinned resident.

Also: mal_launch() and mpl_launch() must prepare byte-identical pages; a second junk pattern must give
an identical trace; mutated copies of ap-psci.c must each fail; ap-psci.c is cross-compiled for ARMv7-A
and scanned. Prints a JSON receipt; --verify compares it with receipt.json, --write creates it once.
"""
import argparse
import ctypes
import hashlib
import importlib.util
import json
import re
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = HERE.parents[1]
ENTRY_CHECK = TRIAD / 'cpu-psci-entry/check.py'
OWN_PINS = {
    ENTRY_CHECK: '6457e652f31a74b487b4552dc68e6dab6dc1d444c7b140247a871e0ac2448159',
    TRIAD / 'cpu-psci-entry/receipt.json': 'c9cb166c8dc72b6ee7d9599b4177b9be74bce43b5c8bd7f2052dc8a3cb5c3175',
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


for _path, _digest in OWN_PINS.items():
    if sha(_path) != _digest:
        raise SystemExit(f'pinned input changed: {_path.relative_to(ROOT)}')

_spec = importlib.util.spec_from_file_location('psci_entry_check', ENTRY_CHECK)
pe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pe)          # pins ../cpu-ap-launch, sets lc.AP = PsciAP
lc, wc, require = pe.lc, pe.wc, pe.require
hg = lc.hg

PSCI_C = HERE / 'ap-psci.c'
RECEIPT = HERE / 'receipt.json'
VERSION, CPU_ON = 0x84000000, 0x84000003
CPU0_PA, PAGES, ENTRY_PA = lc.CPU0_PA, lc.PAGES, lc.CPU0_PA + 0x800
ALREADY_ON, DENIED, INVALID = 0xfffffffc, 0xfffffffd, 0xfffffffe

HOST_PSCI = r'''
u32 host_psci_launch(const struct mwg_core *cores, const struct mwg_resident *r,
                     const struct mpl_entry *e, const struct mpl_platform *p, u8 *result, u32 *raw)
{
    return mpl_launch(cores, r, e, p, result, raw);
}
u32 host_mpl_abi(void) { return sizeof(struct mpl_entry) | sizeof(struct mpl_platform) << 8; }
'''

PSCI = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                        ctypes.c_uint32, ctypes.c_uint32)


class MplEntry(ctypes.Structure):
    _fields_ = [('code', ctypes.c_void_p), ('code_len', ctypes.c_uint32), ('pages_offset', ctypes.c_uint32)]


class MplPlatform(ctypes.Structure):
    _fields_ = [('clean', lc.CLEAN), ('barrier', wc.BAR), ('non_secure', lc.NS), ('psci', PSCI),
                ('ctx', ctypes.c_void_p)]


def build(work, tag, texts):
    shim = 'static uintptr_t origin;\n#define nomap_to_sysmem(p) (0x84000000u + (u32)((uintptr_t)(p)-origin))'
    source = '\n'.join([hg.ENV, *wc.production(shim), texts['gate'], texts['fill'], texts['launch'],
                        texts['psci'], wc.HOST_API, lc.HOST_LAUNCH, HOST_PSCI])
    lib = ctypes.CDLL(str(hg.native(work, 'psci-' + tag, source, flags=('-shared', '-fPIC'))))
    P = ctypes.POINTER
    lib.host_launch.argtypes = [P(wc.Core), P(wc.Resident), P(lc.MalEntry), P(lc.MalPlatform), P(ctypes.c_uint8)]
    lib.host_launch.restype = ctypes.c_uint32
    lib.host_psci_launch.argtypes = [P(wc.Core), P(wc.Resident), P(MplEntry), P(MplPlatform),
                                     P(ctypes.c_uint8), P(ctypes.c_uint32)]
    lib.host_psci_launch.restype = ctypes.c_uint32
    lib.host_qualify.argtypes = [P(wc.Core), P(wc.Resident), P(wc.Platform), P(ctypes.c_uint8)]
    lib.host_qualify.restype = ctypes.c_uint32
    lib.host_fill.argtypes = [P(ctypes.c_uint8), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
                              P(wc.Core), ctypes.c_uint32]
    lib.host_fill.restype = ctypes.c_int
    lib.host_abi.restype = lib.host_mal_abi.restype = lib.host_mpl_abi.restype = ctypes.c_uint32
    abi, mpl = lib.host_abi(), lib.host_mpl_abi()
    require((abi & 0xff, abi >> 8 & 0xff, abi >> 16, mpl & 0xff, mpl >> 8) ==
            (ctypes.sizeof(wc.Core), ctypes.sizeof(wc.Resident), ctypes.sizeof(wc.Platform),
             ctypes.sizeof(MplEntry), ctypes.sizeof(MplPlatform)), 'ctypes ABI')
    return lib


class World(lc.World):
    """lc.World with the PSCI conduit in place of the registration call and the PMC."""

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.mentry = MplEntry(ctypes.addressof(self.ecode), len(self.entry_raw), self.entry.pages_offset)
        g = self.guard
        self.pkeep = [lc.CLEAN(g(self.clean)), wc.BAR(g(self.l_barrier)), lc.NS(g(self.non_secure, False)),
                      PSCI(g(self.psci, INVALID))]
        self.pplat = MplPlatform(*self.pkeep, None)

    def psci(self, _, fn, a1, a2, a3):
        self.events.append(('psci', fn, a1, a2, a3))
        if fn == VERSION:
            return self.fx.get('version', 2)
        require(fn == CPU_ON, f'unexpected PSCI function 0x{fn:08x}')
        if a1 not in (1, 2, 3):
            return ALREADY_ON if a1 == 0 else INVALID      # 0 is the boot CPU, already on
        if a1 in self.aps:
            return ALREADY_ON
        ret = self.fx.get('on_ret', {}).get(a1, 0)
        if ret == 0 and a1 not in self.fx.get('never_runs', ()):
            self.entry_pa = a2
            ap = self.aps[a1] = lc.AP(self, a1, dict(self.case.get('ap', {}).get(a1, {}), r0=a3),
                                      self.junk + a1)
            self.events.append(('ap', a1, ap.run(a2)))
        return ret

    def go_psci(self, names):
        res, raw = (ctypes.c_uint8 * 4)(), (ctypes.c_uint32 * 4)()
        started = self.lib.host_psci_launch(self.cores, ctypes.byref(self.resident), ctypes.byref(self.mentry),
                                            ctypes.byref(self.pplat), res, raw)
        self.shadow = {n: bytes(b.raw) for n, b in self.bufs.items()}
        gres = (ctypes.c_uint8 * 4)()
        mask = self.lib.host_qualify(self.cores, ctypes.byref(self.resident), ctypes.byref(self.gplat), gres)
        require(not self.errors, f"{self.case['name']}: {self.errors[0] if self.errors else ''}")
        return (started, [names[0][x] for x in res][1:], list(raw), mask, [names[1][x] for x in gres][1:])


S, BC, SEC, NOP, REF = 'STARTED', 'BAD_CONFIG', 'SECURE_STATE', 'NO_PSCI_0_2', 'ON_REFUSED'
OK, NA, NR = 'OK', 'NO_ARM', 'NO_READY'
WAIT, HOLD_E = 'wait', 'hold in entry'
CASES = []


def case(name, launch, gate, raw, ends, **kw):
    CASES.append(dict(name=name, launch=launch, gate=gate, raw=raw, ends=ends, **kw))


case('PSCI 0.2, all three CPU_ON return 0', [S] * 3, [OK] * 3, [2, 0, 0, 0], [WAIT] * 3)
case('PSCI 1.0', [S] * 3, [OK] * 3, [0x10000, 0, 0, 0], [WAIT] * 3, fx=dict(version=0x10000))
case('PSCI_VERSION returns -1', [NOP] * 3, [NA] * 3, [0xffffffff, 0, 0, 0], [None] * 3,
     fx=dict(version=0xffffffff))
case('PSCI 0.1 (version 1)', [NOP] * 3, [NA] * 3, [1, 0, 0, 0], [None] * 3, fx=dict(version=1))
case('boot CPU in secure state', [SEC] * 3, [NA] * 3, [0, 0, 0, 0], [None] * 3, fx=dict(non_secure=False))
case('CPU2 CPU_ON returns ALREADY_ON', [S, REF, S], [OK, NA, OK], [2, 0, ALREADY_ON, 0], [WAIT, None, WAIT],
     fx=dict(on_ret={2: ALREADY_ON}))
case('CPU3 CPU_ON returns DENIED', [S, S, REF], [OK, OK, NA], [2, 0, 0, DENIED], [WAIT, WAIT, None],
     fx=dict(on_ret={3: DENIED}))
case('CPU3 page below the resident window', [S, S, BC], [OK, OK, NA], [2, 0, 0, 0], [WAIT, WAIT, None],
     config={3: dict(page_pa=0x7ff03000)})
case('CPU2 started but enters in Hyp mode', [S] * 3, [OK, NA, OK], [2, 0, 0, 0], [WAIT, HOLD_E, WAIT],
     ap={2: dict(mrs_cpsr=0x1da)})
case('CPU1 CPU_ON returns 0 but the core never runs', [S] * 3, [NA, OK, OK], [2, 0, 0, 0], [None, WAIT, WAIT],
     fx=dict(never_runs=(1,)))
case('SGI to CPU3 lost after a good start', [S] * 3, [OK, OK, NR], [2, 0, 0, 0], [WAIT] * 3, drop_sgi=(3,))


def check_bsp(c, w, started, launch, raw):
    label, ev = c['name'], w.events
    require(not [e for e in ev if e[0] in ('smc', 'pmc_r', 'pmc_w')], f'{label}: registration or PMC event')
    usable = [n for n in (1, 2, 3) if launch[n - 1] != BC]
    calls = [e for e in ev if e[0] == 'psci']
    want = []
    if c.get('fx', {}).get('non_secure', True):
        want.append(('psci', VERSION, 0, 0, 0))
        if NOP not in launch:
            want += [('psci', CPU_ON, n, ENTRY_PA, w.page_pa[n]) for n in usable]
    require(calls == want, f'{label}: PSCI calls {calls}')
    for i, e in enumerate(ev):
        if e[0] == 'psci' and e[1] == CPU_ON:
            require(ev[i - 1] == ('barrier',), f'{label}: CPU_ON without a barrier')
    first_issue = next((i for i, e in enumerate(ev) if e[0] in ('ns?', 'psci')), len(ev))
    cleans = {e[1:] for e in ev[:first_issue] if e[0] == 'clean'}
    wanted = {(0, 0x800, 0x800)} | {(n, 0, 16) for n in usable} | {(n, 0x800, 0x800) for n in usable}
    require(cleans == wanted and ev[first_issue - 1] == ('barrier',), f'{label}: cleans {sorted(cleans)}')
    require(not [e for e in ev[first_issue:] if e[0] == 'clean'], f'{label}: clean after issue')
    for n in range(4):
        require(bytes(w.bufs[n].raw[16:0x800]) == bytes(0x7f0), f'{label}: OS half of page {n} changed')
    require(started == sum(1 << (i + 1) for i, r in enumerate(launch) if r == S), f'{label}: started mask')
    require(raw == c['raw'], f'{label}: raw {raw}')


def check_aps(c, w, mask):
    label, out = c['name'], {}
    for n in (1, 2, 3):
        want = c['ends'][n - 1]
        if want is None:
            require(n not in w.aps, f'{label}: CPU{n} ran')
            out[f'CPU{n}'] = dict(end='not started')
            continue
        ap = w.aps[n]
        entry_writes = [x for x in ap.writes if x[0] != 'mem' and x[:2] != ('gicc', 0x10)]
        require(ap.term == want, f'{label}: CPU{n} ended {ap.term}, want {want}')
        require(entry_writes == ([] if want == HOLD_E else lc.ENTRY_OK_WRITES),
                f'{label}: CPU{n} entry writes {entry_writes}')
        state = struct.unpack('<I', bytes(ap.m.mem_read(ap.page + 0xf20, 4)))[0]
        require(bool(mask >> n & 1) == (state == lc.RDY1), f'{label}: CPU{n} RDY1 vs mask')
        out[f'CPU{n}'] = dict(end=ap.term, receipt_state='0x%08x' % state)
    return out


def run_cases(lib, entry_raw, entry_sym, raw, sym, names):
    out, traces = [], {}
    for c in CASES:
        w = World(lib, entry_raw, entry_sym, raw, sym, c)
        started, launch, rawv, mask, gres = w.go_psci(names)
        label = c['name']
        require(launch == c['launch'], f'{label}: launch {launch}')
        require(gres == c['gate'], f'{label}: gate {gres}')
        require(mask == sum(1 << (i + 1) for i, r in enumerate(gres) if r == OK), f'{label}: mask')
        check_bsp(c, w, started, launch, rawv)
        aps = check_aps(c, w, mask)
        rows = wc.madt_rows(wc.split_tables(lib, w.cores, mask)['APIC'])
        require(rows == wc.expected_rows(w.cores, mask), f'{label}: MADT {rows}')
        traces[label] = (w.events, {n: ap.writes for n, ap in w.aps.items()})
        out.append(dict(case=label, launch=launch, raw=['0x%08x' % v for v in rawv], gate=gres,
                        mask='0x%x' % mask, aps=aps,
                        psci=['0x%08x %d 0x%08x 0x%08x' % e[1:] for e in w.events if e[0] == 'psci'],
                        madt_gicc=[dict(uid=u, gic_if=i) for u, i, _, _, _ in rows]))
    again = World(lib, entry_raw, entry_sym, raw, sym, CASES[0], junk=0x0badf00d)
    again.go_psci(names)
    require((again.events, {n: ap.writes for n, ap in again.aps.items()}) == traces[CASES[0]['name']],
            'trace depends on register contents')
    return out


def same_pages(lib, entry_raw, entry_sym, raw, sym, names):
    """mal_launch() refused at its registration call vs mpl_launch() stopped at PSCI_VERSION."""
    old = lc.World(lib, entry_raw, entry_sym, raw, sym,
                   dict(name='old', fx=dict(smc_ret=0xffffffff)))
    res = (ctypes.c_uint8 * 4)()
    lib.host_launch(old.cores, ctypes.byref(old.resident), ctypes.byref(old.entry), ctypes.byref(old.lplat), res)
    new = World(lib, entry_raw, entry_sym, raw, sym, dict(name='new', fx=dict(version=0xffffffff)))
    new.go_psci(names)
    require(not old.errors, f'old launcher: {old.errors}')
    for n in range(4):
        require(bytes(old.bufs[n].raw) == bytes(new.bufs[n].raw), f'page {n} differs between launchers')
    return {f'page{n}': hashlib.sha256(bytes(new.bufs[n].raw)).hexdigest() for n in range(4)}


def suite(work, tag, texts, raw, sym):
    entry_raw, entry_sym = lc.build_entry(work, texts['entry'], tag)
    lib = build(work, tag, texts)
    names = (lc.enum(texts['psci'], 'mpl_result', 'MPL_'), lc.enum(texts['gate'], 'mwg_result', 'MWG_'))
    cases = run_cases(lib, entry_raw, entry_sym, raw, sym, names)
    pages = same_pages(lib, entry_raw, entry_sym, raw, sym, names)
    return entry_raw, cases, pages


MUTATIONS = [
    ('do not check the PSCI version', '\tif ((version & BIT(31)) || version < MPL_PSCI_MIN_VERSION) {',
     '\tif (0 && ((version & BIT(31)) || version < MPL_PSCI_MIN_VERSION)) {'),
    ('accept PSCI 0.1', '#define MPL_PSCI_MIN_VERSION\t\t0x00000002u', '#define MPL_PSCI_MIN_VERSION\t\t0x00000001u'),
    ('ignore the CPU_ON return value', '\t\tif (ret) {', '\t\tif (0 && ret) {'),
    ('target core off by one', 'MPL_PSCI_CPU_ON, n,\n', 'MPL_PSCI_CPU_ON, n - 1,\n'),
    ('context_id = entry address', '\t\t\t      cores[0].page_pa + MPL_ENTRY_OFFSET, cores[n].page_pa);',
     '\t\t\t      cores[0].page_pa + MPL_ENTRY_OFFSET, cores[0].page_pa + MPL_ENTRY_OFFSET);'),
    ('entry = CPU0 page base', '\t\t\t      cores[0].page_pa + MPL_ENTRY_OFFSET, cores[n].page_pa);',
     '\t\t\t      cores[0].page_pa, cores[n].page_pa);'),
    ('do not clean the entry page', '\tp->clean(p->ctx, entry, EFI_PAGE_SIZE - MPL_ENTRY_OFFSET);\n', ''),
    ('no barrier before CPU_ON', '\t\tp->barrier(p->ctx);\n\t\tret = ', '\t\tret = '),
    ('issue calls in secure state', '\tif (!p->non_secure(p->ctx)) {', '\tif (0 & !p->non_secure(p->ctx)) {'),
]


def mutations(work, texts, raw, sym):
    out = []
    for i, (label, old, new) in enumerate(MUTATIONS):
        changed = dict(texts)
        require(changed['psci'].count(old) == 1, f'mutation anchor missing: {label}')
        changed['psci'] = changed['psci'].replace(old, new)
        try:
            suite(work, f'mut{i}', changed, raw, sym)
        except ValueError as exc:
            out.append(dict(mutation=label, rejected_by=str(exc)))
            continue
        raise SystemExit(f'FAIL: mutation survived: {label}')
    return out


def arm_check(work, gate, psci):
    src, obj = work / 'arm-psci.c', work / 'arm-psci.o'
    src.write_text(wc.ARM_ENV + gate + psci +
                   'u32 launch_entry(const struct mwg_core *c, const struct mwg_resident *r,\n'
                   '                 const struct mpl_entry *e, const struct mpl_platform *p,\n'
                   '                 const struct mwg_platform *g, u8 *res, u32 *raw)\n'
                   '{ return mpl_launch(c, r, e, p, res, raw) | mwg_qualify(c, r, g, res); }\n')
    flags = ['-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', '-march=armv7-a', '-marm',
             '-mfloat-abi=soft', '-ffreestanding', '-fno-strict-aliasing', '-g0']
    lc.run(lc.tool('gcc'), *flags, '-c', src, '-o', obj)
    undefined = sorted(lc.run(lc.tool('nm'), '-u', obj).split()[1::2])
    require(set(undefined) <= {'memcmp', 'memcpy', 'memset'}, f'launcher imports {undefined}')
    dis = lc.run(lc.tool('objdump'), '-d', obj)
    ops = {line.split('\t')[2].split()[0] for line in dis.splitlines()
           if re.match(r'^\s+[0-9a-f]+:\t', line) and len(line.split('\t')) > 2}
    banned = {'smc', 'hvc', 'svc', 'mcr', 'mrc', 'mcrr', 'mrrc', 'msr', 'mrs', 'cpsid', 'cpsie',
              'wfi', 'wfe', 'sev', 'dsb', 'dmb', 'isb'}
    require(not banned & ops, f'launcher uses {sorted(banned & ops)}')
    text = work / 'arm-psci.text'
    lc.run(lc.tool('objcopy'), '-O', 'binary', '-j', '.text', obj, text)
    data = text.read_bytes()
    words = struct.unpack(f'<{len(data) // 4}I', data)
    hits, movt = [], set()
    for w in words:
        lo, hi = (w, w + 1)
        if w & 0x0ff00000 == 0x03400000:
            top = (w >> 4) & 0xf000 | w & 0xfff
            movt.add(top)
            lo, hi = top << 16, (top << 16) + 0x10000
        hits += [(hex(w), name) for a, b, name in lc.APERTURES if lo < b and a < hi]
    require(not hits, f'launcher can form a peripheral address: {hits}')
    require(0x82000001 not in words and 0x8200 not in movt, 'launcher can form the registration call number')
    return dict(flags=flags, undefined=undefined, text_bytes=len(data),
                apertures_not_formed={name: '0x%08x-0x%08x' % (a, b - 1) for a, b, name in lc.APERTURES},
                registration_call_number_not_formed='0x82000001',
                banned_instructions_absent=sorted(banned))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--verify', action='store_true')
    p.add_argument('--write', action='store_true')
    args = p.parse_args()
    for path, digest in lc.PINS.items():
        require(sha(path) == digest, f'pinned input changed: {lc.rel(path)}')
    raw = wc.RESIDENT.read_bytes()
    sym = {n: int(a, 16) for a, _, n in (line.split() for line in wc.RESIDENT_NM.read_text().splitlines())}
    texts = dict(gate=lc.GATE_C.read_text(), fill=lc.FILL_C.read_text(), launch=lc.LAUNCH.read_text(),
                 psci=PSCI_C.read_text(), entry=lc.ENTRY_S.read_text())
    with tempfile.TemporaryDirectory(prefix='mocha-psci-launch-', dir='/var/tmp') as tmp:
        work = Path(tmp)
        entry_raw, cases, pages = suite(work, 'prod', texts, raw, sym)
        receipt = dict(
            schema='mocha-cpu-psci-launch/1',
            status='Host-only replay. Not linked into any board build; no device, VM or Windows was used.',
            sources={f.name: sha(f) for f in (PSCI_C, HERE / 'PLAN.md', Path(__file__))},
            pinned_inputs={lc.rel(k): v for k, v in {**OWN_PINS, **pe.OWN_PINS, **lc.PINS}.items()},
            entry_image=dict(bytes=len(entry_raw), sha256=hashlib.sha256(entry_raw).hexdigest()),
            psci=dict(document='ARM DEN 0022C (PSCI 0.2)',
                      sha256='a866dc374394c4dac4ef79b12c756d596748977b061c1f3743332b1b4f12e6bd',
                      psci_version='0x84000000', cpu_on='0x84000003',
                      cpu_on_args='r1 = n (Aff0), r2 = CPU0 page + 0x800, r3 = page PA of CPU n'),
            fixture=dict(pages={f'CPU{n}': '0x%08x' % pa for n, pa in PAGES.items()},
                         entry_pa='0x%08x' % ENTRY_PA,
                         ap_state='../cpu-psci-entry CPU_ON entry (SVC, A/I/F masked, SCTLR 0x00c50078, '
                                  'GIC CPU interface off), r0 = context_id from the call'),
            cases=cases,
            pages_identical_to_mal_launch=pages,
            register_independence='first case repeated with different junk: identical events and AP writes',
            mutations=mutations(work, texts, raw, sym),
            arm=arm_check(work, texts['gate'], texts['psci']),
            limits=[
                'The PSCI implementation is a fixture: which version the tablet reports, and whether its '
                'CPU_ON returns 0, are unknown until read on the board.',
                'Core power-up, entry state, cache coherency, SGI delivery and timing are models.',
                'No board glue: the routine that issues the call (and its register use) is not written; '
                'it would be the only place with the call instruction, as in ../cpu-ap-board.',
                'Not integrated; EXPERIMENT-HOLDS.md still applies to any board use.',
            ])
    text = json.dumps(receipt, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        print('OK: %d CPU_ON launch cases, %d mutations rejected, pages identical to mal_launch' % (
            len(cases), len(receipt['mutations'])))
    elif args.write:
        require(not RECEIPT.exists(), 'receipt.json exists')
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
