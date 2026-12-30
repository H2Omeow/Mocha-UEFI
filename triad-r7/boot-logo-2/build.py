#!/usr/bin/python3 -B
"""Link the firmware of ../wifi-desk4 with another boot logo, and check it on this computer.

Until now the firmware kept a picture of the Windows logo and showed it before every program that it started from the card,
whatever that was. The next system also got it in an ACPI table (BGRT), and Linux shows what is in there.

What changes in the link, and nothing else: boot_logo.o. It reads the version resource of the loaded program. Microsoft's boot
manager gets the logo, on the screen and in the table; every other program gets a clear screen, the text console and the
tables as they were. The logo is drawn by a few lines of code; the picture out of Windows is no longer in the firmware.

Checked, on the linked image in a processor emulator:
  * the link with the old object is byte for byte the firmware of ../wifi-desk4
  * with the new one every word outside this object is still there, equal or an address or branch that moved with its target
  * the start of the boot manager of 15035 (two files): logo on the screen, the same in the table, almost the old picture
  * the start of other programs, made up and from this computer: no picture, no table, the console where it was
  * broken headers and resources: not Windows, and nothing outside the loaded program is read
  * changes made wrong on purpose are noticed

  build.py               print the receipt
  build.py --write       write receipt.json and the output directory (both must not exist)
  build.py --verify      rebuild and compare with both

Host only. No boot image is packed here; nothing runs on a device; no card is read or written.
"""
import argparse, contextlib, hashlib, importlib.util, json, os, sys, tempfile
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
WIFI = TRIAD / 'wifi-desk4'
BEFORE = ROOT / 'build/windows-triad-r7/ap-desk4-wifi-1'
OUT = ROOT / 'build/windows-triad-r7/ap-desk4-logo-2'
RECEIPT = HERE / 'receipt.json'
SOURCES = ('build.py', 'check.py', 'boot_logo.c', 'boot_logo.h')
PINNED = {
    WIFI / 'build.py': '87ee8d370d26b2de764333f0dd9f4505ca3bf0beb64799f02c332e52da991f31', WIFI / 'emulate.py': 'c94f61e35116c064fe1a7206293fb5b8e3d3368814a5877599c453bc547527f7', WIFI / 'receipt.json': '91b8085ea807877ec07782153e1c9ce16153bf0ce222a8b375f20f547cdde2fb',
    BEFORE / 'firmware.bin': '82659802dd1626f8039ea7be1f9894125fa52a0fb61b4543a8aaa1eadd1fcbc3', BEFORE / 'firmware.nm': 'a8b7c1fba5fcfbb4ccc1a28f554d6af22269f8bc99946b8a6bc3148c8e701eec', BEFORE / 'board-touch.dtb': '319a56983e1e3a3f7d1847f199becb19c38a8e78bbfda9d8d620032c69949063',
}


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


for _p, _d in PINNED.items():
    if sha(_p) != _d:
        raise SystemExit(f'FAIL: pinned file changed: {_p}')
wd = load('mocha_wifi_desk4_for_logo', WIFI / 'build.py')
check = load('mocha_logo_check', HERE / 'check.py')
fw, require = wd.fw, wd.require


class Linked(Exception):
    pass


def link_of_wifi(work):
    """The older scripts up to their link: its inputs and options."""
    got, link = {}, fw.link

    def seen(folder, inputs, name, wraps):
        out = link(folder, inputs, name, wraps)
        if name == 'desk4' and wd.REAL in wraps:
            got.update(inputs=list(inputs), wraps=tuple(wraps), raw=(folder / 'desk4.bin').read_bytes(), elf=(folder / 'desk4.elf').read_bytes())
            raise Linked
        return out
    fw.link = seen
    try:
        wd.build(work)
    except Linked:
        pass
    else:
        require(False, 'no link')
    finally:
        fw.link = link
    require(got['raw'] == (BEFORE / 'firmware.bin').read_bytes(), 'this is not the firmware of ../wifi-desk4')
    old = [x for x in got['inputs'] if x.endswith('/boot_logo.o')]
    require(len(old) == 1, 'the logo in the link')
    return dict(got, old=old[0])


