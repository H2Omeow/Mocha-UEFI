"""Unicorn replay of the linked PSCI CPU1-3 publisher (imported by build.py).

Everything is ../cpu-ap-board/replay.py (imported by build.py through ../cpu-ap-board/build.py,
hash-pinned): CPU0 runs the linked mach_cpu_init, winprobe_install_acpi and winprobe_remove_acpi;
EFI services, console, clock, cache maintenance, HIDREV, MC and GICD are its models; CPU1-3 are
separate Unicorn CPUs running the real entry and resident code. Changes:
  - register accessors: no PMC TOGGLE at all; PMC STATUS only for mach_cpu_init (the erratum 799270
    device read in ../cpu-ap-board/ap-early.c);
  - the SMC instruction (the one in mab_psci) is the PSCI fixture: it records r0-r3; PSCI_VERSION
    returns the fixture version (default 0x00000002); CPU_ON returns the fixture value and, when that
    is 0, starts the AP at r2 with r0 = r3 in the CPU_ON entry state of ../cpu-psci-entry; any other
    function fails the case. Before returning it overwrites r1-r3, ip and lr with junk (unless the
    case says the firmware preserves them), which a wrong clobber list in mab_psci would trip over.
"""
import sys
from pathlib import Path

import unicorn as uc
from unicorn import arm_const as arm

base = sys.modules['replay']
need, Failure = base.need, base.Failure
need(Path(base.__file__).resolve() == Path(__file__).resolve().parents[1] / 'cpu-ap-board/replay.py',
     'base replay is not ../cpu-ap-board/replay.py')

VERSION, CPU_ON = 0x84000000, 0x84000003
NOT_SUPPORTED, INVALID, ALREADY_ON, DENIED = 0xffffffff, 0xfffffffe, 0xfffffffc, 0xfffffffd
JUNK = {arm.UC_ARM_REG_R1: 0xdead0001, arm.UC_ARM_REG_R2: 0xdead0002, arm.UC_ARM_REG_R3: 0xdead0003,
        arm.UC_ARM_REG_R12: 0xdead000c, arm.UC_ARM_REG_LR: 0xdead000e}
ACCESSORS = {k: v for k, v in base.ACCESSORS.items() if k[0] != 'pmc'}
ACCESSORS[('pmc', 0x438, 'r')] = {'mach_cpu_init'}


class Session(base.Session):
    PsciAP = None                                   # set by build.py: ../cpu-psci-entry PsciAP

    def mmio_access(self, m, access, address, size, value, dev):
        pc = m.reg_read(arm.UC_ARM_REG_PC)
        off = address & 0xfff
        fn = self.function_at(pc)
        kind = 'w' if access == uc.UC_MEM_WRITE else 'r'
        self.events.append(('mmio', dev, off, kind, fn))
        if fn not in ACCESSORS.get((dev, off, kind), ()):
            self.errors.append(f'{dev}+0x{off:x} {kind} from {fn}')
            m.emu_stop()
        if kind == 'r' and fn == 'mach_cpu_init':
            self.l2_used = self.icount

    def smc(self, m, pc, size, _):
        fn, a1, a2, a3 = (m.reg_read(base.REGS[i]) for i in range(4))
        self.events.append(('psci', fn, a1, a2, a3))
        w = self.world
        if fn == VERSION:
            ret = self.fx.get('version', 0x00000002)
        elif fn == CPU_ON:
            if a1 not in (1, 2, 3):
                ret = ALREADY_ON if a1 == 0 else INVALID
            elif a1 in w.aps:
                ret = ALREADY_ON
            else:
                ret = self.fx.get('on_ret', {}).get(a1, 0)
                if ret == 0 and a1 not in self.fx.get('never_runs', ()):
                    w.entry_pa = a2
                    ap = w.aps[a1] = self.PsciAP(w, a1, dict(self.fx.get('ap', {}).get(a1, {}), r0=a3), a1)
                    self.ap_run(a1, lambda: ap.run(a2))
        else:
            self.errors.append(f'PSCI function 0x{fn:08x}')
            ret = NOT_SUPPORTED
        m.reg_write(arm.UC_ARM_REG_R0, ret)
        if not self.fx.get('preserve'):
            for reg, value in JUNK.items():
                m.reg_write(reg, value)
        m.reg_write(arm.UC_ARM_REG_PC, pc + 4)

    def install(self):
        first = len(self.events)
        out = base.Session.install(self)
        w = self.world if self.world and self.world.k == self.k else None
        calls = []
        for e in self.events[first:]:
            if e[0] != 'psci':
                continue
            if e[1] == VERSION:
                need(e[2:] == (0, 0, 0), f'PSCI_VERSION arguments {e[2:]}')
                calls.append('VERSION')
            else:
                need(e[1] == CPU_ON and w and e[3] == w.base + 0x800 and e[4] == w.base + 0x1000 * e[2],
                     f'CPU_ON arguments {[hex(x) for x in e[1:]]}')
                calls.append(f'ON {e[2]}')
        out['psci'] = calls
        out['psci_line'] = [x for x in out['log'] if x.startswith('WINPROBE PSCI ')]
        return out


