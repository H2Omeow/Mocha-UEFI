#!/usr/bin/python3
"""Build and exercise the private mapping owner with no Windows or GPU access."""
import argparse
from collections import Counter
import hashlib
import importlib.util
import itertools
import json
from pathlib import Path
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
SPAN = HERE.parent / 'gpu-submit-span'
GP = HERE.parent / 'gpu-gpfifo'
spec = importlib.util.spec_from_file_location('existing_span_check', SPAN/'check.py')
src = importlib.util.module_from_spec(spec)
spec.loader.exec_module(src)
from pefile import PE
from verify import Thumb, ARGS, rg, DATA, END, OUT, STACK, STOP

OPS = ('BindBacking', 'StageHeld', 'Expose', 'Discard', 'Completed', 'BeginClose', 'FinishClose')
API = ['MochaGpu'+n for n in OPS]
ABI = 'MochaGpuHoldAbi'
LAYOUT = (0x300e,4,4,40,80,44,60,72,80,0,8,12,16,1,2,4,32,16,24,56,40,48,52,136,56,64,72,16,8,12,32,24,28,20,4,8,40,32)
OK = 0
ARG, PHASE, STALE, ROUTE, BUSY, LIMIT, BACKING, EVIDENCE = range(0x20,0x28)
A, B, SHADOW, PROP, ABANDON = (OUT+i for i in (0x80,0x180,0x381,0x4e0,0x580))
MASK = (1<<64)-1
DEFAULT = dict(adapter=0x1110, ctx=0x2220, lease=0x300000007, segment=2,
               size=4096, physical=0x18001000, va=0x109000000, epoch=0x100000001, node=2, engine=3)
LE = lambda fmt, *v: struct.pack('<'+fmt, *v)

def need(test, msg):
    if not test:
        raise ValueError(msg)


def build(w):
    w.mkdir()
    src.gp.build(w/'ring')
    local = [HERE/'lifetime.h', SPAN/'span.h', GP/'gpfifo.h']
    used = {}
    for c, h in [(SPAN/'span.c',local[1:]), (HERE/'lifetime.c',local), (HERE/'abi.c',local)]:
        used.update(src.kit.compile_unit(w,c,c.stem+'.obj',[c,*h]))
    objs = ['lifetime.obj','abi.obj','span.obj','ring/gpfifo.obj']
    src.kit.link_replay(w,objs,[*API,ABI+',DATA'])
    pe = PE(str(w/'replay.dll')); hdr = pe.OPTIONAL_HEADER
    names = {e.name.decode(): e.address for e in pe.DIRECTORY_ENTRY_EXPORT.symbols if not e.forwarder}
    need(set(names)==set(API+[ABI]) and all(names[k]&1 for k in API), 'missing Thumb exports')
    need(pe.FILE_HEADER.Machine==0x1c4 and hdr.Magic==0x10b and hdr.AddressOfEntryPoint==0 and
         not any(hdr.DATA_DIRECTORY[i].Size for i in (1,4,9,13)) and
         not any(s.Characteristics & 0x80000000 for s in pe.sections), 'not a read-only, no-entry, import-free replay image')
    need(struct.unpack('<38I',pe.get_data(names[ABI],152))==LAYOUT,'WDK layout/interrupt enums differ')
    pe.close()
    return {n:src.sha((w/n).read_bytes()) for n in objs+['replay.dll']},used


def binding(v):
    return LE('IIQIIQQQII',*(v[k] for k in ('adapter','ctx','lease','segment','size','physical','va','epoch','node','engine')))


def key(v, book):
    return LE('IIQQI4x',v['adapter'],v['ctx'],v['lease'],v['epoch'],book)


def ticket(epoch,lease,serial,book,slot):
    return LE('QQQII',epoch,lease,serial,book,slot)


