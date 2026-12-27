"""Ordinary, single-threaded WDM/NDIS edges for the two fixed release images."""
from collections import Counter
import ctypes
import mmap
import struct
from uuid import UUID
import unicorn as uc
from unicorn import arm_const as arm
from inputs import eq, need, digest
from machine import Machine, F2_ID, PARENT, PARENT_KEY, REG
from sd_bus import Card, ST, PKT
from caller import hx, signed

SHARED, SHARED_SIZE = 0x10000000, 0x800000
CC, SDIO = 0x18000000, 0x18002000
IFACE = r'\??\MochaReplay#SD#F2'
WATCH = '''mw_win_open sibling mw_sd_open mw_win_close mw_sd_close enable extended call complete StaCallbacks StaTransmit StaReceive mw_send_ethernet mw_service mw_f2_transfer mw_sd_extended mw_encode_sdpcm mw_decode_sdpcm StaStatus fault_event'''.split()


class LocalSD(Card):
    """F1 SDK lower IRPs use the original Card kernel model; add just window/IRQ registers."""
    def __init__(self,m):
        super().__init__(m); self.function=1; self.block=64; self.window_bytes=[0]*3; self.irq=0; self.ops=[]

    @property
    def window(self): return int.from_bytes(bytes([0,*self.window_bytes]),'little')

    def submit(self,p):
        m=self.m; k=self.k
        if m.f(p,PKT,'RequestFunction')!=k['SDRF_DEVICE_COMMAND']: return super().submit(p)
        need(self.initialized,'F1 submitted command before initialization')
        arg=m.f(p,PKT,'Parameters.DeviceCommand.Argument'); d=p+k[PKT+'.Parameters.DeviceCommand.CmdDesc']; fn=(arg>>28)&7; addr=(arg>>9)&0x1ffff; wr=bool(arg>>31)
        cmd=m.f(d,'SDCMD_DESCRIPTOR','Cmd',1); size=m.f(p,PKT,'Parameters.DeviceCommand.Length'); mdl=m.f(p,PKT,'Parameters.DeviceCommand.Mdl')
        eq((fn,m.f(d,'SDCMD_DESCRIPTOR','CmdClass'),m.f(d,'SDCMD_DESCRIPTOR','ResponseType'),m.f(d,'SDCMD_DESCRIPTOR','TransferDirection')),(1,k['SDCC_STANDARD'],k['SDRT_5'],k['SDTD_WRITE' if wr else 'SDTD_READ']),'F1 local command')
        if cmd==k['SDCMD_IO_RW_DIRECT']:
            eq((wr,size,mdl,m.f(d,'SDCMD_DESCRIPTOR','TransferType'),arg&0x0c000100),(True,0,0,k['SDTT_CMD_ONLY'],0),'F1 CMD52 window write')
            need(0<=addr-0x1000a<3,'window byte'); self.window_bytes[addr-0x1000a]=arg&255; self.count['cmd52']+=1
            self.ops.append({'cmd':52,'addr':hex(addr),'data':arg&255})
        else:
            eq((cmd,bool(arg&0x08000000),bool(arg&0x04000000),arg&511,size,m.f(d,'SDCMD_DESCRIPTOR','TransferType')),(k['SDCMD_IO_RW_EXTENDED'],False,True,4,4,k['SDTT_SINGLE_BLOCK']),'F1 register CMD53')
            eq(self.window+(addr&0x7fff),SDIO+0x20,'interrupt status register'); eq(addr>>15,1,'backplane access'); buf,n,built=m.mdls[mdl]; eq((n,built),(4,True),'F1 register MDL')
            if wr:
                v=m.get(buf); eq(v,self.irq,'W1C interrupt acknowledge'); self.irq &= ~v
            else: v=self.irq; m.put(buf,v)
            self.count['cmd53']+=1; self.ops.append({'cmd':53,'reg':hex(SDIO+0x20),'write':wr,'value':v})
        m.pf(p,PKT,'ResponseData',0); m.pf(p,PKT,'ResponseLength',2,1); return 0,size


