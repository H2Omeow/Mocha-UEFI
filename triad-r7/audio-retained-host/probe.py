#!/usr/bin/python3 -B
"""ARMNT 15035 retained-host continuation, from the live guarded tag loop. No service or device."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import struct
import sys
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ORIGIN = TRIAD / 'audio-state-origin/format_return.py'

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

assert digest(ORIGIN) == '82a0ff7b982efed97ed860f8278c33af007cef79530e41f5c4c0c419a6f58c05'
origin = runpy.run_path(str(ORIGIN))
T, MM, tags, routes, PHOTO = (origin[k] for k in ('T', 'MM', 'tags', 'tag_routes', 'PHOTO'))
from evidence import (DATA, GUARD, IPART, LR, PC, R0, R1, R2, R3, R5, R7, SP, STOP,
                      NOT_FOUND, dll, eq, guid, hx, put, words)
from helper_replay import BuilderRun
from path_replay import PRIVATE, SCRATCH
from unicorn import UC_HOOK_CODE

E_FAIL = 0x80004005
LOOPBACK, KEYWORD = '8f42c0b2-91ce-4bcf-9ccd-0e599037ab35', '3817e0b8-df58-4375-b669-c49634331f9d'
ENGINE = '35caf6e4-f3b3-4168-bb4b-55e77a461c7e'
ISUBUNIT = '82149a85-dba6-4487-86bb-ea8f7fefcc71'
ENGINE_IID = 'c70422e6-dcc4-4e83-8660-cead159a8c0b'
FMTID = 'b3f8fa53-0004-438e-9003-51a46e139bfc'
ENUM_CLS, ENUM_IID = 'bcde0395-e52f-467c-8e3d-c4579291692e', 'a95664d2-9614-4f35-a746-de8db63617e6'
HEAP, ALLOC, ENUM = DATA+0x7000, DATA+0xc000, DATA+0x7100
STOPS = (0x1cbba, 0x1cbbe, 0x209fe)


def graph_class(base, parts, mode):
    """Extend the photo graph; controls change individual COM responses only after the tag loop."""
    class Graph(base):
        def __init__(self, *args):
            super().__init__(*args)
            self.post = False
            self.engine_walk = []
            put(self.cpu, self.tables['part']+24, self.stub(('part', 'part-type')))

        def callback(self, op):
            u = self.cpu
            a, b, c, d = (u.reg_read(reg) for reg in (R0, R1, R2, R3))
            if not self.post:
                return super().callback(op)
            if isinstance(op, tuple):
                eq(self.key[a][1], op[0], 'retained graph vtable and This')
            if op == ('part', 'local-id'):
                name, _ = self.key[a]
                put(u, b, int(parts[name]['local'], 16))
            elif op == ('part', 'part-type'):
                name, _ = self.key[a]
                kind = parts[name]['kind']
                put(u, b, kind)
                self.engine_walk.append(['GetPartType', name, kind])
            elif op == ('part', 'subtype'):
                name, _ = self.key[a]
                if name == 'Wave.DAC':
                    val, = self.fields['Wave']['nodes']  # linked descriptor; photo says NA
                    if mode == 'engine-activation-error':
                        val = ENGINE
                    self.engine_walk.append(['GetSubType', name, val])
                else:
                    val = self.fields[name[:-1]]['pins'][int(name[-1])]['category']
                    if name == 'Wave1' and mode in ('keyword', 'loopback'):
                        val = KEYWORD if mode == 'keyword' else LOOPBACK
                u.mem_write(b, UUID(val).bytes_le)
            elif (op == ('part', 'query') and mode == 'engine-activation-error' and
                  guid(u.mem_read(b, 16)) == ISUBUNIT):
                name, _ = self.key[a]
                eq(name, 'Wave.DAC', 'only the matched synthetic subunit is returned')
                # ISubUnit adds no methods to IUnknown; same COM identity as IPart.
                self.give(c, name, 'part')
                self.engine_walk.append(['QI(ISubUnit)', name, hx(0)])
            elif op == ('part', 'activate-format') and mode == 'engine-activation-error':
                name, _ = self.key[a]
                eq((name, b, guid(u.mem_read(c,16))), ('Wave.DAC', 1, ENGINE_IID), 'synthetic engine activation')
                self.engine_walk.append(['IPart::Activate', name, guid(u.mem_read(c, 16)), hx(E_FAIL)])
                put(u, d, 0)
                u.reg_write(R0, E_FAIL)
                return
            elif op == ('topology', 'count-connectors') and mode == 'optional-enum-error':
                eq(self.key[a], ('Wave', 'topology'), 'optional enumeration error control')
                u.reg_write(R0, E_FAIL)
                return
            elif op == ('topology', 'signal-path') and self.key[b][0] == 'Wave0':
                eq((self.key[a], self.key[c], d, mode),
                   (('Wave', 'topology'), ('Wave1', 'part'), 0, 'loopback'), 'optional signal path')
                self.give(words(u, u.reg_read(SP))[0], 'Wave', 'list')
            else:
                return super().callback(op)
            u.reg_write(R0, 0)
    return Graph


class Continue(origin['ReturnRun']):
    def __init__(self, b, crt, make, header, mm, mode, lookup):
        super().__init__(b, crt, make, header, MM['Store'](mm, raw=1))
        self.mm, self.mode, self.lookup = mm, mode, lookup
        self.optional, self.mix, self.properties, self.lookup_calls, self.markers = [], {}, [], [], []
        self.extra, self.locks, self.alloc, self.enum_ref = {}, set(), None, 0
        self.stop = self.required_hr = self.lookup_out = None
        self.secondary_store = {}
        for name in ('GetProcessHeap', 'HeapAlloc', 'HeapFree', 'InitializeCriticalSectionEx',
                     'DeleteCriticalSection', 'CoCreateInstance'):
            put(self.u, b.imports[name.encode()], self.stub(name, 0))
        put(self.u, b.imports[b'memcmp'], crt.exports[b'memcmp'])
        put(self.u, ENUM, ENUM+0x40)
        put(self.u, ENUM+0x40+20, self.stub('GetDevice', ENUM))
        put(self.u, ENUM+0x40+8, self.stub('release-enumerator', ENUM))
        put(self.u, words(self.u, self.private)[0]+32, self.stub('engine', self.private))

    def marshal(self, live, remote):
        name, iface = live.r.key[remote]
        key = (live, remote)
        if key not in self.extra:
            matches = [p for p, l in self.owner.items() if l is live and self.objects[p] == (iface, remote)]
            if matches:
                p, = matches
            else:
                p = self.next_object
                self.next_object += 0x80
                assert self.next_object < DATA+0x3000
                self.objects[p], self.owner[p] = (iface, remote), live
                put(self.u, p, p+4)
            vt, = words(self.u, p)
            slots = {'conn': (0, 2), 'part': (1, 2, 4, 7, 12), 'topology': (2, 3, 4, 9), 'list': (2,)}
            for slot in slots[iface]:
                put(self.u, vt+4*slot, self.stub('graph:'+str(slot), p))
            self.extra[key] = p
        return self.extra[key]

    def forward(self, obj, slot, b, c, d):
        live = self.owner[obj]
        r, u = live.r, self.u
        remote = self.objects[obj][1]
        name, iface = r.key[remote]
        if slot in (1, 2):
            return r.com(remote, slot)
        calls = self.optional[-1]['calls']
        args, out = [], b
        if (iface, slot) == ('conn', 0):
            eq(guid(u.mem_read(b, 16)), IPART, 'connector QI for IPart')
            r.cpu.mem_write(SCRATCH+32, bytes(u.mem_read(b, 16)))
            args, out = [SCRATCH+32], c
        if (iface, slot) == ('topology', 4):
            args, out = [b], c
        if (iface, slot) == ('topology', 9):
            self.optional[-1]['signal_paths'].append([r.key[self.objects[b][1]][0], r.key[self.objects[c][1]][0], d])
            eq((self.owner[b], self.owner[c], d), (live, live, 0), 'same graph, rejectMixedPaths=FALSE')
            args, out = [self.objects[b][1], self.objects[c][1], d], words(u, u.reg_read(SP))[0]
        n = 16 if (iface, slot) == ('part', 7) else 4
        put(r.cpu, SCRATCH-4, GUARD)
        r.cpu.mem_write(SCRATCH, bytes(n))
        put(r.cpu, SCRATCH+n, GUARD)
        hr = r.com(remote, slot, *args, SCRATCH)
        eq((words(r.cpu, SCRATCH-4), words(r.cpu, SCRATCH+n)), ((GUARD,), (GUARD,)), 'marshaled result bounds')
        methods = {('conn',0):'QI(IPart)', ('part',4):'GetLocalId', ('part',7):'GetSubType',
                   ('part',12):'GetTopologyObject', ('topology',3):'GetConnectorCount',
                   ('topology',4):'GetConnector', ('topology',9):'GetSignalPath'}
        val = None
        if hr == 0:
            data = bytes(r.cpu.mem_read(SCRATCH, n))
            if (iface, slot) in (('conn',0), ('part',12), ('topology',4), ('topology',9)):
                p, = words(r.cpu, SCRATCH)
                val = r.key[p][0]
                put(u, out, self.marshal(live, p))
            else:
                u.mem_write(out, data)
                val = guid(data) if n == 16 else words(r.cpu, SCRATCH)[0]
        calls.append([name, methods[iface,slot], val, hx(hr)])
        return hr

    def callback(self, method, obj):
        if self.phase != 'retained':
            return super().callback(method, obj)
        u = self.u
        a, b, c, d = self.regs((R0, R1, R2, R3))
        site = (u.reg_read(LR)&~1)-2-self.builder.base
        if method.startswith('graph:'):
            eq(a, obj, 'graph This')
            return self.forward(obj, int(method.split(':')[1]), b, c, d)
        if method in ('get', 'set'):
            eq((a, guid(u.mem_read(b,16))), (self.store_ptr, FMTID), 'post-loop property key')
            pid, = words(u, b+16)
            eq(pid in (20, 22, 29), True, 'only tested optional and mix property keys')
            if method == 'get':
                eq((site, pid, self.value(c), self.secondary_store.get(pid)),
                   (0x1ce24, 22, ('VT_EMPTY', None), None), 'first GetValue of missing mix key')
                u.mem_write(c, bytes(16))  # Successful GetValue of an absent property -> VT_EMPTY.
            else:
                self.secondary_store[pid] = self.value(c)  # Snapshot this writable fixture's accepted value.
            self.properties.append([hex(site), method, pid, list(self.value(c))])
            return 0
        if method == 'engine':
            live = self.owner[self.held]
            r = live.r
            eq((site, a, words(r.cpu, words(r.cpu, PRIVATE)[0]+32)),
               (0x1ce94, self.private, (self.mm.base+0x14701,)), 'actual private slot and MM target')
            pre = len(r.paths)
            put(r.cpu, SCRATCH-4, GUARD, 0xdeadbeef, GUARD)
            walk_returns, visited = [], []
            def observe(cpu, address, size, _):
                rv = address-self.mm.base
                if rv in (0x14700, 0x13a40, 0x139c0):
                    visited.append(hex(rv))
                if rv == 0x147ae:
                    walk_returns.append(hx(cpu.reg_read(R0)))
            hook = r.cpu.hook_add(UC_HOOK_CODE, observe)
            try:
                hr = r.com(PRIVATE, 8, SCRATCH)
            finally:
                r.cpu.hook_del(hook)
            eq(words(r.cpu, SCRATCH-4, 3), (GUARD, 0, GUARD), 'actual absent/failed engine result')
            put(u, b, 0)
            self.mix.update(slot='0x20', mm_entry='0x14700', visited=visited, walk_returns=walk_returns,
                            signal_paths=r.paths[pre:], parts=r.engine_walk, private_hresult=hx(hr), out=None)
            return hr
        if method == 'GetProcessHeap':
            return HEAP
        if method == 'HeapAlloc':
            eq((a, c, self.alloc), (HEAP, 0x438, None), 'required helper allocation')
            self.alloc = ALLOC
            u.mem_write(ALLOC, (bytes(1) if b&8 else bytes([0xa5]))*c)
            return ALLOC
        if method == 'HeapFree':
            if not c:
                eq((a,b), (HEAP,0), 'free of an empty member; no fixture allocation')
                return 1
            eq((a, b, c, self.alloc), (HEAP, 0, ALLOC, ALLOC), 'native helper destructor')
            self.alloc = None
            return 1
        if method == 'InitializeCriticalSectionEx':
            eq((b, c, a in self.locks, ALLOC <= a < ALLOC+0x438), (0, 0, False, True), 'local critical section')
            self.locks.add(a)
            return 1
        if method == 'DeleteCriticalSection':
            self.locks.remove(a)
            return 0
        if method == 'CoCreateInstance':
            cls, iid = guid(u.mem_read(a,16)), guid(u.mem_read(d,16))
            out, = words(u, u.reg_read(SP))
            eq((site, cls, b, c, iid, words(u, out)), (0x209cc, ENUM_CLS, 0, 0x17, ENUM_IID, (0,)), 'enumerator activation')
            put(u, out, ENUM)
            self.enum_ref = 1
            self.lookup_calls.append([hex(site), 'CoCreateInstance', cls, iid, hex(c), hx(0), 'enumerator'])
            return 0
        if method == 'GetDevice':
            actual = MM['wide'](u, b)
            eq((site, a, actual, b, words(u, c)), (0x209f4, ENUM, MM['ID'], origin['ID'], (0,)), 'lookup of acquired ID')
            self.lookup_out = c
            status = NOT_FOUND if self.lookup == 'missing' else 0
            put(u, c, 0 if status else origin['EP'])
            self.lookup_calls.append([hex(site), 'IMMDeviceEnumerator::GetDevice', actual, hx(status), None if status else 'same IMMDevice'])
            return status
        if method == 'release-enumerator':
            eq((a, self.enum_ref), (ENUM, 1), 'release enumerator after failed lookup')
            self.enum_ref = 0
            return 0
        return super().callback(method, obj)

    def trace(self, u, address, size, unused):
        off = address-self.builder.base
        if self.phase != 'retained':
            return super().trace(u, address, size, unused)
        if off == tags.NEXT_SEARCH:
            a, b, c, d = self.regs((R0,R1,R2,R3))
            sp = u.reg_read(SP)
            last, path, store = words(u,sp,3)
            eq((a, store), (self.held, self.store_ptr), 'same held host and store')
            self.optional.append(dict(search_guid=guid(struct.pack('<4I',b,c,d,last)), require_path=path,
                                      pid=words(u,sp+28)[0], calls=[], signal_paths=[]))
        elif off in (0x1b8ca, 0x1b910):
            self.optional[-1]['hresult'] = hx(u.reg_read(R0))
        elif off == 0x209f6:
            hr = NOT_FOUND if self.lookup == 'missing' else 0
            eq((u.reg_read(R0), words(u, self.lookup_out)), (hr, (0 if hr else origin['EP'],)),
               'external lookup HRESULT and out pointer at the native return site')
        elif off == 0x1b924:
            self.mix['builder_hresult'] = hx(u.reg_read(R0))
        elif off == 0x1b974:
            self.required_hr = u.reg_read(R0)
        if off in (0x1b8c6, 0x1b8ca, 0x1b90c, 0x1b910, 0x1b91c, 0x1b920, 0x1cd70, 0x1b924,
                   0x1b95a, 0x1b970, 0x196b4, 0x20974, 0x209f4, 0x209f6, 0x1b974, *STOPS):
            self.markers.append(hex(off))
        if off in STOPS:
            self.stop = off
            u.emu_stop()
            return
        BuilderRun.trace(self, u, address, size, unused)

    def run(self):
        self.prepare_loop()
        self.phase = 'loop'
        u, base = self.u, self.builder.base
        with patch.multiple(tags, CALLER=self.frame, TOP=self.loop_sp):
            u.emu_start((base+tags.LOOP)|1, STOP, count=150000)
        self.held, = words(u, self.frame+0x10)
        eq(([x['tag'] for x in self.attempts], self.finished_at, self.part(self.held), u.reg_read(PC)-base,
            self.regs((R0,R7,SP,LR))), (list(tags.TAGS),tags.NEXT_SEARCH,dict(tag=1,name='Wave0'),tags.NEXT_SEARCH,
            (self.held,self.frame,self.loop_sp,(base+0x1b8ca)|1)), 'real successful host selection, still live')
        live = self.owner[self.held]
        eq((live.r.refs['Wave0','pin'], self.marshal(live, self.objects[self.held][1])), (2, self.held), 'held caller ref')
        self.phase, live.r.post = 'retained', True
        u.emu_start(u.reg_read(PC)|1, STOP, count=70000)
        eq((self.stop, self.snapshot_frame()), (u.reg_read(PC)-base, self.saved), 'bounded native stop, linkage unchanged')
        if self.stop in (0x1cbbe,0x1cbba):
            eq((self.alloc, self.locks, self.enum_ref), (None, set(), 0), 'failure: helper resources released')
        eq(live.r.com(self.objects[self.held][1],2), 1, 'observer releases original outer owner only after stop')
        for route in self.routes:
            route.clean()
        eq((self.strings, self.snapshot_frame()), ({}, self.saved), 'all temporary task strings released; linkage intact')
        return dict(mode=self.mode, lookup_fixture=self.lookup, tags=[dict(tag=hex(a['tag']), supported=a['route']['format_bool'],
                    hr=a['helper_hresult'], retained=a['held_after']) for a in self.attempts],
                    optional=self.optional, mix=self.mix, property_calls=self.properties,
                    secondary_store={str(k):v for k,v in self.secondary_store.items()}, required_calls=self.lookup_calls,
                    required_helper_return=hx(self.required_hr) if self.required_hr is not None else None,
                    helper_at_stop=dict(heap_object_live=self.alloc is not None, critical_sections=len(self.locks),
                                        enumerator_reference=self.enum_ref),
                    reached=self.markers, stop=hex(self.stop), outer_r5=hx(u.reg_read(R5)) if self.stop in (0x1cbba,0x1cbbe) else None,
                    same_live_host=True, graph_references_balanced_after_observer_release=True)


def load():
    if not __debug__:
        raise RuntimeError('assertions required; do not use -O')
    libs = {n:dll(n) for n in T['DLLS']}
    b, mm, crt, nt = (libs[n] for n in T['DLLS'])
    normal, dos = T['builder_header'](b), T['translate'](nt)
    obs = T['load_pinned'](PHOTO['OBS'],PHOTO['OBS_SHA'])
    parts = dict(zip(PHOTO['NAMES'],obs['upstream_parts'],strict=True))
    local = int(parts['Wave0']['local'],16)
    gdir = origin['GUARD_DIR']
    eq(digest(gdir/'guard_route.py'),origin['GUARD_SOURCE'],'guarded harness identity')
    gr = runpy.run_path(str(gdir/'guard_route.py'))
    m = gr['checked_modules']()
    receipt = T['load_pinned'](gdir/'guard-route.json',origin['GUARD_RECEIPT'])
    item = receipt['images']['candidate']
    eq(receipt['replay_source_sha256'], gr['PINS'], 'references from the checked guarded harness')
    eq((receipt['public_input']['public_parts'], receipt['public_input']['wave0_get_local_id'],
        receipt['public_input']['transcription_sha256'], receipt['host']['system32']),
       (parts,local,PHOTO['OBS_SHA'],{n:T['SHA'][n] for n in libs}), 'held graph and system images')
    eq((local, parts['Wave0']['kind'], parts['Wave0']['connector'], parts['Wave0']['flow']),
       (0x10000, 0, 3, 0), 'public software input; not the KS pin index')
    guard, base = gr['guard'], gr['base']
    sysh, maph = guard.PAIRS['guarded-candidate']
    raw, mp = base.read(item['sys'],sysh), base.read(item['map'],maph)
    ref = guard.port_for(m.field,raw,mp,False)
    with patch.object(m.field.field,'OUT',base.ROOT/guard.GUARDED):
        fields = m.ev.linked_fields('candidate',SimpleNamespace(img=ref.img,identity={'map_sha256':maph}))
    eq((ref.identity,json.loads(json.dumps(fields))),(item['binding'],item['linked_filter_graph']), 'linked filter descriptors')
    return SimpleNamespace(**locals())


def guarded(x, mode, lookup):
    port = x.gr['StartedWave'](x.m, x.ref, x.mp)
    make = lambda fmt: routes.TagRoute(x.mm,x.crt,x.dos,port,x.fields,fmt,'connected')
    graph = graph_class(x.gr['photo_path'](x.m, x.parts,x.local),x.parts,mode)
    try:
        with patch.object(routes,'_TagPath',graph):
            runner = Continue(x.b,x.crt,make,x.normal,x.mm,mode,lookup)
            row = runner.run()
        eq([(p['wave_major_target'], p['pin'], p['value_size_after']) for p in port.posts],
           [(port.identity['wave_object'], 0,64)]*3, 'three requests on the same registered Wave')
        old, = [r for r in x.receipt['cases'] if (r['image'],r['graph'],r['cache']) == ('candidate','connected','empty')]
        eq([(v['format_sha256'],v['ntstatus']) for v in port.posts],
           [(v['format_sha256'],v['observed_callback']['ntstatus']) for v in old['attempts']], 'previous three native proposals')
        eq([(v['supported'],v['hr'],v['retained']) for v in row['tags']],
           [(int(v['supported']),v['helper_hresult'],v['held_after']) for v in old['attempts']], 'previous three native selection outcomes')
        row.update(registration=port.identity, submissions=port.posts, host_cache=runner.store)
    finally:
        port.close()
    row.update(new_stream_entries=port.new_stream, driver_allocations_after_close=len(port.r.allocs))
    return row


def signed(x):
    prior = T['load_pinned'](TRIAD/'audio-path-photo/cache-receipt.json',origin['CACHE_RECEIPT'])
    old, = [c for c in prior['cases'] if (c['image'],c['public_part_id'],c['cache'])==('signed',x.local,'empty')]
    _, raw, link = next(row for row in T['images']() if row[0]=='signed')
    eq(T['digest'](raw),prior['packed_image']['files']['MochaAud.sys']['sha256'],'signed field artifact')
    hits = []
    class Monitor(origin['ReturnRun']):
        def trace(self,u,address,size,unused):
            off = address-self.builder.base
            if off in (tags.NEXT_SEARCH,0x1cd70,0x196b4,0x20974):
                hits.append(hex(off))
            return super().trace(u,address,size,unused)
    case = origin['case']
    with patch.dict(case.__globals__,ReturnRun=Monitor):
        s = case('signed',(raw,link),x.libs,x.normal,x.dos,x.parts,x.local,old)
    eq(hits,[],'no optional/mix/required entry on signed negative')
    return dict(sha256=T['digest'](raw), tags=s['tags'], post_host_entries=hits,
                retained=s['retained'], normal_inner_return=s['return_path']['r0_at_caller'],
                synthetic_manager_state=s['final_fixture_state'], stream_counters=s['miniport_stream_counters'])


def check_row(row):
    """Compare the six observed control-flow and ownership outcomes after execution."""
    mode, lookup = row['mode'], row['lookup_fixture']
    no, ok, fail = hx(NOT_FOUND), hx(0), hx(E_FAIL)
    options, mix = row['optional'], row['mix']
    enum_error = mode == 'optional-enum-error'
    engine_error = mode == 'engine-activation-error'
    wanted = [(LOOPBACK, 1, 20, fail if enum_error else ok if mode == 'loopback' else no)]
    if not enum_error:
        wanted.append((KEYWORD, 0, 29, ok if mode == 'keyword' else no))
    eq([(v['search_guid'], v['require_path'], v['pid'], v['hresult']) for v in options], wanted,
       'actual optional GUID, path requirement, key and return')
    eq([p for v in options for p in v['signal_paths']], [['Wave0', 'Wave1', 0]] if mode == 'loopback' else [],
       'GetSignalPath only on the distinct matching loopback')
    eq([(v['tag'],v['supported'],v['retained']) for v in row['tags']],
       [(hex(t),int(t == 1),dict(tag=1,name='Wave0')) for t in tags.TAGS], 'same retained PCM through both later failures')
    eq((row['new_stream_entries'],row['driver_allocations_after_close']), (0,0), 'no stream; driver fixture closed')
    if enum_error:
        eq((options[0]['calls'][-1],mix,row['required_calls'],row['property_calls'],row['stop'],row['outer_r5']),
           (['Wave','GetConnectorCount',None,fail],{},[],[],'0x1cbba',fail), 'enumeration failure is not absence')
        return
    optional_writes = [[v[2],0x10001] for v in wanted if v[3] == ok]
    eq(row['property_calls'], [['0x1ecfe','set',pid,['VT_UI4',val]] for pid,val in optional_writes] +
       [['0x1ce24','get',22,['VT_EMPTY',None]],['0x1d10e','set',22,['VT_EMPTY',None]]], 'native property operations')
    eq((mix['walk_returns'],mix['private_hresult'],mix['out'],mix['builder_hresult']),
       ([ok],fail,None,fail) if engine_error else ([no],hx(0x80004002),None,no), 'walk -> private out -> Builder')
    eq([v[:3] for v in mix['signal_paths']], [['Topology','Topology1','Topology0'],['Wave','Wave1','Wave0']],
       'recursive endpoint topology then bridged Wave traversal')
    eq(mix['parts'][-1], ['IPart::Activate','Wave.DAC',ENGINE_IID,fail] if engine_error else ['GetPartType','Wave1',0],
       'matched subunit activation versus exhausted search')
    eq([(v[0],v[1]) for v in row['required_calls']],
       [('0x209cc','CoCreateInstance'),('0x209f4','IMMDeviceEnumerator::GetDevice')], 'next required service calls')
    missing = lookup == 'missing'
    eq(row['required_calls'][-1][2:], [MM['ID'],no if missing else ok,None if missing else 'same IMMDevice'],
       'lookup of this exact synthetic endpoint ID')
    eq((row['required_helper_return'],row['outer_r5'],row['stop']),
       (no,no,'0x1cbbe') if missing else (None,None,'0x209fe'), 'native fatal branch versus bounded success edge')


def measure():
    x = load()
    rows = [guarded(x, mode, lookup) for mode,lookup in (
        ('linked','missing'), ('linked','present'), ('keyword','present'), ('loopback','present'),
        ('engine-activation-error','present'), ('optional-enum-error','present'))]
    for row in rows:
        check_row(row)
    return dict(kind='retained-host-armnt-15035-v1',secondary_property_fmtid=FMTID,libraries={n:T['SHA'][n] for n in x.libs},
                guarded_driver_sha256=x.sysh, guarded_map_sha256=x.maph, prior_guard_route_sha256=origin['GUARD_RECEIPT'],
                photo_sha256=PHOTO['OBS_SHA'], public_host_local_id=hex(x.local), ks_host_pin=0,
                scope=dict(prologue='ReturnRun real BL/prologue; its named, unexecuted pre-loop acquisition boundary retained.',
                           executed='Actual Builder three-tag loop and postselection, MMDevAPI private methods and stock walks, linked driver callbacks. No modified PE code or internal search HRESULT injection.',
                           modeled='PortCls and property I/O; connected public graph, graph COM methods and ownership; empty writable host and secondary properties; heap/locks and COM activation. GetDevice returns NOT_FOUND/null or S_OK/an IMMDevice for the synthetic endpoint ID. Graph changes apply only after original tag selection.',
                           stop='First instruction after successful GetDevice branch (0x209fe; helper live, has not returned), or fatal Builder cleanup edges before remaining outer cleanup. Observer releases held graph owner only after stopping.',
                           limit='Host execution only. No endpoint service, board reads, VM, signing, release edits, full build, or playback.'),
                signed_control=signed(x), guarded_cases=rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--verify',action='store_true',help='compare fresh run with the recorded JSON')
    p.add_argument('--record',action='store_true',help='exclusive creation of evidence.json')
    args = p.parse_args()
    if args.verify and args.record:
        p.error('--verify and --record are mutually exclusive')
    result = json.dumps(measure(),indent=2)+'\n'
    path = HERE/'evidence.json'
    if args.verify:
        if result != path.read_text():
            raise AssertionError('Fresh run differs from evidence.json; run without flags to compare.')
        print('PASS: signed control; six guarded retained-host cases match the recorded evidence.')
    elif args.record:
        with path.open('x') as out:
            out.write(result)
    else:
        print(result,end='')


if __name__ == '__main__':
    main()