def compile_logo(place, changes=()):
    place.mkdir()
    text = (HERE / 'boot_logo.c').read_text()
    for a, b in changes:
        require(text.count(a) == 1, f'{text.count(a)} times {a!r}')
        text = text.replace(a, b)
    (place / 'boot_logo.c').write_text(text)
    (place / 'boot_logo.h').write_bytes((HERE / 'boot_logo.h').read_bytes())
    fw.compile_object('common/.main.o.cmd', place / 'boot_logo.c', place / 'boot_logo.o', ('-DMOCHA_WRAP_WINDOWS_DISPATCH', '-Werror'))
    return place / 'boot_logo.o'


def link_with(place, base, obj):
    fw.link(place, [str(obj) if x == base['old'] else x for x in base['inputs']], 'firmware', base['wraps'])
    return place


def names_of(elf):
    return fw.run([fw.USR / 'bin/arm-linux-gnueabihf-nm', '-n', '--defined-only', elf])


def own(obj):
    """Names that belong to a logo object: functions, tables, strings."""
    return {f[2] for f in (x.split() for x in names_of(obj).splitlines()) if len(f) == 3 and not f[2].startswith('$')}


ENDS = {'_image_copy_end_ofs': '__image_copy_end', '_rel_dyn_start_ofs': '__rel_dyn_start', '_rel_dyn_end_ofs': '__rel_dyn_end'}


def compare(old, new, skip):
    """../wifi-desk4's comparison of two images, without the names in skip. Every other word must be found again."""
    at = [{n[0]: a for a, names in image.names.items() for n in names if n[0] in ENDS.values()} for image in (old, new)]
    where = {n: a for a, names in new.names.items() for n in names}
    same = lambda x, y: x == y or x[0] in skip and y[0] in skip
    count, other = {}, []
    add = lambda what: count.__setitem__(what, count.get(what, 0) + 1)
    require([s[:2] for s in old.sections] == [s[:2] for s in new.sections], 'sections')
    for section, kind, lo, hi in old.sections:
        if kind == 9:
            continue
        inside = [a for a in old.starts if lo <= a < hi]
        for a, stop in zip(inside, [*inside[1:], hi]):
            name = old.names[a][0]
            if name[0] in skip:
                continue
            require(name in where, f'{name} is gone')
            b = where[name]
            add('symbols')
            for x, y in zip(range(a, stop, 4), range(b, b + stop - a, 4)):
                size = min(4, stop - x)
                if (x in old.addresses) != (y in new.addresses):
                    other.append([name[0], x - a, 'relocation'])
                elif x in old.addresses:
                    if same(old.place(old.word(x)), new.place(new.word(y))):
                        add('addresses that moved')
                    else:
                        other.append([name[0], x - a, old.place(old.word(x))[0], new.place(new.word(y))[0]])
                elif old.part(x, size) == new.part(y, size):
                    add('words equal')
                elif name[0] in ENDS and new.word(y) - old.word(x) == at[1][ENDS[name[0]]] - at[0][ENDS[name[0]]]:
                    add('lengths of the firmware')
                elif size == 4 and old.word(x) >> 24 == new.word(y) >> 24 and old.target(x):
                    if same(old.target(x), new.target(y)):
                        add('branches that moved')
                    else:
                        other.append([name[0], x - a, old.target(x)[0], new.target(y)[0]])
                else:
                    other.append([name[0], x - a, old.part(x, size).hex(), new.part(y, size).hex()])
    return count, other


WRONG = {
    'every program is taken for Windows': ('if (!starts_windows(handle)) {', 'if (starts_windows(handle) && !handle) {'),
    'one of the two strings is enough': ('u"Microsoft Corporation") &&', 'u"Microsoft Corporation") ||'),
    'the resources may end behind the program': (' || resources->Size > size - at)', ')'),
    'the header may lie behind the program': (' || at > size || size - at < sizeof(*nt))', ')'),
    'a string may end behind the resources': ('next < size && size - next >= value_size && ', ''),
    'the size of the program is not looked at': (' || image->image_size < sizeof(IMAGE_DOS_HEADER))', ')'),
    'the text console is taken from every program': ('EFI_CALL(efi_con_out.clear_screen(&efi_con_out));', 'route_console(stdout, "serial");'),
    'the slope of the logo is wrong': ('(s32)col * 9385', '(s32)col * 9300'),
    'the gap of the logo is wrong': ('col >= 119 && col < 126', 'col >= 118 && col < 125'),
}


