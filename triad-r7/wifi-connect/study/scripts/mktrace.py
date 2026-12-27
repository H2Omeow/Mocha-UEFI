"""mktrace.py NAME...: function 1 of conn/NAME/tree with a trail of what Windows asks and what it is told -> conn/trace/NAME.sys. For QEMU guests only."""
import concurrent.futures as cf, re, shutil, subprocess, sys; sys.dont_write_bytecode = True
from pathlib import Path
W = Path('/tmp/claude-1000/s/453446298763/scratchpad/conn'); sys.path.insert(0, 'triad-r7/wifi-start-fix')
import build as b
FRAMESON = '--frames' in sys.argv; sys.argv = [a for a in sys.argv if a != '--frames']
old = (W.parent / 'wfp/mktrace.py').read_text()
code = old[old.index('def sub('):old.index("    if kind=='on':")].replace('#define ROWS 480', '#define ROWS 1600')
code = code.replace("shutil.copytree(SRC,d/'tree',symlinks=True)", "shutil.copytree(W/kind/'tree',d/'tree',symlinks=True)")
link = old[old.index('    b.load_fix.ROOT=None'):old.index("if __name__=='__main__'")]
a = "['MochaWlan.sys']; shutil.copyfile(f,O/f'{kind}.sys');"; assert link.count(a) == 1
link = link.replace(a, "; shutil.copyfile(f['MochaSdio.sys'],O/f'{kind}-f2.sys'); f=f['MochaWlan.sys']; shutil.copyfile(f,O/f'{kind}.sys');")
# frames too: kind 11 = a frame Windows wants sent (length, start of the 802.11 header, result), 12 = a received frame that is dropped (length, type, why)
FRAMES = """
    s=(w/'station.c').read_text(); a='NDIS_STATUS StaTransmit(STA *s,PNET_BUFFER_LIST list){'; assert s.count(a)==1
    s=s.replace(a,'static NDIS_STATUS transmitOne(STA *s,PNET_BUFFER_LIST list){')+chr(10)+'NDIS_STATUS StaTransmit(STA *s,PNET_BUFFER_LIST list){static ULONG told;NDIS_STATUS st=transmitOne(s,list);ULONG head[8]={0};UCHAR room[32];PNET_BUFFER nb=NET_BUFFER_LIST_FIRST_NB(list);ULONG n=nb?NET_BUFFER_DATA_LENGTH(nb):0;UCHAR *p=n>=32?NdisGetDataBuffer(nb,32,room,1,0):NULL;if(p)RtlCopyMemory(head,p,32);if(told++<200)StaTrace(11|(s->authorized?0x100:0)|(head[7]>>16<<16),n,head[0],(ULONG)st);return st;}'+chr(10)
    a='||!accept(s,e)){s->rxDrop++;return;}'; assert s.count(a)==1
    s=s.replace(a,'||!accept(s,e)){static ULONG told2;if(told2++<200)StaTrace(12|(s->authorized?0x100:0),len,(ULONG)e[12]<<8|e[13],s->filter);s->rxDrop++;return;}')
    (w/'station.c').write_text(s)
"""
O = W / 'trace'; exec(code + (FRAMES if FRAMESON else '') + link)
if __name__ == '__main__':
    O.mkdir(exist_ok=True)
    with cf.ThreadPoolExecutor(2) as p:
        for k in sys.argv[1:]: (O / f'{k}.sys').unlink(missing_ok=True)          # never leave an older driver behind
        done = list(p.map(make, sys.argv[1:]))
    for k in done: print(*k)
    sys.exit(any(not isinstance(k[1], int) for k in done))
