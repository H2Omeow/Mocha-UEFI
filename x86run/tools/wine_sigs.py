#!/usr/bin/env python3
"""从本机安装的 Wine（i386 版 PE 库）读出每个导出函数的参数类型，写成 JSON。

Wine 的 i386 库为 +relay 调试带了一份描述：每个导出函数一个小入口，入口里压入一个常数，
低 16 位是序号，高 16 位是参数类型串的偏移。类型串：i 整数或指针，s/w 字符串，j 64 位整数，
f float，d double，k 128 位；大写字母是返回类型。这里只取“参数有几个、各占几个字”这种事实。

用法：wine_sigs.py 输出.json
"""
import glob
import json
import os
import struct
import sys

LIB = '/opt/wine-devel/lib/wine/i386-windows/'


class Pe:
    def __init__(self, path):
        d = self.d = open(path, 'rb').read()
        pe = struct.unpack_from('<I', d, 0x3c)[0]
        count = struct.unpack_from('<H', d, pe + 6)[0]
        opt = struct.unpack_from('<H', d, pe + 20)[0]
        self.base = struct.unpack_from('<I', d, pe + 24 + 28)[0]
        self.exp = struct.unpack_from('<II', d, pe + 24 + 96)
        self.sec = []
        for i in range(count):
            o = pe + 24 + opt + 40 * i
            self.sec.append((d[o:o + 8], *struct.unpack_from('<IIII', d, o + 8)))

    def off(self, rva):
        for _, vs, va, rs, ro in self.sec:
            if va <= rva < va + rs:
                return ro + rva - va
        raise KeyError(hex(rva))

    def u32(self, rva):
        return struct.unpack_from('<I', self.d, self.off(rva))[0]

    def cstr(self, rva):
        o = self.off(rva)
        return self.d[o:self.d.index(b'\0', o)].decode('latin1')

    def exports(self):
        """[(名字或 None, 序号, rva)]"""
        rva, size = self.exp
        if not size:
            return []
        base, nf, nn, af, an, ao = struct.unpack_from('<IIIIII', self.d, self.off(rva) + 16)
        names = {}
        for i in range(nn):
            o = struct.unpack_from('<H', self.d, self.off(ao) + 2 * i)[0]
            names.setdefault(o, []).append(self.cstr(self.u32(an + 4 * i)))
        out = []
        for i in range(nf):
            f = self.u32(af + 4 * i)
            if f:
                for n in names.get(i, [None]):
                    out.append((n, base + i, f))
        return out

    def is_stub(self, rva):
        """Wine 没实现的函数：只有一段“报告没实现”的代码，描述里的参数个数是假的"""
        try:
            c = self.d[self.off(rva):][:48].lstrip(b'\x90')
        except KeyError:
            return False
        return c[:7] == b'\x83\xec\x0c\xc7\x44\x24\x04' and c[11:14] == b'\xc7\x04\x24' and c[18] == 0xe8

    def forwards(self):
        """{名字或 #序号: (库, 名字)}：转到别的库去的导出"""
        rva, size = self.exp
        out = {}
        for n, o, f in self.exports():
            if rva <= f < rva + size:
                d, _, t = self.cstr(f).rpartition('.')
                out[n or f'#{o}'] = (d.lower() if '.' in d else d.lower() + '.dll', t)
        return out


def signatures(path):
    p = Pe(path)
    i = -1
    while True:                                            # ntdll 自己的代码里也有这个常数，要挑真正的那一份
        i = p.d.find(struct.pack('<I', 0xdeb90002), i + 1)
        if i < 0:
            return None
        if i % 4:
            continue
        _, a, b, entry, offsets, args = struct.unpack_from('<6I', p.d, i)
        if not a and not b and all(p.base < x < p.base + 0x4000000 for x in (entry, offsets, args)):
            break
    entry, offsets, args = entry - p.base, offsets - p.base, args - p.base
    base, nf = struct.unpack_from('<II', p.d, p.off(p.exp[0]) + 16)
    sig = {}
    for n in range(nf):
        o = p.u32(offsets + 4 * n)
        if not o:
            continue
        a = p.off(entry + (o & 0xffffff))
        code = p.d[a:a + 40]
        idx = None
        for k in range(30):                                # push imm32，低 16 位等于序号下标
            if code[k] == 0x68 and struct.unpack_from('<H', code, k + 1)[0] == n:
                idx = struct.unpack_from('<I', code, k + 1)[0]
                break
        if idx is None:
            continue
        a = p.off(args) + (idx >> 16)
        s = p.d[a:a + 200].decode('latin1')
        e = next(j for j, ch in enumerate(s) if 'A' <= ch <= 'Z')
        sig[n + base] = s[:e + 1]
    out = {}
    for name, o, rva in p.exports():
        if o in sig and not (len(sig[o]) == 1 and p.is_stub(rva)):
            out[name or f'#{o}'] = sig[o]
    return out


def main():
    res, miss = {}, []
    for path in sorted(glob.glob(LIB + '*')):
        if path.lower().endswith(('.dll', '.drv', '.ocx', '.cpl', '.acm', '.ax', '.tlb')):
            try:
                s = signatures(path)
            except (KeyError, struct.error, StopIteration) as e:
                miss.append((os.path.basename(path), repr(e)))
                continue
            if s:
                res[os.path.basename(path).lower()] = s
    json.dump(res, open(sys.argv[1], 'w'), indent=0, sort_keys=True)
    print(len(res), '个库', sum(map(len, res.values())), '个函数；读不了：', miss[:10])


if __name__ == '__main__':
    main()
