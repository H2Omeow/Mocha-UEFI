#!/usr/bin/python3 -B
"""Is the speed test itself right? Host only; no GPU of the tablet, no virtual machine.

  test.py --prefix FOLDER --windows FOLDER [--write]     a wine prefix of one's own (WINEPREFIX=FOLDER wineboot -i, 1.7 GB); --write makes checks.json

1. the program with a tablet that is played (played.c), on Wine's Direct3D: does it say the right thing for good and for bad tablets?
2. GPU-SPEED.cmd: started by an ordinary user, is the colour right, is the record there? And the same for the program without the script
3. the two shaders in our driver's translation (gpu-direct3d version 10), worked out dot by dot and compared with the plain sums below
4. gpu-speed.exe itself, instruction by instruction, with Microsoft's own d3d11.dll and our driver below it"""
import argparse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import json
import math
import os
import re
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'gpu-direct3d/test')]
import importlib.util                                           # noqa: E402

spec = importlib.util.spec_from_file_location('mocha_speed_build', HERE / 'build.py')
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
DRIVER = HERE.parents[1] / 'build/windows-triad-r7/gpu-direct3d-10'

# the tablet that is played, the end that is wanted, words that have to be there, words that may not
SCENES = [
    ('good', 0, ['ALL GOOD', '852 MHz: ', '3.38 times as fast', 'between 852 and 852 MHz', 'at the end: 252 MHz'], ['NOT ']),
    ('warm', 0, ['ALL GOOD', 'the tablet is warm|79 degrees at most|80 degrees at most|78 degrees at most|77 degrees at most'], ['NOT ']),
    ('slow chip', 0, ['ALL GOOD', 'up to 684 MHz', '684 MHz: '], ['756 MHz: ', 'NOT ']),
    ('setting', 0, ['ALL GOOD', 'not more than 600 MHz', '540 MHz: '], ['612 MHz: ', 'NOT ']),
    ('too fast', 1, ['756 MHz: ', 'This speed is too much for this chip', '1 NOT GOOD'], ['804 MHz: ', 'part 2']),
    ('soak', 1, ['part 2', 'pictures looked at', 'NOT GOOD'], []),
    ('lies', 1, ['and the time fits to the speed', 'NOT GOOD'], ['part 2:']),
    ('stays fast', 1, ['NOT without work the speed goes down: 852 MHz'], []),
    ('no heat', 2, ['CPU-TEST.cmd', 'NOTHING WRONG'], ['part 1', 'NOT ']),
    ('session', 2, ['Windows did not end well', 'NOTHING WRONG'], ['part 1', 'NOT ']),
    ('old driver', 2, ['older than version 9', 'NOTHING WRONG'], ['part 1', 'NOT ']),
]


def wine(prefix, *command, env=()):
    said = Path(tempfile.mkdtemp(dir='/var/tmp', prefix='mocha-speed-said-')) / 'said.txt'
    e = dict(os.environ, WINEPREFIX=str(prefix), WINEDEBUG='-all', WINEDLLOVERRIDES='mscoree=;mshtml=;winemenubuilder.exe=', **dict(env))
    with open(said, 'wb') as f:
        code = subprocess.run(['wine', *map(str, command)], env=e, stdout=f, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=600).returncode
    text = said.read_text(errors='replace').replace('\r', '')
    shutil.rmtree(said.parent)
    return code, text


def played(program, prefix):
    """All scenes, some side by side"""
    def one(scene):
        name, end, must, never = scene
        from_ = time.time()
        code, text = wine(prefix, program, f'C:\\speed-{name.replace(" ", "-")}.txt', env={'PLAYED': name})
        verdicts = [l for l in text.splitlines()]
        missing = [m for m in must if not any(w in text for w in m.split('|'))]
        # 'NOT ' at the beginning of a line is a finding; "NOT GOOD" and so on are the last line
        there = [n for n in never if (any(l.startswith('NOT ') for l in verdicts) if n.startswith('NOT') else n in text)]
        good = code == end and not missing and not there
        return f'{name} ({time.time() - from_:.0f} s)', good, f'end {code}, wanted {end}; missing {missing}; should not be there {there}', text
    with ThreadPoolExecutor(6) as pool:
        return list(pool.map(one, SCENES))


