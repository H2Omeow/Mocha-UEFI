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

for name,x in (('fn3',0x916d90e8),('fn2',0x9167f0e8),('fn1',0x9167e0e8)):
    print(name); [print('   +%03x'%o,' '.join(f'{v:08x}' for v in u(x+o,8))) for o in (0,0x20,0x40,0x60,0x80,0xa0,0xc0,0xe0)]
