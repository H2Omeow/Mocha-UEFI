"""nw.py FILE OFFSET...: the functions around file offsets that hold a constant, with the listing near its use"""
import sys,struct; sys.path.insert(0,'/tmp/claude-1000/s/453446298763/scratchpad/re')
from pearm import *
p=PE(sys.argv[1]); b=p.b
n,opt=struct.unpack_from('<H',b,p.opt-20+2)[0],struct.unpack_from('<H',b,p.opt-4)[0]
sec=[struct.unpack_from('<8sIIII',b,p.opt+opt+40*i) for i in range(n)]
def rva(o):
    for s,vs,va,rs,ro in sec:
        if ro<=o<ro+rs: return va+o-ro
for w in sys.argv[2:]:
    a=rva(int(w,16)); i=max((k for k,(x,l) in enumerate(p.fun) if x<=a),default=None); x,l=p.fun[i]
    print(f'== constant at {a:#x}: after sub_{x:x} (len {l:#x})'); t=p.text(i)
    hit=[j for j,y in enumerate(t) if '0xe01029a' in y.lower()]; print('uses in listing:',[t[j][:80] for j in hit])
    for j in hit: print('\n'.join(y[:120] for y in t[max(0,j-60):j+30]))
