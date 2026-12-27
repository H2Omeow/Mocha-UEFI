#!/usr/bin/python3
"""Dispatch the table slot in the compiled ARMNT PE; compare complete ordinary RAM planes."""
import argparse
import hashlib
import json
from pathlib import Path
import random
import struct
import tempfile

import pefile
import unicorn as uc
from unicorn import arm_const as reg

from build import HERE, COMMIT, board_inputs, build, need, sha

W, H = 1536, 2048
OK, INVALID, UNSUP = 0, 0xc000000d, 0xc00000bb
CTX, ARG, MOV, DIRTY = 0x22000000, 0x22000100, 0x23000000, 0x24000000
SRC, DST, STACK, STOP = 0x40000000, 0x50000000, 0x30000000, 0x31000000
TAG = 0x4d435031
R, RW, RX = uc.UC_PROT_READ, uc.UC_PROT_READ | uc.UC_PROT_WRITE, uc.UC_PROT_READ | uc.UC_PROT_EXEC


def words(*vals):
    return struct.pack('<'+'I'*len(vals), *(v & 0xffffffff for v in vals))


def oracle(old, src, dp, sp, moves, dirty):
    shadow = bytearray(old)
    for x,y,l,t,r,b in moves:
        width = 4*(r-l)
        # Take a full snapshot of this move's source, but NOT of the entire
        # batch's initial state: a later move can use an earlier result.
        temp = [shadow[(y+i)*dp+4*x:(y+i)*dp+4*x+width] for i in range(b-t)]
        for i,row in enumerate(temp):
            start = (t+i)*dp+4*l; shadow[start:start+width] = row
    for l,t,r,b in dirty:
        for y in range(t,b): shadow[y*dp+4*l:y*dp+4*r] = src[y*sp+4*l:y*sp+4*r]
    return bytes(shadow)


def image_facts(binary):
    p = pefile.PE(data=binary); h = p.OPTIONAL_HEADER
    need(p.FILE_HEADER.Machine == 0x1c4 and h.Magic == 0x10b and h.Subsystem == 1 and h.AddressOfEntryPoint == 0, 'not a no-entry ARMNT native PE')
    need(not any(h.DATA_DIRECTORY[i].Size for i in (1,4,9,13)), 'unexpected imports, signature or TLS')
    syms = p.DIRECTORY_ENTRY_EXPORT.symbols
    need(len(syms)==1 and syms[0].name == b'MochaPresentTable' and not syms[0].forwarder, 'unexpected exports')
    rva = syms[0].address; table = p.get_data(rva,164); fields = struct.unpack('<41I',table)
    need(fields[0] == 0x300e and [i for i in range(1,41) if fields[i]] == [32], 'unexpected DOD table')
    callback = fields[32]; code = p.get_section_by_rva((callback & ~1)-h.ImageBase)
    data = p.get_section_by_rva(rva)
    need(callback & 1 and code and code.Characteristics & 0x20000000 and not code.Characteristics & 0x80000000, 'callback not RX Thumb code')
    need(data and not data.Characteristics & 0xa0000000,'table must be non-executable and read-only')
    return p,rva,callback


