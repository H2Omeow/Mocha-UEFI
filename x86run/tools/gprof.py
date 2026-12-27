#!/usr/bin/env python3
"""把采样落在翻译代码里的部分对回 x86 程序：gprof.py 采样文件.prof 统计版写出的.jb…

采样要和 .jb 出自同一次运行（统计版，带 --limit 和 --log）。同名的 .r12 文件用来分清是哪个进程。"""
import bisect, collections, struct, sys
rows = [tuple(int(x, 16) for x in l.split()) for l in open(sys.argv[1]) if l.strip()]
r12 = [int(l, 16) for l in open(sys.argv[1].replace('.prof', '.r12')) if l.strip()]
procs = []
for f in sys.argv[2:]:
    d = open(f, 'rb').read()
    magic, base, n, nt = struct.unpack_from('<4I', d)
    if magic != 0x424a:
        raise SystemExit(f'{f} 不是对照表')
    v = struct.unpack_from(f'<{2 * n + nt}I', d, 16)
    at, mods = 16 + 4 * (2 * n + nt), []
    while at + 72 <= len(d):
        b, s = struct.unpack_from('<2I', d, at)
        mods.append((b, s, d[at + 8:at + 72].split(b'\0')[0].decode('latin1')))
        at += 72
    procs.append((f.split('.')[-2], list(v[0:2 * n:2]), v[1:2 * n:2], set(v[2 * n:]), mods))
mod, page, blk, lost, busy = collections.Counter(), collections.Counter(), collections.Counter(), 0, 0
k = collections.Counter(pc for pc, _, psr in rows if pc >= 0x80000000 and psr & 0x80)
idle = k.most_common(1)[0][0] if k else 0
for (pc, _, _), c in zip(rows, r12):
    busy += pc != idle
    for pid, lo, x86, threads, mods in procs:
        if c in threads and lo and lo[0] <= pc < lo[-1] + 4096:
            a = x86[bisect.bisect_right(lo, pc) - 1]
            m = next(((n, a - b) for b, s, n in mods if b <= a < b + s), ('（没有模块）', a))
            mod[pid, m[0]] += 1; page[pid, m[0], m[1] >> 12 << 12] += 1; blk[pid, m[0], m[1]] += 1
            break
print(f'忙的采样 {busy}，对回 x86 代码的 {sum(mod.values()) * 100 / busy:.1f}%')
for title, c, n in (('模块', mod, 14), ('4 KB 段', page, 24), ('块', blk, 24)):
    print(title + '：' + '，'.join(f'{k[0]}:{k[1]}' + (f'+{k[2]:x}' if len(k) > 2 else '') + f' {v * 100 / busy:.1f}' for k, v in c.most_common(n)))
