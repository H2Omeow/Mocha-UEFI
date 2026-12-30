#!/usr/bin/python3 -B
"""Puts the shaders of the test program together, because there is no Microsoft shader compiler here: writes shaders.h.

Each shader is made in both forms: the bare words that a driver gets from Direct3D, and the file that a program hands to
Direct3D (DXBC: the words, the names of the inputs and outputs, and a checksum). --known FILE... tries the checksum on the
finished shaders inside Windows' own files."""
import math
import struct
import sys
from pathlib import Path

# d3d11TokenizedProgramFormat.hpp
OP = dict(add=0, and_=1, break_=2, breakc=3, case=6, continue_=7, cut=9, default=10, emit=19, endswitch=23, ftou=28, customdata=53,
          sample_d=73, sample_b=74, switch=76, uge=80, utof=86, dcl_gs_output=92, dcl_gs_input=93, dcl_max_output=94, dcl_input_siv=97, dcl_indexable_temp=105,
           discard=13, div=14, dp3=16, dp4=17, else_=18, endif=21, endloop=22, exp=25, frc=26, ftoi=27, ge=29, iadd=30, if_=31, ige=33,
          itof=43, ld=45, log=47, loop=48, lt=49, mad=50, min=51, max=52, mov=54, movc=55, mul=56, resinfo=61, ret=62, rsq=68, sample=69, sample_l=72, sqrt=75, sincos=77,
          dcl_resource=88, dcl_cb=89, dcl_sampler=90, dcl_input=95, dcl_input_sgv=96, dcl_input_ps=98, dcl_input_ps_sgv=99, dcl_input_ps_siv=100, dcl_output=101,
          dcl_output_siv=103, dcl_temps=104, ishl=41, ld_ms=46, lod=108, gather4=109, samplepos=110, sampleinfo=111)
R, V, O, X, IMM, S, T, CB, ICB = 0, 1, 2, 3, 4, 6, 7, 8, 9
POSITION, VERTEX_ID, PRIMITIVE_ID, INSTANCE_ID, FRONT, SAMPLE = 1, 6, 7, 8, 9, 10
RASTERIZER, COVERAGE = 14, 15


def mask(kind, n, m='xyzw'):
    return [2 | sum(16 << 'xyzw'.index(c) for c in m) | kind << 12 | 1 << 20, n]


def src(kind, n, sw='xyzw', second=None, minus=False):
    sw = sw if len(sw) == 4 else sw + sw[-1] * (4 - len(sw))
    word = 2 | 1 << 2 | sum('xyzw'.index(c) << 4 + 2 * i for i, c in enumerate(sw)) | kind << 12 | (1 if second is None else 2) << 20
    out = [word | 1 << 31, 1 | 1 << 6] if minus else [word]
    return out + [n] + ([] if second is None else [second])


def bare(kind, n):
    return [kind << 12 | 1 << 20, n]


def imm(*v):
    v = v * 4 if len(v) == 1 else v
    return [2 | 1 << 2 | 0xe4 << 4 | IMM << 12] + [struct.unpack('<I', struct.pack('<f', x))[0] if isinstance(x, float) else x & 0xffffffff for x in v]


def swizzle(sw):
    return 2 | 1 << 2 | sum('xyzw'.index(c) << 4 + 2 * i for i, c in enumerate(sw))


def one(kind, n, c):
    """one component"""
    return [2 | 2 << 2 | 'xyzw'.index(c) << 4 | kind << 12 | 1 << 20, n]


def table(n, sw, index):
    """x<n>[index], the index being a component of a register"""
    return [swizzle(sw) | X << 12 | 2 << 20 | 2 << 25, n] + index


def place(n, k):
    """x<n>[k], to be written"""
    return [2 | 15 << 4 | X << 12 | 2 << 20, n, k]


def corner(vertex, n, minus=False):
    """input n of one corner of the triangle"""
    return src(V, vertex, second=n, minus=minus)


def every(count, n):
    """input n of all corners, to be declared"""
    return [2 | 15 << 4 | V << 12 | 2 << 20, count, n]


def null():
    return [13 << 12]


def op(name, *operands, flags=0, offset=None):
    words = [w for o in operands for w in o]
    if offset:
        words = [1 | sum((v & 15) << 9 + 4 * i for i, v in enumerate(offset))] + words
        flags |= 1 << 31
    return [OP[name] | flags | len(words) + 1 << 24] + words


SAT, NONZERO = 1 << 13, 1 << 18
LINEAR, FLAT, SAME, CENTROID, EACH = 2 << 11, 4 << 11, 1 << 11, 3 << 11, 6 << 11        # SAME: no way between the corners; EACH: at the sample


def program(kind, *parts, minor=0):
    words = [w for p in parts for w in p]
    return [kind << 16 | 0x40 | minor, len(words) + 2] + words


