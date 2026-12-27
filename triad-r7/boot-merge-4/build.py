#!/usr/bin/python3 -B
"""Link the firmware of ../boot-merge-3 with a display start-up that takes the panel down in order and then really resets it, and check it.

Fourth version of ../boot-merge. On 2026-12-24 the third one was written to the boot partition and started from there. The menu came up
and Android started, but the whole screen was garbled (the records of the start, PINNED). The same firmware had never shown that when it
was started from RAM.

What changes in that link:
  menu.o              the same source with another version number to show
  sharp-lq079l1sx01.o U-Boot's drivers of the panel and of the two links to it, with display.patch: both links stop sending the boot
  dsi.o               loader's picture before anything else is touched; the panel is held in reset while its supplies go off and on,
                      in the order and with the pauses of the vendor's own driver, and stay off for 100 ms; the reset pulse lasts
                      3 ms, not 3 us; the first link gets its clock source set like the second one
start.o, card.o, reset.o and map.o are the very objects of the third version.

../boot-merge-3/build.py, loaded unchanged, does the link and runs its own checks and those of the versions before on it. Added here:
  * the two drivers without the patch give the code that is in the link; with it three functions differ
  * U-Boot's whole display start-up as linked, on models of the chips (screen.py), for the third version and for this one, each for
    several states in which a boot loader may leave the clocks and all the registers nothing is known of. This version breaks none
    of the rules for the panel, the third breaks the same nine every time. Each part of the patch undone on its own is noticed
  * from the end of the reset on both make the same register accesses, one for one, but for the clock source of the first link; and
    they leave the same values in every register, which is what Windows finds

  build.py               print the receipt
  build.py --write       write receipt.json and the output directory (both must not exist)
  build.py --verify      rebuild and compare with both
  build.py --emulate DIR debugging aid: only the display start-up, on a kept link; not a receipt (MOCHA_KEEP=DIR keeps one)

MOCHA_TMP names another directory for the temporary build tree (default /var/tmp; it needs several GB).

Host only. No boot image is packed here; nothing runs on a device; no card is read or written.
"""
import argparse, contextlib, difflib, hashlib, importlib.util, json, os, re, shutil, struct, sys, tempfile, types
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
M3DIR = TRIAD / 'boot-merge-3'
OUT = ROOT / 'build/windows-triad-r7/ap-desk4-merge-4'
RECEIPT = HERE / 'receipt.json'
PATCH = HERE / 'display.patch'
THIRD = ROOT / 'build/windows-triad-r7/ap-desk4-merge-3'
UBOOT = ROOT / 'build/u-boot-src'
BOARD = ROOT / 'build/mocha'
FIELDS = {n: TRIAD / f'2026-12-24-ap-desk4-merge-3-{n}-field.json' for n in ('windows', 'restart', 'shutdown', 'default', 'note', 'installed')}
CORRECTION = TRIAD / '2026-12-24-ap-desk4-merge-3-installed-field-2.json'
LOOK = TRIAD / '2026-12-24T194626+0800-boot-partition-look.json'                # the seconds counter of the chip, read under Android
PANEL, LINKS = UBOOT / 'drivers/video/sharp-lq079l1sx01.c', UBOOT / 'drivers/video/tegra/dsi.c'
# source -> (the command it was built with, the object in the link, the functions that change)
DRIVERS = {PANEL: ('drivers/video/.sharp-lq079l1sx01.o.cmd', 'drivers/video/sharp-lq079l1sx01.o', ['sharp_lq079l1sx01_of_to_plat', 'sharp_lq079l1sx01_probe']),
           LINKS: ('drivers/video/tegra/.dsi.o.cmd', 'drivers/video/tegra/dsi.o', ['tegra_dsi_bridge_probe'])}
