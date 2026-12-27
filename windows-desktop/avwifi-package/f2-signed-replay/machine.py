"""Run the pinned image. Only external kernel/framework/bus entries are modeled."""
from collections import Counter
import struct
from uuid import UUID
import unicorn as uc
from unicorn import arm_const as arm
from image import need, digest
from layout import CALLS
from sd_bus import Card

STUB, STOP, DATA, STACK = 0x1000000, 0x100f000, 0x20000000, 0x30000000
REG = tuple(getattr(arm,'UC_ARM_REG_R'+str(i)) for i in range(4))
PARENT = r'ACPI\MOCH0001\TEST_PARENT'
F2_ID = '899167ca-c224-41a4-99f1-8194d1ef5166'
PROBE_ID = 'fecc5354-6d1a-43d4-9787-8bc741dd2731'
PARENT_KEY = UUID('4340a6c5-93fa-4706-972c-7b648008a5a7').bytes_le + struct.pack('<I',8)


class Machine:
    def __init__(self, pe, abi):
        self.u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        self.a = abi
        self.base = pe.OPTIONAL_HEADER.ImageBase
        self.entry = self.base + pe.OPTIONAL_HEADER.AddressOfEntryPoint
        u = self.u; u.mem_map(self.base,pe.OPTIONAL_HEADER.SizeOfImage,uc.UC_PROT_READ)
        u.mem_write(self.base,pe.get_memory_mapped_image())
        self.code_ranges=[]
        for sec in pe.sections:
            addr = self.base+sec.VirtualAddress; size = max(sec.Misc_VirtualSize,sec.SizeOfRawData)
            access = uc.UC_PROT_READ
            if sec.Characteristics & 0x20000000:
                access |= uc.UC_PROT_EXEC
                self.code_ranges.append((addr,addr+size,digest(self.read(addr,size))))
            if sec.Characteristics & 0x80000000: access |= uc.UC_PROT_WRITE
            u.mem_protect(addr,(size+4095)&~4095,access)
        u.mem_map(STUB,0x1000,uc.UC_PROT_READ|uc.UC_PROT_EXEC)
        u.mem_map(STOP,0x1000,uc.UC_PROT_READ|uc.UC_PROT_EXEC)
        u.mem_map(DATA,0x1000000,uc.UC_PROT_READ|uc.UC_PROT_WRITE)
        u.mem_map(STACK,0x20000,uc.UC_PROT_READ|uc.UC_PROT_WRITE)
        u.reg_write(arm.UC_ARM_REG_C1_C0_2,u.reg_read(arm.UC_ARM_REG_C1_C0_2)|0xf00000)
        u.reg_write(arm.UC_ARM_REG_FPEXC,0x40000000)
        self.next = DATA; self.stubs={}; self.ptrs={}; self.calls=Counter(); self.invocations=Counter()
        self.steps=0; self.cb={'PEEntry':self.entry}; self.completions=[]; self.interfaces=[]
        self.resources=[]; self.active_req=None; self.locked=False; self.context=0
        self.table=self.alloc(4*abi['WdfFunctionTableNumEntries']); self.globals=self.alloc(512)
        self.wdfdriver=self.alloc(32); self.driver=self.alloc(abi['DRIVER_OBJECT']); self.path=self.alloc(abi['UNICODE_STRING'])
        raw=(r'\Registry\Machine\System\CurrentControlSet\Services\MochaSdio').encode('utf-16le')
        self.write(self.path,struct.pack('<HHI',len(raw),len(raw)+2,self.alloc(len(raw)+2,raw)))
        self.init,self.device,self.queue,self.lock,self.raw,self.trans = (self.alloc(32) for _ in range(6))
        self.pdo,self.lower=(self.alloc(abi['DEVICE_OBJECT']) for _ in range(2))
        self.put(self.lower+abi['DEVICE_OBJECT.StackSize'],2,1)
        self.pool={}; self.mdls={}; self.irps={}; self.references=0; self.sd_refs=0
        self.fail=None; self.ms=0; self.parent=PARENT; self.saved_completion=None
        self.bind=None; self.iface_type=None
        for dll in pe.DIRECTORY_ENTRY_IMPORT:
            for imp in dll.imports: self.put(imp.address,self.stub(imp.name.decode()))
        for suffix in CALLS:
            n='Wdf'+suffix
            self.put(self.table+4*abi[n],self.stub(n))
        # Normal loader initialization; no patch to a code section or dispatch target.
        self.put(pe.DIRECTORY_ENTRY_LOAD_CONFIG.struct.SecurityCookie,0x31648ea7)
        for start,end,_ in self.code_ranges: u.hook_add(uc.UC_HOOK_CODE,self.observe,begin=start,end=end-1)
        u.hook_add(uc.UC_HOOK_CODE,self.imported,begin=STUB,end=STUB+0xfff)
        self.card=Card(self)
        self.observed_completion=0

    def stub(self,n):
        if n not in self.ptrs:
            p=STUB+4*len(self.ptrs); need(p<STUB+0x1000,'too many DDIs')
            self.stubs[p]=n; self.ptrs[n]=p|1; self.write(p,b'\x70\x47')
        return self.ptrs[n]

    def read(self,p,n): return bytes(self.u.mem_read(p,n)) if n else b''
    def write(self,p,data):
        if data: self.u.mem_write(p,bytes(data))
    def get(self,p,n=4): return int.from_bytes(self.read(p,n),'little')
    def put(self,p,v,n=4): self.write(p,(v&((1<<(8*n))-1)).to_bytes(n,'little'))
    def f(self,p,t,k,n=4): return self.get(p+self.a[t+'.'+k],n)
    def pf(self,p,t,k,v,n=4): self.put(p+self.a[t+'.'+k],v,n)

    def alloc(self,n,data=b''):
        p=self.next; self.next+=(max(n,1)+15)&~15
        need(0<=len(data)<=n and self.next<=DATA+0x1000000,'model memory exhausted')
        self.write(p,data); return p

    def arg(self,i):
        return self.u.reg_read(REG[i]) if i<4 else self.get(self.u.reg_read(arm.UC_ARM_REG_SP)+(i-4)*4)

    def signed(self,p): return p&1 and any(lo<=(p&~1)<hi for lo,hi,_ in self.code_ranges)

    def register(self,p,t,k,n):
        cb=self.f(p,t,k); need(self.signed(cb),'callback outside signed Thumb sections: '+k); self.cb[n]=cb

    def observe(self,u,pc,size,unused): self.steps+=1

    def imported(self,u,pc,size,unused):
        try:
            n=self.stubs[pc]; self.calls[n]+=1; result=self.ddi(n)
            if result is not None: u.reg_write(REG[0],result&0xffffffff)
        except Exception as exc:
            self.error=exc; u.emu_stop()

    def invoke(self,n,*args):
        pc=self.cb[n]; need(self.signed(pc),'entry is not signed Thumb code')
        sp=STACK+0x1f000; u=self.u; u.reg_write(arm.UC_ARM_REG_SP,sp); u.reg_write(arm.UC_ARM_REG_LR,STOP|1)
        for i,r in enumerate(REG): u.reg_write(r,args[i] if i<len(args) else 0)
        for i,v in enumerate(args[4:]): self.put(sp+4*i,v)
        self.error=None; self.invocations[n]+=1; before=self.steps
        try: u.emu_start(pc,STOP,count=8_000_000)
        except uc.UcError as exc:
            raise RuntimeError(f'{n}: {exc}; PC={u.reg_read(arm.UC_ARM_REG_PC):#x}, LR={u.reg_read(arm.UC_ARM_REG_LR):#x}') from exc
        if self.error: raise self.error
        need(u.reg_read(arm.UC_ARM_REG_PC)==STOP and u.reg_read(arm.UC_ARM_REG_SP)==sp and self.steps>before, n+': did not return on caller stack')
        need(not self.locked and self.saved_completion is None, n+': unfinished DDI')
        return u.reg_read(REG[0])

    def ddi(self,n):
        a=self.arg; k=self.a
        if n=='WdfVersionBind':
            need(a(0)==self.driver,'bind driver'); size,_,major,minor,build,count,pp,_=struct.unpack('<8I',self.read(a(2),32))
            need((size,major,minor,build,count)==(32,1,21,0,k['WdfFunctionTableNumEntries']),'incorrect WDF binding')
            self.put(pp,self.table); self.put(a(3),self.globals); self.bind=[major,minor,build,count]; return 0
        if n.startswith('Wdf'):
            need(a(0)==self.globals,'invalid WDF globals on '+n)
            return self.wdf(n)
        if n=='RtlCopyUnicodeString':
            dst,src=a(0),a(1); length=min(self.get(src,2),self.get(dst+2,2)); data=self.read(self.get(src+4),length)
            self.put(dst,length,2); self.write(self.get(dst+4),data+(b'\0\0' if length+2<=self.get(dst+2,2) else b'')); return 0
        if n=='IoGetDevicePropertyData':
            need(a(0)==self.pdo and self.read(a(1),20)==PARENT_KEY and a(2)==a(3)==0 and a(4)==512,'DEVPKEY_Device_Parent query')
            if self.fail=='parent_status': return k['STATUS_UNSUCCESSFUL']
            data=(self.parent+'\0').encode('utf-16le'); self.write(a(5),data); self.put(a(6),len(data))
            self.put(a(7),0 if self.fail=='parent_type' else k['DEVPROP_TYPE_STRING']); return 0
        if n=='ExAllocatePoolWithTag':
            need(a(0)==k['NonPagedPoolNx'] and a(2)==0x3477634d and 0<a(1)<=32768,'bounce pool request')
            if self.fail=='pool': return 0
            p=self.alloc(a(1)); self.pool[p]=(a(1),a(2)); return p
        if n=='ExFreePoolWithTag':
            need(self.pool.pop(a(0))[1]==a(1),'pool free tag'); return 0
        if n=='IoAllocateMdl':
            need(self.pool[a(0)][0]==a(1) and not (a(2) or a(3) or a(4)),'MDL allocation parameters')
            if self.fail=='mdl': return 0
            p=self.alloc(48); self.mdls[p]=(a(0),a(1),False); return p
        if n=='MmBuildMdlForNonPagedPool':
            p,l,b=self.mdls[a(0)]; need(not b,'MDL built twice'); self.mdls[a(0)]=(p,l,True); return 0
        if n=='IoFreeMdl':
            need(self.mdls.pop(a(0))[2],'unbuilt MDL'); return 0
        if n=='KeQueryInterruptTime':
            # Windows ARM returns a ULONGLONG in r1:r0 (100-ns units).
            ticks=self.ms*10_000; self.u.reg_write(REG[1],ticks>>32); return ticks&0xffffffff
        if n=='KeDelayExecutionThread':
            us100=int.from_bytes(self.read(a(2),8),'little',signed=True)
            need((a(0),a(1),us100)==(k['KernelMode'],0,-10_000),'expected relative 1-ms wait'); self.ms+=1; return 0
        return self.card.kernel(n)

    def wdf(self,n):
        a=self.arg; k=self.a; req=self.active_req
        if n=='WdfDriverCreate':
            cfg=a(4); need(a(1)==self.driver and a(2)==self.path and self.get(cfg)==k['WDF_DRIVER_CONFIG'],'driver config')
            self.register(cfg,'WDF_DRIVER_CONFIG','EvtDriverDeviceAdd','Add')
        elif n=='WdfDeviceInitSetPnpPowerEventCallbacks':
            p=a(2); t='WDF_PNPPOWER_EVENT_CALLBACKS'; need(a(1)==self.init and self.get(p)==k[t],'PnP config')
            for field,alias in [('PrepareHardware','Prepare'),('ReleaseHardware','Release'),('D0Entry','D0'),('D0Exit','ExitD0')]:
                self.register(p,t,'EvtDevice'+field,alias)
            need(self.f(p,t,'EvtDeviceSurpriseRemoval')==0,'unexpected surprise removal callback')
        elif n=='WdfDeviceCreate':
            attr=a(2); need(self.get(a(1))==self.init and self.f(attr,'WDF_OBJECT_ATTRIBUTES','ExecutionLevel')==k['WdfExecutionLevelPassive'],'device create')
            self.iface_type=self.f(attr,'WDF_OBJECT_ATTRIBUTES','ContextTypeInfo')
            self.context=self.alloc(self.f(self.iface_type,'WDF_OBJECT_CONTEXT_TYPE_INFO','ContextSize'))
            self.put(a(1),0); self.put(a(3),self.device)
        elif n=='WdfObjectGetTypedContextWorker':
            need(a(1)==self.device and a(2)==self.iface_type,'typed context'); return self.context
        elif n=='WdfWaitLockCreate':
            need(self.f(a(1),'WDF_OBJECT_ATTRIBUTES','ParentObject')==self.device,'lock owner'); self.put(a(2),self.lock)
        elif n=='WdfDeviceCreateDeviceInterface':
            need(a(1)==self.device and a(3)==0,'device interface'); self.interfaces.append(str(UUID(bytes_le=self.read(a(2),16))))
        elif n=='WdfIoQueueCreate':
            p=a(2); t='WDF_IO_QUEUE_CONFIG'; need(a(1)==self.device and self.get(p)==k[t],'queue owner and size')
            need((self.f(p,t,'DispatchType'),self.f(p,t,'DefaultQueue',1),self.f(p,t,'PowerManaged'))==(k['WdfIoQueueDispatchSequential'],1,k['WdfFalse']),'queue config')
            self.register(p,t,'EvtIoDeviceControl','Query'); self.register(p,t,'EvtIoInternalDeviceControl','F2Control')
        elif n=='WdfCmResourceListGetCount':
            need(a(1)==self.trans,'translated resources'); return len(self.resources)
        elif n=='WdfCmResourceListGetDescriptor':
            need(a(1)==self.trans and a(2)<len(self.resources),'resource list index'); return self.resources[a(2)]
        elif n in ('WdfDeviceWdmGetPhysicalDevice','WdfDeviceWdmGetAttachedDevice'):
            need(a(1)==self.device,'WDM device handle'); return self.pdo if 'Physical' in n else self.lower
        elif n=='WdfWaitLockAcquire':
            need(a(1)==self.lock and not a(2) and not self.locked,'wait lock acquire'); self.locked=True
        elif n=='WdfWaitLockRelease':
            need(a(1)==self.lock and self.locked,'wait lock release'); self.locked=False
        elif n=='WdfIoQueueGetDevice':
            need(a(1)==self.queue,'queue handle'); return self.device
        elif n in ('WdfRequestGetRequestorMode','WdfRequestWdmGetIrp','WdfRequestRetrieveOutputBuffer','WdfRequestComplete','WdfRequestCompleteWithInformation'):
            need(req is not None and a(1)==req['handle'] and not req['done'],'invalid or duplicate request')
            if n=='WdfRequestGetRequestorMode': return self.f(req['irp'],'IRP','RequestorMode',1)
            if n=='WdfRequestWdmGetIrp': return req['irp']
            if n=='WdfRequestRetrieveOutputBuffer':
                need(a(2)==k['struct mw_snapshot'] and a(4)==0,'snapshot retrieval size')
                if req['out_n']<a(2): return k['STATUS_BUFFER_TOO_SMALL']
                self.put(a(3),req['out']); return 0
            need(not self.locked,'request completed inside wait lock')
            req.update(done=True,status=a(2),info=a(3) if n.endswith('Information') else 0)
            self.completions.append((a(2),req['info']))
        else: raise RuntimeError('unmodeled WDF call: '+n)
        return 0

    def boot(self):
        need(self.invoke('PEEntry',self.driver,self.path)==0,'PE entry failed')
        need(self.invoke('Add',self.wdfdriver,self.init)==0,'Add failed')
        need(self.interfaces==[F2_ID,PROBE_ID],'function and probe GUIDs')
        need(set(self.cb)=={'PEEntry','Add','Prepare','Release','D0','ExitD0','Query','F2Control'},'missing callbacks')
        for typ in ('CmResourceTypeMemory','CmResourceTypeInterrupt','CmResourceTypeInterrupt'):
            p=self.alloc(self.a['CM_PARTIAL_RESOURCE_DESCRIPTOR']); self.pf(p,'CM_PARTIAL_RESOURCE_DESCRIPTOR','Type',self.a[typ],1); self.resources.append(p)

    def code_unchanged(self):
        return all(digest(self.read(lo,hi-lo))==h for lo,hi,h in self.code_ranges)
