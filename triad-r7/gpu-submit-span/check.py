#!/usr/bin/python3
"""Exercise the WDK-typed physical submit slice, never a device or OS."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
GP = HERE.parent / 'gpu-gpfifo'
sys.path.insert(0, str(GP))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


kit = load('span_wdk_build', HERE.parent / 'gpu-start-resources/check.py')
gp = load('span_queue_build', GP / 'check.py')
from verify import ARGS, DATA, END, OUT, STACK, STOP, Thumb, rg
from pefile import PE

DESC, STAGE, ABI = 'MochaGpuDescribeSubmitSpan', 'MochaTestStage', 'MochaSpanAbi'
API = (DESC, STAGE, ABI)
KEYS = ('ddi pointer packet context segment physical size start end private fence flags virtual node '
        'scope adapter scope_ctx lease mapping owner mapseg mapsize mapphys va staged shadow plan').split()
LAYOUT = (0x300e,4,80,0,4,8,16,20,24,28,44,56,64,72,16,0,4,8,40,0,16,20,24,32,84,12,76)
OK, ARG, PACKET, OWNER, BACKING, RANGE = range(6)
LIMIT = 1 << 34
BASE = dict(adapter=0x1110, ctx=0x2220, lease=0x300000007, segment=2, physical=0x18001000,
            size=4096, start=64, end=96, flags=0, virtual=0, private=0, fence=17, node=0,
            va=0x109000000, ring=(8,3,7))
PAGE = bytes((i*23+65) & 255 for i in range(4096))
AT = 96
SAVED = [getattr(rg, 'UC_ARM_REG_R'+str(i)) for i in range(4,12)]
SEEDS = [0x51000000+i*0x101 for i in range(len(SAVED))]


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def build(w):
    w.mkdir()
    gp.build(w / 'queue')
    used = {}
    for name in ('span','fixture'):
        src = HERE / (name+'.c')
        used.update(kit.compile_unit(w, src, name+'.obj', [src, HERE/'span.h', GP/'gpfifo.h']))
    kit.link_replay(w, ['span.obj','fixture.obj','queue/gpfifo.obj'], (DESC,STAGE,ABI+',DATA'))
    dll = w/'replay.dll'
    p = PE(str(dll)); o = p.OPTIONAL_HEADER
    need(p.FILE_HEADER.Machine == 0x1c4 and o.Magic == 0x10b and not o.AddressOfEntryPoint and
         not any(o.DATA_DIRECTORY[i].Size for i in (1,4,9,13)), 'expected no-entry, no-import ARMNT replay')
    addr = {e.name.decode(): e.address for e in p.DIRECTORY_ENTRY_EXPORT.symbols}
    need(set(addr) == set(API) and not (addr[ABI] & 3), 'exports')
    actual = struct.unpack('<'+'I'*len(KEYS), p.get_data(addr[ABI], 4*len(KEYS)))
    need(actual == LAYOUT, 'unexpected target WDK ABI: '+repr(actual))
    p.close()
    return {k:sha((w/k).read_bytes()) for k in ('span.obj','fixture.obj','queue/gpfifo.obj','replay.dll')}, used, dict(zip(KEYS,actual))


def wr(buf, off, val, wide=False):
    struct.pack_into('<Q' if wide else '<I', buf, off, val)


def records(l, v):
    scope = bytearray(l['scope']); m = bytearray(l['mapping']); p = bytearray(l['packet'])
    for buf, pairs in [(scope, [('adapter',v['adapter']),('scope_ctx',v['ctx']),('lease',v['lease'])]),
                        (m, [('adapter',v.get('owner_adapter',v['adapter'])),('scope_ctx',v.get('owner_ctx',v['ctx'])),
                             ('lease',v.get('owner_lease',v['lease'])),('mapseg',v.get('mapseg',v['segment'])),
                             ('mapsize',v.get('mapsize',v['size'])),('mapphys',v.get('mapphys',v['physical'])),('va',v['va'])]),
                        (p, [('context',v.get('packet_ctx',v['ctx']))]+[(k,v[k]) for k in
                             ('segment','physical','size','start','end','flags','virtual','private','fence','node')])]:
        for key,value in pairs:
            wr(buf,l[key],value,key in ('lease','mapphys','physical','virtual','va'))
    return bytes(scope),bytes(p),bytes(m)


class Replay:
    def __init__(self, dll, layout):
        self.arm = Thumb(dll, API); self.l = layout

    def call(self, name, recs, null, initial):
        a = self.arm; u = a.u
        ptr = [DATA, END-len(recs[1]), DATA+0x200, OUT+AT]
        for addr,raw in zip(ptr,recs):
            u.mem_write(addr,raw)
        if null is not None:
            ptr[null] = 0
        u.mem_write(OUT,bytes(initial))
        for reg,value in zip(ARGS,ptr):
            u.reg_write(reg,value)
        for reg,value in zip(SAVED,SEEDS):
            u.reg_write(reg,value)
        sp = STACK+0x7fe0
        u.reg_write(rg.UC_ARM_REG_SP,sp); u.reg_write(rg.UC_ARM_REG_LR,STOP|1)
        u.emu_start(a.sym[name]|1, STOP, count=8000)
        need(u.reg_read(rg.UC_ARM_REG_PC)==STOP and u.reg_read(rg.UC_ARM_REG_SP)==sp and
             [u.reg_read(r) for r in SAVED]==SEEDS, 'ARM call did not return cleanly: '+name)
        return u.reg_read(ARGS[0]), bytes(u.mem_read(OUT,len(initial)))

    def case(self, label, changes, desc_status, expected=None, null=None, stage_status=None):
        v=dict(BASE, **changes); l=self.l; recs=records(l,v)
        need((expected is None)==(desc_status!=OK),'expected result missing for '+label)
        exp=bytearray(PAGE)
        if expected is not None:
            va,n=expected; struct.pack_into('<III',exp,AT,va&0xffffffff,va>>32,n)
        rc,data=self.call(DESC,recs,null,PAGE)
        need((rc,data)==(desc_status,bytes(exp)),label+' descriptor; rc='+str(rc))
        nslots,get,put=v['ring']; page=bytearray(PAGE); struct.pack_into('<III',page,AT,nslots,get,put)
        exp=page.copy(); required=desc_status if stage_status is None else stage_status
        if required==OK:
            va,n=expected
            struct.pack_into('<II',exp,AT+l['shadow']+8*put,va&0xffffffff,(va>>32)|(n<<10))
            struct.pack_into('<II',exp,AT+l['plan'],(put+1)%nslots,(get-put-2)%nslots)
        rc,data=self.call(STAGE,recs,null,page)
        need((rc,data)==(required,bytes(exp)),label+' staged shadow/plan; rc='+str(rc))


def matrix(r):
    done=[]
    def case(label,*a,**kw):
        r.case(label,*a,**kw); done.append(label)
    v=(0x109000040,8)
    case('subrange, not physical address',{},OK,v)
    case('contiguous system memory, segment zero',{'segment':0},OK,v)
    case('same backing, different live mapping',{'lease':0x400000007,'va':0x210000000},OK,(0x210000040,8))
    case('segment physical above 4 GiB',{'physical':0x218001000},OK,v)
    case('end is exclusive',{'start':0,'end':4,'size':4},OK,(0x109000000,1))
    case('channel address carry across 4 GiB',{'va':0xfffffffc,'start':4,'end':8},OK,(0x100000000,1))
    case('last mapped word',{'va':LIMIT-4096,'start':4092,'end':4096},OK,(LIMIT-4,1))
    case('first permitted channel address',{'va':0x08000000,'start':0,'end':4},OK,(0x08000000,1))
    case('largest private span',{'size':0x40000,'start':4,'end':0x40000},OK,(0x109000004,65535))
    case('physical extent ends at signed max',{'physical':(1<<63)-4096},OK,v)
    case('ignored metadata is not an address',{'private':0xf00d1234,'fence':0xffffffff,'node':3},OK,v)
    case('normal final free slot',{'ring':(2,0,0)},OK,v)
    for i in range(4):
        case('null argument '+str(i),{},ARG,null=i)
    for flag in (1,2,4,8,16,32,64,0x80000000):
        case('not ordinary flags '+hex(flag),{'flags':flag},PACKET)
    case('reserved VA is not a substitute',{'virtual':0x109000000},PACKET)
    for n,x in [('adapter',0),('ctx',0),('lease',0),('packet_ctx',0x3330),('owner_ctx',0x3330),
                ('owner_adapter',0x4440),('owner_lease',0x200000007)]:
        case('scope '+n,{n:x},OWNER)
    for n,x in [('segment',0),('physical',0x18001004),('size',4092)]:
        other={'segment':'mapseg','physical':'mapphys','size':'mapsize'}[n]
        case('unmatched '+n,{other:x},BACKING)
    for label,change in [('empty backing',{'size':0}),('negative physical address',{'physical':1<<63}),
                         ('physical extent wraps signed domain',{'physical':(1<<63)-4095})]:
        case(label,change,BACKING)
    for label,change in [('below reserved floor',{'va':0x08000000-4}),('outside VA',{'va':LIMIT}),
                         ('unaligned mapped base',{'va':0x109000002}),('mapping ends too late',{'va':LIMIT-4092}),
                         ('empty slice',{'end':64}),('reversed slice',{'end':60}),('end out of bounds',{'end':4100}),
                         ('unaligned start',{'start':65}),('unaligned end',{'end':95}),
                         ('too many words',{'size':0x40000,'start':0,'end':0x40000})]:
        case(label,change,RANGE)
    case('full queue after valid slice',{'ring':(8,0,7)},OK,v,stage_status=0x103)
    case('ring exceeds private shadow',{'ring':(16,3,7)},OK,v,stage_status=0x102)
    for seg in (0,1,7):
        for start in (0,4,12,48):
            for end in range(start+4,65,4):
                case('range '+str((seg,start,end)),{'segment':seg,'size':64,'start':start,'end':end},
                     OK,(0x109000000+start,(end-start)//4))
    return done


def measure():
    with tempfile.TemporaryDirectory(prefix='mocha-submit-span-') as tmp:
        w=Path(tmp); a=w/'first'; b=w/'second'
        products,kitfiles,layout=build(a)
        need(build(b)==(products,kitfiles,layout),'independent builds differ')
        cases=matrix(Replay(a/'replay.dll',layout))
        return dict(schema='mocha-legacy-submit-slice-v1', kit=kit.VER, interface=hex(layout['ddi']),
                    source_sha256={s.name:sha(s.read_bytes()) for s in (HERE/'span.h',HERE/'span.c',
                        HERE/'fixture.c',GP/'gpfifo.c',GP/'gpfifo.h')}, kit_inputs=kitfiles,
                    two_builds_sha256=products, layout=layout, paired_cases=len(cases), arm_calls=2*len(cases),
                    case_labels=cases, board_or_windows_execution=False)


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--record-new',action='store_true')
    o=p.parse_args(); report=measure(); raw=(json.dumps(report,indent=2,sort_keys=True)+'\n').encode()
    name=HERE/'receipt.json'
    if o.record_new:
        with name.open('xb') as f:
            f.write(raw)
    else:
        need(name.read_bytes()==raw,'receipt changed')
    print('PASS:',report['paired_cases'],'paired cases /',report['arm_calls'],'ARM calls; receipt',sha(raw))


if __name__=='__main__':
    main()
