"""Call GetState repeatedly on one device actually returned by the 15035 enumerator."""
from hashlib import sha256
from pathlib import Path
import re
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_LR as LR, UC_ARM_REG_SP as SP,
                               UC_ARM_REG_R0 as R0, UC_ARM_REG_R1 as R1,
                               UC_ARM_REG_R2 as R2, UC_ARM_REG_R3 as R3)

ROOT = r'SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices'
SUFFIX = '{12345678-89ab-4cde-8123-456789abcdef}'
RENDER = ROOT + '\\Audio\\Render\\' + SUFFIX
SDK = Path(__file__).resolve().parents[2] / 'build/windows-avwifi-15035/check/sdk/usr/share/mingw-w64/include/mmdeviceapi.h'
SDK_SHA = '43daa948953f55915b8934af34757ee71d800b8defe7463c7760f3cb2e4c509a'
DATA_OUT = 0x21006204
GUARD = 0x51a7ebad
# Realistic registry statuses and four-byte values, in order on the same held object.
# name, open status, query status, REG type, data, expected public state
CASES = (
    ('active',0,0,4,1,1), ('field_shaped_notpresent',0,0,4,4,4),
    ('disabled',0,0,4,2,2), ('unplugged',0,0,4,8,8),
    ('previously_active_now_missing',2,None,None,None,4),
    ('recovered_active',0,0,4,1,1), ('key_access_denied',5,None,None,None,4),
    ('value_not_found',0,2,None,None,4), ('value_access_denied',0,5,None,None,4),
    ('four_byte_binary_not_dword',0,0,3,1,4),
    ('flag_10000000_with_one',0,0,4,0x10000001,2),
    ('flag_10000000_with_four',0,0,4,0x10000004,4),
    ('priority_60000000',0,0,4,0x70000001,4), ('final_active',0,0,4,1,1),
)


def eq(actual, expected, what):
    if actual != expected:
        raise AssertionError(f'{what}: expected {expected!r}, got {actual!r}')


def words(u, ptr, n=1):
    return struct.unpack('<'+'I'*n, bytes(u.mem_read(ptr,n*4)))


def put(u, ptr, *values):
    u.mem_write(ptr,struct.pack('<'+'I'*len(values),*values))


def wide(u, ptr):
    buf = bytearray()
    for i in range(260):
        ch = bytes(u.mem_read(ptr+2*i,2))
        if ch == b'\0\0':
            return buf.decode('utf-16-le')
        buf.extend(ch)
    raise AssertionError('expected a terminated normal endpoint string')


def sdk_slot():
    raw = SDK.read_bytes()
    eq(sha256(raw).hexdigest(),SDK_SHA,'MMDevice SDK identity')
    table = raw.decode('utf-8').split('typedef struct IMMDeviceVtbl {',1)[1].split('END_INTERFACE',1)[0]
    slots = re.findall(r'STDMETHODCALLTYPE \*(\w+)\)',table)
    eq(slots,['QueryInterface','AddRef','Release','Activate','OpenPropertyStore','GetId','GetState'],'IMMDevice slots')
    return slots.index('GetState')


