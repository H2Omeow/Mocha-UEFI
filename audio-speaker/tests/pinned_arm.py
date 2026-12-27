#!/usr/bin/python3 -B
"""Execute the candidate ARMNT SYS. Fresh, bounded peripheral fixtures; no audio output."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import sys

import pefile
import unicorn
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'audio-speaker'))
from profiles import FILES

R = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
AMP = (0x34, 0x37)
BASE, STACK, BOARD, IO, STUB = 0x400000, 0x800000, 0x900000, 0xa00000, 0xb00000
RET = STUB + 0xf00
LIMITS = (0x500, 4, 0x18, 8, 4, 4, 4, 0x90, 0x30, 0x28, 0x20, 4, 0x68)
KEYS = {(0x81, 6): '{}.speaker', (0x81, 14): 'config', (0x81, 13): '{}_music.preset', (0x82, 0): '{}_music.eq'}

def digest(data): return sha256(data).hexdigest()
def page(n): return (n + 4095) & ~4095

class Chips:
    def __init__(self, m):
        self.m = m
        self.reg = defaultdict(int, {(0x1c, 0xfe): 0x10ec, (0x1c, 0xff): 0x1234})
        self.images, self.valid, self.key = {}, set(), {}
        self.stamps = {}
        for addr in AMP:
            self.reg[addr, 3] = 0x80
            self.reg[addr, 6] = 0x6020
            self.reg[addr, 9] = 0x45
            self.reg[addr, 0x80] = 3
        self.pw, self.muted, self.unmutes, self.enables = {}, [], [], []
        self.resets, self.rt_off, self.gain_patches = [], [], 0
        self.rx_count = self.tx_count = 0

    def put(self, addr, reg, data):
        m = self.m
        self.tx_count += 1
        word = int.from_bytes(data[:2], 'big')
        if addr == 0x1c:
            assert len(data)==2
            if reg == 0:
                assert all(self.parked(a) for a in AMP)
                self.resets.append(m.us)
            if reg == 0x80 and word & 0xc000 == 0x8000:
                assert all(self.parked(a) and m.us-self.pw[a]>=5000 for a in AMP)
                self.rt_off.append(m.us)
            self.reg[addr, reg] = word
            return
        assert addr in AMP and reg not in (0x62, 0x80, 0x84)  # MTP key, calibration, copy
        old = self.reg[addr, reg]
        if reg == 9 and word==2:
            assert self.parked(addr)  # register reset only after parking both sides
        if reg == 9 and word&1:
            self.pw[addr] = m.us
        if reg == 9 and (old&1) and not word&1 and word!=2:
            assert m.us-self.pw[addr]>=5000
        if reg == 9 and word&0x18 and not old&0x18:
            assert word&0x7d==0x7c and len(self.valid)==8
            assert all(self.reg[a,0x80]&3==3 and self.reg[a,6]&0xffa0==0x6020 for a in AMP)
            self.enables.append((addr,m.us))
        if reg == 6 and word==1:
            assert not self.reg[addr,9]&0x18  # immutable ROM patch gain write while stage is disabled
            self.gain_patches += 1
        if reg==6 and not word&0x20 and self.reg[addr,9]&0x18:
            assert word&0xff00==0x6000 and len(self.valid)==8
            assert all(self.reg[a,9]&0x7d==0x7c for a in AMP)
            assert m.dma_reads>=2
            self.unmutes.append((addr,m.us))
        if reg==6 and word&0x20: self.muted.append((addr,m.us))
        if reg==0x70 and len(data)==7 and data[:5]==bytes.fromhex('0002000100'):
            self.key[addr] = tuple(data[-2:])
            assert self.key[addr] in KEYS
        if reg==0x72 and addr in self.key:
            key=self.key[addr]
            tail=KEYS[key].format('left' if addr==AMP[0] else 'right')
            name=('tfa9890.' if tail=='config' else 'tfa9890_')+tail
            assert digest(data)==FILES[name][1], (addr,key,name)
            self.images[addr,key]=data
        if reg in (0x70,0x71) and len(data)>2:
            self.reg[addr,reg]=word
            if reg==0x70: self.reg[addr,0x71]=int.from_bytes(data[2:4],'big')
        elif len(data)==2:
            if m.inject=='silent-level' and addr==AMP[1] and reg==6 and self.gain_patches>=2 and word&0xff00==0x6000:
                word=0x1820
            self.reg[addr,reg]=word

    def parked(self, addr):
        return self.reg[addr,9]&0x19==1 and self.reg[addr,6]&0x20 and not self.sws(addr)

    def sws(self, addr): return bool(self.reg[addr,9]&8 or (addr==AMP[1] and self.m.inject=='stuck-sws'))

    def get(self, addr, reg, length):
        self.rx_count += 1
        if addr in AMP and reg==0:
            v=0x805e | (0x1000 if self.sws(addr) else 0)
            if addr==AMP[1]: v ^= self.m.faultbits
        elif addr in AMP and reg==0x73: v=0x100
        elif addr in AMP and reg==0x72:
            pos=self.reg[addr,0x71]
            if pos==0x20c6: return bytes.fromhex('000030' if self.m.inject=='wrong-rom' else '000031')
            if pos==0: return bytes(3)
            if pos==0x666: return bytes.fromhex('7fffff') if self.m.inject=='dsp-crash' and addr==AMP[1] else bytes(3)
            assert pos==2, (addr, pos)
            key=self.key[addr]
            data=self.images[addr,key]
            assert len(data)==length
            if self.m.inject=='bad-profile' and addr==AMP[1]: return bytes([data[0]^1])+data[1:]
            self.valid.add((addr,key))
            return data
        else: v=self.reg[addr,reg]
        assert length==2, (addr,reg,length)
        return v.to_bytes(2,'big')

class PacketBus:
    """Consume Tegra packet headers, repeated starts and little-endian FIFO words."""
    def __init__(self, m):
        self.m=m
        self.header=[]
        self.payload=None
        self.rx=bytearray()
        self.current={}
        self.irq=0
    def reset(self):
        self.header=[]; self.payload=None; self.rx.clear(); self.irq=0
    def put(self, word):
        # Already queued TX words are abandoned after NACK until IRQ clear.
        if self.irq & 0x3c: return
        if self.payload is None:
            self.header.append(word)
            if len(self.header)<3: return
            h,n,flags=self.header; self.header=[]
            assert h&0xff==16 and 0<=n<1024
            self.addr=(flags>>1)&0x7f; self.length=n+1; self.flags=flags
            if self.m.inject=='right-nack' and self.addr==AMP[1]: self.irq=8; return
            if flags&0x80000:
                self.rx=bytearray(self.m.chips.get(self.addr,self.current[self.addr],self.length))
                assert len(self.rx)==self.length and flags&0x20000
                self.irq=0x80
            else: self.payload=bytearray()
            return
        self.payload.extend(word.to_bytes(4,'little'))
        if len(self.payload)>=self.length:
            data=bytes(self.payload[:self.length]); self.payload=None
            self.current[self.addr]=data[0]
            if self.flags&0x10000:
                assert self.length==1
            else:
                assert self.flags&0x20000 and len(data)>1
                self.m.chips.put(self.addr,data[0],data[1:]); self.irq=0x80
    def pop(self):
        assert self.rx
        word=int.from_bytes(self.rx[:4],'little'); del self.rx[:4]; return word

class Machine:
    def __init__(self, folder, rate=192000, aperture=0x500):
        self.rate=rate; self.aperture=aperture; self.us=1000; self.inject=''; self.faultbits=0
        self.monitor=0; self.dma_start=None; self.dma_reads=0; self.mm=defaultdict(int)
        self.stops=[]; self.bounds=set(); self.evidence=[]
        self.chips=Chips(self); self.bus=PacketBus(self)
        self.layout=json.loads((folder/'arm-layout.json').read_text())
        self.sys=(folder/'unsigned/MochaAud.sys').read_bytes()
        assert digest(self.sys)==json.loads((folder/'build.json').read_text())['sys_sha256']
        pe=pefile.PE(data=self.sys)
        assert pe.FILE_HEADER.Machine==0x1c4 and pe.OPTIONAL_HEADER.Subsystem==1 and pe.OPTIONAL_HEADER.ImageBase==BASE
        self.syms={n:int(v,16) for n,v in re.findall(r'^ \w+:\w+\s+(\w+)\s+([0-9a-fA-F]{8})\s+f\b',(folder/'MochaAud.map').read_text(),re.M)}
        self.u=u=Uc(UC_ARCH_ARM,UC_MODE_THUMB)
        for at,size in ((BASE,page(pe.OPTIONAL_HEADER.SizeOfImage)),(STACK,0x10000),(BOARD,0x2000),(STUB,0x1000)): u.mem_map(at,size)
        u.mem_write(BASE,pe.get_memory_mapped_image()); u.mem_write(STUB,b'\x70\x47'*2048)
        self.stubs={}
        for dll in pe.DIRECTORY_ENTRY_IMPORT:
            for ent in dll.imports:
                addr=STUB+len(self.stubs)*4
                self.stubs[addr]=ent.name.decode(); self.w32(ent.address,addr|1)
        u.hook_add(UC_HOOK_CODE,self.kernel,begin=STUB,end=STUB+0xefe)
        for idx in range(13):
            at=IO+4096*idx; u.mmio_map(at,4096,self.mmread,idx,self.mmwrite,idx)
            self.w32(BOARD+4*idx,at)
        self.set('mdl',BOARD+0x800);self.set('logical',0x20000000);self.set('bytes',131072)
        self.set('period',65536);self.set('notifyStride',1);self.set('carBytes',aperture)
        self.mm[0,0x50]=4<<28; self.mm[10,8]=16<<24

    def w32(self,p,n): self.u.mem_write(p,struct.pack('<I',n))
    def set(self,f,n): self.w32(BOARD+self.layout[f],n)
    def field(self,f,n=4): return int.from_bytes(self.u.mem_read(BOARD+self.layout[f],n),'little')
    def bounds_check(self,idx,offset,size):
        assert size==4 and offset%4==0 and offset+4<=(self.aperture if idx==0 else LIMITS[idx]),(idx,offset,size)
        self.bounds.add((idx,offset))
    def mmread(self,u,off,size,idx):
        self.bounds_check(idx,off,size)
        if idx==7:
            if off==0x54: return self.bus.pop()
            if off==0x60: return 0x80|min(8,(len(self.bus.rx)+3)//4)
            if off==0x68: return self.bus.irq
            if off in (0x1c,0x5c,0x8c): return 0
        if idx==9 and off==0x24:
            self.dma_reads+=1; size=self.field('period')
            consumed=0 if self.dma_start is None else ((self.us-self.dma_start)*self.rate//1000000)&~15
            return size - 4 - (consumed % size)
        return self.mm[idx,off]
    def mmwrite(self,u,off,size,value,idx):
        self.bounds_check(idx,off,size)
        if idx==7:
            if off==0x50: self.bus.put(value); return
            if off==0x68: self.bus.irq &= ~value; return
        if idx==0 and off==0x300 and value==1<<12: self.bus.reset()
        if idx==1 and off==0 and value&0xc4 and not self.mm[idx,off]&0xc4:
            assert all(self.chips.parked(a) and self.us-self.chips.pw[a]>=5000 for a in AMP)
        if idx==10 and off==4: value=0  # self-clearing TX FIFO reset
        if idx==9 and off==4: value=self.mm[idx,off]&~value  # W1C
        if idx==12 and off==0:
            if value&0x80000000 and not self.mm[idx,off]&0x80000000: self.dma_start=self.us
            if not value&0x80000000 and self.mm[idx,off]&0x80000000: self.stops.append(self.us);self.dma_start=None
        self.mm[idx,off]=value
    def kernel(self,u,pc,size,_):
        name=self.stubs[pc]; a,b,c,d=(u.reg_read(r) for r in R); result=0
        if name=='KeDelayExecutionThread':
            delay,=struct.unpack('<q',u.mem_read(c,8)); assert delay<0; self.us+=-delay//10
        elif name=='KeStallExecutionProcessor': self.us+=a
        elif name=='KeQueryInterruptTimePrecise':
            tick=self.us*10; u.mem_write(a,struct.pack('<Q',tick));result=tick&0xffffffff;u.reg_write(R[1],tick>>32)
        elif name=='RtlCompareMemory':
            x,y=u.mem_read(a,c),u.mem_read(b,c); result=next((i for i in range(c) if x[i]!=y[i]),c)
        elif name=='KeWaitForSingleObject':
            if a==BOARD+self.layout['monitorWake']:
                if not self.monitor:
                    self.monitor=1; self.us+=500000;result=0x102
                else: u.mem_write(BOARD+self.layout['closing'],bytes([1]))
        elif name=='PsTerminateSystemThread':
            self.monitor=2;u.emu_stop();return
        elif name not in ('KeSetEvent','KeReleaseMutex','KeAcquireInterruptSpinLock','KeReleaseInterruptSpinLock',
                          'KeRemoveQueueDpc','KeFlushQueuedDpcs'): raise AssertionError('unexpected import '+name)
        u.reg_write(R[0],result)
    def call(self,name,*args):
        u=self.u; u.reg_write(UC_ARM_REG_SP,STACK+0xff00);u.reg_write(UC_ARM_REG_LR,RET|1)
        for r,v in zip(R,args):u.reg_write(r,v)
        try: u.emu_start(self.syms[name]|1,RET,count=2500000)
        except Exception as e:
            raise RuntimeError(f'{name} PC={u.reg_read(UC_ARM_REG_PC):08x}, trace={self.evidence[-3:]}') from e
        assert u.reg_read(UC_ARM_REG_PC)==RET or (name=='Monitor' and self.monitor==2),'instruction budget exhausted'
        return u.reg_read(R[0])
    def state(self,n): return self.call('MochaBoardState',BOARD,n)


def suite(folder):
    results={}
    def done(name,m,**extra):
        results[name]=dict(status='pass',register_writes=m.chips.tx_count,register_reads=m.chips.rx_count,
                           stage_enables=len(m.chips.enables),audible_unmute_commands=len(m.chips.unmutes),**extra)
    m=Machine(folder); c=m.chips
    assert m.state(3)==0 and m.field('state')==3
    assert c.resets[1]-c.resets[0]>=100000 and len(c.valid)==8 and c.gain_patches==2
    assert (12,4) not in m.bounds and (0,0x55c) not in m.bounds
    assert m.mm[0,0x1d8]>>29==2 and m.mm[12,8]==0x10001 and m.mm[11,0]==1
    assert m.state(2)==0 and m.field('state')==2
    assert all(t<=m.stops[-1] for a,t in c.muted[-2:]) and all(not c.sws(a) for a in AMP)
    assert m.state(3)==0 and m.state(4)==0 and all(c.parked(a) for a in AMP)
    assert m.state(3)==0 and m.state(0)==0 and not m.field('socOn',1)
    done('run-pause-resume-d3-d0-stop',m,dual_reset_delta_us=c.resets[1]-c.resets[0],
         last_shutdown_guard_us=c.rt_off[-1]-max(c.pw.values()),profile_checks_per_cold_start=8)
    for name,rate in [('stopped-clock',0),('half-rate',96000),('44k1-rate',176400),('double-rate',384000)]:
        m=Machine(folder,rate)
        assert m.state(3)!=0 and not m.chips.enables and m.field('fault',1)
        assert all(m.chips.parked(a) for a in AMP) and not m.field('started',1)
        done(name,m,synthetic_bytes_per_second=rate)
    for name,inject in [('wrong-ROM','wrong-rom'),('wrong-right-profile','bad-profile'),('gain-readback','silent-level')]:
        m=Machine(folder);m.inject=inject
        assert m.state(3)!=0 and not m.chips.enables and m.field('fault',1)
        done(name,m)
    for value in (0,1,2,0xffff):
        m=Machine(folder);m.chips.reg[AMP[1],0x80]=value
        assert m.state(3)!=0 and not m.chips.enables and m.field('fault',1)
        done('factory-MTP-'+hex(value),m)
    for name,pin,spare,supported in [('38M4',0x54000000,1,True),('48M',0x98000000,3,True),('bad-pll-ref',0x50000000,1,False),('bad-spare',0x54000000,0,False)]:
        m=Machine(folder,aperture=0x560);m.mm[0,0x50]=pin;m.mm[0,0x55c]=spare<<2
        assert (m.state(3)==0)==supported
        if supported: assert m.state(0)==0
        else: assert not m.chips.tx_count and not m.chips.enables
        done(name,m)
    m=Machine(folder);m.mm[0,0x10]=1<<30;m.mm[12,0]=0x80000000
    assert m.state(3)!=0 and not m.chips.tx_count
    done('live-owner-no-codec-writes',m)
    for label,bit in [('overtemperature',4),('overvoltage',8),('undervoltage',16),('overcurrent',32),('clock-loss',64),
                      ('mtp-busy',256),('speaker-error',1024),('cold-start',2048),('watchdog',8192),('DSP-crash',0)]:
        m=Machine(folder);assert m.state(3)==0;m.faultbits=bit
        if not bit:m.inject='dsp-crash'
        m.call('Monitor',BOARD)
        assert m.monitor==2 and m.field('fault',1) and not m.field('running',1) and all(m.chips.parked(a) for a in AMP)
        assert m.state(4)!=0 and m.state(3)!=0  # no automatic retry, even across adapter power cycle
        m.inject='';m.faultbits=0
        assert m.state(0)==0 and not m.field('fault',1)
        done('runtime-'+label,m)
    for inject in ('right-nack','stuck-sws'):
        m=Machine(folder);assert m.state(3)==0;m.inject=inject
        assert m.state(0)!=0 and m.field('fault',1) and m.field('touchedAmps',1)==2
        assert not m.field('running',1) and m.field('codecOn',1) and m.field('socOn',1) and not m.chips.rt_off
        assert m.chips.parked(AMP[0]); m.inject=''; assert m.state(0)==0 and not m.field('codecOn',1)
        done('shutdown-'+inject,m)
    return results

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path);parser.add_argument('--report',required=True,type=Path)
    args=parser.parse_args(); r=suite(args.folder)
    report=dict(backend='Unicorn '+unicorn.__version__+' / ARM Thumb-2 SYS',acoustic_validation=False,
                boundary='Real PE state, DMA programming/rate check, I2C packetizer, DSP profile and monitor code. Synthetic kernel, timer, FIFO, DMA residue, chip registers and DSP memory. No PnP, IRQ delivery, Windows execution, power rail, serial pins or audible output.',
                sys_sha256=digest((args.folder/'unsigned/MochaAud.sys').read_bytes()),test_sha256=digest(Path(__file__).read_bytes()),cases=r)
    with args.report.open('x') as f: json.dump(report,f,indent=2);f.write('\n')
    print(f'{len(r)} linked ARMNT state-machine cases passed; report {args.report}')
