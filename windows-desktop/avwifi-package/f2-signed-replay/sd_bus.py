"""Modeled lower SD device. No F2 operations or signed callbacks are stubbed."""
from collections import Counter
from uuid import UUID
import struct
from unicorn import arm_const as arm
from image import need, digest

ST = 'IO_STACK_LOCATION'; PKT = 'SDBUS_REQUEST_PACKET'
STANDARD = UUID('6bb24d81-e924-4825-af49-3acd33c1d820').bytes_le


class Card:
    def __init__(self, m):
        self.m=m; self.k=m.a; self.count=Counter(); self.events={}
        self.sdctx=m.alloc(8,b'SDIC'+struct.pack('<I',m.lower)); self.block=0; self.initialized=False
        self.reg={0:0x32,2:0x42,3:0x42,4:0x03}; self.function=2; self.ready_delay=0; self.changed_at=0; self.ready_mask=0xff
        self.sibling_on_ready=False; self.cis(0,0x1000); self.cis(2,0x1800)
        self.ioex_writes=[]; self.ready_reads=0; self.direct_trace=[]; self.transfers=[]; self.rx=b''; self.tx=b''; self.rva=None

    def cis(self,fn,base,body=bytes.fromhex('002004d0025443ff')):
        for i in range(3): self.reg[fn*256+9+i]=(base>>(8*i))&255
        if base:
            for i,b in enumerate(body): self.reg[base+i]=b

    def irp(self,n,fsd=False):
        m=self.m; k=self.k; p=m.alloc(k['IRP']+n*k[ST]); cur=p+k['IRP']+n*k[ST]
        m.pf(p,'IRP','StackCount',n,1); m.pf(p,'IRP','CurrentLocation',n+1,1); m.pf(p,'IRP','Tail.Overlay.CurrentStackLocation',cur)
        m.irps[p]={'fsd':fsd,'stack':cur-k[ST],'done':False}; return p

    def kernel(self,n):
        m=self.m; a=m.arg; k=self.k
        if n=='IoGetAttachedDeviceReference':
            need(a(0)==m.pdo,'reference PDO'); m.references+=1; return m.lower
        if n=='ObfDereferenceObject':
            need(a(0)==m.lower and m.references==1,'release attached device'); m.references-=1; return 0
        if n=='KeInitializeEvent':
            need(a(1)==a(2)==0,'unexpected new event'); self.events[a(0)]=False; return 0
        if n=='IoBuildSynchronousFsdRequest':
            need(a(0)==k['IRP_MJ_PNP'] and a(1)==m.lower and not (a(2) or a(3) or a(4)) and a(5) in self.events,'build PnP IRP')
            p=self.irp(m.f(m.lower,'DEVICE_OBJECT','StackSize',1),True); e=m.irps[p]; e.update(event=a(5),iosb=a(6))
            m.pf(e['stack'],ST,'MajorFunction',a(0),1); m.pf(p,'IRP','UserIosb',a(6)); return p
        if n=='IoAllocateIrp':
            need((a(0),a(1))==(m.f(m.lower,'DEVICE_OBJECT','StackSize',1),0),'build SD IRP'); return self.irp(a(0))
        if n=='IoFreeIrp':
            e=m.irps.pop(a(0)); need(e['done'] and not e['fsd'] and self.events.pop(e['event']),'free after completion'); return 0
        if n=='KeSetEvent':
            need(a(0) in self.events and not self.events[a(0)] and a(1)==a(2)==0,'completion signals event'); self.events[a(0)]=True; return 0
        if n=='KeWaitForSingleObject':
            need(self.events[a(0)] and not any(a(i) for i in range(1,5)),'synchronous SD wait'); return 0
        if n=='SD.InitializeInterface':
            p=a(1); t='SDBUS_INTERFACE_PARAMETERS'
            need(m.sd_refs==1 and a(0)==self.sdctx and m.f(p,t,'Size',2)==k[t] and m.f(p,t,'SdioFlags',2)==k['SDIO_FLAG_DO_NOT_MANAGE_IO_ENABLE'] and m.f(p,t,'TargetObject')==m.lower,'SD initialization contract')
            need(not m.f(p,t,'DeviceGeneratesInterrupts',1) and not m.f(p,t,'CallbackRoutine'),'unexpected interrupt callback')
            if m.fail=='init': return k['STATUS_UNSUCCESSFUL']
            self.initialized=True; return 0
        if n=='SD.InterfaceDereference':
            need(a(0)==self.sdctx and m.sd_refs==1,'SD interface dereference'); m.sd_refs-=1; self.initialized=False; return 0
        if n=='IofCallDriver':
            need(a(0)==m.lower,'lower target'); p=a(1); e=m.irps[p]; sl=e['stack']
            need(m.f(p,'IRP','Tail.Overlay.CurrentStackLocation')==sl+k[ST],'next stack location')
            m.pf(p,'IRP','Tail.Overlay.CurrentStackLocation',sl); m.pf(p,'IRP','CurrentLocation',m.f(p,'IRP','CurrentLocation',1)-1,1)
            if e['fsd']:
                need(m.f(sl,ST,'MajorFunction',1)==k['IRP_MJ_PNP'] and m.f(sl,ST,'MinorFunction',1)==k['IRP_MN_QUERY_INTERFACE'],'PnP query')
                get=lambda name,width=4:m.f(sl,ST,'Parameters.QueryInterface.'+name,width)
                t='SDBUS_INTERFACE_STANDARD'; size=get('Size',2); ver=get('Version',2); dst=get('Interface')
                need(m.read(get('InterfaceType'),16)==STANDARD and size==k[t] and ver==k['SDBUS_INTERFACE_VERSION'],'SD interface GUID/size/version')
                status=0
                if m.fail=='interface': status=k['STATUS_UNSUCCESSFUL']
                else:
                    need(not m.sd_refs,'SD interface already held'); m.sd_refs+=1
                    m.pf(dst,t,'Size',size,2); m.pf(dst,t,'Version',ver,2); m.pf(dst,t,'Context',self.sdctx)
                    for field in ('InterfaceDereference','InitializeInterface'): m.pf(dst,t,field,m.stub('SD.'+field))
                m.put(e['iosb'],status); self.events.pop(e['event']); del m.irps[p]; self.count['query_interface']+=1; return status
            need(m.sd_refs and m.f(sl,ST,'MajorFunction',1)==k['IRP_MJ_INTERNAL_DEVICE_CONTROL'],'internal SD request')
            get=lambda name:m.f(sl,ST,'Parameters.DeviceIoControl.'+name)
            need(get('IoControlCode')==k['IOCTL_SD_SUBMIT_REQUEST'] and get('InputBufferLength')==k[PKT] and not get('OutputBufferLength'),'lower IOCTL/size')
            packet=get('Type3InputBuffer'); status,info=self.submit(packet); m.pf(p,'IRP','IoStatus.Status',status); m.pf(p,'IRP','IoStatus.Information',info)
            cb=m.f(sl,ST,'CompletionRoutine'); ev=m.f(sl,ST,'Context'); e['event']=ev
            need(m.signed(cb) and ev in self.events and m.f(sl,ST,'Control',1)==0xe0 and m.saved_completion is None,'signed completion registration')
            rva=cb-m.base; need(self.rva is None or self.rva==rva,'unexpected alternate SD completion'); self.rva=rva
            # Model immediate lower completion, then return STATUS_PENDING as allowed by WDM.
            # The real SDK callback copies the IOSB and signals the event before the real wrapper waits.
            m.saved_completion=(m.u.reg_read(arm.UC_ARM_REG_LR),p); m.u.reg_write(arm.UC_ARM_REG_LR,m.stub('SD.ReturnToCaller'))
            m.u.reg_write(arm.UC_ARM_REG_R0,m.lower); m.u.reg_write(arm.UC_ARM_REG_R1,p); m.u.reg_write(arm.UC_ARM_REG_R2,ev); m.u.reg_write(arm.UC_ARM_REG_PC,cb); return None
        if n=='SD.ReturnToCaller':
            lr,p=m.saved_completion; e=m.irps[p]
            need(a(0)==k['STATUS_MORE_PROCESSING_REQUIRED'] and self.events[e['event']],'SDK completion result')
            iosb=m.f(p,'IRP','UserIosb'); need(m.get(iosb)==m.f(p,'IRP','IoStatus.Status') and m.get(iosb+4)==m.f(p,'IRP','IoStatus.Information'),'SDK completion copied IOSB')
            m.saved_completion=None; m.observed_completion+=1; e['done']=True; m.u.reg_write(arm.UC_ARM_REG_PC,lr); return k['STATUS_PENDING']
        raise RuntimeError('unmodeled kernel call: '+n)

    def submit(self,p):
        m=self.m; k=self.k; fail=m.fail; kind=m.f(p,PKT,'RequestFunction')
        if kind in (k['SDRF_GET_PROPERTY'],k['SDRF_SET_PROPERTY']):
            get=lambda name:m.f(p,PKT,'Parameters.GetSetProperty.'+name)
            prop,buf,size=(get(i) for i in ('Property','Buffer','Length')); write=kind==k['SDRF_SET_PROPERTY']
            if prop==k['SDP_FUNCTION_NUMBER']:
                need(not write and size==1,'function number property'); self.count['get_function']+=1; m.put(buf,self.function,1)
            else:
                need(self.initialized and prop==k['SDP_FUNCTION_BLOCK_LENGTH'] and size==2,'block length property')
                if write:
                    self.count['set_block']+=1; self.block=m.get(buf,2); need(self.block==512,'set F2 block 512')
                    if fail=='set_block': return k['STATUS_UNSUCCESSFUL'],0
                else:
                    self.count['get_block']+=1; m.put(buf,256 if fail=='block_readback' else self.block,2)
            return 0,0
        need(self.initialized and kind==k['SDRF_DEVICE_COMMAND'],'SD command before init or unexpected packet type')
        get=lambda name:m.f(p,PKT,'Parameters.DeviceCommand.'+name)
        d=p+k[PKT+'.Parameters.DeviceCommand.CmdDesc']; arg=get('Argument'); size=get('Length'); mdl=get('Mdl')
        cmd=m.f(d,'SDCMD_DESCRIPTOR','Cmd',1); write=bool(arg>>31); fn=(arg>>28)&7; addr=(arg>>9)&0x1ffff
        desc=lambda name:m.f(d,'SDCMD_DESCRIPTOR',name)
        need(desc('CmdClass')==k['SDCC_STANDARD'] and desc('ResponseType')==k['SDRT_5'] and desc('TransferDirection')==k['SDTD_WRITE' if write else 'SDTD_READ'],'CMD class/response/direction')
        status=r5=info=0; rlen=2
        if cmd==k['SDCMD_IO_RW_DIRECT']:
            need(fn==0 and not size and not mdl and desc('TransferType')==k['SDTT_CMD_ONLY'] and not (arg&0x0c000100),'CMD52 F0/raw/reserved/MDL')
            need((write and addr==2) or (not write and addr in self.reg),'unexpected register '+hex(addr))
            self.count['cmd52']+=1; self.direct_trace.append((write,addr))
            if write:
                self.reg[2]=arg&255; self.ioex_writes.append(self.reg[2]); self.changed_at=m.ms
            else:
                if addr==3:
                    self.ready_reads+=1
                    if self.sibling_on_ready: self.reg[2]|=0x80
                    if m.ms-self.changed_at>=self.ready_delay: self.reg[3]=self.reg[2]&self.ready_mask
                r5=self.reg[addr]
            if (fail=='cccr_read' and addr==4) or (fail=='enable_write_io' and write and len(self.ioex_writes)==1): status=k['STATUS_UNSUCCESSFUL']
            if fail=='ready_removed' and addr==3: status=k['STATUS_DEVICE_REMOVED']
        else:
            need(cmd==k['SDCMD_IO_RW_EXTENDED'] and fn==2 and addr==0x8000 and bool(arg&0x04000000)==write,'CMD53 F2/address/increment')
            need(self.reg[2]&4 and (self.reg[3]&6)==6,'CMD53 before F2 enable/F1+F2 ready')
            block=bool(arg&0x08000000); count=arg&511
            need(block==(size>512) and ((count*self.block==size) if block else ((count or 512)==size)) and 0<size<=32768,'CMD53 size/count/mode')
            need(desc('TransferType')==k['SDTT_MULTI_BLOCK_NO_CMD12' if block else 'SDTT_SINGLE_BLOCK'],'CMD53 transfer type')
            buf,n,built=m.mdls[mdl]; need(n==size and built,'CMD53 MDL'); self.count['cmd53']+=1
            if write: payload=m.read(buf,size); self.tx=payload
            else:
                need(len(self.rx)==size,'unconfigured RX payload'); payload=self.rx; m.write(buf,payload)
            if fail=='r5': r5=0x800
            if fail=='r5_short': rlen=1
            if fail in ('sd_io','removed'): status=k['STATUS_DEVICE_REMOVED' if fail=='removed' else 'STATUS_UNSUCCESSFUL']
            info=size-4 if fail=='short' else (0 if status else size)
            self.transfers.append(dict(cmd=cmd,function=fn,address=hex(addr),direction='tx' if write else 'rx',increment=bool(arg&0x04000000),block_mode=block,count=count,argument=f'0x{arg:08x}',bytes=size,information=info,r5=r5,response_length=rlen,lower_status=f'0x{status:08x}',mdl_sha256=digest(payload)))
        m.pf(p,PKT,'ResponseData',r5); m.pf(p,PKT,'ResponseLength',rlen,1); return status,info
