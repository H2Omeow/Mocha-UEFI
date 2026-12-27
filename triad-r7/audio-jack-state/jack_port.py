#!/usr/bin/python3 -B
"""Read the two linked Mocha Topology jack properties without loading a driver.

JackPort('field'|'candidate').query(ks_pin, property_id, capacity, verb=GET)
returns Reply(status, returned, data, trace). returned is the callback's final
ValueSize even on failure; data contains only valid success bytes. Probe with
capacity zero and fill on the same port. close() releases the model's owners.
"""
from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
import struct
import sys
from typing import NamedTuple

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_R0

sys.dont_write_bytecode = True
TRIAD = Path(__file__).resolve().parent.parent
INTAKE, CONTRACT = TRIAD/'audio-release-intake', TRIAD/'audio-contract'
GET, BASIC = 1, 0x200
DESCRIPTION, DESCRIPTION2 = 1, 2
MAX_CAPACITY = 4096
PHOTO = 'triad-r7/2026-12-04-passive-audio-host-path.json'
PHOTO_SHA = '2d90cc10f1faad6beaa8045fb919480d0e1a68ab882df0167a5d024c627bd8b5'
GET_DESC = '?GetDescription@Topology@@UAAJPAPAUPCFILTER_DESCRIPTOR@@@Z'
NEW_STREAM = '?NewStream@Wave@@UAAJPAPAUIMiniportWaveRTStream@@PAUIPortWaveRTStream@@KEPATKSDATAFORMAT@@@Z'
HANDLER = '?JackProperty@@YAJPAU_PCPROPERTY_REQUEST@@@Z'
AUTOMATION = '?jackAutomation@@3UPCAUTOMATION_TABLE@@B'
ITEMS = '?jackProperties@@3QBUPCPROPERTY_ITEM@@B'
FRAME = struct.Struct('<10I')  # ARM32 PCPROPERTY_REQUEST, including Irp.
LEFT, RIGHT, POISON = b'L<GUARD>', b'<GUARD>R', bytes([0xa5])


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


@lru_cache(maxsize=1)
def _helpers():
    # The host and the driver both have replay.py; preserve the embedding
    # caller's modules and search path regardless of its import order.
    local = ('behavior', 'guard', 'intake', 'field', 'catalogs', 'catalog_sig',
             'registration', 'compare', 'formats', 'replay', 'route_linked')
    previous = {k: sys.modules.pop(k) for k in local if k in sys.modules}
    paths = sys.path.copy()
    try:
        sys.path[:0] = [str(INTAKE), str(CONTRACT)]
        import guard
        base = guard.base
        pins = {base.CONTRACT+n+'.py': base.PINS[base.CONTRACT+n+'.py']
                for n in ('registration', 'compare', 'formats', 'replay', 'route_linked')}
        pins.update({'triad-r7/audio-release-intake/guard.py': '4fa688b3d592087242e33123653a4eac1f1bb3425686acc29ffd1f38d06bb9d8',
                     'triad-r7/audio-release-intake/intake.py': '40670bb1d2cdfc72b2b42e6168f587f91e04bd06cbe61656f478178827c5e2d9',
                     **{k:v for k,v in guard.PINS.items() if k.endswith(('/behavior.py', '/field.py', '/catalogs.py'))}})
        for rel, pin in pins.items():
            base.read(rel, pin)
        import intake
        import registration
        import replay
        from compare import map_address
        return guard, intake, registration, replay, map_address
    finally:
        sys.path[:] = paths
        for name in local:
            sys.modules.pop(name, None)
        sys.modules.update(previous)