PINNED = {
    M3DIR / 'build.py': '72f7f11f8c780bc85e1cd5e5795ecec6e9ad78eb5c83ba49de37915a70ba11a8',
    M3DIR / 'receipt.json': '876f5b5aad2ec95d64b6a9bc396a16362ac42c1ad2891066360f1f8e64f755a9',
    M3DIR / 'reset.c': 'feaba1f96fe243be23262c812dd734754d557b4421929df7e18712ec0fc21953',
    M3DIR / 'assets.py': '114d1bccb7c8f945dcc29c9821faa15d72b5a4d60feb0e49a807fae25b0d3075',
    THIRD / 'firmware.bin': 'f4e337e7c638f1c0e0c5d8407dea579c808b187721ae38d2968f62233b912665',
    THIRD / 'firmware.nm': '2712f876594b5ff82e8615a5961dcb89aa3f15903878cfbffed70bd3c0d92048',
    PANEL: '444aefd34b4b67d8b78559afd53fd12440cb55fa0694c568305e3f04b032ab01',
    LINKS: '50873cc37b41d4da224af1a8b47612a73838ed77f2ca271fbd8be40a054b9969',
    BOARD / 'drivers/video/sharp-lq079l1sx01.o': '6d60db170807a64d87c9430bbc03acfc4dc34738d4f387cf14428d1872941f41',
    BOARD / 'drivers/video/tegra/dsi.o': 'ff05299a0b9250be42b967e081ba0b3da0154396ad1f3f5aa6e373776304b96e',
    UBOOT / 'drivers/video/tegra/dc.c': '3b8bf8e6cc377c1aa975b50bf4957e338e9dfc05115b02c8fe39506568bb356c',
    UBOOT / 'drivers/video/tegra/mipi.c': '6981813c217038fb3638970956b2feb7dad573c9b39dfb538f27547b60cf4f34',
    UBOOT / 'drivers/video/lp855x_backlight.c': 'e280ca2a1736d201a4061091c7c2ca3d94380b9fc7370e40a41499e1684c948c',
    UBOOT / 'drivers/power/regulator/regulator_common.c': 'e0a08d06d689c5d0432d15509a80397762d8d6061c33309bae35d65b10991599',
    UBOOT / 'arch/arm/dts/tegra124-xiaomi-mocha.dts': '817b165349a7242fafbd09e0ae4ed39ff39feccfc8ea27589ae388a384e6decb',
    FIELDS['windows']: '96e8b228171204cc8941d812bfde438cf34038e558477ad731ac93e7648b50e0',
    FIELDS['restart']: 'a580aaf19498bb2687aeebfe86a5a8c1f38931bd99aa93d7bc56178ebafa3d70',
    FIELDS['shutdown']: '7e610923718643f04cee0711f00eac6eb7ba1a5f164d880365845bbddb951967',
    FIELDS['default']: 'f607d0f1d39e94c348f7b5f60c988434d5d0f46cd74fb2fd549c707e91f554ca',
    FIELDS['note']: '26112fcd058c96ac896a0f76b88b3312217fc51ac35f10f42af38f72fe779cdf',
    FIELDS['installed']: '4749a2285f35094855759ea424655567cf771969e8a840346b60eeb9690c5df3',
    LOOK: '794c9462c6ed1bb2dc44b78d98772bb37aca96e0b71550718257d08d0ddbe856',
    CORRECTION: '9a825cf82775a770abcb5c0f1a6c9c91f4899e22943cef837907f2551cce1d24',
}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


for _p, _d in PINNED.items():
    if hashlib.sha256(_p.read_bytes()).hexdigest() != _d:
        raise SystemExit(f'FAIL: pinned file changed: {_p}')
m3 = load('mocha_merge_build_3', M3DIR / 'build.py')
assets = load('mocha_merge_assets_4', HERE / 'assets.py')
screen = load('mocha_merge_screen_4', HERE / 'screen.py')
m2, d4, fw, require, sha, together = m3.m2, m3.d4, m3.fw, m3.require, m3.sha, m3.together
THIRD_RECEIPT = json.loads((M3DIR / 'receipt.json').read_text())
three = types.SimpleNamespace(compile_objects=m3.compile_objects, with_ours=m3.with_ours)
NAMES = {PANEL: 'panel', LINKS: 'links'}
BASE = 0x80a00000                                # where the firmware is linked and loaded
built = {}                                       # what compile_objects() found out about the drivers


# ---- the objects ----

