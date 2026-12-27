"""Fixed interoperability scenarios; synthetic Ethernet contents, no firmware input."""
import struct
from unicorn import arm_const as arm
from collections import deque
from inputs import eq, need, digest
from boundary import F1, SDIO, WATCH
from caller import Caller, pattern, hx, signed
from machine import Machine
from sd_bus import Card, PKT

MAC=bytes.fromhex('021020304050'); AP=bytes.fromhex('0260708090a0'); PEER=bytes.fromhex('02bb99887766')
TYPE=bytes.fromhex('0800'); SNAP=bytes.fromhex('aaaa03000000'); FM='struct mw_fullmac'; TRA='struct mw_transport'


def dot11(to_ds,eth,seq=0):
    dest,src=eth[:6],eth[6:12]
    a1,a2,a3=(AP,src,dest) if to_ds else (dest,AP,src)
    return bytes((8,1 if to_ds else 2,0,0))+a1+a2+a3+struct.pack('<H',seq<<4)+SNAP+eth[12:]


def sdpcm(eth,seq,window=0):
    n=16+len(eth)
    return struct.pack('<HH8B',n,0xffff^n,seq,2,0,12,0,window,0,0)+b'\x20\0\0\0'+eth


def padded(data):
    multiple=512 if len(data)>512 else 4
    return data.ljust((len(data)+multiple-1)//multiple*multiple,b'\0')


class RegisteredF2(Machine):
    def wdf(self,n):
        result=super().wdf(n)
        if n in ('WdfRequestGetRequestorMode','WdfRequestWdmGetIrp'):
            r=self.active_req; got=r.setdefault('retrieved',{})
            need(n not in got,'duplicate modeled WDF request lookup'); got[n]=result
        return result

    def register(self,p,t,k,n):
        super().register(p,t,k,n)
        if n=='F2Control':
            lr=self.u.reg_read(arm.UC_ARM_REG_LR); need(self.signed(lr),'WdfIoQueueCreate called by F2 text')
            self.registration={'registered_member':t+'.'+k,'config':hx(p),'device':hx(self.arg(1)),
                'caller_lr_rva':hx(lr-self.base),'registered_callback_rva':hx(self.cb[n]-self.base),
                'default_queue':self.f(p,t,'DefaultQueue',1),'dispatch_type':self.f(p,t,'DispatchType'),
                'power_managed':self.f(p,t,'PowerManaged'),'queue':hx(self.queue),'output_handle_slot':hx(self.arg(4))}


class FIFOCard(Card):
    def __init__(self,m): super().__init__(m); self.input=deque()

    def submit(self,p):
        # The modeled lower bus learns the size/direction only from the signed F2
        # SDBUS_REQUEST_PACKET. Frames are prepared independently by the test.
        m=self.m; k=self.k
        if m.f(p,PKT,'RequestFunction')==k['SDRF_DEVICE_COMMAND']:
            d=p+k[PKT+'.Parameters.DeviceCommand.CmdDesc']
            if m.f(d,'SDCMD_DESCRIPTOR','Cmd',1)==k['SDCMD_IO_RW_EXTENDED'] and not m.f(p,PKT,'Parameters.DeviceCommand.Argument')>>31:
                need(bool(self.input),'unexpected RX FIFO read beyond fixture'); self.rx=self.input.popleft()
                eq(len(self.rx),m.f(p,PKT,'Parameters.DeviceCommand.Length'),'independent FIFO segment size')
        return super().submit(p)


class Session:
    def __init__(self,im,k,d,orig,work):
        self.b=RegisteredF2(im['f2'],k); b=self.b; b.card=FIFOCard(b); b.boot(); self.c=Caller(b); self.c.prepare(); self.c.d0()
        self.a=F1(orig,work,im,k,d,b); self.d=d; self.k=k; a=self.a
        self.s=a.alloc(d['STA']); self.bus=self.s+d['STA.bus']; self.tr=self.s+d['STA.io']; self.fm=a.alloc(d[FM]); self.checks=[]
        for cpu,pe in [(a,im['f1']),(b,im['f2'])]:
            v=pe.get_memory_mapped_image()
            for lo,hi,h in cpu.code_ranges: eq(digest(v[lo-cpu.base:hi-cpu.base]),h,'executed text exactly matches original ZIP input')
        self.state='new'

    def get(self,base,t,f,n=4): return self.a.get(base+self.d[t+'.'+f],n)
    def put(self,base,t,f,val,n=4): self.a.put(base+self.d[t+'.'+f],val,n)

    def open(self,mismatch=False):
        a=self.a; k=self.k; d=self.d; b=self.b
        if mismatch: a.own_parent += '_OTHER'
        status=a.invoke('mw_win_open',self.bus,a.pdo,a.lower,self.tr)
        eq(status,k['STATUS_DEVICE_NOT_READY' if mismatch else 'STATUS_SUCCESS'],'F1 sibling pairing status'); q,=a.requests
        eq((q['operation'],q['request_result'],q['wdf_status']),(k['MW_F2_IDENTIFY'],0,hx(0)),'F2 identify reply')
        eq(a.directory[-1]['parent_compared'],[a.own_parent,b.parent],'real sibling comparison')
        self.checks.append({'step':'sibling_discovery','f1_open_status':hx(status),'match':not mismatch,'public_directory':a.directory,'file_refs':a.file_refs})
        if mismatch:
            eq((a.file_refs,a.sd_refs,self.get(self.bus,'MW_WIN_BUS','f2_file'),self.get(self.bus,'MW_WIN_BUS','f2_device')),(0,0,0,0),'release mismatched peer'); self.state='failed_open'; return
        eq((a.file_refs,a.sd_refs,self.get(self.bus,'MW_WIN_BUS','f2_file'),self.get(self.bus,'MW_WIN_BUS','f2_device')),(1,1,a.file,a.peer),'both local SD and identified companion file held')
        self.state='online'
        for f in ('io.direct','io.extended','enable','io.context'):
            actual=self.get(self.tr,TRA,f)
            eq(actual, self.bus if f=='io.context' else (a.old.sym[f.split('.')[-1]]|1),'F1 installed transport member '+f)
        self.enable(True); a.phase='associated_fixture'
        eq(a.invoke('mw_fullmac_bytes'),d[FM],'compiled host offsets agree with F1 storage size')
        # Only post-association state is seeded. The peer handle/SD interface and all
        # transport function pointers were initialized by mw_win_open in the PE.
        a.write(self.fm+d[FM+'.bus'],a.read(self.tr,d[TRA])); a.invoke('StaCallbacks',self.s,self.fm+d[FM+'.cb'])
        eq(self.get(self.fm+d[FM+'.cb'],'struct mw_callbacks','ethernet'),a.old.sym['StaReceive']|1,'genuine StaCallbacks registration')
        for f,v,n in [('ready',1,4),('hw',1,4),('linked',1,1),('authorized',1,1),('handle',a.handle,4),('rxPool',a.rxpool,4),('fm',self.fm,4),('filter',d['NDIS_PACKET_TYPE_DIRECTED'],4),('peer.channel',6,4),('peer.rssi',-52,4)]: self.put(self.s,'STA',f,v,n)
        a.write(self.s+d['STA.mac'],MAC); a.write(self.s+d['STA.peer.mac'],AP); a.write(self.fm+d[FM+'.bssid'],AP)
        for f,v in [('phase',d['MW_PHASE_ASSOCIATED']),('port',1),('limit',16),('tx',7),('chip.sdio.base',SDIO)]: self.put(self.fm,FM,f,v)
        self.checks.append(dict(step='post_association_fixture',fm_bytes=d[FM],fullmac_phase='associated',tx_sequence=7,credit_limit=16,synthetic_sdio_core=hex(SDIO),registered_receive_rva=hx((a.old.sym['StaReceive']|1)-a.base)))

    def enable(self,on):
        a=self.a; a.phase='enable' if on else 'disable'; k=self.k; b=self.b; nr=len(a.requests); count=b.card.count.copy(); old=b.card.reg[2]
        eq(a.invoke(self.get(self.tr,TRA,'enable'),self.get(self.tr,TRA,'io.context'),2,int(on)),k['MW_OK'],'genuine F1 enable member')
        q,=a.requests[nr:]; eq((q['operation'],q['write'],q['wdf_status'],q['request_result']),(k['MW_F2_ENABLE'],int(on),hx(0),0),'F2 enable reply')
        eq(b.card.reg[2],old|4 if on else old&~4,'preserve other CCCR IOEx function bits'); eq(b.card.reg[3]&4,4 if on else 0,'F2 readiness after operation'); eq(b.card.count['cmd52']-count['cmd52'],3,'read-modify-write then ready poll')
        self.checks.append({'step':a.phase,'old_ioex':old,'new_ioex':b.card.reg[2],'ready':b.card.reg[3],'cmd52':3})

    def peek(self):
        return {name:self.get(self.s,'STA',name,8) for name in ('txOk','txFail','txBytes','rxOk','rxDrop','rxBytes')}

    def tx(self,body,seed,label,failure=None):
        a=self.a; b=self.b; d=self.d; k=self.k; a.phase=label; p0=self.peek(); start=self.get(self.fm,FM,'tx'); nr=len(a.requests); r0=len(a.returns)
        eth=PEER+MAC+TYPE+pattern(body,seed); native=dot11(True,eth); wire=padded(sdpcm(eth,start)); buf=a.alloc(len(native),native); nb=a.alloc(d['NET_BUFFER']); nbl=a.alloc(d['NET_BUFFER_LIST'])
        self.put(nb,'NET_BUFFER','DataLength',len(native)); self.put(nbl,'NET_BUFFER_LIST','FirstNetBuffer',nb); a.nbdata[nb]=(buf,len(native))
        b.fail=failure if failure=='short' else None
        if failure=='released': self.c.exit(final=True); self.c.release(); self.state='released'
        status=a.invoke('StaTransmit',self.s,nbl); b.fail=None; q,=a.requests[nr:]
        result = k['MW_IO' if failure=='short' else 'MW_OFFLINE' if failure else 'MW_OK']; wdf=k['STATUS_DEVICE_NOT_READY' if failure=='released' else 'STATUS_SUCCESS']
        ndis=d['NDIS_STATUS_FAILURE' if failure=='short' else 'NDIS_STATUS_ADAPTER_NOT_READY' if failure else 'NDIS_STATUS_SUCCESS']
        eq((q['operation'],q['bytes'],q['write'],q['increment'],q['wdf_status'],q['request_result'],status),(k['MW_F2_FIFO'],len(wire),1,1,hx(wdf),signed(result),ndis),'F1-to-F2 TX outcome')
        eq((q['caller_before_sha256'],q['caller_after_sha256']),(digest(wire),digest(wire)),'encoded SDPCM + BDC + Ethernet + zeros in F1 buffer')
        if failure!='released':
            tr,=q['cmd53']; eq(b.card.tx,wire,'all TX bytes received by lower bus'); eq((tr['bytes'],tr['mdl_sha256'],tr['information'],tr['block_mode'],tr['count'],tr['direction']),(len(wire),digest(wire),len(wire)-(4 if failure else 0),len(wire)>512,len(wire)//512 if len(wire)>512 else len(wire)&511,'tx'),'true CMD53 TX')
        else: eq(q['f2_lower_commands'],0,'released F2 cannot reach SD')
        eq(self.get(self.fm,FM,'tx'),start if failure else (start+1)&255,'sequence advances only on success'); p1=self.peek(); exp=p0.copy(); exp['txFail' if failure else 'txOk']+=1
        if not failure: exp['txBytes']+=len(eth)
        eq(p1,exp,'signed NDIS TX counters'); eq(a.read(buf,len(native)),native,'caller NDIS frame unchanged')
        rv=a.returns[r0:]; by={x['function']:x['r0'] for x in rv}
        for f,expected in [('call',wdf),('extended',result),('mw_f2_transfer',result),('mw_send_ethernet',result),('StaTransmit',ndis)]: eq(by[f],hx(expected),'actual F1 return: '+f)
        if failure:
            eq((self.get(self.fm,FM,'phase'),self.get(self.s,'STA','fault'),self.get(self.fm,FM,'port')),(d['MW_PHASE_FAILED'],result,0),'F1 fault callback and closed port')
        eq(self.get(self.bus,'MW_WIN_BUS','lastStatus'),wdf,'F1 lastStatus vs outer NTSTATUS')
        self.checks.append(dict(step=label,ndis_status=hx(status),f1_fullmac_result=signed(result),wdf_status=hx(wdf),ndis_input_bytes=len(native),ndis_input_sha256=digest(native),ethernet_bytes=len(eth),ethernet_sha256=digest(eth),expected_wire_bytes=len(wire),expected_wire_sha256=digest(wire),full_wire_checked=failure!='released',sequence=[start,self.get(self.fm,FM,'tx')],station_counters=p1))

    def rx(self,label,failure=False):
        a=self.a; b=self.b; k=self.k; d=self.d; a.phase=label; p0=self.peek(); nr=len(a.requests); pre_n=len(a.frames); r0=len(a.returns); seq0=0
        bodies=[(700,11)] if failure else [(19,53),(700,11)]
        eths=[MAC+PEER+TYPE+pattern(n,seed) for n,seed in bodies]; segments=[]; native=[]
        for i,eth in enumerate(eths):
            raw=sdpcm(eth,20+i,16); segments.append(raw[:64].ljust(64,b'\0')); native.append(dot11(False,eth,seq0+i))
            if len(raw)>64: segments.append(padded(raw[64:]))
        if failure: segments=segments[:1]; b.fail='removed'; rx=self.fm+d[FM+'.rx']; a.write(rx,b'\xa5'*64)
        else: segments.append(bytes(64))
        b.card.input.extend(segments); a.card.irq=0x40; count0=len(a.card.ops)
        status=a.invoke('mw_service',self.fm); b.fail=None; result=k['MW_OFFLINE' if failure else 'MW_OK']; eq(status,result,'F1 receive service result')
        reqs=a.requests[nr:]; eq(len(reqs),len(segments),'one genuine upper call per RX segment'); eq(len(b.card.input),0,'lower FIFO fully consumed')
        for j,(q,segment) in enumerate(zip(reqs,segments)):
            tr,=q['cmd53']; eq((q['operation'],q['write'],q['increment'],q['bytes'],q['wdf_status'],q['request_result']),(k['MW_F2_FIFO'],0,0,len(segment),hx(0),signed(result)),'F1-to-F2 RX outcome')
            eq((tr['direction'],tr['bytes'],tr['block_mode'],tr['mdl_sha256'],tr['lower_status'],tr['information']),('rx',len(segment),len(segment)>512,digest(segment),hx(k['STATUS_DEVICE_REMOVED'] if failure else 0),0 if failure else len(segment)),'real CMD53 RX bounce')
            eq(q['caller_after_sha256'],q['caller_before_sha256'] if failure else digest(segment),'RX copy-out only after successful SD')
        eq(a.frames[pre_n:],[] if failure else native,'every byte of native WiFi NDIS indications'); eq(a.card.irq,0,'F1 acknowledged interrupt'); p1=self.peek(); exp=p0.copy()
        if failure:
            self.state='sd_reported_removed'; eq(a.read(rx,64),b'\xa5'*64,'no copy into F1 RX on removal'); eq((self.get(self.fm,FM,'phase'),self.get(self.s,'STA','fault')),(d['MW_PHASE_FAILED'],result),'receive fault state')
        else: exp['rxOk']+=len(bodies); exp['rxBytes']+=sum(map(len,eths))
        eq(p1,exp,'signed NDIS RX counters'); real=a.returns[r0:]; eq([x['r0'] for x in real if x['function']=='mw_f2_transfer'],[hx(result)]*len(segments),'F1 FIFO RX returns'); eq([x['r0'] for x in real if x['function']=='call'],[hx(0)]*len(segments),'F1 WDM RX status'); eq(real[-1]['r0'],hx(status),'mw_service return')
        regs=[v for v in a.card.ops[count0:] if v['cmd']==53]; eq([(v['write'],v['value']) for v in regs],[(False,0x40),(True,0x40)],'real F1 IRQ read + write-one-to-clear')
        self.checks.append(dict(step=label,f1_service_result=signed(status),input_segment_bytes=list(map(len,segments)),input_sha256=[digest(v) for v in segments],ethernet_sha256=[digest(x) for x in eths],native_expected_sha256=[] if failure else [digest(x) for x in native],ndis_indicated_sha256=[digest(x) for x in a.frames[pre_n:]],station_counters=p1,local_irq_transactions=regs))

    def finish(self):
        a=self.a; b=self.b; k=self.k
        if self.state=='online': self.enable(False)
        elif self.state=='sd_reported_removed':
            self.c.exit(final=True); self.c.release(); a.phase='disable_after_release'; nr=len(a.requests)
            rc=a.invoke(self.get(self.tr,TRA,'enable'),self.bus,2,0); q,=a.requests[nr:]
            eq((rc,q['operation'],q['write'],q['wdf_status'],q['f2_lower_commands']),(k['MW_OFFLINE'],k['MW_F2_ENABLE'],0,hx(k['STATUS_DEVICE_NOT_READY']),0),'offline release: attempted disable must not touch card')
            self.checks.append(dict(step=a.phase,f1_result=signed(rc),wdf_status=q['wdf_status'],lower_commands=0))
        if self.state!='failed_open': a.phase='close'; a.invoke('mw_win_close',self.bus)
        self.c.close(); a.phase='end'
        eq((self.get(self.bus,'MW_WIN_BUS','f2_file'),self.get(self.bus,'MW_WIN_BUS','f2_device')),(0,0),'F1 peer handles cleared')
        balances={'f1_file_refs':a.file_refs,'f1_attached_refs':a.references,'f1_sd_refs':a.sd_refs,'f1_pool':len(a.pool),'f1_mdls':len(a.mdls),'f1_irps':len(a.irps),'f1_nbls':len(a.nbls),'f1_tx_buffers_pending':len(a.nbdata),'f1_events':len(a.card.events),'f2_attached_refs':b.references,'f2_sd_refs':b.sd_refs,'f2_pool':len(b.pool),'f2_mdls':len(b.mdls),'f2_irps':len(b.irps),'f2_events':len(b.card.events),'f2_fifo_remaining':len(b.card.input)}
        need(not any(balances.values()),'resource imbalance: '+str(balances)); eq(a.entries['complete'],len(a.requests),'observed signed F1 completion entries'); eq(a.budget_completions['upper'],len(a.requests),'all upper IRPs completed'); eq(a.entries['call'],len(a.requests),'all F1 call() passed through public boundary')
        for q in a.requests: eq((q['f1_completion_return'],q['wait_saw_signaled_event'],q['irp_freed']),(hx(k['STATUS_MORE_PROCESSING_REQUIRED']),True,True),'F1 completion, wait, free')
        eq((a.code_unchanged(),b.code_unchanged()),(True,True),'original executable bytes unchanged, both images'); eq(a.observed_completion,sum(a.card.count[x] for x in ('get_function','get_block','cmd52','cmd53')),'signed F1 lower completion count')
        def sections(m): return [dict(rva=hx(lo-m.base),size=hi-lo,sha256=h) for lo,hi,h in m.code_ranges]
        return dict(pass_all_checks=True,checks=self.checks,f2_lifecycle=self.c.observations,f2_callbacks_rva={n:hx(p-b.base) for n,p in b.cb.items()},f2_registered_interfaces=b.interfaces,f2_queue_registration=b.registration,f1_map_entries_rva={n:hx((a.old.sym[n]|1)-a.base) for n in WATCH},signed_f1_instructions=a.total,signed_f2_instructions=b.steps,f1_entry_hits=dict(a.entries),f1_entry_order=[{'phase':p,'function':f} for p,f in a.trace],f1_lower_sd_completions={'count':a.observed_completion,'rva':hx(a.card.rva) if a.card.rva is not None else None},f2_lower_sd_completions={'count':b.observed_completion,'rva':hx(b.card.rva)},f2_invocations=dict(b.invocations),signed_f1_returns=a.returns,requests=a.requests,f1_local_sd=dict(a.card.count),f2_lower_sd=dict(b.card.count),f1_kernel_ddis=dict(a.imports),f2_kernel_framework_ddis=dict(b.calls),unreleased=balances,final_modeled_cccr={'ioex':b.card.reg[2],'ready':b.card.reg[3]},text_unchanged={'f1':sections(a),'f2':sections(b)})


def execute(im,k,d,orig,work):
    cases={}
    for name in ('normal_bidirectional','tx_short_information','rx_device_removed','tx_f2_released','different_parent'):
        x=Session(im,k,d,orig,work); x.open(name=='different_parent')
        if name=='normal_bidirectional': x.tx(47,3,'tx_byte'); x.tx(700,91,'tx_block'); x.rx('rx_byte_and_block')
        elif name=='tx_short_information': x.tx(700,91,'tx_short','short')
        elif name=='rx_device_removed': x.rx('rx_removed',True)
        elif name=='tx_f2_released': x.tx(47,3,'after_release','released')
        cases[name]=x.finish()
    return cases
