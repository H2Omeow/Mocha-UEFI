#!/usr/bin/python3 -B
"""Offline 15035 enumerator selection and first endpoint-specific lookup. No hive or COM server."""
import argparse
import hashlib
import json
import re
import runpy
import struct
import sys
from pathlib import Path
from uuid import UUID

import capstone
import pefile
import unicorn
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import (UC_ARM_REG_R0 as R0, UC_ARM_REG_R1 as R1, UC_ARM_REG_R2 as R2,
    UC_ARM_REG_R3 as R3, UC_ARM_REG_R7 as R7, UC_ARM_REG_R8 as R8, UC_ARM_REG_LR as LR,
    UC_ARM_REG_PC as PC, UC_ARM_REG_SP as SP)

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
SDK = '../build/windows-avwifi-15035/check/sdk/usr/share/mingw-w64/include/mmdeviceapi.h'
PINS = {'audio-host-decision/inputs.py': '57265469ea9ece3a47cdfeb544f65dcab6e515dbf1bceae91a0848ae6db5f57a',
        'audio-retained-reopen/inspect_stock.py': '8111a05ff1289ed96bef664b5b4ae9677563f6e9ab2a2d82a61955e311b1f82a',
        SDK: '43daa948953f55915b8934af34757ee71d800b8defe7463c7760f3cb2e4c509a'}
WIM_SHA = '527e6fa915058247ff3e3bf886dc74fff1132044e574a92fcf5b7463fca5b178'
CLSID = UUID('bcde0395-e52f-467c-8e3d-c4579291692e')
IID = UUID('a95664d2-9614-4f35-a746-de8db63617e6')
SUFFIX = '{12345678-89ab-4cde-8123-456789abcdef}'
ID = '{0.0.0.00000000}.' + SUFFIX
ROOT = r'SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices'
NATIVE_CRT = {'wcslen': 0xcef1, 'wcsncmp': 0x51f31, 'memcmp': 0xcd31, 'memset': 0xcdd1}
IATS = {'wcslen': 0x4d2cc, 'wcsncmp': 0x4d360, 'memcmp': 0x4d308, 'memset': 0x4d2d8,
        'wcstoul': 0x4d318, '_vsnwprintf': 0x4d354, 'GetCurrentProcessId': 0x4d134,
        'ProcessIdToSessionId': 0x4d138, 'GetProcessHeap': 0x4d0bc, 'HeapAlloc': 0x4d0b8,
        'HeapFree': 0x4d0b0, 'InitializeCriticalSection': 0x4d1ec,
        'DeleteCriticalSection': 0x4d1b8, 'RegOpenKeyExW': 0x4d160}


def eq(actual, expected, label):
    if actual != expected:
        raise AssertionError(f'{label}: expected {expected!r}, got {actual!r}')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


for source, pin in PINS.items():
    eq(sha((TRIAD/source).read_bytes()), pin, source)
A = runpy.run_path(str(TRIAD/'audio-host-decision/inputs.py'))
put, words = A['put'], A['words']
D, STOP, TOP = A['DATA'], A['STOP'], A['TOP']
OBJ, BACK, GUID, IDS, IFACE, OUT = [D+i for i in (0x1000, 0x1400, 0x180, 0x2000, 0x300, 0x310)]
HEAP, HKEY, GUARD = D+0x900, D+0x980, 0x5555aa55


def wide(u, ptr, limit=260):
    units = bytearray()
    for i in range(limit):
        unit = u.mem_read(ptr+2*i, 2)
        if unit == b'\0\0':
            return units.decode('utf-16-le')
        units.extend(unit)
    raise AssertionError('unterminated expected ordinary string')


def utf(s):
    return (s+'\0').encode('utf-16-le')


def import_owners(m):
    # Parse the import descriptor on the *mapped* PE: its pointers are RVAs, not file offsets.
    with pefile.PE(data=m.image, fast_load=True) as pe:
        entry = pe.OPTIONAL_HEADER.DATA_DIRECTORY[1]
    result = {}
    ascii_at = lambda i: m.image[i:m.image.index(0,i)].decode('ascii')
    for at in range(entry.VirtualAddress,entry.VirtualAddress+entry.Size,20):
        table, _, _, name, iat = m.words(at,5)
        if not table:
            break
        for i in range(4096):
            value, = m.words(table+4*i)
            if not value:
                break
            if not value & 0x80000000:
                symbol = ascii_at(value+2)
                if symbol in IATS:
                    eq(iat+4*i, IATS[symbol], symbol+' descriptor slot')
                    result[symbol] = ascii_at(name)
    eq(set(result),set(IATS),'all named normal imports')
    return result


