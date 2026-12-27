#!/usr/bin/env python3
"""从本机安装的 Wine（i386 版 PE 库）的调试信息里读出 COM 接口的虚表形状，写成 JSON。

每个 IXxxVtbl 结构的成员都是函数指针，调试信息里有每个参数的类型。这里只取事实：
接口编号（IID）、方法个数、每个方法的参数各占几个字、是不是 64 位或浮点。
方法串的写法和 wine_sigs.py 相同（第一个 i 是 this）。

用法：wine_com.py 输出.json
"""
import collections
import concurrent.futures as cf
import glob
import json
import os
import re
import struct
import sys

LIB = '/opt/wine-devel/lib/wine/i386-windows/'
TAG = {0x01: 'array', 0x02: 'class', 0x04: 'enum', 0x05: 'param', 0x0d: 'member', 0x0f: 'ptr', 0x10: 'ptr', 0x13: 'struct',
       0x15: 'sub', 0x16: 'alias', 0x17: 'union', 0x18: 'varargs', 0x21: 'range', 0x24: 'base', 0x26: 'alias', 0x35: 'alias', 0x37: 'alias', 0x2e: 'func'}
NAME, SIZE, TYPE, ENC, DECL, UPPER, COUNT, ALIGN = 0x03, 0x0b, 0x49, 0x3e, 0x3c, 0x2f, 0x37, 0x88


def sections(d):
    pe = struct.unpack_from('<I', d, 0x3c)[0]
    n = struct.unpack_from('<H', d, pe + 6)[0]
    sym, count = struct.unpack_from('<II', d, pe + 12)
    opt = struct.unpack_from('<H', d, pe + 20)[0]
    strs = sym + 18 * count
    sec = []
    for i in range(n):
        o = pe + 24 + opt + 40 * i
        name = d[o:o + 8].rstrip(b'\0')
        if name.startswith(b'/'):
            k = strs + int(name[1:])
            name = d[k:d.index(b'\0', k)]
        vs, va, rs, ro = struct.unpack_from('<IIII', d, o + 8)
        sec.append((name.decode(), va, min(vs, rs), ro))
    return sec, sym, count, strs


def uleb(d, p):
    r = s = 0
    while True:
        b = d[p]
        p += 1
        r |= (b & 127) << s
        s += 7
        if b < 128:
            return r, p


def abbrevs(d, p):
    t = {}
    while True:
        code, p = uleb(d, p)
        if not code:
            return t
        tag, p = uleb(d, p)
        kids = d[p]
        p += 1
        at = []
        while True:
            a, p = uleb(d, p)
            f, p = uleb(d, p)
            if not a and not f:
                break
            at.append((a, f))
        t[code] = (TAG.get(tag), kids, at)


FIX = {0x01: 4, 0x05: 2, 0x06: 4, 0x07: 8, 0x0b: 1, 0x0c: 1, 0x11: 1, 0x12: 2, 0x13: 4, 0x14: 8, 0x17: 4, 0x20: 8, 0x0e: 4, 0x10: 4, 0x19: 0}