def number(v):
    """a number that is not part of four"""
    return [0x4001, v]


PS, VS, GS = 0, 1, 2

# one matrix in a constant buffer, one other value handed through
vs = program(VS,
             op('dcl_cb', src(CB, 0, second=4)),
             op('dcl_input', mask(V, 0)), op('dcl_input', mask(V, 1)),
             op('dcl_output_siv', mask(O, 0), [POSITION]), op('dcl_output', mask(O, 1)),
             op('dp4', mask(O, 0, 'x'), src(V, 0), src(CB, 0, second=0)),
             op('dp4', mask(O, 0, 'y'), src(V, 0), src(CB, 0, second=1)),
             op('dp4', mask(O, 0, 'z'), src(V, 0), src(CB, 0, second=2)),
             op('dp4', mask(O, 0, 'w'), src(V, 0), src(CB, 0, second=3)),
             op('mov', mask(O, 1), src(V, 1)), op('ret'))
ps_colour = program(PS, op('dcl_input_ps', mask(V, 1), flags=LINEAR), op('dcl_output', mask(O, 0)),
                    op('mov', mask(O, 0), src(V, 1)), op('ret'))
ps_picture = program(PS, op('dcl_sampler', bare(S, 0)), op('dcl_resource', bare(T, 0), [0x5555], flags=3 << 11),
                     op('dcl_input_ps', mask(V, 1, 'xy'), flags=LINEAR), op('dcl_output', mask(O, 0)),
                     op('sample', mask(O, 0), src(V, 1, 'xyxx'), src(T, 0), bare(S, 0)), op('ret'))
# Arithmetic of every kind the compiler has to spread over instructions: a loop, a branch, a division, a sine. The answers are
# known beforehand; the picture is the difference from them: black where the unit counts right.
ps_sums = program(PS, op('dcl_input_ps', mask(V, 1), flags=LINEAR), op('dcl_output', mask(O, 0)), op('dcl_temps', [3]),
                  op('mov', mask(R, 0), imm(0, 0, 0, 0)),                       # r0.x: sum, r0.y: counter
                  op('loop'),
                  op('ige', mask(R, 0, 'z'), src(R, 0, 'y'), imm(10)),
                  op('breakc', src(R, 0, 'z')[:0] + [2 | 2 << 2 | 2 << 4 | R << 12 | 1 << 20, 0], flags=NONZERO),
                  op('iadd', mask(R, 0, 'y'), src(R, 0, 'y'), imm(1)),
                  op('itof', mask(R, 0, 'w'), src(R, 0, 'y')),
                  op('add', mask(R, 0, 'x'), src(R, 0, 'x'), src(R, 0, 'w')),
                  op('endloop'),                                                # x = 55
                  op('div', mask(R, 1, 'x'), src(R, 0, 'x'), imm(11.0)),        # 5
                  op('sqrt', mask(R, 1, 'y'), imm(16.0)),                       # 4
                  op('exp', mask(R, 1, 'z'), imm(3.0)),                         # 8
                  op('log', mask(R, 1, 'w'), imm(32.0)),                        # 5
                  op('sincos', mask(R, 2, 'x'), mask(R, 2, 'y'), imm(math.pi / 6)),      # 0.5, 0.866
                  op('add', mask(R, 1), src(R, 1), imm(-5.0, -4.0, -8.0, -5.0)),
                  op('add', mask(R, 2, 'xy'), src(R, 2, 'xy'), imm(-0.5, -math.sqrt(3) / 2, 0.0, 0.0)),
                  op('lt', mask(R, 0, 'z'), src(V, 1, 'x'), imm(0.5)),
                  op('if_', [2 | 2 << 2 | 2 << 4 | R << 12 | 1 << 20, 0], flags=NONZERO),
                  op('mov', mask(O, 0, 'x'), src(R, 1, 'x')),
                  op('else_'),
                  op('mov', mask(O, 0, 'x'), src(R, 1, 'w')),
                  op('endif'),
                  op('add', mask(O, 0, 'y'), src(R, 1, 'y'), src(R, 1, 'z')),
                  op('add', mask(O, 0, 'z'), src(R, 2, 'x'), src(R, 2, 'y')),
                  op('mov', mask(O, 0, 'w'), imm(1.0)), op('ret'))
