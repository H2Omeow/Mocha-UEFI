#!/usr/bin/python3
"""Replay an ordinary 15035 Builder failure return, conditional on reaching host discovery.

measure() returns JSON-compatible evidence. The CLI prints it, or a short --check.
The outer call, inner prologue, three tag calls, cleanup and return share one CPU.
The intervening pre-loop acquisition/jack work is a named, unexecuted boundary.
"""
import argparse
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
PHOTO = runpy.run_path(str(TRIAD / 'audio-path-photo/cache.py'))
T = PHOTO['loop']
import loop as tags
import tag_routes
from evidence import (DATA, GUARD, LR, NOT_FOUND, PC, R0, R1, R2, R3, R5, R7, SP, TOP,
                      dll, eq, hx, put, words)
from helper_replay import BuilderRun
from unicorn.arm_const import (UC_ARM_REG_R4 as R4, UC_ARM_REG_R6 as R6, UC_ARM_REG_R8 as R8,
                               UC_ARM_REG_R9 as R9, UC_ARM_REG_R10 as R10, UC_ARM_REG_R11 as R11)

MM = runpy.run_path(str(HERE / 'state15035.py'))
EP, MAN = MM['EP'], MM['MAN']
OUTER, PART, OPT, CONTEXT, ID = (DATA+i for i in (0x8000, 0x9000, 0x9100, 0x9200, 0x9300))
PRESERVED = (R4, R5, R6, R7, R8, R9, R10, R11)
CALLER_ENTRY, BUILD_CALL, INNER, POST_CALL = 0x1ae10, 0x1ae1e, 0x1b0fc, 0x1ae22
PREFIX_STOP, COMMON, SET_CALL = 0x1b1a2, 0x1af7c, 0x1ae8a
STATUS_COPY, POP_PC = 0x1cd5c, 0x1cd66
VARIANTS = (0x110, 0x1f0, 0x130, 0x140, 0x150, 0x1d0, 0x1e0, 0x160, 0x170)
# Owned local slot -> actual Release call site. Other conditional slots (+4/+104) are null.
RELEASES = {0x28:(0x1ccf2,'local+0x28'), 0xf0:(0x1cd08,'local+0xf0'),
            0xf4:(0x1cd1e,'local+0xf4'), 0x38:(0x1cd32,'private-route'),
            8:(0x1cd46,'property-store'), 0x2c:(0x1cd5a,'local+0x2c')}
CACHE_RECEIPT = 'd3251c17bfa3728ecac0ca9c4396531f791737101ca9c833fe9b111049581d55'
GUARD_DIR = TRIAD / 'audio-release-intake'
GUARD_SOURCE = '7b1ab7eb29735d28187c5d9e0df725c2aebd8f015b38cdcc8b330a57233316fb'
GUARD_RECEIPT = 'ce9a643ad5631774e3e724a7253758ae71efe683fa46785fddc2ac1d5ac6cc72'


