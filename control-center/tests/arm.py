#!/usr/bin/python3 -B
"""Compares the ARM32 painter with the 64-bit one: arm.py ARMDIR X64DIR HOST LETTERS OUTDIR. The same pages, once by the ARM32 shot.exe under qemu-arm
(host.c stands in for Windows), once by the 64-bit shot.exe under Wine; prints the largest difference of a colour value."""
import os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from PIL import Image, ImageChops

arm, x64, host, letters, out = map(Path, sys.argv[1:6])
jobs = [(w, h, p, scroll, s) for w, h in ((2048, 1456), (1536, 1968)) for p, scroll, s in ((0, 0, 0), (0, 0, 1), (0, 0, 2), (0, 0, 13), (1, 0, 0), (1, 300, 0), (2, 200, 0), (3, 0, 0), (3, 150, 1), (4, 200, 0), (5, 0, 0), (0, 0, 20))]
args = lambda j, name: [str(j[0]), str(j[1]), str(j[2]), name, str(j[3]), str(j[4])]
def on_arm(k):
    r = subprocess.run(['qemu-arm-static', '-cpu', 'cortex-a15', host, arm / 'shot.exe', letters, '4' if k % 2 else '1', *args(jobs[k], f'a{k}.bmp')], cwd=out, capture_output=True, text=True, timeout=120)
    return r.returncode, r.stderr
def by_wine(which):                                             # a dialog that a page opened stays open for the next: those pages run alone
    line = [a for k in which for a in args(jobs[k], f'x{k}.bmp')]
    subprocess.run(['wine', str(x64 / 'shot.exe'), *line], cwd=out, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=120)
alone = [k for k, j in enumerate(jobs) if j[4] >= 10]
for old in out.glob('*.bmp'):
    old.unlink()
with ThreadPoolExecutor(5) as pool:
    other = [pool.submit(by_wine, w) for w in [[k for k in range(len(jobs)) if k not in alone], *([k] for k in alone)]]
    done = list(pool.map(on_arm, range(len(jobs))))
    [o.result() for o in other]
bad = 0
for k, j in enumerate(jobs):
    a, b = (Image.open(out / f'{c}{k}.bmp').convert('RGB') for c in 'ax')
    d = ImageChops.difference(a, b)
    worst = max(hi for lo, hi in d.getextrema())
    big = sum(d.convert('L').point(lambda v: v > 4).histogram()[1:]) if worst > 4 else 0
    bad += done[k][0] != 0 or worst > 4
    print(f'{j[0]}x{j[1]} page {j[2]} scroll {j[3]} state {j[4]}: exit {done[k][0]}, largest difference {worst}, pixels over 4: {big}', done[k][1][:200], d.point(lambda v: 255 * (v > 4)).getbbox() if big else '')
print('FAIL' if bad else 'OK', bad, 'of', len(jobs))
sys.exit(bad > 0)
