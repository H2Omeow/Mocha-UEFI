#!/usr/bin/python3
"""Replay only four functions from the pinned STOCK recovery. No device, MMIO or boot."""
import argparse
import bisect
import io
import json
import struct
import sys
import zlib
from pathlib import Path
from zipfile import ZipFile

from unicorn import (Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_READ,
                     UC_HOOK_MEM_WRITE, UC_MEM_WRITE, UC_PROT_READ, UC_PROT_WRITE, UC_PROT_EXEC)
from unicorn import arm_const as arm

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'cpu-owner-audit'))
import recovery_clients as intake
sys.path.insert(0, str(HERE.parent / 'cpu-stock-secondary'))
import scan

need, sha = intake.need, intake.sha
RECEIPT = HERE / 'recovery-power.json'
MEMBER = '4e62e221c9ebcc3d1b59e58460ebb8867ed5fd6b138e6eab9330137150d226e6'
ENTRY = 'tegra12x_unpowergate_partition'
LOOKUP = 'tegra_dvfs_get_rail_by_name'
UP = 'tegra_dvfs_rail_power_up'
NATIVE = (ENTRY, LOOKUP, UP, '__gnu_mcount_nc')
LEAVES = ('strcmp', 'mutex_lock', 'mutex_unlock', 'regulator_enable', 'ktime_get',
          'tegra_dvfs_rail_on', 'get_clk_info', 'partition_clk_enable',
          'powergate_partition_assert_reset', 'powergate_partition_deassert_reset',
          'tegra_powergate_mc_flush_done', 'powergate_module', 'warn_slowpath_fmt')
GLOBALS = ('gpu_rail', 'dvfs_rail_list', 'dvfs_lock', 'arm_delay_ops',
           'timekeeping_suspended', 'tegra12x_powergate_partition_info')
MASK = (1 << 32) - 1
RW, RX = UC_PROT_READ | UC_PROT_WRITE, UC_PROT_READ | UC_PROT_EXEC
DATA, DELAY, STOP, SP = 0x120000, 0x140000, 0x150000, 0x170ff0
OTHER, GPU, REG = DATA + 0x100, DATA + 0x200, DATA + 0x380
OTHER_NAME, GPU_NAME = DATA + 0x400, DATA + 0x420
CLOCK = DATA + 0x500
CLAMP = 0xfdc0e6d4   # Recovery's one GPU-clamp store, in a private emulator page.
CALLER = tuple(getattr(arm, 'UC_ARM_REG_R%d' % n) for n in range(4, 12))


class Image:
    def __init__(self, archive):
        pkg_hash = intake.pairs.PACKAGES['STOCK-mocha']
        pkg = intake.pairs.pinned(archive, pkg_hash, 24 * intake.MIB)
        with ZipFile(io.BytesIO(pkg)) as z:
            rec = intake.pairs.member(z, 'recovery.img', 18 * intake.MIB)
        need(sha(rec) == MEMBER, 'Not the pinned STOCK recovery')
        fmt, off, length, digest, _ = intake.FORMATS[MEMBER]
        start, size = intake.sections(rec)['kernel']
        dec = zlib.decompressobj(31)
        self.raw = dec.decompress(rec[start + off:start + size], length + 1)
        need(fmt == 'gzip' and dec.eof and len(self.raw) == length and sha(self.raw) == digest,
             'Recovery Image identity differs')
        rows, layout = scan.symbols(self.raw)
        need(layout['count'] == 89461, 'Unexpected recovery symbol count')
        ordered = sorted({a for a, _, _ in rows})
        self.syms, self.code = {}, {}
        wanted = set(NATIVE + LEAVES + GLOBALS)
        for addr, kind, name in rows:
            if name in wanted:
                need(name not in self.syms, 'Ambiguous symbol: ' + name)
                self.syms[name] = addr
                if name in NATIVE:
                    end = ordered[bisect.bisect_right(ordered, addr)]
                    need(kind.lower() == 't' and addr % 4 == 0 and 0 < end-addr <= 1024,
                         'Not a bounded ARM text symbol: ' + name)
                    self.code[name] = self.take(addr, end-addr)
        need(set(self.syms) == wanted, 'Required recovery symbol missing')
        self.info = dict(zip_sha256=pkg_hash, recovery_sha256=MEMBER, image_sha256=digest,
                         image_bytes=length, kallsyms=layout['count'], executed_symbols={
                             n: dict(entry=hex(self.syms[n]), bytes=len(b), sha256=sha(b))
                             for n, b in self.code.items()})

    def take(self, a, n):
        i = a - scan.BASE
        need(0 <= i <= len(self.raw)-n, 'Read outside pinned Image')
        return self.raw[i:i+n]