@lru_cache(maxsize=2)
def _input(image):
    guard, intake, _, _, _ = _helpers()
    base = guard.base
    obs = json.loads(base.read(PHOTO, PHOTO_SHA))
    version = intake.field.DRIVERVER.split(',')[1]
    require(obs['image']['host_sha256'] == intake.IMAGE_SHA and
            obs['target_before']['version'] == obs['target_after']['version'] == version,
            'photo target versus host release')
    source = {'image':image, 'photo_transcription':PHOTO, 'photo_transcription_sha256':PHOTO_SHA}
    if image == 'field':
        # Read the console-v2 WIM itself. The unsigned control only authenticates the map.
        paths = sys.path.copy()
        try:
            files, _, _, control, _ = intake.baseline()
        finally:
            sys.path[:] = paths
        raw, inf = files[intake.SYS], files[intake.INF]
        link_sha, map_sha = guard.PAIRS['field-control']
        receipt = base.FIELD+'/pair.json'
        pair = json.loads(base.read(receipt, guard.FBUILD))['control']
        require((pair['archived_unsigned_sha256'], pair['rebuilt_sha256'], pair['field_sha256'], pair['map_sha256']) ==
                (link_sha, base.digest(control), base.digest(raw), map_sha) and
                pair['unsigned_byte_identical'] and pair['map_byte_identical'] and intake.same_link(raw, control),
                'field link and map witness')
        info = intake.field.pe_info(raw)
        require(info['cert'][1] > 0 and intake.field.named_audio_members(files[intake.CAT]) ==
                {intake.SYS:info['sip'], intake.INF:base.digest(inf)}, 'actual field catalog entries')
        mp = base.COMP+'/MochaAud.map'
        source.update(sys=intake.IMAGE.relative_to(base.ROOT).as_posix()+'!/sources/boot.wim:1/MochaTriad/Drivers/Audio/MochaAud.sys',
                      ram_sha256=intake.IMAGE_SHA, wim_sha256=intake.WIM_SHA, wim_index=1,
                      field_catalog_sha256=base.digest(files[intake.CAT]), signed=True,
                      unsigned_map_witness_sha256=link_sha, receipt=receipt, receipt_sha256=guard.FBUILD)
    else:
        raw = intake.guarded_reference()  # Only the reviewed unsigned e847 link with original INF.
        sys_sha, map_sha = guard.PAIRS['guarded-candidate']
        build = guard.GUARDED+'/candidate/'
        mp, receipt = build+'MochaAud.map', build+'build.json'
        report = json.loads(base.read(receipt, guard.BUILD_HASH['candidate']))
        require((report['sys_sha256'], report['map_sha256'], report['target'], report['endpoint_only']) ==
                (sys_sha, map_sha, 'ARMNT 15035', False) and base.digest(raw) == sys_sha, 'guarded build receipt')
        inf = base.read(build+'unsigned/MochaAud.inf', intake.field.INF)
        info = intake.field.pe_info(raw)
        source.update(sys=build+'unsigned/MochaAud.sys', signed=False, receipt=receipt,
                      receipt_sha256=guard.BUILD_HASH['candidate'])
    require('DriverVer='+intake.field.DRIVERVER in inf.decode('utf-16').splitlines(), 'actual driver INF version')
    source.update(inf_sha256=base.digest(inf), driver_version=version, sys_sha256=base.digest(raw),
                  sys_bytes=len(raw), sip_sha256=info['sip'], map=mp, map_sha256=map_sha)
    mapped = base.read(mp, map_sha).decode('ascii').splitlines()
    # Allow compare.map_address to read MSVC's inline-emitted function flag;
    # it still checks the exact decorated name, object, section, offset and VA.
    text = chr(10).join(s.replace(' f i stream.obj', ' f   stream.obj') for s in mapped)
    physical = []
    for pin, row in ((0,obs['upstream_parts'][1]), (1,obs['upstream_parts'][0])):
        require((row['topology'],row['kind'],row['local'],row['subtype'],row['flow']) ==
                (1,0,format(0x10000+pin,'#010x'),('audio','speaker')[pin],pin), 'photo Topology connector')
        physical.append(dict(ks_pin=pin, public_local_id=int(row['local'],16), photo_part=row['part'],
                             photo_topology=row['topology'], photo_subtype=row['subtype']))
    source['topology_pins'] = physical  # Scoped to the first topology, not unqualified raw KS indices.
    return raw, text, source


class Reply(NamedTuple):
    status: int
    returned: int
    data: bytes
    trace: dict