def class_evidence(m):
    b = m.base
    eq(m.image[0x3094:0x30a4], CLSID.bytes_le, 'registered CLSID')
    eq(m.image[0x32e8:0x32f8], IID.bytes_le, 'enumerator IID')
    eq(m.words(0x464f4), (b+0x48568,), 'class entry pointer')
    eq(m.words(0x48568,4),tuple(b+x for x in (0x3094,0x39801,0xdc91,0x33301)), 'class entry')
    eq(m.words(0x1c54,3),(b+0x32e8,0,1),'first interface-map record')
    eq(m.words(0x10c4+12), (b+0x15401,), 'factory CreateInstance')
    eq(m.words(0x4d39c), (b+0xd401,), 'stock indirect-call guard')
    for tab,qi in ((0x1cf4,0x34291),(0x1058,0x155f1),(0x1354,0x1c031)):
        eq((m.words(tab)[0]-b,m.words(tab+20)[0]-b),
           (qi,0x1cb21 if tab==0x1354 else 0x181b1),'QI and slot 5 @'+hex(tab))
    eq(m.words(0x342a4),m.words(0x15604),'two QI map literal pointers')
    eq(m.words(0x342a4),(b+0x1c54,),'common QI map')
    sdk=(TRIAD/SDK).read_text().split('typedef struct IMMDeviceEnumeratorVtbl {')[1].split('END_INTERFACE')[0]
    methods=re.findall(r'STDMETHODCALLTYPE \*(\w+)\)',sdk)
    eq(methods[:6],['QueryInterface','AddRef','Release','EnumAudioEndpoints','GetDefaultAudioEndpoint','GetDevice'],'SDK layout')
    # The factory holds entry+12 but its actual singleton creation uses another constructor.
    spans = [(0x464f4,4),(0x48568,16),(0x3094,16),(0x32e8,16),(0x1c54,12),
             (0x24f30,20),(0x15230,0x34),(0x152d6,0x20),(0xdcc2,0x16),
             (0x10c4,20),(0x15440,0x10),(0x15456,0x28),(0x154a0,0x2a),
             (0xdaac,0x10),(0x1555a,0x18),(0x1058,32),(0x155f0,20),
             (0x33300,14),(0x3334c,16),(0x325d8,20),(0x32620,4),(0x1cf4,32),
             (0x34290,20),(0xf934,0x3a),(0x18230,0x20),(0x18338,0x16),
             (0x1354,32),(0x184de,0x18),(0x1cb9e,0x24),(0x1cc2e,0x26),
             (0x1cd92,6),(0x1cdae,0x16),(0x2eae6,14)]
    return {'sdk_slots':methods,'clsid':str(CLSID),'iid':str(IID),
            'mm_rva_bytes':{hex(rv):m.image[rv:rv+n].hex() for rv,n in spans}}


