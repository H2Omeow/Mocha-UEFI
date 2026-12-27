#!/usr/bin/env python3
"""Replay only the pinned R6 F2 package; emit or reproduce the evidence JSON."""
import sys
sys.dont_write_bytecode=True
import argparse
from collections import Counter
import gc
import json
from pathlib import Path
import pefile
import unicorn
import cryptography
import image
import layout
from machine import Machine
from caller import Caller, eq
from cases import CASES, EN

HERE=layout.HERE
REPORT=HERE/'report.json'


def run(pe,abi,name,kind,setup,scenario):
    m=Machine(pe,abi); m.boot(); h=Caller(m); c=m.card
    if setup!='added': h.prepare()
    if setup in ('online','enabled'): h.d0()
    if setup=='enabled': h.control(EN,write=1,expect_bus=3)
    begin=len(h.observations); steps_before=m.steps
    scenario(h); end=len(h.observations); exercise_steps=m.steps-steps_before
    h.close()
    for i,obs in enumerate(h.observations): obs['phase']='setup' if i<begin else ('exercise' if i<end else 'teardown')
    out={'id':name,'kind':kind,'initial_state':setup,'pass':True,'signed_instructions':m.steps,
         'exercise_signed_instructions':exercise_steps,'invocations':dict(m.invocations),'wdf_request_completions':len(m.completions),
         'sd':dict(c.count),'signed_sd_completions':m.observed_completion,'virtual_delay_ms':m.ms,'IOEx_writes':c.ioex_writes,
         'ready_reads_including_discovery':c.ready_reads,'model_handles_balanced':True,'executable_sections_unchanged':True,'observations':h.observations}
    mapping={n:hex(v-m.base) for n,v in m.cb.items()}
    mapping['SDCompletion']=hex(c.rva) if c.rva is not None else None
    stats={'signed_instructions':m.steps,'signed_sd_completions':m.observed_completion,'wdf_request_completions':len(m.completions),
           'cmd52':c.count['cmd52'],'cmd53':c.count['cmd53'],'query_interface':c.count['query_interface']}
    counts=Counter(stats)
    for ob in h.observations:
        if ob['callback']!='F2Control': continue
        for tr in ob.get('cmd53',[]):
            key=tr['direction']; counts[key+'_cmd53']+=1
            ok=ob['result']==0 and ob['status']=='0x00000000'
            counts[key+('_successes' if ok else '_failed_at_bus')]+=1
            if ok: counts[key+'_successful_bytes']+=tr['bytes']
    ddi=Counter(m.calls); inv=Counter(m.invocations)
    binding={'table':m.bind,'interfaces':m.interfaces,'callbacks_thumb_rva':mapping,
             'executable_sections_mapped':[{'start_rva':hex(lo-m.base),'bytes':hi-lo,'sha256':sha} for lo,hi,sha in m.code_ranges]}
    return out,counts,ddi,inv,binding


def replay():
    pe,release=image.load(); abi,abi_proof=layout.load(); names=[item[0] for item in CASES]; eq(len(names),len(set(names)),'duplicate case id')
    rows=[]; totals=Counter(); ddi=Counter(); inv=Counter(); binding=None
    for name,kind,initial,scenario in CASES:
        try: row,count,calls,callbacks,b=run(pe,abi,name,kind,initial,scenario)
        except Exception as exc: raise RuntimeError(f'{name}: {exc}') from exc
        if b['callbacks_thumb_rva']['SDCompletion']:
            if binding: eq(b,binding,'consistent callback registration')
            else: binding=b
        rows.append(row); totals.update(count); inv.update(callbacks); ddi.update(calls); gc.collect()
    totals.update({'scenarios':len(rows),'positive':sum(r['kind']=='positive' for r in rows),'negative':sum(r['kind']=='negative' for r in rows),
                   'passed':sum(r['pass'] for r in rows),'failed':0})
    eq(totals['cmd53'],totals['tx_cmd53']+totals['rx_cmd53'],'CMD53 trace total')
    return {'format':'mocha-r6-f2-signed-replay/v1','result':'PASS','counts':dict(totals),
            'input':release,'abi':abi_proof,'loader':binding,
            'environment':{'python':sys.version.split()[0],'unicorn':unicorn.__version__,'pefile':pefile.__version__,'cryptography':cryptography.__version__},
            'harness_sha256':{p.name:image.digest(p.read_bytes()) for p in sorted(HERE.glob('*.py'))},
            'counting':'Each scenario boots a fresh signed PE. Counts include setup, exercise and teardown. Signed instruction executions include the linked SD SDK, not external stubs. Failure after a CMD53 is counted separately from requests rejected before bus submission.',
            'limits':['Modeled KMDF, NT and SD bus; in-memory synthetic register/CIS/FIFO data and virtual clock.',
                      'No Windows PnP manager, WDF scheduling/concurrency, physical DMA/IRQ, hot-unplug or independent radio evidence.',
                      'No surprise-removal callback was registered. ExitD0, Release and specific lower removed statuses were exercised; delivery of real removal IRPs, device unload and in-flight removal are untested.',
                      'No F1 miniport, NDIS, firmware, scan/association/Ethernet traffic or physical wireless connectivity tested.'],
            'direct_invocations':dict(inv),'external_calls':dict(ddi),'cases':rows}


def main():
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('--check',action='store_true',help='rerun every case and compare against report.json without updating it'); args=ap.parse_args()
    report=replay(); raw=(json.dumps(report,sort_keys=True,indent=2,ensure_ascii=False)+'\n').encode()
    if args.check:
        if REPORT.read_bytes()!=raw: raise ValueError('regenerated report differs from report.json')
        action='matched'
    else:
        # Only publish after all identity checks and all scenarios pass.
        from tempfile import NamedTemporaryFile
        with NamedTemporaryFile(dir=HERE,prefix='report-',suffix='.tmp',delete=False) as f: f.write(raw); tmp=Path(f.name)
        tmp.replace(REPORT); action='wrote'
    print(action,REPORT.name,'sha256',image.digest(raw)); print(json.dumps(report['counts'],sort_keys=True))


if __name__=='__main__':
    try: main()
    except Exception as exc:
        print(f'FAIL ({type(exc).__name__}): {exc}',file=sys.stderr); raise SystemExit(1)
