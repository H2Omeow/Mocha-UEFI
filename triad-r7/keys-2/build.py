#!/usr/bin/python3 -B
"""Build MochaTouchVhf.sys with the keys of the tablet and the lights of the touch keys. Host only: signs nothing, writes no card.

touch/, touch-win32/ and touch-platform/ stay as they are, the firmware builds pin them. touch.patch is applied to a temporary copy, and
src/ is added. The same copy without the patch and without src/ must give exactly the unsigned driver of release 0.2.1.0, so nothing
else can be the difference. The INF file stays that of the release.

--write puts the driver in build/windows-triad-r7/keys-2 and creates receipt.json, once each.
--verify builds again and compares with both.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / 'touch-platform'), str(ROOT / 'touch/vhf')]
import verify_wdk as wdk
from stage_kmdf import CACHE, HEADERS, LIBRARIES

STEM = 'MochaTouchVhf'
OUT = ROOT / 'build/windows-triad-r7/keys-2'
RECEIPT = HERE / 'receipt.json'
PATCH = HERE / 'touch.patch'
OLD = '13a598d91d4dfe619a8764929d3c0c848390f5fc3e0f34d7ae9a07d14669691e'        # unsigned driver of release 0.2.1.0
KEYS_1 = '583b8e26b8d1d5c66eb633ea97a45f2dee15af9cfff11f4877d24e8e4944b936'     # that of ../keys-1, which has run on the tablet
CLIENT = 'adba3c41dd120ddd193e60054b629c7a065de2e62ec9276f5d912788fabcc8c5'     # KMDF 1.21 manifest, as in touch/vhf/build.py
FIRST = ['touch/vhf/driver.c', 'touch/vhf/report.c', 'touch/vhf/poll.c', 'touch-win32/contact.c']      # the order of touch/vhf/build.py
MORE = {'touch/mocha_touch_decoder.c': ['MOCHA_TOUCH_HOST', 'MOCHA_TOUCH_WINDOWS'], 'touch-platform/mocha_touch_packet.c': ['MOCHA_TOUCH_HOST_TEST'],
        'keys/keys.c': [], 'keys/chip.c': [], 'keys/board.c': [], 'keys/keydev.c': []}
HEADERS_USED = ['touch/vhf/poll.h', 'touch/vhf/report.h', 'touch/vhf/diagnostics.h', 'touch-win32/contact.h', 'touch-platform/mocha_touch_hw.h',
                'touch-platform/mocha_touch_platform.h']
CHANGED = ['touch-platform/mocha_touch_packet.c', 'touch/mocha_touch_decoder.c', 'touch/vhf/driver.c']
SRC = sorted((HERE / 'src').iterdir())


def need(condition, message):
    if not condition: raise SystemExit(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def lines(path):
    """The linker writes symbols that share an address in no fixed order."""
    return sorted(path.read_text().splitlines())


def win(path):
    return 'Z:' + str(path).replace('/', chr(92))


def tree(root, patched=True, change=None):
    """A copy of the sources. change: one more edit, for a test without one of the parts."""
    for name in FIRST + [m for m in MORE if not m.startswith('keys/')] + HEADERS_USED:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, root / name)
    if patched:
        was = {n: sha((root / n).read_bytes()) for n in FIRST + list(MORE)[:2] + HEADERS_USED}
        subprocess.run(['git', 'apply', '--whitespace=error', PATCH], cwd=root, check=True)
        differ = sorted(n for n, h in was.items() if sha((root / n).read_bytes()) != h)
        need(differ == CHANGED, f'the patch changed {differ}')
        (root / 'keys').mkdir()
        for p in SRC: shutil.copyfile(p, root / 'keys' / p.name)
    if change: change(root)
    return root


class Compiler:
    """cl and link of the EWDK under wine, with the switches of touch/vhf/build.py for 15035, in a prefix of its own."""

    def __init__(self, work, prefix=None):
        self.work = work
        tools = wdk.KIT / 'VC/14.15.26726/bin/Hostx64'
        self.cl, self.linker = tools / 'arm/cl.exe', tools / 'arm/link.exe'
        self.env = dict(os.environ, WINEPREFIX=str(prefix or work / 'wine'), WINEARCH='win64', WINEDEBUG='-all', WINEESYNC='0',
                        WINEPATH=win(tools / 'arm') + ';' + win(tools / 'x64'), VSCMD_SKIP_SENDTELEMETRY='1', VSLANG='1033',
                        WINEDLLOVERRIDES='mscoree,mshtml=')
        includes = [wdk.KIT / p for p in wdk.INCLUDES if '/wdf/' not in p] + [CACHE / HEADERS]
        self.flags = ['/nologo', '/c', '/TC', '/kernel', '/GS', '/guard:cf', '/O1', '/Gy', '/D_ARM_=1', '/D_WIN32_WINNT=0x0A00',
                      '/DNTDDI_VERSION=0x0A000003', '/DKMDF_VERSION_MAJOR=1', '/DKMDF_VERSION_MINOR=21', *['/I' + win(p) for p in includes]]
        self.libraries = [wdk.KIT / wdk.LIBDIRS[0], CACHE / LIBRARIES]

    def __enter__(self):
        self.run([self.cl], timeout=100, quiet=True)      # creates the prefix, before several start at once
        return self

    def __exit__(self, *unused):
        subprocess.run(['wineserver', '-k'], env=self.env, timeout=10, check=False)

    def run(self, command, timeout, quiet=False, cwd=None):
        r = subprocess.run(['wine', *command], cwd=cwd or self.work, env=self.env, timeout=timeout, capture_output=True)
        text = (r.stdout + r.stderr).decode('latin-1')
        need(quiet or not r.returncode, text)
        return text

    def driver(self, root, name, patched=True, base=None):
        """Compiles one tree. Gives the image, the map and what the compiler complained about.
        base: a folder of an earlier build and the only sources that are different now."""
        out = self.work / name
        out.mkdir()
        sources = {n: [] for n in FIRST}
        if patched: sources.update(MORE)
        extra = ['/I' + win(root / 'keys'), '/I' + win(root / 'touch-platform')] if patched else []

        def one(item):
            source, defines = item
            obj = out / (Path(source).stem + '.obj')
            if base and source not in base[1]: return base[0] / obj.name, []
            text = self.run([self.cl, *self.flags, *(['/W4', '/wd4100', '/wd4201', '/wd4214', '/wd4115', '/wd4204', '/wd4244', '/wd4057'] if patched else []), *extra,
                             *['/D' + d for d in defines], '/Fo' + win(obj), win(root / source)], 100, cwd=out)
            return obj, [l for l in text.splitlines() if 'warning' in l and root.name in l]
        with ThreadPoolExecutor(4) as pool: done = list(pool.map(one, sources.items()))
        image, mapping = out / (STEM + '.sys'), out / (STEM + '.map')
        self.run([self.linker, '/nologo', '/machine:arm', '/driver', '/subsystem:native,10.00', '/entry:FxDriverEntry', '/nodefaultlib', '/Brepro',
                  '/opt:noref', '/dynamicbase', '/nxcompat', '/guard:cf', '/integritycheck', '/out:' + win(image), '/map:' + win(mapping),
                  *[win(o) for o, _ in done], *['/libpath:' + win(p) for p in self.libraries], 'ntoskrnl.lib', 'hal.lib', 'wmilib.lib', 'vhfkm.lib',
                  'wdfdriverentry.lib', 'wdfldr.lib', 'bufferoverflowfastfailk.lib', 'libcntpr.lib', 'cfg_support_v1.lib'], 60, cwd=out)
        return image, mapping, [w for _, ws in done for w in ws]


def inputs():
    count = wdk.verified_inputs()
    manifest = CACHE / 'manifest.json'
    need(sha(manifest.read_bytes()) == CLIENT, 'the KMDF 1.21 files are not those of the EWDK')
    for name, r in json.loads(manifest.read_text()).items(): need(sha((CACHE / name).read_bytes()) == r['sha256'], 'changed: ' + name)
    return count


def build(work, prefix=None):
    inputs()
    with Compiler(work, prefix) as c, ThreadPoolExecutor(2) as pool:
        old = pool.submit(lambda: c.driver(tree(work / 'tree-old', False), 'old', False))
        new = pool.submit(lambda: c.driver(tree(work / 'tree-new'), 'new'))
        (before, _, _), (image, mapping, warnings) = old.result(), new.result()
    need(sha(before.read_bytes()) == OLD, 'without the patch this is not the driver of release 0.2.1.0: ' + sha(before.read_bytes()))
    need(not warnings, '\n'.join(warnings))
    imports = wdk.inspect_image(image)
    need(imports == {'ntoskrnl.exe', 'wdfldr.sys', 'hal.dll'}, f'imports {imports}')
    data = image.read_bytes()
    receipt = dict(label='离线', what='unsigned touch driver with the power key, the volume keys, the three keys below the screen and their lights', signed=False, on_card=False, on_board=False,
                   files={image.name: dict(sha256=sha(data), bytes=len(data), before_sha256=KEYS_1, without_the_patch_sha256=OLD), mapping.name: dict(sorted_lines_sha256=sha('\n'.join(lines(mapping)).encode()))},
                   patch_sha256=sha(PATCH.read_bytes()), src_sha256={p.name: sha(p.read_bytes()) for p in SRC},
                   unchanged_sources_sha256={n: sha((ROOT / n).read_bytes()) for n in FIRST + list(MORE)[:2] + HEADERS_USED},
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
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-keys-2-') as tmp:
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