# The ways through a program: a switch with its default in the middle and one case that runs into the next, a continue out of a switch, a
# return before the end, tables read at a place that is only known while drawing. mochad3d.c knows what comes out.
ps_flow = program(PS,
                  [OP['customdata'] | 3 << 11, 2 + 32] + [w for k in range(8) for w in imm(0.0, float(k * k + 1), 0.0, 0.0)[1:]],
                  op('dcl_input_ps_siv', mask(V, 0, 'xy'), [POSITION], flags=FLAT), op('dcl_output', mask(O, 0)), op('dcl_temps', [3]),
                  op('dcl_indexable_temp', [0, 4, 4]),
                  op('ftou', mask(R, 0, 'xy'), src(V, 0, 'xyxx')),
                  op('and_', mask(R, 0, 'z'), src(R, 0, 'xxxx'), imm(7)),
                  op('mov', mask(R, 1), imm(0.0)),
                  op('switch', one(R, 0, 'z')),
                  op('case', imm(0)), op('mov', mask(R, 1, 'x'), imm(10.0)), op('break_'),
                  op('case', imm(1)), op('case', imm(2)), op('mov', mask(R, 1, 'x'), imm(20.0)), op('break_'),
                  op('case', imm(3)), op('mov', mask(R, 1, 'x'), imm(30.0)),
                  op('case', imm(4)), op('add', mask(R, 1, 'x'), src(R, 1, 'xxxx'), imm(5.0)), op('break_'),
                  op('default'), op('mov', mask(R, 1, 'x'), imm(99.0)), op('break_'),
                  op('case', imm(6)), op('mov', mask(R, 1, 'x'), imm(60.0)), op('break_'),
                  op('endswitch'),
                  op('mov', mask(R, 2), imm(0)),
                  op('loop'),
                  op('ige', mask(R, 2, 'y'), src(R, 2, 'xxxx'), imm(4)),
                  op('breakc', one(R, 2, 'y'), flags=NONZERO),
                  op('mov', mask(R, 2, 'z'), src(R, 2, 'xxxx')),
                  op('iadd', mask(R, 2, 'x'), src(R, 2, 'xxxx'), imm(1)),
                  op('switch', one(R, 2, 'z')),
                  op('case', imm(1)), op('continue_'),
                  op('default'), op('itof', mask(R, 2, 'w'), src(R, 2, 'xxxx')),
                  op('add', mask(R, 1, 'y'), src(R, 1, 'yyyy'), src(R, 2, 'wwww')), op('break_'),
                  op('endswitch'),
                  op('add', mask(R, 1, 'y'), src(R, 1, 'yyyy'), imm(10.0)),
                  op('endloop'),                                                # 38
                  op('utof', mask(R, 2, 'w'), src(R, 0, 'zzzz')),
                  op('add', mask(R, 1, 'y'), src(R, 1, 'yyyy'), src(R, 2, 'wwww')),
                  op('uge', mask(R, 0, 'w'), src(R, 0, 'yyyy'), imm(16)),
                  op('if_', one(R, 0, 'w'), flags=NONZERO), op('mov', mask(O, 0), src(R, 1)), op('ret'), op('endif'),
                  op('mov', place(0, 0), imm(3.0)), op('mov', place(0, 1), imm(5.0)),
                  op('mov', place(0, 2), imm(7.0)), op('mov', place(0, 3), src(R, 2, 'wwww')),
                  op('and_', mask(R, 0, 'w'), src(R, 0, 'xxxx'), imm(3)),
                  op('mov', mask(R, 1, 'z'), table(0, 'xxxx', one(R, 0, 'w'))),
                  op('mov', mask(R, 1, 'w'), [swizzle('yyyy') | ICB << 12 | 1 << 20 | 2 << 22] + one(R, 0, 'z')),
                  op('mov', mask(O, 0), src(R, 1)), op('ret'))
# Every way to ask a picture for a dot: picture 1 with sampler 0, the colours in another order for one of them.
ps_lookup = program(PS, op('dcl_sampler', bare(S, 0)), op('dcl_resource', bare(T, 1), [0x5555], flags=3 << 11),
                    op('dcl_input_ps_siv', mask(V, 0, 'xy'), [POSITION], flags=FLAT), op('dcl_output', mask(O, 0)), op('dcl_temps', [6]),
                    op('ftou', mask(R, 0, 'xy'), src(V, 0, 'xyxx')),
                    op('and_', mask(R, 0, 'xy'), src(R, 0, 'xyxx'), imm(3)),
                    op('mov', mask(R, 0, 'zw'), imm(0)),
                    op('utof', mask(R, 1, 'xy'), src(R, 0, 'xyxx')),
                    op('mad', mask(R, 1, 'xy'), src(R, 1, 'xyxx'), imm(0.25), imm(0.125)),
                    op('sample_l', mask(R, 2), src(R, 1, 'xyxx'), src(T, 1, 'zyxw'), bare(S, 0), imm(0.0)),
                    op('sample_b', mask(R, 3), src(R, 1, 'xyxx'), src(T, 1), bare(S, 0), imm(0.0)),
                    op('sample_d', mask(R, 4), src(R, 1, 'xyxx'), src(T, 1), bare(S, 0), imm(0.0), imm(0.0)),
                    op('add', mask(R, 3, 'x'), src(R, 3, 'xxxx'), src(R, 4, 'xxxx', minus=True)),
                    op('add', mask(O, 0, 'x'), src(R, 2, 'xxxx'), src(R, 3, 'xxxx')),           # blue
                    op('sample_l', mask(R, 5), src(R, 1, 'xyxx'), src(T, 1), bare(S, 0), imm(0.0), offset=(1, 0, 0)),
                    op('mov', mask(O, 0, 'y'), src(R, 5, 'yyyy')),                              # green of the right neighbour
                    op('ld', mask(R, 5), src(R, 0), src(T, 1)),
                    op('mov', mask(O, 0, 'z'), src(R, 5, 'xxxx')),                              # red
                    op('resinfo', mask(R, 5), imm(0), src(T, 1), flags=2 << 11),
                    op('utof', mask(R, 5), src(R, 5)),
                    op('mad', mask(R, 5, 'x'), src(R, 5, 'xxxx'), imm(100.0), src(R, 5, 'yyyy')),
                    op('mad', mask(O, 0, 'w'), src(R, 5, 'xxxx'), imm(10.0), src(R, 5, 'wwww')),   # (100 w + h) 10 + number of sizes
                    op('ret'))
