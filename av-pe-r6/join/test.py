#!/usr/bin/python3
"""Exercise the linked GUI PE in memory. Never open a radio, network or device."""
import json, uuid
from xml.etree import ElementTree as ET
from test_support import GUI, HERE, BTN, CLOSE, SSID, KEY, wide, load

BOARD=uuid.UUID('12345678-abcd-4321-beef-1234567890ab')
OTHER=uuid.UUID('abcdef01-0000-4321-abab-ffeeddccbbaa')
NET=uuid.UUID('4d36e972-e325-11ce-bfc1-08002be10318').bytes_le
HID='SD'+chr(92)+'VID_02D0&PID_4354&FN_1'

class Wifi(GUI):
    def __init__(self,b,c):
        super().__init__(b,c); self.err=0; self.q=[]
        api=self.api; api('GetLastError',0,lambda:self.err); api('RegCloseKey',1,lambda h:0)
        api('SetupDiDestroyDeviceInfoList',1,lambda h:1); api('WlanFreeMemory',1,lambda p:None)
        for fn,n,name in [(self.enum_sd,4,'SetupDiGetClassDevsW'),(self.device,3,'SetupDiEnumDeviceInfo'),
            (self.ids,7,'SetupDiGetDeviceRegistryPropertyW'),(self.status,4,'CM_Get_DevNode_Status'),
            (self.parent,3,'CM_Get_Parent'),(self.parent_id,4,'CM_Get_Device_IDW'),(self.key,6,'SetupDiOpenDevRegKey'),
            (self.reg,6,'RegQueryValueExW'),(self.open,4,'WlanOpenHandle'),(self.close,2,'WlanCloseHandle'),
            (self.interfaces,3,'WlanEnumInterfaces'),(self.query,7,'WlanQueryInterface'),(self.connect,4,'WlanConnect')]: api(name,n,fn)
    def enum_sd(self,cls,enum,w,flags): assert (cls,self.string(enum,True),w,flags)==(0,'SD',0,6); return 11
    def device(self,h,i,p):
        n=0 if self.case=='absent' else 2 if self.case=='dup-dev' else 1
        if i>=n: self.err=5 if self.case=='partial-list' else 259; return 0
        assert self.word(p)==28; self.write(p+4,bytes(16) if self.case=='class' else NET); self.setword(p+20,77); return 1
    def ids(self,h,p,kind,typ,out,cap,n):
        assert kind==1; v=wide(HID+('X' if self.case=='partial-id' else ''))+(b'' if self.case=='bad-multi' else bytes(2))
        assert len(v)<=cap; self.setword(typ,7); self.write(out,v); self.setword(n,len(v)); return 1
    def status(self,s,p,node,flags): self.setword(s,0x400 if self.case=='driver-down' else 8); self.setword(p,0); return 0
    def parent(self,out,node,flags):
        if node!=77: return 13
        self.setword(out,33); return 0
    def parent_id(self,node,out,n,flags):
        assert node==33 and n>=20; self.write(out,wide(chr(92).join(('ACPI','OTHER000' if self.case=='other-host' else 'MOCH0001','1')))); return 0
    def key(self,h,p,scope,profile,kind,access): assert (scope,profile,kind,access)==(1,0,2,1); return 12
    def reg(self,h,name,res,typ,out,n):
        assert h==12 and self.string(name,True)=='NetCfgInstanceId' and self.word(n)==78
        v=wide('{'+str(OTHER if self.case=='wrong-guid' else BOARD)+'}'); self.write(out,v); self.setword(typ,1)
        self.setword(n,len(v)-(2 if self.case=='bad-guid' else 0)); return 0
    def open(self,v,res,neg,handle):
        self.nwl+=1
        if self.case=='svc-down': return 1062
        self.setword(neg,2); self.setword(handle,13); self.wlan=True; return 0
    def close(self,h,r): assert self.wlan and h==13; self.wlan=False; return 0
    def interfaces(self,h,res,out):
        gs=[OTHER,BOARD] if self.case=='foreign-first' else [BOARD,BOARD] if self.case=='dup-wlan' else [BOARD]
        p=self.alloc(8+532*len(gs)); self.setword(out,p); self.setword(p,len(gs))
        for i,g in enumerate(gs):
            z=p+8+532*i; self.write(z,g.bytes_le)
            self.setword(z+528,1 if self.case in ('existing','same') or g==OTHER else 5 if self.case=='busy' else 4)
        return 0
    def query(self,h,g,op,res,n,data,vt):
        assert self.wlan and self.read(g,16)==BOARD.bytes_le and h==13; self.q.append(op)
        if op==7:
            if not self.calls and self.case not in ('existing','same','early-current'):
                return 5 if self.case=='unknown-current' else 5023
            p=self.alloc(604); self.setword(n,604); self.setword(data,p); self.setword(p,1)
            v='UNRELATED' if self.case in ('existing','late-other','early-current') else SSID
            self.setword(p+520,len(v)); self.write(p+524,v.encode()); self.setword(p+556,1)
            self.setword(p+588,1); self.setword(p+592,0); self.setword(p+596,7); self.setword(p+600,2 if self.case=='late-cipher' else 4); return 0
        assert op==6
        if self.case=='state-error': return 5
        st=4 if not self.calls or self.case=='timeout' else 1
        if self.case=='late-busy' and not self.calls: st=5
        p=self.alloc(4); self.setword(p,st); self.setword(n,2 if self.case=='short-state' else 4); self.setword(data,p); return 0
    def connect(self,h,g,p,res):
        assert self.wlan and h==13 and self.read(g,16)==BOARD.bytes_le and not res and self.q==[7,6] and not self.calls
        assert [self.word(p+i) for i in (0,8,12,16,20)]==[1,0,0,1,0]
        self.xml=self.word(p+4); root=ET.fromstring(self.string(self.xml,True)); ns='{http://www.microsoft.com/networking/WLAN/profile/v1}'
        nodes={e.tag.removeprefix(ns):e.text for e in root.iter()}; assert root.tag==ns+'WLANProfile'
        assert [x.text for x in root.iter(ns+'name')]==[SSID,SSID]
        assert all(nodes[k]==v for k,v in {'connectionType':'ESS','connectionMode':'manual','nonBroadcast':'false','authentication':'WPA2PSK',
            'encryption':'AES','useOneX':'false','keyType':'passPhrase','protected':'false','keyMaterial':KEY}.items())
        self.calls+=1; return 50 if self.case=='rejected' else 0