class Run:
    def __init__(self, dll):
        self.arm = Thumb(dll,[*API,ABI]); self.u = self.arm.u
        self.count = Counter(); self.groups = Counter(); self.rejections = 0; self.hash = hashlib.sha256()

    def fresh(self, group, last=0):
        self.group = group; self.page = bytearray(src.PAGE)
        for b in (A,B):
            self.page[b-OUT:b-OUT+136] = bytes(136)
            struct.pack_into('<Q',self.page,b-OUT+56,last)
        self.u.mem_write(OUT,bytes(self.page))

    def inp(self, addr, data):
        self.u.mem_write(addr,data); return addr

    def call(self, op, args, want, changes=()):
        u = self.u; sp = STACK+0x7fe0
        for r,n in zip(ARGS,list(args)+[0]*4): u.reg_write(r,n)
        u.mem_write(sp,LE('I',args[4] if len(args)>4 else 0x65a7b78c))
        for r,n in zip(src.SAVED,src.SEEDS): u.reg_write(r,n)
        u.reg_write(rg.UC_ARM_REG_SP,sp); u.reg_write(rg.UC_ARM_REG_LR,STOP|1)
        u.emu_start(self.arm.sym['MochaGpu'+op]|1, STOP, count=10000)
        label = f'{self.group} / {op} / {sum(self.count.values())+1}'
        need(u.reg_read(rg.UC_ARM_REG_PC)==STOP and u.reg_read(rg.UC_ARM_REG_SP)==sp and
             [u.reg_read(r) for r in src.SAVED]==src.SEEDS, label+' ABI')
        actual = u.reg_read(ARGS[0]); need(actual==want,label+f' returned {actual:#x}, expected {want:#x}')
        need(not changes or not want, 'test attempted to permit writes on error')
        for addr, buf in changes:
            i=addr-OUT; need(0<=i and i+len(buf)<=4096, 'oracle bounds'); self.page[i:i+len(buf)]=buf
        got = bytes(u.mem_read(OUT,4096))
        if got!=self.page:
            off=next(i for i in range(4096) if got[i]!=self.page[i]); raise ValueError(f'{label} byte {off:#x}: got {got[off]:02x}, expected {self.page[off]:02x}')
        self.count[op]+=1; self.groups[self.group]+=1; self.rejections+=bool(want)
        self.hash.update(op.encode()+LE('I',want)+got)

    def bind(self,v,want=OK,b=A):
        data=binding(v)
        self.call('BindBacking',[b,self.inp(DATA,data)],want,[] if want else [(b,data),(b+64,LE('I',1))])

    def stage(self,v,fence,want=OK,b=A,keybook=None,k=None,ring=(8,3,7),buf=SHADOW,cap=64,**fields):
        pv=dict(src.BASE,**{x:v[x] for x in ('adapter','ctx','lease','segment','size','physical','va')})
        pv.update(fence=fence,node=0xbad0,engine=v['engine']);pv.update(fields)
        _,p,_=src.records(dict(zip(src.KEYS,src.LAYOUT)),pv);p=bytearray(p);struct.pack_into('<I',p,60,pv['engine'])
        q=LE('IIIII',buf,cap,*ring); a=[b,self.inp(DATA+128,key(k or v,b if keybook is None else keybook)),
              self.inp(END-80,bytes(p)),self.inp(DATA+256,q),PROP]
        changes=[]; tok=None
        if not want:
            i=b-OUT; serial=struct.unpack_from('<Q',self.page,i+56)[0]+1
            slot=next(x for x in range(4) if not struct.unpack_from('<I',self.page,i+84+x*16)[0])
            tok=ticket(v['epoch'],v['lease'],serial,b,slot)
            slots,get,put=ring; va=v['va']+pv['start']; num=(pv['end']-pv['start'])//4
            changes=[(b+56,LE('Q',serial)),(b+72+16*slot,LE('QII',serial,fence,1)),
                     (buf+8*put,LE('II',va&0xffffffff,(va>>32)|(num<<10))),
                     (PROP,tok+LE('II',(put+1)%slots,(get-put-2)%slots))]
        self.call('StageHeld',a,want,changes);return tok

    def event(self,op,t,want=OK,b=A,note=None):
        args=[b,self.inp(DATA+320,t)]
        if op=='Completed':
            typ,fence,node,engine=note; n=bytearray(80); struct.pack_into('<I',n,0,typ)
            struct.pack_into('<III',n,8,fence,node,engine); args.append(self.inp(END-80,bytes(n)))
        ch=[] if want else [(b+84+16*struct.unpack_from('<I',t,28)[0],LE('I',2 if op=='Expose' else 0))]
        self.call(op,args,want,ch)

    def begin(self,v,want=OK,b=A,keybook=None):
        self.call('BeginClose',[b,self.inp(DATA+128,key(v,b if keybook is None else keybook))],want,
                  [] if want else [(b+64,LE('I',2))])

    def finish(self,v,facts=0,want=OK,b=A,abandoned=0,keybook=None):
        ch=[]
        if not want:
            ch=[(b,bytes(8)),(b+64,bytes(4)),(ABANDON,LE('I',abandoned))]
            if facts==3: ch.extend((b+84+16*i,bytes(4)) for i in range(4))
        self.call('FinishClose',[b,self.inp(DATA+128,key(v,b if keybook is None else keybook)),facts,ABANDON],want,ch)