def script(program, prefix):
    """GPU-SPEED.cmd in a folder where an ordinary user may not write"""
    results = []
    place = prefix / 'drive_c/MochaGpuSpeedTest'
    shutil.rmtree(place, ignore_errors=True)
    place.mkdir()
    shutil.copy(program, place / 'gpu-speed.exe')
    shutil.copy(HERE / 'GPU-SPEED.cmd', place)
    place.chmod(0o555)
    try:
        for name, words in (('no heat', 'NOTHING IS WRONG'), ('too fast', 'NOT ALL GOOD'), ('setting', 'ALL GOOD. The GPU goes')):
            for old in prefix.glob('drive_c/users/*/AppData/Local/MochaGpu/speed.txt'):
                old.unlink()
            code, text = wine(prefix, 'cmd', '/c', 'C:\\MochaGpuSpeedTest\\GPU-SPEED.cmd', env={'PLAYED': name})
            record = [p.read_text(errors='replace') for p in prefix.glob('drive_c/users/*/AppData/Local/MochaGpu/speed.txt')]
            good = words in text and len(record) == 1 and 'the GPU of this tablet and its speed' in record[0] and record[0].count('\n') > 5
            results.append((f'GPU-SPEED.cmd, {name}', good, f'{len(record)} records', text))
    finally:
        place.chmod(0o755)
        shutil.rmtree(place)
    return results


