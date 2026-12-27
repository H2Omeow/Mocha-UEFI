#!/usr/bin/env python3
"""Exercise the compiled transport against a memory-backed BCM4354 SDIO/firmware model."""
import ctypes as C
import hashlib
import json
from pathlib import Path
import runpy
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
paths = runpy.run_path(str(HERE / 'build_paths.py'))
OUT = paths['OUTPUT'] / 'wifi'
STOCK = paths['INPUT'] / 'stock'
U, I, Byte, V = C.c_uint, C.c_int, C.c_ubyte, C.c_void_p
P = C.POINTER(Byte)
MAC = bytes.fromhex('02aabbccddee')  # Synthetic per-instance address, used only by this model.
AP = bytes.fromhex('021020304050')
SSID = b'Mocha-test'
RSN = bytes.fromhex('30140100000fac040100000fac040100000fac020000')
BSS_IE = bytes([0,len(SSID)]) + SSID + RSN
CMD52 = C.CFUNCTYPE(I,V,U,I,U,P)
CMD53 = C.CFUNCTYPE(I,V,U,I,I,U,P,U)
Enable = C.CFUNCTYPE(I,V,U,I)
Delay = C.CFUNCTYPE(None,V,U)
Now = C.CFUNCTYPE(U,V)

def array(b): return (Byte * len(b)).from_buffer_copy(b)

class Io(C.Structure): _fields_ = [('ctx',V),('direct',CMD52),('extended',CMD53)]
class Bus(C.Structure): _fields_ = [('io',Io),('enable',Enable),('delay',Delay),('now',Now)]
class Firmware(C.Structure): _fields_ = [('code',P),('nvram',P),('code_size',U),('nvram_size',U)]
class Ssid(C.Structure): _fields_ = [('length',U),('bytes',Byte*32)]
class Bss(C.Structure): _fields_ = [('ssid',Ssid),('bssid',Byte*6),('channel',U),('beacon',U),('cap',U),('rssi',I),('ies',P),('ie_size',U),('tsf_valid',U),('tsf',C.c_ulonglong)]
class Join(C.Structure): _fields_ = [('ssid',Ssid),('bssid',Byte*6),('security',U),('ies',P),('ie_size',U)]
class Key(C.Structure): _fields_ = [('index',U),('pairwise',U),('remove',U),('peer',Byte*6),('ccmp',Byte*16),('pn',Byte*6),('has_pn',U)]
OnBss=C.CFUNCTYPE(None,V,C.POINTER(Bss)); OnScan=C.CFUNCTYPE(None,V,I); OnLink=C.CFUNCTYPE(None,V,I,P,U,U)
OnEth=C.CFUNCTYPE(None,V,P,U); OnFault=C.CFUNCTYPE(None,V,I,U)
class Callbacks(C.Structure): _fields_=[('ctx',V),('bss',OnBss),('scan',OnScan),('link',OnLink),('ethernet',OnEth),('fault',OnFault)]

def typed(lib,name,ret,*args):
    fn=getattr(lib,'mw_'+name); fn.restype=ret; fn.argtypes=args; return fn

def header(channel, payload, seq=0, limit=31):
    length=12+len(payload)
    return struct.pack('<HH8B',length,length^65535,seq,channel,0,12,0,limit,0,0)+payload

def eapol(): return AP+MAC+bytes.fromhex('888e02000000')
def ordinary(): return AP+MAC+bytes.fromhex('0800')+bytes(46)

def event(kind,status=0,flags=0,reason=0,body=b''):
    ether=MAC+AP+bytes.fromhex('886c80010000000010180001')
    msg=struct.pack('>HHIIIII',2,flags,kind,status,reason,0,len(body))+AP+b'wl0'.ljust(16,b'\x00')+bytes(2)
    return ether+msg+body