SET, UNTOUCHED, FIELD, SCTLR_LATE = base.SET, base.UNTOUCHED, base.FIELD, base.SCTLR_LATE
S3, OK3, ALL_ON = ['STARTED'] * 3, ['OK'] * 3, ['VERSION', 'ON 1', 'ON 2', 'ON 3']
FOUR = dict(status='0x0', psci=ALL_ON, pmc_writes=[], sgir=['0x20006', '0x40006', '0x80006'], actlr='0x40',
            launch=S3, gate=OK3, cpus=[0, 1, 2, 3], aps=dict(CPU1='wait', CPU2='wait', CPU3='wait'))
ONLY0 = dict(status='0x0', psci=[], pmc_writes=[], sgir=[], actlr='0x0', launch=[], gate=[], cpus=[0], aps={})
SCENARIOS = [
    dict(name='board values of 2026-12-12, PSCI 0.2; remove; second install in the same session',
         fx={}, steps=[('early', SET), ('install', FOUR), ('remove', ['tables#1']),
                       ('install', dict(ONLY0, actlr='0x40')), ('remove', ['parking#2', 'tables#2'])],
         kept='parking#1'),
    dict(name='PSCI 1.0', fx=dict(version=0x10000),
         steps=[('early', SET), ('install', FOUR), ('remove', ['tables#1'])], kept='parking#1'),
    dict(name='firmware preserves r1-r3, ip and lr', fx=dict(preserve=True),
         steps=[('early', SET), ('install', FOUR), ('remove', ['tables#1'])], kept='parking#1'),
    dict(name='MMU and D-cache already on at board_init_f (SCTLR 0x10c5107d)', fx=dict(sctlr_f=SCTLR_LATE),
         steps=[('early', UNTOUCHED), ('install', ONLY0), ('remove', ['parking#1', 'tables#1'])], kept=None),
    dict(name='NSACR.NS_SMP clear (0x00020c00)', fx=dict(nsacr=0x00020c00),
         steps=[('early', UNTOUCHED), ('install', ONLY0), ('remove', ['parking#1', 'tables#1'])], kept=None),
    dict(name='ACTLR.SMP write does not take effect', fx=dict(smp_write_ignored=True),
         steps=[('early', dict(SET, actlr_ignored=1, actlr='0x0')), ('install', ONLY0),
                ('remove', ['parking#1', 'tables#1'])], kept=None),
    dict(name='ACTLR.SMP already set', fx=dict(actlr=0x40),
         steps=[('early', dict(UNTOUCHED, actlr='0x40')), ('install', FOUR), ('remove', ['tables#1'])],
         kept='parking#1'),
    dict(name='MC_SECURITY_CFG0 reads 0 (secure)', fx=dict(mc_sec0=0),
         steps=[('early', SET), ('install', dict(ONLY0, actlr='0x40', launch=['SECURE_STATE'] * 3, gate=['-'] * 3)),
                ('remove', ['parking#1', 'tables#1'])], kept=None),
    dict(name='ITARGETSR0 reads 0x02020202', fx=dict(itargetsr0=0x02020202),
         steps=[('early', SET), ('install', dict(ONLY0, actlr='0x40')), ('remove', ['parking#1', 'tables#1'])],
         kept=None),
    dict(name='PSCI_VERSION returns -1', fx=dict(version=0xffffffff),
         steps=[('early', SET), ('install', dict(ONLY0, actlr='0x40', psci=['VERSION'], launch=['NO_PSCI_0_2'] * 3,
                                                 gate=['-'] * 3)),
                ('remove', ['parking#1', 'tables#1'])], kept=None),
    dict(name='every CPU_ON returns DENIED', fx=dict(on_ret={1: DENIED, 2: DENIED, 3: DENIED}),
         steps=[('early', SET), ('install', dict(FOUR, sgir=[], launch=['ON_REFUSED'] * 3, gate=['-'] * 3,
                                                 cpus=[0], aps={})),
                ('remove', ['tables#1'])], kept='parking#1'),
    dict(name='CPU2 CPU_ON returns ALREADY_ON', fx=dict(on_ret={2: ALREADY_ON}),
         steps=[('early', SET), ('install', dict(FOUR, sgir=['0x20006', '0x80006'],
                                                 launch=['STARTED', 'ON_REFUSED', 'STARTED'],
                                                 gate=['OK', 'BAD_CONFIG', 'OK'], cpus=[0, 1, 3],
                                                 aps=dict(CPU1='wait', CPU3='wait'))),
                ('remove', ['tables#1'])], kept='parking#1'),
    dict(name='SGI to CPU3 lost', fx=dict(drop_sgi=(3,)),
         steps=[('early', SET), ('install', dict(FOUR, gate=['OK', 'OK', 'NO_READY'], cpus=[0, 1, 2])),
                ('remove', ['tables#1'])], kept='parking#1'),
]
COMPARED = ('status', 'psci', 'pmc_writes', 'sgir', 'actlr', 'launch', 'gate', 'cpus', 'aps')


