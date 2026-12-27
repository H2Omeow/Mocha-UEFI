#!/usr/bin/python3 -B
"""Link the desktop firmware of ../cpu-freq-1020-2 plus wifi.c, and check it on the host.

Added to the link: wifi.o (new) and, from unchanged sources, ../../wifi-board/mocha_wifi.c (host and module cold
start) and ../../wifi-board/probe.c (SDIO identity). wifi.c runs right after the CPU publisher, through
ld --wrap=winprobe_install_acpi; the publisher itself and everything else is what the board already runs.

Checks added here, on the linked image:
  * ../cpu-freq-1020-2's own build and checks run on this link (faster.py runs their independent parts side by
    side); its results are its receipt's
  * the same link without the three objects is byte for byte the firmware in use now
  * with them every word of that image is still there, equal or an address or branch that moved with its target;
    one call in start_windows now goes to the wrapper, and only the wrapper calls the publisher
  * the pages the real publisher fills in its replays are extended by the linked code (emulate.py): old tables
    unchanged, one entry more, then the boot logo's own copy of the root, and the removal
  * the probe and the last cold start do register for register what ../../wifi-board's objects do on the same
    model, in all variants of ../wifi-sdio-probe; the PMIC step in eight states; damaged pages; a slow card
  * ACPICA loads the published DSDT and both SSDTs together; no two devices claim the same registers or interrupt
  * wrong versions of wifi.c are compiled, linked and must be noticed

  build.py            print the receipt
  build.py --write    write receipt.json and the output directory (both must not exist)
  build.py --verify   rebuild and compare with both

Host only. No boot image is packed here; nothing runs on a device; no card is read or written.
"""
import argparse
import bisect
import collections
import contextlib
from functools import partial
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
FQDIR = TRIAD / 'cpu-freq-1020-2'
WIFI = ROOT / 'wifi-board'
WIFI_OUT = ROOT / 'build/windows-avwifi-15035/wifi-board'
FQOUT = ROOT / 'build/windows-triad-r7/ap-desk4-freq1020-2'
OUT = ROOT / 'build/windows-triad-r7/ap-desk4-wifi-1'
RECEIPT = HERE / 'receipt.json'
PINNED = {
    FQDIR / 'build.py': '912591a99ba95aa46f47ed4292c54856f79a957200f0affcfcc7491dd3125eef',
    FQDIR / 'cpufreq.c': '14331a584c63f884b3a258ee8e20dd5eb530190cd56310ef9f39f3e2a163ac42',
    FQDIR / 'receipt.json': '8a664eea19834428b027955c2141945d1ac100efa0dfd2dd155f28a0bbf05ce3',
    WIFI / 'mocha_wifi.c': 'dc3ba81ac268c3bc68f64c9342a5b2d3c2083716e60394356e8b11891cbddc39',
    WIFI / 'probe.c': 'fe7014ee8d4968a6c4ba84e1963772e4402e7f3a228c4a9a21224ecdcffc43a6',
    WIFI / 'mocha_wifi.h': '3d0864ab7401b4a5b836d8aeeafb8205792372dba5c5cfe80e317decacbd54f2',
    WIFI / 'io.h': '818fde40d3d7db9afa39f8b105f8b1d7129d56f684b2f646a4ae0b3b4756413d',
    WIFI / 'SDC1.asl': '81cb388f6cbecfc1146a824b77ea2c4f9efdd928a21fcaf3dd0145394fcc5b1e',
    WIFI_OUT / 'SDC1.aml': 'd201b2e7ecef774906af58cf04221d919d1d11f54014a80fc1c8fe83794cb49b',
    TRIAD / 'wifi-sdio-probe/replay.py': 'b7f7bb4bf139198677fe185daa6ee8505342407aacb3eaadb8edd631f1d79962',
}
TOOLS = ROOT / '.deps/acpica/usr/bin'
REAL, WRAP = 'winprobe_install_acpi', '__wrap_winprobe_install_acpi'
OURS = {WRAP, 'mocha_wifi_clk', 'mocha_wifi_clk_bad', 'mocha_wifi_waited', 'mocha_wifi_host', 'mocha_wifi_published',
        'mocha_wifi_card', 'mocha_wifi_prepare', 'mocha_wifi_probe'}