class Machine:
    def __init__(self,binary,sp,dp):
        p,table,_ = image_facts(binary); h = p.OPTIONAL_HEADER; self.sp,self.dp=sp,dp
        self.src = hashlib.shake_256(b'Mocha portrait source v1').digest(H*sp)
        self.old = hashlib.shake_256(b'Mocha prior shadow v1').digest(H*dp)
        u = self.u = uc.Uc(uc.UC_ARCH_ARM,uc.UC_MODE_THUMB | uc.UC_MODE_LITTLE_ENDIAN)
        u.mem_map(h.ImageBase,h.SizeOfImage,R); u.mem_write(h.ImageBase,p.get_memory_mapped_image())
        for s in p.sections:
            if s.Characteristics & 0x20000000:
                need(not s.Characteristics & 0x80000000,'unexpected writable code')
                n=(max(s.Misc_VirtualSize,s.SizeOfRawData)+4095)&~4095
                u.mem_protect(h.ImageBase+s.VirtualAddress,n,RX)
        self.entry = int.from_bytes(u.mem_read(h.ImageBase+table+128,4),'little')
        for addr,n,access in ((CTX,4096,R),(MOV,8192,R),(DIRTY,4096,R),(SRC,len(self.src),R),
                              (DST,len(self.old),RW),(STACK,0x8000,RW),(STOP,4096,RX)):
            need(n%4096==0,'not page aligned'); u.mem_map(addr,n,access)
        u.mem_write(SRC,self.src)

    def run(self,label,moves=(),dirty=(),status=OK,ctx=None,args=None,handle=CTX,request=ARG):
        sp,dp = self.sp,self.dp; c = dict(tag=TAG,width=W,height=H,shadow=DST,dp=dp,dsize=(H-1)*dp+4*W,
                                          captured=SRC,ssize=(H-1)*sp+4*W)
        a = dict(source_id=0,source=SRC,bpp=4,pitch=sp,flags=0,nmoves=len(moves),moves=MOV if moves else 0,
                 ndirty=len(dirty),dirty=DIRTY if dirty else 0,progress=0)
        def override(struct,fields):
            for k,v in (fields or {}).items():
                need(k in struct,'unknown override '+k); struct[k]=v
        override(c,ctx); override(a,args)
        u=self.u; u.mem_write(CTX,words(*c.values())); u.mem_write(ARG,words(*a.values()))
        for loc,seq in ((MOV,moves),(DIRTY,dirty)):
            if seq: u.mem_write(loc,b''.join(words(*op) for op in seq))
        u.mem_write(DST,self.old)
        # Failed operations have no writable destination at all (even a same-value store faults).
        u.mem_protect(DST,len(self.old),RW if status==OK else R)
        saved = {getattr(reg,'UC_ARM_REG_R'+str(i)):0x12120000+i for i in range(4,12)}
        for k,v in saved.items(): u.reg_write(k,v)
        u.reg_write(reg.UC_ARM_REG_R0,handle); u.reg_write(reg.UC_ARM_REG_R1,request)
        u.reg_write(reg.UC_ARM_REG_SP,STACK+0x7ff8); u.reg_write(reg.UC_ARM_REG_LR,STOP|1)
        try: u.emu_start(self.entry,STOP,count=80000000)
        except uc.UcError as exc: raise RuntimeError('ARM callback failed in '+label) from exc
        need(u.reg_read(reg.UC_ARM_REG_PC)==STOP and u.reg_read(reg.UC_ARM_REG_SP)==STACK+0x7ff8,'did not return normally: '+label)
        need(all(u.reg_read(k)==v for k,v in saved.items()),'nonvolatile register changed: '+label)
        actual=u.reg_read(reg.UC_ARM_REG_R0); need(actual==status, f'{label}: actual {actual:#x}, wanted {status:#x}')
        ref=oracle(self.old,self.src,dp,sp,moves,dirty) if status==OK else self.old
        got=bytes(u.mem_read(DST,len(self.old))); need(got==ref,'full-plane comparison failed: '+label)
        return dict(case=label,ntstatus=f'0x{actual:08x}',moves=len(moves),dirty_rects=len(dirty),shadow_sha256=sha(got))


def exercise(m,extended):
    rows=[]
    def check(*args,**kw): rows.append(m.run(*args,**kw))
    p=(17,23,27,30); full=(0,0,W,H)
    check('whole portrait dirty',dirty=[full]); check('all four corners',dirty=[(x,y,x+1,y+1) for x,y in ((0,0),(W-1,H-1),(W-1,0),(0,H-1))]);
    if not extended: return rows
    check('empty present',args={'source':0,'pitch':0},ctx={'captured':0,'ssize':0})
    for name,s,t in [('left',(2,4),(0,4)),('right',(0,4),(2,4)),('up',(2,5),(2,3)),('down',(2,3),(2,5)),
                     ('diagonal',(2,3),(4,5)),('diagonal reversed',(4,5),(2,3)),('identity',(2,4),(2,4))]:
        x,y=t; check('overlapping move '+name,[(s[0],s[1],x,y,x+13,y+9)],args={'source':0},ctx={'captured':0,'ssize':0})
    check('large downward scroll',[(0,0,0,1,W,H)])
    moves=[(0,0,10,8,19,12),(10,8,21,8,30,12)]; dirty=[(10,8,13,10),(24,9,26,12)]
    ordered=oracle(m.old,m.src,m.dp,m.sp,moves,dirty)
    need(ordered != oracle(m.old,m.src,m.dp,m.sp,list(reversed(moves)),dirty),'not sensitive to move order')
    need(ordered != oracle(oracle(m.old,m.src,m.dp,m.sp,[],dirty),m.src,m.dp,m.sp,moves,[]),'not sensitive to moves vs dirty')
    check('ordered dependent moves then dirty',moves,dirty)
    check('256 dirty rectangles',dirty=[(6*i,H-1,6*i+1,H) for i in range(256)])
    rng=random.Random(124); generated=[]; dirt=[]
    for i in range(48):
        w,h=rng.randint(1,14),rng.randint(1,12); x,y=rng.randrange(W-w),rng.randrange(H-h)
        sx,sy=max(0,min(W-w,x+rng.randint(-3,3))),max(0,min(H-h,y+rng.randint(-3,3)))
        generated.append((sx,sy,x,y,x+w,y+h)); dirt.append((x+1,y,x+w+1,y+h))
    check('seeded overlapping rectangles',generated,dirt)
    ns=(H-1)*m.sp+W*4; nd=(H-1)*m.dp+W*4
    for name,opts in {
        'bad tag':dict(ctx={'tag':0}),'wrong width':dict(ctx={'width':H}),'wrong height':dict(ctx={'height':W}),
        'other source id':dict(args={'source_id':1}),'24-bit pixels':dict(args={'bpp':3}),
        'rotation':dict(args={'flags':1}),'reserved flags':dict(args={'flags':2}),
        'progress reserved':dict(args={'progress':STOP|1})}.items(): check(name,dirty=[p],status=UNSUP,**opts)
    for name,opts in {
        'no adapter':dict(handle=0),'no request':dict(request=0),'request unaligned':dict(request=ARG+1),
        'bad destination span':dict(ctx={'dsize':nd-1}), 'short destination pitch':dict(ctx={'dp':W*4-4}),
        'unaligned destination pitch':dict(ctx={'dp':W*4+1}),'null destination':dict(ctx={'shadow':0}),
        'destination arithmetic overflow':dict(ctx={'shadow':0xfffffffc}),'uncaptured source':dict(args={'source':SRC+4}),
        'source span one short':dict(ctx={'ssize':ns-1}), 'negative pitch':dict(args={'pitch':-4}),
        'excess source pitch':dict(args={'pitch':65540}),'too small source pitch':dict(args={'pitch':W*4-4}),
        'unaligned source':dict(ctx={'captured':SRC+1},args={'source':SRC+1}),
        'same source and shadow':dict(ctx={'captured':DST},args={'source':DST}),
        'metadata aliases shadow':dict(ctx={'shadow':CTX}), 'request aliases shadow':dict(ctx={'shadow':ARG}),
        'dirty list aliases shadow':dict(args={'dirty':DST}), 'move list aliases shadow':dict(args={'nmoves':1,'moves':DST+8}),
        'null dirty list':dict(args={'dirty':0}), 'null move list':dict(args={'nmoves':1,'moves':0}),
        'dirty list span wraps':dict(args={'dirty':0xfffffffc}), 'too many moves':dict(args={'nmoves':0xffffffff}),
        'combined count above 256':dict(args={'nmoves':256,'moves':MOV}),
    }.items(): check(name,dirty=[p],status=INVALID,**opts)
    for name,bad in [('left',(-1,0,3,4)),('top',(0,-1,2,2)),('right',(0,0,W+1,1)),('bottom',(0,0,1,H+1)),
                     ('empty',(2,0,2,3)),('inverted',(5,2,1,4)),('signed extreme',(-0x80000000,0,0x7fffffff,1))]:
        check('invalid late dirty '+name,moves=[(0,0,2,1,4,2)],dirty=[p,bad],status=INVALID)
    for name,x,y in [('left',-1,0),('top',0,-1),('right',W-1,0),('bottom',0,H-1),('max',0x7fffffff,0)]:
        check('invalid late move '+name,[(0,0,7,8,10,11),(x,y,0,0,2,2)],[p],status=INVALID)
    check('move destination invalid',[(0,0,0,0,W+1,1)],status=INVALID)
    check('late pixel budget exceeded',dirty=[full]*4+[(0,0,1,1)],status=UNSUP)
    check('shared move and dirty budget',moves=[(0,0,*full)]*3,dirty=[full,(0,0,1,1)],status=UNSUP)
    return rows


