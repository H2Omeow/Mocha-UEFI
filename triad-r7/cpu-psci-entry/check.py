#!/usr/bin/python3 -B
"""Host replay: the existing CPU1-3 entry (../cpu-ap-launch/ap-entry.S + pinned resident) entered in
the state PSCI 0.2 (ARM DEN 0022C section 6.4) gives a core started by CPU_ON. Nothing here touches a
device, and nothing here is a CPU_ON launcher.

It reuses ../cpu-ap-launch/check.py unchanged (imported, hash-pinned): the boot-CPU side there is
still mal_launch() with its modelled registration and PMC toggle. That side is used only to lay out
the pages and as the moment an AP starts; what this replay varies is the AP's state on arrival:

  - r0 = context_id (this core's page PA), other registers junk;
  - CPSR from the spec (SVC, A/I/F masked) and the off-nominal entries the spec allows or implies
    (Hyp mode if the earlier firmware enabled HVC, A/F unmasked, I-cache on, SCTLR.Z set);
  - the NS GIC CPU interface left off (CTLR 0, PMR 0): PSCI does not promise it on.

Each case states where every AP must end (resident wait, hold in the entry, hold in the resident),
what the entry wrote, and the gate result; MADT rows must equal the gate mask. Mutated copies of
ap-entry.S must each fail. Prints a JSON receipt; --verify compares it with receipt.json, --write
creates receipt.json once.
"""
import argparse
import hashlib
import importlib.util
import json
import struct
import sys
import tempfile
from pathlib import Path

from unicorn import arm_const as arm

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = HERE.parents[1]
LAUNCH_DIR = TRIAD / 'cpu-ap-launch'
OWN_PINS = {
    LAUNCH_DIR / 'check.py': 'b6fa9ad195cb7c5e14627c03f65b9f94fd1a9e399e8fac2005c9abbd48d6cc23',
    LAUNCH_DIR / 'ap-entry.S': '24fba6fc8f4e8f89231145e4fc286bf9d54d7d258c700c11f239c9556864762e',
    LAUNCH_DIR / 'ap-entry.ld': 'c6d7aabf471d86cd40735d17e122b40d3fcfa0e8496ecdaaeb19d31f2c4c2b09',
    LAUNCH_DIR / 'ap-launch.c': '2def80f1a606029d78d7ea27b19244753a1df3942971dcffcf7333c05addab19',
    LAUNCH_DIR / 'receipt.json': 'cad8c0b13c44d0f0104b7242b1fa77ef230299ea4fff6f91c8ba720f7cbd06c9',
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


for _path, _digest in OWN_PINS.items():
    if sha(_path) != _digest:
        raise SystemExit(f'pinned input changed: {_path.relative_to(ROOT)}')

_spec = importlib.util.spec_from_file_location('launch_check', LAUNCH_DIR / 'check.py')
lc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lc)
wc, require = lc.wc, lc.require
RECEIPT = HERE / 'receipt.json'

# PSCI 0.2 section 6.4 entry for a Non-secure PL1 AArch32 caller with HVC not enabled.
CPU_ON = dict(cpsr=0x1d3, sctlr=0x00c50078, gicc_ctlr=0, pmr=0, ns_smp=True)
MRS_R4_CPSR = 0xe10f4000


class PsciAP(lc.AP):
    """lc.AP started as by CPU_ON: r0 = context_id; CPSR as the spec leaves it."""

    def __init__(self, world, n, fx, junk):
        fx = dict(CPU_ON, **fx)
        super().__init__(world, n, fx, junk)
        self.seen_cpsr = fx.pop('mrs_cpsr', None)     # Hyp entry: Unicorn cannot hold mode 0x1a
        require(self.seen_cpsr is not None or self.m.reg_read(arm.UC_ARM_REG_CPSR) == fx['cpsr'],
                'model did not keep the entry CPSR')
        r0 = fx.get('r0', 'page')
        self.m.reg_write(arm.UC_ARM_REG_R0, self.page if r0 == 'page' else r0)

    def code(self, m, pc, size, _):
        if self.seen_cpsr is not None and (self.entry[0] <= pc < self.entry[1] or
                                           self.own[0] <= pc < self.own[1]):
            if struct.unpack('<I', m.mem_read(pc, 4))[0] == MRS_R4_CPSR:   # entry stub and resident .late
                m.reg_write(arm.UC_ARM_REG_R4, self.seen_cpsr)
                m.reg_write(arm.UC_ARM_REG_PC, pc + 4)
                return
        super().code(m, pc, size, _)


lc.AP = PsciAP                                         # lc.World.power_on builds lc.AP

P, OK, NA, NR = 'POWERED', 'OK', 'NO_ARM', 'NO_READY'
WAIT, HOLD_E, HOLD_R = 'wait', 'hold in entry', 'hold in resident'
CASES = []


