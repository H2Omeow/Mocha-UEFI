#!/usr/bin/env python3
"""Run the frozen ARMNT executable in a CPU emulator; mock only its five named Win32 imports."""
import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct
import zipfile

import pefile
import unicorn as uc
from unicorn import arm_const as reg

HERE = Path(__file__).resolve().parent
PIN = 'eb119c5b6806a3ff128aa2f0f3c641e374a27472670f71c8adc2459704370082'
BYTES = 5120
API = {'kernel32.dll': {'ExitProcess': 1, 'GetStdHandle': 1, 'WriteFile': 5},
       'user32.dll': {'GetDisplayConfigBufferSizes': 3, 'QueryDisplayConfig': 6}}
ARITY = {k:v for a in API.values() for k,v in a.items()}
STACK, STACK_END, STUB, STDOUT = 0x19000000, 0x19010000, 0x21000000, 0x324900aa
R = [reg.UC_ARM_REG_R0, reg.UC_ARM_REG_R1, reg.UC_ARM_REG_R2, reg.UC_ARM_REG_R3]
SID, TID, LUID = 0x4badabcd, 0x717abcde, 0x6731ca75aecd1234
INDEX = 0xffffffff


def need(ok, why):
    if not ok:
        raise ValueError(why)


def p32(n):
    return struct.pack('<I', n)


def source(w=1280,h=720,fmt=4,*,sid=SID,luid=LUID):
    return struct.pack('<IIQIIIii28x', 1,sid,luid,w,h,fmt,-120,8)


def target(w=1920,h=1080,vs=(60000,1001),scan=1,*,tid=TID,luid=LUID):
    return struct.pack('<IIQQ10I', 2,tid,luid,148500000, 67500,1,*vs,w,h,2200,1125,42,scan)


def path(si=0,ti=1,tech=5,rot=1,scan=1,hz=(60000,1001),flags=1,*,sid=SID,tid=TID):
    return struct.pack('<QIIIQ10II', LUID,sid,si,1, LUID,tid,ti,tech,rot,3,*hz,scan,1,1,flags)


@dataclass(frozen=True)
class Step:
    size: tuple
    paths: tuple=()
    modes: tuple=()
    serror: int=0
    qerror: int=0
    counts: tuple=()
    queried: bool=True


@dataclass(frozen=True)
class Case:
    name: str
    steps: tuple
    rc: int
    expect: bytes
    fault: str=''


HEAD = 'DisplayPath ARM32 | QDC_ONLY_ACTIVE_PATHS | v1'
S = '  source.mode=available desktop_px=1280x720 pixel_format_enum=4 (32bpp)'
T = '  target.output_technology_enum=5 rotation_enum=1 (0deg) path_scan_enum=1 (progressive) path_refresh_Hz=60000/1001'
M = '  target.mode=available active_signal_px=1920x1080 signal_scan_enum=1 (progressive) signal_vsync_Hz=60000/1001'
T2 = '  target.output_technology_enum=16 (indirect-wired) rotation_enum=2 (90deg) path_scan_enum=2 (interlaced-upper-first) path_refresh_Hz=75/1'
M2 = '  target.mode=available active_signal_px=800x600 signal_scan_enum=3 (interlaced-lower-first) signal_vsync_Hz=0/0 (denominator-zero)'
TX = '  target.output_technology_enum=17 (indirect-virtual) rotation_enum=4294967295 (unknown) path_scan_enum=0 (unspecified) path_refresh_Hz=99/0 (denominator-zero)'
EMPTY = 'result=no-active-paths'
SOLO = Step((1,2), (path(),), (source(),target()))
MULTI = Step((4,8), (path(si=2,ti=1),path(si=2,ti=0,tech=16,rot=2,scan=2,hz=(75,1),tid=TID+2)),
             (target(800,600,(0,0),3,tid=TID+2),target(),source()))


def lines(*values):
    return ('\r\n'.join((HEAD,*values))+'\r\n').encode('ascii')


def snapshot(np,nm,records,rc=0,a=1):
    return lines(f'returned_paths={np} returned_modes={nm} attempt={a}', *records,
                 ('result=ok','result=partial')[rc])


def err(stage,e,a=1):
    return lines(f'result=error stage={stage} win32={e} attempt={a}')


