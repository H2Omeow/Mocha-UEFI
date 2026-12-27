"""Bounded ARMNT replay of ordinary endpoint creation, state changes and removal.

Only the supplied hash-pinned images execute, in separate Unicorn address spaces.
Registry imports act on ONE Python object, never on a real hive. COM, allocation,
formatting and notification boundaries are supplied. The common updater, its
read/modify/write and error tests, and the manager methods themselves run as Thumb.
"""
from collections import Counter
from pathlib import Path
import runpy
from uuid import UUID

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_R0 as R0, UC_ARM_REG_R1 as R1, UC_ARM_REG_R2 as R2,
                               UC_ARM_REG_R3 as R3, UC_ARM_REG_R4 as R4, UC_ARM_REG_R6 as R6,
                               UC_ARM_REG_R7 as R7, UC_ARM_REG_R8 as R8,
                               UC_ARM_REG_R9 as R9, UC_ARM_REG_R10 as R10, UC_ARM_REG_LR as LR,
                               UC_ARM_REG_PC as PC, UC_ARM_REG_SP as SP)

ABI = runpy.run_path(str(Path(__file__).resolve().parents[1]/'audio-host-decision/inputs.py'))
Image, machine, put, words, eq = (ABI[k] for k in ('Image','machine','put','words','eq'))
DATA, TOP, STOP = (ABI[k] for k in ('DATA','TOP','STOP'))
GUID = UUID('12345678-89ab-4cde-8123-456789abcdef')
NAME = '{' + str(GUID) + '}'
ID = '{0.0.0.00000000}.' + NAME
PATH = r'SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render' + '\\' + NAME
HKLM, HANDLE, PROPS = 0x80000002, 0x101, 0x102
EP, BACK, PRIV, STORE, MAN, OUT, IDS = (DATA+n for n in (0x100,0x200,0x400,0x500,0x700,0x800,0x900))
E_FAIL, DENIED, INVALID = 0x80004005, 0x80070005, 0x80070057
VBASE, SET, CREATE, REMOVE, CLEAR = 0x11a4, 0xe7d0, 0x39010, 0x39690, 0x39550
MM_SLOTS = {0x0c:CREATE,0x10:REMOVE,0x18:SET,0x2c:CLEAR}


def hx(v):
    return None if v is None else f'0x{v:08x}'


def wide(u, ptr):
    raw = bytearray()
    for i in range(261):
        pair = u.mem_read(ptr+2*i, 2)
        if pair == b'\x00\x00':
            return raw.decode('utf-16-le')
        raw += pair
    raise ValueError('unbounded fixture string')


def wput(u, ptr, text):
    u.mem_write(ptr, (text+chr(0)).encode('utf-16-le'))


class Calls:
    """Synthetic API callbacks at unmapped-to-Windows, fixture-only addresses."""
    def __init__(self, image):
        self.b, self.u, self.stubs = image, machine(image), {}

    def stub(self, name):
        ptr = STOP + 8*(len(self.stubs)+1)
        self.stubs[ptr] = name
        self.u.mem_write(ptr, bytes.fromhex('7047'))  # BX LR; no DLL code is modified.
        return ptr | 1

    def args(self):
        return tuple(self.u.reg_read(r) for r in (R0,R1,R2,R3))

    def invoke(self, entry, args):
        u = self.u
        eq(u.reg_read(SP),TOP,'caller stack at entry')
        for reg,v in zip((R0,R1,R2,R3),args):
            u.reg_write(reg,v)
        u.reg_write(LR,STOP|1)
        u.emu_start((self.b.base+entry)|1,STOP,count=40000)
        eq((u.reg_read(PC),u.reg_read(SP)),(STOP,TOP),'bounded return with balanced stack')
        return u.reg_read(R0)