class ReturnRun(tags.TagLoop):
    """Keep the existing route bridge; run its tag loop on the actual inner frame."""
    def __init__(self, b, crt, make_route, header, store, cache='empty'):
        super().__init__(b, crt, make_route, header, cache)
        self.manager, self.phase = store, 'prefix'
        self.points, self.clears, self.cleanup_releases, self.manager_calls = [], [], [], []
        self.release_at, self.owned = {}, set()
        self.id_freed = False
        self.returned = self.at_cleanup = self.signed_hr = None
        u = self.u
        # Already inside the outer routine: supply its part, endpoint, optional ref and manager.
        put(u, OUTER+4, PART, EP)
        put(u, OUTER+0x20, MAN)
        put(u, OUTER+0x40, OPT)
        put(u, OUTER+0x80, CONTEXT)
        for obj in (EP, MAN, OPT):
            put(u, obj, obj+0x40)
        put(u, EP+0x40+0x14, self.stub('outside-prefix', EP))
        put(u, MAN+0x40+0x18, self.stub('manager:set', MAN))
        put(u, MAN+0x40+0x10, self.stub('unexpected-remove', MAN))
        self.own(OPT, 0x1ae40, 'outer optional')
        for reg, val in zip(PRESERVED, (OPT, 0x5252, EP, OUTER, b.base+0x694cc,
                                       b.base+0x632dc, 0x80000, OUTER+0x100), strict=True):
            u.reg_write(reg, val)
        self.outer_values = self.regs(PRESERVED)

    def regs(self, regs):
        return tuple(self.u.reg_read(reg) for reg in regs)

    def own(self, obj, site, label):
        vt, = words(self.u, obj)
        put(self.u, vt+8, self.stub('owned-release', obj))
        self.owned.add(obj)
        self.release_at[site] = (obj, label)

    def snapshot_frame(self):
        # Saved registers, native linkage and stack-check word. Read-only to the fixture.
        return bytes(self.u.mem_read(TOP-0x28, 0x28))

    def prepare_loop(self):
        u, b = self.u, self.builder
        u.emu_start((b.base+CALLER_ENTRY)|1, b.base+PREFIX_STOP, count=300)
        eq(self.regs((PC,R7,SP,R8)), (b.base+PREFIX_STOP,TOP-0x2e8,TOP-0x308,b.base+0x694cc),
           'normal BL and inner prologue created the live frame')
        self.frame, self.loop_sp = self.regs((R7,SP))
        f = self.frame
        eq((words(u,f+0xc),words(u,f+0x108),words(u,f+0x3c)), ((EP,), (MAN,), (OPT,)), 'inner arguments')
        eq(words(u,TOP-36,9), self.outer_values+((b.base+POST_CALL)|1,), 'native saved linkage and registers')
        self.saved = self.snapshot_frame()
        # Explicit discontinuity: no path from PREFIX_STOP to LOOP is claimed. Supply ownership
        # at the loop boundary; do not write its return address, checked word or failure status.
        for off in VARIANTS:
            eq(bytes(u.mem_read(f+off,16)), bytes(16), 'empty variant from native prologue')
        for off in (4,8,0x10,0x18,0x1c,0x28,0x2c,0x38,0xf0,0xf4,0x104):
            eq(words(u,f+off),(0,), 'prologue initialized local '+hex(off))
        for i,(off,(site,label)) in enumerate(RELEASES.items()):
            obj = {0x38:self.private, 8:self.store_ptr}.get(off)
            if obj is None:
                obj = DATA+0xa000+i*0x100
                put(u,obj,obj+0x40)
            put(u,f+off,obj)
            self.own(obj,site,label)
        # The skipped GetId acquired this same synthetic endpoint's opaque MM identifier.
        self.id_bytes = (MM['ID']+chr(0)).encode('utf-16-le')
        u.mem_write(ID,self.id_bytes)
        put(u,f+0x18,ID)
        put(u,f+0x40,GUARD)  # TagLoop's read-only neighbor canary for its part out-parameter.
        u.reg_write(R0,0)  # Supplied prior acquisition status, not the return from this routine.
        eq(self.snapshot_frame(),self.saved,'fixture did not change native return linkage')

    def callback(self, method, obj):
        u, b = self.u, self.builder
        site = (u.reg_read(LR)&~1)-2-b.base
        if method == 'owned-release':
            want, label = self.release_at[site]
            eq((self.phase,u.reg_read(R0),obj,obj in self.owned), ('suffix',want,want,True), 'matched owned reference')
            self.owned.remove(obj)
            self.cleanup_releases.append(dict(rva=hex(site),reference=label,supplied_refcount=0))
            return 0
        if method == 'manager:set':
            eq((self.phase,site),('suffix',SET_CALL),'normal non-delete manager slot')
            args = self.regs((R0,R1,R2,R3))
            eq(args[:3],(MAN,EP,4),'actual This, same endpoint and state from caller')
            m = self.manager
            vt, = words(m.u,args[0]); target, = words(m.u,vt+0x18)
            rva = (target&~1)-m.b.base
            eq(rva,MM['SET'],'separate MM address space: actual vtable slot +0x18')
            hr = m.invoke(rva,args)
            eq(m.handles,set(),'closed synthetic key handles')
            self.manager_calls.append(dict(caller=hex(site),slot='0x18',mmdevapi_rva=hex(rva),
                                           same_endpoint=True,argument=args[2],returned=hx(hr)))
            return hr
        if method == 'CoTaskMemFree' and self.phase == 'suffix':
            eq((site,u.reg_read(R0),bytes(u.mem_read(ID,len(self.id_bytes))),self.id_freed),
               (0x1cc5c,ID,self.id_bytes,False),'free supplied endpoint ID once')
            self.id_freed = True
            return 0
        if method == 'PropVariantClear' and self.phase == 'suffix':
            offset = u.reg_read(R0)-self.frame
            eq((site,offset,self.value(u.reg_read(R0))),
               (0x1cbcc+0x10*len(self.clears),VARIANTS[len(self.clears)],('VT_EMPTY',None)),
               'actual cleanup import, live empty variant')
            self.clears.append(hex(offset))
        if method in ('unexpected-remove','outside-prefix'):
            raise AssertionError('unexpected '+method)
        return super().callback(method,obj)

    def trace(self, u, address, size, unused):
        b = self.builder
        off = address-b.base
        if off in (BUILD_CALL, INNER, 0x16638, tags.LOOP, 0x1b88c, STATUS_COPY, 0x16650,
                   0x16668, POP_PC, POST_CALL, 0x1ae28, 0x1ae40, SET_CALL):
            self.points.append(hex(off))
        if off == INNER:
            eq(self.regs((R0,R1,R2,R3,SP,LR)),(CONTEXT,EP,PART,OPT,TOP,(b.base+POST_CALL)|1),
               'actual outer BL to inner with Thumb return to consuming caller')
            eq(words(u,TOP),(MAN,),'actual fifth argument')
        if self.phase == 'loop':
            if off == tags.CLEANUP:
                self.at_cleanup = u.reg_read(R5)
            return super().trace(u,address,size,unused)
        if off == STATUS_COPY:
            eq(u.reg_read(R5),self.at_cleanup,'live R5 survived all cleanup calls')
        if off == POP_PC:
            eq((u.reg_read(R0),u.reg_read(SP),self.snapshot_frame()),
               (self.at_cleanup,TOP-36,self.saved),'normal status copy and native stack check')
        if off == POST_CALL:
            self.returned = u.reg_read(R0)
            eq((self.returned,u.reg_read(SP),self.regs(PRESERVED)),
               (self.at_cleanup,TOP,self.outer_values),'actual return to caller, nonvolatiles restored')
        if off == 0x1ae28:
            self.signed_hr = u.reg_read(R6)
            eq(self.signed_hr,self.returned,'caller copied inner HRESULT into R6 for signed test')
        if off in (0x1a470,0x1af1c,0x1af5e,0x1af7a):
            raise AssertionError('unexpected success or removal path: '+hex(off))
        return BuilderRun.trace(self,u,address,size,unused)

    def run_composed(self):
        self.prepare_loop()
        self.phase = 'loop'
        # Relocate only the standalone observer's expected frame/stack for this synchronous run.
        with patch.multiple(tags, CALLER=self.frame, TOP=self.loop_sp):
            row = self.run_loop()
        eq(self.snapshot_frame(),self.saved,'tag-loop observer did not change native linkage')
        if self.finished_at == tags.NEXT_SEARCH:
            eq((self.at_cleanup,self.returned,self.manager_calls,self.manager.events), (None,None,[],[]),
               'positive control stopped at first instruction of the next search')
            return row, None
        eq((self.finished_at,self.at_cleanup,self.u.reg_read(R5)),(tags.CLEANUP,NOT_FOUND,NOT_FOUND),
           'no returned host after three helpers: native loop supplied its own NOT_FOUND')
        self.phase = 'suffix'
        u, b = self.u, self.builder
        u.emu_start(u.reg_read(PC)|1,b.base+COMMON,count=1500)
        eq(self.regs((PC,SP,R7,R6)),(b.base+COMMON,TOP,OUTER,0),'normal common boundary after manager returns')
        eq((self.clears,self.id_freed,self.owned),([hex(n) for n in VARIANTS],True,set()),'all supplied owners discharged')
        eq([r['rva'] for r in self.cleanup_releases], [hex(s) for s,_ in RELEASES.values()]+['0x1ae40'],
           'conditional native release sites, then outer optional release')
        helper_checks = (0x16638,0x16650,0x16668) * len(tags.TAGS)
        eq(self.points,[hex(x) for x in (BUILD_CALL,INNER,0x16638,tags.LOOP,*helper_checks,
                                        0x1b88c,STATUS_COPY,0x16650,0x16668,POP_PC,POST_CALL,0x1ae28,
                                        0x1ae40,SET_CALL)],'ordered native path, including the three helper frames')
        m = self.manager
        eq((len(self.manager_calls),self.manager_calls[0]['returned'],[e['op'] for e in m.events],m.exists,m.raw),
           (1,hx(0),['open','query','set'],True,4),'one normal state write and retained row; no delete')
        return row, dict(cleanup_rva=hex(tags.CLEANUP),r5_at_cleanup=hx(self.at_cleanup),
                         status_to_r0_rva=hex(STATUS_COPY),normal_stack_check_returned=True,
                         pop_pc_rva=hex(POP_PC),caller_resume_rva=hex(POST_CALL),r0_at_caller=hx(self.returned),
                         r6_at_signed_test=hx(self.signed_hr),caller_sp_and_nonvolatiles_restored=True,
                         propvariant_clear_offsets=self.clears,endpoint_id_freed=self.id_freed,
                         modeled_releases=self.cleanup_releases,manager_calls=self.manager_calls,
                         stop_rva=hex(COMMON),r6_after_manager=hx(u.reg_read(R6)),store=m.row())