# statics: which of them survive inlining is the compiler's business
LOCAL = {'mw_clocks', 'mw_delay', 'mw_table', 'mw_checksum', 'mw_publish', 'mw_report', 'mw_run', 'mw_clk32k', 'sdc1_ssdt',
          'bits32', 'set_pad', 'leave_pad_dpd', 'prepare_pins', 'wait_bits', 'wifi_read', 'wifi_write', 'reg32', 'set32',
          'wait_event', 'command', 'direct', 'cis', 'identify', 'inspect_card'}
LOCAL |= {f'{n}.{s}.{i}' for n in LOCAL for s in ('constprop', 'isra', 'part') for i in range(3)}
MAY_CALL = {REAL, 'uclass_get_device_by_name', 'pmic_reg_read', 'pmic_reg_write', 'printf', 'puts', 'video_sync_all',
            'udelay', 'memcpy', 'memcmp', 'table_compute_checksum'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def sha(path):
    return digest(Path(path).read_bytes())


for _p, _d in PINNED.items():
    if sha(_p) != _d:
        raise SystemExit(f'FAIL: pinned file changed: {_p}')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fq = load('mocha_freq2_build_for_wifi', FQDIR / 'build.py')
d4, fw, ab, require = fq.d4, fq.fw, fq.ab, fq.require
qr = d4.qr
em = load('mocha_wifi_desk4_emulate', HERE / 'emulate.py')
faster = load('mocha_wifi_desk4_faster', HERE / 'faster.py')


def ssdt(work):
    """SDC1.asl compiled again; must be the table that ../../wifi-board built and tested."""
    subprocess.run([str(TOOLS / 'iasl'), '-we', '-p', str(work / 'SDC1'), str(WIFI / 'SDC1.asl')], check=True, capture_output=True)
    aml = (work / 'SDC1.aml').read_bytes()
    require(aml == (WIFI_OUT / 'SDC1.aml').read_bytes() and aml[:4] == b'SSDT' and not sum(aml) & 255 and
            int.from_bytes(aml[4:8], 'little') == len(aml), 'SDC1.aml')
    return aml


def compile_wifi(work, aml, source, target):
    rows = ''.join('\t' + ' '.join('0x%02x,' % b for b in aml[i:i + 12]) + '\n' for i in range(0, len(aml), 12))
    (work / 'sdc1.h').write_text('static const unsigned char sdc1_ssdt[] = {\n' + rows + '};\n')
    fw.compile_object('common/.main.o.cmd', source, target, ('-I' + str(WIFI), '-I' + str(work), '-Werror'))


def compile_objects(work, aml):
    objs = {n: work / f'wlan-{n}.o' for n in ('desk', 'power', 'probe')}
    compile_wifi(work, aml, HERE / 'wifi.c', objs['desk'])
    fw.compile_object('common/.main.o.cmd', WIFI / 'mocha_wifi.c', objs['power'], ('-I' + str(WIFI), '-Werror'))
    fw.compile_object('common/.main.o.cmd', WIFI / 'probe.c', objs['probe'], ('-I' + str(WIFI), '-Werror'))

    def undefined(o):
        return set(fw.run([d4.pfx + 'nm', '-u', o]).split()[1::2])
    require(undefined(objs['power']) == set() and undefined(objs['probe']) == {'mocha_wifi_prepare'},
            'the WLAN objects reach outside themselves')
    return objs


def with_ours(inputs, extra_wrap, objs):
    """The three objects after everything else, before the two library inputs that must stay last."""
    return [*inputs[:-2], *map(str, objs.values()), *inputs[-2:]], (*extra_wrap, REAL)


# ---- work done in other processes while ../cpu-freq-1020-2's checks run in this one ----

def run_part(folder, part, pages, aml, **kw):
    return em.PARTS[part](folder, em.hc.board.syms(Path(folder) / 'firmware.elf'), pages, aml, **kw)


def run_mutation(folder, index, pages, aml, inputs, wraps, objs, link):
    what, edits, part = em.MUTATIONS[index]
    folder = Path(folder) / f'mutation-{index}'
    folder.mkdir()
    (folder / 'wifi.c').write_text(em.mutated((HERE / 'wifi.c').read_text(), edits))
    compile_wifi(folder, aml, folder / 'wifi.c', folder / 'wifi.o')
    changed = [str(folder / 'wifi.o') if x == str(objs['desk']) else x for x in inputs]
    require(changed != inputs, 'mutated object not in the link')
    link(folder, changed, 'firmware', wraps)
    try:
        run_part(folder, part, pages, aml)
    except em.Failure as failure:
        noticed = str(failure).splitlines()[0][:100]
    else:
        raise SystemExit(f'not noticed: {what}')
    shutil.rmtree(folder)
    return dict(what=what, part=part, noticed=noticed)


def side_tasks(side, control, seen, pages, aml, objs, link):
    """(name, function) for everything that needs only the finished link; the slowest first."""
    parts = [('slow', {}), ('slow', dict(fails=True)), ('wlan', {}), ('pages', {}), ('tables', {}), ('pmic', {})]
    tasks = [(part + (' fails' if kw else ''), partial(run_part, side, part, pages, aml, **kw)) for part, kw in parts]
    order = sorted(range(len(em.MUTATIONS)), key=lambda i: em.MUTATIONS[i][2] != 'slow')
    changed = [(f'mutation {i}', partial(run_mutation, side, i, pages, aml, seen['inputs'], seen['wraps'], objs, link)) for i in order]
    tasks[2:2] = changed[:2]
    baseline = partial(link, control, seen['base_inputs'], 'desk4', seen['base_wraps'])
    return [*tasks, ('control', lambda: bool(baseline())), *changed[2:]]


class Image:
    """A linked firmware as its own bytes, sections, symbols and relocation tables describe it."""

    def __init__(self, raw, elf, nm):
        rows = [(int(f[0], 16), f[2]) for f in (x.split() for x in nm.splitlines()) if len(f) == 3 and f[1] not in 'aA' and f[2][0] != '$']
        self.raw, self.base = raw, dict((n, a) for a, n in rows)['_start']
        table, entry, count, strings = struct.unpack_from('<I', elf, 32)[0], *struct.unpack_from('<3H', elf, 46)
        heads = [struct.unpack_from('<6I', elf, table + i * entry) for i in range(count)]
        self.sections = []
        for name, kind, flags, at, _, size in heads:
            name = elf[heads[strings][4] + name:].split(b'\0', 1)[0].decode()
            if flags & 2 and size and name != '.bss':           # .bss lies over the relocation tables and has no bytes
                self.sections.append((name, kind, at, at + size))
                rows.append((at, name))
        nth, self.names = collections.Counter(), {}
        for a, n in sorted(rows):                               # statics may share a name: numbered in address order
            nth[n] += 1
            self.names.setdefault(a, []).append((n, nth[n]))
        self.starts = sorted(self.names)
        self.addresses = set()
        for name, kind, lo, hi in self.sections:
            for p in range(lo, hi, 8) if kind == 9 else ():     # REL
                where, what = struct.unpack('<2I', self.part(p, 8))
                require(what == 23, 'relocation type')          # R_ARM_RELATIVE: the word there is an address
                self.addresses.add(where)

    def part(self, at, size):
        return self.raw[at - self.base:at - self.base + size]

    def word(self, at):
        return int.from_bytes(self.part(at, 4), 'little')

    def place(self, value):
        at = self.starts[bisect.bisect_right(self.starts, value) - 1]
        return *self.names[at][0], value - at

    def target(self, at):
        """Where a B or BL goes; None for anything else."""
        word = self.word(at)
        return self.place(at + 8 + ((word & 0xffffff ^ 0x800000) - 0x800000) * 4) if word >> 25 & 7 == 5 and word >> 28 < 15 else None


def compare(old, new):
    """The old image in the new one, word by word: equal, or the same place after moving. And whatever is neither."""
    where = {n: a for a, names in new.names.items() for n in names}
    count, other = collections.Counter(), []
    require([s[:2] for s in old.sections] == [s[:2] for s in new.sections], 'sections')
    for section, kind, lo, hi in old.sections:
        if kind == 9:
            continue
        inside = [a for a in old.starts if lo <= a < hi]
        for a, stop in zip(inside, [*inside[1:], hi]):
            name = old.names[a][0]
            require(name in where, f'{name} is gone')
            b = where[name]
            count['symbols'] += 1
            for x, y in zip(range(a, stop, 4), range(b, b + stop - a, 4)):
                size = min(4, stop - x)
                if (x in old.addresses) != (y in new.addresses):
                    other.append((name[0], x - a, 'relocation'))
                elif x in old.addresses:
                    if old.place(old.word(x)) == new.place(new.word(y)):
                        count['addresses that moved'] += 1
                    else:
                        other.append((name[0], x - a, old.place(old.word(x))[0], new.place(new.word(y))[0]))
                elif old.part(x, size) == new.part(y, size):
                    count['words equal'] += 1
                elif size == 4 and old.word(x) >> 24 == new.word(y) >> 24 and old.target(x):
                    if old.target(x) == new.target(y):
                        count['branches that moved'] += 1
                    else:
                        other.append((name[0], x - a, old.target(x)[0], new.target(y)[0]))
                else:
                    other.append((name[0], x - a, 'word'))
    return dict(count), other


def build(work):
    aml = ssdt(work)
    objs = compile_objects(work, aml)
    side, control = work / 'wifi-side', work / 'wifi-control'
    side.mkdir()
    control.mkdir()
    link, callees, disassemble, case = fw.link, d4.callees, ab.objdump_functions, qr.iram_case
    published, allowed = ab.replay.Session.published, fq.LOCAL
    seen, pages, jobs = {}, [], []
    publications = json.loads((TRIAD / 'cpu-ap-win4/receipt.json').read_text())['acpi']['publications']

    def capture(self):
        cpus = published(self)
        pages.append((tuple(cpus), self.table, bytes(self.m.mem_read(self.table, em.PAGE))))
        return cpus

    def ours(w, inputs, name, extra_wrap):
        if name != 'desk4':
            return link(w, inputs, name, extra_wrap)
        seen.update(base_inputs=list(inputs), base_wraps=tuple(extra_wrap))
        seen['inputs'], seen['wraps'] = with_ours(inputs, extra_wrap, objs)
        symbols = link(w, seen['inputs'], name, seen['wraps'])
        for suffix in ('.elf', '.bin'):
            shutil.copyfile(w / (name + suffix), side / ('firmware' + suffix))
        # what the same publisher left in its page on the baseline's link a moment ago; compared with this link's below
        seen['before'] = len(pages)
        seen['pages'] = sorted(set(pages[-publications:]), key=lambda p: (-len(p[0]), p))
        tasks = side_tasks(side, control, seen, seen['pages'], aml, objs, link)
        seen['names'] = [n for n, _ in tasks]
        jobs.append(faster.Side(work, 'wifi', [f for _, f in tasks], 5))
        return symbols

    def through(funcs, name):
        """../cpu-ap-desk4 compares start_windows' calls with R6's: show it the publisher behind the wrapper."""
        out = callees(funcs, name)
        return [REAL if c == WRAP else c for c in out] if name == 'start_windows' else out
    fw.link, d4.callees, ab.replay.Session.published = ours, through, capture
    ab.objdump_functions, qr.iram_case = faster.remembered(disassemble), faster.side_by_side(qr, work, 5)
    fq.LOCAL = allowed | OURS | LOCAL
    try:
        with contextlib.redirect_stdout(sys.stderr):
            base, files = fq.build(work)
        done = dict(zip(seen['names'], jobs[0].results()))
        seen['replayed'] = pages[seen['before']:]
        return judge(work, side, control, seen, aml, objs, base, dict(files), done, publications)
    finally:
        fw.link, d4.callees, ab.replay.Session.published, fq.LOCAL = link, callees, published, allowed
        ab.objdump_functions, qr.iram_case = disassemble, case
        for job in jobs:
            job.stop()


def judge(work, side, control, seen, aml, objs, base, files, done, publications):
    # ---- the baseline: same results, same code ----
    prev = json.loads((FQDIR / 'receipt.json').read_text())
    base = json.loads(json.dumps(base))
    moved = sorted(k for k in prev if k not in ('link', 'outputs', 'desk4') and base[k] != prev[k])
    require(not moved and set(base) == set(prev) and
            all(base['link'][k] == prev['link'][k] for k in ('cpufreq_object_sha256', 'added_to_baseline', 'wrapped')),
            f'../cpu-freq-1020-2 results differ on this link: {moved}')
    control_bin = (control / 'desk4.bin').read_bytes()
    require(digest(control_bin) == prev['link']['raw_sha256'] and control_bin == (FQOUT / 'firmware.bin').read_bytes(),
            'the link without our objects is not the firmware in use now')
    extra = [str(o) for o in objs.values()]
    require([x for x in seen['inputs'] if x in extra] == extra and [x for x in seen['inputs'] if x not in extra] == seen['base_inputs'] and
            seen['wraps'] == (*seen['base_wraps'], REAL), 'link inputs')
    raw, nm = files['firmware.bin'], files['firmware.nm'].decode()
    require(raw == (side / 'firmware.bin').read_bytes(), 'the emulated link is not the result')
    require(len(seen['replayed']) == publications and set(seen['replayed']) == set(seen['pages']),
            'the publisher filled other pages on this link')
    old_nm = (FQOUT / 'firmware.nm').read_text()

    def rows(text):
        return [f for f in (x.split() for x in text.splitlines()) if len(f) == 3]
    old, new = (collections.Counter(f[2] for f in rows(x)) for x in (old_nm, nm))
    gained, lost = new - old, old - new
    require(not lost and OURS <= set(gained) <= OURS | LOCAL, f'symbols: lost {sorted(lost)}, gained {sorted(gained)}')
    at = {f[2]: int(f[0], 16) for f in rows(nm)}
    require(not any(at['__efi_runtime_start'] <= at[k] < at['__efi_runtime_stop'] for k in gained), 'wifi.c reached the run-time image')
    was, now = Image(control_bin, (control / 'desk4.elf').read_bytes(), old_nm), Image(raw, (work / 'firmware.elf').read_bytes(), nm)
    count, other = compare(was, now)
    lengths = [(n, 0, 'word') for n in ('_image_copy_end_ofs', '_rel_dyn_start_ofs', '_rel_dyn_end_ofs')]
    calls = [x for x in other if x not in lengths]
    require(len(other) == 4 and len(calls) == 1 and calls[0][0] == 'start_windows' and calls[0][2:] == (REAL, WRAP),
            f'something that is not ours changed: {other[:9]}')
    extra_addresses = {now.place(a)[0] for a in now.addresses} - {was.place(a)[0] for a in was.addresses}
    require(extra_addresses <= set(gained), f'new addresses outside our objects: {sorted(extra_addresses)}')

    # ---- our own code ----
    funcs = ab.objdump_functions(work / 'firmware.elf')
    mine = sorted(f for f in gained if f in funcs)
    outside = sorted(set().union(*(set(d4.callees(funcs, f)) for f in mine)) - set(mine))
    callers = {f: ab.callers_of(funcs, f) for f in (REAL, WRAP, 'mocha_wifi_probe', 'mocha_wifi_prepare')}
    require(set(outside) == MAY_CALL and callers[REAL] == [WRAP] and callers[WRAP] == ['start_windows'] and
            all(v and set(v) <= set(mine) for k, v in callers.items() if k.startswith('mocha')), f'calls: {outside} {callers}')
    ops = {i[2] for f in mine for i in funcs[f]}
    require(not any(re.fullmatch(r'svc|smc|hvc|mcrr?2?|mrrc2?|mrc2?|cps.*|msr|mrs|wfi|wfe|sev|swi', o) for o in ops),
            f'instructions: {sorted(ops)}')
    before = [i[3] for i in funcs['mocha_cpufreq']]
    asked = next(i for i, x in enumerate(before) if '<uclass_get_device_by_name>' in x)
    kind = next(int(x[5:]) for x in reversed(before[:asked]) if re.fullmatch(r'r0, #\d+', x))
    require(done['pmic'].pop('uclass') == kind, 'not the device class through which cpufreq.c finds the PMIC')

    # ---- the tables of the four-CPU start, as ACPICA sees them ----
    cpus, page_at, page = seen['pages'][0]
    d = em.Desk(side, em.hc.board.syms(side / 'firmware.elf'), page, page_at)
    listed = [em.sdt(d.after, page_at, e) for e in em.roots(d.after, page_at)[0]]
    dsdt = em.sdt(d.after, page_at, int.from_bytes(listed[0][40:44], 'little'))
    require(cpus == (0, 1, 2, 3) and [t[:4] for t in listed] == [b'FACP', b'APIC', b'CSRT', b'SSDT', b'SSDT'], 'four-CPU root')
    acpi = em.acpica(TOOLS, [dsdt, listed[3], listed[4]])
    result = dict(
        schema='mocha-ap-desk4-wifi-link/1',
        status='Host link and emulation only. No boot image was packed by this script; nothing ran on a device; '
               'no card was read or written.',
        sources={str(p.relative_to(ROOT)): sha(p) for p in (HERE / n for n in ('build.py', 'emulate.py', 'faster.py', 'wifi.c'))},
        pinned={str(p.relative_to(ROOT)): x for p, x in PINNED.items()},
        baseline=dict(receipt=str((FQDIR / 'receipt.json').relative_to(ROOT)), raw_sha256=prev['link']['raw_sha256'],
                      note='the link inside image e0d66e76..., the desktop firmware in use since 2026-12-22',
                      reproduced_byte_for_byte_without_our_objects=True, freq_results_equal_on_this_link=True),
        link=dict(added_to_baseline={n: sha(o) for n, o in zip(('wifi.c', 'mocha_wifi.c', 'probe.c'), objs.values())}, wrapped=[REAL],
                  raw_sha256=digest(raw), raw_bytes=len(raw),
                  baseline_raw_bytes=prev['link']['raw_bytes'], map_sha256=digest(nm.encode()), symbols_gained=sorted(gained),
                  symbols_lost=[], whole_image_compared=count,
                  differences={'start_windows': f'one call: {REAL} -> {WRAP}', '_image_copy_end_ofs, _rel_dyn_start_ofs, '
                               '_rel_dyn_end_ofs': 'lengths of the image, as they must'}),
        code=dict(calls=outside, callers=callers, in_runtime_image=False, privileged_or_waiting_instructions=[]),
        clock=dict(chip='TPS65913, I2C 0x58', registers={hex(r): dict(mask=hex(em.WANT[r][0]), value=hex(em.WANT[r][1])) for r in em.ORDER},
                   reference='stock device tree of this tablet (gpio5 "clk32kgaudio", both 32 kHz outputs on at boot) and the '
                             'stock kernel sources; see README.md', emulation=done['pmic']),
        wlan=dict(variants=done['wlan'], note='register for register and wait for wait what ../../wifi-board does alone on the same '
                  'model; the identities in the model are invented'),
        tables=dict(ssdt_sha256=digest(aml), ssdt_bytes=len(aml), published_pages=done['pages'], refused=done['tables'], acpica=acpi),
        time=dict(limit_for_the_probe_ms=em.BUDGET // 1000, held_on_screen_ms=em.HOLD * 1000, slow_card=[done['slow'], done['slow fails']]),
        screen_in_the_model=d.text.splitlines(),
        mutations=[done[f'mutation {i}'] for i in range(len(em.MUTATIONS))],
        desk4=base['desk4'],
        limits=['The PMIC, the WLAN registers and the card are models in emulation. What the board does is unknown until it runs.',
                'The three PMIC settings are what the stock kernel and device tree ask for; that this chip needs the 32 kHz clock '
                'at this point is inferred.',
                'The chip has never answered on this board as far as anything here records; its identity is unknown until the screen '
                'or Windows shows it.',
                'SDC1 is published when the last cold start of the host succeeded, also if the chip did not answer: Windows then '
                'shows a device that does not start.',
                'Whether Windows 15035 takes the added table is checked in QEMU by tables_test.py, with other tables around it.',
                'The WLAN drivers on the card today cannot be loaded (../wifi-load-fix); this firmware alone does not give Wi-Fi.',
                'The start takes about 5.5 s longer: half a second for the probe, 5 s to leave the result on the screen.',
                'What ../cpu-freq-1020-2/receipt.json lists as limits still holds, but for the line that this firmware has no SDC1 '
                'node and no WLAN power sequence.'])
    result['outputs'] = {k: digest(v) for k, v in sorted(files.items())}
    return result, files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix='mocha-ap-wifi-', dir='/var/tmp') as tmp, contextlib.redirect_stdout(sys.stderr):
        result, files = build(Path(tmp))
    text = json.dumps(result, indent=2, ensure_ascii=False) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        require(OUT.is_dir() and {p.name: p.read_bytes() for p in OUT.iterdir()} == files, 'output directory differs')
        print('OK: freq-1020-2 checks hold on this link, everything but start_windows unchanged; %d pages, %d card variants, %d PMIC '
              'states, %d damaged pages; %d wrong versions noticed; raw %s' %
              (len(result['tables']['published_pages']), len(result['wlan']['variants']), len(result['clock']['emulation']),
               len(result['tables']['refused']), len(result['mutations']), result['link']['raw_sha256'][:16]))
    elif args.write:
        require(not RECEIPT.exists() and not os.path.lexists(OUT), 'receipt.json or the output directory exists')
        OUT.mkdir()
        for name, data in files.items():
            (OUT / name).open('xb').write(data)
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT, 'and', OUT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