class Replay:
    def __init__(self, img, names=(), cached=False, connected=False, in_band=True,
                 clock_info=False, enable=0, clock=0, suspended=False):
        self.img, self.s = img, img.syms
        self.m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        self.areas, self.pages, self.leaves = [], {}, {}
        self.locked, self.enable, self.clock = False, enable, clock
        self.pg = self.s['tegra12x_powergate_partition_info'] + 0x70
        for name, code in img.code.items():
            a = self.s[name]
            self.map(a, len(code), RX)
            self.m.mem_write(a, code)
            self.areas.append((a, a+len(code)))
        for name, a in [(n, self.s[n]) for n in LEAVES] + [('delay', DELAY)]:
            self.map(a, 4, RX)
            self.m.mem_write(a, struct.pack('<I', 0xe12fff1e))  # bx lr; result set by leaf model
            self.leaves[a] = name
        self.map(STOP, 4, RX)
        for name in GLOBALS:
            self.map(self.s[name], 256 if name == 'tegra12x_powergate_partition_info' else 16, RW)
        for addr in (DATA, SP, CLAMP):
            self.map(addr, 4, RW)
        self.word(self.s['arm_delay_ops']+4, DELAY)
        self.word(self.s['timekeeping_suspended'], int(suspended))
        self.word(self.s['gpu_rail'], GPU if cached else 0)
        self.word(self.pg+12, CLOCK if clock_info else 0)
        self.word(CLAMP, 1)
        self.word(CLAMP-4, 0x12345678)
        self.word(CLAMP+4, 0x89abcdef)
        self.m.mem_write(OTHER_NAME, b'vdd_core\0')
        self.m.mem_write(GPU_NAME, b'vdd_gpu\0')
        self.word(OTHER, OTHER_NAME)
        self.word(GPU, GPU_NAME)
        self.word(GPU+0x78, REG if connected else 0)
        self.m.mem_write(GPU+0x51, bytes([int(in_band)]))
        self.rail_list(names)
        self.m.hook_add(UC_HOOK_CODE, self.instruction)
        self.m.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.memory,
                        begin=CLAMP & ~4095, end=CLAMP | 4095)

    def map(self, a, size, perms):
        for page in range(a & ~4095, ((a+size-1) & ~4095)+1, 4096):
            if page not in self.pages:
                self.m.mem_map(page, 4096, perms)
                self.pages[page] = perms
            need(perms == self.pages[page], 'Conflicting page permissions')

    def word(self, a, value=None):
        if value is None:
            return struct.unpack('<I', self.m.mem_read(a, 4))[0]
        self.m.mem_write(a, struct.pack('<I', value & MASK))

    def rail_list(self, rails):
        head = self.s['dvfs_rail_list']
        nodes = [head] + [r+0x58 for r in rails]
        for i, p in enumerate(nodes):
            self.word(p, nodes[(i+1) % len(nodes)])
            self.word(p+4, nodes[i-1])

    def string(self, a):
        if a in (OTHER_NAME, GPU_NAME):
            raw = self.m.mem_read(a, 32)
        else:
            raw = self.img.take(a, 192)
        need(0 in raw, 'Unterminated model argument')
        return bytes(raw[:raw.index(0)]).decode('ascii')

    def memory(self, uc, kind, a, size, value, _):
        need((kind, a, size, value) == (UC_MEM_WRITE, CLAMP, 4, 0), 'Unexpected clamp-page access')
        self.events.append('clear_clamp')

    def instruction(self, uc, a, size, _):
        n = self.leaves.get(a)
        if n is None:
            need(size == 4 and any(lo <= a < hi for lo, hi in self.areas), 'Unexpected instruction')
            if a == self.s[LOOKUP]: self.events.append('lookup')
            if a == self.s[UP]: self.events.append('power_up')
            return
        r0, r1, r2 = (uc.reg_read(r) for r in (arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R1, arm.UC_ARM_REG_R2))
        ret = 0
        if n == 'strcmp':
            request, candidate = self.string(r0), self.string(r1)
            need(self.locked and request == 'vdd_gpu', 'Unexpected name lookup')
            ret, n = int(request != candidate), 'compare:' + candidate
        elif n in ('mutex_lock', 'mutex_unlock'):
            need(r0 == self.s['dvfs_lock'] and self.locked == (n == 'mutex_unlock'), 'DVFS lock protocol')
            self.locked = not self.locked
        elif n == 'regulator_enable':
            need(self.locked and r0 == REG, 'Regulator called without bound handle')
            ret = self.enable
        elif n == 'ktime_get':
            need(self.locked and r0 == uc.reg_read(arm.UC_ARM_REG_SP), 'Unexpected time output')
            self.word(r0, 42)
            self.word(r0+4, 0)
        elif n == 'tegra_dvfs_rail_on':
            need(self.locked and r0 == GPU and r2 == 42, 'Wrong rail for accounting')
        elif n in ('get_clk_info', 'partition_clk_enable', 'powergate_partition_assert_reset',
                   'powergate_partition_deassert_reset'):
            need(r0 == self.pg and not self.locked, 'Wrong GPU partition')
            if n == 'get_clk_info': self.word(self.pg+12, CLOCK)
            else: need(self.word(self.pg+12) == CLOCK, 'Missing model clock metadata')
            if n == 'partition_clk_enable': ret = self.clock
        elif n in ('powergate_module', 'tegra_powergate_mc_flush_done'):
            need(r0 == 1 and not self.locked, 'Wrong partition ID')
        elif n == 'warn_slowpath_fmt':
            msg = self.string(r2).strip()
            need(msg in ('No GPU regulator?', 'Could not Un-Railgate %d'), 'Unexpected warning')
            n = 'warn:' + msg
        elif n == 'delay':
            need(r0 == 0xa3d702, 'Unexpected delay argument')
        else:
            raise ValueError('Unexpected leaf ' + n)
        self.events.append(n)
        uc.reg_write(arm.UC_ARM_REG_R0, ret & MASK)

    def call(self, result, events, cached):
        m = self.m
        before = self.word(CLAMP)
        self.events = []
        saved = tuple(0x14140000+i for i in range(len(CALLER)))
        for r, v in zip(CALLER, saved): m.reg_write(r, v)
        m.reg_write(arm.UC_ARM_REG_R0, 1)
        m.reg_write(arm.UC_ARM_REG_LR, STOP)
        m.reg_write(arm.UC_ARM_REG_SP, SP)
        m.emu_start(self.s[ENTRY], STOP, count=2048)
        got = struct.unpack('<i', struct.pack('<I', m.reg_read(arm.UC_ARM_REG_R0)))[0]
        need(m.reg_read(arm.UC_ARM_REG_PC) == STOP and m.reg_read(arm.UC_ARM_REG_SP) == SP and
             tuple(m.reg_read(r) for r in CALLER) == saved and not self.locked, 'Incomplete ARM return')
        need(got == result and self.events == events, 'Unexpected return or events: %r' % ((got, self.events),))
        need(self.word(self.s['gpu_rail']) == (GPU if cached else 0), 'Wrong cached rail')
        after = self.word(CLAMP)
        need(after == (0 if 'clear_clamp' in events else before) and self.word(CLAMP-4) == 0x12345678
             and self.word(CLAMP+4) == 0x89abcdef, 'Clamp or adjacent model words differ')
        return dict(result=got, events=list(self.events), cached_named_rail=cached,
                    modeled_clamp_before=before, modeled_clamp_after=after)


