#!/usr/bin/python3 -B
"""Offline original ARMNT 15035 IMMDevice::OpenPropertyStore, with OS fixtures.

No COM property method is replaced. Registry status/handles, memory and locks
are host fixtures, not measurements of the tablet's access control.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct

import lookup as L
import property_field
import state as state_replay
from unicorn.arm_const import (UC_ARM_REG_R0 as R0, UC_ARM_REG_R1 as R1,
    UC_ARM_REG_R2 as R2, UC_ARM_REG_R3 as R3, UC_ARM_REG_LR as LR,
    UC_ARM_REG_PC as PC, UC_ARM_REG_SP as SP, UC_ARM_REG_FPEXC)

HERE = Path(__file__).resolve().parent
FIELD = HERE.parent / '2026-12-09-audio-live-1-field.json'
RECEIPT = HERE / 'property-store.json'
ROOT = r'SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices'
OUT = L.D + 0x4104
GUARD = 0x51a7ebad
REGKEY = 0x51700000


def hx(value):
    return f'0x{value:08x}'


class Runner(L.Runner):
    def __init__(self, m, c):
        self.property_phase = False
        super().__init__(m, c, 'singleton', 'present')
        L.eq(m.imports[b'memcpy'] - m.base, 0x4d310, 'stock memcpy import')
        L.eq(c.exports[b'memcpy'] - c.base, 0xc981, 'stock CRT memcpy export')
        L.put(self.u, m.imports[b'memcpy'], c.exports[b'memcpy'])
        self.u.reg_write(UC_ARM_REG_FPEXC, 1 << 30)  # Windows user-mode VFP/NEON.
        self.events = []
        self.live = {}
        self.sections = set()
        self.held_sections = []
        self.next_mem = L.D + 0x5000
        self.reg_status = 5
        self.executed = sha256()
        self.instructions = 0
        self.landmarks = []
        self.trace_tail = []

    def image_write(self, u, access, address, size, value, data):
        delta = {0x1a4c0: 1, 0x1a5e4: 1, 0x1e2a2: 1, 0x1a682: -1,
                 0x1a0e4: 1, 0x1da12: -1, 0x19d40: -1}
        pc = u.reg_read(PC) - self.m.base
        if (self.property_phase and address == self.c.base + 0x703d0 and
                u.reg_read(PC) == self.c.base + 0xcd08):
            L.eq((size, value, bytes(u.mem_read(address,1))), (1, 2, b'\0'),
                 'stock CRT lazy memcpy CPU-dispatch cache')
            return
        if self.property_phase and address == self.m.base + L.LOCK and pc in delta:
            L.eq((size, value), (4, L.words(u, address)[0] + delta[pc]), 'property module reference')
            return
        super().image_write(u, access, address, size, value, data)

    def code(self, u, pc, size, data):
        if self.property_phase and pc not in self.stubs:
            mod = self.m if self.m.base <= pc < self.m.base + self.m.size else self.c
            rv = pc - mod.base
            self.executed.update(struct.pack('<BI', int(mod is self.c), rv) + bytes(u.mem_read(pc, size)))
            self.instructions += 1
            if mod is self.m and rv in (0x1b0f0, 0x1a070, 0x1a11c, 0x1e1a0, 0x1e21c, 0x1e27a, 0x1d9e0, 0x19cf0):
                self.landmarks.append(hex(rv))
        if self.property_phase:
            self.trace_tail.append((pc, size, bytes(u.mem_read(pc,size)).hex()))
            self.trace_tail = self.trace_tail[-32:]
        super().code(u, pc, size, data)

    def allocate(self, size, kind):
        address = self.next_mem
        self.next_mem += (size + 0x2f) & ~0xf
        L.eq(self.next_mem < L.D + 0xf000, True, 'fixture heap capacity')
        self.live[address] = (size, kind)
        L.put(self.u, address-4, GUARD)
        self.u.mem_write(address, bytes([0xa5]) * size)
        L.put(self.u, address+size, GUARD)
        return address

    def fixture(self, name):
        if not self.property_phase:
            return super().fixture(name)
        u = self.u
        a, b, c, d = (u.reg_read(reg) for reg in (R0, R1, R2, R3))
        ret = (u.reg_read(LR) & ~1) - self.m.base
        event = {'api': name, 'return_site_rva': hex(ret)}
        self.events.append(event)
        if name == '_vsnwprintf':
            parts = tuple(L.wide(u, p) for p in L.words(u, d, 3))
            L.eq((ret, b, L.wide(u, c), parts), (0x1e39e, 259, '%s\\%s\\%s\\', (ROOT, 'Audio', 'Render')), 'property key prefix')
            text = L.wide(u, c) % parts
            u.mem_write(a, (text+'\0').encode('utf-16-le'))
            return len(text)
        if name == 'CoTaskMemAlloc':
            address = self.allocate(a, name)
            event.update(bytes=a, result=hx(address))
            return address
        if name == 'CoTaskMemFree':
            size, kind = self.live.pop(a)
            L.eq(kind, 'CoTaskMemAlloc', 'matching task allocator')
            L.eq((L.words(u,a-4),L.words(u,a+size)), ((GUARD,),(GUARD,)), 'task allocation guards')
            event.update(pointer=hx(a), bytes=size)
            return 0
        if name == 'GetProcessHeap':
            return L.F['HEAP']
        if name == 'HeapAlloc':
            L.eq((a,b,c), (L.F['HEAP'],0,0x238), 'property allocation')
            address = self.allocate(c, name)
            event.update(bytes=c, result=hx(address))
            return address
        if name == 'HeapFree' and c in self.live:
            L.eq((a,b), (L.F['HEAP'],0), 'property heap free args')
            size, kind = self.live.pop(c)
            L.eq(kind,'HeapAlloc','matching heap allocator')
            L.eq((L.words(u,c-4),L.words(u,c+size)), ((GUARD,),(GUARD,)), 'property allocation guards')
            event.update(pointer=hx(c), bytes=size)
            return 1
        if name == 'InitializeCriticalSection':
            L.eq(a in self.sections,False,'new property critical section')
            self.sections.add(a)
            return 0
        if name == 'DeleteCriticalSection' and a in self.sections:
            L.eq(a in self.held_sections, False, 'destroy only unlocked section')
            self.sections.remove(a)
            return 0
        if name in ('EnterCriticalSection','LeaveCriticalSection'):
            L.eq(a == L.INNER+0x70 or a in self.sections,True,'known property critical section')
            if name == 'EnterCriticalSection':
                self.held_sections.append(a)
            else:
                L.eq(self.held_sections.pop(), a, 'balanced property critical section')
            return 0
        if name in ('RegOpenKeyExW','RegCreateKeyExW'):
            if name == 'RegOpenKeyExW':
                out, = L.words(u, u.reg_read(SP))
                mask = d
                L.eq((ret,a,c,mask),(0x1e21e,0x80000002,0,0x20119),'READ key access')
            else:
                opts, mask, security, out, disposition = L.words(u,u.reg_read(SP),5)
                L.eq((ret,a,c,d,opts,mask,security,disposition),
                     (0x1e27c,0x80000002,0,0,0,0x2011b,0,0),'READWRITE key access')
            path = L.wide(u,b)
            L.eq(path,self.expected_path,'exact field-shaped property key')
            L.eq(L.words(u,out),(0,),'native null key output before OS call')
            event.update(root=hx(a),path=path,samDesired=hex(mask),lstatus=self.reg_status)
            if self.reg_status == 0:
                L.put(u,out,REGKEY)
            return self.reg_status
        if name == 'RegCloseKey':
            L.eq(a,REGKEY,'close exact property key')
            event['handle'] = hx(a)
            return 0
        return super().fixture(name)


def run_case(m, c, endpoint_id, mode, status):
    r = Runner(m,c)
    endpoint, lookup = r.finish_lookup('present')
    inner, = L.words(r.u,endpoint+0x10)
    # Explicit endpoint-identity fixture: retain stock constructed objects/vtables
    # and ownership; replace only the synthetic GUID stored in private guest RAM.
    suffix = endpoint_id[17:]
    L.eq(len(suffix),len(L.F['SUFFIX']),'same ordinary GUID width')
    r.u.mem_write(inner+0xc,(suffix+'\0').encode('utf-16-le'))
    r.expected_path = ROOT + '\\Audio\\Render\\' + suffix + '\\Properties'
    r.reg_status = status
    for name, iat in [('CoTaskMemAlloc',0x4f038),('CoTaskMemFree',0x4f040),
                      ('EnterCriticalSection',0x4d1cc),('LeaveCriticalSection',0x4d1e8),
                      ('RegOpenKeyExW',0x4d160),('RegCreateKeyExW',0x4d16c)]:
        r.install_import(name,iat)
    r.property_phase = True
    table, = L.words(r.u,endpoint)
    method, = L.words(r.u,table+16)
    L.eq((method, L.words(r.u,L.words(r.u,inner)[0]+16)[0]),(m.base+0x1b0f1,m.base+0x1a071),'actual property vtable methods')
    L.eq(L.words(r.u,inner+0x60,3),(0,0,0),'cold three caches')
    L.put(r.u,OUT-4,GUARD,0xfacefeed,GUARD)
    try:
        r.enter(method,(endpoint,mode,OUT))
    except Exception:
        print('FAULT', hx(r.u.reg_read(PC)), hx(r.u.reg_read(SP)), 'regs=', [hx(r.u.reg_read(x)) for x in (R0,R1,R2,R3,LR)], 'stubs=', {hx(k):v for k,v in r.stubs.items()}, 'recent=', r.landmarks, r.events)
        print('TRACE_TAIL', [(hx(a),s,b) for a,s,b in r.trace_tail])
        raise
    hr = r.u.reg_read(R0)
    store, = L.words(r.u,OUT)
    result = dict(stgm=mode,registry_status=status,hresult=hx(hr),out=hx(store),
                  caches=[hx(x) for x in L.words(r.u,inner+0x60,3)],
                  landmarks=r.landmarks.copy(),imports=r.events.copy(),
                  mm_crt_instructions=r.instructions,trace_sha256=r.executed.hexdigest(),
                  returned_device_lookup_sha256=lookup['full_trace_sha256'])
    L.eq(L.words(r.u, OUT-4, 3), (GUARD, store, GUARD), 'caller output guards')
    reg_calls = [e for e in r.events if e['api'] in ('RegOpenKeyExW', 'RegCreateKeyExW')]
    L.eq([e['api'] for e in reg_calls], ['RegOpenKeyExW' if mode == 0 else 'RegCreateKeyExW'],
         'exactly one cold registry call')
    release_device, = L.words(r.u, table+8)
    if status:
        L.eq((hr, store, L.words(r.u,inner+0x60,3)), (0x80070000 | status, 0, (0,0,0)),
             'registry failure leaves no store or cache')
        L.eq((r.live, r.sections, r.held_sections), ({}, set(), []), 'cold failure cleanup')
        # An unsuccessful cache build must not poison the mode slot: retry on
        # this same device instance with the OS fixture changed to success.
        r.reg_status = 0
        retry = OUT+0x10
        L.put(r.u,retry-4,GUARD,0xfacefeed,GUARD)
        start = len(r.events)
        r.enter(method,(endpoint,mode,retry))
        cached, = L.words(r.u,inner+0x60+mode*4)
        L.eq((r.u.reg_read(R0),L.words(r.u,retry-4,3),cached),
             (0,(GUARD,cached,GUARD),cached), 'same-object retry after failed store open')
        L.eq([e['api'] for e in r.events[start:] if e['api'] in ('RegOpenKeyExW','RegCreateKeyExW')],
             ['RegOpenKeyExW' if mode == 0 else 'RegCreateKeyExW'], 'retry performs fresh registry open')
        store = cached
        store_vtable, = L.words(r.u,store)
        release_store, = L.words(r.u,store_vtable+8)
        r.enter(release_store,(store,)); L.eq(r.u.reg_read(R0),1,'release retry store')
        result['retry_after_failure'] = True
    else:
        caches = [0,0,0]
        caches[mode] = store
        L.eq((hr, L.words(r.u,inner+0x60,3)), (0, tuple(caches)), 'successful mode cache')
        L.eq(r.live[store], (0x238, 'HeapAlloc'), 'returned heap object')
        store_vtable, = L.words(r.u,store)
        release_store, = L.words(r.u,store_vtable+8)
        start = len(r.events)
        output2 = OUT+0x10
        L.put(r.u,output2-4,GUARD,0xfacefeed,GUARD)
        r.enter(method,(endpoint,mode,output2))
        L.eq((r.u.reg_read(R0), L.words(r.u,output2-4,3)), (0,(GUARD,store,GUARD)), 'warm cache identity')
        L.eq([e['api'] for e in r.events[start:]], ['EnterCriticalSection','LeaveCriticalSection'], 'warm open skips registry and allocation')
        for count in (2,1):
            r.enter(release_store,(store,))
            L.eq(r.u.reg_read(R0),count,'release caller store reference')
        result['warm_cache_hit'] = True
    if status == 5:
        invalid_out = OUT+0x20
        L.put(r.u,invalid_out-4,GUARD,0xfacefeed,GUARD)
        before = len(r.events)
        r.enter(method,(endpoint,3,invalid_out))
        L.eq((r.u.reg_read(R0),L.words(r.u,invalid_out-4,3)),
             (0x80070057,(GUARD,0,GUARD)), 'invalid storage mode rejected')
        L.eq(r.events[before:],[], 'invalid mode has no OS calls')
    r.enter(release_device,(endpoint,))
    L.eq((r.u.reg_read(R0), r.alloc, r.inner_cs, L.words(r.u,m.base+L.LOCK)),
         (0,[L.OBJ],False,(0,)), 'device and module lifetime balanced')
    L.eq((r.live,r.sections,r.held_sections), ({},set(),[]), 'all property allocations and locks destroyed')
    L.eq([e['handle'] for e in r.events if e['api']=='RegCloseKey'],
         [hx(REGKEY)], 'exact successful key lifetime, including retries')
    result.update(cleanup_verified=True, lifetime_imports=r.events[len(result['imports']):])
    return result


def measure_field_getstate(m, c, endpoint_id):
    r = Runner(m,c)
    endpoint, lookup = r.finish_lookup('present')
    inner, = L.words(r.u,endpoint+0x10)
    suffix = endpoint_id[17:]
    r.u.mem_write(inner+0xc,(suffix+'\0').encode('utf-16-le'))
    r.expected_path = ROOT + chr(92) + 'Audio' + chr(92) + 'Render' + chr(92) + suffix + chr(92) + 'Properties'
    r.reg_status = 0
    for name, iat in [('CoTaskMemAlloc',0x4f038),('CoTaskMemFree',0x4f040),
                      ('EnterCriticalSection',0x4d1cc),('LeaveCriticalSection',0x4d1e8),
                      ('RegOpenKeyExW',0x4d160),('RegCreateKeyExW',0x4d16c)]:
        r.install_import(name,iat)
    r.property_phase = True
    table, = L.words(r.u,endpoint)
    open_method, = L.words(r.u,table+16)
    r.enter(open_method,(endpoint,0,OUT))
    L.eq(r.u.reg_read(R0),0,'same-object STGM_READ OpenPropertyStore')
    store, = L.words(r.u,OUT)
    L.eq(L.words(r.u,inner+0x60), (store,), 'same-object read-only cache')
    old_suffix, old_render = state_replay.SUFFIX, state_replay.RENDER
    state_replay.SUFFIX = suffix
    state_replay.RENDER = state_replay.ROOT + chr(92) + 'Audio' + chr(92) + 'Render' + chr(92) + suffix
    r.property_phase = False
    try:
        result = state_replay.measure(r,endpoint)
    finally:
        state_replay.SUFFIX, state_replay.RENDER = old_suffix, old_render
    r.property_phase = True
    store_vtable, = L.words(r.u,store)
    release_store, = L.words(r.u,store_vtable+8)
    r.enter(release_store,(store,))
    L.eq(r.u.reg_read(R0),1,'release same-object property cache')
    row = result['cases'][1]
    L.eq((row['case'],row['reg_type'],row['reg_data'],row['public_hresult'],row['public_state']),
         ('field_shaped_notpresent',4,4,0,4),'field-identity GetState fixture')
    table, = L.words(r.u,endpoint)
    release, = L.words(r.u,table+8)
    r.enter(release,(endpoint,))
    L.eq((r.u.reg_read(R0),r.alloc,r.inner_cs,L.words(r.u,m.base+L.LOCK)),
         (0,[L.OBJ],False,(0,)),'field-identity GetState cleanup')
    return dict(endpoint_id=endpoint_id, lookup_trace_sha256=lookup['full_trace_sha256'],
                state_source_sha256=sha256(Path(state_replay.__file__).read_bytes()).hexdigest(),
                same_immdevice_instance=True, method_order=['OpenPropertyStore(STGM_READ)','GetState'],
                open_property_store_hresult='0x00000000', store_release_result=1,
                selected_field_case=row, case_count=len(result['cases']), all_cases=result['cases'],
                held_references_balanced=True, registry_writes=False)


def measure():
    field = json.loads(FIELD.read_text())
    endpoint_id = field['runtime']['endpoint']['board_render_id']
    L.eq(endpoint_id,'{0.0.0.00000000}.{018a4fd8-e97e-494b-9e60-9106b3457d28}','field endpoint identity')
    m,c = L.load_images()
    L.check_images(m,c)
    cases = [run_case(m,c,endpoint_id,mode,status) for mode in (0,2) for status in (5,2,0)]
    field_state = measure_field_getstate(m,c,endpoint_id)
    return dict(schema='mocha-open-property-store/1', endpoint_id=endpoint_id,
                field_provenance=property_field.measure(),
                field_identity_getstate=field_state,
                identity_fixture='Only the GUID buffer of the returned local device is replaced.',
                scope='Cold and warm OpenPropertyStore lifetimes plus sequential same-object GetState; host OS fixtures.',
                source_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                field_record_sha256=sha256(FIELD.read_bytes()).hexdigest(),
                cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--verify', action='store_true')
    mode.add_argument('--record', action='store_true')
    args = parser.parse_args()
    raw = (json.dumps(measure(), indent=2, sort_keys=True) + '\n').encode('ascii')
    if args.record:
        RECEIPT.write_bytes(raw)
    elif args.verify:
        L.eq(raw == RECEIPT.read_bytes(), True, 'replay receipt bytes')
        print('PASS: six cold paths, two warm hits and all property lifetimes')
    else:
        print(raw.decode('ascii'), end='')


if __name__ == '__main__':
    main()
