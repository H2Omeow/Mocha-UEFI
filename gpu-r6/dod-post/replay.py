#!/usr/bin/python3
"""Execute no-entry ARMNT WDDM callbacks. The only OS routine is a stub."""
import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import sys
import tempfile

import pefile
import unicorn as uc
from unicorn import arm_const as reg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'dod-present'))
from build import COMMIT, board_inputs, build, need, sha

R = uc.UC_PROT_READ
RW, RX = R | uc.UC_PROT_WRITE, R | uc.UC_PROT_EXEC
C, O, I, N, STACK, API, STOP = [n << 24 for n in (0x21, 0x22, 0x23, 0x24, 0x30, 0x31, 0x32)]
CTX, OS, INFO, SRC, CHILD = C+64, O+64, I+64, N+64, N+128
TAG, DEVICE, VER = 0x31545350, 0xe00321, 0x300e
UNSUP, INVALID, FAILED = 0xc00000bb, 0xc000000d, 0xc0000001
BAD, NO_IF, API_ERR, EMPTY, LAYOUT, ADDRESS, DESC = range(1,8)
NAMES = ('unused','bad arguments','no interface','API status','no display','layout rejected','address rejected','descriptor only')
W, H, P = 1536, 2048, 6144
BASE = dict(width=W,height=H,pitch=P,fmt=22,base=0xa1000000,target=0xffffffff,acpi=0)

def words(*a): return struct.pack('<'+'I'*len(a),*a)
def encode(f): return struct.pack('<IIIIQII',*(f[k] for k in BASE))

def image(data):
    p=pefile.PE(data=data); h=p.OPTIONAL_HEADER
    need((p.FILE_HEADER.Machine,h.Magic,h.Subsystem,h.AddressOfEntryPoint)==(0x1c4,0x10b,1,0),'not a no-entry ARMNT native PE')
    need(not any(h.DATA_DIRECTORY[i].Size for i in (1,4,9,13)),'unexpected imports, signature or TLS')
    syms=p.DIRECTORY_ENTRY_EXPORT.symbols
    need(len(syms)==1 and syms[0].name==b'MochaPostTable' and not syms[0].forwarder,'unexpected exports')
    rva=syms[0].address; table=struct.unpack('<41I',p.get_data(rva,164))
    need(table[0]==VER and [i for i in range(1,41) if table[i]]==[2,33],'start/release slots not as expected')
    need(not p.get_section_by_rva(rva).Characteristics & 0xa0000000,'writable or executable table')
    for a in (table[2],table[33]):
        sec=p.get_section_by_rva((a&~1)-h.ImageBase)
        need(a&1 and sec and sec.Characteristics & 0xa0000000 == 0x20000000,'callback not RX Thumb')
    return p,rva