# a triangle becomes the parallelogram around it
gs = program(GS, op('dcl_input_siv', every(3, 0), [POSITION]), op('dcl_input', every(3, 1)), op('dcl_temps', [1]),
             op('dcl_gs_input', flags=3 << 11), op('dcl_gs_output', flags=5 << 11),
             op('dcl_output_siv', mask(O, 0), [POSITION]), op('dcl_output', mask(O, 1)), op('dcl_max_output', [4]),
             *[w for k in range(3) for w in (op('mov', mask(O, 0), corner(k, 0)), op('mov', mask(O, 1), corner(k, 1)), op('emit'))],
             op('add', mask(R, 0), corner(1, 0), corner(2, 0)), op('add', mask(O, 0), src(R, 0), corner(0, 0, minus=True)),
             op('mov', mask(O, 1), corner(1, 1)), op('emit'), op('cut'), op('ret'))
# no corner has any data: a triangle over everything, made from the number of the corner
vs_number = program(VS, op('dcl_input_sgv', mask(V, 0, 'x'), [VERTEX_ID]),
                    op('dcl_output_siv', mask(O, 0), [POSITION]), op('dcl_output', mask(O, 1)), op('dcl_temps', [1]),
                    op('and_', mask(R, 0, 'xy'), src(V, 0, 'xxxx'), imm(1, 2, 0, 0)),
                    op('utof', mask(R, 0, 'xy'), src(R, 0, 'xyxx')),
                    op('mad', mask(O, 0, 'xy'), src(R, 0, 'xyxx'), imm(4.0, -2.0, 0.0, 0.0), imm(-1.0, 1.0, 0.0, 0.0)),
                    op('mov', mask(O, 0, 'zw'), imm(0.0, 0.0, 0.0, 1.0)),
                    op('mad', mask(O, 1), src(R, 0, 'xxyy'), imm(0.0, 2.0, 1.0, 0.0), imm(1.0, 0.0, 0.0, 1.0)), op('ret'))
# the number of the corner in front of its data, and the number of the copy behind: the layout begins with register 1
vs_mixed = program(VS, op('dcl_input_sgv', mask(V, 0, 'x'), [VERTEX_ID]), op('dcl_input', mask(V, 1)), op('dcl_input', mask(V, 2)),
                   op('dcl_input_sgv', mask(V, 3, 'x'), [INSTANCE_ID]),
                   op('dcl_output_siv', mask(O, 0), [POSITION]), op('dcl_output', mask(O, 1)), op('dcl_temps', [1]),
                   op('utof', mask(R, 0, 'x'), src(V, 0, 'xxxx')), op('utof', mask(R, 0, 'y'), src(V, 3, 'xxxx')),
                   op('mov', mask(O, 0), src(V, 1)),
                   op('mad', mask(O, 1), src(R, 0, 'xyxy'), imm(0.125, 0.5, 0.0, 0.0), src(V, 2)), op('ret'))
# which triangle it is and which side of it is seen, both in one register as Microsoft's compiler does it
ps_side = program(PS, op('dcl_input_ps_sgv', mask(V, 2, 'x'), [PRIMITIVE_ID], flags=FLAT), op('dcl_input_ps_sgv', mask(V, 2, 'y'), [FRONT], flags=FLAT),
                  op('dcl_output', mask(O, 0)), op('dcl_temps', [1]),
                  op('utof', mask(R, 0, 'x'), src(V, 2, 'xxxx')),
                  op('mad', mask(O, 0, 'x'), src(R, 0, 'xxxx'), imm(0.25), imm(0.25)),
                  op('movc', mask(O, 0, 'yz'), src(V, 2, 'yyyy'), imm(0.0, 1.0, 0.0, 0.0), imm(0.0, 0.0, 1.0, 0.0)),
                  op('mov', mask(O, 0, 'w'), imm(1.0)), op('ret'))
