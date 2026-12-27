"""The head of a program for the GPU (80 bytes in front of it) says what the program reads and writes. The chip compares it with what it knows,
and stops for good on a head that asks for something that is not there: seen on the tablet on 2026-12-27, where the head of a shader
for the number of the triangle asked for the layer, the viewport and the size of the point as well.

The places of the bits: NVIDIA's published "Shader Program Header Specification" (open-gpu-doc)."""
import struct

# one number each: they are asked for if, and only if, the program uses them
SINGLE = {0x60: 'number of the triangle', 0x64: 'layer', 0x68: 'viewport', 0x6c: 'size of the point'}
NUMBERS = {0x2f8: 'number of the copy', 0x2fc: 'number of the corner'}
KINDS = {1: 'vertex', 4: 'geometry', 5: 'pixel'}


def accesses(code):
    """(inputs that are read, outputs that are written, whether some of them are found by a register)"""
    read, written, moving = set(), set(), False
    for at in range(0, len(code) - 7, 8):
        if at % 64 == 0:                                                     # when the next seven may start
            continue
        w = struct.unpack_from('<Q', code, at)[0]
        if w & 3 != 2:
            continue
        if w >> 55 == 0xe9:
            read.add(w >> 31 & 0x7ff)
            moving |= w >> 10 & 255 != 255
        elif w >> 54 in (0x1fb, 0x1fc):
            first = w >> 23 & 0x7ff
            (read if w >> 54 == 0x1fb else written).update(range(first, first + 4 * (w >> 50 & 3) + 4, 4))
            moving |= w >> 10 & 255 != 255
    return read, written, moving


def bits(head, at, n):
    return int.from_bytes(head, 'little') >> at & (1 << n) - 1


def asked(head, pixel):
    """addresses of the inputs that the head asks for"""
    out = {4 * i for i in range(32) if bits(head, 160 + i, 1)}
    if pixel:
        out |= {0x80 + 4 * i for i in range(128) if bits(head, 192 + 2 * i, 2)}
        out |= {0x280 + 4 * i for i in range(8) if bits(head, 448 + 2 * i, 2)}
        out |= {0x2c0 + 4 * i for i in range(16) if bits(head, 464 + i, 1)}
        out |= {0x300 + 4 * i for i in range(40) if bits(head, 480 + 2 * i, 2)}
    else:
        out |= {4 * i for i in range(32, 224) if bits(head, 160 + i, 1)}
    return out


def promised(head):
    """addresses of the outputs that the head of a vertex or geometry program promises"""
    return {4 * i for i in range(232) if bits(head, 400 + i, 1)}


def wrong(head, code, want=None):
    """What the chip would not like, or what cannot be meant, as a list of sentences"""
    kind, shader = bits(head, 0, 5), bits(head, 10, 4)
    out = []
    if bits(head, 5, 5) != 3 or shader not in KINDS or kind != (2 if shader == 5 else 1):
        return [f'no head of a program: {head[:4].hex()}']
    name = KINDS[shader]
    if want is not None and shader != want:
        out.append(f'a {name} program in the place of a {KINDS.get(want, want)} program')
    read, written, moving = accesses(code)
    have = asked(head, shader == 5)
    single = {**SINGLE, **({} if shader == 5 else NUMBERS)}
    for at, what in single.items():
        if at in have and at not in read and not moving:
            out.append(f'the head of a {name} program asks for the {what}, which it does not use')
    read -= {0x3fc}                                                          # which side it is: always there
    if read - have:
        out.append(f'a {name} program reads {sorted(map(hex, read - have))}, and its head does not say so')
    if shader != 5:
        give = promised(head)
        out += [f'the head of a {name} program promises the {what}, which it does not write' for at, what in SINGLE.items() if at in give and at not in written and not moving]
        if written - give:
            out.append(f'a {name} program writes {sorted(map(hex, written - give))}, and its head does not say so')
    return out


if __name__ == '__main__':
    raise SystemExit('used by gpu.py, programs.py and real_shaders.py')