class Machine:
    def __init__(self,data):
        p,rva=image(data); h=p.OPTIONAL_HEADER
        u=self.u=uc.Uc(uc.UC_ARCH_ARM,uc.UC_MODE_THUMB | uc.UC_MODE_LITTLE_ENDIAN)
        u.mem_map(h.ImageBase,h.SizeOfImage,R); u.mem_write(h.ImageBase,p.get_memory_mapped_image())
        for s in p.sections:
            if s.Characteristics & 0x20000000:
                need(not s.Characteristics & 0x80000000,'writable code')
                u.mem_protect(h.ImageBase+s.VirtualAddress,(max(s.Misc_VirtualSize,s.SizeOfRawData)+4095)&~4095,RX)
        raw=u.mem_read(h.ImageBase+rva,164)
        self.start_pc,=struct.unpack_from('<I',raw,8); self.release_pc,=struct.unpack_from('<I',raw,132)
        for a,n,prot in [(C,4096,RW),(O,4096,R),(I,4096,R),(N,4096,RW),(STACK,0x4000,RW),(API,4096,RX),(STOP,4096,RX)]:
            u.mem_map(a,n,prot)
        u.mem_write(API,bytes.fromhex('7047'))  # bx lr
        self.calls=self.steps=0; self.rows=[]
        def hook(emu,addr,size,unused):
            self.steps+=1
            if addr!=API: return
            self.calls+=1; arg=emu.reg_read(reg.UC_ARM_REG_R1)
            need(emu.reg_read(reg.UC_ARM_REG_R0)==self.handle and self.handle,'wrong OS DeviceHandle')
            need(STACK<=arg<=STACK+0x4000-32 and not arg%8 and bytes(emu.mem_read(arg,32))==bytes(32),'expected zeroed stack descriptor')
            if self.reply is not None: emu.mem_write(arg,self.reply)
            for r in (reg.UC_ARM_REG_R1,reg.UC_ARM_REG_R2,reg.UC_ARM_REG_R3,reg.UC_ARM_REG_R12): emu.reg_write(r,0xcdcdcdcd)
            emu.reg_write(reg.UC_ARM_REG_R0,self.status)
        u.hook_add(uc.UC_HOOK_CODE,hook)

    def invoke(self,pc,args):
        u=self.u; sp=STACK+0x3e00; u.mem_write(STACK,bytes([0xb7])*0x4000)
        saved={getattr(reg,'UC_ARM_REG_R'+str(i)):0xd7010000+i for i in range(4,12)}
        for r,v in saved.items(): u.reg_write(r,v)
        for i,v in enumerate(args[:4]): u.reg_write(getattr(reg,'UC_ARM_REG_R'+str(i)),v)
        if len(args)==5: u.mem_write(sp,words(args[4]))
        u.reg_write(reg.UC_ARM_REG_SP,sp); u.reg_write(reg.UC_ARM_REG_LR,STOP|1)
        u.emu_start(pc,STOP,count=4096)
        need(u.reg_read(reg.UC_ARM_REG_PC)==STOP and u.reg_read(reg.UC_ARM_REG_SP)==sp,'callback did not return')
        need(all(u.reg_read(r)==v for r,v in saved.items()),'nonvolatile register changed')
        return u.reg_read(reg.UC_ARM_REG_R0)

    def start(self,label,out=DESC,ret=UNSUP,*,fields=None,size=132,ver=VER,handle=DEVICE,cb=API|1,status=0,
              no_reply=False,ctx=CTX,tag=TAG,start=INFO,os=OS,src=SRC,child=CHILD,keep=False,tiny=False):
        u=self.u; pre=self.calls; f={**BASE,**(fields or {})}; self.reply=None if no_reply else encode(f)
        self.handle,self.status=handle,status; u.mem_write(O,bytes([0xf3])*4096)
        if tiny: os=O+4092; u.mem_write(os,words(size))  # reading anything past Size would fault
        else: u.mem_write(OS,words(size,ver,handle)); u.mem_write(OS+112,words(cb))
        if not keep: u.mem_write(C,bytes([0xa7])*4096); u.mem_write(CTX,words(tag))
        else: need(bytes(u.mem_read(CTX+4,4))==words(DESC),'test requires a prior captured descriptor')
        u.mem_write(N,bytes([0xce])*4096)
        before=bytearray(u.mem_read(C,4096)); counts=bytearray(u.mem_read(N,4096))
        result=self.invoke(self.start_pc,[ctx,start,os,src,child]); called=out in (API_ERR,EMPTY,LAYOUT,ADDRESS,DESC)
        need(result==ret and self.calls-pre==int(called),f'{label}: got {result:#x}, {self.calls-pre} OS calls')
        valid=ctx==CTX and tag==TAG
        if valid:
            cap=out==DESC; span=(H-1)*f['pitch']+P if cap else 0
            before[64:112]=words(TAG,out,status if called else UNSUP,span)+(encode(f) if cap else bytes(32))
            if src==SRC and child==CHILD: counts[64:68]=counts[128:132]=bytes(4)
        need(bytes(u.mem_read(C,4096))==before,label+': stale data or changed context guard')
        need(bytes(u.mem_read(N,4096))==counts,label+': output count or guard mismatch')
        self.rows.append(dict(case=label,slot='Start',outcome=NAMES[out] if valid else 'no context change',os_calls=self.calls-pre,ntstatus=f'0x{result:08x}'))

    def release(self,label,ctx=CTX,target=0xffffffff):
        u=self.u; pre=self.calls; u.mem_protect(C,4096,R)
        try: result=self.invoke(self.release_pc,[ctx,target,INFO])  # output is read-only too
        finally: u.mem_protect(C,4096,RW)
        need(result==UNSUP and self.calls==pre,label+': false release')
        self.rows.append(dict(case=label,slot='StopRelease',outcome='no release claimed',os_calls=0,ntstatus=f'0x{result:08x}'))