# the same one by one, so that a chip that does not like one of them says which
ps_which = program(PS, op('dcl_input_ps_sgv', mask(V, 2, 'x'), [PRIMITIVE_ID], flags=FLAT), op('dcl_output', mask(O, 0)), op('dcl_temps', [1]),
                   op('utof', mask(R, 0, 'x'), src(V, 2, 'xxxx')), op('mad', mask(O, 0, 'x'), src(R, 0, 'xxxx'), imm(0.25), imm(0.25)),
                   op('mov', mask(O, 0, 'yzw'), imm(0.0, 0.0, 0.0, 1.0)), op('ret'))
ps_face = program(PS, op('dcl_input_ps_sgv', mask(V, 2, 'x'), [FRONT], flags=FLAT), op('dcl_output', mask(O, 0)),
                  op('movc', mask(O, 0, 'yz'), src(V, 2, 'xxxx'), imm(0.0, 1.0, 0.0, 0.0), imm(0.0, 0.0, 1.0, 0.0)),
                  op('mov', mask(O, 0, 'xw'), imm(0.0, 0.0, 0.0, 1.0)), op('ret'))
# ------------------------------------------------------------------ Direct3D 10.1. The words are as Microsoft's compiler writes them: compared
# with the finished shaders in the tests of Wine (dlls/d3d11/tests/d3d11.c).
IN_PICTURE = [op('dcl_input_ps_siv', mask(V, 0, 'xy'), [POSITION], flags=FLAT), op('dcl_output', mask(O, 0))]
PICTURE, SAMPLES_4, CUBES = 3 << 11, 4 << 11, 10 << 11                             # kinds of pictures
new = lambda *parts: program(PS, *[w for p in parts for w in (p if isinstance(p[0], list) else [p])], minor=1)
# the red of four neighbours at once, and once more one dot further on; the corners between the dots are asked, there is no doubt which four
ps_gather = new(op('dcl_sampler', bare(S, 0)), op('dcl_resource', bare(T, 1), [0x5555], flags=PICTURE), IN_PICTURE, op('dcl_temps', [3]),
                op('ftou', mask(R, 0, 'xy'), src(V, 0, 'xyxx')),
                op('and_', mask(R, 0, 'xy'), src(R, 0, 'xyxx'), imm(3)),
                op('utof', mask(R, 0, 'xy'), src(R, 0, 'xyxx')),
                op('mad', mask(R, 0, 'xy'), src(R, 0, 'xyxx'), imm(0.25), imm(0.25)),
                op('gather4', mask(R, 1), src(R, 0, 'xyxx'), src(T, 1), one(S, 0, 'x')),
                op('gather4', mask(R, 2), src(R, 0, 'xyxx'), src(T, 1, 'wzyx'), one(S, 0, 'x'), offset=(1, -1, 0)),
                op('mad', mask(O, 0), src(R, 2), imm(10.0), src(R, 1)), op('ret'))
# which size of a picture fits: twice as many dots as places, then sixteen times
ps_lod = new(op('dcl_sampler', bare(S, 0)), op('dcl_resource', bare(T, 0), [0x5555], flags=PICTURE), op('dcl_input_ps', mask(V, 1, 'xy'), flags=LINEAR),
             op('dcl_output', mask(O, 0)), op('dcl_temps', [2]),
             op('lod', mask(O, 0, 'xy'), src(V, 1, 'xyxx'), src(T, 0), bare(S, 0)),
             op('mul', mask(R, 0, 'xy'), src(V, 1, 'xyxx'), imm(8.0)),
             op('lod', mask(R, 1, 'yz'), src(R, 0, 'xyxx'), src(T, 0, 'zxyw'), bare(S, 0)),
             op('mov', mask(O, 0, 'zw'), src(R, 1, 'yyyz')), op('ret'))
# how many samples there are and where they lie, of a picture and of what is drawn into
ps_about = new(op('dcl_resource', bare(T, 0), [0x5555], flags=SAMPLES_4), IN_PICTURE, op('dcl_temps', [3]),
               op('ftou', mask(R, 0, 'xy'), src(V, 0, 'xyxx')),
               op('and_', mask(R, 0, 'x'), src(R, 0, 'xxxx'), imm(3)),
               op('sampleinfo', mask(R, 1, 'x'), one(T, 0, 'x'), flags=1 << 11), op('utof', mask(O, 0, 'x'), src(R, 1, 'xxxx')),
               op('sampleinfo', mask(O, 0, 'y'), [2 | 2 << 2 | RASTERIZER << 12]),
               op('samplepos', mask(R, 1, 'xy'), src(T, 0), one(R, 0, 'x')),
               op('samplepos', mask(R, 2, 'xy'), [swizzle('xyxx') | RASTERIZER << 12], one(R, 0, 'x')),
               op('uge', mask(R, 0, 'z'), src(R, 0, 'yyyy'), imm(16)),
               op('movc', mask(O, 0, 'zw'), src(R, 0, 'zzzz'), src(R, 2, 'xxxy'), src(R, 1, 'xxxy')), op('ret'))