class Store(Calls):
    # These named operations are returned by fixture code, not replayed internally.
    HELPERS = {0x1e370:'FormatKnownPathOrGuid',0x103c0:'Allocate',0x32038:'ConstructBackend',
               0x1b3e4:'ConstructEndpoint',0x1b320:'GetCreatedInterface',0x1b270:'DropCreatedRef',
               0xf7cc:'AcquirePolicy',0xc28c:'DefaultRoleSnapshot',0xbf4c:'DefaultRoleNotify',
               0xbd60:'StateNotify',0x3a6ac:'RemovalNotify',0x3a614:'ClearNotify',0x1aea0:'EndpointIdForClear'}
    IMPORTS = {'RegOpenKeyExW':0x4d160,'RegQueryValueExW':0x4d158,'RegSetValueExW':0x4d164,
               'RegCreateKeyExW':0x4d16c,'RegDeleteTreeW':0x4d150,'RegCloseKey':0x4d154,
               'CoCreateGuid':0x4f030,'CoTaskMemFree':0x4f040,'GetSystemTime':0x4d218,
               'PropVariantClear':0x4f008,'wcslen':0x4d2cc,'wcstoul':0x4d318,'wcsncmp':0x4d360}

    def __init__(self, image, *, raw=None, exists=True, typ=4, size=4, open_error=0,
                 query_error=0, set_error=0, delete_error=0, policy_error=0):
        super().__init__(image)
        self.exists, self.raw, self.typ, self.size = exists, raw, typ, size
        self.open_error, self.query_error = open_error, query_error
        self.set_error, self.delete_error, self.policy_error = set_error, delete_error, policy_error
        self.initial = self.snapshot()
        self.events, self.updates, self.boundaries, self.reached = [], [], Counter(), Counter()
        self.handles = set()
        u, b = self.u, self.b
        eq(b.words(0x48000),(b.base+0x48000,),'inactive tracing')
        eq(b.words(0x4d39c),(b.base+0xd401,),'held indirect call dispatch')
        for offset, entry in MM_SLOTS.items():
            eq(b.words(VBASE+offset),(b.base+entry+1,),'manager vtable')
        for name,rva in self.IMPORTS.items():
            eq(b.imports[name.encode()],b.base+rva,'pinned import '+name)
            put(u,b.base+rva,self.stub(name))
        # Payloads for endpoint/get-id/property-store boundaries are deliberately unrelated to Mocha.
        for obj,slots in ((EP,{0:'EndpointQI',2:'Release',4:'OpenProps',5:'GetId'}),
                          (BACK+4,{2:'Release',4:'OpenProps'}),
                          (PRIV,{2:'Release',3:'GetFlow'}),(STORE,{2:'Release',6:'CreateStamp'})):
            vt = obj+0x40
            put(u,obj,vt)
            for slot,name in slots.items():
                put(u,vt+4*slot,self.stub(name))
        put(u,EP+0x10,BACK+4)
        put(u,MAN,b.base+VBASE)
        wput(u,IDS,ID)
        u.hook_add(UC_HOOK_CODE,self.hook)

    def snapshot(self):
        return dict(key_present=self.exists,raw=hx(self.raw),type=self.typ if self.raw is not None else None,
                    size=self.size if self.raw is not None else None)

    def hook(self,u,pc,size,unused):
        if pc in self.stubs:
            name = self.stubs[pc]
            self.boundaries[name] += 1
            u.reg_write(R0,self.dispatch(name))
            return
        off = pc-self.b.base
        if not (0 <= off < self.b.size):
            raise AssertionError(f'unexpected executed address {pc:#x}')
        if off in self.HELPERS:
            name = self.HELPERS[off]
            self.boundaries[name] += 1
            u.reg_write(R0,self.dispatch(name))
            u.reg_write(PC,u.reg_read(LR))
        elif off == 0xe214:
            ep,mask,bits,option = self.args()
            eq(ep,EP,'same endpoint reaches the actual writer')
            self.updates.append(dict(caller=hex((u.reg_read(LR)&~1)-self.b.base-4),
                                     mask=hx(mask),bits=hx(bits),option=option))
        elif off == 0xe300:
            # Capture actual operands and converted value immediately before equality comparison.
            _,old,new,_ = self.args()
            self.updates[-1].update(accepted_old=hx(old),computed=hx(new),public_mapping=u.reg_read(R0),
                                    skipped_equal=(old==new))
        if off in (CREATE,SET,REMOVE,CLEAR,0x395c4,0xe214,0xe2d4,0xe2e8,0xe2f0,
                   0xe362,0x390d2,0x3915e,0x3916c,0x39568,0x396b6,0x396e0,0x3922c):
            self.reached[hex(off)] += 1

    def dispatch(self,name):
        u, b = self.u, self.b
        a,v,c,d = self.args()
        stack = lambda n: words(u,u.reg_read(SP),n)
        site = (u.reg_read(LR)&~1)-b.base
        if name=='CoCreateGuid':
            u.mem_write(a,GUID.bytes_le); return 0
        if name=='FormatKnownPathOrGuid':
            if site==0x38c8c:
                eq((c-b.base,d,v),(0x9e30,GUID.time_low,39),'GUID formatter')
                eq(stack(10),(GUID.time_mid,GUID.time_hi_version,*GUID.bytes[8:]),'fixed GUID fields')
                wput(u,a,NAME)
            else:
                eq((site,wide(u,c),wide(u,d),[wide(u,s) for s in stack(2)]),
                   (0xe1d0,'%s\\%s\\%s\\',PATH.split('\\Audio')[0],['Audio','Render']),'native render path parts')
                wput(u,a,PATH[:-len(NAME)])
            return 0
        if name=='wcslen': return len(wide(u,a))
        if name=='wcsncmp':
            left, right = wide(u,a)[:c], wide(u,v)[:c]
            return (left > right) - (left < right)
        if name=='wcstoul':
            eq((wide(u,a)[:8],c),('00000000',16),'local synthetic endpoint ID digits'); return 0
        if name=='Allocate': return {0x88:BACK,0x30:EP}[a]
        if name=='ConstructBackend':
            eq((a,wide(u,v),c),(BACK,NAME,0),'new render backend');return BACK
        if name=='ConstructEndpoint':
            eq((a,v,c,d),(EP,BACK+4,0,0),'new endpoint wrapper');return EP
        if name=='GetCreatedInterface':
            eq((a,v-b.base,c),(EP,0x311c,OUT),'requested public device output');put(u,c,EP);return 0
        if name=='DropCreatedRef': eq(a,EP,'created endpoint cleanup');return 0
        if name=='EndpointQI':
            eq((a,v-b.base),(EP,0x313c),'writer private endpoint IID');put(u,c,PRIV);return 0
        if name=='Release':
            eq(a in (PRIV,STORE,BACK+4,EP),True,'managed fixture reference'); return 1
        if name in ('GetId','EndpointIdForClear'):
            eq(a,EP,'same endpoint identity');put(u,v,IDS);return 0
        if name=='GetFlow': eq(a,PRIV,'private endpoint');put(u,v,0);return 0
        if name=='OpenProps':
            if site==0x39190:
                eq((a,v),(BACK+4,2),'new properties');put(u,c,STORE);return 0
            eq((a,v),(EP,0),'optional property read; supplied E_NOINTERFACE');return 0x80004002
        if name=='CreateStamp': eq((a,v-b.base),(STORE,0x2fe4),'timestamp property');return 0
        if name=='AcquirePolicy':
            if not self.policy_error:put(u,a,PRIV)
            return self.policy_error
        if name=='DefaultRoleSnapshot':
            eq((a,v),(PRIV,0),'role snapshot for render');eq(words(u,c,3),(0,0,0),'fixture supplies no defaults');return 0
        if name in ('DefaultRoleNotify','StateNotify','ClearNotify','RemovalNotify','PropVariantClear','GetSystemTime'):
            return 0
        if name=='CoTaskMemFree': eq(a,IDS,'fixture endpoint ID');return 0
        if name=='RegCreateKeyExW':
            opts,access,security,hdisp,disp=stack(5)
            eq((site,a,wide(u,v),c,d,opts,access,security),
               (0x390d4,HKLM,PATH+'\\Properties',0,0,0,0x20106,0),'create properties with parent')
            existed=self.exists; self.exists=True; self.handles.add(PROPS)
            put(u,hdisp,PROPS);put(u,disp,2 if existed else 1)
            self.events.append(dict(op='create_properties',rva='0x390d2',existing_parent=existed));return 0
        if name=='RegOpenKeyExW':
            eq((site,a,wide(u,v),c,d),(0xe2a0,HKLM,PATH,0,0x2011f),'writer opens same endpoint')
            status=self.open_error or (0 if self.exists else 2)
            if not status:
                eq(HANDLE not in self.handles,True,'fresh synthetic handle');self.handles.add(HANDLE);put(u,stack(1)[0],HANDLE)
            self.events.append(dict(op='open',rva='0xe29e',status=status));return status
        if name in ('RegQueryValueExW','RegSetValueExW'):
            eq((a in self.handles,a,wide(u,v),c),(True,HANDLE,'DeviceState',0),'named value in open fake key')
            ptr,n=stack(2)
            if name=='RegQueryValueExW':
                eq((site,words(u,n)),(0xe2d6,(4,)),'four-byte state query buffer')
                status=self.query_error or (2 if self.raw is None else 234 if self.size>4 else 0)
                if status==0:
                    put(u,d,self.typ);put(u,n,self.size);u.mem_write(ptr,self.raw.to_bytes(4,'little')[:self.size])
                self.events.append(dict(op='query',rva='0xe2d4',status=status));return status
            eq((site,d,n,ptr),(0xe364,4,4,u.reg_read(R7)+0x30),'actual DWORD payload, type and byte count')
            data=words(u,ptr)[0]
            self.events.append(dict(op='set',rva='0xe362',type=d,size=n,data=hx(data),status=self.set_error))
            if not self.set_error:self.raw,self.typ,self.size=data,4,4
            return self.set_error
        if name=='RegCloseKey':
            eq(a in self.handles,True,'close an outstanding handle');self.handles.remove(a);return 0
        if name=='RegDeleteTreeW':
            eq((a,wide(u,v)),(HKLM,PATH),'delete same endpoint tree, not just a value')
            eq(site in (0x396e2,0x3922e),True,'remove or creation rollback')
            status=self.delete_error or (0 if self.exists else 2)
            self.events.append(dict(op='delete_tree',rva=hex(site-2),prior=self.snapshot(),status=status))
            if not status:self.exists=False;self.raw=None
            return status
        raise AssertionError(name)

    def manager(self,slot,arg=4):
        entry=MM_SLOTS[slot]
        args=(MAN,0,arg,OUT) if entry==CREATE else (MAN,EP,arg,0)
        hr=self.invoke(entry,args)
        eq(self.handles,set(),'all synthetic key handles closed')
        if entry==CREATE and hr<0x80000000: eq(words(self.u,OUT),(EP,),'actual create returned endpoint')
        return hr

    def row(self):
        return dict(initial=self.initial,updates=self.updates,registry=self.events,final=self.snapshot(),
                    executed=dict(sorted(self.reached.items())),supplied_boundaries=dict(sorted(self.boundaries.items())))