P = ('path=1', S, T, M)
PM = (*P, 'path=2', S, T2, M2)
Q, SIZE = 'QueryDisplayConfig','GetDisplayConfigBufferSizes'
RACE = Step((1,1), qerror=122)
CASES = [
    Case('scaled_source_vs_active_signal', (SOLO,), 0, snapshot(1,2,P)),
    Case('clone_two_targets_permuted_modes_fewer_than_estimate', (MULTI,), 0, snapshot(2,3,PM)),
    Case('zero_sizes_zero_returned_paths', (Step((0,0)),), 0, lines('returned_paths=0 returned_modes=0 attempt=1', EMPTY)),
    Case('zero_estimate_but_path_arrives_with_no_mode',
         (Step((0,0),(path(INDEX,INDEX,17,INDEX,0,(99,0)),)),),1,
         snapshot(1,0,('path=1','  source.mode=unavailable',TX,'  target.mode=unavailable'),1)),
    Case('invalid_index_and_wrong_union_type', (Step((1,2), (path(8,0),), (source(),target())),), 1,
         snapshot(1,2,('path=1','  source.mode=invalid-index',T,'  target.mode=wrong-type'),1)),
    Case('same_adapter_wrong_source_and_wrong_adapter_same_target',
         (Step((1,2), (path(),), (source(sid=SID^1),target(luid=LUID^(1<<40)))),),1,
         snapshot(1,2,('path=1','  source.mode=wrong-endpoint',T,'  target.mode=wrong-endpoint'),1)),
    Case('virtual_split_indices_ignore_clone_and_desktop_image_slots',
         (Step((1,2), (path(0x0001ffff,0x00001234,flags=9),), (target(),source(fmt=5))),),0,
         snapshot(1,2,('path=1','  source.mode=available desktop_px=1280x720 pixel_format_enum=5 (non-GDI; bpp unspecified)',T,M))),
    Case('virtual_split_invalid_sentinels',
         (Step((1,0), (path(0xffff0000,0xffff0001,flags=9),)),), 1,
         snapshot(1,0,('path=1','  source.mode=unavailable',T,'  target.mode=unavailable'),1)),
    Case('inactive_row_is_not_reported_as_active', (Step((1,2),(path(flags=0),),(source(),target())),),1,
         snapshot(1,2,('path=1 skipped=not-active',),1)),
    Case('query_size_race_then_recover', (RACE,SOLO),0,snapshot(1,2,P,a=2)),
    Case('query_churn_stops_at_four', (RACE,)*4,2,err(Q,122,4)),
    Case('size_error_122_then_recovers',(Step((0,0),serror=122,queried=False),SOLO),0,snapshot(1,2,P,a=2)),
    Case('not_wddm_size_error',(Step((0,0),serror=50,queried=False),),2,err(SIZE,50)),
    Case('console_access_denied',(Step((3,4),qerror=5),),2,err(Q,5)),
    Case('path_capacity_limit',(Step((1025,0),queried=False),),2,lines('result=capacity-limit')),
    Case('mode_capacity_limit',(Step((1,0xffffffff),queried=False),),2,lines('result=capacity-limit')),
    Case('success_with_count_beyond_offered_capacity',(Step((1,1),counts=(1,2)),),2,lines('result=inconsistent-counts')),
    Case('short_stdout_writes_retry',(MULTI,),0,snapshot(2,3,PM),'short'),
    Case('stdout_zero_progress',(SOLO,),3,b'','zero'),
    Case('stdout_error_after_prefix',(SOLO,),3,snapshot(1,2,P)[:7],'fail-after-prefix'),
    Case('no_stdout_handle',(),3,b'','null'),
    Case('invalid_stdout_handle',(),3,b'','invalid'),
]


def inside(addr,n,lo,hi):
    return n>0 and lo<=addr and addr+n<=hi