# the red of all four samples of a dot
ps_samples = new(op('dcl_resource', bare(T, 0), [0x5555], flags=SAMPLES_4), IN_PICTURE, op('dcl_temps', [3]),
                 op('ftou', mask(R, 0, 'xy'), src(V, 0, 'xyxx')), op('mov', mask(R, 0, 'zw'), imm(0)), op('mov', mask(R, 2, 'x'), number(3)),
                 op('ld_ms', mask(O, 0, 'x'), src(R, 0), src(T, 0, 'xyzw'), number(0)),
                 op('ld_ms', mask(O, 0, 'y'), src(R, 0), src(T, 0, 'yxzw'), number(1)),
                 op('ld_ms', mask(R, 1), src(R, 0), src(T, 0), number(2)), op('mov', mask(O, 0, 'z'), src(R, 1, 'xxxx')),
                 op('ld_ms', mask(R, 1), src(R, 0), src(T, 0), one(R, 2, 'x')), op('mov', mask(O, 0, 'w'), src(R, 1, 'xxxx')), op('ret'))
# once for each sample: which one it is
ps_number = new(op('dcl_input_ps_sgv', mask(V, 2, 'x'), [SAMPLE], flags=SAME), op('dcl_output', mask(O, 0)), op('dcl_temps', [1]),
                op('utof', mask(R, 0, 'x'), src(V, 2, 'xxxx')), op('mad', mask(O, 0), src(R, 0, 'xxxx'), imm(0.2, 0.0, 0.0, 0.0), imm(0.2, 0.0, 0.0, 1.0)), op('ret'))
# where in its dot the value is taken: at the sample itself, or at a place that is covered
where = lambda mode: new(op('dcl_input_ps', mask(V, 1, 'xy'), flags=mode), op('dcl_output', mask(O, 0)), op('dcl_temps', [1]),
                         op('mul', mask(R, 0, 'xy'), src(V, 1, 'xyxx'), imm(32.0)), op('frc', mask(O, 0, 'xy'), src(R, 0, 'xyxx')),
                         op('mov', mask(O, 0, 'zw'), imm(1.0)), op('ret'))
ps_place, ps_covered = where(EACH), where(CENTROID)
# only one sample of each dot is written, another one from dot to dot
ps_mask = new(op('dcl_input_ps_siv', mask(V, 0, 'x'), [POSITION], flags=FLAT), op('dcl_input_ps', mask(V, 1), flags=LINEAR), op('dcl_output', mask(O, 0)),
              op('dcl_output', [COVERAGE << 12]), op('dcl_temps', [1]),
              op('ftou', mask(R, 0, 'x'), src(V, 0, 'xxxx')), op('and_', mask(R, 0, 'x'), src(R, 0, 'xxxx'), imm(3)),
              op('ishl', [1 | COVERAGE << 12], number(1), one(R, 0, 'x')), op('mov', mask(O, 0), src(V, 1)), op('ret'))
# one side of one of several cubes, each side with one direction that points at its middle
ps_cube = new([OP['customdata'] | 3 << 11, 2 + 32] + [w for v in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1), (0, 0, 0), (0, 0, 0))
                                                      for w in imm(*map(float, v), 0.0)[1:]],
              op('dcl_sampler', bare(S, 0)), op('dcl_resource', bare(T, 0), [0x5555], flags=CUBES), IN_PICTURE, op('dcl_temps', [2]),
              op('ftou', mask(R, 0, 'xy'), src(V, 0, 'xyxx')),
              op('and_', mask(R, 0, 'xy'), src(R, 0, 'xyxx'), imm(1, 7, 0, 0)),
              op('mov', mask(R, 1, 'xyz'), [swizzle('xyzx') | ICB << 12 | 1 << 20 | 2 << 22] + one(R, 0, 'y')),
              op('utof', mask(R, 1, 'w'), src(R, 0, 'xxxx')),
              op('ige', mask(R, 0, 'z'), src(R, 0, 'yyyy'), imm(6)),
              op('sample_l', mask(R, 1), src(R, 1), src(T, 0), bare(S, 0), imm(0.0)),
              op('movc', mask(O, 0), src(R, 0, 'zzzz'), imm(0.0), src(R, 1)), op('ret'))
# the same colour for two pictures
ps_two = new(op('dcl_input_ps', mask(V, 1), flags=LINEAR), op('dcl_output', mask(O, 0)), op('dcl_output', mask(O, 1)),
             op('mov', mask(O, 0), src(V, 1)), op('mov', mask(O, 1), src(V, 1)), op('ret'))
