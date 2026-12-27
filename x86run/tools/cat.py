#!/usr/bin/env python3
"""把采样按地址归成大类：cat.py 采样文件…  （内核 / 各系统库 / 其余按 1 MB 分段，翻译代码就在其余里）"""
import collections, sys
for f in sys.argv[1:]:
    rows = [tuple(int(x, 16) for x in l.split()) for l in open(f) if l.strip()]
    if not rows: continue
    k = collections.Counter(pc for pc, _, psr in rows if pc >= 0x80000000 and psr & 0x80)
    idle = k.most_common(1)[0] if k else (0, 0)
    busy = [r[0] for r in rows if r[0] != idle[0]]
    n = len(busy)
    kern = sum(p >= 0x80000000 for p in busy)
    seg = collections.Counter(p >> 20 for p in busy if p < 0x80000000)
    print(f, f'采样 {len(rows)} 空闲 {idle[1] * 100 // len(rows)}%  忙时：内核 {kern * 100 / n:.1f}%', ' '.join(f'{a:03x}:{c * 100 / n:.1f}' for a, c in seg.most_common(16)))
