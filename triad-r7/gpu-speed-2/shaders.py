#!/usr/bin/python3 -B
"""Makes the two shaders of the speed test: writes shaders.h. The assembler is that of ../gpu-direct3d/test/shaders.py.

Each dot of the picture is the end of a long chain of sums in which every step needs all bits of the one before. So a single wrong bit
anywhere, as a chip makes it whose clock is too fast for its voltage, gives another colour.
  ps_count   multiplications and additions with and without a point, sines, roots, logarithms: only the shader units are busy
  ps_fetch   the same chain through a picture of 4 MB, from one dot to any other: the memory is busy, too"""
import importlib.util
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('mocha_shaders', HERE.parent / 'gpu-direct3d/test/shaders.py')
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)
op, mask, src, imm, one, bare = s.op, s.mask, s.src, s.imm, s.one, s.bare
R, V, O, S, T = s.R, s.V, s.O, s.S, s.T
s.OP.update(imad=35, ushr=85, xor=87)                           # d3d11TokenizedProgramFormat.hpp
ROUNDS_COUNT, ROUNDS_FETCH = 40, 24
SIDE = 1024                                                     # of the picture that ps_fetch reads


def begin(*more):
    return [*more, op('dcl_input_ps_siv', mask(V, 0, 'xy'), [s.POSITION], flags=s.FLAT), op('dcl_output', mask(O, 0)), op('dcl_temps', [5]),
            op('ftou', mask(R, 0, 'xy'), src(V, 0, 'xyxx')),
            op('imad', mask(R, 0), src(R, 0, 'xxxx'), imm(0x9e3779b1, 0x85ebca77, 0xc2b2ae3d, 0x27d4eb2f), src(R, 0, 'yyyy')),
            op('imad', mask(R, 0), src(R, 0), imm(0x165667b1, 0x2545f491, 0x5bd1e995, 0x1b873593), imm(0x3c6ef372, 0x78dde6e5, 0x1f83d9ab, 0x5be0cd19)),
            op('mov', mask(R, 4, 'x'), imm(0))]


def rounds(n, *body):
    return [op('loop'), op('ige', mask(R, 4, 'y'), src(R, 4, 'xxxx'), imm(n)), op('breakc', one(R, 4, 'y'), flags=s.NONZERO),
            op('iadd', mask(R, 4, 'x'), src(R, 4, 'xxxx'), imm(1)), *body, op('endloop')]


STIR = [op('imad', mask(R, 0), src(R, 0), imm(0x0019660d, 0x41c64e6d, 0x015a4e35, 0x000343fd), src(R, 0, 'yzwx')),
        op('ushr', mask(R, 1), src(R, 0), imm(15)),
        op('xor', mask(R, 0), src(R, 0), src(R, 1))]
END = [op('ushr', mask(R, 0), src(R, 0), imm(24)), op('utof', mask(R, 0), src(R, 0)), op('mul', mask(O, 0), src(R, 0), imm(1 / 255)), op('ret')]

ps_count = s.program(s.PS, *begin(), *rounds(
    ROUNDS_COUNT, *STIR,
    op('and_', mask(R, 1), src(R, 0), imm(0xffff)), op('utof', mask(R, 1), src(R, 1)),
    op('mad', mask(R, 1), src(R, 1), imm(1 / 65536), imm(0.5)),                     # 0.5 to 1.5
    op('sincos', mask(R, 2), mask(R, 3), src(R, 1)),
    op('mad', mask(R, 2), src(R, 2), src(R, 3), src(R, 1)),                         # 0.9 to 1.6
    op('rsq', mask(R, 3), src(R, 2)), op('log', mask(R, 1), src(R, 1, 'yzwx')),
    op('mad', mask(R, 2), src(R, 2), src(R, 3), src(R, 1)),
    op('mad', mask(R, 3), src(R, 2), src(R, 3, 'zwxy'), src(R, 1, 'wxyz')),
    op('mad', mask(R, 2), src(R, 2, 'wzyx'), src(R, 3), imm(16.0)),                 # never below 0
    op('mul', mask(R, 2), src(R, 2), imm(1048576.0)), op('ftou', mask(R, 2), src(R, 2)),
    op('iadd', mask(R, 0), src(R, 0), src(R, 2))), *END)
ps_fetch = s.program(s.PS, *begin(op('dcl_resource', bare(T, 0), [0x5555], flags=s.PICTURE)), *rounds(
    ROUNDS_FETCH, *STIR,
    op('and_', mask(R, 1, 'xy'), src(R, 0, 'xzxx'), imm(SIDE - 1)), op('mov', mask(R, 1, 'zw'), imm(0)),
    op('ld', mask(R, 2), src(R, 1), src(T, 0)),
    op('mul', mask(R, 2), src(R, 2), imm(255.0)), op('add', mask(R, 2), src(R, 2), imm(0.5)), op('ftou', mask(R, 2), src(R, 2)),
    op('imad', mask(R, 0), src(R, 2), imm(0x01000193), src(R, 0))), *END)
s.SHADERS = {'vs_number': s.SHADERS['vs_number'], 'ps_count': (ps_count, [s.PLACE], [s.COLOUR]), 'ps_fetch': (ps_fetch, [s.PLACE], [s.COLOUR])}

if __name__ == '__main__':
    text = s.text()
    if sys.argv[1:] == ['--check']:
        raise SystemExit((HERE / 'shaders.h').read_text() != text and 'FAIL: shaders.h is another one')
    (HERE / 'shaders.h').write_text(text)
    print({n: len(w[0]) for n, w in s.SHADERS.items()})
