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
NEWER = ['vs_high', 'ps_gather', 'ps_lod', 'ps_about', 'ps_samples', 'ps_number', 'ps_place', 'ps_covered', 'ps_mask', 'ps_cube', 'ps_two']    # and those for 10.1


class Program(bytes):
    head = b''


def find_head(w, notes):
    """The head in the driver's notes about a program (struct nvc0_program): the only place that begins like one"""
    memory = w.read(notes, 700)
    at = [i for i in range(0, len(memory) - 80, 4) if struct.unpack_from('<I', memory, i)[0] & 0x203ff in (0x20061, 0x20062)]
    if len(at) != 1:
        raise Fault(f'{len(at)} places look like the head of a program')
    return memory[at[0]:at[0] + 80]


def collect(folder, layout, newer=False):
    """Runs the test program up to its first draw; every program that has been compiled by then"""
    w, order = check.start(folder, layout, 'newer' if newer else 'direct'), ORDER + NEWER if newer else ORDER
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
    return dict(zip(order, got[-len(order):]))


def nothing(*a):
    raise Unknown(f'asks for {[hex(x) if isinstance(x, int) else x for x in a]}')


def pixel(code, x, y, values=(), constants=nothing, texture=None, triangle=0, front=True, system=None, numbers=4, where=None):
    """The colour of the dot x, y; None if it is thrown away. values: what comes from the corners, all with w = 1. numbers: more than the four of
    one colour, as they are; where: takes for each input at which part of the dot the program asks for it"""
    def attribute(at, vertex):
        place = {0x70: x + 0.5, 0x74: y + 0.5, 0x78: 0.0, 0x7c: 1.0}
        if at in place:
            return u32(place[at])
        if at in (0x60, 0x3fc):
            return triangle if at == 0x60 else 0xffffffff * front
        i = (at - VALUE) // 4
        return u32(values[i]) if 0 <= i < len(values) else nothing('attribute', at)
    t = Thread(code, constants, attribute, texture, system).run()
    pixel.seen |= t.seen
    pixel.steps = max(pixel.steps, t.steps)
    if where is not None:
        where.update(t.where)
    return None if t.out is None else [f32(t.reg(k)) for k in range(4)] if numbers == 4 else [t.reg(k) for k in range(numbers)]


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


# ------------------------------------------------------------------ Direct3D 10.1
PLACES = [(-0.125, -0.375), (0.375, -0.125), (-0.375, 0.125), (0.125, 0.375)]


def gather_red(x, y):
    return (min(max(x, 0), 3) * 40 + min(max(y, 0), 3) * 11 + 7) / 255


def gather_must(x, y):
    i, j = x & 3, y & 3
    a = [gather_red(*p) for p in ((i, j + 1), (i + 1, j + 1), (i + 1, j), (i, j))]
    b = [gather_red(*p) for p in ((i + 1, j), (i + 2, j), (i + 2, j - 1), (i + 1, j - 1))]
    return [p + 10 * q for p, q in zip(a, reversed(b))]


def neighbours(q):
    """Picture 1 of 4 x 4, four dots of it at once: below left, below right, above right, above left"""
    if q['kind'] != 'gather' or q['handle'] != (101 | 50 << 20) or q['part']:
        raise Unknown(f'not the four neighbours: {q}')
    x, y = (math.floor(f32(v) * 4 - 0.5) + q['offset'][i] for i, v in enumerate(q['at']))
    return [u32(gather_red(*p)) for p in ((x, y + 1), (x + 1, y + 1), (x + 1, y), (x, y))]


def sizes(q):
    """Picture 0 with 64 dots and four sizes on 32 dots of the target; the chip says both numbers in steps of 1/256, first the one without limits"""
    if q['kind'] != 'fits' or q['handle'] != (100 | 50 << 20):
        raise Unknown(f'not which size fits: {q}')
    level = 1.0 if abs(f32(q['at'][0]) - sizes.at) < 1e-6 else 4.0 if abs(f32(q['at'][0]) - 8 * sizes.at) < 1e-5 else nothing(q)
    return [int(level * 256) & 0xffff, int(min(max(level, 0), 3) * 256), 0, 0]


def samples(q):
    """Picture 0 with four samples for each dot; their red says which dot and which sample it is"""
    if q['handle'] & 0xfffff != 100:
        raise Unknown(f'the wrong picture: {q["handle"]:#x}')
    if q['kind'] == 'type':
        return [nothing, nothing, 4, nothing]
    if q['kind'] != 'dot' or q['sample'] > 3:
        raise Unknown(f'not a sample: {q}')
    return [u32(float(q['at'][0] + 100 * q['at'][1] + 10000 * q['sample']))] + [0xdead] * 3


def about(count):
    return lambda buffer, at: count if (buffer, at) == (15, 0x220) else handles(buffer, at)


def cubes(q):
    """Picture 0 with two cubes: which side is it"""
    if q['handle'] != (100 | 50 << 20) or q['kind'] not in ('level', 'zero') or f32(q.get('level', 0)):
        raise Unknown(f'not the cubes: {q}')
    v = [f32(a) for a in q['at']]
    way = max(range(3), key=lambda i: abs(v[i]))
    if sorted(map(abs, v)) != [0, 0, 1]:
        return [u32(-1.0)] * 4
    return [u32(c) for c in cube_dot(q['row'] * 6 + 2 * way + (v[way] < 0))]