def parse(path):
    d = open(path, 'rb').read()
    sec, sym, count, strs = sections(d)
    s = {n: (ro, sz) for n, _, sz, ro in sec}
    guids = {}
    for i in range(count):                                 # IID_Xxx 符号
        o = sym + 18 * i
        if d[o:o + 4] == b'\0\0\0\0':
            k = strs + struct.unpack_from('<I', d, o + 4)[0]
            if d[k:k + 5] == b'_IID_':
                nm = d[k + 5:d.index(b'\0', k)].decode()
                val, sn = struct.unpack_from('<Ih', d, o + 8)
                if 0 < sn <= len(sec):
                    guids[nm] = d[sec[sn - 1][3] + val:][:16].hex() if False else d[sec[sn - 1][3] + val:sec[sn - 1][3] + val + 16].hex()
    funcs = {}
    if '.debug_info' not in s:
        return guids, {}, {}
    info, isz = s['.debug_info']
    ab, st = s['.debug_abbrev'][0], s.get('.debug_str', (0, 0))[0]
    cache, out = {}, {}
    p, end = info, info + isz
    while p + 11 < end:
        cu = p
        length, ver, abo, asz = struct.unpack_from('<IHIB', d, p)
        if not length or length > isz:
            break
        stop = p + 4 + length
        if ver != 4:
            p = stop
            continue
        t = cache.get(abo)
        if t is None:
            t = cache[abo] = abbrevs(d, ab + abo)
        p += 11
        dies, stack, vt, fn = {}, [], [], []
        while p < stop:
            at0 = p - cu
            code = d[p]
            p += 1
            if code > 127:
                code, p = uleb(d, p - 1)
            if not code:
                if stack:
                    stack.pop()
                continue
            tag, kids, attrs = t[code]
            v = {}
            for a, f in attrs:
                q = p
                if f == 0x08:
                    p = d.index(b'\0', p) + 1
                elif f in (0x0d, 0x0f, 0x15):
                    _, p = uleb(d, p)
                elif f in (0x18, 0x09):
                    n, p = uleb(d, p)
                    p += n
                elif f == 0x0a:
                    p += 1 + d[p]
                elif f == 0x03:
                    p += 2 + struct.unpack_from('<H', d, p)[0]
                elif f == 0x04:
                    p += 4 + struct.unpack_from('<I', d, p)[0]
                else:
                    p += FIX[f]
                if tag and a in (NAME, SIZE, TYPE, ENC, DECL, UPPER, COUNT):
                    if f == 0x0e:
                        k = st + struct.unpack_from('<I', d, q)[0]
                        v[a] = d[k:d.index(b'\0', k)]
                    elif f == 0x08:
                        v[a] = d[q:p - 1]
                    elif f == 0x19:
                        v[a] = 1
                    elif f in (0x0d, 0x0f):
                        v[a] = uleb(d, q)[0]
                    else:
                        v[a] = int.from_bytes(d[q:p], 'little')
            die = (tag, v, []) if tag else None
            if die:
                dies[at0] = die
                if stack and stack[-1]:
                    stack[-1][2].append(die)
                if tag == 'struct' and v.get(NAME, b'').endswith(b'Vtbl') and not v.get(DECL):
                    vt.append(die)
                elif tag == 'func' and NAME in v and len(stack) == 1:
                    fn.append(die)
            if kids:
                stack.append(die)
        p = stop

        def strip(o):
            while o in dies and dies[o][0] == 'alias':
                o = dies[o][1].get(TYPE)
            return dies.get(o)

        def align(die, depth=0):
            if die is None or depth > 12:
                return 4
            if die[0] == 'base':
                return min(die[1].get(SIZE, 4), 8)
            if die[0] in ('struct', 'union', 'class'):
                return max([align(strip(m[1].get(TYPE)), depth + 1) for m in die[2] if m[0] == 'member'] or [1])
            if die[0] == 'array':
                return align(strip(die[1].get(TYPE)), depth + 1)
            return 4

        def hfa(die, depth=0):                             # 全是 float 或全是 double 的小结构，ARM 用浮点寄存器传
            if die is None or depth > 6:
                return None
            if die[0] == 'base':
                return {4: 'f', 8: 'd'}.get(die[1].get(SIZE)) if die[1].get(ENC) == 4 else None
            if die[0] in ('struct', 'union', 'class'):
                k = [hfa(strip(m[1].get(TYPE)), depth + 1) for m in die[2] if m[0] == 'member']
                if not k or None in k or len({x[0] for x in k}) != 1:
                    return None
                r = max(k, key=len) if die[0] == 'union' else ''.join(k)
                return r if len(r) <= 4 else None
            if die[0] == 'array':
                k = hfa(strip(die[1].get(TYPE)), depth + 1)
                n = 1
                for r in die[2]:
                    if r[0] == 'range':
                        n *= r[1].get(COUNT, r[1].get(UPPER, -1) + 1)
                return k * n if k and 0 < n * len(k) <= 4 else None
            return None

        def iface(die):                                    # 结构名像接口就返回名字
            n = die[1].get(NAME, b'').decode() if die and die[0] == 'struct' else ''
            return n if len(n) > 2 and n[0] == 'I' and n[1].isupper() and not n.startswith('IMAGE_') else None

        def is_iid(o):                                     # 顺着 typedef 找名字 IID
            while o in dies and dies[o][0] == 'alias':
                if dies[o][1].get(NAME) == b'IID':
                    return True
                o = dies[o][1].get(TYPE)
            return False

        def arg(o):
            die = strip(o)
            if die is None:
                return 'i'
            k = die[0]
            if k == 'ptr':
                if is_iid(die[1].get(TYPE)):
                    return 'R'
                to = strip(die[1].get(TYPE))
                if to is None:
                    return 'i'
                if iface(to):
                    return 'I:' + iface(to)
                if to[0] == 'ptr':
                    t2 = strip(to[1].get(TYPE))
                    if t2 is None and TYPE not in to[1]:
                        return 'P'
                    if iface(t2):
                        return 'O:' + iface(t2)
                return 'i'
            if k == 'base':
                if die[1].get(ENC) == 4:
                    return 'f' if die[1].get(SIZE) == 4 else 'd'
                return 'j' if die[1].get(SIZE) == 8 else 'i'
            if k in ('struct', 'union', 'class'):
                h = hfa(die)
                if h:
                    return {('f', 1): 'f', ('f', 2): 'F2', ('f', 3): 'F3', ('f', 4): 'F4', ('d', 1): 'd', ('d', 2): 'D2'}.get((h[0], len(h)), 'D4')
                n = (die[1].get(SIZE, 4) + 3) // 4
                return 'j' * (n // 2) if align(die) == 8 else 'i' * n
            return 'i'

        for die in vt:
            name = die[1][NAME][:-4].decode()
            if name in out:
                continue
            ms = []
            for m in die[2]:
                if m[0] != 'member':
                    continue
                f = strip(m[1].get(TYPE))
                f = strip(f[1].get(TYPE)) if f and f[0] == 'ptr' else None
                if not f or f[0] != 'sub':
                    ms = None
                    break
                r = strip(f[1].get(TYPE)) if TYPE in f[1] else None
                ret = 'I'
                if r and r[0] == 'base':
                    ret = {(4, 4): 'F', (4, 8): 'D'}.get((r[1].get(ENC), r[1].get(SIZE)), 'J' if r[1].get(SIZE) == 8 else 'I')
                elif r and r[0] in ('struct', 'union'):
                    ret = 'S'
                elif r and r[0] == 'ptr' and iface(strip(r[1].get(TYPE))):
                    ret = 'I:' + iface(strip(r[1].get(TYPE)))
                ms.append((m[1].get(NAME, b'').decode(), ' '.join(arg(x[1].get(TYPE)) for x in f[2] if x[0] == 'param') + ' ' + ret))
            if ms and len(ms) >= 3:
                out[name] = ms
        for die in fn:
            if any(x[0] in ('param', 'varargs') for x in die[2]) or not die[2]:
                if any(x[0] == 'param' and TYPE not in x[1] for x in die[2]):
                    continue
                r = strip(die[1].get(TYPE)) if TYPE in die[1] else None
                ret = 'I'
                if r and r[0] == 'base':
                    ret = {(4, 4): 'F', (4, 8): 'D'}.get((r[1].get(ENC), r[1].get(SIZE)), 'J' if r[1].get(SIZE) == 8 else 'I')
                elif r and r[0] == 'ptr' and iface(strip(r[1].get(TYPE))):
                    ret = 'I:' + iface(strip(r[1].get(TYPE)))
                v = ' V' if any(x[0] == 'varargs' for x in die[2]) else ''
                funcs.setdefault(die[1][NAME].decode(), ' '.join(arg(x[1].get(TYPE)) for x in die[2] if x[0] == 'param') + v + ' ' + ret)
    return guids, out, funcs


# Wine 的程序没用到的接口在调试信息里没有虚表。按公开文档补：接口名 -> (前面和谁一样, 后面加的方法)
GROW = {
    'IDXGIObject': ('IDXGIFactory', ''), 'IDXGIDeviceSubObject': ('IDXGISwapChain', ''), 'IDXGIKeyedMutex': ('IDXGISurface:8', 'j i,j'),
    'IDXGIAdapter3': ('IDXGIAdapter1', 'i,i i,i,i i i,i i j,i i,i'), 'IDXGIAdapter4': ('IDXGIAdapter3', 'i'),
    'IDXGIDevice1': ('IDXGIDevice', 'i,i'), 'IDXGIDevice2': ('IDXGIDevice1', 'i i i,i i i,i'), 'IDXGIDevice3': ('IDXGIDevice2', '-'),
    'IDXGIDevice4': ('IDXGIDevice3', 'i i i i,i i i'), 'IAudioMeterInformation': ('IUnknown', 'i,i,i i,i'),
    'ITextDocument': ('ITextDocument2Old:26', ''),
    'ITextServices2': ('ITextServices', 'i i i i i i i i i,i i i i'),
}
IIDS = {'IAudioMeterInformation': 'f61602c0678c5b4b9d00d008e73e0064', 'ITextServices2': '41f7338d58cfce11a89d00aa006cadc5'}


def fill(iid, vt):
    """补上空的虚表。同一族里编号大的只在后面追加方法，所以用大一号的（或 Ex）的前段，没有就用小一号的"""
    iid.update({k: v for k, v in IIDS.items() if k not in iid})
    for k, (base, more) in GROW.items():
        base, _, cut = base.partition(':')
        if not vt.get(k) and vt.get(base):
            extra = [(f'm{n}', f'I:{k} ' + ('' if m == '-' else m + ' ') + 'I') for n, m in enumerate(more.split(',')) if m]
            vt[k] = vt[base][:int(cut) if cut else None] + extra
    fam = {}
    for k, m in list(vt.items()):
        r = re.fullmatch(r'(I\w*?[A-Za-z_])(\d*)(Ex)?', k)
        if m and r and int(r[2] or 0) < 16:
            fam.setdefault(r[1], []).append((int(r[2] or 0) + (.5 if r[3] else 0), k))
    n = 0
    for k in iid:
        r = re.fullmatch(r'(I\w*?[A-Za-z_])(\d*)', k)
        if vt.get(k) or not r or int(r[2] or 0) >= 16 or k.startswith(('IDirect3D', 'IDirectDraw', 'IDirectMusic', 'IDirectPlay')):
            continue
        own, have = int(r[2] or 0), sorted(fam.get(r[1], []))
        pick = next((x for v, x in have if v >= own), have[-1][1] if have else None)
        if pick:
            vt[k] = vt[pick]
            n += 1
    return n


def collect(lib=LIB):
    """返回 (IID 表, 虚表, {库: {函数: 串}})"""
    files = [f for f in sorted(glob.glob(lib + '*')) if f.lower().endswith(('.dll', '.ax', '.ocx', '.acm', '.exe', '.drv', '.cpl'))]
    iid, vt, fn = {}, {}, {}
    with cf.ProcessPoolExecutor(8) as pool:
        for path, (g, v, f) in zip(files, pool.map(parse, files, chunksize=4)):
            for k, x in g.items():
                iid.setdefault(k, x)
            for k, m in v.items():
                old = vt.setdefault(k, m)
                if len(m) > len(old):                      # 同名接口有新旧几版时取最长的（方法只会往后加）
                    vt[k] = m
            fn[os.path.basename(path).lower()] = f
    fill(iid, vt)
    return iid, vt, fn


def main():
    iid, vt, fn = collect()
    json.dump(dict(iid=iid, vt=vt, fn=fn), open(sys.argv[1], 'w'), indent=0)
    print('接口编号', len(iid), '个，虚表', len(vt), '个，函数', sum(map(len, fn.values())), '个')


if __name__ == '__main__':
    main()
