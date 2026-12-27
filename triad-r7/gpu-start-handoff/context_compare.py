#!/usr/bin/python3 -B
"""Replay object/handle mismatches against the current ARM32 Add/Prepare/Start code."""
import argparse
import json
import re
import tempfile
from pathlib import Path

import check as base
from stock_context import verify as stock_context

HERE = base.HERE
RESULT = HERE / 'context-comparison.json'
STARTUP_SHA = 'b5ba21ad586bbc509f965dfcfb47effb6d09d99f9518792a583924b1f6d8cf61'
BASE_FIXTURE_SHA = 'b08f138d79385c70ed857b1bb2d4e197c159cbdbdc15f079ae891de462f78eae'
FIELDS = ('same_live_context', 'other_live_context', 'explicit_null', 'not_written')
STATUS = {'S': 'STATUS_SUCCESS', 'N': 'STATUS_DEVICE_NOT_READY', 'D': 'STATUS_NO_SUCH_DEVICE'}


def digest(path):
    data = path.read_bytes()
    return {'bytes': len(data), 'sha256': base.u.sha(data)}


def matrix(text):
    m = re.fullmatch(r'PASS matrix=([SND]{32}) shared=([SND]{8}) queries=(\d+) writes=(\d+) checks=(\d+)', text)
    base.need(m and (int(m[3]), int(m[4])) == (40, 32), 'Unexpected callback counts: ' + text)
    pairs = iter(zip(m[1][::2], m[1][1::2]))
    rows = []
    for owner in ('A', 'B'):
        for physical in ('same', 'other'):
            for field in FIELDS:
                prep, start = next(pairs)
                match = physical == 'same' and field == 'same_live_context'
                base.need((prep, start) == (('S', 'N') if match else ('D', 'D')),
                          f'Unexpected result for {owner}/{physical}/{field}: {prep}/{start}')
                rows.append(dict(start_context=owner, reported_pdo=physical, returned_context_field=field,
                                 prepare=STATUS[prep], start=STATUS[start]))
    shared = []
    pairs = iter(zip(m[2][::2], m[2][1::2]))
    for owner, other in (('A', 'B'), ('B', 'A')):
        for handle in (owner, other):
            prep, start = next(pairs)
            base.need((prep, start) == (('S', 'N') if owner == handle else ('D', 'D')),
                      f'Unexpected shared-PDO result for {owner}/{handle}: {prep}/{start}')
            shared.append(dict(start_context=owner, interface_owner=handle,
                               prepare=STATUS[prep], start=STATUS[start]))
    return dict(cases=rows, shared_pdo=shared)


def one(w, baseline):
    kit = base.build(w)
    pins = {name: digest(w/name) for name in base.PRODUCTS}
    base.need(pins == baseline['twice_built'] and pins['startup.dll']['sha256'] == STARTUP_SHA and
              pins['fixture.dll']['sha256'] == BASE_FIXTURE_SHA, 'Candidate/fixture differs from the startup receipt')
    base.need(base.audit(w) == baseline['stock_kernel'], 'Kernel import audit changed')
    base.need(base.execute_fixture(w) == baseline['fixture_result'], 'Existing startup replay regressed')
    source = HERE/'context_fixture.c'
    deps = [source, HERE/'fixture.c', HERE/'start_handoff.h', base.LAB/'fixture.c',
            base.LAB/'adapter.h', base.RESOURCE/'start_resources.h']
    used = base.u.compile_unit(w, source, 'context_fixture.obj', deps)
    base.need(all(kit.get(k) == v for k, v in used.items()), 'New or changed kit dependency')
    sub = w/'comparison'
    sub.mkdir()
    base.q.execute([base.u.LD, '/dll', '/noentry', '/machine:arm', '/subsystem:console,10.00', '/nodefaultlib',
                    '/nxcompat', '/dynamicbase', '/timestamp:0', '/base:'+hex(base.q.BASE),
                    '/out:comparison/fixture.dll', '/export:Run=ContextRun', *base.OBJECTS, 'context_fixture.obj'], w)
    result = base.execute_fixture(sub)
    return dict(candidate_sha256=pins['startup.dll']['sha256'], objects={n: pins[n] for n in base.OBJECTS},
                baseline_result=baseline['fixture_result'], comparison_object=digest(w/'context_fixture.obj'),
                comparison_pe=digest(sub/'fixture.dll'), fixture_result=result, **matrix(result))


def measure():
    receipt = json.loads((HERE/'receipt.json').read_bytes())
    with tempfile.TemporaryDirectory(prefix='mocha-gpu-start-context-') as tmp:
        a, b = Path(tmp)/'a', Path(tmp)/'b'
        a.mkdir(); b.mkdir()
        first = one(a, receipt)
        base.need(first == one(b, receipt), 'Independent builds or observations differ')
    return dict(schema='mocha-gpu-start-context/2', **first, stock_15035=stock_context(),
                windows_ran=False, hardware_accessed=False,
                scope='ARM32 candidate replay with synthetic PDOs, contexts and assignments. No board observation.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(measure(), indent=2, sort_keys=True) + '\n'
    if args.verify:
        base.need(RESULT.read_bytes() == payload.encode('ascii'), 'Stored context comparison differs')
        print('PASS: 15035 caller/callback flow, 16 context/PDO combinations, 4 shared-PDO handle cases and startup baseline')
    else:
        print(payload, end='')
