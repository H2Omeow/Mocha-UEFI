#!/usr/bin/python3 -B
"""Link the firmware of ../boot-logo-2 so that it starts whatever touch chip the tablet has, and check it on this computer.

Reported by somebody with a Mi Pad 1 whose touch chip is another one: "MTCH decoder unavailable (stage=14 ...)", and then no
system starts. Two causes, both in this firmware:
  * the publisher of the ACPI tables wanted a working touch chip as a sign that this is a Mi Pad 1, and refused without one
  * the recognition of the chip was stricter than Xiaomi's own driver and never asked twice

What changes in the link, and nothing else:
  ap-publisher.o          board_guard.h without the touch chip; the processor and the board tree are looked at as before
  mocha_touch_decoder.o   asks again like Xiaomi's driver, takes chips that differ in small things, and if none is
                          recognised it writes on the screen what it saw and goes on
  mocha_touch_packet.o    allows one more thing at boot: to read one byte from an address, to see who is there

Checked:
  * test_touch.c: simulated chips of all three kinds and changed ones, answers missing at every place, faults of the bus; the
    transfers for a chip that is recognised at once are those of the decoder before
  * the link with the old objects is byte for byte the firmware of ../boot-logo-2; the three sources before, compiled here,
    are byte for byte its objects; with the new ones every word outside them is still there
  * on the linked image in a processor emulator: the publisher does in all its old scenarios what it did, publishes the same
    page without a touch chip, and still refuses another board; the decoder finds three chips and lives without one
  * changes made wrong on purpose are noticed

  build.py               print the receipt
  build.py --write       write receipt.json and the output directory (both must not exist)
  build.py --verify      rebuild and compare with both

Host only. No boot image is packed here; nothing runs on a device; no card is read or written.
"""
import argparse, contextlib, hashlib, importlib.util, json, os, re, shutil, sys, tempfile
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
LOGO = TRIAD / 'boot-logo-2'
BEFORE = ROOT / 'build/windows-triad-r7/ap-desk4-logo-2'
OUT = ROOT / 'build/windows-triad-r7/ap-desk4-touch-any-1'
RECEIPT = HERE / 'receipt.json'
SOURCES = ('build.py', 'check.py', 'test_touch.c', 'board_guard.h', 'mocha_touch_decoder.c', 'mocha_touch_packet.c')
GUARD, DECODER, PACKET = ROOT / 'av-pe-r6/board/board_guard.h', ROOT / 'touch/mocha_touch_decoder.c', ROOT / 'touch-platform/mocha_touch_packet.c'
PINNED = {
    LOGO / 'build.py': '92e3a42db53d0f6d55b8c7e0cfbf05770471cee2e84749bf38beac984ffdc523', LOGO / 'boot_logo.c': '63592b9bc328deb30eec7d1d61db94ca0643cb9068b7b3f494680c5c177f5196', LOGO / 'boot_logo.h': '00e31370925da4698784ab5aeae9d5f250209d286ae9d2bd35a37eff874a66e6', LOGO / 'receipt.json': '847ec17163e969b7b50e30701f17005d216a5ad50fc78f48e9ca3f194ba8c234',
    BEFORE / 'firmware.bin': '163d4dbc1e1b77a5713f7f4c145ac4b8dabea6e0995ec44c680b5e62a7886985', BEFORE / 'firmware.nm': '3e1a00bf7678384431c8d25286580215e5532f84ac65ba85c39990119b214e15', BEFORE / 'board-touch.dtb': '319a56983e1e3a3f7d1847f199becb19c38a8e78bbfda9d8d620032c69949063',
    GUARD: 'a9d1df42f2ed49b3d6e15c0f90aaebfcf19fd98bfb615d78c66d463e62e2fcce', DECODER: 'e89d4216830123c33ee8cbd0eae3995adf984acd2b1b4fc4bf20de504b5a61b8', PACKET: '2a8ce986579af2b969f9bdb75683f21215ed30061b22f7de8e14158e16591e35',
    ROOT / 'touch/tests/test_decoder.c': '9af642d2aab270d4caf0fdb8e84fbb24d7c35858f770d8e7476f80844af1eeae', ROOT / 'touch/tests/test_packet_io.c': 'f28fdc06eef36ad92cc0c2cee34dfc8b179a742221cacf719ba82b2caf176b97', ROOT / 'touch-platform/tests/test_packet.c': '678a3a5f9ce5d6c9089217e8d302aceb883251554d5dfb7c470d0bad34857afa',
}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = sys.modules[name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


for _p, _d in PINNED.items():
    if sha(_p) != _d:
        raise SystemExit(f'FAIL: pinned file changed: {_p}')
logo = load('mocha_logo_build_for_touch', LOGO / 'build.py')
check = load('mocha_touch_any_check', HERE / 'check.py')
wd, fw, require = logo.wd, logo.fw, logo.require
d4, ab = wd.d4, wd.ab


# ---- the link ----

def link_of_logo(work):
    """The older scripts up to the link of ../boot-logo-2, and what ../cpu-ap-win4 left for the replay of the publisher."""
    kept, win4 = {}, d4.win4

    def keep(tree):
        want, got = win4(tree)
        _, args, _ = got['replays'][1]
        kept.update(tree=Path(tree), img=got['img'], **args)
        return want, got
    d4.win4 = keep
    try:
        base = logo.link_of_wifi(work)
    finally:
        d4.win4 = win4
    obj = logo.compile_logo(work / 'logo-2')
    place = logo.link_with(obj.parent, base, obj)
    raw = (place / 'firmware.bin').read_bytes()
    require(raw == (BEFORE / 'firmware.bin').read_bytes(), 'this is not the firmware of ../boot-logo-2')
    inputs = [str(obj) if x == base['old'] else x for x in base['inputs']]
    objs = {}
    for name, end in (('decoder', '/mocha_touch_decoder.o'), ('packet', '/mocha_touch_packet.o'), ('publisher', '/ap-publisher-win4.o')):
        found = [x for x in inputs if x.endswith(end)]
        require(len(found) == 1, f'{end} in the link')
        objs[name] = found[0]
    return dict(inputs=inputs, wraps=base['wraps'], objs=objs, place=place, raw=raw, elf=(place / 'firmware.elf').read_bytes()), kept


def changed(text, changes):
    for a, b in changes:
        require(text.count(a) == 1, f'{text.count(a)} times {a!r}')
        text = text.replace(a, b)
    return text


def compile_ours(place, kept, sources, changes=None):
    """{name: object} for the sources {name: path}, with {name: [(old, new)]} changed in them."""
    place.mkdir()
    out = {}
    for name, path in sources.items():
        text = changed(path.read_text(), (changes or {}).get(name, ()))
        side = place / name
        side.mkdir()
        if name == 'publisher':
            for f in (*ab.STAGED, 'acpi-4cpu-defs.inc', 'ap-images.inc'):
                shutil.copyfile(kept['tree'] / f, side / f)
            (side / 'board_guard.h').write_text(text)        # beside the file that includes it: found first
            out[name] = side / 'ap-publisher.o'
            fw.compile_object(ab.mp.RECIPE, side / 'ap-publisher.c', out[name], (*ab.FLAGS, '-I' + str(side), *ab.include_flags(kept['tree'])))
        else:
            (side / path.name).write_text(text)
            out[name] = side / (path.stem + '.o')
            fw.compile_object(fw.EFI / '.efi_var_common.o.cmd', side / path.name, out[name], (*fw.TOUCH_FLAGS, OWN_TEXTS, '-I' + str(kept['tree'] / 'src' / fw.EFI), '-Werror'))
    return out


OWN_TEXTS = '-fno-merge-constants'             # the texts of the decoder stay in its own part, and the common table of texts as it was
OURS = dict(decoder=HERE / 'mocha_touch_decoder.c', packet=HERE / 'mocha_touch_packet.c', publisher=HERE / 'board_guard.h')
OLD = dict(decoder=DECODER, packet=PACKET, publisher=GUARD)


def link_with(place, base, objs):
    place.mkdir()
    swap = {base['objs'][n]: str(o) for n, o in objs.items()}
    fw.link(place, [swap.get(x, x) for x in base['inputs']], 'firmware', base['wraps'])
    return place


def wanted_at_runtime(obj):
    """Names that the half of an object asks for which stays alive under the system."""
    out, inside = set(), False
    for line in fw.run([fw.USR / 'bin/arm-linux-gnueabihf-objdump', '-r', obj]).splitlines():
        if line.startswith('RELOCATION RECORDS FOR'):
            inside = 'efi_runtime' in line
        elif inside and len(f := line.split()) == 3 and f[1].startswith('R_ARM'):
            out.add(f[2].split('+')[0].split('-')[0])
    return out


TO = {'_start_ofs': '_start', '_image_copy_start_ofs': '__image_copy_start', '_image_copy_end_ofs': '__image_copy_end',
      '_rel_dyn_start_ofs': '__rel_dyn_start', '_rel_dyn_end_ofs': '__rel_dyn_end'}


def explained(old, new, other):
    """What ../boot-logo-2's comparison leaves over because the decoder and its runtime half are longer than before:
      * distances that a word gives from its own place;
      * the end of the runtime half, rounded up to a page;
      * constants without a name behind the last named one: the texts of the decoder now stand before them. They must all be in the
        new image in one piece, and whoever uses one must point at the same one.
    Returns the numbers and the rest."""
    at = [{n[0]: a for a, names in image.names.items() for n in names} for image in (old, new)]
    count, left = {'distances from their own place': 0, 'end of the runtime half': 0, 'constants without a name that moved': 0, 'users of them': 0}, []
    inside = [e for e in other if len(e) == 4 and re.fullmatch('([0-9a-f]{2}){1,4}', e[2]) and e[0] not in TO]
    lo = hi = moved = None
    if inside:
        require(len({e[0] for e in inside}) == 1, f'constants in several places: {inside[:4]}')
        home = inside[0][0]
        a, uses = at[0][home], [old.word(at[0][e[0]] + e[1]) for e in other if e[2:] == [home, home]]
        first, lo, hi = a + min(e[1] for e in inside), min(uses), next(s for s in old.starts if s > a)
        data = old.part(lo, hi - lo).rstrip(b'\0')
        require(first <= lo < first + 16 and not any(old.part(first, lo - first)) and len(data) >= 16 and new.raw.count(data) == 1 and
                not any(new.part(new.base + new.raw.index(data) + len(data), hi - lo - len(data))), 'the constants without a name are not there in one piece')
        moved = new.base + new.raw.index(data) - lo
    for entry in other:
        x, y = (where[entry[0]] + entry[1] for where in at)
        was, now = old.word(x), new.word(y)
        a, b = (where.get(TO.get(entry[0])) for where in at)
        if a and entry[1] == 0 and (was + x - a) & 0xffffffff == (now + y - b) & 0xffffffff:
            count['distances from their own place'] += 1
        elif was - at[0]['__efi_runtime_stop'] == now - at[1]['__efi_runtime_stop'] == 4095:
            count['end of the runtime half'] += 1
        elif entry in inside:
            count['constants without a name that moved'] += 1
        elif lo and lo <= was < hi and now == was + moved:
            count['users of them'] += 1
        else:
            left.append([*entry, hex(was), hex(now)])
    return count, left


# ---- made wrong on purpose ----

WRONG = {
    'the publisher still wants a touch chip': ('publisher', 'return tegra_get_chip() == CHIPID_TEGRA124;',
                                               'extern struct { void *a[3]; unsigned b[2]; unsigned char sealed, off; } mocha_touch_hw;\n\treturn tegra_get_chip() == CHIPID_TEGRA124 && mocha_touch_hw.sealed;'),
    'the publisher takes any processor': ('publisher', 'return tegra_get_chip() == CHIPID_TEGRA124;', 'return true;'),
    'the publisher takes any board': ('publisher', 'strcmp(model, "Xiaomi Mi Pad A0101")', '!*model'),
    'the decoder stops the start by waiting for ever': ('decoder', 'for (i = 0; i < 8; ++i) mocha_touch_boot_delay_ms(1000);', 'for (i = 0; ; ++i) mocha_touch_boot_delay_ms(1000);'),
    'the decoder says that it found a chip where none is': ('decoder', 'if (have_syn + have_mxt != 1) return not_recognised();', 'if (have_syn + have_mxt != 1) return not_recognised() + 1;'),
}
WRONG_FOR_CHIPS = {
    'nothing is asked again': ('#define TRIES 10', '#define TRIES 1'),
    'the number of tries is one short': ('#define TRIES 10', '#define TRIES 9'),
    'one round only': ('#define ROUNDS 3', '#define ROUNDS 1'),
    'a chip that has not answered yet is never asked again': ('(!n->answers && !patient)', '!n->answers'),
    'a fault of the bus is taken for a missing answer': ('ret != -ENXIO || (!n', '(!n'),
    'a chip without firmware is taken': ('if (status & 0x40)\n', 'if (status & 0x20)\n'),
    'the maker decides': ('note[SYN].maker = buf[0];', 'note[SYN].maker = buf[0];\n\t\tif (buf[0] != 1) return 0;'),
    'a status code decides': ('if (status & 0x40)\n', 'if ((status & 0x40) || (status & 15) > 1)\n'),
    'it waits too short for the check of the firmware': ('#define STATUS_WAIT_MS 1000', '#define STATUS_WAIT_MS 100'),
    'limits are read from a chip that has none': ('if (q5[2] & 1) {', 'if (1) {'),
    'all bits of control 28 are wanted': ('0xff, 0xff, 0x1f, &now)', '0xff, 0xff, 0xff, &now)'),
    'after a reset the chip is asked for what it does not do': ('if (now != 0xff) d->f12_ctrl28 = 0;', ''),
    'the variant decides': ('MXT_VARIANT;\n\tif (!info[6]', 'MXT_VARIANT;\n\telse return 0;\n\tif (!info[6]'),
    'the count is read from a wrong place': ('if (d->t44 + 1 != d->t5) d->t44 = 0;', ''),
    'the sum over the objects is not looked at': (' || !crc ||\n\t    crc != ', ' || crc == 1 + '),
    'no time for a photo': ('for (i = 0; i < 8; ++i) mocha_touch_boot_delay_ms(1000);', ''),
    'a code from the chip stops the reading': ('(status[0] & 0x0f) >= 6) return -1;', '(status[0] & 0x0f) > 1) return -1;'),
}


def wrong(work, base, kept, name):
    part, a, b = WRONG[name]
    place = work / ('wrong-' + hashlib.sha256(name.encode()).hexdigest()[:8])
    objs = compile_ours(place, kept, OURS, {part: [(a, b)]})
    try:
        linked = check.Linked(link_with(place / 'link', base, objs), kept, d4)
        check.without_touch(linked)
        check.decoder(linked)
    except check.Failure as failure:
        return str(failure).splitlines()[0][:140]
    raise SystemExit(f'not noticed: {name}')


def simulated(place):
    return check.chips(place, HERE, ROOT, WRONG_FOR_CHIPS)


LIMITS = [
    'Nothing here has run on the tablet, and no chip but the 1664T has ever been tried on a real one.',
    'Which of the old conditions the reported tablet did not meet is not known: there is no photo and no record from it.',
    'The chips are models made from the register accesses of Xiaomi\'s driver. A real S7040 may differ in ways that nobody here has seen.',
    'A chip that waits for its firmware is not written: it is only named on the screen.',
    'Without a touch chip the touch keys and the touch screen do not work in Windows; a USB mouse is needed.',
]


def rest(work, base, kept):
    again = compile_ours(work / 'as-before', kept, OLD)
    for name, obj in again.items():
        require(sha(obj) == sha(base['objs'][name]), f'the {name} before, compiled here, is not the object in the link')
    objs = compile_ours(work / 'ours', kept, OURS)
    for name in ('decoder', 'packet'):
        now, before = wanted_at_runtime(objs[name]), wanted_at_runtime(base['objs'][name])
        require(before and now <= before, f'the {name} asks for something new at runtime: {now - before}')
    place = link_with(work / 'link', base, objs)
    raw, elf = (place / 'firmware.bin').read_bytes(), (place / 'firmware.elf').read_bytes()
    nm = logo.names_of(place / 'firmware.elf')
    skip = logo.own(base['objs']['decoder']) | logo.own(objs['decoder']) | {'winprobe_install_acpi', 'mt_transfer'}
    old, new = wd.Image(base['raw'], base['elf'], (BEFORE / 'firmware.nm').read_text()), wd.Image(raw, elf, nm)
    count, other = logo.compare(old, new, skip)
    more, other = explained(old, new, other)
    count.update(more)
    require(other == [], f'words that differ outside: {len(other)}, {other[:8]}')
    with ProcessPoolExecutor(6, get_context('fork')) as pool:            # no other thread may run while processes are made
        chips = pool.submit(simulated, work / 'chips')
        few = {k: kept[k] for k in ('tree', 'img', 'dt')}
        found = {n: pool.submit(wrong, work, base, few, n) for n in WRONG}
        chips, found = chips.result(), {n: f.result() for n, f in found.items()}
    image, before = check.Linked(place, kept, d4), check.Linked(base['place'], kept, d4)
    without, decoder = check.without_touch(image), check.decoder(image)
    require(check.refused_before(before), 'the firmware before did start without touch')
    scenarios = check.scenarios(before, image, wd)
    return dict(raw=raw, nm=nm, count=count, objs={n: [sha(base['objs'][n]), sha(o)] for n, o in objs.items()},
                chips=chips, without=without, decoder=decoder, scenarios=scenarios, noticed=found)


def build(work):
    base, kept = link_of_logo(work)
    got = rest(work, base, kept)
    files = {'firmware.bin': got['raw'], 'firmware.nm': got['nm'].encode(), 'board-touch.dtb': (BEFORE / 'board-touch.dtb').read_bytes()}
    result = dict(
        schema='mocha-touch-any/1',
        status='Host link and emulation only. No boot image was packed by this script; nothing ran on a device; no card was read or written.',
        sources={str((HERE / n).relative_to(ROOT)): sha(HERE / n) for n in SOURCES}, pinned={str(p.relative_to(ROOT)): d for p, d in PINNED.items()},
        link=dict(raw_sha256=hashlib.sha256(got['raw']).hexdigest(), raw_bytes=len(got['raw']), bytes_before=(BEFORE / 'firmware.bin').stat().st_size,
                  objects_before_and_now=got['objs'], compared=got['count']),
        simulated_chips=got['chips'], publisher=dict(all_scenarios_as_before=got['scenarios'], touch_and_board=got['without']), decoder_on_the_image=got['decoder'],
        made_wrong_on_purpose=got['noticed'], limits=LIMITS, outputs={n: hashlib.sha256(d).hexdigest() for n, d in sorted(files.items())})
    return result, files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    args = ap.parse_args()
    if args.write:
        require(not RECEIPT.exists() and not os.path.lexists(OUT), 'receipt.json or the output directory exists')
    with tempfile.TemporaryDirectory(prefix='mocha-touch-any-', dir='/var/tmp') as tmp, contextlib.redirect_stdout(sys.stderr):
        result, files = build(Path(tmp))
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        require(OUT.is_dir() and {p.name: p.read_bytes() for p in OUT.iterdir()} == files, 'output directory differs')
        print('OK: only the three touch parts differ; the tables come without a touch chip too; %d faults made on purpose are noticed; raw %s'
              % (len(result['made_wrong_on_purpose']) + len(result['simulated_chips']['made_wrong_on_purpose']), result['link']['raw_sha256'][:16]))
    elif args.write:
        OUT.mkdir()
        for name, data in files.items():
            (OUT / name).open('xb').write(data)
        RECEIPT.open('x').write(text)
        print('wrote', RECEIPT, 'and', OUT)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
