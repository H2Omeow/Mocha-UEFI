"""who calls / references the given functions of a module"""
from pearm import *
import sys
p = PE(B + (sys.argv[1] + '.sys'))
want = {int(a, 16) for a in sys.argv[2:]}
for i, f in enumerate(p.fun):
    try: t = p.text(i)
    except Exception as e: continue
    for line in t:
        for w in want:
            if f'#{w:#x} ' in line + ' ' and ('bl' in line or 'b.w' in line or ' b ' in line): print(f'{f[0]:x}', line)
