"""findc.py CONST FILE...: where 32-bit constants sit: literal, movw/movt pairs (function and nearest export)"""
import sys,struct,bisect; sys.path.insert(0,'/tmp/claude-1000/s/453446298763/scratchpad/re')
from pearm import *
want=int(sys.argv[1],16)
for f in sys.argv[2:]:
    p=PE(f); b=p.b; n=struct.unpack_from('<H',b,p.opt-18)[0]; opt=struct.unpack_from('<H',b,p.opt-4)[0]
    sec=[struct.unpack_from('<8sIIII',b,p.opt+opt+40*i) for i in range(n)]
    rva=lambda o: next((va+o-ro for s,vs,va,rs,ro in sec if ro<=o<ro+rs),None)
    out=[]; i=b.find(struct.pack('<I',want))
    while i>=0: out.append(('literal',rva(i))); i=b.find(struct.pack('<I',want),i+1)
    for i in range(0,len(b)-4,2):
        a,c=struct.unpack_from('<HH',b,i)
        if (a&0xfbf0)==0xf240 and not c&0x8000 and (((a&15)<<12)|((a>>10&1)<<11)|((c>>12&7)<<8)|(c&255))==(want&0xffff):
            rd=c>>8&15
            for j in range(i+4,min(i+40,len(b)-4),2):
                x,y=struct.unpack_from('<HH',b,j)
                if (x&0xfbf0)==0xf2c0 and (y>>8&15)==rd and (((x&15)<<12)|((x>>10&1)<<11)|((y>>12&7)<<8)|(y&255))==(want>>16): out.append(('movw',rva(i))); break
    for k,r in out:
        w=max((q for q,(x,l) in enumerate(p.fun) if r is not None and x<=r),default=None)
        print(f.split('/')[-1],k,hex(r or 0),'in/after sub_%x'%p.fun[w][0] if w is not None else '')
