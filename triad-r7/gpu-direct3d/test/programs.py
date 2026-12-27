"""The programs that the driver makes of the shaders of the test program, worked out on the computer (shade.py) and compared with what mochad3d.c
wants to see on the picture. No GPU is needed for this; it says nothing about the commands around them.

    python3 -B programs.py FOLDER"""
import math
import struct
import sys
import tempfile
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1

import check
import header
import layouts
from arm import Fault
from shade import Thread, Unknown, f32, u32

VALUE = 0x90             # where VALUE, which is register 1 of the shaders, travels from one program to the next (nvc0_program.c)
ORDER = ['vs', 'ps_colour', 'ps_picture', 'ps_sums', 'ps_flow', 'ps_lookup', 'gs', 'vs_number', 'vs_mixed', 'ps_side', 'ps_which', 'ps_face']      # as mochad3d.c makes them


class Program(bytes):
    head = b''


def find_head(w, notes):
    """The head in the driver's notes about a program (struct nvc0_program): the only place that begins like one"""
    memory = w.read(notes, 700)
    at = [i for i in range(0, len(memory) - 80, 4) if struct.unpack_from('<I', memory, i)[0] & 0x203ff in (0x20061, 0x20062)]
    if len(at) != 1:
        raise Fault(f'{len(at)} places look like the head of a program')
    return memory[at[0]:at[0] + 80]


def collect(folder, layout):
    """Runs the test program up to its first draw; every program that has been compiled by then"""
    w = check.start(folder, layout)
    base, names, state, got, back = 0x10000000, {n: at for at, n in w.symbols['mochaum.dll']}, {}, [], []

    def begins(uc, *_):
        state.update(out=uc.reg_read(UC_ARM_REG_R1), back=uc.reg_read(UC_ARM_REG_LR) & ~1)

    def ends(uc, at, *_):
        if at == state.get('back'):
            code, n = struct.unpack('<2I', w.read(state['out'] + 16, 8))
            got.append(Program(w.read(code, n)))
            state.clear()

    def enters(uc, *_):
        back.append((uc.reg_read(UC_ARM_REG_LR) & ~1, uc.reg_read(UC_ARM_REG_R0)))

    def leaves(uc, at, *_):
        if back and at == back[-1][0]:
            got[-1].head = find_head(w, back.pop()[1])

    def enough(uc, *_):
        w.error = Fault('enough')
        uc.emu_stop()

    caller, state_create = base + names['nvc0_program_translate'], base + names['nvc0_sp_state_create']
    for hook, begin, end in ((begins, base + names['nv50_ir_generate_code'], 0), (ends, caller, 0x1000), (enters, caller, 0), (leaves, state_create, 0x200), (enough, base + names['nvc0_draw_vbo'], 0)):
        w.uc.hook_add(UC_HOOK_CODE, hook, begin=begin, end=begin + end)
    try:
        w.call(w.entry)
    except Fault as e:
        if str(e) != 'enough':
            raise
    return dict(zip(ORDER, got[-len(ORDER):]))


def nothing(*a):
    raise Unknown(f'asks for {[hex(x) if isinstance(x, int) else x for x in a]}')


def pixel(code, x, y, values=(), constants=nothing, texture=None, triangle=0, front=True):
    """The colour of the dot x, y; None if it is thrown away. values: what comes from the corners, all with w = 1"""
    def attribute(at, vertex):
        place = {0x70: x + 0.5, 0x74: y + 0.5, 0x78: 0.0, 0x7c: 1.0}
        if at in place:
            return u32(place[at])
        if at in (0x60, 0x3fc):
            return triangle if at == 0x60 else 0xffffffff * front
        i = (at - VALUE) // 4
        return u32(values[i]) if 0 <= i < len(values) else nothing('attribute', at)
    t = Thread(code, constants, attribute, texture).run()
    pixel.seen |= t.seen
    pixel.steps = max(pixel.steps, t.steps)
    return None if t.out is None else [f32(t.reg(k)) for k in range(4)]


pixel.seen, pixel.steps = set(), 0