def run():
    panel=board_inputs()
    with tempfile.TemporaryDirectory(prefix='mocha-present-') as temp:
        tmp=Path(temp); one=tmp/'one'; two=tmp/'two'; one.mkdir(); two.mkdir()
        binary,headers=build(one); repeat,others=build(two)
        need(binary==repeat and headers==others,'different clean builds')
        pe,table,callback=image_facts(binary); runs=[]
        for sp,dp,ext in [(6144,6144,False),(6160,6176,True)]:
            machine=Machine(binary,sp,dp); rows=exercise(machine,ext)
            need(len(rows)==len({r['case'] for r in rows}),'duplicate case')
            need(bytes(machine.u.mem_read(SRC,len(machine.src)))==machine.src,'source changed')
            runs.append(dict(source_pitch=sp,shadow_pitch=dp,shadow_bytes_checked_each=H*dp,results=rows))
    total=sum(len(x['results']) for x in runs); passed=sum(row['ntstatus']=='0x00000000' for x in runs for row in x['results'])
    return dict(scope='Actual Thumb present callback through WDK table slot in Unicorn; captured ordinary RAM. No Windows, GPU, scanout, installable driver or board.',
                board_commit=COMMIT,board_sha256=panel,mode=[W,H,32],source_sha256=sha((HERE/'present.c').read_bytes()),
                kit_version='10.0.17763.0',headers_verified_sha256=headers,ddi_version='0x300e',
                pe=dict(sha256=sha(binary),bytes=len(binary),machine='ARMNT',entry=0,ordinary_and_delay_imports=0,
                        identical_rebuild=True,table_rva=hex(table),table_bytes=164,slot_byte_offset=128,
                        thumb_callback_rva=hex(callback-pe.OPTIONAL_HEADER.ImageBase)),
                total=total,accepted=passed,rejected=total-passed,scenarios=runs)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('--record',help='create a new JSON; default checks report.json',type=Path)
    args=ap.parse_args(); result=run(); text=json.dumps(result,indent=2)+'\n'
    if args.record:
        with args.record.open('x') as f: f.write(text)
    else: need((HERE/'report.json').read_text()==text,'report mismatch')
    print(result['total'],'cases;',result['accepted'],'accepted,',result['rejected'],'rejected;',result['pe']['sha256'])
