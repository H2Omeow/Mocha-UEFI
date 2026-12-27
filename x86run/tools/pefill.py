#!/usr/bin/env python3
"""测试用的精简系统比正式安装少很多系统库。列出（并复制）一个 x86 程序需要、精简系统里没有、正式 15035 里有的 ARM 库：
pefill.py 程序目录 输出目录 [另外要的库…]"""
import os, pathlib, shutil, struct, subprocess, sys
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'tests'))
import winvm
full = {p.name.lower(): p for p in (HERE.parent / 'build/sysfull').iterdir()}
v = winvm.VERSIONS['15035']
lst = HERE.parent / 'build/pe15035.txt'
if not lst.exists():
    r = winvm.tool('wimlib-imagex', 'dir', v['media'] / v['wim'], str(v['index']))
    lst.write_bytes(r.stdout)
have = {l.rsplit('\\', 1)[-1].rsplit('/', 1)[-1].strip().lower() for l in lst.read_text(errors='replace').splitlines() if 'system32' in l.lower()}

def imports(path):
    d = pathlib.Path(path).read_bytes(); p = struct.unpack_from('<I', d, 60)[0]
    if d[:2] != b'MZ' or d[p:p + 4] != b'PE\0\0': return 0, [], []
    mc, ns = struct.unpack_from('<HH', d, p + 4); o = p + 24; so = o + struct.unpack_from('<H', d, p + 20)[0]
    if struct.unpack_from('<H', d, o)[0] != 0x10b: return mc, [], []
    secs = [struct.unpack_from('<IIII', d, so + 40 * k + 8) for k in range(ns)]
    def off(r):
        for vs, va, rs, ro in secs:
            if va <= r < va + max(vs, rs): return r - va + ro
        return None
    def names(rva, step, at):
        out, q = [], off(rva) if rva else None
        while q is not None:
            n = struct.unpack_from('<I', d, q + at)[0]
            if not n: break
            e = off(n)
            if e is None: break
            out.append(d[e:d.index(b'\0', e)].decode('latin1').lower()); q += step
        return out
    return mc, names(struct.unpack_from('<I', d, o + 96 + 8)[0], 20, 12), names(struct.unpack_from('<I', d, o + 96 + 13 * 8)[0], 32, 4)

root, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
own = {p.name.lower() for p in root.rglob('*') if p.is_file()}
todo, need = [], {}
for p in root.rglob('*'):
    if p.suffix.lower() in ('.dll', '.exe'):
        mc, a, b = imports(p)
        if mc == 0x14c: todo += [(n, p.name) for n in a + b]
todo += [(n.lower(), '指定') for n in sys.argv[3:]]
while todo:
    n, who = todo.pop()
    if n in need or n in have or n not in full or (n in own and who not in need): continue
    need[n] = who
    mc, a, _ = imports(full[n])
    todo += [(x, n) for x in a]
shutil.rmtree(out, ignore_errors=True); out.mkdir(parents=True)
for n in sorted(need): shutil.copy(full[n], out / n)
print(len(have), '个精简系统文件；补', len(need), '个：', ', '.join(f'{n}（{w}）' for n, w in sorted(need.items())))
