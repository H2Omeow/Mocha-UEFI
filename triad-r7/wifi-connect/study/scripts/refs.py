"""refs.py FILE RVA...: who points at these functions: data words, movw/movt pairs, literal pools; with the function that holds the reference"""
import sys,struct,bisect; sys.path.insert(0,'/tmp/claude-1000/s/453446298763/scratchpad/re')
from pearm import *
p=PE(sys.argv[1]); b=p.b; n=struct.unpack_from('<H',b,p.opt-18)[0]; opt=struct.unpack_from('<H',b,p.opt-4)[0]
sec=[struct.unpack_from('<8sIIII',b,p.opt+opt+40*i) for i in range(n)]; base=struct.unpack_from('<I',b,p.opt+28)[0]
rva=lambda o: next((va+o-ro for s,vs,va,rs,ro in sec if ro<=o<ro+rs),None)
name=lambda r: next((s.strip(b'\0').decode() for s,vs,va,rs,ro in sec if va<=r<va+max(vs,rs)),'?')
starts=sorted(x for x,l in p.fun)
def inside(r):
    i=bisect.bisect_right(starts,r)-1; return starts[i] if i>=0 else 0
for a in sys.argv[2:]:
    f=int(a,16)
    for w in (base+f+1,base+f):
        i=b.find(struct.pack('<I',w))
        while i>=0:
            r=rva(i); print(a,'pointer %08x at rva %x (%s), after sub_%x'%(w,r or 0,name(r or 0),inside(r or 0)))
            i=b.find(struct.pack('<I',w),i+1)