def loaded(obj):
    """What of an object gets into memory: its sections with their contents, and the code with everything it refers to."""
    rows = [re.match(r'\s*\[\s*\d+\]\s+(\S+)\s+(\S+)\s+\S+\s+\S+\s+(\S+)\s+\S+\s+(\S*)\s', line) for line in fw.run([d4.pfx + 'readelf', '-SW', obj]).splitlines()]
    sections = {m[1]: (m[2], m[3]) for m in rows if m and 'A' in m[4]}
    names = [n for n, (kind, _) in sections.items() if kind == 'PROGBITS']
    contents = fw.run([d4.pfx + 'objdump', '-s', *(x for n in names for x in ('-j', n)), obj]).split('\n', 3)[3]
    require('.text' in ''.join(names) and len(names) > 5, f'sections of {obj}')
    return sections, contents, m2.object_code(obj)


def compile_objects(work):
    """Those of the third version with another number in the menu, and U-Boot's two drivers with display.patch."""
    spr, head, objs, card = three.compile_objects(work)
    ran = THIRD_RECEIPT['link']['objects']
    require([n for n in objs if sha(objs[n]) != ran[n]] == ['menu'] and set(objs) == set(ran), 'objects of the third version')
    place = work / 'display'
    for source in DRIVERS:
        copy = place / source.relative_to(UBOOT)
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, copy)
    fw.run(['patch', '-p1', '--fuzz=0', '--no-backup-if-mismatch', '-s', '-d', place, '-i', PATCH])
    for source, (command, old, functions) in DRIVERS.items():
        copy, near = place / source.relative_to(UBOOT), '-I' + str(source.parent)
        as_it_is, objs[NAMES[source]] = place / (source.stem + '-as-it-is.o'), place / (source.stem + '.o')
        fw.compile_object(command, source, as_it_is, (near,))
        fw.compile_object(command, copy, objs[NAMES[source]], (near, '-Werror'))
        require(loaded(as_it_is) == loaded(BOARD / old), f'{source.name} does not give the code that is in the link')
        a, b = (m2.object_code(x)[0] for x in (as_it_is, objs[NAMES[source]]))
        changed = sorted(f for f in a if a[f] != b.get(f))
        require(set(a) == set(b) and changed == functions, f'{source.name}: changed {changed}, new {sorted(set(b) - set(a))}')
        built[str(source.relative_to(ROOT))] = dict(without_the_patch='gives the code and data that are in the link', functions_changed=changed,
                                                    patched_source_sha256=sha(copy))
    return spr, head, objs, card


def with_ours(inputs, extra_wrap, objs):
    inputs, extra_wrap = three.with_ours(inputs, extra_wrap, objs)
    for source, (_, old, _) in DRIVERS.items():
        require([str(x) for x in inputs].count(old) == 1, f'{old} in the link')
        inputs[[str(x) for x in inputs].index(old)] = str(objs[NAMES[source]])
    return inputs, extra_wrap


m2.assets, m2.compile_objects, m2.with_ours = assets, compile_objects, with_ours


# ---- the display start-up ----

UNKNOWN = {'zero': lambda at: 0, 'ones': lambda at: 0xffffffff,
           'made up': lambda at: int.from_bytes(hashlib.sha256(repr(at).encode()).digest()[:4], 'little')}
STATES = [dict(early=early, dsia_from_pll2=pll2, unknown=unknown) for unknown in UNKNOWN for early in (True, False) for pll2 in (False, True)]
BEFORE = ['link 0: pictures while the panel is reset',
          *(x for n, ms in (('VSN', 24.9), ('VSP', 12.9), ('VDDIO', 0.9)) for x in (f'{n} goes off without 10 ms of reset before it', f'{n} is off for only {ms} ms')),
          'not off in the order VSN, VSP, VDDIO, 10 ms apart', 'reset held for less than 1 ms: 3 us']


OFF_THEN = ('VSN', 46.8), ('VSP', 24.8), ('VDDIO', 1.9)           # the pauses of the supplies with 1 ms instead of 100
SAYS = 'Calibrating DSI-A pads\nCalibrating DSI-B pads\n' + 2 * '[DSI] Non-burst video mode with sync events\n'