def psci_line(fx, calls):
    """What ap-retain-psci.c must print for this fixture and these calls."""
    version = fx.get('version', 0x00000002) if 'VERSION' in calls else 0
    on = [fx.get('on_ret', {}).get(n, 0) if f'ON {n}' in calls else 0 for n in (1, 2, 3)]
    return 'WINPROBE PSCI version=%08x cpu_on=%08x/%08x/%08x' % (version, *on)


class Linked(base.Linked):
    def case(self, sc):
        s = Session(self, sc['fx'])
        steps, kept = [], None
        for kind, want in sc['steps']:
            if kind == 'early':
                need(not steps, 'mach_cpu_init runs first')
                got = s.early()
                s.early_record = got['recorded']
                for key in base.EARLY_COMPARED:
                    need(got[key] == want[key], f"{sc['name']}: mach_cpu_init {key} = {got[key]!r}, want {want[key]!r}")
            elif kind == 'install':
                got = s.install()
                clear = 'WINPROBE boot CPU ACTLR.SMP is clear, CPU0 only'
                if clear in got['log']:
                    at = got['log'].index(clear)
                    rec = s.early_record
                    need(at and got['log'][at - 1] == 'WINPROBE board_init_f SCTLR=%s ACTLR=%s NSACR=%s' % tuple(rec),
                         f"{sc['name']}: line before the CPU0-only reason {got['log'][at - 1:at]}, record {rec}")
                for key in COMPARED:
                    need(got[key] == want[key], f"{sc['name']}: install {s.k} {key} = {got[key]!r}, want {want[key]!r}")
                line = [psci_line(s.fx, got['psci'])] if got['launch'] else []
                need(got['psci_line'] == line, f"{sc['name']}: install {s.k} PSCI line {got['psci_line']}, want {line}")
                if s.k == 1 and sc['kept']:
                    kept = (s.worlds[0], s.kept_snapshot(s.worlds[0]))
            else:
                got = s.remove(s.k)
                need(got == dict(status='0x0', freed=want), f"{sc['name']}: remove {s.k} {got}, want freed {want}")
            steps.append(dict(step=kind, **got))
        live = sorted(s.labels[a] for a in s.blocks)
        need(live == ([sc['kept']] if sc['kept'] else []), f"{sc['name']}: reserved at end {live}")
        wake = s.spurious_wake()
        if kept:
            need(s.kept_snapshot(kept[0]) == kept[1], f"{sc['name']}: kept pages changed")
        return dict(scenario=sc['name'], fixture={k: (hex(v) if isinstance(v, int) and not isinstance(v, bool)
                                                      else v) for k, v in sorted(s.fx.items()) if k != 'on_ret'},
                    on_ret={f'CPU{n}': hex(v) for n, v in sorted(s.fx.get('on_ret', {}).items())},
                    steps=steps, reserved_at_end=live, spurious_wake=wake, kept_pages_unchanged=bool(kept))

    def run_all(self):
        return [self.case(sc) for sc in SCENARIOS]

