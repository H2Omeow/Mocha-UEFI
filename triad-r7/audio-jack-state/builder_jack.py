"""Execute the jack leg of AudioEndpointBuilder 15035, not the endpoint service.

The early run starts at the real function entry. A separately labelled, conditional
suffix tests what a *later* gate does with that flag; it does not connect the two PCs.
"""
from collections import Counter
from pathlib import Path
import runpy
from uuid import UUID

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_R1 as R1, UC_ARM_REG_R2 as R2,
                               UC_ARM_REG_R3 as R3, UC_ARM_REG_R6 as R6)

ABI = runpy.run_path(str(Path(__file__).resolve().parents[1]/'audio-host-decision/inputs.py'))
DATA, STOP, TOP, PC, R0, R5, R7, LR, SP = (ABI[k] for k in ('DATA','STOP','TOP','PC','R0','R5','R7','LR','SP'))
eq, machine, put, words = (ABI[k] for k in ('eq','machine','put','words'))
IID_PART = 'ae2de0e4-5bca-4f2d-aa46-5d13f8fdb3a9'
IIDS = {1:'4509f757-2d46-4637-8e62-ce7db944f57b',2:'478f3a9b-e0c9-4827-9228-6f5505ffe76a'}
ENTRY, CONTINUE, CLEANUP, EARLY_ERROR = 0x1b0fc, 0x1b392, 0x1cbba, 0x1cbbe
LATE, AFTER_LATE = 0x1c812, 0x1c866
GET_SITES = {1:0x1b26c,2:0x1b2d2}
OFFS = {1:(0x2a0,28),2:(0x200,8)}
SLOTS = {'endpoint':{5:'GetId'},'connector':{0:'QueryInterface'},'part':{2:'Release',13:'Activate'},
         'jack1':{2:'Release',4:'Get'},'jack2':{2:'Release',4:'Get'},'state_sink':{6:'StateRequest'}}
BREAKS = {CONTINUE:'continue_after_jack',CLEANUP:'error_or_policy_cleanup',EARLY_ERROR:'endpoint_id_cleanup',
          AFTER_LATE:'after_conditional_active_call'}


def hx(value):
    return f'0x{value:08x}'