def one_start(image, symbols, tree, state):
    """What a start does at the panel and at the registers."""
    import handoff_check as hc
    lay = screen.layout(fw, d4.pfx, UBOOT)
    left = screen.boot_loader(lay, UNKNOWN[state['unknown']], state['early'], state['dsia_from_pll2'])
    m = screen.start(hc.board, image, symbols, tree, lay, left, m3.bus_layout()['bus_id'])
    released = max(i for i, e in enumerate(m.events) if e[1:] == ['reset line', 1])
    first, last = (next(e[0] for e in m.events if e[1:] == ['step', what]) for what in ('display', 'done'))
    held = {**m.regs, **{(*chip, at): value for chip, regs in m.chips.items() for at, value in regs.items() if at != 'pointer'}}
    return dict(broken=screen.judge(m.events), events=[e for e in m.events if e[1] != 'backlight chip'], said=m.said, held=held, took=last - first,
                after=[(kind, at, value) for _, kind, at, value in m.log[m.marks[released]:]])


def made_wrong(image, symbols):
    """(what is done to the linked code, the image with it, the rules it has to break): each part of display.patch taken back or
    spoilt on its own, by one instruction or two pointers."""
    code = {}
    for name in ('sharp_lq079l1sx01_of_to_plat', 'sharp_lq079l1sx01_probe', 'tegra_dsi_bridge_probe'):
        at = symbols[name][0]
        end = min(a for a, kind, _ in symbols.values() if a > at and kind in 'tT')
        code[name] = at, struct.unpack(f'<{(end - at) // 4}I', image[at - BASE:end - BASE])
    plat, probe, link = code
    nop, call = 0xe1a00000, lambda at, to: 0xeb000000 | (to - at - 8 >> 2) & 0xffffff

    def places(name, word, count):
        at, words = code[name]
        hits = [at + 4 * i for i, w in enumerate(words) if w == word or callable(word) and w == word(at + 4 * i)]
        require(len(hits) == count, f'{name}: {len(hits)} of the instruction to change, not {count}')
        return hits

    def altered(*changes):
        out = bytearray(image)
        for at, word in changes:
            out[at - BASE:at - BASE + 4] = struct.pack('<I', word)
        return bytes(out)

    def pointer(text):
        at, words = code[plat]
        hits = [(at + 4 * i, w) for i, w in enumerate(words) if BASE <= w < BASE + len(image) and image[w - BASE:].startswith(text + b'\0')]
        require(len(hits) == 1, f'pointer to {text}')
        return hits[0]
    movw = lambda n: 0xe3000000 | (n >> 12) << 16 | n & 0xfff                       # movw r0, #n
    waits, pulses, climbs = places(plat, movw(10000), 3), places(probe, movw(3000), 2), places(probe, movw(12000), 2)
    (vsn, a), (vsp, b) = pointer(b'vsn-supply'), pointer(b'vsp-supply')
    empty, = places(plat, 100000, 1)                                                # the number itself, behind the code
    early = [f'{n} goes off without 10 ms of reset before it' for n in ('VSN', 'VSP', 'VDDIO')]
    apart = 'not off in the order VSN, VSP, VDDIO, 10 ms apart'
    return [
        ('the reset line is asked for high, as before', altered((places(plat, 0xe3a03012, 1)[0], 0xe3a03002)), early),
        ('1 ms of reset before the first supply goes off', altered((waits[0], movw(1000))), early[:1]),
        ('1 ms between VSN and VSP', altered((waits[1], movw(1000))), [apart]),
        ('1 ms between VSP and VDDIO', altered((waits[2], movw(1000))), [apart]),
        ('VSP goes off before VSN', altered((vsn, b), (vsp, a)), [apart, 'not on in the order VDDIO, VSP, VSN, 12 ms apart']),
        ('1 ms instead of 100 before the supplies come back', altered((empty, 1000)), [f'{n} is off for only {ms} ms' for n, ms in OFF_THEN]),
        ('1 ms between VDDIO and VSP on the way up', altered((climbs[0], movw(1000))), ['not on in the order VDDIO, VSP, VSN, 12 ms apart']),
        ('the reset line high for 3 us before the pulse, as before', altered((pulses[0], movw(3))), ['the reset line is high for less than 1 ms before the last pulse']),
        ('a reset pulse of 3 us, as before', altered((pulses[1], movw(3))), ['reset held for less than 1 ms: 179800 us, 3 us']),
        ('the links are not put in reset', altered((places(link, lambda at: call(at, symbols['reset_assert'][0]), 1)[0], nop)),
         ['link 0: pictures stop 2 times and start 2 times', 'link 0: pictures while the panel is reset', 'link 1: pictures while the panel is reset',
          'the two links do not start together']),
    ]