def measure(r, endpoint):
    """r is still holding the endpoint from lookup.lookup; never construct its vtables here."""
    u,m = r.u,r.m
    slot = sdk_slot()
    base = m.base
    table, = words(u,endpoint)
    method, = words(u,table+slot*4)
    inner, = words(u,endpoint+0x10)
    inner_table, = words(u,inner)
    eq((table-base,method-base,inner_table-base,words(u,inner_table+slot*4)[0]-base),
       (0x138c,0x1acb1,0x14a4,0x19ea1),'public wrapper & held local device methods')
    eq(wide(u,inner+0xc),SUFFIX,'suffix copied by local device constructor')
    native_refs = (endpoint+0xc,inner+8,base+0x48c48)
    before = tuple(words(u,k)[0] for k in native_refs)
    for name,iat in [('RegOpenKeyExW',0x4d160),('RegQueryValueExW',0x4d158),('RegCloseKey',0x4d154),('_vsnwprintf',0x4d354)]:
        eq(m.imports[name.encode()]-base,iat,'actual import '+name)
        r.install_import(name,iat)
    old_fixture = r.fixture
    origin_key = 0x315c
    eq(wide(u,base+origin_key),'DeviceState','state value literal')
    runs = []
    landmark_set = {0x1acb0,0x1ad06,0x1ad20,0x1ad44,0x1bdc0,0x1bea8,0x1bed2,0x1befa,0x1ae2a,0x1ae44,0x1ae94}
    def trace(cpu, pc, size, unused):
        rv = pc-base
        if rv in landmark_set:
            landmarks.append(rv)
        if 0<=rv<m.size:
            executed.update(struct.pack('<I',rv)+bytes(cpu.mem_read(pc,size)))
    hook = u.hook_add(UC_HOOK_CODE,trace)
    try:
        for idx,(name,opened,queried,kind,value,expected) in enumerate(CASES):
            key = 0x51700000+idx
            calls, landmarks = [], []
            executed = sha256()
            def fixture(symbol):
                a,b,c,d = (u.reg_read(reg) for reg in (R0,R1,R2,R3))
                ret = (u.reg_read(LR)&~1)-base
                calls.append(symbol)
                if symbol=='_vsnwprintf':
                    parts = tuple(wide(u,x) for x in words(u,d,3))
                    eq((ret,b,wide(u,c),parts),(0x1e39e,259,'%s\\%s\\%s\\',(ROOT,'Audio','Render')),'native key components')
                    prefix = wide(u,c)%parts
                    u.mem_write(a,(prefix+'\0').encode('utf-16-le'))
                    return len(prefix)
                if symbol=='RegOpenKeyExW':
                    handle, = words(u,u.reg_read(SP))
                    eq((ret,a,wide(u,b),c,d,words(u,handle)),(0x1beaa,0x80000002,RENDER,0,0x20119,(0,)),'fresh open')
                    if not opened:
                        put(u,handle,key)
                    return opened
                if symbol=='RegQueryValueExW':
                    buf,sizeptr = words(u,u.reg_read(SP),2)
                    eq((ret,a,b,wide(u,b),c,words(u,sizeptr)),(0x1bed4,key,base+origin_key,'DeviceState',0,(4,)),'typed state query')
                    if not queried:
                        put(u,d,kind)
                        put(u,buf,value)
                        put(u,sizeptr,4)
                    return queried
                if symbol=='RegCloseKey':
                    eq((ret,a),(0x1befc,key),'close the freshly opened state handle')
                    return 0
                raise AssertionError('unexpected imported operation during GetState: '+symbol)
            r.fixture = fixture
            put(u,DATA_OUT-4,GUARD,0xfacefeed,GUARD)
            r.enter(method,(endpoint,DATA_OUT))
            hr = u.reg_read(R0)
            eq(hr,0,name+' HRESULT')
            eq(words(u,DATA_OUT-4,3),(GUARD,expected,GUARD),name+' guarded state output')
            eq(calls,['_vsnwprintf','RegOpenKeyExW']+([] if opened else ['RegQueryValueExW','RegCloseKey']), name+' imports')
            eq(landmarks,[0x1acb0,0x1ad06,0x1ad20,0x1ad44,0x1bdc0,0x1bea8]+([] if opened else [0x1bed2,0x1befa])+[0x1ae2a,0x1ae44,0x1ae94],name+' native route')
            eq(tuple(words(u,k)[0] for k in native_refs),before,name+' balanced held references')
            runs.append(dict(case=name,reg_open=opened,reg_query=queried,reg_type=kind,reg_data=value,
                             public_hresult=hr,public_state=words(u,DATA_OUT)[0],imports=calls,mm_trace_sha256=executed.hexdigest()))
    finally:
        u.hook_del(hook)
        r.fixture = old_fixture
    return dict(slot=slot,wrapper_vtable_rva=hex(table-base),wrapper_getstate_rva=hex((method&~1)-base),
                inner_vtable_rva=hex(inner_table-base),inner_slot_rva='0x19ea0',normal_backend_inlined=True,
                reopened_key=RENDER,value_name='DeviceState',read_mask='0x20119',same_held_endpoint=True,
                held_references_balanced=True,registry_writes=False,cases=runs)
