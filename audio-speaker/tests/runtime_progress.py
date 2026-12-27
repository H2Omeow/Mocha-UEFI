#!/usr/bin/env python3
"""Replay the live RUN watchdog in two linked ARM drivers. All device inputs are synthetic."""
import argparse
import json
import os
from collections import deque
from hashlib import sha256
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pinned_arm as old_test
from pinned_arm import AMP, BOARD, Machine, R, ROOT, UC_ARM_REG_SP

CONTROL = ROOT / 'build/windows-triad-r7/audio-format-fix-1'
OLD_SYS = '0f787c34766696451c4ad033de3990024ff99f62b137dd4b73b5775ded240464'
OLD_MAP = 'fcb9343c991e250df686194dc985504273e81b8e55e39fcf93e7a9ada6c8a69f'
NOMINAL = 192000


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


class ClockedBoard(Machine):
    """Supply independent residue and completed-bank inputs; don't simulate sound or IRQ delivery."""
    def __init__(self, folder, rate=NOMINAL, aperture=0x500):
        super().__init__(folder, rate, aperture)
        self.units = 0               # byte-microseconds; no truncation at a rate change
        self.epoch = None
        self.events = deque([(500000, rate, '')])
        self.waits = []
        self.edge = ''
        self.frozen_time = None
        self.residue_reads = []
        self.status_reads = []
        self.sr_reads = 0

    def work(self):
        return self.units + (0 if self.epoch is None else (self.us - self.epoch) * self.rate)

    def transferred(self):
        return self.work() // 1000000 & ~15

    def mmwrite(self, u, off, size, value, idx):
        if idx == 9 and off == 0 and value & 0x80000000 and not self.field('started', 1):
            self.units, self.epoch, self.edge = 0, None, ''
        if idx == 12 and off == 0:
            if value & 0x80000000 and self.epoch is None:
                self.epoch = self.us
            elif not value & 0x80000000 and self.epoch is not None:
                self.units, self.epoch = self.work(), None
        if idx == 9 and off == 4 and value & 0x40000000:
            self.edge = ''
        return super().mmwrite(u, off, size, value, idx)

    def mmread(self, u, off, size, idx):
        if idx == 9 and off in (4, 0x24):
            self.bounds_check(idx, off, size)
            if off == 4:
                self.sr_reads += 1
                seen = self.edge == 'pending' or (self.edge == 'race' and self.sr_reads >= 2)
                self.status_reads.append(seen)
                return 0x40000000 if seen else 0
            period = self.field('period')
            self.dma_reads += 1
            value = period - 4 - self.transferred() % period
            if self.edge == 'race' and self.sr_reads == 1:
                value = 0            # final word just before the bank switches
            self.residue_reads.append(value)
            return value
        return super().mmread(u, off, size, idx)

    def kernel(self, u, pc, size, data):
        name = self.stubs[pc]
        if name == 'KeAcquireInterruptSpinLock' and self.field('started', 1):
            period = self.field('period')
            banks = self.transferred() // period
            # The ISR's completed count excludes the one EOC still awaiting service.
            assert not self.edge or banks > 0
            self.set('completed', (banks - bool(self.edge)) & 0xffffffff)
        if name == 'KeQueryInterruptTimePrecise' and self.frozen_time is not None:
            tick = self.frozen_time
            u.mem_write(u.reg_read(R[0]), struct.pack('<Q', tick))
            u.reg_write(R[0], tick & 0xffffffff)
            u.reg_write(R[1], tick >> 32)
            return
        if name == 'KeWaitForSingleObject' and u.reg_read(R[0]) == BOARD + self.layout['monitorWake']:
            timeout, = struct.unpack('<I', u.mem_read(u.reg_read(UC_ARM_REG_SP), 4))
            armed = self.field('state') == 3 and not self.field('fault', 1)
            assert bool(timeout) == armed
            if timeout:
                assert struct.unpack('<q', u.mem_read(timeout, 8))[0] == -5000000
            self.waits.append((armed, self.dma_reads, self.transferred(), self.chips.rx_count))
            if not self.events:
                u.mem_write(BOARD + self.layout['closing'], b'\x01')
                u.reg_write(R[0], 0)
                return
            delta, rate, mode = self.events.popleft()
            assert armed and self.epoch is not None
            self.units, self.epoch, self.rate = self.work(), self.us, rate
            if mode in ('pending', 'race', 'near-wrap'):
                period = self.field('period')
                target = 2**32 - 49152 if mode == 'near-wrap' else (self.transferred() // period + 1) * period
                delta = (target * 1000000 - self.units + rate - 1) // rate
                assert delta > 0
            self.us += delta
            self.edge = mode if mode in ('pending', 'race') else ''
            self.sr_reads = 0
            if mode == 'frozen':
                self.frozen_time = self.us * 10
            self.monitor = 1
            u.reg_write(R[0], 0x102)
            return
        return super().kernel(u, pc, size, data)


def checked_build(folder, control):
    report = json.loads((folder / 'build.json').read_text())
    sys_hash = digest(folder / 'unsigned/MochaAud.sys')
    map_hash = digest(folder / 'MochaAud.map')
    assert (sys_hash, map_hash) == (report['sys_sha256'], report['map_sha256'])
    assert report['target'] == 'ARMNT 15035' and not report['endpoint_only']
    if control:
        assert (sys_hash, map_hash) == (OLD_SYS, OLD_MAP)
    else:
        assert sys_hash != OLD_SYS
        for path, desc in report['sources'].items():
            assert digest(ROOT / path) == desc['sha256'], path
    return sys_hash


def run_case(folder, events, fault, *, edge='', resume=False, amp_fault=False, old=False):
    m = ClockedBoard(folder)
    assert m.state(3) == 0 and len(m.chips.unmutes) == 2
    if resume:
        assert m.state(2) == 0 and not m.field('running', 1)
        frozen = m.transferred()
        m.us += 1500000
        assert m.transferred() == frozen and m.state(3) == 0
    if amp_fault:
        m.faultbits = 4  # right amplifier overtemperature; DMA remains healthy
    m.events = deque(events)
    m.residue_reads.clear()
    m.status_reads.clear()
    m.call('Monitor', BOARD)
    assert m.monitor == 2 and not m.events and len(m.waits) == 1 + len(events)
    assert all(w[0] for w in m.waits[:-1]) and m.waits[-1][0] == (not fault)
    assert bool(m.field('fault', 1)) == fault and bool(m.field('running', 1)) != fault
    if fault:
        assert m.field('state') == 0 and not m.field('started', 1)
        assert all(m.chips.parked(a) for a in AMP)
        assert m.state(4) != 0 and m.state(3) != 0  # no automatic retry
    else:
        assert m.field('state') == 3 and all(m.chips.sws(a) for a in AMP)
    if old:
        assert not m.residue_reads          # original monitor only inspected the amps
    elif not fault:
        samples = m.waits[-1][1] - m.waits[0][1]
        extra = 2 * sum(dt < 40000 or dt > 2000000 or flag == 'near-wrap' for dt, _, flag in events if flag not in ('pending', 'race'))
        assert samples == len(events) + extra + (edge == 'race'), (samples, events)
        assert m.waits[-1][3] > m.waits[0][3]  # amp health checks still ran
    if edge:
        assert m.residue_reads == ([0, 65532] if edge == 'race' else [65532])
        assert m.status_reads == ([False, True] if edge == 'race' else [True])
    if any(mode == 'near-wrap' for _, _, mode in events):
        assert m.waits[-2][2] < 2**32 <= m.waits[-1][2]
    assert m.state(0) == 0 and not m.field('fault', 1)
    return 'parked and latched' if fault else 'running'


def run(candidate):
    assert checked_build(CONTROL, True) == OLD_SYS
    sys_hash = checked_build(candidate, False)
    tick = (500000, NOMINAL, '')
    stall = (500000, 0, '')
    for label, rate in [('stall', 0), ('44.1 kHz', 176400)]:
        print('control', label, run_case(CONTROL, [(500000, rate, '')], False, old=True), flush=True)
    cases = [
        ('normal, three ticks', [tick] * 3, False, {}),
        ('post-RUN stall', [stall], True, {}),
        ('late-onset stall', [tick, tick, stall], True, {}),
        ('half rate', [(500000, 96000, '')], True, {}),
        ('44.1 kHz', [(500000, 176400, '')], True, {}),
        ('double rate', [(500000, 384000, '')], True, {}),
        ('inside rate tolerance', [(500000, 188160, '')], False, {}),
        ('late but healthy', [(3000000, NOMINAL, '')], False, {}),
        ('late and stalled', [(3000000, 0, '')], True, {}),
        ('short window, reseed', [(1000, NOMINAL, ''), tick], False, {}),
        ('short window, stalled', [(1000, 0, '')], True, {}),
        ('unusable time source', [(3000000, NOMINAL, 'frozen')], True, {}),
        ('32-bit byte wrap', [(0, NOMINAL, 'near-wrap'), tick], False, {}),
        ('pending EOC', [(0, NOMINAL, 'pending')], False, {'edge': 'pending'}),
        ('EOC races residue', [(0, NOMINAL, 'race')], False, {'edge': 'race'}),
        ('pause/resume', [tick], False, {'resume': True}),
        ('pause/resume then stall', [stall], True, {'resume': True}),
        ('healthy DMA, amplifier trip', [tick], True, {'amp_fault': True}),
    ]
    for label, events, fault, kwargs in cases:
        print('candidate', label, run_case(candidate, events, fault, **kwargs), flush=True)
    # Keep the archived test and its binary pins unchanged. Only provide its
    # missing modeled completed-bank credits so faults aren't masked by false stalls.
    with patch.object(old_test, 'Machine', ClockedBoard):
        prior = old_test.suite(candidate)
    print(f'{len(cases)} runtime cases; 2 old controls; {len(prior)} existing backend cases; SYS {sys_hash}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', type=Path, nargs='?', help='existing private build; default: build current sources temporarily')
    parser.add_argument('--full', action='store_true', help='also test linked filters, routes, registration, pin admission, WaveRT buffers and Windows 15035 imports')
    args = parser.parse_args()
    if not __debug__:
        parser.error('assertions must be enabled; do not use -O')
    with TemporaryDirectory(prefix='mocha-audio-watchdog-') as tmp:
        env = dict(os.environ, TMPDIR=tmp, PYTHONDONTWRITEBYTECODE='1')
        def invoke(script, *argv, xvfb=False):
            prefix = ['xvfb-run', '-a'] if xvfb else []
            subprocess.run([*prefix, sys.executable, '-B', ROOT/script, *argv], cwd=ROOT, env=env, check=True)
        if args.candidate is None:
            candidate = Path(tmp) / 'candidate'
            invoke('audio-windows/build.py', '--out', candidate, xvfb=True)
        else:
            candidate = args.candidate.resolve(strict=True)
        run(candidate)
        if args.full:
            image = candidate / 'unsigned/MochaAud.sys'
            invoke('triad-r7/audio-contract/compare.py', '--driver', image)
            for test in ('formats.py', 'probe.py', 'route_linked.py', 'registration.py', 'pin_admission.py', 'wavert_buffers.py'):
                invoke('triad-r7/audio-contract/' + test, candidate)
            invoke('audio-windows/verify_target.py', '--driver', image, '--report', Path(tmp) / 'imports.json')


if __name__ == '__main__':
    main()
