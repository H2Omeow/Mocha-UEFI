#!/usr/bin/python3 -B
"""Build the TF card's host driver so that no request can come back twice. Host only: signs nothing, writes no card.

The driver is that of triad-r7/sd-speed-1 (on the card since 2026-12-27) with once.patch on top. Its sources and
windows-desktop/sdmmc3-driver/ stay as they are; the patches are applied to temporary copies. Two builds:
  before  without once.patch. It must be exactly the file in build/windows-triad-r7/sd-speed-1, byte for byte
  once    the result. It asks Windows for one more function, KeCancelTimer, and that is there in 15035

--write puts the result in build/windows-triad-r7/sd-once-1 and creates receipt.json, once each.
--verify builds again and compares with both. --wine FOLDER uses a Wine folder that exists; a new one takes minutes.
"""
import argparse
import difflib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
_spec = importlib.util.spec_from_file_location('mocha_sd_speed_build', ROOT / 'triad-r7/sd-speed-1/build.py')
speed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(speed)
fix, need, sha = speed.fix, speed.need, speed.sha
OUT, RECEIPT, PATCH = ROOT / 'build/windows-triad-r7/sd-once-1', HERE / 'receipt.json', HERE / 'once.patch'
PATCHES = (fix.CARD_PATCH, fix.FIX_PATCH, speed.PATCH)


def build(work, wine):
    folders = {'before': fix.tree(work / 'trees/before', *PATCHES), 'once': fix.tree(work / 'trees/once', *PATCHES, PATCH)}
    files = {name: {p.relative_to(f).as_posix(): p.read_bytes() for p in f.rglob('*') if p.is_file()} for name, f in folders.items()}
    need([n for n in sorted(files['once']) if files['once'][n] != files['before'].get(n)] == ['mochasd3.c'] and files['once'].keys() == files['before'].keys(),
         'once.patch must change one file')
    built = fix.compile_all(work, folders, wine)
    stored = (speed.OUT / 'mochasd3.sys').read_bytes()
    need(built['before'][0] == stored and sha(stored) == json.loads(speed.RECEIPT.read_text())['sha256'], 'without once.patch it is not the driver of sd-speed-1')
    before, after = ({(dll, n) for dll, names in fix.imports(built[b][0]).items() for n in names} for b in ('before', 'once'))
    need(after - before == {('ntoskrnl.exe', 'KeCancelTimer')} and before <= after and 'KeCancelTimer' in speed.exports('ntoskrnl.exe'), f'imports: {after ^ before}')
    code = [files[b]['mochasd3.c'].decode().splitlines(keepends=True) for b in ('before', 'once')]
    lines = [x for x in difflib.unified_diff(*code, n=0) if x[0] in '+-' and x[:3] not in ('+++', '---')]
    image, mapping, symbols = built['once']
    out = {'mochasd3.sys': image, 'mochasd3.map': fix.recipe.map_contents(mapping)}
    return out, dict(label='离线', what='unsigned mochasd3.sys for the TF card: the driver of sd-speed-1 with once.patch', signed=False, on_card=False, on_board=False, ran_in_windows=False,
                     sha256=sha(image), bytes=len(image), without_once_patch=dict(sha256=sha(stored), same_as=(speed.OUT / 'mochasd3.sys').relative_to(ROOT).as_posix()),
                     lines_changed_in_mochasd3_c=dict(added=sum(x[0] == '+' for x in lines), removed=sum(x[0] == '-' for x in lines)), one_more_function_of_windows='KeCancelTimer',
                     symbols=symbols, files={name: sha(data) for name, data in out.items()}, patches_sha256={p.relative_to(ROOT).as_posix(): sha(p.read_bytes()) for p in (*PATCHES, PATCH)},
                     source_sha256={b: sha(files[b]['mochasd3.c']) for b in files}, build_py_sha256=sha(Path(__file__).read_bytes()),
                     helpers_sha256=[sha(Path(m.__file__).read_bytes()) for m in (speed, fix)])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--verify', action='store_true')
    ap.add_argument('--wine', type=Path, metavar='FOLDER')
    args = ap.parse_args()
    need(not (args.write and (OUT.exists() or RECEIPT.exists())), 'output or receipt exists already')
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-sd-once-') as tmp:
        files, receipt = build(Path(tmp), args.wine)
    if args.write:
        OUT.mkdir(parents=True)
        for name, data in files.items():
            (OUT / name).write_bytes(data)
        RECEIPT.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
    else:
        fix.compare(files, receipt, OUT, RECEIPT)
    print('mochasd3.sys', receipt['sha256'], receipt['bytes'])
    print('OK')


if __name__ == '__main__':
    main()