class Run:
    def __init__(self,m,c,mode,statuses):
        self.m,self.c,self.mode,self.statuses=m,c,mode,statuses
        self.u=u=A['machine'](m,c)
        self.stubs={}; self.opens=[]; self.path_parts=[]; self.calls=[]; self.alloc=[]
        self.phase=''; self.hit=[]; self.trace=hashlib.sha256(); self.count=0
        self.parser=None; self.registry_stop=False
        for i,(name,iat) in enumerate(IATS.items()):
            eq(m.imports[name.encode()]-m.base,iat,name+' import')
            if name in NATIVE_CRT:
                va=c.exports[name.encode()]; eq(va-c.base,NATIVE_CRT[name],name+' CRT export')
            else:
                addr=STOP+8+4*i; self.stubs[addr]=name; u.mem_write(addr,b'\x70\x47'); va=addr|1
            put(u,m.base+iat,va)
        u.mem_write(GUID,IID.bytes_le); u.mem_write(IDS,utf(ID))
        put(u,IFACE-4,GUARD,GUARD,GUARD); put(u,OUT-4,GUARD,GUARD,GUARD)
        u.hook_add(UC_HOOK_CODE,self.code)
        u.hook_add(UC_HOOK_MEM_WRITE,self.image_write)

    def image_write(self,u,access,address,size,value,data):
        if any(mod.base<=address<mod.base+mod.size for mod in (self.m,self.c)):
            raise AssertionError('unexpected stock image write: '+hex(address))

    def fixture(self,name):
        u=self.u; a,b,c,d=(u.reg_read(reg) for reg in (R0,R1,R2,R3))
        site=(u.reg_read(LR)&~1)-self.m.base
        self.calls.append(name)
        if name=='GetProcessHeap': return HEAP
        if name=='HeapAlloc':
            at={0x108:OBJ,0x48:BACK}[c]; eq((a,b),(HEAP,0),'ordinary heap args')
            eq(at in self.alloc,False,'new allocation'); self.alloc.append(at); return at
        if name=='HeapFree':
            eq((a,b,c),(HEAP,0,BACK),'release native backend'); self.alloc.remove(c); return 1
        if name=='InitializeCriticalSection':
            eq(a in [OBJ+i for i in (0x38,0x50,0x8c,0xd8)]+[BACK+0xc],True,'native CS member'); return 0
        if name=='DeleteCriticalSection': eq(a,BACK+0xc,'native CS cleanup'); return 0
        if name=='GetCurrentProcessId': eq(site,0x18292,'PID call'); return 0x150
        if name=='ProcessIdToSessionId':
            eq((site,a,b),(0x182a2,0x150,u.reg_read(R7)+0x24),'session output'); put(u,b,0); return 1
        if name=='wcstoul':
            eq((site,a,wide(u,a)[:9],c),(0x17c02,IDS+14,'00000000}',16),'CRT conversion args')
            put(u,b,a+16); return int(wide(u,a)[:8],c)
        if name=='_vsnwprintf':
            fmt=wide(u,c); parts=[wide(u,p) for p in words(u,d,3)]
            eq((site,b,fmt),(0x1e39e,259,'%s\\%s\\%s\\'),'bounded CRT formatter')
            eq(parts,[ROOT,'Audio',['Render','Capture'][len(self.opens)]],'native format inputs')
            self.path_parts.append(parts); text=fmt%tuple(parts); u.mem_write(a,utf(text)); return len(text)
        if name=='RegOpenKeyExW':
            n=len(self.opens); word,=words(u,u.reg_read(SP)); path=wide(u,b)
            eq((site,a,c,d,words(u,word)),(0x1cc44,0x80000002,0,0x20119,(0,)),'RegOpenKeyExW inputs')
            eq(path,'\\'.join(self.path_parts[n]+[SUFFIX]),'full key assembled in stock code')
            ret=self.statuses[n]; self.opens.append({'path':path,'lstatus':ret})
            if ret==0: put(u,word,HKEY)
            return ret
        raise AssertionError(name)

    def code(self,u,pc,size,data):
        if pc in self.stubs:
            u.reg_write(R0,self.fixture(self.stubs[pc])); return
        m=self.m; mod=m if m.base<=pc<m.base+m.size else self.c
        rv=pc-mod.base
        eq(0<=rv<mod.size,True,'bounded module execution')
        if mod is m and rv==0x1cc54:
            eq(self.opens[-1]['lstatus'],0,'success-only branch')
            self.registry_stop=True; u.emu_stop(); return
        self.trace.update(struct.pack('<BI',int(mod is self.c),rv)+bytes(u.mem_read(pc,size))); self.count+=1
        if mod is not m: return
        if rv in (0x34290,0x155f0,0xf8ec,0xf958,0xf964,0x32ba0,0xf9a2,0x181b0,0x17b48,
                  0x1823e,0x18290,0x182a0,0x18344,0x1837a,0x1c030,0x184f0,0x1cb20,0x1cc42,
                  0x1cd92,0x2eae6,0x1877a): self.hit.append(rv)
        if rv==0x1823e:
            f=u.reg_read(R7); vals=[words(u,f+o)[0] for o in (0xc,0x20,0x28,0x14,0x10)]
            eq((u.reg_read(R0),*vals),(0,0,0,0,0,IDS+0x22),'stock ordinary ID parse')
            self.parser={'type':vals[0],'second_field':vals[1],'flow_field':vals[2],
                         'session_field':vals[3],'suffix_utf16_index':17,'suffix':wide(u,vals[4])}
        if rv==0x1cb20:
            eq((u.reg_read(R0),u.reg_read(R1),words(u,BACK)),(BACK,IDS+0x22,(m.base+0x1354,)),
               'secondary GetDevice received actual suffix')
        if rv==0x184f0:
            eq(words(u,u.reg_read(R0)),(m.base+0x1354,),'actual secondary table')
        if rv in (0x1845a,0x1cc5e): raise AssertionError('outside selected session/success boundary')

    def enter(self,entry,registers,end=STOP):
        u=self.u; u.reg_write(SP,TOP); u.reg_write(LR,STOP|1)
        for reg,v in zip((R0,R1,R2,R3),registers): u.reg_write(reg,v)
        u.emu_start(entry|1,end,count=30000)
        if not self.registry_stop:
            eq(u.reg_read(PC),end,'bounded stop')
            if end==STOP: eq(u.reg_read(SP),TOP,'balanced native return')

    def measure(self):
        u,m=self.u,self.m; b=m.base
        if self.mode=='registered':
            self.enter(m.words(0x48568+12)[0],(0,GUID,IFACE),b+0x325ec)
            vt,qi=0x1cf4,0x34290
        else:
            self.enter(b+0xda84,(IFACE,),b+0x15570); vt,qi=0x1058,0x155f0
        eq(words(u,OBJ),(b+vt,),'native constructor assigned primary table')
        # Start a separate public method call on this correctly typed held-object fixture.
        # A refcount of two avoids the singleton's separate module-lock transition.
        put(u,OBJ+0x10,2); put(u,IFACE,GUARD)
        self.enter(words(u,words(u,OBJ)[0])[0],(OBJ,GUID,IFACE))
        eq((u.reg_read(R0),words(u,IFACE),words(u,OBJ+0x10)),(0,(OBJ,),(3,)),'true QI/AddRef')
        iface,=words(u,IFACE); table,=words(u,iface); method,=words(u,table+20)
        eq(method,b+0x181b1,'method read from queried enumerator')
        self.enter(method,(iface,IDS,OUT))
        eq([x['lstatus'] for x in self.opens],self.statuses,'exact ordinary I/O results')
        eq(self.registry_stop,self.statuses[-1]==0,'present stops before endpoint allocation')
        eq(words(u,OUT-4,3),(GUARD,0,GUARD),'no public device was returned')
        eq(words(u,IFACE-4,3),(GUARD,OBJ,GUARD),'normal QI output only')
        eq(bytes(u.mem_read(IDS,len(utf(ID)))),utf(ID),'unchanged ordinary ID')
        required=[qi,0xf8ec,0xf958,0xf964,0xf9a2,0x181b0,0x17b48,0x1823e,0x18290,
                  0x182a0,0x18344,0x1837a,0x1c030,0x184f0,0x1cb20,0x1cc42]
        it=iter(self.hit); eq(all(x in it for x in required),True,'ordered native landmarks')
        outcome='stopped at 0x1cc54 before endpoint allocation'
        if not self.registry_stop:
            hr=0x80070490 if self.statuses==[2,2] else 0x80070005
            eq((u.reg_read(R0),self.alloc),(hr,[OBJ]),'public failure and backend cleanup')
            outcome=f'HRESULT 0x{hr:08x}; null public output'
        return {'primary_table':hex(vt),'qi':hex(qi),'get_device':'0x181b0','parser':self.parser,
                'reg_open':self.opens,'outcome':outcome,'stock_instruction_count':self.count,
                'executed_module_rva_bytes_sha256':self.trace.hexdigest(),
                'fixture_calls':self.calls,'landmarks':[hex(v) for v in self.hit]}


