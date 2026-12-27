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

irp,ext=0x998802f8,0x9167e0e8
def hx(a,n): return [f'{x:08x}' for x in (u(a,n) or ())]
print('irp',hx(irp,12)); i=u(irp,28)
b=w.vrd(irp,0x70); print('type',struct.unpack_from('<h',b,0)[0],'size',struct.unpack_from('<H',b,2)[0],'status %08x'%struct.unpack_from('<I',b,0x18)[0],'info %x'%struct.unpack_from('<I',b,0x1c)[0],'StackCount',b[0x22],'CurrentLocation',b[0x23],'thread %08x'%struct.unpack_from('<I',b,0x50)[0],'csl %08x'%struct.unpack_from('<I',b,0x60)[0])
print('stack location used by the bus driver',hx(0x99880390,10))
print('next locations',hx(0x99880368,10),hx(0x998803b8,10),hx(0x998803e0,10))
e=lambda o:u(ext+o)[0]
print('function: mark +4 =%08x  power +70=%x +74=%x  +98=%x +94=%x'%(e(4),e(0x70),e(0x74),e(0x98),e(0x94)))
sl=e(0x580); fdo=u(sl+8)[0]; print('slot %08x fdo %08x fdo power +70=%x +74=%x'%(sl,fdo,u(fdo+0x70)[0],u(fdo+0x74)[0]))
# every function of the slot
f=u(sl+0xc)[0]; k=0
while f and k<8:
    x=u(f+0x28)[0]; print(' device %08x ext %08x mark %08x power %x/%x +98=%x fn %x'%(f,x,u(x+4)[0],u(x+0x70)[0],u(x+0x74)[0],u(x+0x98)[0],w.vrd(x+0x94,1)[0])); f=u(x+0x90)[0]; k+=1
print('slot words 0x10..0x50',hx(sl+0x10,16)); print('slot ad8 %x ae0 %x ae1 %x ae2 %x'%(u(sl+0xad8)[0],w.vrd(sl+0xae0,1)[0],w.vrd(sl+0xae1,1)[0],w.vrd(sl+0xae2,1)[0]))
