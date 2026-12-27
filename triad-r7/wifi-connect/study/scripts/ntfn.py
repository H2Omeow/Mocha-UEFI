"""ntfn.py RVA...: which function of the kernel an address belongs to (nearest export) and its listing around the address"""
import sys,struct,bisect; sys.path.insert(0,'/tmp/claude-1000/s/453446298763/scratchpad/re')
from pearm import *
f,*want=sys.argv[1:]
p=PE(f); b=p.b
va,size=struct.unpack_from('<II',b,p.opt+96); o=p.off(va)
_,_,_,_,nm,base,nf,nn,fa,na,oa=struct.unpack_from('<IIHHIIIIIII',b,o)
ex=sorted((struct.unpack_from('<I',b,p.off(fa)+4*struct.unpack_from('<H',b,p.off(oa)+2*i)[0])[0]&~1,p.cstr(struct.unpack_from('<I',b,p.off(na)+4*i)[0])) for i in range(nn))
def name(a):
    i=bisect.bisect_right(ex,(a,'~'))-1; return f'{ex[i][1]}+{a-ex[i][0]:#x}'
for w in want:
    w=int(w,16); i=p.of(w); a,l=p.fun[i]; print(f'== {w:#x} in sub_{a:x} (len {l:#x}), nearest export {name(a)}')
    t=p.text(i); k=next((j for j,x in enumerate(t) if int(x.split()[0],16)>=(w&~1)),0)
    print('\n'.join(x[:110] for x in t[max(0,k-45):k+12]))
