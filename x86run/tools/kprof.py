#!/usr/bin/env python3
"""内核部分的采样按模块和最近的导出函数归类：kprof.py 采样文件 [模块表]（模块表由虚拟机里的 kmods.exe 输出）"""
import bisect, collections, os, sys
sys.path.insert(0, os.path.dirname(__file__))
import wine_sigs
mods = sorted((int(l.split()[0], 16), int(l.split()[1], 16), l.split()[2].lower()) for l in open(sys.argv[2] if len(sys.argv) > 2 else 'build/kmods15035.txt') if l.strip())
rows = [tuple(int(x, 16) for x in l.split()) for l in open(sys.argv[1]) if l.strip()]
idle = collections.Counter(pc for pc, _, psr in rows if pc >= 0x80000000 and psr & 0x80).most_common(1)[0][0]
rows = [r for r in rows if r[0] != idle]
n = len(rows)
ex = {}
for b, _, m in mods:
    if os.path.exists('build/kern/' + m): ex[m] = (b, sorted((r & ~1, name or f'#{o}') for name, o, r in wine_sigs.Pe('build/kern/' + m).exports()))
by, fn = collections.Counter(), collections.Counter()
for pc, lr, _ in rows:
    if pc < 0x80000000: continue
    k = bisect.bisect_right(mods, (pc, 1 << 32, '')) - 1
    m = mods[k][2] if pc - mods[k][0] < mods[k][1] else '?'
    by[m] += 1
    if m in ex:
        b, e = ex[m]
        j = bisect.bisect_right(e, (pc - b, '~')) - 1
        fn[f'{m[:5]}!{e[j][1]}+{(pc - b - e[j][0]) >> 6 << 6:x}'] += 1
print(f'内核共 {sum(by.values()) * 100 / n:.1f}%：', ', '.join(f'{a} {c * 100 / n:.1f}' for a, c in by.most_common(14)))
print('  ', ', '.join(f'{a} {c * 100 / n:.1f}' for a, c in fn.most_common(int(os.environ.get("N", 40)))))
