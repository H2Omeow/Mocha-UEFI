#!/usr/bin/python3 -B
"""Link the firmware of ../boot-merge-5 together with the WLAN step of ../wifi-desk4, and check the result.

Sixth version of ../boot-merge, asked for by the owner on 2026-12-27: the firmware that goes to the boot partition also hands the WLAN module
to Windows. Until now that was a firmware of its own, started from RAM (image d12bf10d..., on the board since 2026-12-25).

What changes in the link of the fifth version:
  wifi.o, mocha_wifi.o, probe.o   the three objects of ../wifi-desk4, byte for byte those that ran on the board, behind everything else
  ld --wrap                       winprobe_install_acpi, as there: the WLAN step runs right after the CPU publisher, only on the way to Windows
  menu.o                          the same source with another number to show
Nothing else: no source of either side is changed.

Both build scripts are loaded unchanged and share one set of the older scripts. Checked on the linked image:
  * all checks of the versions before, and the results of the fifth version: equal to its receipt but for where Android's kernel is
  * the same link without the three objects and with the pictures of the fifth version is byte for byte the firmware of the fifth version
  * with them every word of that image is still there, equal or an address or branch that moved with its target; one call in start_windows is
    another one
  * the checks of ../wifi-desk4 on this link: equal to its receipt, and its wrong versions of wifi.c are noticed here too
  * the WLAN step does not write any register that the display, the panel or the menu's notes use

  build.py               print the receipt
  build.py --write       write receipt.json and the output directory (both must not exist)
  build.py --verify      rebuild and compare with both
  build.py --quick DIR   debugging aid: only link, check the WLAN step, and keep firmware.elf and firmware.bin in DIR. Not a receipt

MOCHA_TMP names another directory for the temporary build tree (default /var/tmp; it needs several GB).

Host only. No boot image is packed here; nothing runs on a device; no card is read or written.
"""
import argparse, collections, contextlib, hashlib, importlib.util, json, os, re, shutil, sys, tempfile
from functools import partial
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
M5DIR, WLANDIR = TRIAD / 'boot-merge-5', TRIAD / 'wifi-desk4'
FIFTH = ROOT / 'build/windows-triad-r7/ap-desk4-merge-5'
OUT = ROOT / 'build/windows-triad-r7/ap-desk4-merge-6'
RECEIPT = HERE / 'receipt.json'
SOURCES = ('build.py', 'assets.py')
ON_THE_BOARD = TRIAD / '2026-12-26b-ap-desk4-wifi-1-drivers-4-field.json'
PINNED = {
    M5DIR / 'build.py': '643509ee22581f8b3bcad76dfe9d73d79e4799823b5c11cc5e5a00cd7ef730f5',
    M5DIR / 'receipt.json': '166db44cb860ce0a6685aa29984792b649c351befbccf808cf2c1e48c26f46ab',
    M5DIR / 'model.py': '241a0587fae5afb998f40b00079872174b0e2597914411d2a6db5042fc57f6e3',
    M5DIR / 'assets.py': '5f8b57158a8d10f7d651ef086f1b89ab009f812b63f9b91c29f9ab71a7bcc450',
    FIFTH / 'firmware.bin': '73c5cfc586673a2894746e7089d1a12774a6564d50aac342d7ce10e31c75d91a',
    FIFTH / 'firmware.nm': '50987eb8333fa30b04cd7d95facb40bcab5870b2e8d2b357813598f8edfdbe29',
    WLANDIR / 'build.py': '87ee8d370d26b2de764333f0dd9f4505ca3bf0beb64799f02c332e52da991f31',
    WLANDIR / 'emulate.py': 'c94f61e35116c064fe1a7206293fb5b8e3d3368814a5877599c453bc547527f7',
    WLANDIR / 'faster.py': '64de7d4dc209864351308580dfbbcc1fdf35465d4a6b28c130c1ebe87cf86ca5',
    WLANDIR / 'wifi.c': '53d0e2396cbdeecc2953d789014efdd1b15f39aef637757557d85ad51a036d52',
    WLANDIR / 'receipt.json': '91b8085ea807877ec07782153e1c9ce16153bf0ce222a8b375f20f547cdde2fb',
    ON_THE_BOARD: '76ca31d626d88a7528f67402948139ecdfda23bc99adc922bdc04cefd1bbb1af',
}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


