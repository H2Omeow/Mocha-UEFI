"""Execute build 15035's MMDevAPI event 65 writer in memory, never Windows or ETW.

measure(raw_mmdevapi) checks the DLL hash/version, runs its provider registration,
level/keyword callback, common updater and four-descriptor EventWrite wrapper. OS
imports, COM objects, the registry and notification helpers are fixture boundaries.
"""
from pathlib import Path
import runpy
import struct
from uuid import UUID

S = runpy.run_path(str(Path(__file__).with_name('state15035.py')))
Store, Image, words, put, eq, wide, wput = (S[k] for k in ('Store','Image','words','put','eq','wide','wput'))
EP, IDS, STORE, PRIV, TOP, SP, LR, R7 = (S[k] for k in ('EP','IDS','STORE','PRIV','TOP','SP','LR','R7'))
ID2, NAME = S['DATA']+0x1100, S['DATA']+0x1300
AUDIO = UUID('ae4bd3be-f36f-45b6-8d21-bdd6fb832853')
ENDPOINT = UUID('1be09788-6894-4089-8586-9a2a6c265ac5')
NAMEKEY = UUID('b3f8fa53-0004-438e-9003-51a46e139bfc').bytes_le + struct.pack('<I',6)
REGHANDLE = (0x65c001,0x12345678)  # Synthetic 64-bit handle, returned only by EventRegister.
DESC = (65,0,16,4,56,129,0x4000000000000000)
FIELDS = ('DeviceName','DeviceId','flow','NewState')
FRIENDLY = 'Fixture device name'


def public(raw):
    if raw & 0x60000000:
        return 4
    if raw & 0x10000000:
        return 4 if raw & 15 == 4 else 2
    return raw


class Probe(Store):
    IMPORTS = dict(Store.IMPORTS, EventWrite=0x4d2a4, EventRegister=0x4d2a8)

    def __init__(self, image, old, flow, named, set_error, id_error, write_status):
        super().__init__(image, raw=old, set_error=set_error)
        self.flow, self.named, self.id_error, self.write_status = flow, named, id_error, write_status
        domain = ('Render','Capture')[flow]
        self.path = S['PATH'].replace('Render',domain)
        self.ident = '{0.0.%d.00000000}.' % flow + S['NAME']
        self.order, self.payloads, self.notice_states = [], [], []
        for addr, text in ((IDS,self.ident),(ID2,self.ident),(NAME,FRIENDLY)):
            wput(self.u,addr,text)
        put(self.u,words(self.u,STORE)[0]+5*4,self.stub('GetNameValue'))

    def provider(self, level):
        eq(self.invoke(0x252f4,()),0,'register provider')
        # ARM EABI aligns the first 64-bit keyword mask onto the stack after r2.
        put(self.u,TOP,0,0x40000000,0,0,0,self.b.base+0x483a0)
        self.invoke(0x384f0,(0,1,level,0))
        enabled = bool(words(self.u,self.b.base+0x48d80)[0] & 0x10)
        eq(enabled,level>=4,'real callback selects event 65 at level 4, not 3')
        return enabled

    def dispatch(self, name):
        u, b = self.u, self.b
        a,v,c,d = self.args()
        sp = u.reg_read(SP)
        ret = (u.reg_read(LR)&~1)-b.base
        if name=='EventRegister':
            eq((ret,a-b.base,v-b.base,c-b.base,d-b.base),
               (0x25314,0x3d54,0x384f1,0x483a0,0x48b48),'provider registration arguments')
            eq(bytes(u.mem_read(a,16)),AUDIO.bytes_le,'real provider GUID')
            put(u,d,*REGHANDLE); return 0
        if name=='FormatKnownPathOrGuid' and self.flow:
            eq((ret,wide(u,c),wide(u,d),[wide(u,p) for p in words(u,sp,2)]),
               (0xe1d0,'%s\\%s\\%s\\',self.path.split('\\Audio')[0],['Audio','Capture']),'capture path parts')
            wput(u,a,self.path[:-len(S['NAME'])]); return 0
        if name=='RegOpenKeyExW' and self.flow:
            eq((ret,a,wide(u,v),c,d),(0xe2a0,S['HKLM'],self.path,0,0x2011f),'open capture fake key')
            self.handles.add(S['HANDLE']); put(u,words(u,sp)[0],S['HANDLE']); return 0
        if name=='RegSetValueExW':
            self.order.append('set_attempt'); return super().dispatch(name)
        if name=='EndpointQI':
            eq(bytes(u.mem_read(v,16)),ENDPOINT.bytes_le,'IID_IMMEndpoint'); return super().dispatch(name)
        if name=='GetFlow':
            eq((ret,a,v),(0xe31c,PRIV,u.reg_read(R7)+0x10),'GetDataFlow writer slot')
            put(u,v,self.flow); return 0
        if name=='GetId' and ret!=0xe05a:  # Earlier GetId is used to locate the registry key.
            eq((ret,a,v),(0xe41e,EP,u.reg_read(R7)+8),'event GetId writer slot')
            self.order.append('get_id')
            if not self.id_error: put(u,v,ID2)
            return self.id_error
        if name=='CoTaskMemFree':
            eq(a in (IDS,ID2),True,'only the two fake GetId buffers'); return 0
        if name=='DefaultRoleSnapshot':
            eq((a,v,words(u,c,3)),(PRIV,self.flow,(0,0,0)),'fixture no default endpoints'); return 0
        if name=='StateNotify':
            eq((ret,v),(0xe46e,ID2),'notification uses the very same GetId buffer')
            self.order.append('state_notify'); self.notice_states.append(c); return 0
        if name=='DefaultRoleNotify':
            eq((ret,a,v,d),(0xe49e,0x400,self.flow,0),'default endpoint notification')
            self.order.append('role_notify_'+str(c)); return 0
        if name=='OpenProps':
            if ret==0xe3b0:  # Optional active timestamp leg, not used for payloads.
                eq((a,v),(EP,1),'timestamp write access'); return 0x80004002
            eq((ret,a,v),(0xe4d4,EP,0),'optional name read')
            if self.named: put(u,c,STORE); return 0
            return 0x80004002
        if name=='GetNameValue':
            eq((ret,a,bytes(u.mem_read(v,20))),(0xe4f0,STORE,NAMEKEY),'name PROPERTYKEY')
            put(u,c,31,0,NAME,0); return 0  # VT_LPWSTR
        if name=='EventWrite':
            eq((ret,a,v,c-b.base,d),(0x398a6,*REGHANDLE,0x9c38,4),'EventWrite handle, descriptor, count')
            eq(struct.unpack('<HBBBBHQ',u.mem_read(c,16)),DESC,'full EventDescriptor')
            array, = words(u,sp)
            payload = []
            for i in range(4):
                ptr,hi,size,reserved = words(u,array+16*i,4)
                eq((hi,reserved),(0,0),'ARM32 data pointer upper bits and reserved')
                if i<2:
                    eq(ptr,(NAME if self.named else b.base+0x9f18,ID2)[i],'actual string pointer identity')
                    value = wide(u,ptr)
                    eq(size,len((value+chr(0)).encode('utf-16le')),'count includes UTF-16 terminator')
                else:
                    eq(size,4,'DWORD payload length'); value, = words(u,ptr)
                payload.append(value)
            self.order.append('event_write'); self.payloads.append(dict(zip(FIELDS,payload)))
            return self.write_status
        return super().dispatch(name)


