"""Run the linked code of wifi.c in Unicorn (imported by build.py). Host only; nothing touches a device.

The page the wrapper extends is one the real, linked publisher filled in ../cpu-ap-board/replay.py (build.py
captures it there). Here the publisher is a stub that puts that page back; from its return on everything is the
linked firmware, except these models:
  - the WLAN registers and the SDIO card: ../../wifi-board/verify.py, with the variants of ../wifi-sdio-probe;
    its identities are invented on purpose and are NOT a prediction;
  - the PMIC: three registers behind uclass_get_device_by_name(), pmic_reg_read() and pmic_reg_write();
  - udelay() (recorded, and the clock of the slow card), puts() (captured), video_sync_all().
Every access to a peripheral address and every write outside the stack is recorded and judged.
"""
import importlib.util
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
for _p in (ROOT / 'windows-desktop/touch-board', ROOT / 'windows-desktop'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import unicorn as uc                                            # noqa: E402
import handoff_check as hc                                      # noqa: E402

PAGE, TAIL = 4096, 0x800
ARENA, ARENA_SIZE = 0xdc800000, 64 * 4096                       # as ../cpu-ap-board/replay.py allocates
ACPI, TIMER, USB = hc.R + 0x4400, hc.R + 0x4700, 1
HANDLE = 0x7f000040
LOG, LOG_SIZE = 0x30000000, 0x400000
BUDGET, HOLD = 4000000, 5
LIMIT = 10000000                                                # microseconds of modelled time for the whole wrapper
SD_STATUS = 0x700b0030
PAD, KG, KGA = 0xfb, 0xd4, 0xd5
WANT = {PAD: (0x06, 0x02), KG: (0x05, 0x01), KGA: (0x05, 0x01)}
ORDER = (PAD, KG, KGA)
PMIC_START = {PAD: 0xa8, KG: 0x04, KGA: 0x00}                   # invented: every bit to be changed is wrong
GUID = hc.ACPI_GUID
OURS = ('mocha_wifi_clk', 'mocha_wifi_clk_bad', 'mocha_wifi_waited', 'mocha_wifi_host', 'mocha_wifi_published',
        'mocha_wifi_card')


class Failure(Exception):
    pass


def need(ok, message):
    if not ok:
        raise Failure(message)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


probe = load('mocha_wifi_sdio_probe_replay', TRIAD / 'wifi-sdio-probe/replay.py')
card_model = probe.model()                                      # checks its own pins


def reference(scenario='active', edits=()):
    """What the objects of ../../wifi-board, run alone, do on the same model."""
    with tempfile.TemporaryDirectory(prefix='mocha-wifi-ref-', dir='/var/tmp') as tmp:
        return probe.reference(card_model, probe.reference_elf(tmp), scenario, edits or {})


class Slow(card_model.CardMmio):
    """The card answers each command only after wait_us of the modelled time."""
    pending = due = 0

    def __init__(self, machine, scenario, desk, wait_us):
        self.desk, self.wait_us = desk, wait_us
        super().__init__(machine, scenario)

    def command(self, launch):
        before = self.mmio.get(SD_STATUS, 0)
        super().command(launch)
        self.pending = self.mmio[SD_STATUS] & ~before
        self.mmio[SD_STATUS] = before
        self.due = self.desk.now() + self.wait_us
        self.uc.mem_write(SD_STATUS, before.to_bytes(4, 'little'))

    def read(self, machine, access, address, width, value, data):
        if address == SD_STATUS:
            self.desk.reads += 1
            if self.pending:
                if self.desk.now() < self.due:
                    return                                      # memory still holds the last value
                self.mmio[SD_STATUS] = self.mmio.get(SD_STATUS, 0) | self.pending
                self.pending = 0
        super().read(machine, access, address, width, value, data)


class Desk:
    """One call of the linked wrapper."""

    def __init__(self, folder, symbols, page, at, scenario='active', edits=(), regs=None, absent=False,
                 unreadable=(), stuck=(), real_rc=0, slow=0):
        vm = self.vm = hc.machine(Path(folder) / 'firmware.bin', symbols)
        s, m = vm.s, vm.uc
        self.page, self.at, self.us, self.reads, self.slow = bytes(page), at, 0, 0, slow
        m.mem_write(s['__bss_start'], bytes(s['__bss_end'] - s['__bss_start']))
        m.mem_map(ARENA, ARENA_SIZE)
        m.mem_write(ARENA, b'\xa5' * ARENA_SIZE)
        m.mem_write(ACPI, bytes(16))
        self.regs = dict(PMIC_START if regs is None else regs)
        self.first = dict(self.regs)
        self.real, self.pmic, self.uclass, self.delays, self.text, self.sync = [], [], set(), [], '', 0
        self.trace, self.stray, self.errors = [], [], []
        self.card = Slow(m, scenario, self, slow) if slow else card_model.attach_mmio(m, scenario)
        if edits:
            probe.variant(self.card, edits)
        spans = [(s[n], s[n] + symbols[n][2]) for n in OURS]
        need(all(hi > lo for lo, hi in spans), 'sizes of our variables')

        def real(acpi, timer, usb, *_):
            self.real.append((acpi, timer, usb))
            if not real_rc:
                m.mem_write(at, self.page)
                m.mem_write(acpi, struct.pack('<QQ', at, at + PAGE))
            return real_rc

        def by_name(uclass, name, out, *_):
            self.uclass.add(uclass)
            if bytes(m.mem_read(name, 12)) != b'tps65913@58\0':
                self.errors.append('PMIC name')
            if absent:
                return -19
            vm.put(out, HANDLE)
            return 0

        def pmic_read(dev, reg, *_):
            self.pmic.append(('r', reg))
            if dev != HANDLE or reg not in self.regs:
                self.errors.append(f'PMIC read {dev:#x} {reg:#x}')
            return -5 if reg in unreadable else self.regs.get(reg, 0)

        def pmic_write(dev, reg, value, *_):
            self.pmic.append(('w', reg, value))
            if dev != HANDLE or reg not in self.regs or value > 0xff:
                self.errors.append(f'PMIC write {dev:#x} {reg:#x} {value:#x}')
            if reg not in stuck:
                self.regs[reg] = value
            return 0

        def delay(us, *_):
            self.delays.append(us)
            self.us += us
            if self.us > LIMIT:
                self.errors.append('Windows is kept waiting too long')
                m.emu_stop()
            return 0

        def puts(text, *_):
            self.text += bytes(m.mem_read(text, 512)).split(b'\0')[0].decode('ascii')
            return 0

        def sync(*_):
            self.sync += 1
            return 0

        def write(_m, _a, address, size, value, _):
            if at <= address and address + size <= at + PAGE:
                return
            if not any(lo <= address and address + size <= hi for lo, hi in spans):
                self.stray.append((hex(address), size))
        for name, fn in (('winprobe_install_acpi', real), ('uclass_get_device_by_name', by_name),
                         ('pmic_reg_read', pmic_read), ('pmic_reg_write', pmic_write), ('puts', puts),
                         ('video_sync_all', sync)):
            vm.intercept(name, fn)
        if slow:                                                # hundreds of thousands of waits: they keep their own record
            m.mem_map(LOG, LOG_SIZE)                            # total, entries + 1, entries
            vm.put(LOG + 4, 1)
            m.mem_write(s['udelay'], struct.pack('<9I', 0xe59f101c, 0xe5912000, 0xe0822000, 0xe5812000, 0xe5912004, 0xe2822001,
                                                 0xe5812004, 0xe7810102, 0xe12fff1e) + struct.pack('<I', LOG))
        else:
            vm.intercept('udelay', delay)
            m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, probe.tracer(self.trace), begin=0x30000000, end=0x7fffffff)
        m.hook_add(uc.UC_HOOK_MEM_WRITE, write, begin=0x80000000, end=0xffffffff)
        try:
            self.rc = vm.run(s['__wrap_winprobe_install_acpi'], (ACPI, TIMER, USB), count=200_000_000)
        except (ValueError, uc.UcError) as error:
            raise Failure(f'the wrapper did not return: {self.errors or error}') from None
        if slow:
            self.us, n = vm.get(LOG), vm.get(LOG + 4) - 1
            self.delays = list(struct.unpack(f'<{n}I', bytes(m.mem_read(LOG + 8, 4 * n))))
        self.after = bytes(m.mem_read(at, PAGE))
        self.outside = bytes(m.mem_read(ARENA, at - ARENA)) + bytes(m.mem_read(at + PAGE, ARENA + ARENA_SIZE - at - PAGE))
        size = symbols['mocha_wifi_card'][2]
        need(size == probe.ctypes.sizeof(card_model.Result), 'result structure')
        r = card_model.Result.from_buffer_copy(bytes(m.mem_read(s['mocha_wifi_card'], size)))
        self.values = [getattr(r, n) & 0xffffffff for n in probe.NAMES[1:]]
        self.r = dict(zip(probe.NAMES[1:], self.values))
        self.clk = struct.unpack('<6I', bytes(m.mem_read(s['mocha_wifi_clk'], 24)))
        self.bad, self.waited, self.host, self.published = (vm.get(s[n]) for n in OURS[1:5])

    def now(self):
        """Modelled microseconds: the waits, and one for each reading of the status register."""
        now = self.vm.get(LOG) + self.reads
        if now > LIMIT and not self.errors:
            self.errors.append('Windows is kept waiting too long')
            self.vm.uc.emu_stop()
        return now

    def common(self, name):
        """True of every run in which the publisher succeeded."""
        need(self.rc == 0 and self.real == [(ACPI, TIMER, USB)], f'{name}: publisher call {self.rc:#x} {self.real}')
        need(not self.errors and not self.stray, f'{name}: {self.errors} {self.stray[:4]}')
        need(set(self.outside) == {0xa5}, name + ': memory next to the page')
        windows = [(base, base + size) for base, size in probe.WINDOWS.values()]
        need(all(any(lo <= t[1] and t[1] + t[2] <= hi for lo, hi in windows) for t in self.trace),
             name + ': peripheral outside the five windows')
        need(self.delays[-HOLD:] == [1000000] * HOLD and 1000000 not in self.delays[:-HOLD] and self.sync == 2,
             name + ': the result is not held on the screen')
        want = screen(self.bad, self.clk, self.host, self.r, self.waited, self.published)
        need(self.text == want, f'{name}: text\n{self.text}\n{want}')