for _p, _d in PINNED.items():
    if hashlib.sha256(_p.read_bytes()).hexdigest() != _d:
        raise SystemExit(f'FAIL: pinned file changed: {_p}')
m5 = load('mocha_merge_build_5', M5DIR / 'build.py')
assets = load('mocha_merge_assets_6', HERE / 'assets.py')
wd = load('mocha_wlan_build_for_merge', WLANDIR / 'build.py')
m4, m3, m2, screen, model, fw, d4, ab, qr = m5.m4, m5.m3, m5.m2, m5.screen, m5.model, m5.fw, m5.d4, m5.ab, m5.d4.qr
wd.fq, wd.d4, wd.fw, wd.ab, wd.qr = m2.fq, d4, fw, ab, qr          # one set of the older scripts for both sides
em, faster = wd.em, wd.faster
require, sha, together = m5.require, m5.sha, m5.together
FIFTH_RECEIPT, WLAN_RECEIPT = (json.loads((d / 'receipt.json').read_text()) for d in (M5DIR, WLANDIR))
BASE, REAL, WRAP = m5.BASE, wd.REAL, wd.WRAP
NAMES = wd.OURS | wd.LOCAL                       # what the three objects may bring
WLAN_OBJECTS = {'wlan_desk': ('desk', 'wifi.c'), 'wlan_power': ('power', 'mocha_wifi.c'), 'wlan_probe': ('probe', 'probe.c')}
SAME = ('card', 'calls', 'menu', 'windows_did_not_start', 'main_loop', 'windows_ends', 'register_pages')
seen = {}


# ---- the objects ----

def compile_objects(work):
    """Those of the fifth version, with another number in the menu, and the three of ../wifi-desk4."""
    spr, head, objs, card = five.compile_objects(work)
    ran = FIFTH_RECEIPT['link']['objects']
    require([n for n in objs if sha(objs[n]) != ran[n]] == ['menu'] and set(objs) == set(ran), 'objects of the fifth version')
    other = work / 'menu-of-fifth'
    other.mkdir()
    (other / 'menu_assets.h').write_text(m5.assets.header(m5.assets.sprites()))
    seen['menu_of_fifth'], seen['menu'] = other / 'menu.o', objs['menu']
    fw.compile_object('common/.main.o.cmd', work / 'menu-5' / 'menu.c', other / 'menu.o', ('-I' + str(m2.HERE), '-I' + str(m5.HERE), '-I' + str(other), '-Werror'))
    require(sha(other / 'menu.o') == ran['menu'], 'menu.c with the pictures of the fifth version is not its object')
    seen['aml'] = wd.ssdt(work)
    wlan = wd.compile_objects(work, seen['aml'])
    for name, (short, source) in WLAN_OBJECTS.items():
        require(sha(wlan[short]) == WLAN_RECEIPT['link']['added_to_baseline'][source], f'{source} does not give the object that ran on the board')
        objs[name] = wlan[short]
    seen['wlan'] = wlan
    return spr, head, objs, card


def with_ours(inputs, extra_wrap, objs):
    inputs, extra_wrap = five.with_ours(inputs, extra_wrap, {n: o for n, o in objs.items() if n not in WLAN_OBJECTS})
    seen['base_inputs'], seen['base_wraps'] = list(inputs), tuple(extra_wrap)
    seen['inputs'], seen['wraps'] = wd.with_ours(inputs, extra_wrap, seen['wlan'])
    return list(seen['inputs']), tuple(seen['wraps'])


def without_wlan(old_nm, nm):
    """The symbols without those of the three objects, which check_wlan() looks at. Statics may share a name with one that was there."""
    known = {line.split()[-1] for line in old_nm.splitlines()}
    return ''.join(line + '\n' for line in nm.splitlines() if line.split()[-1] not in NAMES - known)


class five:                                      # the hooks as the fifth version left them
    compile_objects, with_ours, check_code = map(staticmethod, (m2.compile_objects, m2.with_ours, m2.check_code))


m2.assets, m2.compile_objects, m2.with_ours = assets, compile_objects, with_ours
m2.STATIC |= NAMES                               # for the checks of ../cpu-freq-1020-2, which only know a list of new names
m2.check_code = lambda work, old_nm, nm: five.check_code(work, old_nm, without_wlan(old_nm, nm))


# ---- the link, and what runs beside the older checks ----