# corners in the registers 20 and 21; until 10.0 there were 16
vs_high = program(VS, op('dcl_input', mask(V, 20)), op('dcl_input', mask(V, 21)), op('dcl_output_siv', mask(O, 0), [POSITION]), op('dcl_output', mask(O, 1)),
                  op('mov', mask(O, 0), src(V, 20)), op('mov', mask(O, 1), src(V, 21)), op('ret'), minor=1)
UINT = 1
COLOUR, PLACE = ('SV_Target', 0, 0, 15, 0), ('SV_Position', 1, 0, 15, 3)
SHADERS = {
    'ps_which': (ps_which, [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 0), ('SV_PrimitiveID', 7, 2, 1, 1, UINT)], [('SV_Target', 0, 0, 15, 0)]),
    'ps_face': (ps_face, [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 0), ('SV_IsFrontFace', 9, 2, 1, 1, UINT)], [('SV_Target', 0, 0, 15, 0)]),
    'vs_number': (vs_number, [('SV_VertexID', 6, 0, 1, 1, UINT)], [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 0)]),
    'vs_mixed': (vs_mixed, [('SV_VertexID', 6, 0, 1, 1, UINT), ('POSITION', 0, 1, 15, 15), ('VALUE', 0, 2, 15, 15), ('SV_InstanceID', 8, 3, 1, 1, UINT)],
                 [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 0)]),
    'ps_side': (ps_side, [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 0), ('SV_PrimitiveID', 7, 2, 1, 1, UINT), ('SV_IsFrontFace', 9, 2, 2, 2, UINT)],
                [('SV_Target', 0, 0, 15, 0)]),
    'ps_flow': (ps_flow, [('SV_Position', 1, 0, 15, 3)], [('SV_Target', 0, 0, 15, 0)]),
    'ps_lookup': (ps_lookup, [('SV_Position', 1, 0, 15, 3)], [('SV_Target', 0, 0, 15, 0)]),
    'gs': (gs, [('SV_Position', 1, 0, 15, 15), ('VALUE', 0, 1, 15, 15)], [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 0)]),
    'vs': (vs, [('POSITION', 0, 0, 15, 15), ('VALUE', 0, 1, 15, 15)], [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 0)]),
    'ps_colour': (ps_colour, [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 15)], [('SV_Target', 0, 0, 15, 0)]),
    'ps_picture': (ps_picture, [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 3)], [('SV_Target', 0, 0, 15, 0)]),
    'ps_sums': (ps_sums, [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 1)], [('SV_Target', 0, 0, 15, 0)]),
    'ps_gather': (ps_gather, [PLACE], [COLOUR]),
    'ps_lod': (ps_lod, [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 3)], [COLOUR]),
    'ps_about': (ps_about, [PLACE], [COLOUR]),
    'ps_samples': (ps_samples, [PLACE], [COLOUR]),
    'ps_number': (ps_number, [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 0), ('SV_SampleIndex', 10, 2, 1, 1, UINT)], [COLOUR]),
    'ps_place': (ps_place, [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 3)], [COLOUR]),
    'ps_covered': (ps_covered, [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 3)], [COLOUR]),
    'ps_mask': (ps_mask, [('SV_Position', 1, 0, 15, 1), ('VALUE', 0, 1, 15, 15)], [COLOUR, ('SV_Coverage', 0, 0xffffffff, 1, 14, UINT)]),
    'ps_cube': (ps_cube, [PLACE], [COLOUR]),
    'ps_two': (ps_two, [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 15)], [COLOUR, ('SV_Target', 0, 1, 15, 0, 3, 1)]),
    'vs_high': (vs_high, [('POSITION', 0, 20, 15, 15), ('VALUE', 0, 21, 15, 15)], [('SV_Position', 1, 0, 15, 0), ('VALUE', 0, 1, 15, 0)]),
}


def signature(entries):
    names = b''
    at = 8 + 24 * len(entries)
    rows = b''
    for name, system, register, m, used, *kind in entries:                 # kind: 3, a number with a point, if nothing is said; then the number of the name
        kind, index = (kind + [3, 0][len(kind):])[:2]
        rows += struct.pack('<6I', at + len(names), index, system, kind, register, m | used << 8)
        names += name.encode() + b'\0'
    names += b'\xab' * (-len(names) % 4)
    return struct.pack('<2I', len(entries), 8) + rows + names


SHIFTS = [7, 12, 17, 22] * 4 + [5, 9, 14, 20] * 4 + [4, 11, 16, 23] * 4 + [6, 10, 15, 21] * 4
SINES = [int(abs(math.sin(i + 1)) * 2 ** 32) & 0xffffffff for i in range(64)]