def wrong(work, base, name):
    place = compile_logo(work / ('wrong-' + hashlib.sha256(name.encode()).hexdigest()[:8]), [WRONG[name]]).parent
    link_with(place, base, place / 'boot_logo.o')
    try:
        check.everything(wd.em.hc, place / 'firmware.bin', wd.em.hc.board.syms(place / 'firmware.elf'))
    except check.Failure as failure:
        return str(failure).splitlines()[0][:110]
    raise SystemExit(f'not noticed: {name}')


LIMITS = [
    'Nothing here has run on the tablet.',
    'Windows is told apart by two strings in the version resource of the boot manager. A program that carries the same two strings gets the logo.',
    'If another loader is started first and starts Windows itself, the firmware shows no logo.',
    'If the boot manager of Windows starts another system, that system finds the logo in its tables.',
    'Only the start of a program is modelled. What Linux or Windows make of the tables is not checked here.',
]


def rest(work, base):
    obj = compile_logo(work / 'ours')
    place = link_with(obj.parent, base, obj)
    raw, elf = (place / 'firmware.bin').read_bytes(), (place / 'firmware.elf').read_bytes()
    nm = names_of(place / 'firmware.elf')
    skip = own(base['old']) | own(obj)
    old, new = wd.Image(base['raw'], base['elf'], (BEFORE / 'firmware.nm').read_text()), wd.Image(raw, elf, nm)
    count, other = compare(old, new, skip)
    picture = check.OLD.read_bytes()
    line = picture[54 + 848 * 200:54 + 848 * 201]
    require(picture in base['raw'] and line in base['raw'] and line not in raw, 'the old picture')
    symbols = wd.em.hc.board.syms(place / 'firmware.elf')
    result = check.everything(wd.em.hc, place / 'firmware.bin', symbols)
    with ProcessPoolExecutor(4, get_context('fork')) as pool:
        noticed = dict(zip(WRONG, pool.map(wrong, [work] * len(WRONG), [base] * len(WRONG), WRONG)))
    return dict(raw=raw, nm=nm, count=count, other=other, result=result, noticed=noticed, old_object=sha(base['old']), new_object=sha(obj))


def build(work):
    got = rest(work, link_of_wifi(work))
    require(got['other'] == [], f"words that differ outside the logo: {len(got['other'])}, {got['other'][:8]}")
    files = {'firmware.bin': got['raw'], 'firmware.nm': got['nm'].encode(), 'board-touch.dtb': (BEFORE / 'board-touch.dtb').read_bytes()}
    result = dict(
        schema='mocha-boot-logo/2',
        status='Host link and emulation only. No boot image was packed by this script; nothing ran on a device; no card was read or written.',
        sources={str((HERE / n).relative_to(ROOT)): sha(HERE / n) for n in SOURCES}, pinned={str(p.relative_to(ROOT)): d for p, d in PINNED.items()},
        link=dict(raw_sha256=hashlib.sha256(got['raw']).hexdigest(), raw_bytes=len(got['raw']), bytes_before=(BEFORE / 'firmware.bin').stat().st_size,
                  replaced='boot_logo.o', object_before=got['old_object'], object_now=got['new_object'], compared=got['count'],
                  the_picture_out_of_windows_is_gone=True),
        starts=got['result'], made_wrong_on_purpose=got['noticed'], limits=LIMITS, outputs={n: hashlib.sha256(d).hexdigest() for n, d in sorted(files.items())})
    return result, files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--write', action='store_true')
    args = ap.parse_args()
    if args.write:
        require(not RECEIPT.exists() and not os.path.lexists(OUT), 'receipt.json or the output directory exists')
    with tempfile.TemporaryDirectory(prefix='mocha-logo2-', dir='/var/tmp') as tmp, contextlib.redirect_stdout(sys.stderr):
        result, files = build(Path(tmp))
    text = json.dumps(result, indent=2) + '\n'
    if args.verify:
        require(RECEIPT.is_file() and RECEIPT.read_text() == text, 'receipt.json differs')
        require(OUT.is_dir() and {p.name: p.read_bytes() for p in OUT.iterdir()} == files, 'output directory differs')
        starts = result['starts']
        print('OK: only the logo object differs; %d Windows starts with the logo, %d other programs and %d broken ones without; %d faults made on purpose are '
              'noticed; raw %s' % (len(starts['windows']), len(starts['others']), len(starts['damaged']), len(result['made_wrong_on_purpose']), result['link']['raw_sha256'][:16]))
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
