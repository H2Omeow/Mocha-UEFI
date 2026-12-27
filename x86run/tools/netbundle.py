#!/usr/bin/env python3
"""把 .NET 单文件程序里打包的文件按运行时自己的目录规则解出来。只读原文件。

用法：python3 -I netbundle.py 程序.exe 输出目录      之后设 DOTNET_BUNDLE_EXTRACT_BASE_DIR=输出目录
"""
import os, struct, sys, zlib
from pathlib import Path, PureWindowsPath
MARK = bytes.fromhex('8b1202b96a612038727b930214d7a03213f5b9e6efae3318ee3b2dce24b36aae')
d = Path(sys.argv[1]).read_bytes()
p = struct.unpack_from('<q', d, d.index(MARK) - 8)[0]
def s():
    global p
    n = sh = 0
    while True:
        b = d[p]; p += 1; n |= (b & 127) << sh; sh += 7
        if b < 128: break
    p += n
    return d[p - n:p].decode()
major, minor, count = struct.unpack_from('<IIi', d, p); p += 12
ident = s()
deps = struct.unpack_from('<4qQ', d, p); p += 40
print(f'格式 {major}.{minor}，{count} 个文件，编号 {ident}，标志 {deps[4]}')
base = Path(sys.argv[2]) / Path(sys.argv[1]).stem / ident
total = {}
for _ in range(count):
    off, size = struct.unpack_from('<qq', d, p); p += 16
    comp = 0
    if major >= 6: comp = struct.unpack_from('<q', d, p)[0]; p += 8
    kind = d[p]; p += 1
    name = s()
    q = PureWindowsPath(name)
    if q.is_absolute() or '..' in q.parts: raise SystemExit(f'路径不对：{name}')
    data = d[off:off + (comp or size)]
    if comp: data = zlib.decompress(data, -15)
    assert len(data) == size
    t = total.setdefault(kind, [0, 0]); t[0] += 1; t[1] += size
    if deps[4] & 1 or kind in (0, 2, 5):
        f = base.joinpath(*q.parts); f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(data)
print('类型 -> 个数, 字节：', total)