def flow_must(x, y):
    k = x & 7
    return [[10, 20, 20, 35, 5, 99, 60, 99][k], 38 + k, 0 if y >= 16 else k if x & 3 == 3 else 3 + 2 * (x & 3), 0 if y >= 16 else k * k + 1]


def small_dot(x, y):
    return [(x * 50 + 10) / 255, (y * 40 + x + 20) / 255, (200 - x * 16 - y * 3) / 255, 1.0]


def lookup_must(x, y):
    x, y = x & 3, y & 3
    return [small_dot(x, y)[2], small_dot(min(x + 1, 3), y)[1], small_dot(x, y)[0], 4041]


def picture(q):
    """A picture of 4 x 4 in one size as picture 1, asked with sampler 0; handles as the driver would write them"""
    if q['handle'] & 0xfffff != 101 or q['kind'] not in ('dot', 'size') and q['handle'] >> 20 != 50:
        raise Unknown(f'the wrong picture or sampler: {q["handle"]:#x}')
    if q['kind'] == 'size':
        return [4, 4, 1, 1]
    if f32(q.get('level', 0)) != 0 or any(q.get('slopes', [])):
        raise Unknown(f'level or slopes: {q}')
    x, y = (q['at'] if q['kind'] == 'dot' else [math.floor(f32(v) * 4) for v in q['at']])
    x, y = (min(max(v + q['offset'][i], 0), 3) for i, v in enumerate((x, y)))
    return [u32(v) for v in small_dot(x, y)]


def two(q):
    """A picture of 2 x 2 as picture 0, asked the plain way"""
    if q['kind'] != 'tex' or q['handle'] != (100 | 50 << 20):
        raise Unknown(f'not the plain question: {q}')
    x, y = (min(max(math.floor(f32(v) * 2), 0), 1) for v in q['at'])
    return [u32(float(v)) for v in ((1, 0, 0, 1), (0, 1, 0, 1), (0, 0, 1, 1), (1, 1, 1, 1))[x + 2 * y]]


def handles(buffer, at):
    slot = at // 4 - 8
    return 100 + slot | 50 + slot << 20 if buffer == 15 and 0 <= slot < 32 else nothing('constant', buffer, at)


def near(a, b):
    return a is not None and all(abs(x - y) < 1e-3 for x, y in zip(a, b))


