"""ABI-correct KMDF caller, output guards and lower-bus observations."""
import struct
from image import digest, need
from layout import SNAP
from machine import PARENT

SENTINEL=0x13579bdf
GUARD=bytes.fromhex('32c8bc735ef799014e5a21a7c486d3f0')

def hx(n): return f'0x{n:08x}'
def signed(n): return n-(1<<32) if n&(1<<31) else n

def eq(actual,expected,label):
    if actual!=expected: raise ValueError(f'{label}: got {actual!r}; expected {expected!r}')

def guarded(m,data):
    p=m.alloc(len(data)+2*len(GUARD),GUARD+data+GUARD)+len(GUARD)
    def check():
        eq(m.read(p-len(GUARD),len(GUARD)),GUARD,'leading guard'); eq(m.read(p+len(data),len(GUARD)),GUARD,'trailing guard')
    return p,check

def pattern(n,seed): return bytes(((i*37+seed)^(i>>3))&255 for i in range(n))


class Caller:
    def __init__(self,m):
        self.m=m; self.k=m.a; self.c=m.card; self.observations=[]; self.prepared=False; self.powered=False

    def cb(self,name,expected,*args):
        got=self.m.invoke(name,*args); eq(got,self.k[expected],name+' NTSTATUS'); self.observations.append(dict(callback=name,status=hx(got)))

    def prepare(self,st='STATUS_SUCCESS'):
        m=self.m; self.cb('Prepare',st,m.device,m.raw,m.trans); self.prepared=st=='STATUS_SUCCESS'

    def d0(self,st='STATUS_SUCCESS'):
        self.cb('D0',st,self.m.device,self.k['WdfPowerDeviceD3']); self.powered=st=='STATUS_SUCCESS'

    def exit(self,final=False):
        self.cb('ExitD0','STATUS_SUCCESS',self.m.device,self.k['WdfPowerDeviceD3Final' if final else 'WdfPowerDeviceD3']); self.powered=False

    def release(self):
        self.cb('Release','STATUS_SUCCESS',self.m.device,self.m.trans); self.prepared=False

    def request(self,callback,code,inlen,outlen,ptr,mode,cancel,outptr):
        m=self.m; k=self.k; t='IO_STACK_LOCATION'; irp=m.alloc(k['IRP']+k[t]); sl=irp+k['IRP']
        m.pf(irp,'IRP','RequestorMode',k[mode],1); m.pf(irp,'IRP','Cancel',int(cancel),1)
        m.pf(irp,'IRP','StackCount',1,1); m.pf(irp,'IRP','CurrentLocation',1,1); m.pf(irp,'IRP','Tail.Overlay.CurrentStackLocation',sl)
        m.pf(sl,t,'MajorFunction',k['IRP_MJ_INTERNAL_DEVICE_CONTROL' if callback=='F2Control' else 'IRP_MJ_DEVICE_CONTROL'],1)
        for name,v in [('InputBufferLength',inlen),('OutputBufferLength',outlen),('IoControlCode',code),('Type3InputBuffer',ptr)]:
            m.pf(sl,t,'Parameters.DeviceIoControl.'+name,v)
        req=dict(handle=m.alloc(16),irp=irp,out=outptr,out_n=outlen,done=False); m.active_req=req
        try: m.invoke(callback,m.queue,req['handle'],outlen,inlen,code)
        finally: m.active_req=None
        need(req['done'],'WDF request never completed'); return req['status'],req['info']

    def control(self,op,*,st='STATUS_SUCCESS',result='MW_OK',write=0,inc=0,n=0,seed=41,mode='KernelMode',cancel=False,
                code=None,inlen=None,declared=None,null_request=False,null_data=False,expect_bus=0,frames=0,rx_success=False,expect_parent=False):
        m=self.m; k=self.k; c=self.c; t='MW_F2_REQUEST'; size=k[t]; op=k.get(op,op)
        data=pattern(n,seed) if write else b'\xa5'*n; payload=pattern(n,seed); buf,guard=guarded(m,data) if n and not null_data else (0,lambda:None)
        if not write: c.rx=payload
        r,rg=guarded(m,b'\xcc'*size)
        for name,v in [('size',size if declared is None else declared),('operation',op),('write',write),('increment',inc),('bytes',n),('result',SENTINEL),('buffer',buf)]: m.pf(r,t,name,v)
        before=m.read(r,size); starts=c.count.copy(); nf=len(c.transfers); comp0=m.observed_completion
        expected_status=k[st]; expected_result=k[result] if isinstance(result,str) else result
        status,info=self.request('F2Control',k['MW_F2_CALL'] if code is None else code,size if inlen is None else inlen,0,0 if null_request else r,mode,cancel,0)
        eq((status,info),(expected_status,0),'F2 completion'); eq(m.f(r,t,'result'),expected_result,'request.result')
        modified=bytearray(before); struct.pack_into('<I',modified,k[t+'.result'],expected_result)
        if expect_parent:
            encoded=(PARENT+'\0').encode('utf-16le'); off=k[t+'.parent']; modified[off:off+2*k['MW_PARENT_CHARS']]=encoded.ljust(2*k['MW_PARENT_CHARS'],b'\0')
        eq(m.read(r,size),bytes(modified),'exact request ABI output'); rg(); guard()
        if buf: eq(m.read(buf,n),payload if rx_success else data,'exact caller payload')
        cmds=c.count['cmd52']+c.count['cmd53']-starts['cmd52']-starts['cmd53']; seen=c.transfers[nf:]
        eq(cmds,expect_bus,'SD commands for request'); eq(len(seen),frames,'CMD53 packets for request'); eq(m.observed_completion-comp0,cmds,'signed lower completions for request')
        if frames:
            for tr in seen: eq(tr['mdl_sha256'],digest(payload),'MDL payload')
        eq((len(m.pool),len(m.mdls),len(m.irps)),(0,0,0),'per-request pool/MDL/lower IRP balance')
        out=dict(callback='F2Control',operation=op,ioctl=hx(k['MW_F2_CALL'] if code is None else code),mode=mode,cancelled=cancel,
                 input_length=size if inlen is None else inlen,declared_size=size if declared is None else declared,null_request=null_request,
                 write=write,increment=inc,bytes=n,null_buffer=not buf,status=hx(status),information=info,result=signed(m.f(r,t,'result')),
                 lower_commands=cmds,request_guards_and_fields_checked=True)
        if expect_parent: out['parent']=m.read(r+k[t+'.parent'],k['MW_PARENT_CHARS']*2).decode('utf-16le').rstrip('\0')
        if buf: out.update(caller_input_sha256=digest(data),caller_output_sha256=digest(m.read(buf,n)),data_guards_checked=True)
        if seen: out['cmd53']=seen
        self.observations.append(out)

    def query(self,expected=None,*,st='STATUS_SUCCESS',outlen=None,code=None):
        m=self.m; k=self.k; size=k['struct mw_snapshot']; n=size if outlen is None else outlen
        fill=b'\x95'*n; buf,guard=guarded(m,fill); io=k['MW_IOCTL_STATUS'] if code is None else code
        status,info=self.request('Query',io,0,n,0,'UserMode',False,buf); guard(); eq(status,k[st],'public NTSTATUS')
        event=dict(callback='Query',ioctl=hx(io),mode='UserMode',output_length=n,status=hx(status),information=info)
        if expected is None: eq(info,0,'failed query Information'); eq(m.read(buf,n),fill,'failed query output')
        else:
            eq(info,size,'snapshot Information'); eq(set(expected),set(SNAP),'snapshot field coverage')
            fields={name:m.f(buf,'struct mw_snapshot',name) for name in SNAP}; eq(fields,expected,'all 21 snapshot fields'); eq(m.read(buf+size,n-size),fill[size:],'long query tail')
            event['snapshot']=fields; event['bytes_hex']=m.read(buf,size).hex()
        self.observations.append(event)

    def close(self):
        m=self.m
        if self.powered: self.exit(final=True)
        if self.prepared: self.release()
        eq((m.references,m.sd_refs,len(m.pool),len(m.mdls),len(m.irps),len(self.c.events)),(0,0,0,0,0,0),'unbalanced device/SD/pool/MDL/IRP/events')
        need(m.code_unchanged(),'signed executable sections changed')
        eq(m.observed_completion,sum(self.c.count[i] for i in ('get_function','set_block','get_block','cmd52','cmd53')),'lower completion count')