class JackPass:
    def __init__(self, builder, host, *, state_hr=0, discover_unplugged=False, id_hr=0):
        self.b, self.host = builder, host
        self.u = u = machine(builder)
        self.state_hr, self.policy, self.id_hr = state_hr, bool(discover_unplugged), id_hr
        self.events, self.targets, self.obj, self.reports = [], {}, {}, {}
        self.requests, self.policies, self.refs = [], [], Counter()
        self.seen = Counter()
        self.end = self.early_row = None
        for i,(name,methods) in enumerate(SLOTS.items()):
            ptr = self.obj[name] = DATA+0x400+i*0x100
            put(u,ptr,ptr+4)
            for slot, method in methods.items():
                put(u,ptr+4+slot*4,self.stub(name,method))
        self.opaque_id = DATA+0x1400
        u.mem_write(self.opaque_id,('fixture:MochaRender'+chr(0)).encode('utf-16le'))
        eq(builder.words(0x632dc),(builder.base+0x632dc,),'offline trace sentinel')
        eq(builder.words(0x694cc),(builder.base+0x21981,),'ordinary target image indirect-call thunk')
        eq(builder.imports[b'PerformEndpointDiscoveryForUnpluggedEndpoints'],builder.base+0x6c0cc,'policy import')
        put(u,builder.imports[b'PerformEndpointDiscoveryForUnpluggedEndpoints'],self.stub('policy','Read'))
        u.hook_add(UC_HOOK_CODE,self.hook)

    def stub(self, name, method):
        addr = STOP+8*(len(self.targets)+1)
        self.targets[addr] = (name,method)
        self.u.mem_write(addr,bytes.fromhex('7047'))  # BX LR in the fixture area only
        return addr|1

    def hook(self, u, pc, size, unused):
        off = pc-self.b.base
        if off in self.stops:
            self.end = off
            u.emu_stop()
        elif pc in self.targets:
            name,method = self.targets[pc]
            hr = self.dispatch(name,method)
            u.reg_write(R0,hr)
        elif self.b.base <= pc < self.b.base+self.b.size:
            self.seen[off] += 1
        else:
            raise AssertionError(f'unexpected instruction address {pc:#x}')

    def dispatch(self, name, method):
        u = self.u
        site = (u.reg_read(LR)&~1)-self.b.base-2
        a,b,c,d = (u.reg_read(r) for r in (R0,R1,R2,R3))
        frame = u.reg_read(R7)
        evt = dict(method=method,object=name,call_rva=hex(site))
        self.events.append(evt)
        if name == 'policy':
            eq(site+2,0x1b388,'LR after BL to import thunk')
            evt.update(call_rva='0x1b384',returned=self.policy)
            self.policies.append(self.policy)
            return int(self.policy)
        eq(a,self.obj[name],'COM This for '+method)
        if method == 'GetId':
            eq((site,b,words(u,b)),(0x1b1b0,frame+0x18,(0,)),'early endpoint GetId')
            if self.id_hr < 0x80000000:
                put(u,b,self.opaque_id)
            evt.update(hresult=hx(self.id_hr))
            return self.id_hr
        if method == 'QueryInterface':
            guid = str(UUID(bytes_le=bytes(u.mem_read(b,16))))
            eq((site,guid,c,words(u,c)),(0x1b22a,IID_PART,frame+0x30,(0,)),'connector -> IPart')
            put(u,c,self.obj['part'])
            self.refs['part'] += 1
            evt.update(iid=guid,hresult=hx(0))
            return 0
        if method == 'Activate':
            guid = str(UUID(bytes_le=bytes(u.mem_read(c,16))))
            pid = {0x1b24a:1,0x1b2b4:2}[site]
            eq((self.refs['part'],b,guid,d,words(u,d)),(1,1,IIDS[pid],frame+{1:0xcc,2:0xec}[pid],(0,)),
               'active part, CLSCTX, jack IID and initialized output')
            res = self.host.activate(pid)
            eq(res.data,None,'initialization has no public description output')
            if res.hresult < 0x80000000:
                key = 'jack'+str(pid)
                self.refs[key] += 1
                put(u,d,self.obj[key])
            self.reports['activate'+str(pid)] = res.trace
            evt.update(property_id=pid,clsctx=b,iid=guid,hresult=hx(res.hresult))
            return res.hresult
        if method == 'Get':
            pid = int(name[-1]); offset,n = OFFS[pid]
            eq((self.refs[name],site,b,c),(1,GET_SITES[pid],0,frame+offset),'live jack, index 0 and output slot')
            res = self.host.get(pid,b)
            if res.hresult < 0x80000000:
                eq(len(res.data),n,'public jack description bytes')
                u.mem_write(c,res.data)
            else:
                eq(res.data,None,'do not interpret output on failure')
            self.reports['get'+str(pid)] = res.trace
            evt.update(property_id=pid,index=b,hresult=hx(res.hresult),
                       data_hex=None if res.data is None else res.data.hex())
            return res.hresult
        if method == 'Release':
            eq((self.refs[name],site),(1,{'part':0x1b356,'jack1':0x1b342,'jack2':0x1b32c}[name]),'matching release')
            self.refs[name] -= 1
            if name in ('jack1','jack2'):
                final = self.host.release(int(name[-1]))
                eq(final,0,'actual last host interface Release')
                evt['host_release_count'] = final
                return final
            return 0
        if method == 'StateRequest':
            expected = {0x1b37a:8,0x1c85c:1}
            eq((b,c),(self.obj['endpoint'],expected[site]),'reported endpoint and requested state')
            evt.update(argument='same endpoint input',requested=c,supplied_hresult=hx(self.state_hr))
            self.requests.append(c)
            return self.state_hr
        raise AssertionError(method)

    def run(self, start, stops):
        self.end, self.stops = None, stops
        self.u.emu_start((self.b.base+start)|1,STOP,count=10000)
        eq(self.end in stops,True,'bounded caller reached a named successor')
        eq(self.u.reg_read(PC),self.b.base+self.end,'actual stop address')

    def early(self):
        eq(self.early_row,None,'early entry runs only once')
        u = self.u
        # Two arguments unused by this prefix are distinct opaque caller values.
        for reg,val in ((R0,DATA+0x1800),(R1,self.obj['endpoint']),
                        (R2,self.obj['connector']),(R3,DATA+0x1900)):
            u.reg_write(reg,val)
        put(u,TOP,self.obj['state_sink'])
        self.run(ENTRY,{CONTINUE,CLEANUP,EARLY_ERROR})
        frame = u.reg_read(R7)
        eq((frame,u.reg_read(SP),words(u,frame+0xc),words(u,frame+0x108)),
           (TOP-0x2e8,TOP-0x308,(self.obj['endpoint'],),(self.obj['state_sink'],)),'native frame from entry')
        eq(any(self.refs.values()),False,'all jack/part references released in prefix')
        eq((self.seen[ENTRY],self.seen[0x1c85c]),(1,0),'entry ran, later active gate never executed')
        got_flags = self.end != EARLY_ERROR
        row = dict(entry=hex(ENTRY),stop=BREAKS[self.end],stop_rva=hex(self.end),
                   cleanup_r5=hx(u.reg_read(R5)) if self.end!=CONTINUE else None,
                   description1_hresult=hx(words(u,frame+0x14)[0]) if got_flags else None,
                   disconnected=words(u,frame+0x34)[0] if got_flags else None,
                   gen_location_equals_internal=words(u,frame)[0] if got_flags else None,
                   presence_detect_capability=words(u,frame+0x20)[0] if got_flags else None,
                   events=list(self.events),state_requests=list(self.requests),policy_returns=list(self.policies),
                   host_paths=dict(self.reports),transient_references_released=True)
        self.early_row = row
        return row

    def late_control(self, predecessor_hr):
        """Only test the suffix. Do not infer that any unsimulated work got here."""
        eq(self.early_row['stop'],'continue_after_jack','only run conditional suffix after nonterminal prefix')
        eq(self.end,CONTINUE,'run one conditional suffix per case')
        n, k = len(self.events), len(self.requests)
        self.u.reg_write(R0,predecessor_hr)  # supplied return from +0x192ec; callee did not run
        self.u.reg_write(R6,self.obj['endpoint'])
        self.run(LATE,{AFTER_LATE,CLEANUP})
        eq(self.seen[0x1c80e],0,'do not represent a simulated predecessor as an executed call')
        return dict(independent_control=True,start_rva=hex(LATE),assumed_predecessor_hresult=hx(predecessor_hr),
                    original_disconnected=words(self.u,self.u.reg_read(R7)+0x34)[0],
                    stop=BREAKS[self.end],stop_rva=hex(self.end),events=self.events[n:],
                    state_requests=self.requests[k:],cleanup_r5=hx(self.u.reg_read(R5)) if self.end==CLEANUP else None)
