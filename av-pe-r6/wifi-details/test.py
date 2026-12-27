#!/usr/bin/python3
"""Exercise final linked Thumb code, not a network or a Windows VM. Never synthesize an end-to-end PASS."""
import hashlib
import ipaddress
import json
from pathlib import Path
import runpy
import struct
import uuid
import pefile

HERE=Path(__file__).resolve().parent
arm=runpy.run_path(str(HERE.parents[1]/'cpu-gpu-check/test_arm.py'))
Machine, Binary, check = [arm[k] for k in ('Machine','Binary','check')]
meta=json.loads((HERE/'build.json').read_text()); image=(HERE/'WIFICHECK.EXE').read_bytes()
assert meta['reproducible_builds']==2 and meta['hardware_tested'] is False
# Binary checks the SHA, length, machine, Thumb entry and mapped code for every test symbol.
bin=Binary(image,dict(meta,symbols_rva=meta['symbol_rvas'],reproducible_build_sha256=[meta['sha256']]*2))

def call(m,name,*args,terminates=False):
    sp=arm['STACK']+7*arm['PAGE']; ret=arm['RET']
    for i,a in enumerate(args):
        if i<4:m.u.reg_write(arm['R'][i],a)
        else:m.setword(sp+(i-4)*4,a)
    m.u.reg_write(arm['SP'],sp);m.u.reg_write(arm['LR'],ret|1)
    m.u.emu_start(m.b.symbols[name]|1,ret,count=500000)
    if not terminates: check(m.u.reg_read(arm['PC'])==ret and m.u.reg_read(arm['SP'])==sp,name+' did not return normally')
    return m.u.reg_read(arm['R'][0])

GUID=lambda x:uuid.UUID(x).bytes_le
cls={1:GUID('a0a588a4-c46f-4b37-b7ea-c82fe89870c6'),2:GUID('4d36e972-e325-11ce-bfc1-08002be10318'),3:GUID('4d36e97d-e325-11ce-bfc1-08002be10318')}
ids={1:r'ACPI\MOCH0001',2:r'SD\VID_02D0&PID_4354&FN_1',3:r'SD\VID_02D0&PID_4354&FN_2'}
svcs={1:'mochawifi',2:'MochaWlan',3:'MochaSdio',4:'WlanSvc'}
guid='{42ddfd1c-1ba8-48a3-b5df-c85d528c673c}'