def case(name, gate, ends, holds=None, **kw):
    CASES.append(dict(name=name, launch=[P] * 3, gate=gate, ends=ends, holds=holds or {},
                      toggles=[1, 2, 3], smc=True, **kw))


case('CPU_ON entry: SVC, A/I/F masked, GIC CPU interface off, r0 = context_id',
     [OK] * 3, [WAIT] * 3)
case('CPU_ON entry with the GIC CPU interface already on', [OK] * 3, [WAIT] * 3,
     ap={n: dict(gicc_ctlr=0x21, pmr=0xfe) for n in (1, 2, 3)})
case('CPU_ON entry, r0 = junk instead of the page', [OK] * 3, [WAIT] * 3,
     ap={n: dict(r0=0x13579bdf + n) for n in (1, 2, 3)})
case('CPU2 enters in Hyp mode (earlier firmware enabled HVC)', [OK, NA, OK], [WAIT, HOLD_E, WAIT],
     holds={2: []}, ap={2: dict(mrs_cpsr=0x1da)})
case('CPU3 enters with A and F unmasked', [OK, OK, NA], [WAIT, WAIT, HOLD_E],
     holds={3: []}, ap={3: dict(cpsr=0x093)})
case('CPU1 cannot set ACTLR.SMP (NSACR.NS_SMP clear)', [NA, OK, OK], [HOLD_E, WAIT, WAIT],
     holds={1: [('actlr', 0x40)]}, ap={1: dict(ns_smp=False)})
case('CPU3 enters with the I-cache on', [OK, OK, NA], [WAIT, WAIT, HOLD_E],
     holds={3: []}, ap={3: dict(sctlr=0x00c51078)})
case('CPU2 enters with SCTLR.Z set, descriptor expects 0', [OK, NA, OK], [WAIT, HOLD_R, WAIT],
     ap={2: dict(sctlr=0x00c50878)})
case('SGI to CPU1 never arrives (SGIs not in Group 1)', [NR, OK, OK], [WAIT] * 3, drop_sgi=(1,))


def check_aps(c, w, mask):
    label, out = c['name'], {}
    for n in (1, 2, 3):
        require(n in w.aps, f'{label}: CPU{n} never started')
        ap = w.aps[n]
        want = c['ends'][n - 1]
        entry_writes = [x for x in ap.writes if x[0] != 'mem' and x[:2] != ('gicc', 0x10)]
        require(ap.term == want, f'{label}: CPU{n} ended {ap.term}, want {want}')
        if want == HOLD_E:
            require(entry_writes == c['holds'][n], f'{label}: CPU{n} entry writes {entry_writes}')
        else:
            require(entry_writes == lc.ENTRY_OK_WRITES, f'{label}: CPU{n} entry writes {entry_writes}')
        state = struct.unpack('<I', bytes(ap.m.mem_read(ap.page + 0xf20, 4)))[0]
        require(bool(mask >> n & 1) == (state == lc.RDY1), f'{label}: CPU{n} RDY1 vs mask')
        if want != WAIT:
            require(state == 0, f'{label}: CPU{n} held but wrote receipt state 0x{state:08x}')
        out[f'CPU{n}'] = dict(end=ap.term, entry_writes=[list(x) for x in entry_writes],
                              receipt_state='0x%08x' % state)
    return out


def run_cases(lib, entry_raw, entry_sym, raw, sym, names):
    out, traces = [], {}
    for c in CASES:
        w = lc.World(lib, entry_raw, entry_sym, raw, sym, c)
        launched, lres, mask, gres = w.go(*names)
        label = c['name']
        require(lres == c['launch'], f'{label}: launch {lres}')
        require(gres == c['gate'], f'{label}: gate {gres}')
        require(mask == sum(1 << (i + 1) for i, r in enumerate(gres) if r == OK), f'{label}: mask')
        lc.check_bsp(c, w, launched)
        aps = check_aps(c, w, mask)
        rows = wc.madt_rows(wc.split_tables(lib, w.cores, mask)['APIC'])
        require(rows == wc.expected_rows(w.cores, mask), f'{label}: MADT {rows}')
        traces[label] = (w.events, {n: ap.writes for n, ap in w.aps.items()})
        out.append(dict(case=label, gate=gres, mask='0x%x' % mask, aps=aps,
                        madt_gicc=[dict(uid=u, gic_if=i) for u, i, _, _, _ in rows]))
    base, junk_r0 = CASES[0]['name'], CASES[2]['name']
    require(traces[base] == traces[junk_r0], 'entry depends on r0 (context_id)')
    again = lc.World(lib, entry_raw, entry_sym, raw, sym, CASES[0], junk=0x2468ace0)
    again.go(*names)
    require((again.events, {n: ap.writes for n, ap in again.aps.items()}) == traces[base],
            'entry depends on register contents other than r0')
    return out


