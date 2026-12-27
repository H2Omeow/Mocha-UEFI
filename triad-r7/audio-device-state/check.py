#!/usr/bin/python3
"""Reconcile simulated reads on a returned device with archived field observations."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
import field
import lookup
import state

HERE = Path(__file__).resolve().parent
RECEIPT = HERE / 'receipt.json'
MEDIA = HERE.parents[1] / 'windows-desktop/touch-pe/media.py'
MEDIA_SHA = 'ef30b9c824208b41121a5360088d66218ca0ba5e6d9bcc28bd3f612769f4d187'


def need(ok, message):
    if not ok:
        raise ValueError(message)


def encode(obj):
    return (json.dumps(obj, indent=2, sort_keys=True) + '\n').encode('ascii')


def digest(raw):
    return sha256(raw).hexdigest()


def field_rows(captures, controls):
    proof = captures['proof_source']
    libs = controls['dll_sha256']
    need(proof['wim']['sha256'] == controls['wim_sha256'] and proof['receipt_sha256'] == controls['frozen_receipt_sha256'],
         'different source WIM or lookup proof')
    need({n:r['sha256'] for n,r in proof['dlls'].items()} == libs, 'different replay libraries')
    rows = []
    for boot in captures['boots']:
        detail = boot['details_8']; observed = detail['observed']; wim = boot['wim']
        need(wim['dlls'] == proof['dlls'] and detail['raw_type'] == 'REG_DWORD', 'field binary or state type')
        need(observed['public_GetState'] == observed['registry_DeviceState'] == '0x00000004'
             and detail['equal_endpoint_and_values_before_after_history']
             and detail['playback_attempted_by_reader'] is False, 'field observation boundary')
        rows.append(dict(boot=boot['boot_receipt'], photo_record=boot['photo_record'],
                         photo_record_sha256=boot['photo_record_sha256'], host_start=boot['host_start'],
                         image_sha256=boot['image']['sha256'], wim_sha256=wim['sha256'],
                         details_reader_sha256=wim['programs'][field.READER]['sha256'],
                         packaged_driver_sha256=wim['programs'][field.DRIVER]['sha256'],
                         board_instance=observed['board_instance'], driver_version=observed['driver_version'],
                         problem=observed['problem'], public_state=4, raw_dword=4,
                         history=observed['event65'], history_events_scanned=observed['scanned'], playback_attempted=False))
    need(len(rows)==len({r['wim_sha256'] for r in rows})==len({r['photo_record_sha256'] for r in rows})==2,
         'expected two separate field sessions')
    return rows


def run(work):
    need(digest(MEDIA.read_bytes())==MEDIA_SHA, 'unexpected read-only media helper')
    m,c = lookup.load_images()
    controls = lookup.compare_routes(m,c)
    captures = field.run(work)
    rows = field_rows(captures,controls)
    outcomes = []
    for row in controls['cases']:
        outcomes.append({k:row[k] for k in ('route','case','public_hresult','registry_opens','registry_closes')})
    states = {}; traces = {}
    for route in ('registered','singleton'):
        runner,ep,row = lookup.lookup(m,c,route)
        need(row['public_out']==ep!=0 and row['identity']['wrapper']==ep and row['public_hresult']==0, 'use actual returned device')
        result = state.measure(runner,ep)
        identity = row['identity']
        need(int(identity['slot6_thumb_rva'],16)==(int(result['wrapper_getstate_rva'],16)|1)
             and result['reopened_key'].endswith('\\'+identity['render_suffix'])
             and result['wrapper_vtable_rva']==identity['vtable_rva'], 'wrong method or endpoint')
        vtable, = state.words(runner.u,ep)
        release, = state.words(runner.u,vtable+8)
        runner.enter(release,(ep,))
        need(runner.u.reg_read(state.R0)==0 and runner.alloc==[lookup.OBJ] and not runner.inner_cs
             and state.words(runner.u,m.base+lookup.LOCK)==(0,), 'leaked caller reference after state calls')
        states[route]=result
        traces[route]=dict(lookup_full_trace_sha256=row['full_trace_sha256'],
                           state_report_sha256=digest(encode(result)), post_state_release=0)
    need(states['registered']==states['singleton'], 'returned-device routes differ')
    result=states['singleton']; raw=captures['reader_contract']['raw_open']
    need(raw['samDesired']==1 and int(result['read_mask'],16)==0x20119, 'independent read contracts')
    need(not list(work.iterdir()), 'temporary inputs retained')
    return dict(schema='mocha-returned-endpoint-state/1',
                code_sha256={n:digest((HERE/n).read_bytes()) for n in ('check.py','field.py','lookup.py','state.py')},
                media_helper_sha256=MEDIA_SHA, system_libraries=controls['dll_sha256'],
                input_report_sha256=dict(lookup=digest(encode(controls)), field=digest(encode(captures))),
                field_sessions=rows, field_reader_open=raw, field_limits=captures['limits'],
                lookup_controls=outcomes, lookup_and_state_traces=traces, repeated_state=result,
                counts=dict(lookup_controls=len(outcomes), states_per_returned_device=len(result['cases']),
                            state_calls=sum(len(r['cases']) for r in states.values())),
                scope='Normal session-zero local GetDevice path with registry fixtures. Photos concern collection items, '
                      'not a traced GetDevice call on the tablet. Field GUID, getter access result, first writer and '
                      'audio streaming were not observed by this replay.')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--record',action='store_true',help='create a new receipt, never replace one')
    mode.add_argument('--verify',action='store_true',help='recompute and compare with the retained receipt')
    args=parser.parse_args()
    with TemporaryDirectory(prefix='mocha-device-state-') as tmp:
        report=run(Path(tmp))
    raw=encode(report)
    if args.record:
        with RECEIPT.open('xb') as f:
            f.write(raw)
        print('recorded',digest(raw),report['counts'])
    elif args.verify:
        need(RECEIPT.read_bytes()==raw,'fresh result differs from receipt')
        print('verified',digest(raw),report['counts'])
    else:
        sys.stdout.buffer.write(raw)