class Field(Machine):
    def __init__(self,scenario,linked=bin):
        super().__init__(linked); self.mode=scenario; self.stdout=b''; self.err=0; self.exit=None; self.queries=[]
        self.cm_calls=[]; self.prop_calls=[]
        self.api('memcpy',3,lambda dst,src,n: self.write(dst,self.read(src,n)) or dst)
        self.api('memcmp',3,lambda a,b,n:0 if self.read(a,n)==self.read(b,n) else 1)
        self.api('strlen',1,lambda p:len(self.string(p)))
        self.api('lstrlenW',1,lambda p:len(self.string(p,True)))
        self.api('lstrcmpiW',2,lambda a,b:self.string(a,True).lower()!=self.string(b,True).lower())
        self.api('WriteFile',5,self.write_stdout); self.api('ExitProcess',1,self.stop)
        self.api('GetLastError',0,lambda:self.err); self.api('SetLastError',1,lambda v:self.error(v,0))
        self.api('GetModuleHandleW',1,self.module); self.api('SetupDiGetDevicePropertyW',8,self.problem_status)
        self.api('SetupDiGetClassDevsW',4,self.bus);self.api('SetupDiEnumDeviceInfo',3,self.device)
        self.api('SetupDiGetDeviceRegistryPropertyW',7,self.property);self.api('SetupDiDestroyDeviceInfoList',1,lambda h:1)
        self.api('CM_Get_DevNode_Status',4,self.pnp); self.api('CM_Get_Parent',3,self.parent)
        self.api('OpenSCManagerW',3,lambda *a:4); self.api('OpenServiceW',3,self.svc)
        self.api('QueryServiceStatus',2,lambda h,p:self.setword(p+4,1 if self.mode=='svc-stopped' and h==14 else 4) or 1)
        self.api('CloseServiceHandle',1,lambda h:1)
        self.api('SetupDiOpenDevRegKey',6,lambda ds,d,*a:self.word(d+20))
        self.api('RegQueryValueExW',6,self.reg); self.api('RegCloseKey',1,lambda k:0);self.api('CLSIDFromString',2,self.guid)
        self.api('LoadLibraryExW',3,self.load);self.api('GetProcAddress',2,self.proc)
        self.api('WlanOpenHandle',4,lambda v,res,out,h: self.setword(out,2) or self.setword(h,0x88) or 0)
        self.api('WlanCloseHandle',2,lambda *a:0);self.api('WlanFreeMemory',1,lambda p:0)
        self.api('WlanEnumInterfaces',3,self.interfaces)
    def stop(self,c):self.exit=c;self.u.emu_stop()
    def write_stdout(self,h,p,n,done,over):
        assert (h,over)==(0xabc,0); raw=self.read(p,n)
        if ((self.mode=='stdout-failure' and raw==b'SDMMC1 host') or
            (self.mode=='diag-write-failure' and raw.startswith(b'PNP '))):self.setword(done,0);return 0
        self.stdout+=raw;self.setword(done,n);return 1
    def error(self,num,reply):self.err=num;return reply
    def bus(self,_,p,__,flags):
        assert flags==6
        if self.mode=='no-pnp-api':return self.error(5,0xffffffff)
        return {'ACPI':1,'SD':2}[self.string(p,True)]
    def device(self,h,i,d):
        matches=[1] if h==1 else [2,3]
        if self.mode=='host-missing' and h==1:matches=[]
        if self.mode=='f2-missing' and h==2:matches=[2]
        if self.mode=='duplicate-f1' and h==2:matches=[2,12,3]
        if i>=len(matches):return self.error(259,0)
        k=matches[i];assert self.word(d)==28
        role=2 if k==12 else k
        self.write(d+4,cls[3 if role==2 and self.mode in ('not-net-class','class-bad-cm') else role]);self.setword(d+20,k);return 1
    def property(self,h,d,prop,t,buf,cap,length):
        k=self.word(d+20); k=2 if k==12 else k
        if prop==1:
            s=ids[k]
            if k==2 and self.mode=='usb-identity':s=r'USB\VID_02D0&PID_4354&FN_1'
            if k==2 and self.mode=='partial-id':s+='XX'
            s+='\0';kind=7
        elif prop==4:
            s=svcs[k] if k!=2 or self.mode!='wrong-service' else 'OtherWlan';kind=1
        else:raise AssertionError(prop)
        raw=(s+'\0').encode('utf-16-le');assert len(raw)<=cap
        self.write(buf,raw);self.setword(length,len(raw));self.setword(t,kind);return 1
    def cm_value(self,k):
        if k==2:
            if self.mode in ('pnp-problem','optional-na','short-property','long-property','wrong-property-type','module-na','export-na','property-failed','zero-property','stdout-failure','diag-write-failure'):
                return (0,0x400,10)
            if self.mode in ('cm-na','cm-and-property-na','class-bad-cm'):return (13,0xffffffff,0xffffffff)
            if self.mode=='nostart':return (0,0,0)
            if self.mode=='flag-only':return (0,8|0x400,0)
            if self.mode=='problem-only':return (0,8,10)
        if self.mode=='multiple-problems':return {1:(0,2,0),2:(0,0x400,10),3:(0,8,31)}[k]
        if self.mode=='unsigned-limit' and k==1:return (0,0xffffffff,0xffffffff)
        return (0,8,0)
    def pnp(self,s,p,k,flags):
        assert flags==0; self.cm_calls.append(k);cr,f,v=self.cm_value(k)
        self.setword(s,f);self.setword(p,v);return cr
    def module(self,name):
        assert self.string(name,True)=='setupapi.dll';return 0 if self.mode=='module-na' else 0x55
    def proc(self,h,n):
        name=self.string(n)
        if h==0x55:
            assert name=='SetupDiGetDevicePropertyW';return 0 if self.mode=='export-na' else self.address(name)
        assert h==0x66 and name.startswith('Wlan');return self.address(name)
    def nt_value(self,k):
        # success, property type, actual required bytes, 32-bit pattern
        if self.mode=='unsigned-limit' and k==1:return (1,0x18,4,0xffffffff)
        if self.mode=='multiple-problems':return (1,0x18,4,0xc0000100+k)
        if self.mode=='duplicate-f1' and k in (2,12):return (1,0x18,4,k)
        if self.mode=='nt-not-a-gate' and k==2:return (1,0x18,4,0xc0000001)
        if k!=2 or self.mode in ('optional-na','cm-and-property-na'):return (0,0x18,4,0xdeadbeef)
        if self.mode=='short-property':return (1,0x18,3,0xc0000001)
        if self.mode=='long-property':return (1,0x18,8,0xc0000001)
        if self.mode=='wrong-property-type':return (1,7,4,0xc0000001)
        if self.mode=='property-failed':return (0,0x18,4,0xbad00001)
        if self.mode=='zero-property':return (1,0x18,4,0)
        return (1,0x18,4,0xc0000001)
    def problem_status(self,h,d,key,typ,buf,cap,n,flags):
        k=self.word(d+20);assert h==(1 if k==1 else 2) and cap==4 and not flags
        assert self.read(key,20)==GUID('4340a6c5-93fa-4706-972c-7b648008a5a7')+struct.pack('<I',12)
        self.prop_calls.append(k);success,t,size,v=self.nt_value(k)
        self.setword(typ,t);self.setword(n,size);self.setword(buf,v);return self.error(0 if success else 1168,success)
    def parent(self,out,node,flags):
        parent={2:6,3:6,6:1}
        if self.mode=='wrong-siblings':parent[3]=7
        if self.mode=='wrong-host':parent[6]=9
        if node not in parent:return 13
        self.setword(out,parent[node]);return 0
    def svc(self,h,ptr,access):
        s=self.string(ptr,True);self.queries.append(s);assert access==4
        return 10+next(k for k,v in svcs.items() if v==s)
    def reg(self,k,name,_,t,buf,plen):
        k=2 if k==12 else k; s=self.string(name,True);self.queries.append(s)
        if s=='DriverVersion':v='0.2.0.1' if (self.mode=='old-f1' and k==2 or self.mode=='old-f2' and k==3) else '0.2.0.2'
        elif s=='NetCfgInstanceId' and k==2:v=guid if self.mode!='no-f1-guid' else 'bad'
        else:raise AssertionError((k,s))
        raw=(v+'\0').encode('utf-16-le');assert len(raw)<=self.word(plen)
        self.write(buf,raw);self.setword(plen,len(raw));self.setword(t,1);return 0
    def guid(self,src,dst):
        assert self.string(src,True)==guid;self.write(dst,GUID(guid));return 0
    def load(self,dll,file,flags):
        assert self.string(dll,True)=='wlanapi.dll' and file==0 and flags==0x800
        if self.mode=='no-pe-stack':return self.error(126,0)
        return 0x66
    def interfaces(self,h,res,out):
        assert h==0x88;addr=self.alloc(560);self.setword(addr,1);self.write(addr+8,GUID(guid) if self.mode!='other-wlan-guid' else bytes(16));self.setword(addr+8+16+512,4);self.setword(out,addr);return 0