def suite(work, tag, texts, raw, sym):
    entry_raw, entry_sym = lc.build_entry(work, texts['entry'], tag)
    lib = lc.build(work, tag, texts['gate'], texts['fill'], texts['launch'])
    names = (lc.enum(texts['launch'], 'mal_result', 'MAL_'), lc.enum(texts['gate'], 'mwg_result', 'MWG_'))
    return entry_raw, run_cases(lib, entry_raw, entry_sym, raw, sym, names)


MUTATIONS = [
    ('entry: no PMR write', '    str r4, [r7, #4]                @ PMR\n', ''),
    ('entry: no GIC CPU interface enable',
     '    str r4, [r7]                    @ CTLR: EnableGrp1, EOImodeNS=0\n', ''),
    ('entry: no mode check', '    cmp r4, r5\n    bne .Lhold\n    mrc p15, 0, r4, c0, c0, 0',
     '    mrc p15, 0, r4, c0, c0, 0'),
    ('entry: no ACTLR readback',
     '    tst r5, #0x40                   @ an ignored write cannot qualify the core\n    beq .Lhold\n', ''),
    ('entry: no SCTLR check', '    movw r5, #0x1005\n    tst r4, r5\n    bne .Lhold\n', '    movw r5, #0x1005\n'),
    ('entry: uses r0 as the page', '    ldr r0, [r6, r3, lsl #2]', '    nop'),
]


def mutations(work, texts, raw, sym):
    out = []
    for i, (label, old, new) in enumerate(MUTATIONS):
        changed = dict(texts)
        require(changed['entry'].count(old) == 1, f'mutation anchor missing: {label}')
        changed['entry'] = changed['entry'].replace(old, new)
        try:
            suite(work, f'mut{i}', changed, raw, sym)
        except ValueError as exc:
            out.append(dict(mutation=label, rejected_by=str(exc)))
            continue
        raise SystemExit(f'FAIL: mutation survived: {label}')
    return out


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
                 entry=lc.ENTRY_S.read_text())
    with tempfile.TemporaryDirectory(prefix='mocha-psci-entry-', dir='/var/tmp') as tmp:
        work = Path(tmp)
        entry_raw, cases = suite(work, 'prod', texts, raw, sym)
        receipt = dict(
            schema='mocha-cpu-psci-entry/1',
            status='Host-only replay of the AP side. No CPU_ON launcher exists; not linked into any '
                   'board build; no device, VM or Windows was used.',
            source={'check.py': sha(Path(__file__))},
            pinned_inputs={lc.rel(k): v for k, v in {**OWN_PINS, **lc.PINS}.items()},
            entry_image=dict(bytes=len(entry_raw), sha256=hashlib.sha256(entry_raw).hexdigest()),
            spec=dict(document='ARM DEN 0022C (PSCI 0.2)',
                      sha256='a866dc374394c4dac4ef79b12c756d596748977b061c1f3743332b1b4f12e6bd',
                      sections=['5.1.4 CPU_ON', '5.2.2 return codes', '6.4 initial state']),
            fixture=dict(cpu_on_entry=dict(cpsr='0x1d3', sctlr='0x00c50078 (QEMU Cortex-A15 reset value; '
                                                               'board CPU0 also has Z=0)',
                                           actlr=0, nsacr_ns_smp=1, gicc_ctlr_ns_view=0,
                                           gicc_pmr_ns_view=0, r0='context_id = own page PA',
                                           other_registers='junk'),
                         boot_cpu_side='../cpu-ap-launch mal_launch() unchanged, used only to lay out '
                                       'pages and to start each AP'),
            cases=cases,
            register_independence='first case repeated with r0 = junk and with different junk in the other '
                                  'registers: identical boot-CPU events and AP writes',
            mutations=mutations(work, texts, raw, sym),
            limits=[
                'Unicorn 2.1 does not hold CPSR mode 0x1a (Hyp); the Hyp case feeds 0x1da to every '
                '"mrs r4, cpsr" instead (the entry stub has one, the resident one, at image offset 0x404 '
                'in .late). Real Hyp entry would also bank SP/LR differently; neither is used before '
                'those checks.',
                'PSCI says A/I/F "should typically" be masked and requires SCTLR.I/C/M = 0; what the '
                "tablet's firmware actually does is unknown until read on the board.",
                'Group 0/1 assignment of each AP\'s SGIs is not modelled; a lost SGI stands for it.',
                'The boot-CPU side is the old launcher; a CPU_ON launcher still has to be designed, '
                'written and checked on its own, and EXPERIMENT-HOLDS.md still applies.',
            ])
    text = json.dumps(receipt, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        print('OK: %d CPU_ON entry cases, %d mutations rejected; entry %s' % (
            len(cases), len(receipt['mutations']), receipt['entry_image']['sha256'][:16]))
    elif args.write:
        require(not RECEIPT.exists(), 'receipt.json exists')
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
