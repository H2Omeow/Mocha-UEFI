#!/usr/bin/python3 -B
"""Run ../hw on this computer against the GPU of ../model. Host only: no Windows, no device. Half a minute.

  w  a whole start, its memory, copies, fills, submissions, errors of programs, 64 channels
  b  a GPU that does not do what it should: which reason comes back, and what still works
  0  the start with one load that reads as an error word, for (nearly) every load there is
  1  the same with nothing but error words from there on
  2  the start that is told to stop, at every place where it asks
  p  pictures from memory to memory by the 2D engine: formats, sizes, parts, and what must not reach it
  o  4,000 operations in any order, compared with a plain copy of the memory
  k  the clock: what the chip needs, every change, work, heat, wishes, a PLL that does not do it
  s  wrong answers from the units around the GPU: clocks, power controller, memory controller, power chip

--sanitize  with the compiler's checks for addresses and undefined behaviour (the parts w, b, 2, p, o, s, k)
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TOP = HERE.parent
ROOT = TOP.parents[1]
FIRMWARE = ROOT / '.deps/gk20a-format-8e2ed51f/stock/NETB_img.bin'
HEADERS = ['hw', 'reference', *(f'../gpu-{s}/reference' for s in ('first-command', 'fifo-enable', 'memory-path', 'idle-state',
                                                                 'priv-ring'))]
PARTS = [['w'], ['b'], ['2'], ['p'], ['o'], ['s'], ['k'], *([k, str(i), '3'] for k in '01' for i in range(3))]


def compile_to(work, tree=TOP, sanitize=False):
    program = work / 'host'
    # the stock headers shift ones into the sign bit
    more = ['-fsanitize=address,undefined', '-fno-sanitize=shift', '-fno-sanitize-recover=undefined'] if sanitize else []
    done = subprocess.run(['cc', '-std=gnu11', '-O1' if sanitize else '-O2', '-g', '-Wall', '-Wextra', '-Werror', *more,
                           *(f'-I{TOP / h if h.startswith("..") else tree / h}' for h in HEADERS), '-o', program,
                           tree / 'test/host.c', tree / 'model/model.c', *sorted((tree / 'hw').glob('*.c'))],
                          capture_output=True, text=True)
    if done.returncode:
        raise SystemExit('FAIL: the test does not compile\n' + done.stderr[:4000])
    return program


def run(program, part, timeout=100):
    done = subprocess.run([program, FIRMWARE, *part], capture_output=True, text=True, timeout=timeout)
    last = re.search(r'(\d+) checks, (\d+) not true, (\d+) interrupts, (\d+) unexpected', done.stdout)
    lines = [l for l in done.stdout.splitlines() if not l.startswith('NOT TRUE')]
    return dict(part=' '.join(part), exit=done.returncode, checks=int(last[1]) if last else 0, not_true=int(last[2]) if last else -1,
                unexpected=int(last[4]) if last else -1, lines=lines[:-1],
                first=[l for l in done.stdout.splitlines() if l.startswith('NOT TRUE')][:3] + done.stderr.splitlines()[:6])


def good(r):
    return r['exit'] == 0 and r['checks'] and not r['not_true'] and not r['unexpected']


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--sanitize', action='store_true')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-host-') as tmp:
        program = compile_to(Path(tmp), sanitize=args.sanitize)
        parts = [p for p in PARTS if not args.sanitize or p[0] not in '01']
        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(lambda p: run(program, p), parts))
    if args.json:
        print(json.dumps(results, indent=1))
    else:
        for r in results:
            print(f'{r["part"]:6} {r["checks"]:6} checks, {r["not_true"]} not true;', '; '.join(r['lines']))
            print(*('       ' + l for l in r['first']), sep='\n' if r['first'] else '', end='')
    if not all(map(good, results)):
        raise SystemExit('FAIL')
    print('OK:', sum(r['checks'] for r in results), 'checks')


if __name__ == '__main__':
    main()
