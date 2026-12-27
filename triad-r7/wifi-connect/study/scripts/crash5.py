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

seen=set()
for x in ws:
    if x<0x80000000 or x&3 or x in seen: continue
    seen.add(x); d=u(x,20)
    if not d: continue
    if (d[11]>>31) and d[11]&3==0 and d[15]==1 and d[16] in (0,1) and d[13] in (0,1) and d[12] in (0,1) and d[14] in (0,1): print('context %08x: thread %08x stop %x removed %x paused %x ready %x hw %x'%(x,d[11],d[12],d[13],d[14],d[15],d[16]),'wake',[hex(v) for v in d[3:7]],'drained',[hex(v) for v in d[7:11]]); C=x
# cancelled: find it through the shutdown handler: second exchange
m=[q for q in mods if q[2]=='MochaWlan.sys'][0]; print('MochaWlan at %08x size %x'%(m[0],m[1]))
import capstone
md=capstone.Cs(capstone.CS_ARCH_ARM,capstone.CS_MODE_THUMB); code=w.vrd(m[0]+0x1000,0x1000)+b''.join(w.vrd(m[0]+0x2000+0x1000*k,0x1000) or b'\0'*0x1000 for k in range(12))
import re
hits=[]
for off in range(0,len(code)-40,2):
    # add.w rX, r0, #0x34 near a second add with a larger offset, both followed by ldrex/strex
    if code[off:off+2]==b'\x00\xf1' and code[off+2]==0x34: hits.append(off+0x1000)
for h in hits:
    t=[(i.address,i.mnemonic,i.op_str) for i in md.disasm(w.vrd(m[0]+h-24,120),h-24)]
    print('candidate',hex(h)); [print('   %x %s %s'%q) for q in t]
