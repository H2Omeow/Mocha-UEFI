import sys, tempfile; sys.dont_write_bytecode=True
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent)); import aptest as a
C=Path(__file__).resolve().parents[1]
def slow(tree,ms):
    with tempfile.TemporaryDirectory(dir=C) as t:
        w=a.world(tree,Path(t),(f'-DMODEL_SLOW_CLOCK={ms}',)); print(' slow clock',ms,'first start',w.start(),end=''); w.lib.mw_stop(w.ctx,0); out=[]
        for i in range(4): out.append(w.start()); w.h.ms+=2000<<i
        print(' then',out, 'late clock',w.h.counters()[0]['late_clock'])
def link(tree):
    with tempfile.TemporaryDirectory(dir=C) as t:
        w=a.world(tree,Path(t),('-DMODEL_LINK_ONLY',)); w.start(); r=a.join(w,a.chip2.NAME,a.AP1,1,a.RSN); w.run(300); print(' link event only: join',r,'links',w.links, 'handshake', a.handshake(w,a.AP1,a.chip2.PMK) if w.links and w.links[-1][0] else 'not tried')
for n in sys.argv[1:]: print(n); slow(C/n/'tree',50); slow(C/n/'tree',3000); link(C/n/'tree')
