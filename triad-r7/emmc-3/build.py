#!/usr/bin/python3 -B
"""Build SdhciEmmc.sys and the ACPI table for the internal storage of the tablet. Host only: signs nothing, writes no card.

--write puts the files in build/windows-triad-r7/emmc-3 and creates receipt.json, once each.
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


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = sys.modules[name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


keys = load('mocha_keys_2_build', HERE.parent / 'keys-2/build.py')          # the compiler under wine
card = load('mocha_sdmmc3_build', ROOT / 'windows-desktop/sdmmc3-driver/build.py')   # files of Windows 15035 with their hashes
need, sha, lines, win, wdk = keys.need, keys.sha, keys.lines, keys.win, keys.wdk

STEM = 'SdhciEmmc'
OUT = ROOT / 'build/windows-triad-r7/emmc-3'
RECEIPT = HERE / 'receipt.json'
TABLE, INF = HERE / 'SDC4.asl', HERE / (STEM + '.inf')
SRC = sorted((HERE / 'src').iterdir())
SOURCES = ['emmc.c', 'core.c', 'board.c', 'notes.c']
LIBRARY = card.CACHE / 'sdport.lib'
QUIET = ['4201', '4214', '4204', '4115', '4127', '4324']        # in the headers of Windows, or C that is right as it is
IMPORTS = {'sdport.sys': card.PORT_SHA, 'ntoskrnl.exe': card.KERNEL_SHA, 'hal.dll': card.HAL_SHA}


class Compiler(keys.Compiler):
    def __init__(self, work, prefix=None):
        super().__init__(work, prefix)
        self.env['WINEDLLOVERRIDES'] += ';winemenubuilder.exe='        # writes menu entries for the desktop, slowly
        self.mine = not prefix

    def __exit__(self, *unused):
        if self.mine: super().__exit__()        # a prefix that was given may have a server that stays

    def emmc(self, src, name, base=None):
        """Gives the image, the map and what the compiler complained about.
        base: a folder of an earlier build and the only sources that are different now."""
        out = self.work / name
        out.mkdir()
        includes = [wdk.KIT / p for p in wdk.INCLUDES if '/wdf/' not in p]
        flags = ['/nologo', '/c', '/TC', '/kernel', '/GS', '/guard:cf', '/O1', '/Gy', '/W4', *['/wd' + n for n in QUIET], '/D_ARM_=1', '/D_WIN32_WINNT=0x0A00',
                 '/DNTDDI_VERSION=0x0A000002', '/DNDEBUG', *['/I' + win(p) for p in includes]]

        def one(source):
            obj = out / (Path(source).stem + '.obj')
            if base and source not in base[1]: return base[0] / obj.name, []
            text = self.run([self.cl, *flags, '/Fo' + win(obj), win(src / source)], 100, cwd=out)
            return obj, [l for l in text.splitlines() if 'warning' in l]
        with ThreadPoolExecutor(4) as pool: done = list(pool.map(one, SOURCES))
        image, mapping, library = out / (STEM + '.sys'), out / (STEM + '.map'), out / 'sdport.lib'
        shutil.copyfile(LIBRARY, library)
        self.run([self.linker, '/nologo', '/machine:arm', '/driver', '/subsystem:native,10.00', '/entry:GsDriverEntry', '/nodefaultlib', '/Brepro',
                  '/opt:ref', '/opt:noicf', '/dynamicbase', '/nxcompat', '/guard:cf', '/integritycheck', '/out:' + win(image), '/map:' + win(mapping),
                  *[win(o) for o, _ in done], win(library), '/libpath:' + win(self.libraries[0]), 'ntoskrnl.lib', 'hal.lib',
                  'bufferoverflowfastfailk.lib', 'cfg_support_v1.lib', 'libcntpr.lib'], 60, cwd=out)
        return image, mapping, [w for _, ws in done for w in ws]


def table(work):
    """The ACPI table. Windows takes it from System32/acpitabl.dat."""
    iasl = ROOT / '.deps/acpica/usr/bin/iasl'
    work.mkdir()
    shutil.copyfile(TABLE, work / 'SDC4.asl')
    text = subprocess.run([iasl, '-p', 'SDC4', 'SDC4.asl'], cwd=work, check=True, capture_output=True, text=True).stdout
    need('0 Errors, 0 Warnings' in text, text)
    data = (work / 'SDC4.aml').read_bytes()
    need(data[:4] == b'SSDT' and int.from_bytes(data[4:8], 'little') == len(data) and not sum(data) % 256, 'the table is not whole')
    return work / 'SDC4.aml'


def imports(image):
    """Everything that the driver wants must be in the files of Windows 15035."""
    import pefile
    wanted = {e.dll.decode().lower(): {i.name.decode() for i in e.imports} for e in pefile.PE(str(image)).DIRECTORY_ENTRY_IMPORT}
    need(set(wanted) == set(IMPORTS), f'imports {sorted(wanted)}')
    for name, expected in IMPORTS.items():
        path = 'System32/' + ('drivers/' if name == 'sdport.sys' else '') + name
        missing = wanted[name] - card.exports(card.target_file(path), expected, name)
        need(not missing, f'{name} of 15035 does not have {sorted(missing)}')
    return {n: sorted(v) for n, v in wanted.items()}


def build(work, prefix=None):
    wdk.verified_inputs()
    need(sha(LIBRARY.read_bytes()) == card.LIB_SHA, 'sdport.lib is another one')
    with Compiler(work, prefix) as c: image, mapping, warnings = c.emmc(HERE / 'src', 'new')
    need(not warnings, '\n'.join(warnings))
    data, aml = image.read_bytes(), table(work / 'table')
    receipt = dict(label='离线', what='unsigned eMMC host driver, read only, and the ACPI table for it', signed=False, on_card=False, on_board=False,
                   files={image.name: dict(sha256=sha(data), bytes=len(data)), mapping.name: dict(sorted_lines_sha256=sha('\n'.join(lines(mapping)).encode())),
                          aml.name: dict(sha256=sha(aml.read_bytes()), bytes=aml.stat().st_size)},
                   imports=imports(image), src_sha256={p.name: sha(p.read_bytes()) for p in SRC}, asl_sha256=sha(TABLE.read_bytes()), inf_sha256=sha(INF.read_bytes()),
                   compiler_py_sha256=sha((HERE.parent / 'keys-2/build.py').read_bytes()), build_py_sha256=sha(Path(__file__).read_bytes()))
    return [image, mapping, aml], receipt


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    mode.add_argument('--try', dest='attempt', type=Path, metavar='FOLDER', help='build into this folder, no receipt')
    ap.add_argument('--prefix', type=Path, help='wine prefix to use again, best with "wineserver -p" running; creating one takes most of the time')
    args = ap.parse_args()
    if args.write: need(not OUT.exists() and not RECEIPT.exists(), 'output or receipt exists already')
    with tempfile.TemporaryDirectory(dir='/dev/shm', prefix='mocha-emmc-3-') as tmp:
        files, receipt = build(Path(tmp), args.prefix)
        if args.verify:
            need(json.loads(RECEIPT.read_text()) == receipt, 'receipt.json differs from this build')
            for p in files: need(lines(OUT / p.name) == lines(p) if p.suffix == '.map' else (OUT / p.name).read_bytes() == p.read_bytes(), p.name + ' differs from this build')
        else:
            out = args.attempt or OUT
            out.mkdir(parents=True, exist_ok=bool(args.attempt))
            for p in files: shutil.copyfile(p, out / p.name)
            if args.write: RECEIPT.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
    for name, f in receipt['files'].items():
        if 'bytes' in f: print(name, f['sha256'], f['bytes'], 'bytes')
    print('OK')


if __name__ == '__main__':
    main()