scenarios={
 'host-missing':(1,'SDMMC1 host absent'),'f2-missing':(1,'F2 transport absent'),
 'duplicate-f1':(1,'F1 miniport absent or ambiguous'),'not-net-class':(1,'wrong board device class'),
 'usb-identity':(1,'F1 miniport absent'),'partial-id':(1,'F1 miniport absent'),
 'wrong-service':(1,'board driver not bound'),'pnp-problem':(1,'board device not started'),
 'old-f1':(1,'not frozen version 0.2.0.2'),'old-f2':(1,'not frozen version 0.2.0.2'),
 'wrong-siblings':(1,'different parents'),'wrong-host':(1,'not under board SDMMC1'),
 'no-pnp-api':(2,'present-device enumeration unavailable'),'no-f1-guid':(2,'F1 NetCfgInstanceId unavailable'),
 'svc-stopped':(2,'WlanSvc unavailable'),'no-pe-stack':(2,'Native Wi-Fi API missing'),
 'other-wlan-guid':(1,'no unique Native Wi-Fi interface for board F1'),'disconnected':(2,'pre-connect board Wi-Fi')}

def differential():
    frozen=HERE.parent/'wifi'; oldmeta=json.loads((frozen/'build.json').read_text())
    frozen_sha='c3a80db65b635a0f7b637b3415d3e42f2249ba806f2c3ce2a41d531bf5d94239'
    assert oldmeta['sha256']==frozen_sha
    old=Binary((frozen/'WIFICHECK.EXE').read_bytes(),dict(oldmeta,symbols_rva=oldmeta['symbol_rvas'],reproducible_build_sha256=[frozen_sha]*2))
    equal=['main.c','check.h','radio.c','ip.c']
    for src in equal:
        assert (HERE/src).read_bytes()==(frozen/src).read_bytes() and hashlib.sha256((HERE/src).read_bytes()).hexdigest()==oldmeta['sources'][src]
    assert not any('SetupDiGetDevicePropertyW' in names for names in meta['static_imports'].values())
    assert b'SetupDiGetDevicePropertyW\0' in image and 'SetupDiGetDevicePropertyW' in meta['optional_pnp']
    extra=['cm-na','cm-and-property-na','class-bad-cm','nt-not-a-gate','nostart','flag-only','problem-only',
           'multiple-problems','unsigned-limit','optional-na','short-property','long-property','wrong-property-type',
           'module-na','export-na','property-failed','zero-property','stdout-failure','diag-write-failure']
    samples={}
    for mode in [*scenarios,*extra]:
        ref=Field(mode,old); new=Field(mode,bin)
        for f in (ref,new):call(f,'mainCRTStartup',terminates=True)
        raw=new.stdout.splitlines(keepends=True); output=[s for s in raw if s.startswith(b'PNP ')]
        check(new.exit==ref.exit and b''.join(s for s in raw if not s.startswith(b'PNP '))==ref.stdout,('legacy',mode))
        check(raw[-1:]==ref.stdout.splitlines(keepends=True)[-1:] and ref.exit is not None and ref.exit!=0,('verdict',mode))
        nodes=[k for k in [1,2,3] if not (mode=='no-pnp-api' or (k==1 and mode=='host-missing') or
                    (k==2 and mode in ('usb-identity','partial-id')) or (k==3 and mode=='f2-missing'))]
        if mode=='duplicate-f1':nodes=[1,2,12,3]
        check(new.cm_calls==nodes,('CM count/order',mode,new.cm_calls))
        check(new.prop_calls==([] if mode in ('module-na','export-na') else nodes),('property count/order',mode))
        for_prebinding=mode in ('not-net-class','wrong-service','class-bad-cm')
        check(ref.cm_calls==[k for k in nodes if not (k==2 and for_prebinding)],('old CM count',mode))
        expected=[]
        for k in nodes:
            rc,flags,problem=new.cm_value(k); ok,t,n,nt=new.nt_value(k); role={1:'HOST',2:'F1',12:'F1',3:'F2'}[k]
            f='NA' if rc else f'0x{flags:08x}'; p='NA' if rc else str(problem)
            val=f'0x{nt:08x}' if ok and t==0x18 and n==4 and mode not in ('module-na','export-na') else 'NA'
            expected.append(f'PNP {role} flags={f} problem={p} status={val}\r\n'.encode('ascii'))
        if mode=='diag-write-failure':expected=[]
        check(output==expected,('PNP protocol',mode,expected,output))
        if mode in ('stdout-failure','diag-write-failure'):
            check(new.exit==(2 if mode=='stdout-failure' else 1) and raw[-1].startswith(b'WIFI FAIL:'),('stdout gate',mode))
        samples[mode]={'exit':new.exit,'last_line':raw[-1].decode('ascii').strip(),
                       'diagnostic_lines':[x.decode('ascii').strip() for x in output]}
    return {'sha256':frozen_sha,'identical_source_files':equal,'byte_identical_without_diagnostic_lines':len(samples),'cases':samples}

