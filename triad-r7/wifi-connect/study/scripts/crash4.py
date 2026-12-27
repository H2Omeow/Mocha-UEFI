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

i,m,b=u(sl+0xcf8,3); n=m+1; rows=[]
for k in range(n):
    x=u(b+(((i+k)&m)<<4),4)
    if x is None: break
    t=struct.pack('<I',x[0]).decode('latin1'); rows.append((t,x[1],x[2],x[3]))
rows.reverse()   # oldest first
print(len(rows),'records, oldest first; own = a command the bus driver sends for itself')
owner=None; last=None; out=[]
for k,(t,a,c,d) in enumerate(rows):
    if t=='IfRe': owner=a; last=d
    elif t in('CMDb','CMDd','TRAN'):
        cmd=a; arg=c
        who='irp %08x'%owner if owner else 'OWN'
        if a==0x34: txt='CMD52 %s fn%d reg %05x data %02x'%('write' if arg>>31 else 'read ',arg>>28&7,arg>>9&0x1ffff,arg&255)
        elif a==0x35: txt='CMD53 %s fn%d reg %05x count %x%s'%('write' if arg>>31 else 'read ',arg>>28&7,arg>>9&0x1ffff,arg&511,' blocks' if arg>>27&1 else '')
        else: txt='CMD%d %08x'%(a,arg)
        if t!='TRAN': out.append((k,who,txt))
    elif t=='IfCo': owner=None
    elif t not in('ReCp','DpcM','IsrP'): out.append((k,'?',t+' %08x %08x %08x'%(a,c,d)))
own=[o for o in out if o[1]=='OWN' or o[1]=='?']; print('commands',len(out),'own',len(own))
for o in out[-40:]: print('  %3d %-13s %s'%o)
print('all own ones:'); [print('  %3d %-13s %s'%o) for o in own]
