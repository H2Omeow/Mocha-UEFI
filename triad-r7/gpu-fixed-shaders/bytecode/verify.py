#!/usr/bin/env python3
"""Offline verifier for these two specific DXBC/SM4 programs (not a general VM)."""
import hashlib
from pathlib import Path
import re
import struct
import sys

HERE = Path(__file__).resolve().parent
PINS = {
    "MochaVS": "04527a84d54fa9068f3341226a33e38a32f0a8969bbf554480a5dc22434635f8",
    "MochaPS": "1f0c0be69313252646890276ec23cef98409918c4a1e8598b79182f5a2597234",
}
# Semantic name/index, system value, scalar type, register, component mask,
# read/write mask. SM4 vkd3d represents SV_Target with system-value field 0.
SIGNATURES = {
    "MochaVS": ([("SV_VertexID", 0, 6, 1, 0, 1, 1)], [("SV_Position", 0, 1, 3, 0, 15, 0)]),
    "MochaPS": ([], [("SV_Target", 0, 0, 3, 0, 15, 0)]),
}
# DCL_OUTPUT_SIV o0.xyzw, position; DCL_INPUT_SGV v0.x, vertex_id; DCL_TEMPS 2.
# The PS has only DCL_OUTPUT o0.xyzw. No other declarations are allowed.
DECLS = {
    "MochaVS": [(103, (0x001020f2, 0, 1)), (96, (0x00101012, 0, 6)), (104, (2,))],
    "MochaPS": [(101, (0x001020f2, 0))],
}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sections(blob):
    require(len(blob) >= 32 and blob[:4] == b"DXBC", "bad DXBC header")
    version, size, count = struct.unpack_from("<3I", blob, 20)
    require((version, size, count) == (1, len(blob), 5), "wrong container version/size/chunk count")
    end = 32 + 4*count
    require(end <= size, "short chunk directory")
    result = {}
    for offset in sorted(struct.unpack_from("<5I", blob, 32)):
        require(offset == end and offset % 4 == 0 and offset + 8 <= size, "overlap, gap, or invalid chunk offset")
        tag, length = struct.unpack_from("<4sI", blob, offset)
        end = offset + 8 + length
        require(end <= size and tag not in result, "duplicate or truncated chunk")
        result[tag] = blob[offset + 8:end]
    require(end == size and set(result) == {b"ISGN", b"OSGN", b"SHDR", b"RDEF", b"STAT"},
            "unexpected chunk set or trailing data")
    return result


def signature(data):
    require(len(data) >= 8, "short signature header")
    count, start = struct.unpack_from("<2I", data)
    table_end = start + 24*count
    require(start == 8 and table_end <= len(data), "bad signature table")
    result = []
    for i in range(count):
        offset, index, system, kind, reg, mask, rw, reserved = struct.unpack_from("<5I2BH", data, start + 24*i)
        nul = data.find(b"\0", offset)
        require(table_end <= offset < nul and reserved == 0, "invalid signature element")
        result.append((data[offset:nul].decode("ascii"), index, system, kind, reg, mask, rw))
    return result


def instructions(shdr, name):
    require(len(shdr) % 4 == 0 and len(shdr) >= 8, "short or unaligned SHDR")
    words = struct.unpack(f"<{len(shdr)//4}I", shdr)
    version = 0x00010040 if name == "MochaVS" else 0x00000040
    require(words[:2] == (version, len(words)), "wrong shader stage, model, or DWORD count")
    inst = []
    i = 2
    while i < len(words):
        token = words[i]
        op, n = token & 0x7ff, (token >> 24) & 0x7f
        require(n and i+n <= len(words) and token == ((n << 24) | op), "bad instruction length/flags")
        inst.append((op, words[i+1:i+n]))
        i += n
    decl = DECLS[name]
    require(inst[:len(decl)] == decl and inst[-1:] == [(62, ())], "wrong declarations or RET")
    return inst[len(decl):-1]