def measure():
    h=hashlib.sha256()
    with A['WIM'].open('rb') as f:
        for buf in iter(lambda:f.read(4<<20), b''): h.update(buf)
    eq(h.hexdigest(),WIM_SHA,'immutable WIM SHA256')
    m,c=(A['dll'](name) for name in ('MMDevAPI.dll','msvcrt.dll'))
    owners=import_owners(m)
    for n in NATIVE_CRT: eq(owners[n].lower(),'msvcrt.dll',n+' library')
    return {'schema':'ordinary-armnt-enumerator-lookup-v1','scope':'Session-zero fixture; registry returns supplied. No Windows activation, real cache, device or playback.',
            'wim':{'image':1,'sha256':WIM_SHA},'dll_sha256':{n:A['SHA'][n] for n in ('MMDevAPI.dll','msvcrt.dll')},
            'source_sha256':dict(PINS,**{'proof.py':sha(Path(__file__).read_bytes())}),
            'versions':dict(capstone=capstone.__version__,pefile=pefile.__version__,unicorn=unicorn.__version__),
            'identity':class_evidence(m),'id':ID,'imports':{n:[owners[n],hex(IATS[n])] for n in IATS},
            'registry_args':{'hkey':'0x80000002','options':0,'samDesired':'0x20119','call_rva':'0x1cc42'},
            'controls':[Run(m,c,mode,status).measure() for mode,status in [
                ('registered',[2,2]),('singleton',[2,2]),('singleton',[5]),('singleton',[0])]]}


def main():
    ap=argparse.ArgumentParser(description=__doc__); mode=ap.add_mutually_exclusive_group()
    mode.add_argument('--verify',action='store_true'); mode.add_argument('--record',action='store_true')
    args=ap.parse_args(); text=json.dumps(measure(),indent=2)+'\n'; dest=HERE/'evidence.json'
    if args.record:
        with dest.open('x') as f: f.write(text)
    elif args.verify:
        eq(text,dest.read_text(),'fresh receipt'); print('PASS: both QI routes, native slot 5, HKLM Render/Capture lookup; 4 ordinary controls.')
    else: print(text,end='')


if __name__=='__main__': main()