def main():
    compared=differential()
    ends={}
    for name,(code,reason) in scenarios.items():
        m=Field(name);call(m,'mainCRTStartup',terminates=True);msg=m.stdout.decode('ascii');last=msg.splitlines()[-1]
        check(m.exit==code and last.startswith('WIFI '+('FAIL' if code==1 else 'UNTESTABLE')+': ') and reason in last,(name,m.exit,last))
        check('WIFI PASS' not in msg and guid not in msg and not any(s in msg for s in ids.values()),'Unsafe output')
        ends[name]={'exit':m.exit,'last_line':last}
    def addr(s):return int.from_bytes(ipaddress.IPv4Address(s).packed,'little')
    def pair(m,s,d,p):return bool(call(m,'peer_pair',addr(s),addr(d),p))
    m=Field('helper');pairs=[('192.168.7.20','192.168.7.1',24,True),('192.168.7.20','192.168.7.20',24,False),
        ('192.168.7.20','192.168.8.1',24,False),('192.168.7.20','192.168.7.255',24,False),('192.168.7.20','192.168.7.0',24,False),
        ('127.0.0.2','127.0.0.1',8,False),('169.254.7.20','169.254.7.1',16,False),('224.0.0.20','224.0.0.1',24,False),
        ('0.0.0.20','0.0.0.1',24,False),('192.168.7.20','192.168.7.1',0,False),('192.168.7.20','192.168.7.1',32,False),
        ('10.1.1.0','10.1.1.1',31,True)]
    for s,d,p,expected in pairs:check(pair(m,s,d,p)==expected,(s,d,p))
    nonce=bytes(range(32));data=m.alloc(160);challenge=m.alloc(32,nonce);gw=addr('192.168.7.1');m.write(data+64,nonce)
    base=[1,0,gw,gw,data,128,data+64,32,challenge]
    def echo(args):return bool(call(m,'echo_evidence',*args))
    check(echo(base),'parser rejected an exactly matching buffer')
    invalid={'no reply':(0,0),'duplicate replies':(0,2),'ICMP unreachable':(1,11003),'wrong responder':(2,gw+1),'wrong target':(3,gw+1),
             'undersized response':(5,32),'pointer before buffer':(6,data-4),'overlap header':(6,data+8),'end overflow':(6,data+100),
             'null pointer':(6,0),'wrap attempt':(6,0xfffffffc),'short payload':(7,31),'long payload':(7,33)}
    for name,(index,value) in invalid.items():
        bad=base.copy();bad[index]=value;check(not echo(bad),name)
    m.write(data+64,b'\xff'+nonce[1:]);check(not echo(base),'wrong nonce accepted')
    report={'scope':'linked ARMNT instruction / mocked system API contracts only; no Windows boot, devices or RF',
            'sha256':meta['sha256'],'bytes':len(image),'entrypoint_negative_cases':ends,'peer_pair_cases':len(pairs),
            'echo_buffer_cases':len(invalid)+2,'field_success_simulated':False,'physical_results':None,'baseline_comparison':compared}
    (HERE/'tests.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n')
    print(f"{compared['byte_identical_without_diagnostic_lines']} new/frozen linked output and exit comparisons passed.")
    print(f'{len(ends)} entry-point negative cases; {len(pairs)} route peer cases; {len(invalid)+2} reply parser cases. No radio tested.')
if __name__=='__main__':main()