def case(label, driver, libs, normal, dos, parts, local, previous):
    raw, link = driver
    ref = T['FIELD']['Miniport'](raw,link)
    fields = T['linked_fields'](label,ref)
    b, mm, crt, _ = [libs[n] for n in T['DLLS']]
    s = T['TagSession'](label,raw,link)
    try:
        port = T['LivePort'](s,ref)
        make = lambda fmt: tag_routes.TagRoute(mm,crt,dos,port,fields,fmt,'connected')
        store = MM['Store'](mm,raw=1)
        r = ReturnRun(b,crt,make,normal,store)
        with patch.object(tag_routes,'_TagPath',PHOTO['public_path'](parts,local)):
            row, returned = r.run_composed()
        counters = s.counters()
        eq((counters,s.stream,s.played),(T['ZERO'],0,False),'discovery did not open or play a stream')
        eq([(e['wave_object'],e['pin'],e['format_bytes']) for e in port.events],
           [(port.identity['wave_object'],0,64)]*3,'one registered Wave, three 64-byte KS pin-0 submissions')
        attempts=[]
        for a,post in zip(row['attempts'],port.events,strict=True):
            primary = label=='candidate' and a['tag']==1
            route=a['route']
            eq((post['format_sha256'],post['status'],route['format_bool'],route['hresult'],a['helper_hresult']),
               (a['format_sha256'],hx(0xc00000bb if primary else 0xc0000272),int(primary),
                hx(0 if primary else NOT_FOUND),hx(0 if primary else NOT_FOUND)), 'proposal, route and helper results')
            attempts.append(dict(tag=hex(a['tag']),format_sha256=a['format_sha256'],driver_ntstatus=post['status'],
                                 format_hresult=route['format_hresult'],supported=route['format_bool'],
                                 route_hresult=route['hresult'],helper_hresult=a['helper_hresult'],held_after=a['held_after']))
        first=row['attempts'][0]
        eq((row['successor'],row['cleanup_hresult'],row['retained_part'],first['part_calls'],first['store_calls'],
            {k:list(v) for k,v in row['store_after'].items()}),
           (previous['successor'],previous['outer_cleanup_hresult'],previous['retained_host'],
            previous['pcm_part_calls'],previous['pcm_store_ops'],previous['cache_after']),
           'pinned independent photo-aligned three-format observation')
        eq(returned is None,label=='candidate','only retained-host control stops before inner return')
    finally:
        s.close()
    eq(s.closed,True,'PortCls fixture references released')
    return dict(image=label,driver=ref.identity,registration=port.identity,case='connected; empty writable host cache',
                graph='connected',cache='empty',
                tags=attempts,retained=row['retained_part'],loop_stop=row['successor_rva'],reached=r.points,
                return_path=returned,manager_call_count=len(r.manager_calls),final_fixture_state=store.snapshot(),
                miniport_stream_counters=counters,route_observer_refs_balanced=row['route_refs_balanced'],
                miniport_model_closed=s.closed)


