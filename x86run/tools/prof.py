#!/usr/bin/env python3
"""把 winvm.py 的 prof 采样按模块和函数归类：prof.py 采样文件 程序日志 [映射文件]"""
import bisect, collections, re, sys
prof, log, mapf = sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else 'build/win/x86run.map'
mods = {}
for m in re.finditer(r'系统库 (\S+) 在 (\w+)|LoadLibrary\((\S+)\) = (7\w+)', open(log, errors='replace').read()):
    mods[int(m.group(2) or m.group(4), 16)] = (m.group(1) or m.group(3)).split('\\')[-1].lower()
bases = sorted(mods)
syms = []
for m in re.finditer(r'^ \d{4}:\w{8}\s+(\S+)\s+\w{8}(\w{8})\s', open(mapf).read(), re.M):
    if not m.group(1).startswith('.L'):
        syms.append((int(m.group(2), 16), m.group(1)))
syms.sort()
link = 0x5f000000
rows = [tuple(int(x, 16) for x in l.split()) for l in open(prof) if l.strip()]
idle = collections.Counter(pc for pc, _, psr in rows if pc >= 0x80000000 and psr & 0x80).most_common(1)     # 关着中断停在同一处：等中断的空闲循环
every = len(rows)
if idle and idle[0][1] > every // 50:
    rows = [r for r in rows if r[0] != idle[0][0]]
print(f'空闲 {(every - len(rows)) * 100 / every:.0f}%，以下只算忙的时候')
top, fn, kern = collections.Counter(), collections.Counter(), collections.Counter()
self_base = None
jits = [int(x, 16) for x in re.findall(r'翻译区 (\w+)', open(log, errors='replace').read())]      # 每个进程一个
me = re.search(r'自身 (\w+)', open(log, errors='replace').read())
me = int(me.group(1), 16) if me else link
def fname(pc):
    k = bisect.bisect_right(syms, (pc - me + link, '~')) - 1
    return syms[k][1] if k >= 0 else '?'
for pc, lr, psr in rows:
    if pc >= 0x80000000: top['内核'] += 1; kern[hex(pc & ~0xff)] += 1
    elif me <= pc < me + 0x100000: top['x86run 自身'] += 1; fn[fname(pc)] += 1
    else:
        k = bisect.bisect_right(bases, pc) - 1
        top[mods[bases[k]] if k >= 0 and pc - bases[k] < 0x1800000 else '翻译出的代码' if any(j <= pc < j + (64 << 20) for j in jits) else '其他'] += 1
n = len(rows)
print(n, '个采样')
for t, c in top.most_common(14): print(f'  {c * 100 / n:5.1f}%  {t}')
print('自身函数：', ', '.join(f'{a} {c * 100 / n:.1f}%' for a, c in fn.most_common(16)))
print('内核热点：', ', '.join(f'{a} {c * 100 / n:.1f}%' for a, c in kern.most_common(10)))
# 系统库按最近的导出函数归类
sys.path.insert(0, 'tools')
import os
import wine_sigs
for name in ('ntdll.dll',):
    p = f'build/sysfull/{name}'
    base = next((b for b in bases if mods[b] == name), None)
    if base is None or not os.path.exists(p): continue
    ex = sorted((r & ~1, n or f'#{o}') for n, o, r in wine_sigs.Pe(p).exports())
    c = collections.Counter()
    for pc, lr, _ in rows:
        if base <= pc < base + 0x200000:
            k = bisect.bisect_right(ex, (pc - base, '~')) - 1
            c[f'{ex[k][1]}+{(pc - base - ex[k][0]) >> 8 << 8:x}'] += 1
    print(name + '：', ', '.join(f'{a} {v * 100 / n:.1f}%' for a, v in c.most_common(24)))