def block(state, data):
    a, b, c, d = state
    m = struct.unpack('<16I', data)
    for i in range(64):
        if i < 16:
            f, g = b & c | ~b & d, i
        elif i < 32:
            f, g = d & b | ~d & c, (5 * i + 1) % 16
        elif i < 48:
            f, g = b ^ c ^ d, (3 * i + 5) % 16
        else:
            f, g = c ^ (b | ~d & 0xffffffff), 7 * i % 16
        f = (f + a + SINES[i] + m[g]) & 0xffffffff
        a, d, c, b = d, c, b, (b + (f << SHIFTS[i] | f >> 32 - SHIFTS[i])) & 0xffffffff
    return [(x + y) & 0xffffffff for x, y in zip(state, (a, b, c, d))]


def checksum(data):
    """MD5 with another end: the number of bits stands in front of the rest, and once more, changed, behind it."""
    state = [0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476]
    whole = len(data) & ~63
    for i in range(0, whole, 64):
        state = block(state, data[i:i + 64])
    rest = data[whole:]
    first, last = struct.pack('<I', len(data) * 8 & 0xffffffff), struct.pack('<I', (len(data) * 2 | 1) & 0xffffffff)
    if len(rest) >= 56:
        state = block(state, rest + b'\x80' + bytes(63 - len(rest)))
        state = block(state, first + bytes(56) + last)
    else:
        state = block(state, first + rest + b'\x80' + bytes(55 - len(rest)) + last)
    return struct.pack('<4I', *state)


def container(words, inputs, outputs):
    chunks = [(b'ISGN', signature(inputs)), (b'OSGN', signature(outputs)), (b'SHDR', struct.pack(f'<{len(words)}I', *words))]
    at, table, body = 32 + 4 * len(chunks), [], b''
    for name, data in chunks:
        table.append(at + len(body))
        body += name + struct.pack('<I', len(data)) + data
    size = at + len(body)
    rest = struct.pack('<3I', 1, size, len(chunks)) + struct.pack(f'<{len(table)}I', *table) + body
    return b'DXBC' + checksum(rest) + rest


def known(files):
    good = bad = 0
    for f in files:
        data = Path(f).read_bytes()
        at = data.find(b'DXBC')
        while at >= 0:
            size = struct.unpack_from('<I', data, at + 24)[0] if at + 32 <= len(data) else 0
            if 32 <= size <= len(data) - at and struct.unpack_from('<I', data, at + 20)[0] == 1:
                same = checksum(data[at + 20:at + size]) == data[at + 4:at + 20]
                good, bad = good + same, bad + (not same)
            at = data.find(b'DXBC', at + 4)
    return good, bad


def after(words, i):
    """Where the operand that begins at i ends, by what it says itself"""
    first, i = words[i], i + 1
    more = first >> 31
    while more:
        more, i = words[i] >> 31, i + 1
    if first >> 12 & 0xff == 4:                                             # a number, or four
        return i + (4 if first & 3 == 2 else 1)
    for d in range(first >> 20 & 3):
        how = first >> 22 + 3 * d & 7                                       # 0: a number, 2: a register, 3: a number and a register
        i = i + 1 if how == 0 else after(words, i + (how == 3))
    return i


def lengths(words):
    """Instructions whose length is not that of their operands; declarations have other things too and are not looked at"""
    bad, i = [], 2
    while i < len(words):
        code, length, more, at = words[i] & 0x7ff, words[i] >> 24 & 0x7f, words[i] >> 31, i + 1
        if code == 53:                                                      # a table
            i += words[i + 1]
            continue
        while more:
            more, at = words[at] >> 31, at + 1
        if code < 88 or code >= 107:
            while at < i + length:
                at = after(words, at)
            bad += [] if at == i + length else [(i, code)]
        i += length
    return bad if i == len(words) else [*bad, 'the end']


def text():
    out = '/* made by shaders.py */\n'
    for name, (words, inputs, outputs) in SHADERS.items():
        if lengths(words):
            raise SystemExit(f'{name}: the length of an instruction is wrong: {lengths(words)}')
        for kind, w in (('words', words), ('file', struct.unpack(f'<{len(c := container(words, inputs, outputs)) // 4}I', c))):
            out += f'static const unsigned {name}_{kind}[{len(w)}] = {{\n'
            out += ''.join('\t' + ''.join(f'0x{x:08x}, ' for x in w[i:i + 10]).rstrip() + '\n' for i in range(0, len(w), 10)) + '};\n'
    return out


if __name__ == '__main__':
    if sys.argv[1:2] == ['--known']:
        good, bad = known(sys.argv[2:])
        print(f'{good} finished shaders have the checksum that this makes, {bad} another')
        raise SystemExit(bad or not good)
    (Path(__file__).with_name('shaders.h')).write_text(text())
    print({n: len(s[0]) for n, s in SHADERS.items()})