CASES={
    'args':(0,None),'no-click':(0,'Ready.'),'rng':(0,'Windows could not create'),'absent':(0,'not found'),
    'dup-dev':(0,'More than one'),'partial-list':(0,'Incomplete'),'class':(0,'not a network adapter'),
    'partial-id':(0,'not found'),'bad-multi':(0,'Cannot verify SD'),'driver-down':(0,'driver is not ready'),
    'other-host':(0,'not under'),'wrong-guid':(0,'No unique'),'bad-guid':(0,'Cannot verify the board interface GUID'),
    'dup-wlan':(0,'No unique'),'svc-down':(0,'AutoConfig is unavailable'),'busy':(0,'busy'),
    'existing':(0,'Another connection'),'same':(0,'Associated with this WPA2'),'early-current':(0,'Cannot confirm'),
    'unknown-current':(0,'Cannot confirm'),'state-error':(0,'Cannot verify the board interface state'),
    'short-state':(0,'Cannot verify the board interface state'),'late-busy':(0,'busy'),
    'rejected':(1,'rejected'),'no-timer':(1,'status monitoring is unavailable'),'foreign-first':(1,'Associated with this WPA2'),
    'late-other':(1,'Another connection'),'late-cipher':(1,'Another connection'),'timeout':(1,'No association confirmed'),
}

def main():
    b,digest=load(); passed=[]
    for c,(n,reason) in CASES.items():
        m=Wifi(b,c)
        try:
            m.start()
            if c!='args':
                m.screen(); assert (SSID in m.drawing)==(c!='rng') and (KEY in m.drawing)==(c!='rng')
                m.msg(6,0); m.screen(); assert SSID not in m.drawing and KEY not in m.drawing
                m.msg(0x111,101,BTN); m.msg(6,1); m.msg(0x111,101,CLOSE); m.msg(0x113,1); assert not m.calls and not m.nwl
                if c!='no-click': m.msg(0x111,101,BTN)
                if m.xml: assert KEY.encode('utf-16-le') not in m.read(m.xml,768*2)
                if m.timer: m.msg(0x111,101,BTN); m.now+=60001; m.msg(0x113,1)
                text=m.screen(); assert not m.timer and reason in text and m.calls==n,(text,m.calls)
                m.end(); assert m.calls==n
        except Exception as e:
            raise AssertionError('ARM fixture failed: '+c) from e
        passed.append(c)
    out={'sha256':digest,'scope':'linked ARMNT GUI with in-memory Windows API fixtures; no radio','cases':passed,'physical_results':None}
    (HERE/'tests.json').write_text(json.dumps(out,indent=2)+chr(10)); print(len(passed),'linked ARMNT scenarios passed; no physical association tested.')

if __name__=='__main__': main()