def cases(r):
    v=DEFAULT.copy(); cp=lambda **kw: dict(v,**kw); done=lambda f:(1,f,v['node'],v['engine'])
    r.fresh('admission')
    for name,nargs in zip(OPS,(2,5,2,2,3,2,4)):
        for k in range(nargs):
            if name=='FinishClose' and k==2: continue # integer flags, not a pointer
            args=[A,DATA,END-80,DATA+256,PROP][:nargs];args[k]=0;r.call(name,args,ARG)
    for f,val in [('epoch',0),('adapter',0),('ctx',0),('lease',0)]: r.bind(cp(**{f:val}),STALE)
    for f,val in [('size',0),('size',6),('va',0x7fffffc),('va',1<<34),('va',(1<<34)-4),('va',v['va']+2),
                  ('physical',MASK),('physical',(1<<63)-4095)]: r.bind(cp(**{f:val}),BACKING)
    r.begin(v,PHASE);r.finish(v,want=PHASE);r.bind(v);r.bind(cp(lease=v['lease']+1),PHASE)
    for f in ('lease','epoch','ctx','adapter'): r.stage(v,11,STALE,k=cp(**{f:v[f]+1}))
    r.stage(v,11,STALE,keybook=B);r.stage(v,11,ROUTE,engine=4)
    for kw,ret in [({'flags':1},0x102),({'flags':0x80},0x102),({'virtual':4},0x102),({'packet_ctx':0x3330},0x103),
                   ({'segment':9},0x104),({'size':4092},0x104),({'physical':0x18002000},0x104),
                   ({'start':68,'end':64},0x105),({'end':97},0x105),({'ring':(8,0,7)},0x203),
                   ({'ring':(7,3,6)},0x202),({'cap':8},0x202),({'buf':0},0x201)]: r.stage(v,11,ret,**kw)
    t=r.stage(v,11);r.stage(v,12,BUSY);r.event('Completed',t,PHASE,note=done(11));r.event('Discard',t)
    r.event('Discard',t,STALE);r.event('Expose',t,STALE)
    t=r.stage(v,11);r.event('Expose',t);r.event('Expose',t,PHASE);r.event('Discard',t,PHASE);r.stage(v,11,BUSY)
    for typ in (0,2,3,4,0xffffffff):r.event('Completed',t,EVIDENCE,note=(typ,11,2,3))
    for note in [(1,12,2,3),(1,11,9,3),(1,11,2,9)]:r.event('Completed',t,EVIDENCE,note=note)
    for offset in (0,4,8,12,16,20,24,28):
        bad=bytearray(t);bad[offset]^=0x80;r.event('Completed',bytes(bad),STALE,note=done(11))
    r.event('Completed',t,note=done(11));r.event('Completed',t,STALE,note=done(11));r.begin(v);r.finish(v)

    for order in itertools.permutations(range(4)):
        r.fresh('all_four_hold_retirement_orders');r.bind(v);ts=[];fences=(0xfffffffe,0xffffffff,0,1)
        for i,f in enumerate(fences):
            a=r.stage(v,f,ring=(8,0,i));ts.append(a);r.event('Expose',a)
        r.stage(v,99,LIMIT,ring=(8,4,6));r.begin(v);r.begin(v);r.stage(v,100,PHASE);r.finish(v,want=BUSY)
        for i in order:
            r.event('Completed',ts[i],note=done(fences[i]));r.event('Completed',ts[i],STALE,note=done(fences[i]))
            if i!=order[-1]:r.finish(v,want=BUSY)
        r.finish(v)

    r.fresh('closing_and_rebind');r.bind(v);old=r.stage(v,99);r.event('Expose',old)
    private=r.stage(v,100,ring=(8,3,0));r.begin(v);r.event('Expose',private,PHASE);r.stage(v,101,PHASE)
    for f in (1,2,4,7,0xffffffff):r.finish(v,f,EVIDENCE)
    r.finish(v,want=BUSY);r.finish(v,3,abandoned=2);r.event('Completed',old,STALE,note=done(99))
    r.bind(v,STALE);new=cp(epoch=v['epoch']+1,lease=v['lease']+1);r.bind(new)
    r.begin(v,STALE);r.stage(new,99,STALE,k=v);t=r.stage(new,99);r.event('Expose',t)
    r.event('Completed',old,STALE,note=done(99));r.event('Discard',private,STALE);r.begin(new)
    r.finish(v,3,STALE);r.finish(new,want=BUSY);r.event('Completed',t,note=done(99));r.finish(new)
    r.fresh('withdraw_unpublished_during_close');r.bind(v);t=r.stage(v,0);r.begin(v);r.event('Discard',t);r.finish(v)

    r.fresh('same_numeric_identity_different_owners');r.bind(v);r.bind(v,b=B)
    t=r.stage(v,77);u=r.stage(v,77,b=B,buf=SHADOW+80);r.event('Expose',t);r.event('Expose',u,b=B)
    r.event('Completed',t,STALE,b=B,note=done(77));r.event('Completed',u,STALE,note=done(77))
    r.begin(v,STALE,b=B,keybook=A);r.begin(v,b=B);r.finish(v,3,STALE,b=B,keybook=A)
    r.finish(v,want=BUSY,b=B);r.event('Completed',u,b=B,note=done(77));r.finish(v,b=B)
    r.begin(v);r.finish(v,want=BUSY);r.event('Completed',t,note=done(77));r.finish(v)

    r.fresh('same_fence_reused_same_open_backing');r.bind(v);t=r.stage(v,7);r.event('Expose',t);r.event('Completed',t,note=done(7))
    u=r.stage(v,7);r.event('Expose',u);r.event('Completed',t,STALE,note=done(7));r.begin(v);r.finish(v,want=BUSY)
    r.event('Completed',u,note=done(7));r.finish(v)
    r.fresh('nonwrapping_generations',last=MASK-1);r.bind(v);t=r.stage(v,13);r.event('Discard',t);r.stage(v,14,LIMIT)
    r.begin(v);r.finish(v);r.bind(cp(lease=v['lease']+1),LIMIT)
    r.fresh('maximum_lease');last=cp(lease=MASK,va=(1<<34)-4096,physical=(1<<63)-4096)
    r.bind(last);t=r.stage(last,1,start=4092,end=4096);r.event('Discard',t);r.begin(last);r.finish(last)
    r.bind(last,STALE);r.bind(cp(epoch=v['epoch']+1),STALE)


