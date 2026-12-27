"""lit.py FILE RVA...: instructions that load a literal stored at RVA, with context"""
import sys; sys.path.insert(0,'/tmp/claude-1000/s/453446298763/scratchpad/re')
from pearm import *
import re
p=PE(sys.argv[1]); want=[int(x,16) for x in sys.argv[2:]]; b=p.b
for i,(x,l) in enumerate(p.fun):
    try: t=p.text(i)
    except Exception: continue
    for j,y in enumerate(t):
        m=re.search(r'^\s*(\w+)\s+ldr\S*\s+\w+, \[pc(?:, #(0x[0-9a-f]+|\d+))?\]',y)
        if not m: continue
        a=(int(m.group(1),16)+4&~3)+int(m.group(2) or '0',0)
        if a in want: print('sub_%x'%x,'literal',hex(a)); print('\n'.join('   '+k[:106] for k in t[max(0,j-14):j+16]))