def float_bits(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


def execute(ops, vertex_id=None):
    # Raw 32-bit lanes; uninitialized lanes remain None. Only the emitted
    # immediate32 and fixed-register operands, masks and swizzles are supported.
    regs = {(2, 0): [None]*4}
    if vertex_id is not None:
        regs.update({(0, 0): [None]*4, (0, 1): [None]*4, (1, 0): [vertex_id, None, None, None]})
    for op, raw in ops:
        src_count = {32: 2, 43: 1, 54: 1, 55: 3}.get(op)  # IEQ, ITOF, MOV, MOVC
        require(src_count is not None and len(raw) >= 2, "unsupported arithmetic opcode")
        dest, index, *words = raw
        kind, mask = (dest >> 12) & 0xff, (dest >> 4) & 15
        require(dest == (0x100002 | kind << 12 | mask << 4) and mask and kind in (0, 2)
                and (kind, index) in regs, "bad destination register or writemask")
        operands = []
        for _ in range(src_count):
            require(words, "missing source operand")
            token = words.pop(0)
            if token in (0x4001, 0x4002):
                n = 1 if token == 0x4001 else 4
                require(len(words) >= n, "short immediate32")
                operands.append(words[:n] * (4//n))
                del words[:n]
            else:
                kind_src, swizzle = (token >> 12) & 0xff, (token >> 4) & 0xff
                require(words and token == (0x100006 | kind_src << 12 | swizzle << 4), "bad register swizzle")
                key = (kind_src, words.pop(0))
                require(kind_src in (0, 1) and key in regs, "bad source register")
                operands.append([regs[key][(swizzle >> (2*j)) & 3] for j in range(4)])
        require(not words, "trailing instruction operands")
        for j in range(4):
            if not mask & (1 << j):
                continue
            vals = [operand[j] for operand in operands]
            require(None not in vals, "read from an uninitialized lane")
            a = vals[0]
            if op == 32:
                value = 0xffffffff if a == vals[1] else 0
            elif op == 43:
                value = float_bits(a if a < 0x80000000 else a - 0x100000000)
            elif op == 55:
                value = vals[1] if a else vals[2]
            else:
                value = a
            regs[kind, index][j] = value
    return tuple(regs[2, 0])


def validate(blob, name):
    parts = sections(blob)
    require((signature(parts[b"ISGN"]), signature(parts[b"OSGN"])) == SIGNATURES[name], "wrong shader signatures")
    ops = instructions(parts[b"SHDR"], name)
    if name == "MochaVS":
        for i in (0, 1, 2, 3, 0xffffffff):
            want = (3 if i == 1 else -1, -3 if i == 2 else 1, 0, 1)
            require(execute(ops, i) == tuple(map(float_bits, want)), f"wrong clip-space position for vertex ID {i}")
        return "vs_4_0; uint SV_VertexID.x -> float4 SV_Position; IDs 0,1,2,3,UINT_MAX match"
    require([op for op, _ in ops] == [54] and execute(ops) == tuple(map(float_bits, (1, 0, 0, 1))),
            "PS did not write opaque red")
    return "ps_4_0; no input -> float4 SV_Target0; o0.xyzw = (1,0,0,1)"


def array_bytes(text, name):
    pattern = rf"_Alignas\(4\) static const unsigned char {name}\[\] = \{{([^}}]*)\}};"
    bodies = re.findall(pattern, text)
    require(len(bodies) == 1 and re.fullmatch(r"(?:\s*0x[0-9a-f]{2},)+\s*", bodies[0]),
            f"missing or malformed aligned {name} byte array")
    return bytes(int(s, 16) for s in re.findall(r"0x([0-9a-f]{2})", bodies[0]))


def main():
    text = (HERE / "shaders.h").read_text(encoding="ascii")
    for name, expected in PINS.items():
        blob = (HERE / (name + ".cso")).read_bytes()
        report = validate(blob, name)
        require(hashlib.sha256(blob).hexdigest() == expected, f"{name} does not match the recorded compiler output")
        require(array_bytes(text, name) == blob, f"{name} header bytes differ from raw .cso")
        print(f"{name}: {report}; {len(blob)} bytes match the C array and SHA-256")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(f"error: {exc}")