class F1:
    read=Machine.read; write=Machine.write; get=Machine.get; put=Machine.put; f=Machine.f; pf=Machine.pf
    arg=Machine.arg; signed=Machine.signed; code_unchanged=Machine.code_unchanged

    def __init__(self,original,work,images,k,d,f2):
        self.a=k; self.d=d; self.f2=f2; self.base=images['f1'].OPTIONAL_HEADER.ImageBase
        self.old=original(work/'MochaWlan.sys',work/'MochaWlan.map',d); self.u=self.old.u
        # Keep independent image/loader address spaces (same preferred base), one actual
        # backing region for all caller-owned kernel data, including its active stack.
        self.shared=mmap.mmap(-1,SHARED_SIZE); addr=ctypes.addressof(ctypes.c_char.from_buffer(self.shared))
        self.u.mem_unmap(SHARED,SHARED_SIZE)
        for cpu in (self.u,f2.u): cpu.mem_map_ptr(SHARED,SHARED_SIZE,uc.UC_PROT_READ|uc.UC_PROT_WRITE,addr)
        self.u.mem_protect(SHARED+0x1000,0x2000,uc.UC_PROT_READ|uc.UC_PROT_EXEC)
        self.write(self.old.ret,b'\x70\x47'); self.code_ranges=[]; self.total=0; self.entries=Counter(); self.trace=[]
        for sec in images['f1'].sections:
            size=max(sec.Misc_VirtualSize,sec.SizeOfRawData); lo=self.base+sec.VirtualAddress
            perm=uc.UC_PROT_READ
            if sec.Characteristics&0x20000000:
                perm|=uc.UC_PROT_EXEC; self.code_ranges.append((lo,lo+size,digest(self.read(lo,size))))
                self.u.hook_add(uc.UC_HOOK_CODE,self.observe,begin=lo,end=lo+size-1)
            if sec.Characteristics&0x80000000: perm|=uc.UC_PROT_WRITE
            self.u.mem_protect(lo,(size+4095)&~4095,perm)
        self.returns=[]; self.pending_returns=[]; self.watch={self.old.sym[n]&~1:n for n in WATCH}; eq(len(self.watch),len(WATCH),'distinct map entries')
        self.traps={}; self.ptrs={}; self.imports=Counter(); self.err=None
        self.u.hook_add(uc.UC_HOOK_CODE,self.ddi_entry,begin=self.old.trap,end=self.old.trap+0xfff)
        for name,iat in self.old.ndis.items(): self.put(iat,self.stub(name))
        self.pdo,self.lower,self.peer=(self.alloc(k['DEVICE_OBJECT']) for _ in range(3)); self.file=self.alloc(64); self.thread=self.alloc(64)
        self.pf(self.lower,'DEVICE_OBJECT','StackSize',2,1); self.pf(self.peer,'DEVICE_OBJECT','StackSize',3,1)
        self.references=self.sd_refs=self.file_refs=0; self.saved_completion=None; self.observed_completion=0; self.fail=None; self.ms=0
        self.pool={}; self.mdls={}; self.irps={}; self.nbls={}; self.frames=[]; self.nbdata={}; self.requests=[]; self.directory=[]; self.pending_upper=None
        self.card=LocalSD(self); self.phase='open'; self.own_parent=PARENT
        self.handle=self.alloc(32); self.rxpool=self.alloc(32); self.budget_completions=Counter()
        self.cross=None; self.builder=None
        cb=f2.cb['F2Control']&~1
        f2.u.hook_add(uc.UC_HOOK_CODE,self.queue_entry,begin=cb,end=cb)
        f2.u.hook_add(uc.UC_HOOK_MEM_WRITE,self.cross_write,begin=SHARED,end=SHARED+SHARED_SIZE-1)

    def inspect_builder(self,pc):
        # Snapshot only; identify a value change by the preceding retired guest
        # instruction. A zero->zero store (e.g. KernelMode) has no such witness.
        x=self.builder
        if x is None: return
        for f,(lo,n) in x['spans'].items():
            v=self.get(lo,n)
            if v!=x['last'].setdefault(f,v):
                need(x['pc'] is not None and self.signed(x['pc']|1),'F1 request value changed outside signed text')
                x['writers'].setdefault(f,set()).add(hx(x['pc']-self.base)); x['last'][f]=v
        x['pc']=pc

    def queue_entry(self,u,pc,size,_):
        m=self.f2; x=self.cross
        need(x is not None,'unassociated internal dispatch'); args=[m.arg(i) for i in range(5)]
        eq(args,x['args'],'arguments at actual F2 registered callback PC'); x['entered']+=1

    def cross_write(self,u,kind,addr,size,value,_):
        m=self.f2; x=self.cross; pc=u.reg_read(arm.UC_ARM_REG_PC)
        need(x is not None and m.signed(pc|1),'shared store must originate in F2 executable code')
        for field,(lo,n) in x['spans'].items():
            if lo<=addr and addr+size<=lo+n:
                x['bytes'][field].update(range(addr-lo,addr-lo+size)); x['writers'][field][hx(pc-m.base)]+=1; return
        raise ValueError('F2 store outside this request’s allowed output fields')

    def alloc(self,n,data=b''):
        p=self.old.alloc(n)
        if data: need(len(data)<=n,'allocator input'); self.write(p,data)
        return p

    def stub(self,n):
        if n not in self.ptrs:
            p=self.old.trap+4*len(self.ptrs); need(p<self.old.trap+4096,'F1 import space'); self.ptrs[n]=p|1; self.traps[p]=n; self.write(p,b'\x70\x47')
        return self.ptrs[n]

    def observe(self,u,pc,size,context):
        self.total+=1
        if self.pending_returns and pc==self.pending_returns[-1][0]: self.record_returns(pc)
        if pc in self.watch:
            name=self.watch[pc]; self.entries[name]+=1; self.trace.append((self.phase,name))
            if name=='call':
                eq((self.arg(0),self.arg(1),self.builder),(self.peer,self.file,None),'F1 call entry device, file and nesting')
                r=self.arg(2); self.builder={'request':r,'spans':{f:(r+self.a['MW_F2_REQUEST.'+f],4) for f in ('size','result')},'pc':None,'last':{},'writers':{}}
            if name in ('mw_win_open','enable','extended','call','complete','StaTransmit','mw_send_ethernet','mw_service','mw_f2_transfer','mw_sd_extended'):
                self.pending_returns.append((u.reg_read(arm.UC_ARM_REG_LR)&~1,u.reg_read(arm.UC_ARM_REG_SP),name))
        self.inspect_builder(pc)

    def record_returns(self,pc):
        sp=self.u.reg_read(arm.UC_ARM_REG_SP)
        while self.pending_returns and self.pending_returns[-1][:2]==(pc,sp):
            _,_,name=self.pending_returns.pop(); self.returns.append(dict(phase=self.phase,function=name,r0=hx(self.arg(0))))

    def invoke(self,n,*args):
        p=self.old.sym[n] if isinstance(n,str) else n; need(self.signed(p|1),'F1 caller outside signed image'); self.err=None
        before=self.total
        try: val=self.old.call(n,*args)
        except Exception:
            if self.err: raise self.err
            raise
        if self.err: raise self.err
        need(self.total>before and self.u.reg_read(arm.UC_ARM_REG_SP)==self.old.stack,'F1 returned on original stack')
        need(not self.saved_completion and not self.pending_upper,'unfinished F1 callback')
        self.record_returns(self.old.ret); eq(self.pending_returns,[],'all observed F1 routines returned')
        return val

    def ddi_entry(self,u,pc,size,context):
        try:
            self.inspect_builder(None); self.record_returns(pc); n=self.traps[pc]; self.imports[n]+=1; v=self.ddi(n)
            if v is not None: u.reg_write(REG[0],v&0xffffffff)
        except Exception as exc: self.err=exc; u.emu_stop()

    def unicode(self,p): return self.read(self.get(p+4),self.get(p,2)).decode('utf-16le')

    def ddi(self,n):
        a=self.arg; k=self.a; d=self.d
        if n=='KeGetCurrentIrql': return 0
        if n=='KeGetCurrentThread': return self.thread
        if n=='IoGetDevicePropertyData':
            eq((a(0),self.read(a(1),20),a(2),a(3),a(4)),(self.pdo,PARENT_KEY,0,0,2*k['MW_PARENT_CHARS']),'F1 parent query')
            raw=(self.own_parent+'\0').encode('utf-16le'); self.write(a(5),raw); self.put(a(6),len(raw)); self.put(a(7),k['DEVPROP_TYPE_STRING']); return 0
        if n=='RtlInitUnicodeString':
            p=a(1); count=0
            while self.get(p+count,2): count+=2; need(count<=512,'expected short fixture name')
            self.write(a(0),struct.pack('<HHI',count,count+2,p)); return 0
        if n=='RtlEqualUnicodeString':
            eq(a(2),1,'case-insensitive parent match'); x,y=self.unicode(a(0)),self.unicode(a(1)); self.directory.append({'parent_compared':[x,y]}); return int(x.casefold()==y.casefold())
        if n=='IoGetDeviceInterfaces':
            guid=str(UUID(bytes_le=self.read(a(0),16))); need(guid==F2_ID and guid in self.f2.interfaces and a(1)==a(2)==0,'enumeration must use the GUID registered by F2 Add')
            raw=(IFACE+'\0\0').encode('utf-16le'); p=self.alloc(len(raw),raw); self.pool[p]=(len(raw),0); self.put(a(3),p); self.directory.append({'enumerated_guid':guid,'link':IFACE}); return 0
        if n=='IoGetDeviceObjectPointer':
            eq((self.unicode(a(0)),a(1)),(IFACE,d['FILE_READ_DATA']),'open exact F2 link'); self.file_refs+=1; self.put(a(2),self.file); self.put(a(3),self.peer); return 0
        if n=='ObfDereferenceObject' and a(0)==self.file:
            eq(self.file_refs,1,'F2 file held by F1'); self.file_refs-=1; return 0
        if n=='IoAllocateIrp' and a(0)==self.f(self.peer,'DEVICE_OBJECT','StackSize',1):
            eq(a(1),0,'upper IRP quota'); p=self.card.irp(a(0)); self.irps[p]['upper']=True; sl=self.irps[p]['stack']
            fields={'IRP':(p,{'RequestorMode':1,'Tail.Overlay.Thread':4}),ST:(sl,{'MajorFunction':1,'FileObject':4,'Parameters.DeviceIoControl.IoControlCode':4,'Parameters.DeviceIoControl.InputBufferLength':4,'Parameters.DeviceIoControl.Type3InputBuffer':4,'CompletionRoutine':4,'Context':4,'Control':1})}
            for typ,(base,fs) in fields.items():
                for f,width in fs.items(): self.builder['spans'][typ+'.'+f]=(base+k[typ+'.'+f],width)
            return p
        if n=='IofCallDriver' and a(0)==self.peer: return self.dispatch(a(1))
        if n=='OS.ReturnToF1':
            lr,p,ev,q=self.pending_upper; eq((a(0),self.card.events[ev]),(k['STATUS_MORE_PROCESSING_REQUIRED'],True),'signed F1 completion returned ownership'); q['f1_completion_return']=hx(a(0)); self.irps[p]['done']=True; self.pending_upper=None; self.budget_completions['upper']+=1
            self.u.reg_write(arm.UC_ARM_REG_PC,lr); return k['STATUS_PENDING']
        if n=='KeWaitForSingleObject' and a(4):
            eq((self.card.events[a(0)],a(1),a(2),a(3),int.from_bytes(self.read(a(4),8),'little',signed=True)),(True,0,k['KernelMode'],0,-500000),'completed upper wait (50 ms slice)')
            self.requests[-1]['wait_saw_signaled_event']=True; return 0
        if n=='IoFreeIrp' and self.irps[a(0)].get('upper'):
            eq(self.requests[-1]['irp'],hx(a(0)),'release exact caller IRP'); need(self.requests[-1]['wait_saw_signaled_event'],'free preceded wait'); self.requests[-1]['irp_freed']=True
        if n=='ExAllocatePoolWithTag':
            need(a(0)==k['NonPagedPoolNx'] and 0<a(1)<=32768 and a(2) in (0x3477634d,0x5374774d),'local bounce/station pool allocation'); p=self.alloc(a(1)); self.pool[p]=(a(1),a(2)); return p
        if n=='ExFreePoolWithTag': eq(self.pool.pop(a(0))[1],a(1),'F1 pool free tag'); return 0
        if n=='IoAllocateMdl':
            need(0<a(1)<=self.pool[a(0)][0] and not(a(2) or a(3) or a(4)),'F1 MDL arguments'); p=self.alloc(48); self.mdls[p]=(a(0),a(1),False); return p
        if n=='MmBuildMdlForNonPagedPool':
            buf,sz,built=self.mdls[a(0)]; eq(built,False,'build F1 MDL once'); self.mdls[a(0)]=(buf,sz,True); return 0
        if n=='IoFreeMdl': need(self.mdls.pop(a(0))[2],'release built F1 MDL'); return 0
        if n=='NdisGetDataBuffer':
            buf,sz=self.nbdata.pop(a(0)); eq((a(1),a(3),a(4)),(sz,1,0),'TX contiguous NET_BUFFER'); return buf
        if n=='RtlCompareMemory':
            x=self.read(a(0),a(2)); y=self.read(a(1),a(2)); return next((i for i,v in enumerate(x) if v!=y[i]),len(x))
        if n=='NdisAllocateNetBufferAndNetBufferList':
            eq((a(0),a(1),a(2),a(4)),(self.rxpool,0,0,0),'native RX NBL allocation'); buf,sz,built=self.mdls[a(3)]; eq((sz,built),(a(5),True),'NBL MDL'); p=self.alloc(d['NET_BUFFER_LIST']); self.nbls[p]=(a(3),buf,sz); return p
        if n=='NdisMIndicateReceiveNetBufferLists':
            eq((a(0),a(2),a(3),a(4)),(self.handle,0,1,d['NDIS_RECEIVE_FLAGS_RESOURCES']),'native RX indication'); nbl=a(1); mdl,buf,sz=self.nbls[nbl]; eq(self.mdls[mdl],(buf,sz,True),'still-live RX MDL')
            field=lambda typ,p,key:self.get(p+d[typ+'.'+key]); eq(field('NET_BUFFER_LIST',nbl,'SourceHandle'),self.handle,'indication source handle'); ctx=field('NET_BUFFER_LIST',nbl,'NetBufferListInfo[MediaSpecificInformation]'); eq(field('DOT11_EXTSTA_RECV_CONTEXT',ctx,'uChCenterFrequency'),2437000,'channel 6'); self.frames.append(self.read(buf,sz)); return 0
        if n=='NdisFreeNetBufferList': self.nbls.pop(a(0)); return 0
        return self.card.kernel(n)

    def dispatch(self,p):
        k=self.a; b=self.f2; e=self.irps[p]; t='MW_F2_REQUEST'; sl=e['stack']; size=k[t]
        eq((e.get('upper'),self.file_refs,self.f(p,'IRP','RequestorMode',1),self.f(p,'IRP','Tail.Overlay.Thread'),self.f(p,'IRP','Cancel',1)),(True,1,k['KernelMode'],self.thread,0),'signed F1 IRP origin')
        eq((self.f(p,'IRP','Tail.Overlay.CurrentStackLocation'),self.f(p,'IRP','CurrentLocation',1),self.f(sl,ST,'FileObject')),(sl+k[ST],4,self.file),'I/O manager consumes next stack')
        gf=lambda key:self.f(sl,ST,'Parameters.DeviceIoControl.'+key)
        code,in_n,out_n,r=(gf(f) for f in ('IoControlCode','InputBufferLength','OutputBufferLength','Type3InputBuffer'))
        eq((self.f(sl,ST,'MajorFunction',1),code,in_n,out_n,self.f(r,t,'size'),self.f(r,t,'result')),(k['IRP_MJ_INTERNAL_DEVICE_CONTROL'],k['MW_F2_CALL'],size,0,size,k['MW_OFFLINE']),'signed F1 wire contract')
        builder=self.builder; self.builder=None; eq(r,builder['request'],'same F1 descriptor from signed call entry')
        eq(set(builder['writers']),set(builder['spans'])-{'IRP.RequestorMode'},'observable value changes (KernelMode was already zero)')
        cb=self.f(sl,ST,'CompletionRoutine'); ev=self.f(sl,ST,'Context'); eq((cb,self.f(sl,ST,'Control',1),self.card.events[ev]),(self.old.sym['complete']|1,0xe0,False),'actual F1 completion registration')
        self.pf(sl,ST,'DeviceObject',self.peer); self.pf(p,'IRP','CurrentLocation',3,1); self.pf(p,'IRP','Tail.Overlay.CurrentStackLocation',sl)
        op=self.f(r,t,'operation'); buf=self.f(r,t,'buffer'); n=self.f(r,t,'bytes'); wr=self.f(r,t,'write'); inc=self.f(r,t,'increment')
        need(op in (k['MW_F2_IDENTIFY'],k['MW_F2_ENABLE'],k['MW_F2_FIFO']),'only ordinary F1-defined operations'); eq(b.f(sl,ST,'Parameters.DeviceIoControl.Type3InputBuffer'),r,'same caller request in F2'); before=self.read(r,size); prebuf=self.read(buf,n) if buf else b''
        eq(before,b.read(r,size),'both CPUs see same object'); eq(b.read(buf,n) if buf else b'',prebuf,'both CPUs see same payload'); st=len(b.card.transfers); cmds=b.card.count.copy(); lower0=b.observed_completion; stage=b.steps; start=len(b.completions)
        if op==k['MW_F2_FIFO']: eq(self.card.window,CC,'F1 window selects common core for F2')
        req={'handle':b.alloc(16),'irp':p,'out':0,'out_n':out_n,'done':False}; need(b.active_req is None and self.pending_upper is None,'sequential queue'); b.active_req=req
        args=[b.queue,req['handle'],out_n,in_n,code]; spans={'result':(r+k[t+'.result'],4)}
        if op==k['MW_F2_IDENTIFY']: spans['parent']=(r+k[t+'.parent'],2*k['MW_PARENT_CHARS'])
        if buf and not wr: spans['payload']=(buf,n)
        x={'args':args,'entered':0,'spans':spans,'bytes':{f:set() for f in spans},'writers':{f:Counter() for f in spans}}
        self.cross=x
        try: b.invoke('F2Control',*args)
        finally: b.active_req=None; self.cross=None
        eq(x['entered'],1,'observed exactly one internal callback at its registered address')
        eq(req['retrieved'],{'WdfRequestWdmGetIrp':p,'WdfRequestGetRequestorMode':k['KernelMode']},'F2 actually retrieved the original F1 IRP and mode')
        eq((req['done'],len(b.completions)-start,req['info']),(True,1,0),'F2 WDF completion exactly once'); post=b.read(r,size); eq(self.read(r,size),post,'F2 output visible to F1 without copying'); result=self.f(r,t,'result')
        allow=bytearray(before); struct.pack_into('<I',allow,k[t+'.result'],result)
        if op==k['MW_F2_IDENTIFY'] and result==k['MW_OK']:
            off=k[t+'.parent']; raw=(PARENT+'\0').encode('utf-16le').ljust(2*k['MW_PARENT_CHARS'],b'\0'); allow[off:off+len(raw)]=raw
        eq(post,bytes(allow),'exact caller descriptor after F2'); postbuf=self.read(buf,n) if buf else b''
        tr=b.card.transfers[st:]; delta=sum(b.card.count[x]-cmds[x] for x in ('cmd52','cmd53')); eq(b.observed_completion-lower0,delta,'real signed F2 SDK completions'); eq((len(b.pool),len(b.mdls),len(b.irps)),(0,0,0),'F2 transient resources')
        record=dict(phase=self.phase,operation=op,write=wr,increment=inc,bytes=n,irp=hx(p),stack_location=hx(sl),type3_request=hx(r),payload=hx(buf),file_object=hx(self.file),requestor_mode='KernelMode',ioctl=hx(code),in_length=in_n,out_length=out_n,request_before_sha256=digest(before),request_after_sha256=digest(post),f2_callback_rva=hx(b.cb['F2Control']-b.base),signed_f2_instructions=b.steps-stage,wdf_status=hx(req['status']),wdf_information=req['info'],request_result=signed(result),f2_lower_commands=delta,f2_lower_completions=b.observed_completion-lower0,cmd53=tr,f1_completion_rva=hx(cb-self.base))
        lr=self.u.reg_read(arm.UC_ARM_REG_LR); need(self.signed(lr),'F1 IofCallDriver called by signed code'); record['f1_submit_return_rva']=hx(lr-self.base)
        record['f1_changed_fields_previous_instruction_rva']={f:sorted(pcs) for f,pcs in builder['writers'].items()}
        record['f2_entry_args']=[hx(v) for v in args]; record['f2_wdm_irp_returned']=hx(req['retrieved']['WdfRequestWdmGetIrp'])
        record['f2_sd_completion_rva']=hx(b.card.rva) if delta else None
        record['stores_from_f2_text']={f:{'unique_bytes':len(x['bytes'][f]),'writer_rva_hits':dict(x['writers'][f])} for f in spans}
        for f,(_,length) in spans.items():
            expected=0 if f in ('parent','payload') and result!=k['MW_OK'] else length
            eq(len(x['bytes'][f]),expected,'F2 instruction writes into F1 shared '+f)
        if buf: record.update(caller_before_sha256=digest(prebuf),caller_after_sha256=digest(postbuf))
        self.requests.append(record); e['event']=ev; self.pf(p,'IRP','IoStatus.Status',req['status']); self.pf(p,'IRP','IoStatus.Information',req['info']); self.pending_upper=(self.u.reg_read(arm.UC_ARM_REG_LR),p,ev,record)
        # Complete the same F1-allocated IRP; execute F1's registered routine on its
        # suspended stack. KeSetEvent is not performed by the bridge.
        self.pf(p,'IRP','CurrentLocation',4,1); self.pf(p,'IRP','Tail.Overlay.CurrentStackLocation',sl+k[ST]); self.u.reg_write(arm.UC_ARM_REG_LR,self.stub('OS.ReturnToF1'))
        self.u.reg_write(REG[0],self.peer); self.u.reg_write(REG[1],p); self.u.reg_write(REG[2],ev); self.u.reg_write(arm.UC_ARM_REG_PC,cb); return None
