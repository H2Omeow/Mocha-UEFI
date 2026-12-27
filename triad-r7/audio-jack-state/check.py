#!/usr/bin/python3 -B
"""Compare held linked Mocha jack answers with the two bounded 15035 Builder state gates."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
from uuid import UUID

from builder_jack import ABI, IIDS, JackPass, eq, hx
from field_inputs import read_field, SYS_SHA
from jack_host import JackHost
from jack_port import JackPort

HERE = Path(__file__).resolve().parent
RECEIPT = HERE/'receipt.json'
CANDIDATE = 'e8470763ccbbde80e55ce96f5ec24150ee2fd3b3bdf30a65901baded9ef58fb4'
OVERFLOW, INVALID, DENIED, NOT_FOUND = 0x80000005, 0xc0000010, 0x80070005, 0x80070490
JACK_SET = UUID(IIDS[1]).bytes_le
RECORD = {1:struct.pack('<7I',3,0,7,14,1,1,1), 2:struct.pack('<2I',0,0)}
LIST = {p:struct.pack('<2I',8+len(v),1)+v for p,v in RECORD.items()}
# These change only the provider-to-host copy of a successful GET. The SYS
# executed and its observed response remains in driver_callbacks for every case.
CHANGE = {'disconnected':(1,8+24,0), 'external':(1,8+16,2), 'presence':(2,8+4,1)}
CLEAN, AFTER, CONT = 'error_or_policy_cleanup','after_conditional_active_call','continue_after_jack'


def case(images, port, name, *, pin=1, change=None, policy=False, sink=0, predecessor=None):
    seen, edits = [], []
    start = len(port.traces)

    def query(ks_pin, prop, capacity, *, verb=1):
        eq((ks_pin,verb),(pin,1),'real host issued GET to the selected pin')
        raw = port.query(ks_pin,prop,capacity,verb=verb)
        data = raw.data
        if change and prop==CHANGE[change][0] and raw.status==0:
            _, off, val = CHANGE[change]
            eq(data,LIST[prop],'only change a known, complete linked reply')
            data = data[:off]+struct.pack('<I',val)+data[off+4:]
            edits.append(dict(property_id=prop,list_offset=off,before=raw.data.hex(),after=data.hex()))
        seen.append(data)
        return raw if data==raw.data else raw._replace(data=data)

    h = JackHost(query,pin=pin,local_id=0x10000|pin,mm=images['MMDevAPI.dll'],
                 ntdll=images['ntdll.dll'],crt=images['msvcrt.dll'])
    try:
        b = JackPass(images['AudioEndpointBuilder.dll'],h,state_hr=sink,discover_unplugged=policy)
        early = b.early()
        eq((h.ifaces,h.allocs,h.refs),({},{},1),'native final Release at both Builder call sites')
        late = b.late_control(predecessor) if predecessor is not None else None
    finally:
        h.close()
    callbacks = port.traces[start:]
    expected = ([(1,0,INVALID,0,b'')] if pin==0 else
                [(p,cap,status,len(LIST[p]),data) for p in (1,2) for cap,status,data in
                 [(0,OVERFLOW,b''),(len(LIST[p]),0,LIST[p])]])
    host = early['host_paths']
    host_io = [row for k,t in host.items() if k.startswith('activate') for row in t['io']]
    eq((len(callbacks),len(host_io),len(seen),len(edits)),
       (len(expected),len(expected),len(expected),int(change is not None)),'complete paired trace')
    for i,((prop,cap,status,n,data),c,t,delivered) in enumerate(zip(expected,callbacks,host_io,seen)):
        eq((c['ordinal'],c['handler_entries'],c['major_target'],c['handler_thumb_rva'],c['item_rva']),
           (start+i+1,1,port.identity['topology_object'],port.identity['handler_thumb_rva'],
            port.identity['item_rvas'][prop-1]),'callback on the same started Topology')
        eq((c['ks_pin'],c['instance_hex'],c['property_id'],c['verb'],c['capacity'],c['value_pointer_null'],
            c['ntstatus'],c['value_size_after'],c['valid_bytes'],c['data_hex'],c['guards_intact'],c['wave_new_stream_entries']),
           (pin,struct.pack('<2I',pin,0).hex(),prop,1,cap,cap==0,hx(status),n,len(data),data.hex(),True,0),
           'actual independent SYS request and unaltered callback result')
        eq((t['phase'],t['ioctl'],t['request_hex'],t['capacity'],t['ntstatus'],t['provider_returned'],
            t['bytes_returned'],t['win32_error'],t['data_hex']),
           ('data' if cap else 'size',0x2f0003,(JACK_SET+struct.pack('<4I',prop,1,pin,0)).hex(),cap,status,n,
            n if status!=INVALID else 0,{0:None,OVERFLOW:234,INVALID:1}[status],delivered.hex()),
           'actual GET request, completed I/O projection and host-delivered bytes')
    methods = [e['method'] for e in early['events'] if e['method'] not in ('Read','StateRequest')]
    eq(methods,(['GetId','QueryInterface','Activate','Get','Activate','Get','Release','Release','Release'] if pin else
                ['GetId','QueryInterface','Activate','Release']),'actual Builder method sequence')
    for p in ((1,2) if pin else (1,)):
        t = host['activate'+str(p)]
        eq((t['property_id'],t['pin'],t['local_id'],t['activation_entered'],t['getter_entered'],t['initializer_hresult']),
           (p,pin,0x10000|pin,True,False,0 if pin else 0x80070001),'real factory initialization result')
        if pin:
            t = host['get'+str(p)]
            e, = (e for e in early['events'] if e['method']=='Get' and e['property_id']==p)
            eq((t['getter_entered'],t['activation_entered'],t['io'],t['cache'],e['index'],e['hresult'],e['data_hex']),
               (True,False,[],'retained-object',0,hx(0),seen[2*p-1][8:].hex()),'cached getter to Builder unchanged')
    eq([e['host_release_count'] for e in early['events'] if 'host_release_count' in e],
       [0,0] if pin else [],'actual host final releases')
    disc = change=='disconnected'
    eq((early['description1_hresult'],early['disconnected'],early['gen_location_equals_internal'],
        early['presence_detect_capability'],early['state_requests'],early['policy_returns']),
       (hx(0 if pin else 0x80070001),int(disc),int(pin!=0 and change!='external'),int(change=='presence'),
        [8] if disc else [],[policy] if disc and sink==0 else []),'early jack gate')
    terminal = disc and (sink!=0 or not policy)
    eq((early['stop'],early['cleanup_r5']), (CLEAN,hx(sink)) if terminal else (CONT,None),'first gate successor')
    if late is not None:
        eq(terminal,False,'do not test the later gate on an already terminated branch')
        failure = predecessor or (0 if disc else sink)
        eq((late['independent_control'],late['original_disconnected'],late['assumed_predecessor_hresult'],
            late['state_requests'],late['stop'],late['cleanup_r5']),
           (True,int(disc),hx(predecessor),[] if predecessor or disc else [1],CLEAN if failure else AFTER,
            hx(failure) if failure else None),'separately entered gate; this is not service progression')
    return dict(case=name,public_local_id=0x10000|pin,ks_pin=pin,modeled_policy=policy,modeled_setter_hr=hx(sink),
                transport_control=change,injected_copy_changes=edits,driver_callbacks=callbacks,early=early,
                independent_late_control=late)


def measure():
    bins,field = read_field()
    images = {n:ABI['Image'](n,v) for n,v in bins.items()}
    runs = {}
    for image in ('field','candidate'):
        with JackPort(image) as port:
            ident = port.identity
            eq((ident['sys_sha256'],ident['signed']),(SYS_SHA,True) if image=='field' else (CANDIDATE,False),
               'actual linked driver identity')
            if image=='field':
                eq((ident['ram_sha256'],ident['wim_sha256'],ident['sys_sha256']),
                   (field['image_sha256'],field['boot_wim_sha256'],field['member_sha256']['MochaAud.sys']),
                   'independently read same photographed release and signed SYS')
            rows = [case(images,port,'unaltered-speaker',predecessor=0),case(images,port,'unaltered-bridge',pin=0)]
            if image=='field':
                for label,opts in [
                    ('changed-isconnected-policy-false',dict(change='disconnected')),
                    ('changed-isconnected-policy-true',dict(change='disconnected',policy=True,predecessor=0)),
                    ('changed-isconnected-setter-denied',dict(change='disconnected',sink=DENIED)),
                    ('changed-genlocation-only',dict(change='external')),
                    ('changed-jackcapabilities-only',dict(change='presence')),
                    ('later-predecessor-not-found',dict(predecessor=NOT_FOUND)),
                    ('later-state-request-denied',dict(predecessor=0,sink=DENIED))]:
                    rows.append(case(images,port,label,**opts))
            eq(port.new_stream_entries,0,'never reached Wave::NewStream')
            runs[image]=dict(identity=ident,cases=rows,new_stream_entries=port.new_stream_entries)
    allrows = [r for run in runs.values() for r in run['cases']]
    return dict(scope='Bounded offline ARM instruction replay with explicit COM, I/O and state sink boundaries.',
                field=field,counts=dict(cases=len(allrows),driver_callbacks=sum(len(r['driver_callbacks']) for r in allrows),
                  changed_host_reply_cases=sum(bool(r['injected_copy_changes']) for r in allrows),
                  conditional_late_controls=sum(r['independent_late_control'] is not None for r in allrows),
                  new_stream_entries=sum(run['new_stream_entries'] for run in runs.values())),runs=runs,
                limits=['The local MMDevAPI factory is entered after interface availability lookup on the selected part.',
                        'The later gate starts after a supplied HRESULT; no intervening service path or cache success is inferred.',
                        'State numbers are arguments to a modeled sink, not endpoint or registry changes.',
                        'No Windows boot, board I/O, playback, signing, trust or image modification.'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--record-new',action='store_true')
    modes.add_argument('--verify',action='store_true')
    args = parser.parse_args()
    report = measure()
    raw = json.dumps(report,indent=2,ensure_ascii=False).encode() + bytes([10])
    if args.record_new:
        with RECEIPT.open('xb') as f:
            f.write(raw)
    elif args.verify:
        eq(RECEIPT.read_bytes(),raw,'reproduced recorded jack state evidence')
    print(json.dumps(dict(**report['counts'],receipt_sha256=hashlib.sha256(raw).hexdigest()),sort_keys=True))


if __name__=='__main__':
    sys.exit(main())