def measure():
    with tempfile.TemporaryDirectory(prefix='mocha-submit-hold-') as d:
        w=Path(d); products,kit=build(w/'a');need((products,kit)==build(w/'b'),'independent builds differ')
        r=Run(w/'a/replay.dll');cases(r)
    files=[HERE/'lifetime.c',HERE/'lifetime.h',HERE/'abi.c',HERE/'check.py',SPAN/'span.c',SPAN/'span.h',GP/'gpfifo.c',GP/'gpfifo.h',SPAN/'check.py',GP/'check.py',HERE.parent/'gpu-start-resources/check.py']
    return {'schema':'mocha-private-submit-lifetime/1','wdk':src.kit.VER,'header_interface':hex(LAYOUT[0]),
            'scope':'Private bookkeeping on synthetic buffers/events only; no Windows, DMA, register, IRQ or board operation.',
            'source_sha256':{str(p.relative_to(HERE.parent)):src.sha(p.read_bytes()) for p in files},
            'kit_input_count':len(kit),'kit_input_digest':src.sha(json.dumps(kit,sort_keys=True).encode()),
            'two_clean_builds':products,'wdk_notification_bytes':LAYOUT[8],
            'arm_calls':sum(r.count.values()),'expected_rejections':r.rejections,'calls_by_api':dict(r.count),
            'calls_by_group':dict(r.groups),'four_hold_completion_orders':24,'full_writable_page_bytes_compared_per_call':4096,
            'ordered_status_and_page_digest':r.hash.hexdigest(),'physical_completion_provider':False,'wddm_driver_loaded':False}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--verify',action='store_true');a=p.parse_args()
    report=measure()
    if a.verify:
        need(report==json.loads((HERE/'receipt.json').read_bytes()),'receipt mismatch')
        print('PASS:',report['arm_calls'],'ARM calls,',report['expected_rejections'],'expected refusals; two clean builds match')
    else: print(json.dumps(report,indent=2,sort_keys=True))
