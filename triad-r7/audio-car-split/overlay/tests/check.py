#!/usr/bin/python3 -B
"""Exercise stage rejection and host-stub Reg/Put/Bits; no WDK or actual MMIO."""
from hashlib import sha256
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
LATCH = HERE.parents[2] / 'audio-buffer-latch/build.py'


def need(ok, message):
    if not ok:
        raise ValueError(message)


def snapshot(tree):
    return {p.relative_to(tree).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in tree.rglob('*') if p.is_file()}


def rejected(tree, stage):
    before = snapshot(tree)
    try:
        stage(tree)
    except ValueError:
        need(snapshot(tree) == before, 'rejection wrote to the staged tree')
    else:
        raise ValueError('unexpectedly accepted altered or twice-staged input')


def caller_rights(tree):
    prefix = r'\b(Reg|Put|Bits)\s*\(\s*b\s*,\s*Car\s*,\s*'
    masks = {'Reg': 1, 'Put': 2, 'Bits': 3}
    rights = {}
    for name in ('board.c', 'tegra.c'):
        src = (tree / 'audio-speaker' / name).read_text(encoding='ascii')
        uses = re.findall(prefix + r'(0[xX][0-9a-fA-F]+|[0-9]+)\s*[,)]', src)
        need(len(uses) == len(re.findall(prefix, src)), 'nonliteral CAR call in ' + name)
        for op, literal in uses:
            key = int(literal, 0)
            rights[key] = rights.get(key, 0) | masks[op]
    need(len(rights) == 24, 'unexpected number of original CAR words')
    return ''.join(f'{off:x} {rights[off]}\n' for off in sorted(rights))


def main():
    need(sha256(LATCH.read_bytes()).hexdigest() == '40a76ec61436b2b012f0b714d7bf39f3f2fd1eca0095bffdaa11b49874176868',
         'unexpected latch staging helper')
    latch = runpy.run_path(str(LATCH))
    overlay = runpy.run_path(str(HERE.parent / 'stage.py'))
    with tempfile.TemporaryDirectory(prefix='.source-test-', dir=HERE) as tmp:
        work = Path(tmp)
        tree, altered, probe = work / 'src', work / 'altered', work / 'words'
        latch['stage'](tree)
        words = caller_rights(tree)
        shutil.copytree(tree, altered)
        with (altered / 'audio-windows/board.h').open('ab') as f:
            f.write(b'\n')
        rejected(altered, overlay['stage'])
        overlay['stage'](tree)
        after = snapshot(tree)
        need(all(after.get(p) == h for p, h in overlay['OUTPUTS'].items()), 'wrong output bytes')
        rejected(tree, overlay['stage'])
        env = dict(os.environ, TMPDIR=tmp)
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-I', HERE,
                        '-I', tree / 'audio-speaker', HERE / 'words.c', tree / 'audio-speaker/car.c',
                        '-o', probe], cwd=work, env=env, check=True)
        subprocess.run([probe], cwd=work, env=env, input=words, text=True, check=True)
    print('PASS: altered input and second stage rejected before write; 4 pinned output files; '
          'shared inline accessors matched all 24 original CAR words and denied all other tested offsets.')


if __name__ == '__main__':
    main()