def guarded_cases(libs, normal, dos, parts, local):
    """Re-run the guarded route receipt's connected cases with the live native return attached."""
    source = GUARD_DIR/'guard_route.py'
    eq(T['digest'](source.read_bytes()),GUARD_SOURCE,'guarded registration/route observer source')
    old = T['load_pinned'](GUARD_DIR/'guard-route.json',GUARD_RECEIPT)
    gr = runpy.run_path(str(source))
    m = gr['checked_modules']()  # Validates the helper, route and registration implementation pins.
    guard, base = gr['guard'], gr['base']
    eq(old['replay_source_sha256'],gr['PINS'],'same checked modules as the guarded receipt')
    eq(old['host']['system32'],{n:T['SHA'][n] for n in libs},'same four executed system binaries')
    pub = old['public_input']
    eq((pub['transcription_sha256'],pub['public_parts'],pub['wave0_get_local_id'],pub['ksp_pin_pinid']),
       (PHOTO['OBS_SHA'],parts,local,0),'same public fields and distinct COM/KS identifiers')
    item = old['images']['candidate']
    folder = guard.GUARDED+'/candidate/'
    sys_pin, map_pin = guard.PAIRS['guarded-candidate']
    eq((item['sys'],item['map'],item['sys_sha256'],item['map_sha256']),
       (folder+'unsigned/MochaAud.sys',folder+'MochaAud.map',sys_pin,map_pin),'exact loose guarded SYS and own MAP')
    raw, link = base.read(item['sys'],sys_pin), base.read(item['map'],map_pin)
    eq((len(raw),len(link)),(item['sys_bytes'],item['map_bytes']),'guarded input sizes')
    ref = guard.port_for(m.field,raw,link,False)
    with patch.object(m.field.field,'OUT',base.ROOT/guard.GUARDED):
        fields = m.ev.linked_fields('candidate',SimpleNamespace(img=ref.img,identity={'map_sha256':map_pin}))
    eq((ref.identity,json.loads(json.dumps(fields))),(item['binding'],item['linked_filter_graph']),
       'matching linked handler, flags, range and filter graph')
    b, mm, crt, _ = [libs[n] for n in T['DLLS']]
    rows = []
    for cache in ('empty','empty-readonly'):
        executions = []
        def builder_loop(builder, runtime, make_route, header, mode):
            # guard_route.case owns the live port and photo graph. Replace only its loop runner;
            # neither the receipt nor the expectations provide a return value to Builder.
            eq((builder,runtime,header,mode),(b,crt,normal,cache),'unchanged guarded loop inputs')
            native = ReturnRun(builder,runtime,make_route,header,MM['Store'](mm,raw=1),mode)
            def run_loop():
                loop_row, result = native.run_composed()
                executions.append((native,result))
                return loop_row
            return SimpleNamespace(run_loop=run_loop)
        with patch.object(m,'loop',builder_loop):
            proof = gr['case'](m,'candidate',ref,link,fields,parts,local,(mm,crt,b,normal,dos),'connected',cache)
        (native,result), = executions
        selector = dict(image='candidate',graph='connected',cache=cache)
        index, = [i for i,c in enumerate(old['cases']) if all(c[k]==v for k,v in selector.items())]
        eq(json.loads(json.dumps(proof)),old['cases'][index],
           'complete guarded three-tag receipt: registration, proposals, range path, parts, cache, ownership and stop')
        first = proof['attempts'][0]
        readonly = cache=='empty-readonly'
        writes = [x for x in first['store_calls'] if x['call']=='set' and x['key']=='local']
        write, = writes
        eq((first['supported'],first['route_hresult'],write['site'],write['value'],write['hresult'],first['helper_hresult']),
           (True,hx(0),'0x19dc2',local,hx(m.stores.DENIED if readonly else 0),hx(m.stores.DENIED if readonly else 0)),
           'same successful PCM range match, different rights for required host-cache write')
        eq((result is not None,len(native.manager_calls),native.manager.exists,native.manager.raw),
           (readonly,int(readonly),True,4 if readonly else 1),'real return/state write only in the no-host case')
        attempts = [dict(tag=a['tag'],format_sha256=a['format_sha256'],driver_ntstatus=a['observed_callback']['ntstatus'],
                         proposal_hresult=a['proposal_hresult'],io=a['io'],range_match_results=a['range_match_results'],
                         format_hresult=a['format_hresult'],supported=int(a['supported']),route_hresult=a['route_hresult'],
                         part_calls=a['part_calls'],store_calls=a['store_calls'],helper_hresult=a['helper_hresult'],
                         returned=a['returned'],held_after=a['held_after']) for a in proof['attempts']]
        rows.append(dict(image='guarded-candidate',graph='connected',cache=cache,
                         case='connected; empty '+('read-only' if readonly else 'writable')+' host cache',
                         driver=dict(sys_sha256=sys_pin,map_sha256=map_pin,**ref.identity),registration=proof['registration'],
                         guard_receipt_case=dict(index=index,**selector),tags=attempts,retained=proof['retained_after_three_tags'],
                         cache_before=proof['store_before'],cache_after=proof['store_after'],loop_stop=proof['successor_rva'],
                         reached=native.points,return_path=result,manager_call_count=len(native.manager_calls),
                         final_fixture_state=native.manager.snapshot(),new_stream_method_entries=proof['new_stream_method_entries'],
                         route_observer_refs_balanced=proof['route_refs_balanced'],
                         remaining_driver_pool_allocations=proof['remaining_driver_pool_allocations']))
    provenance = dict(receipt='triad-r7/audio-release-intake/guard-route.json',receipt_sha256=GUARD_RECEIPT,
                      source='triad-r7/audio-release-intake/guard_route.py',source_sha256=GUARD_SOURCE,
                      image_key='images.candidate',sys=item['sys'],sys_sha256=sys_pin,map=item['map'],map_sha256=map_pin)
    return rows, provenance