class JackPort:
    """Read-only modeled transport. Each query runs the callback on one live Topology."""
    def __init__(self, image='field'):
        require(image in ('field','candidate'), 'choose field or candidate')
        _, _, reg, replay, symbol = _helpers()
        raw, text, source = _input(image)
        d = replay.DriverImage(raw)
        self._r = r = reg.Run(d, text, 'ok')
        self._desc_method = symbol(text, GET_DESC, d, 'stream.obj')
        new_stream = symbol(text, NEW_STREAM, d, 'stream.obj')
        self._handler = symbol(text, HANDLER, d)
        self._automation = symbol(text, AUTOMATION, d)
        self._items = symbol(text, ITEMS, d)
        for addr in (self._desc_method, new_stream, self._handler):
            d.checked_rva(addr, 2, executable=True)
        require(r.r(r.vtables['Wave']+6*4) == (new_stream|1), 'Wave::NewStream map/vtable mismatch')
        require(r.r(r.vtables['Topology']+3*4) == (self._desc_method|1), 'Topology::GetDescription map/vtable mismatch')
        self.closed = False
        self.new_stream_entries = 0
        self.traces = []
        self._desc_hits = []
        self._active = None
        self._req, self._inst, self._value = (reg.DATA+off for off in (0x5000,0x5100,0x5200))
        self._hooks = [r.u.hook_add(UC_HOOK_CODE, fn, begin=addr, end=addr) for addr,fn in
                       ((self._desc_method,self._see_desc), (new_stream,self._no_stream), (self._handler,self._see_handler))]
        self._hooks.append(r.u.hook_add(UC_HOOK_MEM_WRITE, self._watch_write, begin=self._req-len(LEFT),
                                        end=self._value+MAX_CAPACITY+len(RIGHT)-1))
        r.check()  # Actual AddDevice/StartDevice; bounded synthetic kernel, board-open and PortCls.
        self._top = r.ports['Topology']['mini']
        require(self._desc_hits == [self._top] and r.links == [('Wave',1,'Topology',0)], 'registered topology not reached')
        out = reg.TMP+0x80
        r.w(out, 0xdeadbeef)
        require(r.method(self._top,3,out) == 0, 'live GetDescription failed')
        self._desc = r.r(out)
        require(self._desc_hits == [self._top]*2 and self._desc == r.filters['Topology'], 'wrong live filter')
        # Validate the live filter, its pin categories and edge, and every jack binding
        # against the initialized PE and this image's own map.
        self._bindings = {i:(p,t) for i,p,t in d.bindings_at(self._desc)}
        filt = self._live_words(self._desc,12)
        self._live_words(filt[9],4)
        require(filt[1] == self._automation, 'wrong Topology automation symbol')
        for pin in range(2):
            p = self._live_words(filt[4]+pin*filt[2],16)
            self._live_bytes(p[12],16)
            rng, = self._live_words(p[9],1)
            self._live_bytes(rng,64)
        self._jack_guid = replay.JACK.bytes_le
        for prop in (DESCRIPTION,DESCRIPTION2):
            self._bound(prop)
        self.identity = dict(**deepcopy(source), topology_object=hex(self._top), topology_vtable_rva=hex(r.vtables['Topology']-d.base),
                             descriptor_rva=hex(self._desc-d.base), get_description_thumb_rva=hex((self._desc_method|1)-d.base),
                             get_description_entries=len(self._desc_hits), jack_set=str(replay.JACK),
                             automation_rva=hex(self._automation-d.base), item_rvas=[hex(self._bindings[i][0]-d.base) for i in (1,2)],
                             item_flags=[r.r(self._bindings[i][0]+8) for i in (1,2)], handler_thumb_rva=hex((self._handler|1)-d.base),
                             wave_new_stream_thumb_rva=hex((new_stream|1)-d.base), registered=list(r.registrations),
                             physical_connection=[list(x) for x in r.links])

    def _live_bytes(self, p, n):
        d = self._r.d
        off = d.checked_rva(p,n)
        actual = bytes(self._r.u.mem_read(p,n))
        require(actual == d.image[off:off+n], 'live descriptor disagrees with linked PE at '+hex(off))
        return actual

    def _live_words(self, p, n):
        return struct.unpack('<%dI'%n,self._live_bytes(p,4*n))

    def _bound(self, prop):
        r, top = self._r, self._top
        port = r.ports['Topology']
        require(port['registered'] and port['mini'] == top and r.owned.get('Topology') == port['p']
                and top in r.allocs and r.r(top) == r.vtables['Topology']
                and r.r(r.r(top)+3*4) == (self._desc_method|1), 'not the same started Topology')
        require(r.r(self._desc+4) == self._automation, 'live automation pointer changed')
        stride, count, first, *_ = self._live_words(self._automation,10)
        require((stride,count,first) == (16,2,self._items), 'wrong jack property table')
        item = first+stride*(prop-1)
        guid, id_, flags, target = self._live_words(item,4)
        require(self._live_bytes(guid,16) == self._jack_guid and (id_,flags,target) == (prop,BASIC|GET,self._handler|1)
                and self._bindings[prop] == (item,target), 'wrong live jack binding')
        return item, target

    def _see_desc(self, u, addr, size, _):
        self._desc_hits.append(u.reg_read(UC_ARM_REG_R0))

    def _no_stream(self, u, addr, size, _):
        self.new_stream_entries += 1
        raise ValueError('unexpected Wave::NewStream entry')

    def _see_handler(self, u, addr, size, _):
        call = self._active
        require(call is not None and u.reg_read(UC_ARM_REG_R0) == self._req, 'unexpected JackProperty entry')
        fields = FRAME.unpack(u.mem_read(self._req,FRAME.size))
        call['entries'].append((fields, bytes(u.mem_read(self._inst,8))))

    def _watch_write(self, u, access, addr, size, value, _):
        if self._active is None:
            return
        if self._req+28 <= addr and addr+size <= self._req+32:
            return  # ValueSize is the one writable request field.
        written = self._active['written']
        offset = addr-self._value
        require(0 <= offset and offset+size <= len(written), 'guest write outside output or ValueSize')
        written[offset:offset+size] = bytes([1])*size

    def query(self, pin, property_id, capacity, *, verb=GET):
        require(not self.closed and self._active is None, 'closed or busy jack port')
        require(type(pin) is int and pin in (0,1), 'expected Topology KS pin 0 or 1, not a public local ID')
        require(type(property_id) is int and property_id in (DESCRIPTION,DESCRIPTION2), 'unknown jack property')
        require(type(verb) is int and verb in (GET,BASIC), 'jack transport permits GET or BASICSUPPORT only')
        require(type(capacity) is int and 0 <= capacity <= MAX_CAPACITY, 'invalid jack output capacity')
        r = self._r
        u = r.u
        item, target = self._bound(property_id)
        req, inst, val = self._req, self._inst, self._value
        fields = (self._top,0,0xffffffff,item,verb,8,inst,capacity,val if capacity else 0,0)
        instance = struct.pack('<2I',pin,0)
        for p, raw in ((req,FRAME.pack(*fields)), (inst,instance), (val,POISON*capacity)):
            u.mem_write(p-len(LEFT), LEFT+raw+RIGHT)
        call = self._active = {'entries':[], 'written':bytearray(capacity)}
        try:
            status = r.call(target,req)
        finally:
            self._active = None
        require(call['entries'] == [(fields,instance)], 'did not observe exactly this PCPROPERTY_REQUEST at JackProperty')
        count = r.r(req+28)
        final = FRAME.pack(*fields[:7],count,*fields[8:])
        for p, raw in ((req,final), (inst,instance)):
            require(bytes(u.mem_read(p-len(LEFT),len(LEFT)+len(raw)+len(RIGHT))) == LEFT+raw+RIGHT,
                    'unexpected change to request, instance, or guards')
        valid = count if status == 0 else 0
        require(valid <= capacity and call['written'] == bytes([1])*valid+bytes(capacity-valid),
                'actual output writes disagree with valid result length')
        buf = bytes(u.mem_read(val-len(LEFT),len(LEFT)+capacity+len(RIGHT)))
        data = buf[len(LEFT):len(LEFT)+valid]
        require(buf == LEFT+data+POISON*(capacity-valid)+RIGHT, 'output guard or unused capacity changed')
        # Record the observed guest frame, not merely the submitted arguments.
        (entry, tail), = call['entries']
        trace = dict(ordinal=len(self.traces)+1, handler_entries=1, handler_thumb_rva=hex(target-r.d.base),
                     major_target=hex(entry[0]), item_rva=hex(entry[3]-r.d.base), property_id=r.r(entry[3]+4),
                     verb=entry[4], instance_hex=tail.hex(), ks_pin=struct.unpack_from('<I',tail)[0],
                     capacity=entry[7], value_pointer_null=not entry[8], ntstatus='0x%08x'%status,
                     value_size_after=count, valid_bytes=valid, data_hex=data.hex(), guards_intact=True,
                     wave_new_stream_entries=self.new_stream_entries)
        self.traces.append(trace)
        return Reply(status,count,data,trace)

    def close(self):
        """Drop the modeled PortCls owners; this is not a Windows remove test."""
        if self.closed:
            return
        _, _, reg, _, _ = _helpers()
        r = self._r
        for name in ('Wave','Topology'):
            port = r.ports[name]
            require(r.owned.pop(name) == port['p'], 'wrong registered port owner')
            port['registered'] = False
            require(r.release(port) == 0, 'miniport release failed')
        require(r.r(reg.EXT+0x100) == r.adapter, 'wrong adapter owner')
        r.w(reg.EXT+0x100,0)
        r.api('PcUnregisterAdapterPowerManagement',reg.FDO,0,0,0,0,0)
        require(r.method(r.adapter,2) == 0 and not r.allocs and not r.power and r.opened == r.closes == 1,
                'model owners not released')
        require(self.new_stream_entries == 0, 'unexpected stream')
        for hook in self._hooks:
            r.u.hook_del(hook)
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