def measure(raw_mmdevapi: bytes):
    """Return JSON-compatible pinned measurements; mismatched DLL or behavior raises."""
    image = Image('MMDevAPI.dll',raw_mmdevapi)
    # The state notification helper is a callback in replay. Independently check
    # its call to the submitter and that submitter's imported EtwSendNotification.
    eq(image.image[0xbda0:0xbda8],bytes.fromhex('0021 2046 09f030fc'),'state notification -> 0x15608')
    eq(image.image[0x15682:0x15698],bytes.fromhex('4df26834 c1f20404 0023 3a46 2468 4946 3846 0093 a047'),
       'notification submitter loads IAT and calls it at 0x15696')
    eq(image.imports[b'EtwSendNotification'],image.base+0x4d368,'pinned notification import')
    cases = []
    def case(label, old, bits, *, mask=15, flow=0, named=True, notify=True, level=4,
             set_error=0, id_error=0, write_status=0):
        p = Probe(image,old,flow,named,set_error,id_error,write_status)
        enabled = p.provider(level)
        hr = p.invoke(0xe214,(EP,mask,bits,int(notify)))
        raw = (old & ~mask) | bits
        changed = old!=raw
        stored = changed and not set_error
        after_id = stored and not id_error
        notice = after_id and notify
        sent = after_id and enabled
        order = (['set_attempt'] if changed else []) + (['get_id'] if stored else [])
        if notice: order += ['state_notify','role_notify_0','role_notify_1','role_notify_2']
        if sent: order.append('event_write')
        eq((hr,p.handles),(0x80070000|set_error if changed and set_error else id_error if stored else 0,set()),label+' return/handles')
        eq(p.order,order,label+' operation order')
        eq([r['data'] for r in p.events if r['op']=='set'],[S['hx'](raw)] if changed else [],label+' raw write')
        eq((p.raw,p.notice_states),(raw if stored else old,[public(raw)] if notice else []),label+' actual stored/notice states')
        expected = (FRIENDLY if named else 'UNKNOWN',p.ident,flow,public(raw))
        eq(p.payloads,[dict(zip(FIELDS,expected))] if sent else [],label+' exact event payloads')
        cases.append(dict(case=label,old=S['hx'](old),clear_mask=S['hx'](mask),set_bits=S['hx'](bits),
                          stored=S['hx'](p.raw),notify=notify,provider_level=level,enabled=enabled,
                          set_error=set_error,get_id_error=S['hx'](id_error),event_write_status=write_status,
                          hr=S['hx'](hr),order=p.order,events=p.payloads))

    case('render_changed',1,4)
    case('capture_no_notify_name_fallback',4,8,flow=1,named=False,notify=False)
    case('active',4,1)
    case('changed_raw_same_public',0x20000001,4)
    case('private_disabled',1,0x10000000,mask=0x10000000)
    case('private_disabled_notpresent',0x10000001,4)
    case('raw_equal',4,4)
    case('level3_filters_event',1,4,level=3)
    case('write_denied',1,4,set_error=5)
    case('get_id_failed_after_write',1,4,id_error=0x80004005)
    case('event_write_failure_ignored',1,4,write_status=5)
    return dict(schema='mocha-event65-emitter-15035-v1',image='MMDevAPI.dll',sha256=S['ABI']['SHA']['MMDevAPI.dll'],
                provider=str(AUDIO),descriptor_hex=image.image[0x9c38:0x9c48].hex(),field_order=list(FIELDS),
                rvas=dict(register='0x25312',common_updater='0xe214',reg_query='0xe2d4',normalize='0xe1f8/0x29d0c',
                          raw_equal_branch='0xe302',get_flow='0xe31a',set_dword='0xe362',get_id='0xe41c',
                          notify='0xe46a',default_role_notify='0xe49a',event_gate='0xe504',wrapper_call='0xe528',
                          descriptor='0x9c38',event_write='0x398a4',event_write_iat='0x4d2a4'),
                cases=cases,limits='Synthetic imports and notification boundaries, not a board event, registry change, or callback delivery.')