def check_display(image, symbols, tree):
    third = (THIRD / 'firmware.bin').read_bytes(), m3.nm_symbols((THIRD / 'firmware.nm').read_text())
    faults = made_wrong(image, symbols)
    runs = together([lambda f=f, s=s: one_start(*f, tree, s) for f in (third, (image, symbols)) for s in STATES] +
                    [lambda f=f: one_start(f, symbols, tree, STATES[0]) for _, f, _ in faults])
    old, new, wrong = runs[:len(STATES)], runs[len(STATES):2 * len(STATES)], runs[2 * len(STATES):]
    require(all(r['broken'] == BEFORE for r in old), f"the third version breaks {[r['broken'] for r in old if r['broken'] != BEFORE][:1]}")
    require(all(r['broken'] == [] for r in new), f"rules for the panel: {[r['broken'] for r in new if r['broken']][:1]}")
    for (name, _, expected), r in zip(faults, wrong):
        require(r['broken'] == expected, f'{name}: found {r["broken"]}, expected {expected}')
    require(all(r['said'].endswith(SAYS) for r in runs) and [r['said'] for r in old] == [r['said'] for r in new], 'what the start-up prints')

    # what is left behind for Windows: every register and every byte of the chips on the I2C buses that was read or written
    other, plld = screen.OTHER_PLL, screen.CAR + screen.PLLD
    for a, b, s in zip(old, new, STATES):
        differs = {at: a['held'].get(at, 0) ^ b['held'].get(at, 0) for at in a['held'].keys() | b['held'].keys() if a['held'].get(at) != b['held'].get(at)}
        require(differs == ({plld: other} if s['dsia_from_pll2'] else {}), f'registers at the end, {s}: { {str(k): hex(v) for k, v in differs.items()} }')
        require(not (b['held'][plld] | b['held'][screen.CAR + screen.PLLD2]) & other, 'both links run from PLLD')
    n, m, p = (new[0]['held'][plld] >> shift & mask for shift, mask in ((8, 0x7ff), (0, 0x1f), (20, 7)))
    require(12 * n / m / (1 << p) == 645, f'PLLD at {12 * n / m / (1 << p)} MHz')

    equal, gone, came = set(), set(), set()
    for a, b in zip(old, new):                   # the bit that picks the clock of the first link is looked at above
        a, b = ([(k, at, value & ~other if at == plld else value) for k, at, value in r['after']] for r in (a, b))
        blocks = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
        gone.add(tuple((k, at) for op, i, j, _, _ in blocks if op != 'equal' for k, at, _ in a[i:j]))
        came.add(tuple((k, at) for op, _, _, i, j in blocks if op != 'equal' for k, at, _ in b[i:j]))
        equal.add(sum(j - i for op, i, j, _, _ in blocks if op == 'equal'))
    reset = screen.CAR + screen.IN_RESET[screen.DSIA // 32]
    require(gone == {(('r', reset), ('w', reset))} and came == {(('r', plld), ('w', plld))} and len(equal) == 1 and min(equal) > 200,
            f'after the reset: gone {gone}, new {came}, equal {equal}')

    def story(run):
        start = next(e[0] for e in run['events'] if e[1:] == ['step', 'display'])
        return [' '.join([f'{(e[0] - start) / 1000:.3f}', str(e[1]), *(str(x) for x in e[2:])]) for e in run['events'] if e[0] >= start]
    return dict(
        drivers=built, states=dict(count=len(STATES), clocks_set_up_early=[True, False], first_link_clocked_from_the_other_pll=[False, True],
                                   registers_nothing_is_known_of=list(UNKNOWN)),
        third_version=dict(breaks=BEFORE, start_up_ms=round(old[0]['took'] / 1000, 1), panel=story(old[0])),
        this_version=dict(breaks=[], start_up_ms=round(new[0]['took'] / 1000, 1), panel=story(new[0])),
        made_wrong_on_purpose={name: expected for name, _, expected in faults},
        after_the_reset=dict(equal_accesses=min(equal), no_longer_there='the reset of the first link, which now comes first',
                             new='the clock source of the first link: read and write of PLLD_BASE'),
        left_for_windows=dict(registers=len(new[0]['held']), differs='nothing; where the boot loader had the first link on PLLD2, the third version left it '
                              'there and this one has it on PLLD'),
        clock_of_both_links='PLLD at 645 MHz')


def new_limits(old):
    """The limits of the third version, brought up to what it has shown on the board since, and those of the display."""
    seen = {n: f'../{p.name}' for n, p in FIELDS.items()}
    changed = {
        'The power chip and its I2C controller are a model':
            f"The power chip and its I2C controller are a model made from U-Boot's driver. On the board the third version switched the tablet off this way when Windows was shut down ({seen['shutdown']}).",
        'Why the tablet stayed dark after the shutdown of 2026-12-24 is not known. If Windows had hung':
            'Why the tablet stayed dark after the shutdown of the second version is not known. The third version was shut down once and could be switched on again.',
        'That Windows 15035 asks for type 2 (shutdown)':
            f"That Windows 15035 asks for type 2 (shutdown) follows from the third version: the tablet was off after a shutdown ({seen['shutdown']}).",
        'That the boot loader puts the kernel section at 0x80a00000 also when it starts the boot partition':
            f"The boot loader starts this kind of image from the boot partition too: seen with the third version ({seen['installed']}).",
    }
    clock = 'That the RTC counts on this board has not been checked.'
    old = [x.replace(clock, f'That the RTC counts was seen under Android (../{LOOK.name}), not under Windows.') for x in old]
    require(not any(clock in x for x in old) and any(LOOK.name in x for x in old), 'the limit about the RTC')
    out = []
    for text in old:
        hit = [k for k in changed if text.startswith(k)]
        out.append(changed.pop(hit[0]) if hit else text)
    require(not changed, f'limits that are gone: {list(changed)}')
    return [f'WHY the screen was garbled is inferred, not shown ({FIELDS["installed"].name}, {CORRECTION.name}). Starts from RAM run the same display start-up; '
            'in the 68 with a record it was never noted. So a start of this version from RAM can show that nothing got worse; whether the fault is gone only shows when it is '
            'started from the partition.',
            'The panel is a list of rules in the emulation, taken from the vendor\'s driver and tree, not a model of its two chips. That the third version breaks '
            'them does not show that this garbled the screen.',
            'What the boot loader leaves in the display registers was never read on the board. The states used here are made up; a register that a start-up leaves '
            'alone keeps whatever is there. The low-power clocks of both links are such registers, before and now.',
            'U-Boot sets the clock of the links anew at its very start if the boot loader left the system clock in another state than it expects. The boot '
            'loader\'s picture is still being sent then, as in all versions before; both links stop only when the display starts, and the panel is '
            'taken down and reset after that.',
            'Times are those of the delays in the code plus the I2C transfers at an assumed 100 kHz; the time of the instructions is not counted.',
            'Which supply GPIO 4 of the power chip switches is not certain: U-Boot\'s tree calls it the panel\'s 1.8 V, Android\'s does not give it to the panel.',
            'The menu runs on every default start. If this start-up hung, Android would not come up either. That is what a start from RAM has to show before '
            'anything is written.',
            *out]


def build(work):
    m3.bus_layout()                              # once, for every process that comes from this one
    screen.layout(fw, d4.pfx, UBOOT)
    result, files = m3.build(work)
    display = check_display(files['firmware.bin'], m3.nm_symbols(files['firmware.nm'].decode()), files['board-touch.dtb'])
    link, ran = result['link'], THIRD_RECEIPT['link']
    plain, before = json.loads(json.dumps(result)), json.loads(json.dumps(THIRD_RECEIPT))
    sizes = [r['decision']['emulation']['kernel_section'].pop('firmware_bytes') for r in (plain, before)]        # the only number that may differ
    require(sizes == [len(files['firmware.bin']), len((THIRD / 'firmware.bin').read_bytes())], f'sizes of the firmware: {sizes}')
    same = [k for k in ('card', 'calls', 'decision', 'menu', 'windows_did_not_start', 'main_loop', 'windows_ends', 'register_pages') if plain[k] == before[k]]
    require(set(same) >= {'card', 'calls', 'decision', 'menu', 'windows_did_not_start', 'main_loop'}, f'only these are as in the third version: {same}')
    require(files['board-touch.dtb'] == (THIRD / 'board-touch.dtb').read_bytes(), 'the board tree')
    new = dict(
        schema='mocha-ap-desk4-merge-link/4', status=result.pop('status'),
        sources={str(p.relative_to(ROOT)): sha(p) for p in (HERE / n for n in ('build.py', 'screen.py', 'display.patch', 'assets.py'))},
        pinned={str(p.relative_to(ROOT)): sha(p) for p in {**m2.PINNED, **m3.PINNED, **PINNED}}, assets=result.pop('assets'),
        baseline=result.pop('baseline'), first_version=result.pop('first_version'), second_version=result.pop('second_version'),
        third_version=dict(receipt=str((M3DIR / 'receipt.json').relative_to(ROOT)), raw_sha256=ran['raw_sha256'], in_the_boot_partition_since='2026-12-24',
                           same_objects=[n for n in ran['objects'] if link['objects'][n] == ran['objects'][n]], results_equal_on_this_link=same),
        link=dict(link, replaced={**link['replaced'], **{Path(old).name: f'{source.name} with display.patch' for source, (_, old, _) in DRIVERS.items()}}),
        display=display, card=result.pop('card'), calls=result.pop('calls'), decision=result.pop('decision'), menu=result.pop('menu'),
        windows_did_not_start=result.pop('windows_did_not_start'), main_loop=result.pop('main_loop'), windows_ends=result.pop('windows_ends'),
        register_pages=result.pop('register_pages'), desk4=result.pop('desk4'), limits=new_limits(result.pop('limits')), outputs=result.pop('outputs'))
    for k in ('schema', 'sources', 'pinned', 'link'):
        result.pop(k)
    require(not result and new['third_version']['same_objects'] == ['start', 'card', 'reset', 'map'],
            f"left over: {list(result)}; same objects {new['third_version']['same_objects']}")
    return new, files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--emulate', metavar='DIR')
    args = ap.parse_args()
    tmpdir = os.environ.get('MOCHA_TMP', '/var/tmp')
    sys.path[:0] = [str(ROOT / 'windows-desktop/touch-board'), str(ROOT / 'windows-desktop')]
    if args.emulate:
        import handoff_check as hc
        kept = Path(args.emulate)
        m3.bus_layout()
        screen.layout(fw, d4.pfx, UBOOT)
        print(json.dumps(check_display((kept / 'firmware.bin').read_bytes(), hc.board.syms(kept / 'firmware.elf'), (THIRD / 'board-touch.dtb').read_bytes()), indent=1))
        return
    with tempfile.TemporaryDirectory(prefix='mocha-ap-merge4-', dir=tmpdir) as tmp, contextlib.redirect_stdout(sys.stderr):
        result, files = build(Path(tmp))
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        require(OUT.is_dir() and {p.name: p.read_bytes() for p in OUT.iterdir()} == files, 'output directory differs')
        shown = result['display']
        print('OK: the checks of the third version hold on this link; the display start-up of both versions from %d states: %d rules broken before, none now; '
              '%d equal accesses after the reset; raw %s' % (shown['states']['count'], len(shown['third_version']['breaks']),
                                                             shown['after_the_reset']['equal_accesses'], result['link']['raw_sha256'][:16]))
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