class Card:
    CC,CPU,SD,RADIO,EROM=0x18000000,0x18001000,0x18002000,0x18003000,0x18100000
    TCM=0x180000; SIZE=786432
    def __init__(self,sdio_rev=15):
        self.reg={self.CC:0x10014354,self.CC+0xfc:self.EROM,self.CPU+4:0x66,self.CPU+0x44:7}
        entries=[]
        for core,addr,wrap in [(0x83e,self.CPU,0x18101000),(0x829,self.SD,0x18102000),(0x812,self.RADIO,0x18103000)]:
            # Vary CIB_REV independently; this is a synthetic core revision, not a board measurement.
            rev=sdio_rev if core==0x829 else 7
            entries.extend([core<<8|1,rev<<24|0x4001,3,addr|5,wrap|0xc5])
        for i,w in enumerate(entries+[15]): self.reg[self.EROM+4*i]=w
        self.cis=bytearray(0x20000); self.cis[9:12]=(0x1000).to_bytes(3,'little')
        self.cis[0x209:0x20c]=(0x1100).to_bytes(3,'little'); self.cis[0x1100]=255
        self.cis[0x1000:0x1007]=bytes.fromhex('2004d0025443ff')
        self.ram=bytearray(self.SIZE); self.f1={}; self.window=0; self.clock=0; self.queue=[]; self.offset=0
        self.startup=[]; self.fail_f1=None; self.terminated=0
        # Injected F2 read errors: (match(frame,offset,size), consumed, result); F2 write errors: (match(frame),
        # consumed, result). buslog orders the recovery steps of both.
        self.fail_f2=[]; self.buslog=[]; self.err_frame=None; self.nak_ignored=False; self.nak_ms=None
        self.fail_tx=[]; self.wleft=0; self.wframe_stuck=False; self.wframe_reads=0; self.repeat=False
        self.seq=0; self.txseq=255; self.ms=0; self.enabled=set(); self.d52=0; self.d53=0
        self.commands=[]; self.net=[]; self.keys=[]; self.received=[]; self.links=[]; self.scans=[]; self.bss=[]; self.faults=[]
        self.mask=bytes(16); self.scanid=0; self.mac=bytes(6); self.error=None; self.corrupt=False; self.drop=False
        self.flags={}; self.bad_flag=None; self.short_flag=None; self.refused_flag=None
        self.ioctl_version=2; self.valid_channels=[1,6,11,36,44,149,6]
        self.version_reply=None; self.valid_reply=None; self.refused_cmd=None; self.scan_requests=[]; self.passive_scan=1
        self.ready_ver=4; self.keybytes=bytes(range(16)); self.pn=bytes(range(6)); self.assoc_request=RSN; self.assoc_response=bytes.fromhex('01028284')
    def enqueue(self,chan,payload):
        self.queue.append(header(chan,payload,self.seq,(self.txseq+16)&255)); self.seq=(self.seq+1)&255
        self.reg[self.SD+0x20]=self.reg.get(self.SD+0x20,0)|0x40
    def notify(self,*args,**kwargs): self.enqueue(1,bytes.fromhex('20000000')+event(*args,**kwargs))
    def direct(self,_,fn,write,addr,p):
        self.d52+=1
        if fn==0:
            if write:
                # The only F0 write is the F2 I/O abort: CCCR 6 with ASx=2, never RES (bit 3, card reset).
                assert addr==6 and p[0]==2; self.buslog.append('abort'); return 0
            p[0]=self.cis[addr]; return 0
        assert fn==1 and fn in self.enabled
        if addr in (0x1001f,0x10008,0x10009,0x1001d):
            self.startup.append(('write' if write else 'read',addr,p[0] if write else self.f1.get(addr,0)))
        if (addr,write)==self.fail_f1: return -1
        if not write and addr in (0x10019,0x1001a):
            # Write frame byte count: what is left of a frame the host stopped writing.
            self.wframe_reads+=1; p[0]=(self.wleft>>(8*(addr-0x10019)))&255; return 0
        if not write and addr in (0x1001b,0x1001c):
            # Read frame byte count: what is left of the frame the host has started to read.
            left=len(self.queue[0])-self.offset if self.queue and self.offset else 0
            p[0]=(left>>(8*(addr-0x1001b)))&255; return 0
        if write and addr==0x1000d and p[0]&1:
            self.terminated+=1; self.buslog.append('terminate')
            if self.offset: self.queue.pop(0); self.offset=0
        if write and addr==0x1000d and p[0]&2:
            self.buslog.append('terminate write')
            if not self.wframe_stuck: self.wleft=0
        if write:
            if 0x1000a<=addr<=0x1000c:
                shift=8*(addr-0x1000a)+8; self.window=(self.window&~(255<<shift))|(p[0]<<shift)
            self.f1[addr]=p[0]
        else: p[0]=self.f1.get(addr,0)|(0xc0 if addr==0x1000e else 0)
        return 0
    def extended(self,_,fn,write,increment,addr,p,n):
        self.d53+=1; assert fn in self.enabled
        if fn==1:
            assert increment and addr>=0x8000 and addr-0x8000+n<=0x8000
            a=self.window+(addr&0x7fff)
            if self.TCM<=a<self.TCM+self.SIZE:
                o=a-self.TCM
                if write: self.ram[o:o+n]=C.string_at(p,n)
                else:
                    C.memmove(p,bytes(self.ram[o:o+n]),n)
                    if self.corrupt and o==512: p[1]^=1
            else:
                assert n==4
                if write:
                    v=struct.unpack('<I',C.string_at(p,n))[0]
                    if a==self.SD+0x20: self.reg[a]=self.reg.get(a,0)&~v
                    else: self.reg[a]=v
                    if a==self.SD+0x40 and v&1: self.nak()
                else: C.memmove(p,struct.pack('<I',self.reg.get(a,0)),4)
            return 0
        assert fn==2 and self.window==self.CC and addr==0x8000 and bool(write)==bool(increment)
        if write:
            msg=C.string_at(p,n); length,inverse=struct.unpack_from('<HH',msg); assert (length^inverse)==65535 and length<=n
            # After a write the card took although the host saw an error, the next frame repeats its sequence number.
            repeat,self.repeat=self.repeat,False
            assert msg[4]==self.txseq or (repeat and msg[4]==(self.txseq-1)&255)
            failure=self.fail_tx.pop(0) if self.fail_tx and self.fail_tx[0][0](msg) else None
            if failure:
                # A failed CMD53: without consumed the card took nothing and its write frame count still shows the frame.
                self.buslog.append('write error')
                if not failure[1]: self.wleft=length; return failure[2]
                self.repeat=True
            if msg[4]==self.txseq: self.txseq=(self.txseq+1)&255
            assert not any(msg[length:]); msg=msg[:length]
            if msg[5]==0: self.control(msg[12:])
            else: assert msg[5]==2 and msg[12:16]==bytes.fromhex('20000000'); self.net.append(msg[16:])
            return failure[2] if failure else 0
        if self.fail_f2 and self.fail_f2[0][0](self.queue[0] if self.queue else None,self.offset,n):
            # A failed CMD53: with consumed the card has sent the data, so its read frame count moved on.
            _,consumed,result=self.fail_f2.pop(0); self.buslog.append('read error')
            self.err_frame=self.queue[0] if self.queue else None
            if consumed and self.queue:
                self.offset+=n
                if self.offset>=len(self.queue[0]): self.queue.pop(0); self.offset=0
            return result
        if not self.queue:
            assert n==64; C.memset(p,0,n); return 0
        msg=self.queue[0]; data=msg[self.offset:self.offset+n]; C.memmove(p,data.ljust(n,b'\x00'),n); self.offset+=n
        if self.offset>=len(msg): self.queue.pop(0); self.offset=0
        return 0
    def nak(self):
        # SMB_NAK: the dongle rewinds to the frame the host lost, sends it again and posts NAKHANDLED.
        self.buslog.append('nak'); self.nak_ms=self.ms
        if self.nak_ignored: return
        lost,self.err_frame=self.err_frame,None
        if lost is not None and not (self.queue and self.queue[0] is lost): self.queue.insert(0,lost)
        self.reg[self.SD+0x4c]=1; self.reg[self.SD+0x20]=self.reg.get(self.SD+0x20,0)|0x80
    def enable(self,_,fn,on):
        self.startup.append(('enable',fn,on))
        if on:
            self.enabled.add(fn)
            if fn==2:
                assert self.reg[self.SD+0x48]==4<<16
                self.reg[self.SD+0x20]=0x80; self.reg[self.SD+0x4c]=(self.ready_ver<<16)|8
        else: self.enabled.discard(fn)
        return 0
    def control(self,data):
        cmd,length,flags,st=struct.unpack_from('<4I',data); payload=data[16:]; name=''; answer=b''
        assert len(payload)==min(length,1502) and st==0 and not flags&0xf000
        if cmd in (262,263):
            name,info=payload.split(b'\x00',1); name=name.decode(); self.commands.append((name,cmd))
            if cmd==263 and self.refused_flag==name:
                self.enqueue(0,struct.pack('<4I',cmd,0,flags|1,(-23)&0xffffffff))
                return
            if cmd==263:
                if name in ('allmulti','wsec_restrict','rx_unencrypted_eapol'):
                    assert len(info)==(4 if name=='allmulti' else 1) and int.from_bytes(info,'little') in (0,1)
                    self.flags[name]=info
                if name=='event_msgs': self.mask=info
                if name=='wpaie': self.wpaie=info
                if name=='cur_etheraddr': self.mac=info
                if name=='escan':
                    assert struct.unpack_from('<I',info)[0]==1 and info[44:50]==bytes([255])*6
                    assert self.passive_scan in (0,1) and info[51]==self.passive_scan and self.commands[-2]==(49,2)
                    self.scanid=struct.unpack_from('<H',info,6)[0]
                    nssid,nch=divmod(struct.unpack_from('<I',info,68)[0],65536)
                    assert nssid<=1 and nch<=64
                    chanspecs=struct.unpack_from('<'+'H'*nch,info,72)
                    end=72+2*nch; offset=(end+3)&~3
                    assert not any(info[end:offset]) and len(info)==offset+36*nssid
                    ssid=b''
                    if nssid:
                        n=struct.unpack_from('<I',info,offset)[0]; assert 0<n<=32
                        ssid=info[offset+4:offset+4+n]; assert not any(info[offset+4+n:])
                    self.scan_requests.append({'sync_id':self.scanid,'chanspecs':chanspecs,'ssid':ssid,'bytes':info,'passive_scan':self.passive_scan})
                if name=='wsec_key': self.keys.append(info)
            else:
                if name in self.flags:
                    answer=self.flags[name]
                    if self.bad_flag==name: answer=bytes([answer[0]^1])+answer[1:]
                    if self.short_flag==name: answer=answer[:-1]
                if name=='event_msgs': answer=self.mask
                elif name=='cur_etheraddr': answer=self.mac
                elif name=='assoc_info': answer=self.assoc_info()
                elif name=='assoc_req_ies': answer=self.assoc_request
                elif name=='assoc_resp_ies': answer=self.assoc_response
        else:
            self.commands.append((cmd,flags&2))
            if cmd==self.refused_cmd:
                self.enqueue(0,struct.pack('<4I',cmd,0,flags|1,(-23)&0xffffffff))
                return
            if cmd==1:
                assert not flags&2 and payload==bytes(4)
                answer=self.version_reply if self.version_reply is not None else struct.pack('<I',self.ioctl_version)
            if cmd==49:
                assert flags&2 and len(payload)==4; self.passive_scan=struct.unpack_from('<I',payload)[0]
            if cmd==217:
                assert not flags&2 and payload==struct.pack('<I',64)+bytes(256)
                answer=self.valid_reply if self.valid_reply is not None else struct.pack('<I',len(self.valid_channels))+b''.join(struct.pack('<I',ch) for ch in self.valid_channels)
            if cmd==26: assert payload[4:4+len(SSID)]==SSID and payload[36:42]==AP
        if not self.drop:
            self.enqueue(0,struct.pack('<4I',cmd,len(answer),flags,0)+answer)
    def air_frame(self,p,protected):
        group=p[0]&1 and p[:6]!=bytes([255])*6
        if group and self.flags['allmulti']!=bytes.fromhex('01000000'): return
        if not protected and self.flags['wsec_restrict']==bytes([1]):
            if p[12:14]!=bytes.fromhex('888e') or self.flags['rx_unencrypted_eapol']!=bytes([1]): return
        self.enqueue(2,bytes.fromhex('20000000')+p)
    reassoc=False
    fixed_req=bytes.fromhex('31040500'); old_ap=bytes.fromhex('021122334455'); fixed_resp=bytes.fromhex('3104000001c0')
    def assoc_info(self):
        return (struct.pack('<III',len(self.assoc_request)+(10 if self.reassoc else 4),len(self.assoc_response)+6,int(self.reassoc))
                +self.fixed_req+self.old_ap+self.fixed_resp)
    def scan_bss(self,spec=0xe02a,control=0,ssid=SSID,sync_id=None):
        ies=bytes([0,len(ssid)])+ssid+RSN
        body=bytearray(128); struct.pack_into('<II',body,0,109,len(body)+len(ies)); body[8:14]=AP
        struct.pack_into('<HHB',body,14,100,0x411,len(ssid)); body[19:19+len(ssid)]=ssid
        struct.pack_into('<H',body,72,spec); body[88]=control; struct.pack_into('<h',body,78,-55)
        struct.pack_into('<H',body,116,128); struct.pack_into('<I',body,120,len(ies))
        sync=self.scanid if sync_id is None else sync_id
        self.notify(69,8,body=struct.pack('<IIHH',12+len(body)+len(ies),1,sync,1)+body+ies)
    def scan_complete(self,sync_id=None):
        sync=self.scanid if sync_id is None else sync_id
        self.notify(69,0,body=struct.pack('<IIHH',12,1,sync,0))
    def scan_report(self):
        self.scan_bss(); self.scan_complete()
    def cb_bss(self,_,p):
        b=p.contents; self.bss.append((bytes(b.ssid.bytes[:b.ssid.length]),bytes(b.bssid),b.channel,b.rssi,b.cap,b.beacon,C.string_at(b.ies,b.ie_size),b.tsf_valid))
    def guard(self,fn,fail):
        def invoke(*args):
            try: return fn(*args)
            except BaseException as e: self.error=e; return fail
        return invoke
    def interfaces(self):
        self.bus=Bus(Io(None,CMD52(self.guard(self.direct,-1)),CMD53(self.guard(self.extended,-1))),Enable(self.guard(self.enable,-1)),Delay(lambda _,us:setattr(self,'ms',self.ms+max(1,(us+999)//1000))),Now(lambda _:self.ms))
        self.cb=Callbacks(None,OnBss(self.cb_bss),OnScan(lambda _,r:self.scans.append(r)),OnLink(lambda _,up,p,st,reason:self.links.append((up,bytes(p[:6]),st,reason))),OnEth(lambda _,p,n:self.received.append(C.string_at(p,n))),OnFault(lambda _,r,st:self.faults.append((r,st))))
        return self.bus,self.cb

def test_sdio_startup(boot,stop,ctx):
    sleep,wm,dev,mes=0x1001f,0x10008,0x10009,0x1001d
    profiles=[]
    for rev,kso in [(11,0xa0),(12,0xa0),(14,0xa1),(15,0xa0),(16,0xa1)]:
        card=Card(rev); card.f1.update({sleep:kso,wm:0x31,dev:0x42,mes:0x27})
        expected=[('enable',1,1),('enable',2,0)]
        if rev>=12:
            expected.append(('read',sleep,kso))
            if not kso&1: expected.append(('write',sleep,kso|1))
        if rev>=15:
            expected.extend([('write',wm,96),('read',dev,0x42),('write',dev,0x52),('write',mes,0xd0)])
        expected.append(('enable',2,1))
        if rev<15: expected.append(('write',wm,8))
        boot(card,0); assert card.startup==expected, (rev,card.startup,expected)
        profiles.append(dict(synthetic_bus_core_revision=rev,initial_sleepcsr=kso,trace=list(card.startup)))
        stop(ctx,0); assert not card.enabled
    for rev,addr,write in [(12,sleep,0),(12,sleep,1),(14,wm,1),(15,wm,1),(15,dev,0),(15,dev,1),(15,mes,1)]:
        card=Card(rev); card.fail_f1=(addr,write); boot(card,-1)
        assert not card.commands and not card.enabled and card.faults[-1][0]==-1
        assert (('enable',2,1) in card.startup)==(rev==14)
    card=Card(11)
    for i,w in enumerate([0x829<<8|1,15<<24|0x4001,3,card.SD|5,0x181020c5,15]):
        card.reg[card.EROM+4*(15+i)]=w
    boot(card,-4); assert not card.enabled and not card.commands
    return dict(profiles=profiles,injected_register_failures=7,duplicate_sdio_core_rejected=True)


def test_ready(lib):
    # Exercise the same CCCR helper as the Windows F1/F2 function drivers, not Card.enable().
    change=typed(lib,'cccr_enable',I,C.POINTER(Io),U,I,Now,Delay)
    def run(*,fn=2,on=1,initial=0x42,at=0,ready=0x46,step=1,epoch=0,extra=0,fault=()):
        state=dict(ioex=initial,ms=0,writes=[],ready_reads=0,calls=[],error=None)
        def direct(_,number,write,address,p):
            try:
                assert number==0 and address in (2,3) and not (write and address==3)
                op=(address,write); state['calls'].append(op)
                if write:
                    state['ioex']=p[0]; state['writes'].append(p[0])
                elif address==2: p[0]=state['ioex']
                else:
                    state['ready_reads']+=1; p[0]=ready if state['ms']>=at else 0
                if fault and (address,write,len(state['calls']))==fault[:3]: return fault[3]
                return 0
            except BaseException as exc:
                state['error']=exc; return -1
        def delay(_,us):
            if us!=1000: state['error']=AssertionError(us)
            state['ms']+=step; state['ioex']|=extra
        io=Io(None,CMD52(direct),CMD53()); st=change(C.byref(io),fn,on,Now(lambda _:(epoch+state['ms'])&0xffffffff),Delay(delay))
        if state['error']: raise state['error']
        return st,state
    st,slow=run(at=2999,epoch=0xffffff00); assert st==0 and slow['writes']==[0x46] and slow['ms']==2999
    st,timeout=run(at=3000,extra=0x80); assert st==-8 and timeout['ms']==3000 and timeout['writes']==[0x46,0xc2]
    st,one=run(ready=0x44,step=16); assert st==-8 and one['ready_reads']==188 and one['ioex']==0x42
    st,stalled=run(ready=0,step=0); assert st==-8 and stalled['ready_reads']==3000 and stalled['ioex']==0x42
    st,f1=run(fn=1,initial=0x40,at=200,ready=2); assert st==-8 and f1['ms']==200 and f1['ioex']==0x40
    st,off=run(on=0,initial=0xc6,ready=0xc2); assert st==0 and off['writes']==[0xc2]
    st,already=run(initial=0x46); assert st==0 and not already['writes'] and already['ready_reads']==1
    st,read_error=run(fault=(2,0,1,-1)); assert st==-1 and read_error['calls']==[(2,0)]
    st,uncertain=run(fault=(2,1,2,-1)); assert st==-1 and uncertain['writes']==[0x46,0x42]
    st,ready_error=run(fault=(3,0,3,-1)); assert st==-1 and ready_error['writes']==[0x46,0x42]
    st,removed=run(fault=(3,0,3,-9)); assert st==-9 and removed['calls']==[(2,0),(2,1),(3,0)]
    st,invalid=run(fn=3); assert st==-3 and not invalid['calls']
    return dict(ready_after_ms=slow['ms'],wraparound_clock=True,timeout_ms=timeout['ms'],timeout_ioex_writes=timeout['writes'],
                f2_without_f1_rejected=True,overslept_16ms_polls=one['ready_reads'],frozen_clock_polls=stalled['ready_reads'],
                incomplete_f1_enable_timeout_ms=f1['ms'],read_write_ready_errors_and_removal_checked=True)


def test_rx_recovery(lib,ctx,boot,stop,service):
    phase=typed(lib,'phase',U,V); join=typed(lib,'join',I,V,C.POINTER(Join)); scan=typed(lib,'scan',I,V,C.POINTER(Ssid))
    def data(p): return bytes.fromhex('20000000')+p
    def raw(card,frame): card.queue.append(bytes(frame)); card.reg[card.SD+0x20]=card.reg.get(card.SD+0x20,0)|0x40
    def associated():
        card=Card(); boot(card,0); ssid=Ssid(len(SSID)); ssid.bytes[:len(SSID)]=SSID
        assert join(ctx,C.byref(Join(ssid,array(AP),0,None,0)))==0; card.notify(0)
        assert service(ctx)==0 and phase(ctx)==3; return card
    cases=[]
    card=associated(); limit=lambda: (card.txseq+16)&255
    # Header checksum broken in a 76-byte frame: the 12 bytes left after the first read are terminated.
    bad=bytearray(header(2,data(ordinary()),limit=limit())); bad[2]^=1; raw(card,bad); card.enqueue(2,data(ordinary()))
    old=len(card.received); assert service(ctx)==0 and card.received[old:]==[ordinary()] and card.terminated==1 and not card.queue and phase(ctx)==3
    cases.append('bad header checksum: read frame terminated, next frame delivered')
    big=bytearray(header(2,data(ordinary()),limit=limit())); struct.pack_into('<HH',big,0,0x3000,0x3000^0xffff); raw(card,big); card.enqueue(2,data(ordinary()))
    old=len(card.received); assert service(ctx)==0 and card.received[old:]==[ordinary()] and card.terminated==2 and not card.queue and phase(ctx)==3
    cases.append('length beyond the receive buffer: read frame terminated, next frame delivered')
    # Whole frames with content this driver cannot use are dropped without terminating anything.
    dongle=bytearray(event(16)); dongle[23]=2
    oversize=AP+MAC+bytes.fromhex('0800')+bytes(1600)
    raw(card,header(5,data(ordinary()),limit=limit())); card.enqueue(2,data(oversize)); card.enqueue(1,data(bytes(dongle)))
    card.enqueue(2,bytes.fromhex('10000000')+ordinary()); card.enqueue(2,data(ordinary()))
    old=len(card.received); assert service(ctx)==0 and card.received[old:]==[ordinary()] and card.terminated==2 and not card.queue and phase(ctx)==3
    cases.append('SDPCM channel 5, 1614-byte Ethernet frame, dongle event subtype, BDC version 1: dropped, next frame delivered')
    # One escan event carrying a BSS whose IE list overruns, then a sound BSS: only the sound one is reported.
    assert scan(ctx,None)==0
    def entry(bssid,ies):
        body=bytearray(128); struct.pack_into('<II',body,0,109,len(body)+len(ies)); body[8:14]=bssid
        struct.pack_into('<HHB',body,14,100,0x411,len(SSID)); body[19:19+len(SSID)]=SSID
        struct.pack_into('<H',body,72,0xe02a); struct.pack_into('<h',body,78,-55)
        struct.pack_into('<H',body,116,128); struct.pack_into('<I',body,120,len(ies)); return bytes(body)+ies
    entries=entry(bytes.fromhex('021122334455'),bytes([0,40])+SSID)+entry(AP,BSS_IE)
    card.notify(69,8,body=struct.pack('<IIHH',12+len(entries),1,card.scanid,2)+entries); old=len(card.bss)
    assert service(ctx)==0 and [b[1] for b in card.bss[old:]]==[AP] and phase(ctx)==3
    card.scan_complete(); assert service(ctx)==0 and card.scans[-1]==0
    cases.append('escan event with one malformed BSS: entry skipped, the sound BSS reported, scan completes')
    # Eight unreadable headers in a row: the bus is treated as lost.
    for _ in range(8):
        bad=bytearray(header(2,data(ordinary()),limit=limit())); bad[3]^=1; raw(card,bad)
    assert service(ctx)==-2 and phase(ctx)==4 and card.faults[-1][0]==-2 and card.terminated==9
    stop(ctx,0); assert not card.enabled
    cases.append('eight consecutive unreadable headers: seven terminated, then the adapter fails')
    card=associated(); card.notify(41,1)
    assert service(ctx)==-10 and phase(ctx)==4 and card.faults[-1]==(-10,1) and card.links[-1][0]==0
    stop(ctx,0); assert not card.enabled
    cases.append('PSM watchdog event still stops the adapter')
    if card.error: raise card.error
    return cases

def test_rx_io_errors(lib,ctx,boot,stop,service):
    """F2 read I/O errors as brcmf_sdio_rxfail(): F2 abort, frame terminated, NAK where upstream asks again."""
    phase=typed(lib,'phase',U,V); join=typed(lib,'join',I,V,C.POINTER(Join)); scan=typed(lib,'scan',I,V,C.POINTER(Ssid))
    def data(p): return bytes.fromhex('20000000')+p
    def eth(i): return AP+MAC+bytes.fromhex('0800')+bytes([i])*46
    def head(channel): return lambda frame,offset,n: frame is not None and not offset and n==64 and frame[5]&15==channel
    def body(channel): return lambda frame,offset,n: frame is not None and offset==64 and frame[5]&15==channel
    recover=['read error','abort','terminate']; renak=recover+['nak']
    def associated():
        card=Card(); boot(card,0); ssid=Ssid(len(SSID)); ssid.bytes[:len(SSID)]=SSID
        assert join(ctx,C.byref(Join(ssid,array(AP),0,None,0)))==0; card.notify(0)
        assert service(ctx)==0 and phase(ctx)==3; return card
    def step(card):
        n=len(card.buslog); r=service(ctx); return r,card.buslog[n:]
    cases=[]
    card=associated()
    # Header read failed after the card sent its 64 bytes: nothing is read until NAKHANDLED, then the frame comes again.
    card.fail_f2.append((head(2),True,-1)); card.enqueue(2,data(eth(1))); card.enqueue(2,data(eth(2))); old=len(card.received)
    assert step(card)==(0,renak) and card.received[old:]==[] and phase(ctx)==3
    assert step(card)==(0,[]) and card.received[old:]==[eth(1),eth(2)] and not card.queue and phase(ctx)==3
    cases.append('data frame header read error after 64 bytes: F2 abort, frame terminated, NAK; nothing read until NAKHANDLED, then both frames delivered once')
    card.fail_f2.append((head(2),False,-1)); card.enqueue(2,data(eth(3))); old=len(card.received)
    assert step(card)==(0,renak) and card.received[old:]==[]
    assert step(card)==(0,[]) and card.received[old:]==[eth(3)] and not card.queue
    cases.append('header read error before any data moved: same steps, the untouched frame delivered once')
    # A data frame body is not asked for again (upstream RETRYCHAN covers events only): it is dropped.
    card.fail_f2.append((body(2),False,-1)); card.enqueue(2,data(eth(4))); card.enqueue(2,data(eth(5))); old=len(card.received)
    assert step(card)==(0,recover) and card.received[old:]==[eth(5)] and not card.queue and phase(ctx)==3
    cases.append('data frame body read error: F2 abort and terminate without NAK, frame dropped, next frame delivered')
    # A superframe is not asked for again either (brcmf_sdio_rxglom()).
    frames=[header(2,data(p)) for p in (eth(6),eth(7))]; lengths=[12+len(frames[0]),len(frames[1])]
    card.enqueue(0x83,struct.pack('<HH',*lengths)); card.queue.append(header(3,b''.join(frames),limit=(card.txseq+16)&255))
    card.enqueue(2,data(eth(8))); old=len(card.received)
    card.fail_f2.append((lambda frame,offset,n: frame is not None and frame[5]==3 and n==512,True,-1))
    assert step(card)==(0,recover) and card.received[old:]==[eth(8)] and not card.queue and phase(ctx)==3
    cases.append('glom superframe read error: F2 abort and terminate without NAK, superframe dropped, next frame delivered')
    # An event body is asked for again, then acted on.
    card.fail_f2.append((body(1),True,-1)); card.notify(12,reason=8); links=len(card.links)
    assert step(card)==(0,renak) and card.links[links:]==[] and phase(ctx)==3
    assert step(card)==(0,[]) and card.links[links:]==[(0,AP,0,8)] and phase(ctx)==1 and not card.queue
    cases.append('event body read error: NAK, the disassociation event read again and acted on')
    # A control reply body during a command: NAKHANDLED arrives inside the command wait and the command completes.
    # The 2.4 GHz scan asks for the valid channels; this 20-channel reply is 112 bytes, so it has a body read.
    bands=typed(lib,'scan_bands',I,V,C.POINTER(Ssid),U)
    card.valid_reply=struct.pack('<I',20)+b''.join(struct.pack('<I',c) for c in [*range(1,14),36,40,44,48,149,153,157])
    card.fail_f2.append((body(0),True,-1)); n=len(card.buslog); requests=len(card.scan_requests)
    valid=card.commands.count((217,0))
    assert bands(ctx,None,1)==0 and card.buslog[n:]==renak and card.commands.count((217,0))==valid+1
    assert len(card.scan_requests)==requests+1 and not card.fail_f2 and len(card.scan_requests[-1]['chanspecs'])==13
    card.scan_complete(); assert service(ctx)==0 and card.scans[-1]==0 and phase(ctx)==1
    cases.append('control reply body read error inside a command: NAK, the valid channel reply read again once, the 13-channel 2.4 GHz scan submitted and completed')
    if card.error: raise card.error
    stop(ctx,0)
    # The dongle never reports the NAK handled: the bus is treated as lost 1000 ms after the NAK.
    card=associated(); card.nak_ignored=True; card.fail_f2.append((head(2),True,-1)); card.enqueue(2,data(eth(9)))
    assert step(card)==(0,renak)
    card.ms=card.nak_ms+999; assert service(ctx)==0 and phase(ctx)==3
    card.ms=card.nak_ms+1000; assert service(ctx)==-8 and phase(ctx)==4 and card.faults[-1][0]==-8
    stop(ctx,0); assert not card.enabled
    cases.append('no NAKHANDLED: still waiting at 999 ms, at 1000 ms the adapter fails with a timeout')
    # Eight read errors in a row: seven recoveries, then the I/O error stops the adapter.
    card=associated(); card.enqueue(2,data(eth(10))); card.fail_f2.extend([(head(2),True,-1)]*8)
    assert [service(ctx) for _ in range(8)]==[0]*7+[-1] and card.buslog.count('nak')==7 and card.buslog.count('abort')==7
    assert phase(ctx)==4 and card.faults[-1][0]==-1
    stop(ctx,0); assert not card.enabled
    cases.append('eight consecutive F2 read errors: seven aborted and asked for again, then the adapter fails with the I/O error')
    # A removed device is not recovered.
    card=associated(); card.enqueue(2,data(eth(11))); card.fail_f2.append((head(2),False,-9))
    assert step(card)==(-9,['read error']) and phase(ctx)==4 and card.faults[-1][0]==-9
    stop(ctx,0)
    cases.append('F2 read reports the device removed: no abort, terminate or NAK, the adapter stops')
    if card.error: raise card.error
    return cases


def test_tx_io_errors(lib,ctx,boot,stop,service):
    """F2 write I/O errors as brcmf_sdio_txfail(): F2 abort, write frame terminated; a control frame is written again."""
    phase=typed(lib,'phase',U,V); join=typed(lib,'join',I,V,C.POINTER(Join)); scan=typed(lib,'scan',I,V,C.POINTER(Ssid))
    tx=typed(lib,'send_ethernet',I,V,P,U)
    def out(i): return AP+MAC+bytes.fromhex('0800')+bytes([i])*46
    def send(i): return tx(ctx,array(out(i)),len(out(i)))
    def chan(channel): return lambda msg: msg[5]&15==channel
    recover=['write error','abort','terminate write']
    def associated():
        card=Card(); boot(card,0); ssid=Ssid(len(SSID)); ssid.bytes[:len(SSID)]=SSID
        assert join(ctx,C.byref(Join(ssid,array(AP),0,None,0)))==0; card.notify(0)
        assert service(ctx)==0 and phase(ctx)==3; return card
    def attempt(card,call):
        # Result, the recovery steps logged, and the write frame byte count registers read (two per poll).
        n,reads=len(card.buslog),card.wframe_reads; r=call()
        if card.error: raise card.error
        return r,card.buslog[n:],card.wframe_reads-reads
    cases=[]
    card=associated()
    # A data frame is not written again (brcmf_sdio_txpkt()): its send fails and the sequence number stays.
    card.fail_tx.append((chan(2),False,-1)); seq=card.txseq; sent=len(card.net)
    assert attempt(card,lambda: send(1))==(-1,recover,2) and card.net[sent:]==[] and card.txseq==seq and phase(ctx)==3
    assert send(2)==0 and card.net[sent:]==[out(2)] and card.txseq==(seq+1)&255 and not card.links[1:]
    cases.append('data frame write error: F2 abort, write frame terminated, write frame count read once; the send fails, the adapter stays associated and the next frame goes out with the same sequence number')
    # A control frame is written again with the same sequence number (brcmf_sdio_tx_ctrlframe()).
    card.fail_tx.append((chan(0),False,-1)); before=card.commands.count((49,2)); requests=len(card.scan_requests)
    assert attempt(card,lambda: scan(ctx,None))==(0,recover,2)
    assert card.commands.count((49,2))==before+1 and len(card.scan_requests)==requests+1 and not card.fail_tx
    card.scan_complete(); assert service(ctx)==0 and card.scans[-1]==0 and phase(ctx)==3
    cases.append('control frame write error: F2 abort and terminate, the command frame written again with the same sequence number, the card runs it once and the scan completes')
    card.fail_tx.extend([(chan(0),False,-1)]*3); before=len(card.commands); seq=card.txseq; scans=len(card.scans)
    assert attempt(card,lambda: scan(ctx,None))==(-1,recover*3,6)
    assert len(card.commands)==before and card.txseq==seq and len(card.scans)==scans and phase(ctx)==3
    assert scan(ctx,None)==0; card.scan_complete(); assert service(ctx)==0 and card.scans[-1]==0 and len(card.scans)==scans+1
    cases.append('control frame write error three times: three aborts, then the command fails with the I/O error; the card never saw it, the adapter stays associated and the next scan works')
    # The card took the frame although the host saw an error: it runs the command twice and the late reply is dropped.
    card.fail_tx.append((chan(0),True,-1)); before=card.commands.count((49,2)); escans=card.commands.count(('escan',263))
    assert attempt(card,lambda: scan(ctx,None))==(0,recover,2)
    assert card.commands.count((49,2))==before+2 and card.commands.count(('escan',263))==escans+1 and not card.repeat
    card.scan_complete(); assert service(ctx)==0 and card.scans[-1]==0 and not card.queue and phase(ctx)==3
    cases.append('control frame taken by the card despite the write error: the command runs twice, the second reply is ignored and the next command gets its own reply')
    # The write frame count never reaches zero: read three times as upstream, then the host goes on.
    card.wframe_stuck=True; card.fail_tx.append((chan(2),False,-1))
    assert attempt(card,lambda: send(3))==(-1,recover,6) and phase(ctx)==3
    card.wframe_stuck=False; card.wleft=0; assert send(4)==0 and card.net[-1]==out(4)
    cases.append('write frame count still not zero after three reads: the send fails as upstream and the adapter goes on')
    # A good write starts the count of consecutive errors again.
    card.fail_tx.extend([(chan(2),False,-1)]*7)
    assert [send(5) for _ in range(7)]==[-1]*7 and phase(ctx)==3 and send(6)==0
    card.fail_tx.append((chan(2),False,-1)); assert attempt(card,lambda: send(7))==(-1,recover,2) and phase(ctx)==3
    cases.append('seven write errors in a row, then a good write: the next error is still recovered')
    if card.error: raise card.error
    stop(ctx,0)
    # Eight write errors in a row: seven recoveries, then the I/O error stops the adapter.
    card=associated(); card.fail_tx.extend([(chan(2),False,-1)]*8)
    assert [send(8) for _ in range(7)]==[-1]*7 and phase(ctx)==3 and card.buslog.count('abort')==7
    assert attempt(card,lambda: send(8))==(-1,['write error'],0) and phase(ctx)==4 and card.faults[-1][0]==-1
    stop(ctx,0); assert not card.enabled
    cases.append('eight consecutive F2 write errors: seven aborted and terminated, then the adapter fails with the I/O error')
    # A removed device is not recovered.
    card=associated(); card.fail_tx.append((chan(2),False,-9))
    assert attempt(card,lambda: send(9))==(-9,['write error'],0) and phase(ctx)==4 and card.faults[-1][0]==-9
    stop(ctx,0)
    cases.append('F2 write reports the device removed: no abort or terminate, the adapter stops')
    # When the write frame cannot be terminated the bus is treated as lost.
    card=associated(); card.fail_tx.append((chan(2),False,-1)); card.fail_f1=(0x1000d,1)
    assert attempt(card,lambda: send(10))==(-1,['write error','abort'],0) and phase(ctx)==4 and card.faults[-1][0]==-1
    card.fail_f1=None; stop(ctx,0)
    cases.append('write frame terminate itself fails: the adapter stops with the I/O error')
    if card.error: raise card.error
    return cases


def test_scan_bands(lib,ctx,boot,stop,service):
    scan=typed(lib,'scan_bands',I,V,C.POINTER(Ssid),U)
    mode=typed(lib,'scan_mode',I,V,C.POINTER(Ssid),U,I)
    target=Ssid(len(SSID)); target.bytes[:len(SSID)]=SSID
    card=Card(); boot(card,0)

    # The ERP request must restrict the on-wire firmware scan, *and* results returned to NDIS.
    erp_legal=list(card.valid_channels)
    assert scan(ctx,C.byref(target),1)==0 and scan(ctx,None,2)==-7
    erp=card.scan_requests[-1]
    assert erp['chanspecs']==(0x1001,0x1006,0x100b) and erp['ssid']==SSID
    assert bytes(erp['bytes'][78:80])==bytes(2) and erp['bytes'][80:84]==struct.pack('<I',len(SSID))
    card.scan_bss(0xd024,36)                           # 5180 MHz in an ERP scan
    card.scan_bss(0xd024,6)                            # Conflicting band / reported control channel
    card.scan_bss(0x100d,13)                           # Same band, absent from legal-channel list
    card.scan_bss(0x1001,1,b'other')                   # Wrong target despite a valid channel
    card.scan_bss(0x1001,1,sync_id=erp['sync_id']-1)   # Prior scan ID, in-band
    card.scan_bss(0x1006,6)
    card.scan_complete(erp['sync_id']-1); card.notify(69,0)
    assert service(ctx)==0 and not card.scans
    erp_reported=[b[2] for b in card.bss]; assert erp_reported==[6]
    card.scan_complete(); assert service(ctx)==0 and card.scans==[0]

    # A regulatory change between scans must be respected even if the same firmware stays up.
    card.valid_channels=[1,36,149,36]; ofdm_legal=list(card.valid_channels); start=len(card.bss)
    assert scan(ctx,None,2)==0
    ofdm=card.scan_requests[-1]; assert ofdm['chanspecs']==(0xd024,0xd095) and not ofdm['ssid']
    card.scan_complete(erp['sync_id']); card.scan_bss(0x1001,1)
    card.scan_bss(0xd02c,44); card.scan_bss(0xd095,149,sync_id=erp['sync_id'])
    card.scan_bss(0xe02a)                              # 80 MHz BSS with primary 36
    card.scan_bss(0xd095,149); card.scan_complete()
    assert service(ctx)==0 and card.scans==[0,0]
    ofdm_reported=[b[2] for b in card.bss[start:]]; assert ofdm_reported==[36,149]
    assert card.commands.count((217,0))==2 and card.commands.count((1,0))==1

    # ANY, no PHY entry and the ERP+OFDM union all represent both bands on this radio.
    assert scan(ctx,None,3)==0 and card.scan_requests[-1]['chanspecs']==()
    card.scan_bss(0x1001,1); card.scan_bss(0xd024,36); card.scan_complete()
    assert service(ctx)==0 and [b[2] for b in card.bss][-2:]==[1,36]
    assert mode(ctx,C.byref(target),2,1)==0
    passive=card.scan_requests[-1]
    assert passive['passive_scan']==1 and passive['bytes'][51]==1 and passive['chanspecs']==(0xd024,0xd095)
    assert passive['ssid']==SSID; start=len(card.bss)
    card.scan_bss(0x1001,1); card.scan_bss(0xd024,36); card.scan_complete()
    assert service(ctx)==0 and [b[2] for b in card.bss[start:]]==[36]
    before=len(card.scan_requests); card.refused_cmd=49
    assert mode(ctx,None,1,0)==-10 and card.passive_scan==1 and len(card.scan_requests)==before
    card.refused_cmd=None; assert mode(ctx,None,1,0)==0
    active=card.scan_requests[-1]
    assert active['passive_scan']==0 and active['bytes'][51]==0 and active['chanspecs']==(0x1001,)
    card.scan_complete(); assert service(ctx)==0
    sent=len(card.scan_requests)
    for invalid in (-1,2): assert mode(ctx,None,2,invalid)==-3
    card.refused_cmd=49; assert mode(ctx,None,3,1)==-10; card.refused_cmd=None
    for bands in (0,4,7): assert scan(ctx,None,bands)==-3
    card.valid_channels=[36,149]; assert scan(ctx,None,1)==-6
    card.valid_channels=[]; assert scan(ctx,None,2)==-6
    card.refused_cmd=217; assert scan(ctx,None,1)==-10
    card.refused_cmd=49; assert scan(ctx,None,3)==-10; card.refused_cmd=None
    for raw in (b'',struct.pack('<I',65),struct.pack('<II',2,6),struct.pack('<II',1,0),struct.pack('<II',1,256)):
        card.valid_reply=raw; assert scan(ctx,None,1)==-2
    assert len(card.scan_requests)==sent and not card.error
    card.valid_reply=None; card.valid_channels=[6]; assert scan(ctx,None,1)==0
    assert card.scan_requests[-1]['chanspecs']==(0x1006,); card.scan_complete(); assert service(ctx)==0
    stop(ctx,0)

    older=Card(); boot(older,0)
    older.refused_cmd=1; assert scan(ctx,None,1)==-10; older.refused_cmd=None
    older.version_reply=b''; assert scan(ctx,None,1)==-2; older.version_reply=None
    older.ioctl_version=3; assert scan(ctx,None,1)==-6 and not older.scan_requests
    older.ioctl_version=1; older.valid_channels=[6,36]
    for mask,encoded,primary in ((1,0x2b06,6),(2,0x1b24,36)):
        assert scan(ctx,None,mask)==0 and older.scan_requests[-1]['chanspecs']==(encoded,)
        older.scan_bss(encoded); older.scan_complete(); assert service(ctx)==0 and older.bss[-1][2]==primary
    assert not older.error; stop(ctx,0)
    return {'mode':'actual C firmware request bytes and asynchronous BSS callbacks on the SDIO card model',
            'mode_transition':{'passive_5g':{'ioctl_49':passive['passive_scan'],'escan_scan_type':passive['bytes'][51],'request_hex':passive['bytes'].hex()},
                               'active_2g':{'ioctl_49':active['passive_scan'],'escan_scan_type':active['bytes'][51],'request_hex':active['bytes'].hex()},
                               'failed_change':'SET 49 rejected in either direction, no escan request submitted'},
            'ioctl_version':2,'valid_channels_query':217,'2g_directed':{'legal_input':erp_legal,
            'request_hex':erp['bytes'].hex(),'submitted_20mhz':[hex(s) for s in erp['chanspecs']],'reported_primary_channels':erp_reported},
            '5g_wildcard':{'legal_input':ofdm_legal,'request_hex':ofdm['bytes'].hex(),'submitted_20mhz':[hex(s) for s in ofdm['chanspecs']],'reported_primary_channels':ofdm_reported},
            'both_bands':'firmware regulatory default, returned channels 1 and 36','legacy_ioctl_v1_chanspecs':['0x2b06','0x1b24'],
            'filtered':'wrong band including 5180 MHz on ERP, conflicting BSS fields, absent legal channel, wrong directed SSID, stale sync ID and untagged restricted completion',
            'negative_cases':'invalid masks, empty intersection, rejected/malformed lists and unsupported firmware ABI did not submit escan'}


def run():
    (OUT/'evidence').mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='model-',dir=OUT) as tmp:
        so=Path(tmp)/'fullmac.so'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-O2','-fPIC','-shared',*[HERE/(s+'.c') for s in ('wire','chip','fullmac')],'-o',so],check=True)
        lib=C.CDLL(str(so)); size=typed(lib,'fullmac_bytes',U)(); start=typed(lib,'start',I,V,C.POINTER(Bus),C.POINTER(Callbacks),C.POINTER(Firmware),P)
        service=typed(lib,'service',I,V); stop=typed(lib,'stop',None,V,I); scan=typed(lib,'scan',I,V,C.POINTER(Ssid)); join=typed(lib,'join',I,V,C.POINTER(Join))
        setkey=typed(lib,'set_key',I,V,C.POINTER(Key)); port=typed(lib,'set_port',I,V,I); tx=typed(lib,'send_ethernet',I,V,P,U); disconnect=typed(lib,'disconnect',I,V)
        assoc=typed(lib,'assoc_ies',I,V,P,U,C.POINTER(U),P,U,C.POINTER(U)); phase=typed(lib,'phase',U,V)
        code=(STOCK/'fw_bcmdhd.bin').read_bytes(); nvram=(STOCK/'nvram-reference.bin').read_bytes(); patched=nvram.replace(b'00:90:4c:16:70:01',MAC.hex(':').encode()); assert patched!=nvram
        fw=Firmware(array(code),array(patched),len(code),len(patched)); ctx=C.create_string_buffer(size)
        def boot(card,expected):
            b,cb=card.interfaces(); result=start(ctx,C.byref(b),C.byref(cb),C.byref(fw),array(MAC));
            if card.error: raise card.error
            assert result==expected, (result,card.faults,card.commands)
        card=Card(); boot(card,0)
        assert card.ram[:len(code)]==code and not any(card.ram[len(code):(len(code)+3)&~3]) and card.ram[-len(patched):]==patched
        assert card.reg[0]==int.from_bytes(code[:4],'little') and card.mac==MAC
        assert card.mask[69//8]&(1<<(69%8)) and phase(ctx)==1
        directed=Ssid(len(SSID)); directed.bytes[:len(SSID)]=SSID
        assert scan(ctx,C.byref(directed))==0 and scan(ctx,None)==-7 and not card.scans
        card.scan_report(); assert service(ctx)==0 and card.scans==[0] and card.bss==[(SSID,AP,36,-55,0x411,100,BSS_IE,0)]
        j=Join(directed,array(AP),1,array(RSN),len(RSN)); assert join(ctx,C.byref(j))==0 and phase(ctx)==2 and not card.links
        card.notify(16,flags=1); assert service(ctx)==0 and phase(ctx)==2
        card.notify(0); assert service(ctx)==0 and card.links==[(1,AP,0,0)]
        a,b=(Byte*512)(),(Byte*512)(); an,bn=U(),U(); assert assoc(ctx,a,512,C.byref(an),b,512,C.byref(bn))==0
        assert bytes(a[:an.value])==card.assoc_request and bytes(b[:bn.value])==card.assoc_response
        frames=typed(lib,'assoc_frames',I,V,P,U,C.POINTER(U),P,U,C.POINTER(U),C.POINTER(U)); flag=U()
        for reassoc in (False,True):
            card.reassoc=reassoc; assert frames(ctx,a,512,C.byref(an),b,512,C.byref(bn),C.byref(flag))==0
            assert flag.value==int(reassoc) and bytes(a[:an.value])==card.fixed_req+(card.old_ap if reassoc else b'')+card.assoc_request
            assert bytes(b[:bn.value])==card.fixed_resp+card.assoc_response
        for p,want in [(ordinary(),-9),(eapol(),0)]: assert tx(ctx,array(p),len(p))==want
        card.enqueue(2,bytes.fromhex('20000000')+ordinary()); card.enqueue(2,bytes.fromhex('20000000')+eapol()); assert service(ctx)==0 and card.received==[eapol()]
        for pairwise in (1,0):
            k=Key(0 if pairwise else 1,pairwise,0,array(AP),array(card.keybytes),array(card.pn),1); assert setkey(ctx,C.byref(k))==0
            key=card.keys[-1]; assert len(key)==164 and key[8:24]==card.keybytes and int.from_bytes(key[112:116],'little')==4
            assert key[140:144]+key[144:146]==card.pn[2:]+card.pn[:2] and (key[156:162]==AP)==bool(pairwise)
            k.remove=1; assert setkey(ctx,C.byref(k))==0 and not any(card.keys[-1][8:24])
        assert card.flags=={'allmulti':bytes.fromhex('01000000'),'rx_unencrypted_eapol':bytes([1]),'wsec_restrict':bytes([1])}
        card.air_frame(eapol(),False); assert service(ctx)==0 and card.received[-1]==eapol()
        assert port(ctx,1)==0 and tx(ctx,array(ordinary()),len(ordinary()))==0 and card.net==[eapol(),ordinary()]
        old=len(card.received); card.air_frame(ordinary(),False)
        groups=[bytes.fromhex(dest)+MAC+bytes.fromhex('86dd')+bytes(40) for dest in ('3333ff000001','3333000000fb')]
        for group in groups: card.air_frame(group,True)
        assert service(ctx)==0 and card.received[old:]==groups
        card.enqueue(2,bytes.fromhex('20000000')+ordinary()); assert service(ctx)==0 and card.received[-1]==ordinary()
        # Header-only window notification, then a two-packet SDPCM glom superframe.
        def window(limit):
            card.queue.append(header(2,b'',limit=limit)); card.reg[card.SD+0x20]=0x40; assert service(ctx)==0
        window(card.txseq); assert tx(ctx,array(ordinary()),len(ordinary()))==-11
        window((card.txseq+6)&255); frames=[header(2,bytes.fromhex('20000000')+p) for p in (ordinary(),eapol())]
        lengths=[12+len(frames[0]),len(frames[1])]; card.enqueue(0x83,struct.pack('<HH',*lengths)); card.queue.append(header(3,b''.join(frames),limit=(card.txseq+6)&255))
        assert service(ctx)==0 and card.received[-2:]==[ordinary(),eapol()]
        assert disconnect(ctx)==0 and phase(ctx)==1
        j.ies=None; j.ie_size=0; assert join(ctx,C.byref(j))==0 and card.wpaie==RSN
        card.notify(0,3); assert service(ctx)==0 and phase(ctx)==1
        j.security=0; j.ies=None; j.ie_size=0; assert join(ctx,C.byref(j))==0; card.notify(0,3,reason=7); assert service(ctx)==0 and card.links[-1]==(0,AP,3,7)
        assert join(ctx,C.byref(j))==0; card.notify(0); assert service(ctx)==0 and tx(ctx,array(ordinary()),len(ordinary()))==0
        assert card.flags['wsec_restrict']==bytes([0]) and card.flags['rx_unencrypted_eapol']==bytes([0])
        old=len(card.received); card.air_frame(ordinary(),False); assert service(ctx)==0 and card.received[old:]==[ordinary()]
        card.notify(12,reason=8); assert service(ctx)==0 and card.links[-1]==(0,AP,0,8)
        card.bad_flag='wsec_restrict'; before=card.commands.count((26,2)); assert join(ctx,C.byref(j))==-4 and card.commands.count((26,2))==before
        card.bad_flag=None
        assert scan(ctx,None)==0; card.ms+=31000; assert service(ctx)==0 and card.scans[-1]==-8
        card.drop=True; assert scan(ctx,None)==-8 and phase(ctx)==4 and card.faults[-1][0]==-8
        stop(ctx,0); assert not card.enabled and phase(ctx)==0
        bad=Card(); bad.cis[0x1002]=0xdf; boot(bad,-4); assert not bad.enabled
        bad=Card(); bad.ready_ver=3; boot(bad,-6); assert not bad.enabled
        bad=Card(); bad.corrupt=True; boot(bad,-4); assert not bad.enabled
        bad=Card(); bad.short_flag='allmulti'; boot(bad,-2); assert not bad.enabled
        bad=Card(); boot(bad,0); j.security=1
        for option in ('rx_unencrypted_eapol','wsec_restrict'):
            for mode,expected in [('refused_flag',-10),('short_flag',-2),('bad_flag',-4)]:
                setattr(bad,mode,option)
                assert join(ctx,C.byref(j))==expected and phase(ctx)==1 and (26,2) not in bad.commands
                setattr(bad,mode,None)
        if bad.error: raise bad.error
        stop(ctx,0); assert not bad.enabled
        bad=Card(); boot(bad,0); count=bad.d52+bad.d53; stop(ctx,1); assert count==bad.d52+bad.d53 and phase(ctx)==0
        if card.error: raise card.error
        startup_results=test_sdio_startup(boot,stop,ctx); ready_results=test_ready(lib)
        band_results=test_scan_bands(lib,ctx,boot,stop,service)
        recovery_results=test_rx_recovery(lib,ctx,boot,stop,service)
        io_error_results=test_rx_io_errors(lib,ctx,boot,stop,service)
        tx_error_results=test_tx_io_errors(lib,ctx,boot,stop,service)
        sources={name:hashlib.sha256((HERE/name).read_bytes()).hexdigest()
                 for name in ('wire.c','wire.h','chip.c','chip.h','fullmac.c','fullmac.h')}
        # A host-only development run can precede the ARM build. Attach a pin only for matching tested sources.
        matching_arm=None; build=OUT/'evidence/driver-build.json'; archive=OUT/'backend/MochaFullmac.lib'
        if build.is_file() and archive.is_file():
            receipt=json.loads(build.read_text()); digest=hashlib.sha256(archive.read_bytes()).hexdigest()
            if digest==receipt.get('backend_library',{}).get('sha256') and all(receipt.get('backend_inputs_sha256',{}).get(k)==v for k,v in sources.items()):
                matching_arm=digest
        return {'mode':'host C through ctypes with synthetic SDIO card, firmware replies and Windows endpoint callbacks',
                'portable_sources_sha256':sources,'matching_arm_library_sha256':matching_arm,'model_script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                'sdio_startup_regression':startup_results,'cccr_ready_regression':ready_results,'scan_band_regression':band_results,'rx_recovery_regression':recovery_results,'rx_io_error_regression':io_error_results,'tx_io_error_regression':tx_error_results,
                'real_device_or_windows_execution':False,'firmware_sha256':hashlib.sha256(code).hexdigest(),'firmware_bytes_written_and_read_back':len(code),
                'synthetic_unit_nvram_bytes_read_back':len(patched),'model_cmd52':card.d52,'model_cmd53':card.d53,
                'checks':['CIS inherited and mismatch','EROM, CR4, bank-sized TCM, original firmware and calibration exact readback','corrupt firmware readback rejected',
                          'wrong mailbox version rejected','directed and wildcard scan with asynchronous real-layout v109 BSS/IEs, timeout','firmware-confirmed association and rejection',
                          'OEM association/reassociation request and response fixed bytes and IEs','80 MHz primary channel, credit exhaustion/release and glom RX','selected WPA2-PSK/CCMP without optional request IEs','WPA2 host-controlled port, EAPOL and ordinary Ethernet in both directions',
                          'OEM allmulti LE32, wsec_restrict and rx_unencrypted_eapol byte set/get/readback; firmware refusal, short reply or mismatch prevent association','model forwards IPv6 ND/mDNS-destination multicast, open plaintext and pre-key EAPOL','pairwise/group CCMP install/delete with RX PN','open station, disassociation, command timeout, orderly halt and surprise removal']}

if __name__=='__main__':
    report=run(); (OUT/'evidence/model.json').write_text(json.dumps(report,indent=2)+'\n'); print(json.dumps(report,indent=2))
