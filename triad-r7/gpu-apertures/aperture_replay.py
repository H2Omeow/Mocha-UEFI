"""Run the real integrated ARM Thumb functions. Returned VAs are unmapped tokens."""
from collections import Counter
from itertools import permutations
import struct
import replay as rt

MAP, UNMAP = 40 << 20, 41 << 20
OWNER, VIEW = rt.OUT + rt.PAGE - 28, rt.OUT + 4
A, B, N = 0x80000000, 0x90000000, 0x1000000
EMPTY, BUSY, READY, DRAIN, QUARANTINE = range(5)
BAD_STATE, NO_MEMORY = 0xc0000184, 0xc000009a
BASE = ['info', 'enumerator', 'hardware_id']
ZERO = bytes(28)
P = rt.P32


def state(phase, a=0, b=0):
    return P(phase, rt.HANDLE, UNMAP | 1, a, N if a else 0, b, N if b else 0)


def good():
    return [(0,0,A),(1,0,B)]


class Machine(rt.Thumb):
    def __init__(self, image, board):
        super().__init__(image)
        self.bars = board['memory']; self.count = Counter(); self.negative = Counter(); self.edges = Counter()
        self.source = [rt.memory(*r) for r in self.bars] + [rt.irq(0x52,7,1),rt.irq(0xc5,9,2)]
        for addr in (MAP,UNMAP):
            self.u.mem_map(addr, rt.PAGE, rt.uc.UC_PROT_READ | rt.uc.UC_PROT_EXEC)
            self.u.mem_write(addr, bytes((0x70,0x47)))
            self.u.hook_add(rt.uc.UC_HOOK_CODE,self.mapping,begin=addr,end=addr)
        self.reset()

    def reset(self):
        self.u.mem_write(rt.OUT,b'\xa5'*rt.PAGE); self.u.mem_write(OWNER,ZERO)
        self.setup(); self.maps = []; self.unmaps = []

    def setup(self, cfg=None, ds=None, blob=None):
        c = {} if cfg is None else cfg; self.cfg = c
        raw = rt.packet(self.source if ds is None else ds) if blob is None else blob
        self.lptr = c.get('list_ptr', self.at_end(raw))
        values = [48,0x300e,rt.HANDLE,0,rt.CB|1,0,MAP|1,0,0,0,0,UNMAP|1]
        for i,what in ((0,'size'),(1,'version'),(2,'handle'),(4,'info_fn'),(6,'map_fn'),(11,'unmap_fn')):
            values[i] = c.get(what,values[i])
        b = P(*values)[:c.get('prefix_present',48)]
        self.iface = rt.IFR+rt.PAGE-len(b)
        if b: self.u.mem_write(self.iface,b)
        self.iface = c.get('iface',self.iface)

    def observe(self,u,addr,size,unused):
        rt.need(bytes(u.mem_read(OWNER,4)) == P(BUSY),'OS call outside single-owner acquisition')
        super().observe(u,addr,size,unused)

    def mapping(self,u,addr,size,_):
        regs = [u.reg_read(r) for r in rt.ARG]; sp = u.reg_read(rt.ar.UC_ARM_REG_SP)
        rt.need(bytes(u.mem_read(OWNER,4)) == P(BUSY) and regs[0] == rt.HANDLE and sp % 8 == 0,
                'wrong callback owner, dxgkrnl handle or ARM stack alignment')
        if addr == MAP:
            rt.need(self.maps,'unexpected mapping callback'); slot,st,va = self.maps.pop(0)
            length,io,user,cache,out = struct.unpack('<5I',u.mem_read(sp,20))
            base,n = self.bars[slot]
            rt.need(regs[2:] == [base,0] and (length,io,user,cache) == (n,0,0,0),
                    f'wrong address, extent, InIoSpace, MapToUserMode or cache type: {regs} {length,io,user,cache}')
            rt.need(rt.STACK <= out <= rt.STACK+rt.PAGE-4 and bytes(u.mem_read(out,4)) == P(0), 'invalid stale VA output')
            u.mem_write(out,P(va)); self.trace.append('map'+str(slot)); self.edges['map'] += 1
        else:
            rt.need(self.unmaps,'unexpected unmap callback'); va,st = self.unmaps.pop(0)
            rt.need(regs[1] == va, 'did not use exact VA returned by dxgkrnl')
            self.trace.append('unmap'); self.edges['unmap'] += 1
        for r in rt.ARG[1:]: u.reg_write(r,0xa5badbad)
        u.reg_write(rt.ARG[0],st)

    def perform(self, fn, args, status, after, trace=(), view=None, maps=(), unmaps=()):
        self.maps = list(maps); self.unmaps = list(unmaps)
        expected = bytearray(self.u.mem_read(rt.OUT,rt.PAGE)); p = OWNER-rt.OUT
        expected[p:p+28] = after
        if view is not None: expected[VIEW-rt.OUT:VIEW-rt.OUT+16] = view
        st = self.call(fn,args)
        rt.need(st == status, f'{fn}: status {st:#x}, expected {status:#x}; {self.trace}')
        rt.need(self.trace == list(trace) and not self.maps and not self.unmaps, f'{fn}: {self.trace} != {trace}')
        rt.need(expected == self.u.mem_read(rt.OUT,rt.PAGE), f'{fn}: wrong owner, views, or surrounding bytes')
        self.count[fn] += 1
        if st: self.negative[fn] += 1

    def acq(self, status, after, route=BASE, maps=(), unmaps=(), ptr=OWNER):
        self.perform('AcquireApertures',[self.iface,self.cfg.get('add_pdo',rt.PDO),ptr],status,after,
                     list(route)+['map'+str(i) for i,_,_ in maps]+['unmap']*len(unmaps), maps=maps,unmaps=unmaps)

    def get(self,status,after,view=None,src=OWNER,dst=VIEW):
        self.perform('GetApertureViews',[src,dst],status,after,view=(bytes(16) if view is None else view) if dst == VIEW else None)

    def rel(self,status,after,unmaps=(),ptr=OWNER):
        self.perform('ReleaseApertures',[ptr],status,after,['unmap']*len(unmaps),unmaps=unmaps)