def measure(raw_mmdevapi: bytes):
    """Stable JSON-compatible measurements of complete manager methods on a fake registry."""
    image=Image('MMDevAPI.dll',raw_mmdevapi)
    cases=[]
    def case(label, steps, want_writes, final, *, expected_hr=0, **kwargs):
        cpu=Store(image,**kwargs);out=[]
        for i,(slot,arg) in enumerate(steps):
            hr=cpu.manager(slot,arg)
            eq(hr,expected_hr if i==len(steps)-1 else 0,label+' return')
            out.append(dict(slot=hex(slot),rva=hex(MM_SLOTS[slot]),argument=arg if slot in (0xc,0x18) else None,
                            hresult=hx(hr),after=cpu.snapshot()))
        eq([e['data'] for e in cpu.events if e['op']=='set'],[hx(n) for n in want_writes],label+' write attempts')
        eq((cpu.exists,cpu.raw),final,label+' final key and value');cases.append(dict(case=label,calls=out,**cpu.row()))
    case('create_nonzero',[(12,1)],[4,0x40000004],(True,0x40000004),exists=False)
    case('create_zero',[(12,0)],[0x10000004,0x50000004],(True,0x50000004),exists=False)
    case('create_then_separate_clear',[(12,1),(0x2c,0)],[4,0x40000004,4],(True,4),exists=False)
    case('create_zero_then_separate_clear',[(12,0),(0x2c,0)],[0x10000004,0x50000004,0x10000004],(True,0x10000004),exists=False)
    case('create_state_write_denied_rolls_back',[(12,1)],[4],(False,None),exists=False,set_error=5,expected_hr=DENIED)
    case('set_changed',[(0x18,4)],[4],(True,4),raw=1)
    case('set_equal',[(0x18,4)],[],(True,4),raw=4)
    case('set_preserve_private',[(0x18,4)],[0x20000004],(True,0x20000004),raw=0x20000001)
    case('set_read_missing',[(0x18,4)],[4],(True,4))
    case('set_wrong_type',[(0x18,4)],[4],(True,4),raw=0x20000001,typ=3)
    case('set_wrong_size',[(0x18,4)],[4],(True,4),raw=1,size=2)
    case('set_query_denied',[(0x18,4)],[4],(True,4),raw=0x20000001,query_error=5)
    case('set_open_denied',[(0x18,4)],[],(True,1),raw=1,open_error=5,expected_hr=DENIED)
    case('set_missing_key',[(0x18,4)],[],(False,None),exists=False,expected_hr=0x80070002)
    case('set_invalid_state',[(0x18,3)],[],(True,1),raw=1,expected_hr=INVALID)
    case('set_auxiliary_failure',[(0x18,4)],[],(True,1),raw=1,policy_error=E_FAIL,expected_hr=E_FAIL)
    case('set_write_denied',[(0x18,4)],[4],(True,1),raw=1,set_error=5,expected_hr=DENIED)
    case('remove_changed',[(0x10,0)],[4],(False,None),raw=1)
    case('remove_equal',[(0x10,0)],[],(False,None),raw=4)
    case('remove_preserve_private',[(0x10,0)],[0x20000004],(False,None),raw=0x20000001)
    case('remove_delete_denied',[(0x10,0)],[4],(True,4),raw=1,delete_error=5,expected_hr=DENIED)
    case('remove_state_write_denied',[(0x10,0)],[4],(True,1),raw=1,set_error=5,expected_hr=DENIED)
    return dict(sha256=ABI['SHA']['MMDevAPI.dll'],image='MMDevAPI.dll',manager_vtable=hex(VBASE),
                common_updater='0xe214',registry_backend='single synthetic in-memory render row',cases=cases)


