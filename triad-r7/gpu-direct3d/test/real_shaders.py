"""Finished shaders, as real programs bring them, given to the driver one after the other: does it translate each of them?

    python3 -B real_shaders.py FOLDER FILE...

FILE: programs or libraries with finished shaders inside (DXBC), such as Windows' own. They are only read, and nothing of them is kept
or shown but their number and what the driver said. The heads of the translated programs are looked at (header.py); what they
compute is not checked here, programs.py does that for our own."""
import argparse
import collections
import re
import struct
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1

import check
import header
import layouts
import programs
from arm import Fault

BASE = 0x10000000
MAKE = ['CreatePixelShader', 'CreateVertexShader', 'CreateGeometryShader']


def find(path):
    """All shaders of version 4.0 or 4.1 in this file, as their bare words"""
    d = path.read_bytes()
    at = d.find(b'DXBC')
    while at >= 0:
        if at + 32 <= len(d):
            size, n = struct.unpack_from('<2I', d, at + 24)
            if 32 <= size <= len(d) - at and struct.unpack_from('<I', d, at + 20)[0] == 1 and n < 20:
                for o in struct.unpack_from(f'<{n}I', d, at + 32):
                    if o + 8 <= size and d[at + o:at + o + 4] == b'SHDR':
                        words = d[at + o + 8:at + o + 8 + struct.unpack_from('<I', d, at + o + 4)[0]]
                        if words[1:4] in (b'\0\0\0', b'\0\1\0', b'\0\2\0') and words[0] in (0x40, 0x41):
                            yield words
        at = d.find(b'DXBC', at + 4)


def ready(folder, layout):
    """The test program up to the point where it has a device and begins to draw"""
    w = check.start(folder, layout)
    names = {n: BASE + at for at, n in w.symbols['mochaum.dll']}
    w.f = {n: next(a for s, a in names.items() if s.startswith(f'?{n}@@')) for n in (*MAKE, 'DestroyShader', 'IaSetInputLayout')}
    w.f['translate'], generate = names['nvc0_program_translate'], names['nv50_ir_generate_code']
    w.good, w.heads, back, code = [], [], [], []

    def stop(uc, *_):
        w.device, w.error = uc.reg_read(UC_ARM_REG_R0), Fault('enough')
        uc.emu_stop()

    def begins(uc, at, *_):
        if at == w.f['translate']:
            back.append((uc.reg_read(UC_ARM_REG_LR) & ~1, uc.reg_read(UC_ARM_REG_R0)))

    def ends(uc, at, *_):
        if back and at == back[-1][0]:
            notes = back.pop()[1]
            w.good.append(uc.reg_read(UC_ARM_REG_R0) & 255)
            if w.good[-1]:
                w.heads += header.wrong(programs.find_head(w, notes), code[-1])

    def coded(uc, *_):
        code.append((uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_LR) & ~1))

    def read(uc, at, *_):
        if code and isinstance(code[-1], tuple) and at == code[-1][1]:
            place, n = struct.unpack('<2I', w.read(code.pop()[0] + 16, 8))
            code[:] = [w.read(place, n)]
    w.uc.hook_add(UC_HOOK_CODE, coded, begin=generate, end=generate)
    w.uc.hook_add(UC_HOOK_CODE, read, begin=w.f['translate'], end=w.f['translate'] + 0x1000)
    w.uc.hook_add(UC_HOOK_CODE, stop, begin=w.f['IaSetInputLayout'], end=w.f['IaSetInputLayout'])
    w.uc.hook_add(UC_HOOK_CODE, begins, begin=w.f['translate'], end=w.f['translate'])
    state = next(a for s, a in names.items() if s == 'nvc0_sp_state_create')
    w.uc.hook_add(UC_HOOK_CODE, ends, begin=state, end=state + 0x200)
    try:
        w.call(w.entry)
    except Fault as e:
        if str(e) != 'enough':
            raise
    w.error, w.good = None, []
    return w


world = None              # one in each worker: it takes seconds to come so far


def one(job):
    global world
    folder, layout, number, words = job
    w = world = world or ready(folder, layout)
    t, said, what = time.time(), len(w.output), None
    code, handle, inputs = w.malloc(len(words)), w.malloc(4096), w.malloc(64)
    w.write(code, words)
    w.write(inputs, bytes(64))
    w.good.clear()
    w.heads.clear()
    try:
        w.call(w.f[MAKE[words[2]]], w.device, code, handle, 0, inputs)
        if not w.good or not all(w.good):
            what = f'translation: {w.good}'
        elif w.heads:
            what = '; '.join(w.heads)
        w.call(w.f['DestroyShader'], w.device, handle)
        for a in (inputs, handle, code):
            w.free(a)
    except (Fault, check.Wrong) as e:
        what, world = f'{e}; {w.way(6)}', None
    return number, what, ''.join(w.output[said:]).strip(), time.time() - t


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('folder', type=Path)
    p.add_argument('files', type=Path, nargs='+')
    p.add_argument('--only', type=int, action='append')
    p.add_argument('--most', type=int, default=1200, help='longer ones are left out: they take minutes here')
    p.add_argument('--workers', type=int, default=6)
    a = p.parse_args()
    begin, where = time.time(), {}
    for f in a.files:
        for words in find(f):
            where.setdefault(words, f.name)
    every = list(enumerate(where))
    wanted = [e for e in every if (e[0] in a.only if a.only else len(e[1]) <= 4 * a.most)]
    wanted.sort(key=lambda e: -len(e[1]))
    with tempfile.TemporaryDirectory(dir='/var/tmp') as t:
        layout = layouts.read(Path(t))
    with ProcessPoolExecutor(a.workers) as pool:
        results = list(pool.map(one, [(a.folder.resolve(), layout, *e) for e in wanted]))
    kinds, bad = collections.Counter(), 0
    for number, what, said, seconds in sorted(results):
        words = every[number][1]
        kinds[('pixel', 'vertex', 'geometry')[words[2]]] += 1
        if what or said:
            bad += 1
            print('NOT' if what else 'SAY', number, where[words], ('pixel', 'vertex', 'geometry')[words[2]], len(words) // 4, 'words', what or '')
            if said:
                print('      ' + re.sub(r'\s*\n\s*', '\n      ', said)[:1500])
    print(f'{len(results)} of {len(every)} shaders ({dict(kinds)}) out of {len(a.files)} files, {bad} of them not as they should be; the slowest took '
          f'{max(r[3] for r in results):.1f} s; {time.time() - begin:.0f} s')
    return bool(bad)


if __name__ == '__main__':
    raise SystemExit(main())