def link_of_fifth(work, link):
    """The same inputs without the three objects, with the pictures of the fifth version."""
    place = work / 'without-wlan-5'
    place.mkdir()
    inputs = [str(seen['menu_of_fifth']) if x == str(seen['menu']) else x for x in seen['base_inputs']]
    require(inputs != seen['base_inputs'], 'the menu object is not in the link')
    link(place, inputs, 'desk4', seen['base_wraps'])
    raw = (place / 'desk4.bin').read_bytes()
    require(raw == (FIFTH / 'firmware.bin').read_bytes(), 'without the WLAN objects and with its pictures this is not the firmware of the fifth version')
    return hashlib.sha256(raw).hexdigest()


@contextlib.contextmanager
def beside(work, at_the_link=None):
    """The hooks of ../wifi-desk4/build.py around a build: its own checks run in other processes as soon as the link is there."""
    side, control = work / 'wlan-side', work / 'wlan-control'
    side.mkdir()
    control.mkdir()
    link, callees, disassemble, case, published = fw.link, d4.callees, ab.objdump_functions, qr.iram_case, ab.replay.Session.published
    pages, jobs = [], []
    seen['publications'] = json.loads((TRIAD / 'cpu-ap-win4/receipt.json').read_text())['acpi']['publications']

    def capture(self):
        cpus = published(self)
        pages.append((tuple(cpus), self.table, bytes(self.m.mem_read(self.table, em.PAGE))))
        return cpus

    def ours(w, inputs, name, extra_wrap):
        symbols = link(w, inputs, name, extra_wrap)
        if name != 'desk4':
            return symbols
        for suffix in ('.elf', '.bin'):
            shutil.copyfile(w / (name + suffix), side / ('firmware' + suffix))
        seen['before'] = len(pages)              # what the same publisher left in its page on an older link a moment ago
        seen['pages'] = sorted(set(pages[-seen['publications']:]), key=lambda p: (-len(p[0]), p))
        tasks = [*wd.side_tasks(side, control, seen, seen['pages'], seen['aml'], seen['wlan'], link), ('fifth', partial(link_of_fifth, work, link))]
        seen['names'] = [n for n, _ in tasks]
        jobs.append(faster.Side(work, 'wlan', [f for _, f in tasks], 5))
        if at_the_link:
            at_the_link()
        return symbols

    def through(funcs, name):
        """../cpu-ap-desk4 compares start_windows' calls with R6's: show it the publisher behind the wrapper."""
        out = callees(funcs, name)
        return [REAL if c == WRAP else c for c in out] if name == 'start_windows' else out

    def finished():
        seen['replayed'] = pages[seen['before']:]
        return dict(zip(seen['names'], jobs[0].results()))
    fw.link, d4.callees, ab.replay.Session.published = ours, through, capture
    ab.objdump_functions, qr.iram_case = faster.remembered(disassemble), faster.side_by_side(qr, work, 5)
    try:
        yield finished
    finally:
        fw.link, d4.callees, ab.replay.Session.published = link, callees, published
        ab.objdump_functions, qr.iram_case = disassemble, case
        for job in jobs:
            job.stop()


# ---- the WLAN step on this link ----

def rows(text):
    return [f for f in (x.split() for x in text.splitlines()) if len(f) == 3]


