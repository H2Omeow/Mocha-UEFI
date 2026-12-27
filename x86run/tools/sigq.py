#!/usr/bin/env python3
"""查 src/win/sigs.inc 里某个函数的签名：sigq.py 名字…（可写 库.dll!名字）"""
import re, sys
from pathlib import Path
t = (Path(__file__).resolve().parents[1] / 'src/win/sigs.inc').read_text()
def arr(n): return [int(x, 0) for x in re.search(rf'{n}\[\d+\] = \{{(.*?)\}};', t, re.S).group(1).replace('\n', '').split(',') if x]
text, off, h, fs = bytes(arr('sig_text')), arr('sig_off'), arr('fn_hash'), arr('fn_sig')
idx = {a: b for a, b in zip(h, fs)}
for n in sys.argv[1:]:
    v = 0x811c9dc5
    for b in n.encode(): v = ((v ^ b) * 0x01000193) & 0xffffffff
    s = idx.get(v)
    print(n, '没有' if s is None else text[off[s]:text.index(b'\0', off[s])].decode('latin1'))