def alone(program, prefix):
    """The program opened by itself: it writes the record where the script has it, and its window stays"""
    place = prefix / 'drive_c/MochaGpuSpeedAlone'
    shutil.rmtree(place, ignore_errors=True)
    place.mkdir()
    shutil.copy(program, place / 'speed-alone.exe')
    where = 'drive_c/users/*/AppData/Local/MochaGpu/speed.txt'
    for old in prefix.glob(where):
        old.unlink()
    e = dict(os.environ, WINEPREFIX=str(prefix), WINEDEBUG='-all', WINEDLLOVERRIDES='mscoree=;mshtml=;winemenubuilder.exe=', PLAYED='no heat')
    p = subprocess.Popen(['wine', str(place / 'speed-alone.exe')], env=e, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    text, until = '', time.time() + 90
    while time.time() < until and 'then close it' not in text:
        time.sleep(1)
        text = ''.join(f.read_text(errors='replace') for f in prefix.glob(where))
    time.sleep(2)
    stays = p.poll() is None
    wine(prefix, 'taskkill', '/f', '/im', 'speed-alone.exe')
    p.wait(30)
    shutil.rmtree(place)
    good = stays and 'NOTHING WRONG, BUT' in text and 'then close it' in text
    return [('gpu-speed.exe without the script', good, f'its window stays: {stays}', text)]


# ------------------------------------------------------------------ the program for the tablet, with Microsoft's Direct3D 11 and our driver
M = 0xffffffff
CLOCK = '<12I2i6I40I'                                             # MOCHA_GPU_CLOCK
SPEEDS = 252, 324, 396, 468, 540, 612, 684, 756, 804, 852


def tablet(windows_files, folder, layout, held, record='C:\\Temp\\speed.txt'):
    """gpu-speed.exe from its beginning to its end, instruction by instruction; nothing is drawn, every picture is the same"""
    import windows

    class Tablet(windows.Real):
        clock_asked, wishes, adapter_luid, t = 0, set(), None, 0.0

        def now(self):                                          # a quarter of a second passes whenever somebody looks at the clock
            self.t += 0.25
            return self.t

        def w_D3DKMTEnumAdapters2(self):
            r, p = super().w_D3DKMTEnumAdapters2(), self.arg(0)
            a = self.field('D3DKMT_ENUMADAPTERS2', p, 'pAdapters')
            if a:
                self.adapter_luid = self.read(a + 4, 8)
            return r

        def w_ExpandEnvironmentStringsW(self):
            s = (self.wide(self.arg(0)).replace('%LOCALAPPDATA%', 'C:\\Users\\x\\AppData\\Local') + '\0').encode('utf-16le')
            self.write(self.arg(1), s)
            return len(s) // 2

        def w_CreateDirectoryW(self): return 1

        def w_Sleep(self):
            if self.arg(0) == M:                                # the window stays open: this is the end
                self.over = 'waits'
                self.uc.emu_stop()
            return 0

        def w_D3DKMTOpenAdapterFromLuid(self):
            p = self.arg(0)
            if self.read(p, 8) != self.adapter_luid:
                return 0xc000000d
            self.put32(p + 8, self.new('adapter'))

        def w_D3DKMTEscape(self):
            p, k = self.arg(0), 'D3DKMT_ESCAPE'
            at, size = self.field(k, p, 'pPrivateDriverData'), self.field(k, p, 'PrivateDriverDataSize')
            if size != struct.calcsize(CLOCK):
                return super().w_D3DKMTEscape()
            self.object(self.field(k, p, 'hAdapter'), 'adapter')
            magic, abi, said, wish = struct.unpack('<4I', self.read(at, 16))
            if self.field(k, p, 'Type') or (magic, abi, said) != (0x5047504d, 1, size):
                return 0xc000000d
            self.clock_asked += 1
            self.wishes.add(wish)
            levels = [v for s in SPEEDS for v in (s, 810, s * 1000, 5)]
            self.write(at, struct.pack(CLOCK, magic, abi, size, wish, 252, 252, 852, held, 0x27, 1991, 811, not held & 16, 41000, 45000, 0, 3, 90, 0, 252 if held & 2 else 0, 0, *levels))

    w = Tablet(layout, windows_files, record, program='C:\\MochaGpu\\gpu-speed.exe', features=3)
    w.paths = {'mochaum.dll': DRIVER / 'mochaum.dll'}
    w.read_map('mochaum.dll', DRIVER / 'mochaum.map')
    w.entry, _ = w.load(folder / 'gpu-speed.exe')
    return w


def run_tablet(job):
    """One such run in a process of its own. what: 'yellow', 'whole', 'alone' (as yellow, without the script) or 'programs' (up to the first draw; the translated shaders)"""
    windows_files, folder, layout, what = job
    import programs
    from arm import Fault
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R1
    w = tablet(windows_files, folder, layout, 16 if what in ('yellow', 'alone') else 2, *[''] * (what == 'alone'))
    got, state = [], {}
    if what == 'programs':
        names, base = {n: at for at, n in w.symbols['mochaum.dll']}, None
        loaded = w.library

        def library(name):
            r = loaded(name)
            nonlocal base
            if base is None and 'mochaum.dll' in w.images:
                base = w.images['mochaum.dll'][0]
                caller = base + names['nvc0_program_translate']
                hooks = (begins, base + names['nv50_ir_generate_code'], 0), (ends, caller, 0x1000), (enough, base + names['nvc0_draw_vbo'], 0)
                for hook, begin, more in hooks:
                    w.uc.hook_add(UC_HOOK_CODE, hook, begin=begin, end=begin + more)
            return r

        def begins(uc, *_):
            state.update(out=uc.reg_read(UC_ARM_REG_R1), back=uc.reg_read(UC_ARM_REG_LR) & ~1)

        def ends(uc, at, *_):
            if at == state.get('back'):
                code, n = struct.unpack('<2I', w.read(state['out'] + 16, 8))
                got.append(bytes(w.read(code, n)))
                state.clear()

        def enough(uc, *_):
            w.error = Fault('enough')
            uc.emu_stop()
        w.library = library
    try:
        w.call(w.entry)
    except Fault as e:
        if what == 'programs' and str(e) == 'enough':
            return got
        return [f'it stops: {e}'], w.text_out
    bad = [f'words that the chip does not know: {w.gpu.unknown}'] if w.gpu.unknown else []
    if w.over != {'yellow': 2, 'alone': 'waits'}.get(what, 0) or not w.clock_asked or not w.gpu.draws or what == 'whole' and w.wishes != {0, 252}:
        bad.append(f'end {w.over}, asked {w.clock_asked}, wishes {w.wishes}')
    if not any(n.endswith('MochaGpu\\speed.txt' if what == 'alone' else 'speed.txt') and w.text_out.endswith(d.decode()) and len(d) > 100 for n, d, _ in w.files.values()):
        bad.append('the record is not what was on the screen')
    return bad, w.text_out


# ------------------------------------------------------------------ the shaders
def begin(x, y):
    r = [(x * k + y) & M for k in (0x9e3779b1, 0x85ebca77, 0xc2b2ae3d, 0x27d4eb2f)]
    b, c = (0x165667b1, 0x2545f491, 0x5bd1e995, 0x1b873593), (0x3c6ef372, 0x78dde6e5, 0x1f83d9ab, 0x5be0cd19)
    return [(v * k + d) & M for v, k, d in zip(r, b, c)]


def stir(r):
    r = [(r[i] * k + r[(i + 1) % 4]) & M for i, k in enumerate((0x0019660d, 0x41c64e6d, 0x015a4e35, 0x000343fd))]
    return [v ^ v >> 15 for v in r]


def single(v):
    return struct.unpack('<f', struct.pack('<f', v))[0]


def dot(x, y):
    """of the picture that ps_fetch reads; here any will do"""
    return [(x * 7 + y * 13 + k * 29 + (x * y >> 3)) & 255 for k in range(4)]


def must(kind, x, y):
    shaders = build.load('mocha_speed_shaders', HERE / 'shaders.py')
    r = begin(x, y)
    for _ in range(shaders.ROUNDS_COUNT if kind == 'ps_count' else shaders.ROUNDS_FETCH):
        r = stir(r)
        if kind == 'ps_fetch':
            r = [(d * 0x01000193 + v) & M for d, v in zip(dot(r[0] & 1023, r[2] & 1023), r)]
            continue
        s = single                                              # a product and a sum in one step are rounded once
        a = [s((v & 0xffff) / 65536 + 0.5) for v in r]
        b = [s(s(math.sin(v)) * s(math.cos(v)) + v) for v in a]
        c, l = [s(1 / math.sqrt(v)) for v in b], [s(math.log2(a[(i + 1) % 4])) for i in range(4)]
        b = [s(u * v + k) for u, v, k in zip(b, c, l)]
        d = [s(b[i] * c[(i + 2) % 4] + l[(i + 3) % 4]) for i in range(4)]
        b = [s(b[3 - i] * d[i] + 16.0) for i in range(4)]
        r = [(v + int(u * 1048576.0)) & M for u, v in zip(b, r)]
    return [v >> 24 for v in r]


def shade(code, x, y, flip=None):
    """The translated program for one dot: the four colours and how many steps. flip: (which number that is written, which bit of it) goes wrong"""
    from programs import handles
    from shade import Thread, f32, u32

    class Chip(Thread):
        written = 0

        def put(self, n, v):
            if n != 255:
                self.written += 1
                if flip and self.written == flip[0]:
                    v ^= 1 << flip[1]
            super().put(n, v)

        def one(self, lo, hi):
            if lo & 3 == 2 and hi >> 27 == 5:                   # a product with a number of 32 bits (nv50_ir_emit_gk110.cpp, emitIMUL)
                if hi >> 24 & 1:
                    raise AssertionError('the upper half of a product')
                return self.put(self.b(2, 8), self.reg(self.b(10, 8)) * self.b(23, 32))
            super().one(lo, hi)

    def texture(q):
        if q['handle'] & 0xfffff != 100 or q['kind'] != 'dot':
            raise AssertionError(f'the wrong picture: {q}')
        return [u32(v / 255) for v in dot(q['at'][0] & 1023, q['at'][1] & 1023)]
    t = Chip(code, handles, lambda at, vertex: {0x70: u32(x + 0.5), 0x74: u32(y + 0.5), 0x78: 0, 0x7c: 0x3f800000, 0x60: 0, 0x3fc: M}[at], texture)
    t.run(1 << 20)
    return [round(f32(t.reg(k)) * 255) for k in range(4)], t.steps, t.written


def sums(job):
    """For one shader: are the plain sums right, and is a single wrong bit seen?"""
    import random
    kind, code = job
    bad, chance, seen, tried = [], random.Random(20261229), 0, 0
    places = [(0, 0), (1, 0), (0, 1), (255, 255), (17, 200), (128, 64), (99, 3), (250, 7)]
    first = None
    for x, y in places:
        got, steps, written = shade(code, x, y)
        first = first or (x, y, got, steps, written)
        if got != must(kind, x, y):
            bad.append(f'{kind} at {x}, {y}: {got} instead of {must(kind, x, y)}')
    x, y, got, steps, written = first
    for _ in range(60):
        flip = chance.randrange(1, written + 1), chance.randrange(32)
        try:
            other = shade(code, x, y, flip)[0]
        except Exception:                                       # a place outside of the picture and so on: seen as well
            other = None
        tried += 1
        seen += other != got
    return bad, steps, seen, tried


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--prefix', type=Path, required=True)
    p.add_argument('--windows', type=Path, required=True, help="folder with Microsoft's d3d11.dll and dxgi.dll of 15035, private copies from the owner's own card")
    p.add_argument('--folder', type=Path, default=build.OUT, help='with gpu-speed.exe')
    p.add_argument('--write', action='store_true')
    p.add_argument('--show', help='the words of one scene')
    a = p.parse_args()
    began, sha = time.time(), lambda f: build.sha(f.read_bytes())
    import layouts
    import windows
    if any(sha(a.windows / n) != h for n, h in windows.FILES.items()):
        p.error('these are not the d3d11.dll and dxgi.dll of the tablet')
    with tempfile.TemporaryDirectory(dir='/dev/shm') as t, ProcessPoolExecutor(4) as pool:
        layout = layouts.read(Path(t))
        runs = {what: pool.submit(run_tablet, (a.windows, a.folder.resolve(), layout, what)) for what in ('programs', 'yellow', 'whole', 'alone')}
        program = build.make_played(Path(t))
        results = played(program, a.prefix)
        results += script(program, a.prefix)
        results += alone(program, a.prefix)
        shaders = runs.pop('programs').result()
        looked = list(pool.map(sums, zip(('ps_count', 'ps_fetch'), shaders[-2:])))
        for what, job in runs.items():
            bad, text = job.result()
            results.append((f"on Microsoft's Direct3D 11 with our driver, instruction by instruction: {what}", not bad, '; '.join(bad), text))
    for kind, (bad, steps, seen, tried) in zip(('ps_count', 'ps_fetch'), looked):
        results.append((f'{kind}: {steps} steps for a dot, the same as the plain sums; one wrong bit is seen {seen} times of {tried}', not bad and seen > tried * 0.75, '; '.join(bad), ''))
    wrong = 0
    for name, good, why, text in results:
        wrong += not good
        print('OK ' if good else 'NOT', name, '' if good else why, flush=True)
        if a.show and name.startswith(a.show) or not good:
            print(text)
    print(f'{len(results)} parts, {wrong} wrong, {time.time() - began:.0f} s')
    if a.write and not wrong:
        if sha(a.folder / 'gpu-speed.exe') != json.loads((HERE / 'receipt.json').read_text())['files']['gpu-speed.exe']['sha256']:
            p.error('the receipt is about another gpu-speed.exe; nothing is written')
        (HERE / 'checks.json').write_text(json.dumps(dict(
            label='离线', program=sha(a.folder / 'gpu-speed.exe'), direct3d=sha(DRIVER / 'mochaum.dll'), files_of_windows=windows.FILES, wrong=0,
            parts=[re.sub(r' \(\d+ s\)$', '', n) for n, *_ in results], not_shown='what the real GPU does at any speed: only the tablet can show it',
            sources_sha256={n: sha(HERE / n) for n in build.SOURCES}), indent=1, ensure_ascii=False) + '\n')
        print('checks.json written')
    return bool(wrong)


if __name__ == '__main__':
    raise SystemExit(main())