def run(image,board):
    m = Machine(image,board); ready = state(READY,A,B); views = P(A,N,B,N); src = m.source
    for ds in permutations(src):
        m.reset(); m.setup(ds=ds); m.acq(0,ready,maps=good()); m.get(0,ready,views)
        m.acq(BAD_STATE,ready,()); m.setup({'handle':0,'unmap_fn':0}) # release uses its saved pair
        m.rel(0,ZERO,[(B,0),(A,0)]); m.get(BAD_STATE,ZERO); m.rel(0,ZERO)
    # Adjacent virtual mappings and all accepted physical orders are valid; physical/virtual order is unrelated.
    for x,y in ((A,A+N),(A+N,A),(0xf0000000,0xff000000)):
        m.reset(); s=state(READY,x,y); m.acq(0,s,maps=[(0,0,x),(1,0,y)])
        m.get(0,s,P(x,N,y,N)); m.rel(0,ZERO,[(y,0),(x,0)])
    m.reset()
    for c in ({'map_fn':0},{'unmap_fn':0},{'info_fn':0},{'version':0},{'handle':0},{'add_pdo':0},
              {'iface':0},{'iface':rt.IFR+1},{'iface':0xfffffff0}):
        m.setup(c); m.acq(rt.INVALID,ZERO,())
    for n in range(4,48,4):
        m.setup({'size':n,'prefix_present':n}); m.acq(rt.INVALID,ZERO,())
    for what,trace,st in [('pdo',['info'],rt.NO_DEV),('info_status',['info'],rt.FAILED),
            ('enumerator_status',BASE[:2],rt.TOO_SMALL),('hardware_id_status',BASE,rt.TOO_SMALL)]:
        m.setup({what:0x01000000 if what == 'pdo' else st}); m.acq(st,ZERO,trace)
    for val in (rt.multi('ACPI\\MOCH0015'),rt.multi('ROOT\\MOCH0016'),rt.multi('ACPI\\MOCH00160'),rt.utf16(rt.ID+'\0')):
        m.setup({'hardware_id':val}); m.acq(rt.NO_DEV,ZERO)
    for i,d in enumerate(src):
        for typ in range(256):
            if typ == d[0]: continue
            ds=list(src); ds[i] = rt.mutate(d,0,'B',typ); m.setup(ds=ds); m.acq(rt.BAD,ZERO)
    for ds in (src[:3],src+[src[0]],[rt.memory(0x538f0000,0x1000)]+src[1:],
               [rt.memory(0x57000000,0x1000)]+src[1:],src[:2]+[src[3],src[3]]):
        m.setup(ds=ds); m.acq(rt.BAD,ZERO)
    for ptr in (0,OWNER+1,0xfffffff0):
        m.setup(); m.acq(rt.INVALID,ZERO,(),ptr=ptr); m.rel(rt.INVALID,ZERO,ptr=ptr); m.get(rt.INVALID,ZERO,src=ptr)
    for ptr in (0,VIEW+1,0xfffffffc,OWNER,OWNER+12,OWNER-4): m.get(rt.INVALID,ZERO,dst=ptr)
    # Failed map outputs are expressly ignored, even if non-null. No fallback, no unmap of output on failure.
    for err,st in [(rt.FAILED,rt.FAILED),(NO_MEMORY,NO_MEMORY),(0x103,rt.FAILED),(0x80000005,0x80000005)]:
        m.reset(); m.acq(st,ZERO,maps=[(0,err,0xdead0100)]); m.get(BAD_STATE,ZERO)
        m.acq(st,ZERO,maps=[(0,0,A),(1,err,0xdead0100)],unmaps=[(A,0)]); m.get(BAD_STATE,ZERO)
        # Rollback failure takes precedence; dangling BAR0 is inaccessible and can be released later.
        hold=state(DRAIN,A)
        m.acq(rt.TOO_SMALL,hold,maps=[(0,0,A),(1,err,0xdead0100)],unmaps=[(A,rt.TOO_SMALL)])
        m.acq(BAD_STATE,hold,()); m.get(BAD_STATE,hold); m.rel(rt.FAILED,hold,[(A,0x103)])
        m.rel(0,ZERO,[(A,0)]); m.acq(0,ready,maps=good()); m.rel(0,ZERO,[(B,0),(A,0)])
    for err,st in [(NO_MEMORY,NO_MEMORY),(0x103,rt.FAILED),(0x80000005,0x80000005)]:
        m.reset(); m.acq(0,ready,maps=good()); hold=state(DRAIN,A,B); one=state(DRAIN,A)
        m.rel(st,hold,[(B,err)]); m.get(BAD_STATE,hold); m.acq(BAD_STATE,hold,())
        m.rel(st,one,[(B,0),(A,err)]); m.get(BAD_STATE,one); m.rel(0,ZERO,[(A,0)]); m.rel(0,ZERO)
    for v in (0,1,0x81000001,0xfffff000):
        m.reset(); m.acq(rt.BAD,ZERO,maps=[(0,0,v)],unmaps=[(v,0)] if v else [])
        m.acq(rt.BAD,ZERO,maps=[(0,0,A),(1,0,v)],unmaps=([(v,0)] if v else [])+[(A,0)])
        if v:
            hold=state(DRAIN,A,v); m.acq(rt.FAILED,hold,maps=[(0,0,A),(1,0,v)],unmaps=[(v,rt.FAILED)])
            m.get(BAD_STATE,hold); m.rel(0,ZERO,[(v,0),(A,0)])
    for v in (A+rt.PAGE,A-rt.PAGE,A+N-rt.PAGE,A-N+rt.PAGE):
        m.reset(); m.acq(rt.BAD,ZERO,maps=[(0,0,A),(1,0,v)],unmaps=[(v,0),(A,0)])
    m.reset(); q=state(QUARANTINE,A,A); m.acq(rt.BAD,q,maps=[(0,0,A),(1,0,A)])
    m.get(BAD_STATE,q); m.rel(BAD_STATE,q); m.acq(BAD_STATE,q,()) # ambiguous token: no double unmap
    # Torn/corrupt owner is not authority. In-flight, malformed and quarantined states never expose views.
    for s in [P(BUSY)+bytes(24),P(0xffffffff)+bytes(24),rt.mutate(ready,0,'I',EMPTY),rt.mutate(ready,4,'I',0),
              rt.mutate(ready,8,'I',0),rt.mutate(ready,12,'I',A+1),rt.mutate(ready,16,'I',N-4),
              rt.mutate(ready,20,'I',A),rt.mutate(ready,20,'I',0),rt.mutate(ready,24,'I',0)]:
        m.reset(); m.u.mem_write(OWNER,s); m.get(BAD_STATE,s); m.acq(BAD_STATE,s,()); m.rel(BAD_STATE,s)
    return {'calls':sum(m.count.values()),'non_success_returns':sum(m.negative.values()), 'by_function':dict(m.count),
            'callback_calls':dict(m.edges),'valid_descriptor_permutations':24,'malformed_descriptor_types':1020,
            'unicorn':rt.uc.__version__, 'hardware_mapped_or_dereferenced':False,'synthetic_callback_results_only':True}