def exercise(m):
    m.release('release before acquisition',0)
    m.start('packed XRGB with unknown boot IDs')
    m.release('release after descriptor only',target=4)
    m.start('old descriptor cleared on zero width',EMPTY,fields={'width':0},keep=True)
    m.release('release after no usable mode')
    m.start('padded ARGB with known IDs',fields={'fmt':21,'pitch':6176,'target':3,'acpi':0x11})
    m.start('old descriptor cleared on OS error',API_ERR,FAILED,keep=True,status=FAILED)
    for label,kw in [('minimum prefix',dict(size=116)),('newer table prefix',dict(size=260,ver=0x5023)),
                     ('maximum pitch',dict(fields={'pitch':65536})),('64-bit physical value',dict(fields={'base':0x132000000})),
                     ('last signed span',dict(fields={'base':(1<<63)-H*P})),('target zero',dict(fields={'target':0}))]: m.start(label,**kw)
    for label,kw in [('null context',dict(ctx=0)),('unaligned context',dict(ctx=CTX+4)),('bad tag',dict(tag=0)),
                     ('null start info',dict(start=0)),('unaligned start info',dict(start=INFO+1)),('null interface',dict(os=0)),
                     ('unaligned interface',dict(os=OS+2)),('null source count',dict(src=0)),('null child count',dict(child=0)),
                     ('unaligned source count',dict(src=SRC+1)),('unaligned child count',dict(child=CHILD+1)),('counts alias',dict(child=SRC))]:
        m.start(label,BAD,INVALID,**kw)
    for label,kw in [('size field alone',dict(size=4,tiny=True)),('prefix one byte short',dict(size=115)),
                     ('old table version',dict(ver=VER-1)),('no handle',dict(handle=0)),('no function',dict(cb=0))]: m.start(label,NO_IF,**kw)
    m.start('OS denied but populated descriptor',API_ERR,0xc0000022,status=0xc0000022)
    m.start('pending is not STATUS_SUCCESS',API_ERR,FAILED,status=0x103)
    m.start('success without descriptor',EMPTY,no_reply=True)
    m.start('zero width with garbage trailing fields',EMPTY,fields={'width':0,'pitch':0xffffffff,'base':0xffffffffffffffff})
    for label,fields in [('landscape',dict(width=H,height=W)),('zero height',dict(height=0)),('width mismatch',dict(width=W-1)),
                         ('short pitch',dict(pitch=P-4)),('pixel count as pitch',dict(pitch=W)),('unaligned pitch',dict(pitch=P+2)),
                         ('excess pitch',dict(pitch=65540)),('max uint pitch',dict(pitch=0xffffffff)),('24-bit RGB',dict(fmt=20)),
                         ('RGB565 is not an accepted format',dict(fmt=23)),('unknown format',dict(fmt=0))]: m.start(label,LAYOUT,fields=fields)
    for label,base in [('no base',0),('unaligned base',0x90000001),('negative base',1<<63),('span crosses signed limit',(1<<63)-H*P+4)]:
        m.start(label,ADDRESS,INVALID,fields={'base':base})
    m.release('release after rejected address',target=0)

def run():
    board=board_inputs()
    with tempfile.TemporaryDirectory(prefix='mocha-post-') as tmp:
        a=Path(tmp)/'a'; b=Path(tmp)/'b'; a.mkdir(); b.mkdir()
        data,headers=build(a,HERE/'post.c'); repeat,others=build(b,HERE/'post.c')
        need(data==repeat and headers==others,'different clean builds')
    m=Machine(data); exercise(m); rows=m.rows
    need(len(rows)==len({r['case'] for r in rows}) and all(r['ntstatus'].startswith('0xc') for r in rows),'duplicate case or successful DDI')
    return dict(scope='No-entry ARMNT table slots; simulated OS; no framebuffer mapped, real device started or released, hardware or Windows execution.',
                board_commit=COMMIT,board_sha256=board,kit_version='10.0.17763.0',ddi_version=hex(VER),headers_verified=len(headers),
                source_sha256=sha((HERE/'post.c').read_bytes()),pe_sha256=sha(data),pe_bytes=len(data),identical_rebuild=True,
                slot_offsets={'Start':8,'StopRelease':132,'Acquire':112},cases=len(rows),by_slot=dict(Counter(r['slot'] for r in rows)),
                by_outcome=dict(Counter(r['outcome'] for r in rows)),simulated_acquire_calls=m.calls,thumb_steps_including_stub=m.steps,
                device_starts=0,device_releases=0,results=rows)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('--record',type=Path,help='create a new report, never overwrite')
    args=ap.parse_args(); result=run(); text=json.dumps(result,indent=2)+'\n'
    if args.record:
        with args.record.open('x') as f: f.write(text)
    else: need((HERE/'report.json').read_text()==text,'report mismatch')
    print(result['cases'],'cases;',result['by_slot'],result['by_outcome']['descriptor only'],'descriptions; zero devices started;',result['pe_sha256'])