def measure():
    """Return four bounded host measurements. Read held inputs only; no device, registry or image writes."""
    if not __debug__:
        raise RuntimeError('run without -O; host assertions are required')
    observation = T['load_pinned'](PHOTO['OBS'],PHOTO['OBS_SHA'])
    prior = T['load_pinned'](TRIAD/'audio-path-photo/cache-receipt.json',CACHE_RECEIPT)
    packed = prior['packed_image']
    eq((prior['source_observation_sha256'],observation['image']['host_sha256'],packed['image_sha256']),
       (PHOTO['OBS_SHA'],T['IMAGE_PINS']['audio-host-path-2'][0],T['IMAGE_PINS']['audio-host-path-2'][0]),
       'photo transcription and retained field readback refer to the same image')
    parts = dict(zip(PHOTO['NAMES'],observation['upstream_parts'],strict=True))
    local = int(parts['Wave0']['local'],16)
    eq((local,parts['Wave0']['kind'],parts['Wave0']['connector'],parts['Wave0']['flow'],observation['path_result']),
       (0x10000,0,3,0,'FORMAT_PAIR_SAMPLED'),'public software-input description, not KS pin ID')
    libs = {n:dll(n) for n in T['DLLS']}  # Exact ARMNT PE/version/hash; local WIM extraction to stdout.
    drivers = {k:(v,mp) for k,v,mp in T['images']() if k in ('signed','candidate')}
    pins = {n:T['SHA'][n] for n in libs}
    eq({n:packed['files'][n]['sha256'] for n in libs},pins,'fresh DLLs match retained field readback')
    eq(T['digest'](drivers['signed'][0]),packed['files']['MochaAud.sys']['sha256'],'archived signed field driver')
    normal=T['builder_header'](libs['AudioEndpointBuilder.dll']); dos=T['translate'](libs['ntdll.dll'])
    rows=[]
    for label in ('signed','candidate'):
        old, = [c for c in prior['cases'] if (c['image'],c['public_part_id'],c['cache'])==(label,local,'empty')]
        rows.append(case(label,drivers[label],libs,normal,dos,parts,local,old))
    guarded, receipt = guarded_cases(libs,normal,dos,parts,local)
    eq(guarded[1]['return_path'],rows[0]['return_path'],
       'guarded empty read-only and signed all-format cases have identical native failure return and manager write')
    rows.extend(guarded)
    return dict(kind='normal-15035-armnt-format-return-v1',libraries_sha256=pins,guard_route=receipt,
                photo_transcription_sha256=PHOTO['OBS_SHA'],photo_cache_readback_sha256=CACHE_RECEIPT,
                public_host_local_id=hex(local),ks_host_pin=0,
                scope=dict(outer_start=hex(CALLER_ENTRY),build_call=hex(BUILD_CALL),inner_entry=hex(INNER),
                           last_prefix_boundary=hex(PREFIX_STOP),conditional_resume=hex(tags.LOOP),
                           modeled='Outer inputs and manager availability; pre-loop acquisition, connected topology, empty writable or read-only host cache, owned ID, empty variants and cleanup references. Cache rights are separate from the writable synthetic MM endpoint row. COM reference counts, import bodies and MM registry/notifications are fixtures.',
                           executed='Normal BL/prologue; tag helpers, format decisions and registered driver proposals; on failure native cleanup, stack check, return and caller state(4); MM method on one synthetic pre-existing DWORD 1.',
                           positive_stop='First next-search instruction; no result, build return or manager call supplied.',
                           field_limit='Photo constrains public connector fields and part local ID only. No board execution, state-history attribution, playback, delete path or successful full build.'),
                cases=rows)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check','--verify',action='store_true',help='assert all four cases and print a summary instead of JSON')
    args=parser.parse_args()
    result=measure()
    if args.check:
        print('PASS: signed: 3 rejected; guarded read-only: PCM supported, required cache write denied (0x80030005). '
              'Both return 0x80070490 and set synthetic state 1 -> 4 without deletion. '
              'Field-derived and guarded writable candidates retain Wave0 at the next search. No playback or board run.')
    else:
        print(json.dumps(result,indent=2))


if __name__ == '__main__':
    main()