def measure(path):
    img = Image(path)
    lookup = ['lookup', 'mutex_lock']
    missing = ['warn:No GPU regulator?', 'warn:Could not Un-Railgate %d']
    failed = missing[1:]
    activation = ['delay', 'powergate_partition_assert_reset', 'delay', 'clear_clamp', 'delay',
                  'powergate_partition_deassert_reset', 'delay', 'tegra_powergate_mc_flush_done', 'delay']
    powered = ['power_up', 'mutex_lock', 'regulator_enable']
    account = ['ktime_get', 'tegra_dvfs_rail_on']
    ready = ['mutex_unlock', 'partition_clk_enable']
    runs = {}
    empty = Replay(img)
    runs['empty_list'] = empty.call(0, lookup + ['mutex_unlock'] + missing, False)
    named = Replay(img, names=(OTHER,))
    runs['other_name_only'] = named.call(0, lookup + ['compare:vdd_core', 'mutex_unlock'] + missing, False)
    named.rail_list((OTHER, GPU))
    first = lookup + ['compare:vdd_core', 'compare:vdd_gpu', 'mutex_unlock']
    runs['first_named_no_regulator'] = named.call(0, first + ['get_clk_info'] + activation, True)
    runs['same_cached_no_regulator'] = named.call(-2, ['power_up', 'mutex_lock', 'mutex_unlock'] + failed, True)
    for name, options, rc, trace in (
            ('cached_not_in_band', dict(in_band=False), -38, ['power_up'] + failed),
            ('cached_enable_refused', dict(enable=-5), -5, powered + ['mutex_unlock'] + failed),
            ('cached_clock_refused', dict(clock=-110), -110, powered + account + ready + ['powergate_module'] + failed),
            ('cached_success', {}, 0, powered + account + ready + activation),
            ('cached_timekeeping_suspended', dict(suspended=True), 0, powered + ready + activation)):
        runs[name] = Replay(img, cached=True, connected=True, clock_info=True, **options).call(rc, trace, True)
    return dict(schema='mocha-stock-recovery-gpu-power/1', source=img.info, calls=runs,
                coverage='Four original ARM functions; other calls modeled. No boot, real controller access, or rail measurement.',
                windows_started=False, physical_device_accessed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path, help='Local archive; must match the pinned STOCK digest.')
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    report = measure(args.archive)
    raw = (json.dumps(report, sort_keys=True, indent=2)+'\n').encode('ascii')
    if args.verify:
        need(RECEIPT.read_bytes() == raw, 'Retained GPU power evidence differs')
        print('PASS: %d STOCK recovery ARM calls; %s' % (len(report['calls']), sha(raw)))
    else:
        sys.stdout.buffer.write(raw)


if __name__ == '__main__':
    main()