class Guest:
    def __init__(self, raw, pe, case):
        self.case = case
        self.u = u = uc.Uc(uc.UC_ARCH_ARM,uc.UC_MODE_THUMB|uc.UC_MODE_LITTLE_ENDIAN)
        self.base = base = pe.OPTIONAL_HEADER.ImageBase
        u.mem_map(base,4096,uc.UC_PROT_READ)
        u.mem_write(base,raw[:pe.OPTIONAL_HEADER.SizeOfHeaders])
        for sec in pe.sections:
            n = sec.Name.rstrip(b'\0').decode()
            addr, size = base+sec.VirtualAddress, sec.Misc_VirtualSize
            u.mem_map(addr,(size+4095)&~4095, {'.text':5,'.rdata':1,'.data':3,'.reloc':1}[n])
            payload = raw[sec.PointerToRawData:sec.PointerToRawData+min(size,sec.SizeOfRawData)]
            if payload:
                u.mem_write(addr,payload)
            if n=='.text': self.text=(addr,addr+size)
            if n=='.data': self.data=(addr,addr+size)
        u.mem_map(STUB,4096,5)
        self.imports = {}
        for dll in pe.DIRECTORY_ENTRY_IMPORT:
            for item in dll.imports:
                slot=STUB+4*len(self.imports)
                self.imports[slot]=item.name.decode()
                u.mem_write(slot,b'\x70\x47')  # BX LR in Thumb state
                u.mem_write(item.address,p32(slot|1))
        u.mem_map(STACK,STACK_END-STACK,3)
        u.mem_write(STACK, b'\xa5'*(STACK_END-STACK))
        u.reg_write(reg.UC_ARM_REG_SP,STACK_END-16)
        u.reg_write(reg.UC_ARM_REG_LR,0xfeed0001)
        self.entry = base+pe.OPTIONAL_HEADER.AddressOfEntryPoint
        self.calls = Counter(); self.instructions=0; self.out=bytearray(); self.exit=None
        self.steps = 0; self.await_query=False; self.pending_write=None
        u.hook_add(uc.UC_HOOK_CODE,self.hook)

    def stack_word(self,ptr):
        sp=self.u.reg_read(reg.UC_ARM_REG_SP)
        need(ptr%4==0 and inside(ptr,4,sp,STACK_END),'not a live stack word')
        return struct.unpack('<I',self.u.mem_read(ptr,4))[0]

    def store(self,ptr,val):
        self.stack_word(ptr)
        self.u.mem_write(ptr,p32(val))

    def hook(self,u,addr,n,_):
        if inside(addr,n,*self.text):
            need(n in (2,4) and u.reg_read(reg.UC_ARM_REG_CPSR)&32,'unexpected non-Thumb execution')
            self.instructions+=1
            return
        name=self.imports.get(addr)
        need(name and n==2,'control left candidate text and its named imports')
        sp=u.reg_read(reg.UC_ARM_REG_SP); lr=u.reg_read(reg.UC_ARM_REG_LR)
        need(sp%8==0 and inside(sp,8,STACK,STACK_END) and lr&1 and inside(lr&~1,2,*self.text),'bad ARMNT import call frame')
        arity=ARITY[name]
        args=[u.reg_read(r) for r in R[:arity]]+[self.stack_word(sp+4*j) for j in range(max(0,arity-4))]
        self.calls[name]+=1
        result=self.model(name,args)
        u.reg_write(R[0],result)
        for j,r in enumerate(R[1:]+[reg.UC_ARM_REG_R12]): u.reg_write(r,0xbab00000+j)

    def model(self,name,a):
        c=self.case
        if name=='GetStdHandle':
            need(a==[0xfffffff5] and self.calls[name]==1,'stdout only')
            return {'null':0,'invalid':0xffffffff}.get(c.fault,STDOUT)
        if name==SIZE:
            flag,pp,mp=a
            need(not self.await_query and self.steps<len(c.steps) and flag==2 and pp!=mp,'size query order, flag or pointers')
            s=c.steps[self.steps]; self.steps+=1; self.await_query=s.queried
            self.store(pp,s.size[0]); self.store(mp,s.size[1]); return s.serror
        if name==Q:
            flag,pp,pbuf,mp,mbuf,topo=a
            need(self.await_query and flag==2 and topo==0,'active-only query requires null topology pointer')
            self.await_query=False; s=c.steps[self.steps-1]; pc,mc=s.size
            pc,mc=max(1,pc),max(1,mc)
            need(pp!=mp and self.stack_word(pp)==pc and self.stack_word(mp)==mc, 'capacities must come from latest sizes')
            need(pbuf%4==0 and mbuf%8==0 and inside(pbuf,pc*72,*self.data) and inside(mbuf,mc*64,*self.data)
                 and (pbuf+pc*72<=mbuf or mbuf+mc*64<=pbuf), 'bad CCD ARMNT array contract')
            if s.qerror:
                self.store(pp,0x77777777); self.store(mp,0x88888888)  # ignored on failure
                return s.qerror
            need(len(s.paths)<=pc and len(s.modes)<=mc,'bad model fixture')
            for arr,buf,sz in [(s.paths,pbuf,72),(s.modes,mbuf,64)]:
                for j,v in enumerate(arr):
                    need(len(v)==sz,'bad fixture length'); self.u.mem_write(buf+j*sz,v)
            np,nm=s.counts or (len(s.paths),len(s.modes)); self.store(pp,np); self.store(mp,nm); return 0
        if name=='WriteFile':
            handle,buf,sz,count,ov=a
            need(handle==STDOUT and ov==0 and sz<=512 and inside(buf,sz,*self.data),'only synchronous stdout writes allowed')
            need(self.pending_write in (None,(buf,sz)),'short WriteFile retry must advance pointer and length')
            if c.fault=='zero': self.store(count,0); return 1
            if c.fault=='fail-after-prefix' and self.out: self.store(count,0); return 0
            n=min(sz,7) if c.fault in ('short','fail-after-prefix') else sz
            self.out.extend(self.u.mem_read(buf,n)); self.store(count,n)
            self.pending_write=(buf+n,sz-n) if n<sz else None
            return 1
        if name=='ExitProcess':
            self.exit=a[0]; self.u.emu_stop(); return 0
        raise AssertionError(name)

    def run(self):
        c=self.case
        self.u.emu_start(self.entry,0,count=1000000)
        need(self.exit==c.rc and not self.await_query and self.steps==len(c.steps),c.name+': exit status or API sequence differs')
        need(bytes(self.out)==c.expect, c.name+': stdout differs: '+repr(bytes(self.out)))
        need(self.calls['ExitProcess']==1 and self.instructions>0,'did not execute candidate')
        return {'scenario':c.name,'exit':self.exit,'thumb_instructions':self.instructions,'calls':dict(self.calls),
                'stdout': self.out.decode('ascii').splitlines()}


