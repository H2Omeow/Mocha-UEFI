#!/usr/bin/python3 -B
"""Build MochaTouchVhf.sys with the plug of the tablet (5 V for devices, more current from chargers), and the ACPI table of its USB port. Host only:
signs nothing, writes no card.

The driver with the battery (../battery-1) stays as it is, its receipt and the card pin it. Its patched sources are copied, usb.patch goes on top and
src/ is added. The same copy without the two must give exactly the driver of battery-1, so nothing else can be the difference.

--write puts both files in build/windows-triad-r7/usb-otg-1 and creates receipt.json, once each.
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
BATTERY = HERE.parent / 'battery-1'


def load(name, path):
    """The folders all have a build.py."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = sys.modules[name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


battery = load('mocha_battery_1_build', BATTERY / 'build.py')
need, sha, lines, win, wdk, STEM = battery.need, battery.sha, battery.lines, battery.win, battery.wdk, battery.STEM

OUT = ROOT / 'build/windows-triad-r7/usb-otg-1'
RECEIPT = HERE / 'receipt.json'
PATCH = HERE / 'usb.patch'
ASL = HERE / 'USB1.asl'
IASL = ROOT / '.deps/acpica/usr/bin/iasl'
SRC = sorted((HERE / 'src').iterdir())
MORE = ['usb/supply.c', 'usb/pmic.c', 'usb/port.c', 'usb/usbdev.c']
CHANGED = ['battery/bus2.c', 'battery/bus2.h', 'touch/vhf/driver.c']
BATTERY_1 = '81abe383729fac3a9d90a25c428a453cb20b7fc09e8a3576011bd000889f44cc'      # unsigned driver of ../battery-1, on the card since 2026-12-26 23:47


def tree(root, change=None):
    """A copy of all sources. change: one more edit, for a test without one of the parts."""
    battery.tree(root)
    was = {p: sha(p.read_bytes()) for p in root.rglob('*') if p.is_file()}
    subprocess.run(['git', 'apply', '--whitespace=error', PATCH], cwd=root, check=True)
    differ = sorted(str(p.relative_to(root)) for p, h in was.items() if sha(p.read_bytes()) != h)
    need(differ == CHANGED, f'the patch changed {differ}')
    (root / 'usb').mkdir()
    for p in SRC: shutil.copyfile(p, root / 'usb' / p.name)
    if change: change(root)
    return root


class Compiler(battery.Compiler):
    def plug(self, root, name, base=None):
        """As battery() of battery-1, with four sources more. base: a folder of an earlier build and the only sources that are different now."""
        again = load(f'mocha_battery_1_{name}', BATTERY / 'build.py')       # a copy of its own, because battery() takes the list from the module
        again.MORE = again.MORE + MORE
        c = again.Compiler(self.work, self.env['WINEPREFIX'])
        c.flags += ['/I' + win(root / 'usb')]
        return c.battery(root, name, base)


def table(work):
    """The ACPI table. iasl must have nothing to say about it."""
    shutil.copyfile(ASL, work / 'USB1.asl')
    r = subprocess.run([IASL, '-p', 'USB1', 'USB1.asl'], cwd=work, capture_output=True, text=True, timeout=30)
    need(not r.returncode and ' 0 Errors, 0 Warnings' in r.stdout + r.stderr, r.stdout + r.stderr)
    return work / 'USB1.aml'


def build(work, prefix=None):
    battery.keys.inputs()
    aml = table(work)
    with Compiler(work, prefix) as c, ThreadPoolExecutor(2) as pool:
        before = pool.submit(lambda: c.battery(battery.tree(work / 'tree-old'), 'old'))
        after = pool.submit(lambda: c.plug(tree(work / 'tree-new'), 'new'))
        (old, _, _), (image, mapping, warnings) = before.result(), after.result()
    need(sha(old.read_bytes()) == BATTERY_1, 'without the plug this is not the driver of battery-1: ' + sha(old.read_bytes()))
    need(not warnings, '\n'.join(warnings))
    imports = wdk.inspect_image(image)
    need(imports == battery.IMPORTS, f'imports {imports}')
    data = image.read_bytes()
    receipt = dict(label='离线', what='unsigned touch driver with the keys, the battery and the plug; the ACPI table of the USB port', signed=False, on_card=False, on_board=False,
                   files={image.name: dict(sha256=sha(data), bytes=len(data), without_the_plug_sha256=BATTERY_1), mapping.name: dict(sorted_lines_sha256=sha('\n'.join(lines(mapping)).encode())),
                          aml.name: dict(sha256=sha(aml.read_bytes()), bytes=aml.stat().st_size)},
                   patch_sha256=sha(PATCH.read_bytes()), asl_sha256=sha(ASL.read_bytes()), src_sha256={p.name: sha(p.read_bytes()) for p in SRC},
                   battery_1=dict(patch_sha256=sha(battery.PATCH.read_bytes()), battc_def_sha256=sha(battery.DEF.read_bytes()), src_sha256={p.name: sha(p.read_bytes()) for p in battery.SRC}, build_py_sha256=sha((BATTERY / 'build.py').read_bytes())),
                   build_py_sha256=sha(Path(__file__).read_bytes()))
    return [image, mapping, aml], receipt


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    mode.add_argument('--try', dest='attempt', type=Path, metavar='FOLDER', help='build into this folder, no receipt')
    ap.add_argument('--prefix', type=Path, help='wine prefix to use again; creating one takes most of the time')
    args = ap.parse_args()
    if args.write: need(not OUT.exists() and not RECEIPT.exists(), 'output or receipt exists already')
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-usb-otg-1-') as tmp:
        files, receipt = build(Path(tmp), args.prefix)
        if args.verify:
            need(json.loads(RECEIPT.read_text()) == receipt, 'receipt.json differs from this build')
            for p in files: need(lines(OUT / p.name) == lines(p) if p.suffix == '.map' else (OUT / p.name).read_bytes() == p.read_bytes(), f'{p.name} differs from this build')
        else:
            out = args.attempt or OUT
            out.mkdir(parents=True, exist_ok=bool(args.attempt))
            for p in files: shutil.copyfile(p, out / p.name)
            if args.write: RECEIPT.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
    for name in (STEM + '.sys', 'USB1.aml'): print(name, receipt['files'][name]['sha256'], receipt['files'][name]['bytes'], 'bytes')
    print('OK')


if __name__ == '__main__':
    main()