def corners(code, given, number=0, copy=0):
    """The vertex shader: given numbers in, numbers out by their address"""
    unit = lambda buffer, at: u32(float(at // 16 == at // 4 % 4)) if buffer == 0 and at < 64 else nothing('constant', buffer, at)
    t = Thread(code, unit, lambda at, vertex: {0x2fc: number, 0x2f8: copy}[at] if at in (0x2f8, 0x2fc) else u32(given[(at - 0x80) // 4])).run()
    return {at: f32(v) for at, v in t.out.items()}


def shapes(code, triangle):
    """The geometry shader: three corners in, lists of corners out"""
    t = Thread(code, nothing, lambda at, vertex: u32(triangle[vertex][at]), system={0x11: 0}).run()
    return [[{at: f32(v) for at, v in c.items()} for c in p] for p in t.primitives if p]


def look(have):
    """All comparisons; a list of (name, what is wrong)"""
    bad = []

    def compare(name, function):
        try:
            wrong = function()
        except (Unknown, KeyError, IndexError) as e:
            wrong = f'{type(e).__name__} {e}'
        bad.append((name, wrong))

    def dots(must, make, places):
        for x, y in places:
            v = make(x, y)
            if not near(v, must(x, y)):
                return f'{x},{y} is {v} and not {must(x, y)}'

    def through():
        given = [0.25, -0.5, 0.75, 1.0, 5.0, 6.0, 7.0, 8.0]
        out = corners(have['vs'], given)
        want = dict(zip([0x70, 0x74, 0x78, 0x7c, VALUE, VALUE + 4, VALUE + 8, VALUE + 12], given))
        return None if out == want else f'{out}'

    def shape():
        t = [{0x70: a, 0x74: b, 0x78: 0.0, 0x7c: 1.0, VALUE: c, VALUE + 4: 0.0, VALUE + 8: 0.0, VALUE + 12: 1.0} for a, b, c in ((-0.5, 0.5, 1.0), (0.5, 0.5, 2.0), (-0.5, -0.5, 3.0))]
        out = shapes(have['gs'], t)
        want = [t + [{**t[1], 0x74: -0.5}]]
        return None if out == want else f'{out}'

    def numbers():
        for k, want in enumerate(([-1, 1, 0, 1, 1, 0, 0, 1], [3, 1, 0, 1, 1, 2, 0, 1], [-1, -3, 0, 1, 1, 0, 2, 1])):
            out = list(corners(have['vs_number'], [], k).values())
            if not near(out, want):
                return f'corner {k}: {out}'

    def mixed():
        given = [None] * 4 + [0.25, -0.5, 0.75, 1.0, 5.0, 6.0, 7.0, 8.0]
        out = list(corners(have['vs_mixed'], given, 4, 6).values())
        return None if near(out, [0.25, -0.5, 0.75, 1.0, 5.5, 9.0, 7.0, 8.0]) else f'{out}'

    def side():
        for triangle, front in ((0, True), (1, False), (3, True), (2, False)):
            out = pixel(have['ps_side'], 5, 5, triangle=triangle, front=front)
            if not near(out, [0.25 + triangle / 4, front, not front, 1]):
                return f'triangle {triangle}, front {front}: {out}'

    def alone():
        for triangle, front in ((0, True), (1, False), (3, True), (2, False)):
            out = pixel(have['ps_which'], 5, 5, triangle=triangle, front=front), pixel(have['ps_face'], 5, 5, triangle=triangle, front=front)
            if not near(out[0], [0.25 + triangle / 4, 0, 0, 1]) or not near(out[1], [0, front, not front, 1]):
                return f'triangle {triangle}, front {front}: {out}'

    def heads():
        return '; '.join(f'{n}: {x}' for n, code in have.items() for x in header.wrong(code.head, code)) or None

    all_dots = [(x, y) for y in range(32) for x in range(32)]
    compare('corners go through', through)
    compare('a colour goes through', lambda: dots(lambda x, y: [x / 32, y / 32, 0.5, 1.0], lambda x, y: pixel(have['ps_colour'], x, y, [x / 32, y / 32, 0.5, 1.0]),
                                                  all_dots[::37]))
    compare('switches, an early return and tables', lambda: dots(flow_must, lambda x, y: pixel(have['ps_flow'], x, y, constants=flow_table), all_dots[::3]))
    compare('a picture asked in every way', lambda: dots(lookup_must, lambda x, y: pixel(have['ps_lookup'], x, y, constants=handles, texture=picture), all_dots[::3]))
    compare('a picture asked the plain way', lambda: dots(lambda x, y: [[1, 0, 0, 1], [0, 1, 0, 1], [0, 0, 1, 1], [1, 1, 1, 1]][(x > 15) + 2 * (y > 15)],
            lambda x, y: pixel(have['ps_picture'], x, y, [(x + 0.5) / 32, (y + 0.5) / 32], constants=handles, texture=two), all_dots[::13]))
    compare('a loop, a division, root, power, logarithm, sine', lambda: dots(lambda x, y: [0, 0, 0, 1], lambda x, y: pixel(have['ps_sums'], x, y, [x / 32, y / 32]), all_dots[::37]))
    compare('a triangle becomes a parallelogram', shape)
    compare('corners from their numbers', numbers)
    compare('numbers and data of the corners', mixed)
    compare('which triangle, which side', side)
    compare('the same one by one', alone)
    compare('the heads of the programs', heads)
    return bad


def flow_table(buffer, at):
    return nothing('constant', buffer, at)


def main():
    folder = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(dir='/var/tmp') as t:
        layout = layouts.read(Path(t))
    have = collect(folder, layout)
    wrong = 0
    for name, what in look(have):
        wrong += what is not None
        print('NOT' if what else 'OK ', name, *([f'\n      {what}'] if what else []))
    print(f'{len(have)} programs, {len(pixel.seen)} kinds of instructions, at most {pixel.steps} steps for a dot')
    return bool(wrong)


if __name__ == '__main__':
    raise SystemExit(main())