class Builder(Calls):
    """One conditional outer path, with its COM calls bridged to a real MM manager method."""
    FRAME = DATA + 0x1000
    OPTIONAL = DATA + 0x2000
    CONTEXT = DATA + 0x2100
    PART = DATA + 0x2200
    STOPS = {0x1a470:'success_successor', 0x1af7c:'common_cleanup'}

    def __init__(self, image, store, *, hr, available, optional, removal):
        super().__init__(image)
        self.store, self.hr = store, hr
        self.manager_ptr = MAN if available else 0
        self.optional_ptr = self.OPTIONAL if optional else 0
        self.removal = removal
        self.manager_calls, self.build_returns, self.site_hits = [], [], []
        self.helper_count = 0
        self.stop = None
        u, b = self.u, image
        eq(b.words(0x632dc),(b.base+0x632dc,),'trace disabled in held image')
        eq(b.words(0x694cc),(b.base+0x21981,),'held indirect call dispatch')
        put(u,MAN,MAN+0x40)
        for slot,name in ((0x10,'remove'),(0x18,'set')):
            put(u,MAN+0x40+slot,self.stub(name))
        put(u,self.OPTIONAL,self.OPTIONAL+0x40)
        put(u,self.OPTIONAL+0x48,self.stub('release'))
        put(u,self.FRAME+4,self.PART,EP)
        put(u,self.FRAME+0x20,self.manager_ptr)
        put(u,self.FRAME+0x40,self.optional_ptr)
        put(u,self.FRAME+0x80,self.CONTEXT)
        u.reg_write(R4,self.optional_ptr)
        u.reg_write(R6,hr if removal else EP)
        u.reg_write(R7,self.FRAME)
        u.reg_write(R8,b.base+0x694cc)
        u.reg_write(R9,b.base+0x632dc)
        u.reg_write(R10,0x80000)
        u.hook_add(UC_HOOK_CODE,self.hook)

    def hook(self,u,pc,size,unused):
        off = pc-self.b.base
        if off in self.STOPS:
            self.stop = off
            u.emu_stop()
            return
        if pc in self.stubs:
            self.bridge(self.stubs[pc])
            return
        if off == 0x1b0fc:
            eq((u.reg_read(LR)&~1)-self.b.base,0x1ae22,'return to actual caller of the build routine')
            eq(self.args(),(self.CONTEXT,EP,self.PART,self.optional_ptr),'build argument registers')
            eq(words(u,u.reg_read(SP)),(self.manager_ptr,),'build manager argument at SP')
            self.build_returns.append(dict(call_rva='0x1ae1e',target_rva=hex(off),supplied_hresult=hx(self.hr)))
            u.reg_write(R0,self.hr)
            u.reg_write(PC,u.reg_read(LR))
        elif off == 0x3a788:
            eq((u.reg_read(LR)&~1)-self.b.base,0x1af66,'separate removal cleanup helper')
            eq(u.reg_read(R1),EP,'cleanup receives same endpoint')
            self.helper_count += 1
            u.reg_write(R0,0)
            u.reg_write(PC,u.reg_read(LR))
        elif off in (0x1ae1e,0x1ae28,0x1ae40,0x1ae74,0x1ae8a,0x1af5e,0x1af7a):
            self.site_hits.append(hex(off))
        elif not (0 <= off < self.b.size):
            raise AssertionError(f'unexpected builder address {pc:#x}')

    def bridge(self,name):
        u = self.u
        caller = (u.reg_read(LR)&~1)-self.b.base-2
        manager,endpoint,arg,_ = self.args()
        if name=='release':
            eq((manager,caller),(self.OPTIONAL,0x1ae40),'optional interface release')
            u.reg_write(R0,1)
            return
        slot = {'set':0x18,'remove':0x10}[name]
        eq((manager,endpoint),(MAN,EP),'builder and manager receive same fixture identities')
        eq((slot,caller) in ((0x18,0x1ae8a),(0x18,0x1af5e),(0x10,0x1af7a)),True,'actual builder call site')
        if name=='set':
            eq(arg,4,'state argument from builder instructions')
        target, = words(self.store.u,words(self.store.u,manager)[0]+slot)
        entry = (target&~1)-self.store.b.base
        eq(entry,MM_SLOTS[slot],'resolved held MM manager method')
        # Two preferred image bases coincide. Relay original argument registers across separate address spaces.
        hr = self.store.invoke(entry,self.args())
        eq(self.store.handles,set(),'ordinary manager path released fixture handles')
        self.manager_calls.append(dict(builder_rva=hex(caller),slot=hex(slot),mm_rva=hex(entry),
                                       state_argument=arg if name=='set' else None,hresult=hx(hr),
                                       after=self.store.snapshot()))
        u.reg_write(R0,hr)

    def run(self):
        # These are distinct entry conditions. No edge from the failed build to the removal entry is assumed.
        start = 0x1af1c if self.removal else 0x1ae10
        self.u.emu_start((self.b.base+start)|1,STOP,count=1000)
        eq(self.stop in self.STOPS,True,'builder reached a named boundary')
        eq(len(self.build_returns),0 if self.removal else 1,'only the non-removal path enters the supplied build')
        eq(self.helper_count,1 if self.removal else 0,'only the separate removal path calls its cleanup helper')
        return dict(entry_rva=hex(start),stop_rva=hex(self.stop),stop=self.STOPS[self.stop],
                    supplied_build_hresult=None if self.removal else hx(self.hr),
                    supplied_cleanup_hresult=hx(self.hr) if self.removal else None,
                    supplied_manager_available=bool(self.manager_ptr),supplied_optional_interface=bool(self.optional_ptr),
                    build_returns=self.build_returns,manager_calls=self.manager_calls,
                    recorded_sites=self.site_hits,supplied_removal_helper_returns=self.helper_count,
                    r6_at_stop=hx(self.u.reg_read(R6)),mm=self.store.row())


