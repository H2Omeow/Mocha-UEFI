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
where=[lo+4*i for i,x in enumerate(ws) if x&~1==nt+0x56784]
print('pc of the fault on the stack at',[hex(x) for x in where],'nt',hex(nt))
def show(a,n):
    for i in range(n):
        v=u(a+4*i)
        if v is None: continue
        t=nm(v[0]) if v[0]>=0x80000000 else None
        print(f'  {a+4*i:08x} {v[0]:08x}',t or '')
for x in where[-1:]: show(x-0x60,30)
print('---'); show(0x8ed48af0,64)
