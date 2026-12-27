"""Local Thumb GUI harness. Inherits only the existing general-purpose instruction/API fixture."""
from pathlib import Path
from types import SimpleNamespace
import hashlib, json, runpy
import pefile
from unicorn import UC_PROT_READ, UC_PROT_WRITE, UC_PROT_EXEC

HERE=Path(__file__).resolve().parent
arm=runpy.run_path(str(HERE.parents[1]/'cpu-gpu-check/test_arm.py'))
Machine,PAGE,STACK,RET,SP,LR,PC,R=[arm[k] for k in ('Machine','PAGE','STACK','RET','SP','LR','PC','R')]
MAIN,BTN,CLOSE=0x100,0x101,0x102
ABC='23456789ABCDEFGHJKLMNPQRSTUVWXYZ'
SSID='MOCHA-'+ABC[:10]; KEY='-'.join(ABC[i:i+4] for i in range(10,26,4))

def wide(s): return (s+chr(0)).encode('utf-16-le')

def load():
    raw=(HERE/'WIFIJOIN.EXE').read_bytes(); meta=json.loads((HERE/'build.json').read_bytes())
    digest=hashlib.sha256(raw).hexdigest(); assert (digest,len(raw))==(meta['sha256'],meta['bytes'])
    with pefile.PE(data=raw) as pe:
        h=pe.OPTIONAL_HEADER; base=h.ImageBase
        assert (pe.FILE_HEADER.Machine,h.Magic,h.Subsystem,h.AddressOfEntryPoint&1)==(0x1c4,0x10b,2,1)
        b=SimpleNamespace(base=base,size=h.SizeOfImage,mem=pe.get_memory_mapped_image(),
            imports=[(i.name.decode(),i.address) for d in pe.DIRECTORY_ENTRY_IMPORT for i in d.imports],
            entry=base+h.AddressOfEntryPoint,sections=[])
        for s in pe.sections:
            f=s.Characteristics; b.sections.append((base+s.VirtualAddress,(s.Misc_VirtualSize+PAGE-1)&-PAGE,
                UC_PROT_READ|(UC_PROT_WRITE if f&0x80000000 else 0)|(UC_PROT_EXEC if f&0x20000000 else 0)))
    return b,digest

class GUI(Machine):
    def __init__(self,b,case):
        super().__init__(b); self.case=case; self.proc=self.exit=self.ctx=None; self.runloop=False
        self.enabled=self.timer=False; self.wlan=False; self.nwl=self.calls=self.rng=self.xml=0; self.now=80; self.drawing=[]
        for name,n in {'GetModuleHandleW':1,'SetProcessDPIAware':0,'LoadCursorW':2,'CreateSolidBrush':1,
            'ShowWindow':2,'UpdateWindow':1,'SetForegroundWindow':1,'MoveWindow':6,'CreateFontW':14,
            'SendMessageW':4,'InvalidateRect':3,'SelectObject':2,'DeleteObject':1,'EndPaint':2,
            'FillRect':3,'BeginPaint':2,'SetTextColor':2,'SetBkMode':2,'DefWindowProcW':4,
            'PostQuitMessage':1,'MessageBoxW':4}.items(): self.api(name,n,lambda *a:1)
        api=self.api; api('memcpy',3,lambda d,s,n:self.write(d,self.read(s,n)) or d)
        api('memcmp',3,lambda a,b,n:int(self.read(a,n)!=self.read(b,n)))
        arg='"X:'+chr(92)+'Program Files'+chr(92)+'WIFIJOIN.EXE"'+(' a' if case=='args' else '')
        raw=wide(arg); p=self.alloc(len(raw),raw); api('GetCommandLineW',0,lambda:p)
        api('GetMessageW',4,self.getmsg); api('ExitProcess',1,self.stop); api('BCryptGenRandom',4,self.random)
        api('RegisterClassW',1,self.register); api('CreateWindowExW',12,self.create)
        api('GetSystemMetrics',1,lambda k:1536 if k==0 else 2048); api('GetClientRect',2,self.rect)
        api('DrawTextW',5,self.draw_text); api('wsprintfW',4,self.code)
        api('EnableWindow',2,self.enable); api('IsWindowEnabled',1,lambda w:int(self.enabled))
        api('SetTimer',4,self.set_timer); api('KillTimer',2,self.kill_timer); api('GetTickCount',0,lambda:self.now)
    def getmsg(self,*a):
        if not self.runloop:
            self.u.reg_write(R[0],0); self.ctx=self.u.context_save(); self.u.emu_stop()
        return 0
    def stop(self,code): self.exit=code; self.u.emu_stop()
    def register(self,p): self.proc=self.word(p+4); return 1
    def create(self,style,cl,title,*a): return {'Mocha phone hotspot':MAIN,'Connect':BTN,'Close':CLOSE}[self.string(title,True)]
    def random(self,h,out,n,f):
        assert (h,n,f)==(0,26,2); self.seed=out; self.rng+=1; self.write(out,bytes(range(n)))
        return 0xc0000001 if self.case=='rng' else 0
    def rect(self,w,p):
        for i,v in enumerate((0,0,1536,2048)): self.setword(p+4*i,v)
        return 1
    def draw_text(self,dc,t,n,b,f):
        if not f&0x400: self.drawing.append(self.string(t,True))
        return 1
    def code(self,out,fmt,msg,num):
        assert self.string(fmt,True)=='%s (0x%08lX)'; s=self.string(msg,True)+' (0x%08X)'%num
        self.write(out,wide(s)); return len(s)
    def enable(self,w,on): assert w==BTN; self.enabled=bool(on); return 1
    def set_timer(self,w,i,ms,fn):
        assert (w,i,ms,fn)==(MAIN,1,750,0); self.timer=self.case!='no-timer'; return int(self.timer)
    def kill_timer(self,w,i): self.timer=False; return 1
    def start(self):
        self.u.reg_write(SP,STACK+8*PAGE); self.u.reg_write(LR,RET|1)
        self.u.emu_start(self.b.entry,RET,count=500000)
        if self.case=='args': assert self.exit==87 and not self.rng and not self.proc; return
        assert self.ctx and self.proc and self.rng==1 and not self.nwl; assert self.read(self.seed,26)==bytes(26)
        self.msg(1); self.msg(6,1)
    def msg(self,msg,w=0,l=0):
        sp=STACK+4*PAGE
        for r,v in zip(R,(MAIN,msg,w,l)): self.u.reg_write(r,v)
        self.u.reg_write(SP,sp); self.u.reg_write(LR,RET|1)
        self.u.emu_start(self.proc|1,RET,count=500000)
        assert self.u.reg_read(PC)==RET and self.u.reg_read(SP)==sp
    def screen(self): self.drawing=[]; self.msg(15); return self.drawing[-1]
    def end(self):
        self.msg(2); self.runloop=True; self.u.context_restore(self.ctx)
        self.u.emu_start(self.u.reg_read(PC)|1,RET,count=200000); assert self.exit==0 and not self.wlan