def cube_dot(layer):
    return [(layer * 20 + 5) / 255, (255 - layer * 20) / 255, layer * 3 / 255, 1.0]


def look_newer(have):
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
            if not near(v, must(x, y)) or len(v) != len(must(x, y)):
                return f'{x},{y} is {v} and not {must(x, y)}'

    def high():
        given = [None] * 80 + [0.25, -0.5, 0.75, 1.0, 5.0, 6.0, 7.0, 8.0]
        out = list(corners(have['vs_high'], given).values())
        return None if near(out, given[80:]) else f'{out}'

    def lod(x, y):
        sizes.at = (x + 0.5) / 32
        return pixel(have['ps_lod'], x, y, [(x + 0.5) / 32, (y + 0.5) / 32], constants=handles, texture=sizes)

    def number():
        for k in range(4):
            out = pixel(have['ps_number'], 5, 5, system={('dot', 5): k})
            if not near(out, [0.2 * (k + 1), 0, 0, 1]):
                return f'sample {k}: {out}'

    def place(name):                                                         # the chip runs it for each sample and takes the value there: the same word for both
        where = {}
        out = pixel(have[name], 5, 5, [(5 + 0.375) / 32, (5 + 0.875) / 32], where=where)
        if not near(out, [0.375, 0.875, 1, 1]) or [where.get(VALUE + 4 * i) for i in range(2)] != [1, 1]:
            return f'{out}, taken at {where}'

    def middle():
        where = {}
        pixel(have['ps_colour'], 5, 5, [1.0] * 4, where=where)
        return None if {where.get(VALUE + 4 * i) for i in range(4)} == {0} else f'{where}'

    def mask():
        for x in range(4):
            out = pixel(have['ps_mask'], x, 0, [0.25, 0.5, 0.75, 1.0], numbers=5)
            if not near([f32(v) for v in out[:4]], [0.25, 0.5, 0.75, 1.0]) or out[4] != 1 << x:
                return f'dot {x}: {out}'

    def two_targets():
        out = pixel(have['ps_two'], 0, 0, [0.25, 0.5, 0.75, 1.0], numbers=8)
        return None if [f32(v) for v in out] == [0.25, 0.5, 0.75, 1.0] * 2 else f'{out}'

    def heads():
        out = [f'{n}: {x}' for n, code in have.items() for x in header.wrong(code.head, code)]
        out += [f'{n}: says that it writes {what} colours' for n, want in (('ps_two', 0xff), ('ps_mask', 0xf), ('ps_number', 0xf))
                if (what := struct.unpack_from('<I', have[n].head, 72)[0]) != want]
        out += [f'{n}: samples {header.bits(have[n].head, 608, 1)}' for n in NEWER[1:] if header.bits(have[n].head, 608, 1) != (n == 'ps_mask')]
        return '; '.join(out) or None

    every = [(x, y) for y in range(32) for x in range(32)]
    compare('corners in the registers 20 and 21', high)
    compare('four neighbours at once', lambda: dots(gather_must, lambda x, y: pixel(have['ps_gather'], x, y, constants=handles, texture=neighbours), every[:4] + every[::11]))
    compare('which size fits', lambda: dots(lambda x, y: [1, 1, 3, 4], lod, every[::97]))
    for count in (1, 2, 4):
        compare(f'how many samples and where, {count} drawn into', lambda: dots(
            lambda x, y: [4, count, *(PLACES[x & 3] if y < 16 or count == 4 else [(x & 1) / 2 - 0.25] * 2 if count == 2 and x & 3 < 2 else (0, 0))],
            lambda x, y: pixel(have['ps_about'], x, y, constants=about(count), texture=samples), every[:4] + every[500:560:7]))
    compare('all samples of a dot', lambda: dots(lambda x, y: [x + 100 * y + 10000 * k for k in range(4)], lambda x, y: pixel(
        have['ps_samples'], x, y, constants=handles, texture=samples), every[::29]))
    compare('which sample it is', number)
    compare('a value at each sample', lambda: place('ps_place'))
    compare('a value at a place that is covered', lambda: place('ps_covered'))
    compare('others are taken in the middle', middle)
    compare('which samples are written', mask)
    compare('two cubes', lambda: dots(lambda x, y: cube_dot((x & 1) * 6 + (y & 7)) if y & 7 < 6 else [0] * 4,
                                      lambda x, y: pixel(have['ps_cube'], x, y, constants=handles, texture=cubes), every[::3]))
    compare('two targets', two_targets)
    compare('the heads of the programs', heads)
    return bad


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
    have, new = collect(folder, layout), collect(folder, layout, True)
    wrong = 0
    print(f'the programs for 10.0 are {"the same" if all(new[n] == have[n] for n in ORDER) else "others"} on a device for 10.1')
    for name, what in look(have) + look_newer(new):
        wrong += what is not None
        print('NOT' if what else 'OK ', name, *([f'\n      {what}'] if what else []))
    print(f'{len(have)} programs, {len(pixel.seen)} kinds of instructions, at most {pixel.steps} steps for a dot')
    return bool(wrong)


if __name__ == '__main__':
    raise SystemExit(main())