def check_wlan(work, nm, done, whole=True):
    side, control = work / 'wlan-side', work / 'wlan-control'
    raw = (side / 'firmware.bin').read_bytes()
    base_elf = (control / 'desk4.elf').read_bytes()
    base_nm = fw.run([d4.pfx + 'nm', '-n', '--defined-only', control / 'desk4.elf'])
    extra = [str(o) for o in seen['wlan'].values()]
    require([x for x in seen['inputs'] if x in extra] == extra and [x for x in seen['inputs'] if x not in extra] == seen['base_inputs'] and
            seen['wraps'] == (*seen['base_wraps'], REAL), 'link inputs')
    if whole:
        require(len(seen['replayed']) == seen['publications'] and set(seen['replayed']) == set(seen['pages']), 'the publisher filled other pages on this link')
    old, new = (collections.Counter(f[2] for f in rows(x)) for x in (base_nm, nm))
    gained, lost = new - old, old - new
    require(not lost and wd.OURS <= set(gained) <= NAMES, f'symbols: lost {sorted(lost)}, gained {sorted(gained)}')
    at = {f[2]: int(f[0], 16) for f in rows(nm)}
    require(not any(at['__efi_runtime_start'] <= at[k] < at['__efi_runtime_stop'] for k in gained), 'the WLAN step reached the run-time image')
    was, now = wd.Image((control / 'desk4.bin').read_bytes(), base_elf, base_nm), wd.Image(raw, (side / 'firmware.elf').read_bytes(), nm)
    count, other = wd.compare(was, now)
    lengths = [(n, 0, 'word') for n in ('_image_copy_end_ofs', '_rel_dyn_start_ofs', '_rel_dyn_end_ofs')]
    calls = [x for x in other if x not in lengths]
    require(len(other) == 4 and len(calls) == 1 and calls[0][0] == 'start_windows' and calls[0][2:] == (REAL, WRAP),
            f'something that is not of the WLAN step changed: {other[:9]}')
    require({now.place(a)[0] for a in now.addresses} - {was.place(a)[0] for a in was.addresses} <= set(gained), 'new addresses outside the three objects')

    funcs = ab.objdump_functions(side / 'firmware.elf')
    mine = sorted(f for f in gained if f in funcs)
    outside = sorted(set().union(*(set(d4.callees(funcs, f)) for f in mine)) - set(mine))
    callers = {f: ab.callers_of(funcs, f) for f in (REAL, WRAP, 'mocha_wifi_probe', 'mocha_wifi_prepare')}
    require(dict(calls=outside, callers=callers) == {k: WLAN_RECEIPT['code'][k] for k in ('calls', 'callers')}, f'calls: {outside} {callers}')
    ops = {i[2] for f in mine for i in funcs[f]}
    require(not any(re.fullmatch(r'svc|smc|hvc|mcrr?2?|mrrc2?|mrc2?|cps.*|msr|mrs|wfi|wfe|sev|swi', o) for o in ops), f'instructions: {sorted(ops)}')
    before = [i[3] for i in funcs['mocha_cpufreq']]
    asked = next(i for i, x in enumerate(before) if '<uclass_get_device_by_name>' in x)
    kind = next(int(x[5:]) for x in reversed(before[:asked]) if re.fullmatch(r'r0, #\d+', x))
    require(done['pmic'].pop('uclass') == kind, 'not the device class through which cpufreq.c finds the PMIC')

    cpus, page_at, page = seen['pages'][0]
    d = em.Desk(side, em.hc.board.syms(side / 'firmware.elf'), page, page_at)
    listed = [em.sdt(d.after, page_at, e) for e in em.roots(d.after, page_at)[0]]
    dsdt = em.sdt(d.after, page_at, int.from_bytes(listed[0][40:44], 'little'))
    require(cpus == (0, 1, 2, 3) and [t[:4] for t in listed] == [b'FACP', b'APIC', b'CSRT', b'SSDT', b'SSDT'], 'four-CPU root')
    results = json.loads(json.dumps(dict(
        clock=done['pmic'], wlan=done['wlan'], pages=done['pages'], refused=done['tables'], acpica=em.acpica(wd.TOOLS, [dsdt, listed[3], listed[4]]),
        slow_card=[done['slow'], done['slow fails']], screen=d.text.splitlines(), wrong_versions=[done[f'mutation {i}'] for i in range(len(em.MUTATIONS))])))
    known = WLAN_RECEIPT
    then = dict(clock=known['clock']['emulation'], wlan=known['wlan']['variants'], pages=known['tables']['published_pages'], refused=known['tables']['refused'],
                acpica=known['tables']['acpica'], slow_card=known['time']['slow_card'], screen=known['screen_in_the_model'], wrong_versions=known['mutations'])
    differ = [k for k in results if results[k] != then[k]]
    require(not differ, f'not as in ../wifi-desk4/receipt.json: {differ}')

    # the display, the panel's four pins, the notes and the reset: nothing of that is written by the WLAN step
    writes = set(em.probe.WRITES)
    used = {name: hex(a) for name, a in (('panel reset', 0x6000d10c), ('VSP', 0x6000d200), ('VSN', 0x6000d408), ('backlight', 0x6000d60c), ('note', m2.NOTE),
                                         ('note, inverted', m2.NOTE_NOT), ('kind of reset', m2.SCRATCH0), ('PMC control', m2.CNTRL), ('why', m3.WHY_AT))}
    both = {b for a in used.values() for b in (int(a, 16), int(a, 16) + 0x80 * (int(a, 16) >> 12 == 0x6000d))}         # a port has a second address, with a mask
    require(not both & {w & ~3 for w in writes} and not any(0x54000000 <= w < 0x55000000 for w in writes), 'a register that belongs to the display or the notes')
    return dict(objects={source: sha(seen['wlan'][short]) for short, source in WLAN_OBJECTS.values()}, wrapped=[REAL], symbols_gained=sorted(gained), symbols_lost=[],
                fifth_version_without_them=done['fifth'], whole_image_compared=count,
                differences=WLAN_RECEIPT['link']['differences'], code=dict(calls=outside, callers=callers, in_runtime_image=False),
                results_equal_to_wifi_desk4=sorted(results), card_variants=len(results['wlan']), pmic_states=len(results['clock']), damaged_pages=len(results['refused']),
                published_pages=len(results['pages']), wrong_versions_noticed=len(results['wrong_versions']), screen_in_the_model=results['screen'],
                not_written_by_it=used, held_on_screen_ms=em.HOLD * 1000, limit_for_the_probe_ms=em.BUDGET // 1000)


# ---- everything together ----

def new_limits(old):
    gone = 'The publisher is the PE one: no SDC1/WFN1/WFN2 nodes and no WLAN power sequence'
    require(sum(x.startswith(gone) for x in old) == 1, 'the limit about SDC1')
    return ['The WLAN step ran on the board many times, but only in a firmware started from RAM and only once per power cut: a restart from Windows led to the firmware in the '
            'partition, which had no WLAN step. That the module starts again after a restart without a power cut is expected from its cold start, not seen.',
            'With this version Android is started from a board on which Windows has used the WLAN module and the 32 kHz outputs. That happened after every start from RAM too, '
            'and Android was reported as normal.',
            'The start of Windows takes about 5.5 s longer than with the fifth version: half a second for the probe, 5 s to leave the result on the screen; at worst about 9.5 s.',
            'If the touch platform is not available (a line "MTCH platform unavailable"), neither the tables nor the WLAN step are reached, as before.',
            *(('Windows sees a GK20A resource node MOCH0016 that R6 does not publish; WFN1 and WFN2 are functions of the SDC1 node that this version publishes again.')
              if x.startswith(gone) else x for x in old)]


def build(work):
    m3.bus_layout()                              # once, for every process that comes from this one
    m5.lay_out()
    with beside(work) as finished:
        result, files = m3.build(work)
        done = finished()
    image, nm = files['firmware.bin'], files['firmware.nm'].decode()
    require(image == (work / 'wlan-side/firmware.bin').read_bytes(), 'the emulated link is not the result')
    symbols, tree, last = m3.nm_symbols(nm), files['board-touch.dtb'], FIFTH_RECEIPT
    wlan = check_wlan(work, nm, done)
    # the checks of the fifth version, on this link and in its order: starts() makes the model of the screen write down more kinds of events
    code, display = m5.check_panel(ab.objdump_functions(work / 'firmware.elf'), image, nm), m5.check_display(image, symbols, tree)
    panel = dict(code=code, at_the_start=m5.starts(image, symbols, tree),
                 ends_of_the_menu=m5.menu_ends(image, symbols, tree), ends_of_windows=m5.windows_ends(work, image, symbols, tree),
                 made_wrong_on_purpose=m5.faults(image, symbols, tree))
    link, ran = result['link'], last['link']
    plain, last = json.loads(json.dumps(dict(result, panel=panel, display=display))), json.loads(json.dumps(last))
    places = [{k: r['decision']['emulation']['kernel_section'].pop(k) for k in ('firmware_bytes', 'android_page', 'android_kernel')} for r in (plain, last)]
    moved = [{k: int(str(v), 0) for k, v in p.items()} for p in places]
    shift = m5.m2.layout.up(len(image) + len(tree), 4096) - m5.m2.layout.up(moved[1]['firmware_bytes'] + len(tree), 4096)
    require(moved[0]['firmware_bytes'] == len(image) and shift > 0 and
            [moved[0][k] - moved[1][k] for k in ('android_page', 'android_kernel')] == [shift, shift], f'where Android\'s kernel is: {places}')
    constants = [r['panel']['code']['run_time_part'].pop('constants') for r in (plain, last)]        # addresses among them move
    differ = [k for k in (*SAME, 'decision', 'panel', 'display') if plain[k] != last[k]]
    require(not differ and len(constants[0]) == len(constants[1]), f'not as in the fifth version: {differ}')
    require(tree == (FIFTH / 'board-touch.dtb').read_bytes(), 'the board tree')
    new = dict(
        schema='mocha-ap-desk4-merge-link/6', status=result.pop('status'),
        sources={str((HERE / n).relative_to(ROOT)): sha(HERE / n) for n in SOURCES},
        pinned={str(p.relative_to(ROOT)): sha(p) for p in {**m2.PINNED, **m3.PINNED, **m4.PINNED, **m5.PINNED, **wd.PINNED, **PINNED}}, assets=result.pop('assets'),
        baseline=result.pop('baseline'), first_version=result.pop('first_version'), second_version=result.pop('second_version'),
        fifth_version=dict(receipt=str((M5DIR / 'receipt.json').relative_to(ROOT)), raw_sha256=ran['raw_sha256'],
                           ran_on_the_board='no: it was never packed; the fourth version is in the boot partition',
                           same_objects=[n for n in ran['objects'] if link['objects'][n] == ran['objects'][n]],
                           results_equal_on_this_link=sorted([*SAME, 'decision', 'panel', 'display']),
                           only_other_numbers=dict(this_version=places[0], fifth_version=places[1])),
        wlan_firmware=dict(receipt=str((WLANDIR / 'receipt.json').relative_to(ROOT)), raw_sha256=WLAN_RECEIPT['link']['raw_sha256'],
                           ran_on_the_board=ON_THE_BOARD.name),
        link=dict(link, added_to_baseline=[*ran['added_to_baseline'], *(f'{n[1]} of ../wifi-desk4' for n in WLAN_OBJECTS.values())],
                  wrapped=[*ran['wrapped'], REAL], replaced=ran['replaced'], fifth_version_raw_bytes=ran['raw_bytes']),
        wlan=wlan, panel=panel, display=display, card=result.pop('card'), calls=result.pop('calls'), decision=result.pop('decision'), menu=result.pop('menu'),
        windows_did_not_start=result.pop('windows_did_not_start'), main_loop=result.pop('main_loop'), windows_ends=result.pop('windows_ends'),
        register_pages=result.pop('register_pages'), desk4=result.pop('desk4'), limits=new_limits(m5.new_limits(m4.new_limits(result.pop('limits')))), outputs=result.pop('outputs'))
    for k in ('schema', 'sources', 'pinned', 'link'):
        result.pop(k)
    require(not result and set(new['fifth_version']['same_objects']) == set(ran['objects']) - {'menu'},
            f"left over: {list(result)}; same objects {new['fifth_version']['same_objects']}")
    return new, files


class Linked(Exception):
    pass


def quick(target):
    """Link, then the checks of the WLAN step and the comparison with the fifth version; the older checks are not run."""
    def stop():
        raise Linked
    with tempfile.TemporaryDirectory(prefix='mocha-ap-merge6-', dir=os.environ.get('MOCHA_TMP', '/var/tmp')) as tmp:
        with contextlib.redirect_stdout(sys.stderr), beside(Path(tmp), stop) as finished:
            try:
                m3.build(Path(tmp))
            except Linked:
                done = finished()
            else:
                require(False, 'no link')
            for ending in ('elf', 'bin'):
                shutil.copyfile(Path(tmp) / f'wlan-side/firmware.{ending}', target / f'firmware.{ending}')
            found = check_wlan(Path(tmp), fw.run([d4.pfx + 'nm', '-n', '--defined-only', target / 'firmware.elf']), done, whole=False)
    print(json.dumps(found, indent=1))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--quick', metavar='DIR')
    args = ap.parse_args()
    sys.path[:0] = [str(ROOT / 'windows-desktop/touch-board'), str(ROOT / 'windows-desktop')]
    if args.quick:
        return quick(Path(args.quick))
    with tempfile.TemporaryDirectory(prefix='mocha-ap-merge6-', dir=os.environ.get('MOCHA_TMP', '/var/tmp')) as tmp, contextlib.redirect_stdout(sys.stderr):
        result, files = build(Path(tmp))
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        require(OUT.is_dir() and {p.name: p.read_bytes() for p in OUT.iterdir()} == files, 'output directory differs')
        print('OK: the checks of the versions before hold on this link; without the WLAN objects it is the fifth version; %d card variants, %d PMIC states, '
              '%d damaged pages and %d wrong versions of wifi.c as in ../wifi-desk4; raw %s' %
              (*(result['wlan'][k] for k in ('card_variants', 'pmic_states', 'damaged_pages', 'wrong_versions_noticed')), result['link']['raw_sha256'][:16]))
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