def screen(bad, clk, host, r, waited, published):
    """The text the wrapper must print for these results."""
    v = [bad, *clk, host, r['probe_status'], r['step'], r['last_command'], r['interrupt_status'], r['response'], r['ocr'],
         r['functions'], r['cccr'], r['manufacturer'], r['product'], r['fn1_manufacturer'], r['fn1_product'],
         r['fn2_manufacturer'], r['fn2_product'], waited // 1000, published]
    total = 0
    for x in v:
        total = ((total << 1 | total >> 31) & 0xffffffff) ^ x
    out = 'MWF 32 kHz clocks, WLAN power, card identity ...\n'
    out += 'MWF clk=%x pad=%02x>%02x kg=%02x>%02x kga=%02x>%02x host=%d card=%d step=%d cmd=%d\n' % tuple(v[:11])
    out += 'MWF int=%08x resp=%08x ocr=%08x fn=%d cccr=%02x\n' % tuple(v[11:16])
    out += 'MWF id0=%04x:%04x id1=%04x:%04x id2=%04x:%04x ms=%d sdc1=%d sum=%08x\n' % (*v[16:], total)
    out += ('WLAN: chip %04x:%04x answered' % (v[16], v[17]) if v[16] else
            'WLAN: no chip identity (code %d, step %d)' % (v[8], v[9]))
    return out + (', handed to Windows\n' if published else ', NOT handed to Windows (host %d)\n' % host)


def sdt(page, at, address):
    off = address - at
    need(0 <= off <= PAGE - 36 and not address & 3, f'table at {address:#x}')
    length = struct.unpack_from('<I', page, off + 4)[0]
    need(36 <= length <= PAGE - off, 'table length')
    table = page[off:off + length]
    need(not sum(table) & 255, 'table checksum')
    return table


def roots(page, at):
    rsdp = page[:36]
    need(rsdp[:8] == b'RSD PTR ' and rsdp[15] == 2 and not sum(rsdp[:20]) & 255 and not sum(rsdp) & 255 and
         struct.unpack_from('<I', rsdp, 20)[0] == 36, 'RSDP')
    r, x = struct.unpack_from('<I', rsdp, 16)[0], struct.unpack_from('<Q', rsdp, 24)[0]
    rsdt, xsdt = sdt(page, at, r), sdt(page, at, x)
    need(rsdt[:4] == b'RSDT' and xsdt[:4] == b'XSDT', 'root signatures')
    a = [e for e, in struct.iter_unpack('<I', rsdt[36:])]
    b = [e for e, in struct.iter_unpack('<Q', xsdt[36:])]
    need(a == b and a, 'RSDT and XSDT differ')
    return a, (r, len(rsdt)), (x, len(xsdt)), rsdt, xsdt


def extended(name, before, after, at, aml):
    """after must be before plus SDC1: nothing else may have changed."""
    old, _, _, old_rsdt, old_xsdt = roots(before, at)
    new, r, x, rsdt, xsdt = roots(after, at)
    need(new[:-1] == old and len(new) == len(old) + 1, name + ': entries')
    need([sdt(after, at, e) for e in old] == [sdt(before, at, e) for e in old], name + ': an old table changed')
    need(sdt(after, at, new[-1]) == aml, name + ': SDC1 bytes')
    changed = {i for i in range(PAGE) if before[i] != after[i]}
    allowed = {8, 16, 17, 18, 19, 24, 25, 26, 27, 28, 29, 30, 31, 32}
    need({i for i in changed if i < TAIL} <= allowed, f'{name}: changed below the tail {sorted(changed)[:20]}')
    spans = sorted([(new[-1] - at, len(aml)), (r[0] - at, r[1]), (x[0] - at, x[1])])
    need(all(a[0] >= TAIL and a[0] + a[1] <= b[0] for a, b in zip(spans, spans[1:])) and
         sum(spans[-1]) <= PAGE and not any(o & 15 for o, _ in spans), f'{name}: places {spans}')
    used = set().union(*(range(o, o + n) for o, n in spans))
    need(not any(after[i] for i in range(TAIL, PAGE) if i not in used), name + ': something else in the tail')
    need(rsdt[8:9] == old_rsdt[8:9] and rsdt[10:36] == old_rsdt[10:36] and xsdt[10:36] == old_xsdt[10:36],
         name + ': root headers')
    return dict(root=[sdt(after, at, e)[:4].decode() for e in new], last_byte_used=max(used), offsets=[o for o, _ in spans])


# ---- the parts; each raises Failure on the first thing that is not as it should be ----

def part_pages(folder, symbols, pages, aml):
    """Every different page the real publisher produced in the replays."""
    out = []
    for cpus, at, page in pages:
        name = 'page for CPUs ' + ''.join(map(str, cpus))
        d = Desk(folder, symbols, page, at)
        d.common(name)
        need((d.published, d.host, d.bad) == (1, 0, 0), f'{name}: {d.text}')
        got = extended(name, page, d.after, at, aml)
        got['with_logo'] = logo(name, d)
        got['removed'] = removed(name, d)
        out.append(dict(cpus=cpus, **got))
    return out


def logo(name, d):
    """The boot logo runs next on the board: it copies this root and adds its own entry."""
    vm, s, R, m = d.vm, d.vm.s, hc.R, d.vm.uc
    page, bitmap, pixels, place = [], 0x21010000, 0x21050000, R + 0x8000
    gop, mode, info = R + 0x4000, R + 0x4100, R + 0x4200
    m.mem_map(0x21000000, 0x100000)
    installed = []

    def pages(kind, memtype, count, out):
        need((kind, memtype, count) == (0, 9, 1), 'logo page')
        page.append(place)
        m.mem_write(place, b'\xa5' * PAGE)
        m.mem_write(out, struct.pack('<Q', place))
        return 0

    def locate(guid, handle, out, _):
        need(bytes(m.mem_read(guid, 16)) == hc.GOP_GUID, 'GOP')
        vm.put(out, gop)
        return 0

    def pool(kind, size, out, _):
        vm.put(out, bitmap)
        return 0

    def install(guid, table, *_):
        need(bytes(m.mem_read(guid, 16)) == GUID, 'table GUID')
        installed.append(table)
        return 0
    vm.put(s['systab'] + 60, s['efi_boot_services'])
    vm.put(gop + 12, mode)
    vm.put(mode + 8, info)
    vm.put(info + 4, 1536)
    vm.put(info + 8, 2048)
    vm.put(gop + 8, R + 0x200)
    m.mem_write(R + 0x200, struct.pack('<II', 0xe3a00000, 0xe12fff1e))
    for sym, fn in (('efi_allocate_pages', pages), ('efi_locate_protocol', locate), ('efi_allocate_pool', pool),
                    ('efi_get_configuration_table', lambda *_: d.at), ('efi_install_configuration_table', install),
                    ('malloc', lambda *_: pixels), ('free', lambda *_: 0), ('console_route', lambda *_: R + 0x4300),
                    ('iomux_doenv', lambda *_: 0), ('__efi_entry_check', lambda *_: 0), ('__efi_exit_check', lambda *_: 0),
                    ('printf', lambda *_: 0)):
        vm.intercept(sym, fn)
    vm.run(s['mocha_boot_logo_begin'], (R + 0x4500,), count=15_000_000)
    need(page == [place] and installed == [place], f'{name}: the logo did not publish its root')
    rsdp = bytes(m.mem_read(place, 36))
    need(not sum(rsdp[:20]) & 255 and not sum(rsdp) & 255, name + ': logo RSDP')
    old = roots(d.after, d.at)[0]
    names = []
    for off, fmt in ((16, '<I'), (24, '<Q')):
        root = struct.unpack_from(fmt, rsdp, off)[0]
        table = bytes(m.mem_read(root, vm.get(root + 4)))
        entries = [e for e, in struct.iter_unpack(fmt, table[36:])]
        need(not sum(table) & 255 and entries[:-1] == old, f'{name}: logo root {entries}')
        tables = [bytes(m.mem_read(e, vm.get(e + 4))) for e in entries]
        need(all(not sum(t) & 255 for t in tables), name + ': checksum in the logo root')
        names.append([t[:4].decode() for t in tables])
    need(names[0] == names[1] and names[0][-1] == 'BGRT' and bytes(m.mem_read(d.at, PAGE)) == d.after, f'{name}: {names}')
    return names[0]


def removed(name, d):
    """If Windows does not start, the page goes back to the allocator as before."""
    vm, freed, gone = d.vm, [], []
    vm.intercept('efi_free_pages', lambda lo, hi, n, *_: freed.append((lo | hi << 32, n)) or 0)
    vm.intercept('efi_install_configuration_table', lambda guid, table, *_: gone.append(table) or 0)
    need(vm.run(vm.s['winprobe_remove_acpi'], (ACPI,), count=100_000) == 0 and gone[-1:] == [0] and
         sorted(freed) == [(d.at, 1), (d.at + PAGE, 4)], f'{name}: removal {freed} {gone}')
    return ['4 parking pages', '1 table page']


def part_wlan(folder, symbols, pages, aml, only=None):
    """The probe and the last cold start, against ../../wifi-board's own objects on the same model."""
    cpus, at, page = pages[0]
    out, written = [], set()
    for label, scenario, edits, _row in probe.VARIANTS:
        if only and label not in only:
            continue
        ref = reference(scenario, edits)
        d = Desk(folder, symbols, page, at, scenario, edits)
        d.common(label)
        need(d.trace == ref['trace'], label + ': register accesses differ from ../../wifi-board')
        need(d.delays[:-HOLD] == ref['delays'] and d.waited == sum(ref['delays']), label + ': waits differ')
        need(d.values == ref['values'][1:], label + ': result differs')
        restore = d.r['restore_status']
        need(d.host == restore and d.published == (restore == 0), f'{label}: host {d.host}, published {d.published}')
        if d.published:
            extended(label, page, d.after, at, aml)
        else:
            need(d.after == page, label + ': tables touched')
        written |= {t[1] for t in d.trace if t[0] == 'W'}
        out.append(dict(variant=label, card=probe.STATUS[d.r['probe_status']], host=probe.STATUS[d.host],
                        published=bool(d.published), power=d.card.powers, waited_ms=d.waited // 1000,
                        accesses=len(d.trace)))
    if not only:
        need(sorted(written) == probe.WRITES, 'registers written')
    return out


def part_pmic(folder, symbols, pages, aml):
    cpus, at, page = pages[0]
    good = {PAD: 0xab & ~0x06 | 0x02, KG: 0x81, KGA: 0x01}
    cases = {
        'all three wrong': dict(),
        'all three as wanted': dict(regs=good),
        'only the pin wrong': dict(regs={**good, PAD: 0x04}),
        'both sleep bits set': dict(regs={**good, KG: 0x05, KGA: 0x05}),
        'no PMIC': dict(absent=True),
        'pin register cannot be read': dict(unreadable=(PAD,)),
        'CLK32KG does not take the write': dict(stuck=(KG,)),
        'CLK32KGAUDIO does not take the write': dict(stuck=(KGA,)),
    }
    out = {}
    for name, kw in cases.items():
        d = Desk(folder, symbols, page, at, **kw)
        d.common(name)
        want, bad, clk = [], 0, []
        for i, reg in enumerate(ORDER):
            mask, value = WANT[reg]
            if kw.get('absent'):
                clk += [0x100, 0x100]
                continue
            want.append(('r', reg))
            if reg in kw.get('unreadable', ()):
                bad |= 1 << i
                clk += [0x100, 0x100]
                continue
            old = d.first[reg]
            clk.append(old)
            if old & mask != value:
                want += [('w', reg, old & ~mask | value), ('r', reg)]
                if reg in kw.get('stuck', ()):
                    bad |= 1 << i
            clk.append(d.regs[reg])
        if kw.get('absent'):
            bad = 8
        need(d.pmic == want and d.bad == bad and list(d.clk) == clk, f'{name}: {d.pmic} bad {d.bad} {d.clk}')
        need(len(d.uclass) == 1, name + ': uclass')
        need(d.published == 1 and d.r['probe_status'] == 0, name + ': the PMIC must not hold up the rest')
        extended(name, page, d.after, at, aml)
        out[name] = dict(accesses=[' '.join([a[0], *('%02x' % x for x in a[1:])]) for a in want], not_as_wanted=bad)
    out['uclass'] = d.uclass.pop()
    return out


def fix(page, off, length, at_byte):
    page[off + at_byte] = 0
    page[off + at_byte] = -sum(page[off:off + length]) & 255


def part_tables(folder, symbols, pages, aml):
    """Anything unexpected in the page: nothing is published and not a byte is changed."""
    cpus, at, good = pages[0]
    entries, (r, rn), (x, xn), _, _ = roots(good, at)
    r, x = r - at, x - at
    cases = {}

    def case(name):
        page = bytearray(good)
        cases[name] = page
        return page
    for off in (TAIL, TAIL + 0x233, PAGE - 1):
        case(f'byte {off:#x} of the page is in use')[off] = 1
    case('RSDP signature')[0] ^= 1
    p = case('RSDP revision 0'); p[15] = 0; fix(p, 0, 20, 8); fix(p, 0, 36, 32)
    p = case('RSDP length'); struct.pack_into('<I', p, 20, 40); fix(p, 0, 36, 32)
    p = case('RSDP first checksum'); p[8] ^= 1; fix(p, 0, 36, 32)
    case('RSDP second checksum')[32] ^= 1
    p = case('RSDT address 0'); struct.pack_into('<I', p, 16, 0); fix(p, 0, 20, 8); fix(p, 0, 36, 32)
    p = case('XSDT above 4 GiB'); struct.pack_into('<I', p, 28, 1); fix(p, 0, 36, 32)
    p = case('XSDT in another page'); struct.pack_into('<Q', p, 24, at + PAGE + x); fix(p, 0, 36, 32)
    p = case('RSDT signature'); p[r] ^= 1; fix(p, r, rn, 9)
    case('RSDT checksum')[r + 9] ^= 1
    case('XSDT checksum')[x + 9] ^= 1
    p = case('RSDT and XSDT name different tables'); struct.pack_into('<Q', p, x + 36, entries[1]); fix(p, x, xn, 9)
    p = case('XSDT one entry short'); struct.pack_into('<I', p, x + 4, xn - 8); fix(p, x, xn - 8, 9)
    p = case('RSDT length not whole'); struct.pack_into('<I', p, r + 4, rn - 2); fix(p, r, rn - 2, 9)
    p = case('no entries')
    struct.pack_into('<I', p, r + 4, 36); fix(p, r, 36, 9)
    struct.pack_into('<I', p, x + 4, 36); fix(p, x, 36, 9)
    for name, value in (('an entry outside the page', at + PAGE), ('an entry in our half', at + TAIL), ('entry not aligned', entries[0] + 2)):
        p = case(name)
        struct.pack_into('<I', p, r + 36, value); fix(p, r, rn, 9)
        struct.pack_into('<Q', p, x + 36, value); fix(p, x, xn, 9)
    case('a listed table is damaged')[entries[1] - at + 40] ^= 1
    p = case('a listed table is too long'); struct.pack_into('<I', p, entries[1] - at + 4, PAGE)
    for name, page in cases.items():
        d = Desk(folder, symbols, page, at)
        d.common(name)
        need(d.after == bytes(page) and d.published == 0 and d.host == 0, f'{name}: published {d.published}')
    d = Desk(folder, symbols, good, at, real_rc=9)
    need(d.rc == 9 and len(d.real) == 1 and not (d.pmic or d.trace or d.delays or d.text or d.sync or d.stray) and
         set(d.after) == {0xa5}, 'publisher failed: something was done')
    return sorted(cases) + ['the publisher itself fails: its status is returned and nothing else is done']


def part_slow(folder, symbols, pages, aml, fails=False):
    """A card that needs 0.15 s for every command: the budget ends the probe, the last cold start is a real one."""
    cpus, at, page = pages[0]
    name = 'slow card' + (', last cold start fails' if fails else '')
    d = Desk(folder, symbols, page, at, slow=150000, edits='host_reset_stuck_on_third' if fails else ())
    d.common(name)
    n = d.waited
    once = d.delays[:-HOLD]
    total, spent = 0, 0
    while spent < BUDGET:                                       # the probe's own waits
        spent += once[total]
        total += 1
    last = once[total:]
    need(BUDGET <= n == spent < BUDGET + 100001 and d.r['probe_status'] == 9 and d.r['restore_status'] == 0,
         f'{name}: waited {n}, {d.r}')
    powers = [0, 1, 0, 1, 0] if fails else [0, 1, 0, 1, 0, 1]   # a host that does not reset: the chip is not powered again
    need(d.card.powers == powers and last.count(100000) == (1 if fails else 2) and sum(last) < 300000,
         f'{name}: last cold start {d.card.powers} {sum(last)}')
    need(d.host == (5 if fails else 0) and d.published == (not fails), f'{name}: host {d.host}')
    if fails:
        need(d.after == page, name + ': tables touched')
    else:
        extended(name, page, d.after, at, aml)
    return dict(case=name, probe_waited_ms=n // 1000, last_cold_start_ms=sum(last) // 1000, hold_ms=HOLD * 1000,
                status_reads=d.reads, published=bool(d.published))


_variant = probe.variant


def variant(card, edits):
    if edits != 'host_reset_stuck_on_third':
        return _variant(card, edits)
    count = [0]

    def stuck(u, access, address, size, value, _):
        count[0] += 1
        if count[0] == 3:
            card.mmio[probe.SD + 0x2f] = 1
    card.uc.hook_add(uc.UC_HOOK_MEM_WRITE, stuck, begin=probe.SD + 0x2f, end=probe.SD + 0x2f)


probe.variant = variant


def acpica(tools, tables):
    """ACPICA loads the published DSDT and both SSDTs together: the new node's objects, and nobody else's resources."""
    nodes = ('SDC1', 'SDC3', 'AUD0', 'G20A')
    asked = [f'evaluate \\_SB.SDC1.{x}' for x in ('_HID', '_UID', '_STA', 'WFN1._ADR', 'WFN2._ADR')]
    with tempfile.TemporaryDirectory(prefix='mocha-wifi-acpi-', dir='/var/tmp') as tmp:
        files = []
        for i, table in enumerate(tables):
            files.append(Path(tmp) / f't{i}.aml')
            files[-1].write_bytes(table)
        text = subprocess.run([str(tools / 'acpiexec'), '-b', ';'.join([*asked, *(f'resources \\_SB.{n}' for n in nodes)]),
                               *map(str, files)], check=True, capture_output=True, text=True, cwd=tmp).stdout
    need(f'ACPI: {len(tables)} ACPI AML tables successfully acquired and loaded' in text and 'AE_ALREADY_EXISTS' not in text,
         'ACPICA did not load the tables together')
    values = re.findall(r'^  \[(?:String|Integer)\](?: Length \w+)? = "?(\w+)"?$', text, re.M)
    need(values[:1] == ['MOCH0001'] and [int(v, 16) for v in values[1:]] == [1, 15, 1, 2], f'values of the node: {values}')
    found = {}
    for part in text.split('\nDevice: \\_SB.')[1:]:
        name = part[:4]
        part = part.split('Resource Conversion Comparison')[0]
        found[name] = dict(memory=[[int(a, 16), int(n, 16)] for a, n in re.findall(r'Address : (\w{8})\n\s+Address Length : (\w{8})', part)],
                           interrupts=[int(x, 16) for x in re.findall(r'Dword\w+ : (\w{8})', part)])
    need(sorted(found) == sorted(nodes) and found['SDC1'] == dict(memory=[[0x700b0000, 0x200]], interrupts=[46]), f'resources: {found}')
    need(all(f['memory'] for f in found.values()) and all(found[n]['interrupts'] for n in ('SDC3', 'AUD0')), f'resources: {found}')
    spans = sorted((a, a + n, name) for name, f in found.items() for a, n in f['memory'])
    need(all(x[1] <= y[0] for x, y in zip(spans, spans[1:])), f'two devices claim the same registers: {spans}')
    lines = [i for f in found.values() for i in f['interrupts']]
    need(len(set(lines)) == len(lines), f'two devices claim the same interrupt: {found}')
    return dict(tables_loaded=len(tables), node=dict(zip(('_HID', '_UID', '_STA', 'WFN1._ADR', 'WFN2._ADR'), values)),
                resources={n: dict(memory=[[hex(a), hex(k)] for a, k in found[n]['memory']], interrupts=found[n]['interrupts'])
                           for n in nodes}, no_two_devices_share_registers_or_an_interrupt=True)


PARTS = dict(pages=part_pages, wlan=part_wlan, pmic=part_pmic, tables=part_tables, slow=part_slow)

# What a wrong wifi.c would look like; (what is broken, [(old, new)], part that must notice it)
MUTATIONS = [
    ('pin set to another function', [('{ 0xfb, 0x06, 0x02 }', '{ 0xfb, 0x06, 0x04 }')], 'pmic'),
    ('sleep bit left alone', [('{ 0xd4, 0x05, 0x01 }', '{ 0xd4, 0x01, 0x01 }')], 'pmic'),
    ('second clock forgotten', [('{ 0xd5, 0x05, 0x01 }', '{ 0xd4, 0x05, 0x01 }')], 'pmic'),
    ('other bits of a PMIC register cleared', [('(v & ~mw_clk32k[i].mask) | mw_clk32k[i].value', 'mw_clk32k[i].value')], 'pmic'),
    ('node published although the host failed', [('if (mocha_wifi_host == WIFI_OK)', 'if (mocha_wifi_host != 99)')], 'wlan'),
    ('no limit on the waits', [('if (mocha_wifi_waited >= PROBE_BUDGET_US)\n\t\treturn;', 'if (0)\n\t\treturn;')], 'slow'),
    ('no real cold start after the limit', [('if (mocha_wifi_waited >= PROBE_BUDGET_US)\t/*', 'if (0)\t/*')], 'slow'),
    ('used half of the page not checked', [('if (((u8 *)page)[i])', 'if (0)')], 'tables'),
    ('checksums of listed tables not checked', [('(sig && memcmp(t->signature, sig, 4)) || table_compute_checksum(t, t->length)',
                                                 '(sig && memcmp(t->signature, sig, 4))')], 'tables'),
    ('second RSDP checksum left as it was', [('\trsdp->ext_checksum = 0;\n\trsdp->ext_checksum = table_compute_checksum(rsdp, sizeof(*rsdp));\n', '')], 'pages'),
    ('XSDT not extended', [('((struct acpi_table_header *)x)->length += sizeof(wide);', '')], 'pages'),
    ('new RSDT on top of the SSDT', [('r = ssdt + ALIGN(sizeof(sdc1_ssdt), 16);', 'r = ssdt + ALIGN(sizeof(sdc1_ssdt), 16) - 16;')], 'pages'),
    ('publisher status not returned', [('\treturn status;\n}\n', '\treturn EFI_SUCCESS;\n}\n')], 'tables'),
    ('result not held on the screen', [('#define HOLD_SECONDS\t5', '#define HOLD_SECONDS\t0')], 'pages'),
]


def mutated(text, edits):
    for old, new in edits:
        need(text.count(old) == 1, f'mutation anchor {old!r}: {text.count(old)}')
        text = text.replace(old, new)
    return text