def load(path,member):
    if member:
        with zipfile.ZipFile(path) as z:
            candidates=[i for i in z.infolist() if i.filename=='DisplayPath.exe']
            need(len(candidates)==1 and candidates[0].file_size==BYTES,'wrong ZIP member, count or size')
            raw=z.read(candidates[0])
    else:
        with path.open('rb') as f: raw=f.read(BYTES+1)
    need(len(raw)==BYTES and hashlib.sha256(raw).hexdigest()==PIN,'replay is restricted to the exact released EXE')
    return raw


def replay(raw):
    need(len(raw)==BYTES and hashlib.sha256(raw).hexdigest()==PIN,'unpinned PE')
    pe=pefile.PE(data=raw)
    names={d.dll.decode().lower():{i.name.decode() for i in d.imports} for d in pe.DIRECTORY_ENTRY_IMPORT}
    need(names=={k:set(v) for k,v in API.items()} and pe.FILE_HEADER.Machine==0x1c4 and pe.OPTIONAL_HEADER.Magic==0x10b
         and pe.OPTIONAL_HEADER.Subsystem==3 and pe.OPTIONAL_HEADER.AddressOfEntryPoint&1,'wrong PE or imports')
    results=[Guest(raw,pe,c).run() for c in CASES]
    return {'boundary':'Synthetic USER32/KERNEL32 results; the released PE executes its own Thumb instructions. No Windows guest, display hardware or panel measurement.',
            'exe_sha256':PIN,'exe_bytes':BYTES,'pefile':pefile.__version__,'unicorn':uc.__version__,'cases_passed':len(results),'cases':results}


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--zip',type=Path,help='replay the delivered DisplayPath.exe member directly, without extraction')
    ap.add_argument('--emit',action='store_true',help='save reference JSON; default compares with it')
    args=ap.parse_args()
    result=replay(load(args.zip or HERE/'DisplayPath.exe',bool(args.zip)))
    buf=(json.dumps(result,indent=2)+'\n').encode(); report=HERE/'arm-replay.json'
    if args.emit:
        report.write_bytes(buf)
    else:
        need(report.read_bytes()==buf,'replay report differs')
    print(result['cases_passed'],'ARMNT CPU scenarios passed;',PIN)


if __name__=='__main__': main()
