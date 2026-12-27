"""crash.py DUMPDIR: the double completion: stack words around the crash with names, the IRP, the SD function's extension"""
import sys,io,contextlib,struct
D=sys.argv[1]; sys.argv=['threads.py',D,'NOTHING-OF-THIS']
src=open('/tmp/claude-1000/s/453446298763/scratchpad/wfp/threads.py').read()
cut=src.index('r=subprocess.run('); g={'__name__':'x'}
with contextlib.redirect_stdout(io.StringIO()): exec(compile(src[:cut],'threads','exec'),g)
u,nm,w=g['u'],g['nm'],g['w']; nt=g['nt']['base']
import re
regs=(open(D+'/regs.txt').read())
# trap frame: the stack slot that holds pc = nt+0x56784/5
lo,hi=0x8ed48000,0x8ed49000
ws=u(lo,1024) or ()

def hx(a,n): return ' '.join(f'{x:08x}' for x in (u(a,n) or ()))
sl=0x9170c000
print('slot b38.. (lock, queue of waiting requests, enabled flag, event, free list, list of active)'); 
for o in range(0xb30,0xb80,16): print(f'  +{o:x}',hx(sl+o,4))
print('fdo +130..150',hx(0x916ee0d0+0x130,9))
# the port's requests: free list at +b58, active list at +b60; every request object starts 0x58 before its list entry
def walk(h):
    out=[]; e=u(sl+h)[0]
    while e and e!=sl+h and len(out)<20: out.append(e-0x58); e=u(e)[0]
    return out
free,act=walk(0xb58),walk(0xb60); print('free',[hex(x) for x in free],'active',[hex(x) for x in act])
for r in free+act:
    print(' request %08x'%r); 
    for o in range(0,0xa0,16): print(f'   +{o:02x}',hx(r+o,4))
# trace ring of the port: +cf8 index, mask, base
i,m,b=u(sl+0xcf8,3); print('ring index %x mask %x base %08x'%(i,m,b))
n=0
for k in range(0,min(m+1,48)):
    a=b+(((i+k)&m)<<4); t=w.vrd(a,16)
    if t is None: break
    x=struct.unpack('<4I',t); tag=t[0:4]; print('  %3d %-6s %08x %08x %08x'%(k,''.join(chr(c) if 32<=c<127 else '.' for c in tag),x[1],x[2],x[3]))
