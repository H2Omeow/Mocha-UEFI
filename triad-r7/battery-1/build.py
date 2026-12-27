#!/usr/bin/python3 -B
"""Build MochaTouchVhf.sys with the battery of the tablet. Host only: signs nothing, writes no card.

The touch driver with the keys (../keys-2) stays as it is, its receipt and the card pin it. Its patched sources are copied, battery.patch
goes on top and src/ is added. The same copy without the two must give exactly the driver of keys-2, so nothing else can be the difference.

--write puts the driver in build/windows-triad-r7/battery-1 and creates receipt.json, once each.
--verify builds again and compares with both.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KEYS = HERE.parent / 'keys-2'


def load(name, path):
    """Both folders have a build.py."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = sys.modules[name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


keys = load('mocha_keys_2_build', KEYS / 'build.py')
need, sha, lines, win, wdk, STEM = keys.need, keys.sha, keys.lines, keys.win, keys.wdk, keys.STEM

OUT = ROOT / 'build/windows-triad-r7/battery-1'
RECEIPT = HERE / 'receipt.json'
PATCH = HERE / 'battery.patch'
DEF = HERE / 'battc.def'
SRC = sorted((HERE / 'src').iterdir())
MORE = ['battery/bus2.c', 'battery/level.c', 'battery/batdev.c']
KEYS_2 = '8b2ee667298d203bd3f6ef4d28849ff9d815f1ba094eac0275377749ee27ccf7'     # unsigned driver of ../keys-2, on the card since 2026-12-26 13:49
IMPORTS = {'ntoskrnl.exe', 'wdfldr.sys', 'hal.dll', 'battc.sys'}


def tree(root, change=None):
    """A copy of all sources. change: one more edit, for a test without one of the parts."""
    keys.tree(root)
    was = {p: sha(p.read_bytes()) for p in root.rglob('*') if p.is_file()}
    subprocess.run(['git', 'apply', '--whitespace=error', PATCH], cwd=root, check=True)
    differ = [str(p.relative_to(root)) for p, h in was.items() if sha(p.read_bytes()) != h]
    need(differ == ['touch/vhf/driver.c'], f'the patch changed {differ}')
    (root / 'battery').mkdir()
    for p in SRC: shutil.copyfile(p, root / 'battery' / p.name)
    if change: change(root)
    return root


class Compiler(keys.Compiler):
    def battery(self, root, name, base=None):
        """As driver() of keys-2, with the sources of the battery and battc.sys. Gives the image, the map and what the compiler complained about.
        base: a folder of an earlier build and the only sources that are different now."""
        out = self.work / name
        out.mkdir()
        sources = {**{n: [] for n in keys.FIRST}, **keys.MORE, **{n: [] for n in MORE}}
        extra = ['/I' + win(root / 'keys'), '/I' + win(root / 'touch-platform'), '/I' + win(root / 'battery')]

        def one(item):
            source, defines = item
            obj = out / (Path(source).stem + '.obj')
            if base and source not in base[1]: return base[0] / obj.name, []
            text = self.run([self.cl, *self.flags, '/W4', '/wd4100', '/wd4201', '/wd4214', '/wd4115', '/wd4204', '/wd4244', '/wd4057', *extra,
                             *['/D' + d for d in defines], '/Fo' + win(obj), win(root / source)], 100, cwd=out)
            return obj, [l for l in text.splitlines() if 'warning' in l and root.name in l]
        with ThreadPoolExecutor(4) as pool: done = list(pool.map(one, sources.items()))
        image, mapping, library = out / (STEM + '.sys'), out / (STEM + '.map'), out / 'battc.lib'
        self.run([self.linker, '/lib', '/nologo', '/machine:arm', '/def:' + win(DEF), '/out:' + win(library)], 60, cwd=out)
        self.run([self.linker, '/nologo', '/machine:arm', '/driver', '/subsystem:native,10.00', '/entry:FxDriverEntry', '/nodefaultlib', '/Brepro',
                  '/opt:noref', '/dynamicbase', '/nxcompat', '/guard:cf', '/integritycheck', '/out:' + win(image), '/map:' + win(mapping),
                  *[win(o) for o, _ in done], win(library), *['/libpath:' + win(p) for p in self.libraries], 'ntoskrnl.lib', 'hal.lib', 'wmilib.lib', 'vhfkm.lib',
                  'wdfdriverentry.lib', 'wdfldr.lib', 'bufferoverflowfastfailk.lib', 'libcntpr.lib', 'cfg_support_v1.lib'], 60, cwd=out)
        return image, mapping, [w for _, ws in done for w in ws]


def build(work, prefix=None):
    keys.inputs()
    with Compiler(work, prefix) as c, ThreadPoolExecutor(2) as pool:
        old = pool.submit(lambda: c.driver(keys.tree(work / 'tree-old'), 'old'))
        new = pool.submit(lambda: c.battery(tree(work / 'tree-new'), 'new'))
        (before, _, _), (image, mapping, warnings) = old.result(), new.result()
    need(sha(before.read_bytes()) == KEYS_2, 'without the battery this is not the driver of keys-2: ' + sha(before.read_bytes()))
    need(not warnings, '\n'.join(warnings))
    imports = wdk.inspect_image(image)
    need(imports == IMPORTS, f'imports {imports}')
    data = image.read_bytes()
    receipt = dict(label='离线', what='unsigned touch driver with the keys and the battery', signed=False, on_card=False, on_board=False,
                   files={image.name: dict(sha256=sha(data), bytes=len(data), without_the_battery_sha256=KEYS_2), mapping.name: dict(sorted_lines_sha256=sha('\n'.join(lines(mapping)).encode()))},
                   patch_sha256=sha(PATCH.read_bytes()), battc_def_sha256=sha(DEF.read_bytes()), src_sha256={p.name: sha(p.read_bytes()) for p in SRC},
                   keys_2=dict(patch_sha256=sha(keys.PATCH.read_bytes()), src_sha256={p.name: sha(p.read_bytes()) for p in keys.SRC}, build_py_sha256=sha((KEYS / 'build.py').read_bytes())),
                   unchanged_sources_sha256={n: sha((ROOT / n).read_bytes()) for n in keys.FIRST + list(keys.MORE)[:2] + keys.HEADERS_USED},
                   build_py_sha256=sha(Path(__file__).read_bytes()))
    return [image, mapping], receipt


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    mode.add_argument('--try', dest='attempt', type=Path, metavar='FOLDER', help='build into this folder, no receipt')
    ap.add_argument('--prefix', type=Path, help='wine prefix to use again; creating one takes most of the time')
    args = ap.parse_args()
    if args.write: need(not OUT.exists() and not RECEIPT.exists(), 'output or receipt exists already')
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-battery-1-') as tmp:
        files, receipt = build(Path(tmp), args.prefix)
        if args.verify:
            need(json.loads(RECEIPT.read_text()) == receipt, 'receipt.json differs from this build')
            need((OUT / files[0].name).read_bytes() == files[0].read_bytes() and lines(OUT / files[1].name) == lines(files[1]), 'the files differ from this build')
        else:
            out = args.attempt or OUT
            out.mkdir(parents=True, exist_ok=bool(args.attempt))
            for p in files: shutil.copyfile(p, out / p.name)
            if args.write: RECEIPT.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
    print(STEM + '.sys', receipt['files'][STEM + '.sys']['sha256'], receipt['files'][STEM + '.sys']['bytes'], 'bytes')
    print('OK')


if __name__ == '__main__':
    main()
