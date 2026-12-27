#!/usr/bin/python3
"""Rebuild and verify the OUT5 resource study. No target OS or hardware required."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
import wire
import replay
import framework_replay

HERE = Path(__file__).resolve().parent
RECEIPT = HERE / 'receipt.json'
SOURCES = ('wire.asl', 'wire.py', 'resource.h', 'resource.c', 'test_abi.c', 'replay.py',
           'prepare.h', 'prepare.c', 'lifecycle.c', 'kmdf_fixture.c', 'framework_build.py',
           'framework_replay.py', 'check.py')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def reconcile(table, selector, callbacks):
    f, ev = table['fixture'], table['evidence']
    require((f['path'], f['hid'], f['access'], f['base'], f['length'], f['descriptor_count']) ==
            (r'\_SB.PWR5', 'MKPW0001', 'ReadOnly', 0x6000667c, 4, 1), 'unexpected private fixture')
    require(all(table[k] is False for k in ('os_delivery','board_authority','hardware_accessed','firmware_modified')),
            'unexpected board or guest operation')
    require(ev['unchanged_gpu']['target_bytes'] == 0 and all(ev[k]['board_crs_target_bytes'] == 0
            and ev[k]['gpu_ssdt_sha256'] == ev['unchanged_gpu']['sha256'] for k in ('original','split')),
            'frozen board does not match standalone-fixture premise')
    sel = selector['arm_replay']
    require(selector['builds_identical'] and selector['imports'] == [] and selector['descriptor_bytes'] == 16
            and selector['output_bytes'] == callbacks['configuration']['context_bytes'] == 12,
            'selector and framework layouts do not agree')
    require(sel['calls'] == sel['accepted'] + sel['rejected'] and sel['max_accepted_last_byte'] == '0x7fffffffffffffff',
            'selector acceptance range or totals changed')
    log = {v['case']:v for v in callbacks['events']}
    require(len(log) == callbacks['callback_invocations'] == len(callbacks['events']) and
            callbacks['guarded_contexts'] == 2 and callbacks['identical_builds'] == 2, 'incomplete framework replay')
    second = log['B_start']['retained_starts'][1]
    first = log['A_start']['retained_starts'][0]
    moved = log['A_rebalanced']['retained_starts'][0]
    require(len({first, moved, second}) == 3 and all(int(s,16)>0xffffffff for s in (first,moved,second)),
            'relocation or high-address control missing')
    require(log['A_release']['retained_starts'] == ['0x0',second] and
            log['A_rebalanced']['retained_starts'] == [moved,second] and
            log['B_release']['retained_starts'] == [moved,'0x0'] and
            log['A_release_final']['retained_starts'] == ['0x0','0x0'], 'lifecycle isolation failed')
    require(set(table['controls']) == {'wrong_word','wrong_length','wrong_access','extra'}, 'missing compiled control')
    for name in table['controls']:
        rejected, restored = log['compiled_'+name], log['A_recover_'+name]
        require(rejected['status'] == '0xc0000182' and rejected['retained_starts'] == ['0x0',second] and
                restored['status'] == '0x00000000' and restored['retained_starts'] == [moved,second],
                'compiled control or recovery mismatch: '+name)
    dispatch = Counter(op for entry in log.values() for op in entry['calls'])
    require(dict(dispatch) == callbacks['framework_calls'], 'inconsistent WDF call accounting')
    return {'selector_calls':sel['calls'], 'selector_accepted':sel['accepted'], 'selector_rejected':sel['rejected'],
            'compiled_controls_rejected':len(table['controls']), 'callback_invocations':len(log),
            'modeled_framework_calls':sum(dispatch.values()), 'contexts_checked':2,
            'rebalance_changed_address':True, 'old_address_cleared_on_rejection':True}


def collect():
    with TemporaryDirectory(prefix='mocha-out5-integrated-') as tmp:
        work = Path(tmp)
        table = wire.run(work)
        selector = replay.run(work)
        callbacks = framework_replay.run(work, table)
        require(not list(work.iterdir()), 'test left build artifacts in scratch')
    return {'schema':'mocha-out5-resource/1', 'results':reconcile(table,selector,callbacks),
            'source_sha256':{n:sha256((HERE/n).read_bytes()).hexdigest() for n in SOURCES},
            'wire':table, 'selector':selector, 'framework':callbacks,
            'scope':{'guest_pnp_observed':False,'board_authority_established':False,'hardware_io':False,
                     'embedded_in_boot_image':False,'ready_for_device':False,
                     'assumption':'The OS would supply both lists for this FDO in one PrepareHardware call. '
                                  'Descriptor contents alone do not prove provenance or exclusive page ownership.'}}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    opt = p.add_mutually_exclusive_group()
    opt.add_argument('--verify',action='store_true',help='rebuild and compare the full receipt (default)')
    opt.add_argument('--record',action='store_true',help='create the missing receipt; never replace it')
    args = p.parse_args()
    record = collect()
    raw = (json.dumps(record,sort_keys=True,indent=2)+'\n').encode()
    if args.record:
        with RECEIPT.open('xb') as out:
            out.write(raw)
    else:
        require(RECEIPT.read_bytes() == raw, 'saved OUT5 resource receipt differs from rebuilt evidence')
    print('PASS', sha256(raw).hexdigest(), json.dumps(record['results'],sort_keys=True))


if __name__ == '__main__':
    main()