def measure_builder(raw_builder: bytes, raw_mmdevapi: bytes):
    """Execute conditional outer-builder instructions and route their actual state/remove args to MMDevAPI."""
    builder, mm = Image('AudioEndpointBuilder.dll',raw_builder), Image('MMDevAPI.dll',raw_mmdevapi)
    eq(str(UUID(bytes_le=builder.image[0x2f3c:0x2f4c])),'06cca63e-9941-441b-b004-39f999ada412','manager CLSID')
    eq(str(UUID(bytes_le=builder.image[0x2f4c:0x2f5c])),'cc08e979-3b54-451c-8ac3-ba2809744615','manager IID')
    rows = []

    def case(label, *, raw=1, hr=0x80070490, available=True, optional=False, removal=False,
             writes=(), slots=(), final=1, expected_stop=0x1af7c, expected_r6=0, **errors):
        store = Store(mm,raw=raw,**errors)
        outer = Builder(builder,store,hr=hr,available=available,optional=optional,removal=removal)
        row = outer.run()
        eq((outer.stop,row['r6_at_stop']),(expected_stop,hx(expected_r6)),label+' branch / retained status')
        eq([c['slot'] for c in outer.manager_calls],[hex(n) for n in slots],label+' manager calls')
        eq([e['data'] for e in store.events if e['op']=='set'],[hx(n) for n in writes],label+' attempted writes')
        eq(any(e['op']=='delete_tree' for e in store.events), 0x10 in slots,label+' delete attempt')
        eq((store.exists,store.raw),(final is not None,final),label+' final synthetic state')
        rows.append(dict(case=label,**row))

    case('failed_build_retains_row',writes=(4,),slots=(0x18,),final=4)
    case('failed_build_optional_release',hr=E_FAIL,optional=True,writes=(4,),slots=(0x18,),final=4)
    case('failed_build_equal',raw=4,slots=(0x18,),final=4)
    case('failed_build_private_flags',raw=0x20000001,writes=(0x20000004,),slots=(0x18,),final=0x20000004)
    case('failed_build_no_manager',available=False,expected_r6=0x80070490)
    case('failed_build_write_denied',set_error=5,writes=(4,),slots=(0x18,),expected_r6=DENIED)
    case('successful_build_successor',hr=0,expected_stop=0x1a470)
    case('nonzero_success_hresult',hr=1,expected_stop=0x1a470,expected_r6=1)
    case('separate_cleanup_deletes',removal=True,hr=E_FAIL,writes=(4,),slots=(0x18,0x10),final=None,expected_r6=E_FAIL)
    case('separate_cleanup_delete_denied',removal=True,hr=E_FAIL,delete_error=5,writes=(4,),slots=(0x18,0x10),
         final=4,expected_r6=E_FAIL)
    return dict(sha256=ABI['SHA']['AudioEndpointBuilder.dll'],mmdevapi_sha256=ABI['SHA']['MMDevAPI.dll'],
                acquired_manager_clsid='06cca63e-9941-441b-b004-39f999ada412',
                acquired_manager_iid='cc08e979-3b54-451c-8ac3-ba2809744615',
                boundary='synthetic outer frame; build HRESULT or independent removal entry supplied; '
                         'manager activation not executed; stops at first success or common cleanup successor',cases=rows)

