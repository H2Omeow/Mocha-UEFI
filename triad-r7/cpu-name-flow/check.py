#!/usr/bin/python3
"""Compare packed firmware, 15035 name publication and the CPU console on ordinary host memory."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import capstone

sys.dont_write_bytecode = True
import inputs
from kernel15035 import DENIED, MODEL, ROOT, VENDOR, Kernel, Publisher, need, wide
from loader15035 import Loader15035, legacy_control
from mask15035 import SYSTEM_SHA, inspect_mask

HERE = Path(__file__).resolve().parent
RECEIPT = HERE/'receipt.json'
NAME = 'NVIDIA Tegra K1 (ARM Cortex-A15)'
HIDDEN = 'Not Available'
PRIOR = 'Prior Windows name'
PA = inputs.fw.TABLE


def loader_layout(loader):
    # Setup precedes the replayed registration call. Verify the exact allocation and layout statically.
    dis = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB | capstone.CS_MODE_LITTLE_ENDIAN)
    sites = {0x56c2:'movw r4, #0xb48', 0x56ca:'mov r0, r4', 0x56d0:'bl #0x513c0',
             0x56d4:'str.w r0, [r6, #0x84]', 0x56d8:'cbnz r0, #0x56e2', 0x56e2:'mov r2, r4',
             0x56e4:'movs r1, #0', 0x56e6:'bl #0x2744', 0x56ea:'ldr.w r3, [r6, #0x84]', 0x56f4:'str r4, [r3]'}
    for at, expected in sites.items():
        ins = next(dis.disasm(loader.pe.get_data(at, 4), at, count=1))
        need(ins.mnemonic+' '+ins.op_str == expected, 'unexpected winload setup at '+hex(at))
    return {hex(at): text for at, text in sites.items()}


def routes(pages, loader):
    tables, proof = {}, {}
    for name, label, control in (('field', inputs.FIELD, 'match'), ('candidate', inputs.CAND, 'match'),
                                 ('candidate_other_soc', inputs.CAND, 'other_soc')):
        fw, page = pages[label][control]
        desc, trace = loader.run(page, page_pa=PA)
        need(desc == page[:24] and trace['structure_payload_reads'] == 0, 'SMBIOS3 header boundary')
        size = trace['table_extent']
        need(size == (285 if name == 'candidate' else 246), 'wrong table size')
        tables[name] = (page, desc)
        proof[name] = dict(pack=label, firmware=fw, page_sha256=inputs.sha(page),
                           structures_sha256=inputs.sha(page[32:32+size]), smbios3=trace)
        if name != 'candidate_other_soc':
            legacy_page = legacy_control(page, PA)
            need(legacy_page[32:] == page[32:], 'legacy control changed structure payload')
            translated, legacy = loader.run(legacy_page, 'legacy', PA)
            absent, missing = loader.run(page, 'absent', PA)
            need(translated == desc and absent is None and not missing['store_rvas'], 'loader registration controls')
            tables[name+'_legacy'] = (page, translated)
            tables[name+'_unregistered'] = (page, absent)
            proof[name].update(legacy_header_control=legacy, unregistered_control=missing)
    need(tables['candidate_other_soc'] == tables['field'], 'candidate board gate did not preserve field table')
    return tables, proof


def writes(child='0', denied=None):
    return [(child, k, v, DENIED if denied == k else 0) for k,v in ((VENDOR,'NVIDIA'),(MODEL,NAME))]


def exercise(binary, kernel, table, *, expected_name=None, expected_status=0, attempts=(),
             children=('0',), seed=None, masked=False, reader_denied=False, guard_value=None, **service):
    page, desc = table
    seed_bytes = {k:wide(v) for k,v in (seed or {}).items()}
    vm = Publisher(kernel, page, PA, desc, children=children, seed=seed_bytes, guard_value=guard_value, **service)
    expected = {i:dict(seed_bytes) for i in children}

    def check_writes(events, wanted):
        observed = [e for e in events if e[0] == 'set']
        need(observed == [['set', child, key, text, 1, len(wide(text)), hex(status)]
                          for child,key,text,status in wanted], 'unexpected native registry request: '+repr(observed))
        for child,key,text,status in wanted:
            if not status:
                expected[child][key] = wide(text)
        need(vm.values == expected, 'successful, refused or unrelated values disagree')

    vm.run()
    normal = list(vm.events)
    check_writes(normal, attempts)
    # Independent expectations for the two authenticated whole firmware pages.
    cpu_fields = {inputs.PINS['field_page']:(2, 0, 0), inputs.PINS['cpu_page']:(3, 1, 2)}[inputs.sha(page)]
    wanted_type4 = [] if desc is None or service.get('deny_map') else [['Type4', 175, *cpu_fields]]
    need([i for i in normal if i[0] == 'Type4'] == wanted_type4, 'wrong selected packed type 4')
    marker = len(vm.seen)
    vm.run(later=True)
    later = vm.events[len(normal):]
    check_writes(later, [(c, k, HIDDEN, 0) for c in children for k in (VENDOR, MODEL, 'Identifier')] if masked else [])
    late_path = vm.seen[marker:]
    need('0x53f7d0' in late_path and ('0x54d9b4' in late_path) == masked, 'incorrect later condition')
    guard_reads = [e for e in later if e[0] == 'guard_query']
    need(len(guard_reads) == (2 if guard_value is not None else 0), 'wrong number of policy queries')

    lookups = []
    def query(root, path, which):
        need(root == 0x80000002 and ('\\Registry\\Machine\\'+path).casefold() == (ROOT+'\\0').casefold() and
             which == MODEL, 'reader did not ask for the published CPU0 value')
        data = vm.values.get('0', {}).get(which)
        status = 5 if reader_denied else 2 if data is None else 0
        returned = None if status else data
        lookups.append(dict(status=status, bytes_supplied=0 if returned is None else len(returned),
                            raw_sha256=None if returned is None else inputs.sha(returned)))
        return status, returned

    result = inputs.run_cli(binary, 'inventory', expected_status, query=query, expected_name=expected_name)
    rows = result['first_seven_stdout_rows'] + result['remaining_stdout_rows']
    name_row = 'cpu.windows_name_status='+str(expected_status) if expected_status else 'cpu.windows_name='+expected_name
    need(len(lookups) == 1 and lookups[0]['status'] == expected_status and rows[2] == name_row and
         result['exit_process_arg'] == 2 and result['thread_affinity_calls'] == [] and
         'madt.gicc_count=1 enabled=1' in rows, 'reader or CPU0-only comparison differs')
    return dict(normal_events=normal, later_events=later, mask_ran=masked,
                final_cpu_values={c:{k:v.decode('utf-16le')[:-1] for k,v in d.items()} for c,d in vm.values.items()},
                reader=dict(query=lookups[0], stdout_name_row=rows[2], stdout_sha256=result['stdout_sha256'],
                            cpu_and_display_row=rows[-2], exit_process=result['exit_process_arg']))


def measure():
    packs, hives, pages, files, binary = inputs.packed()
    loader = Loader15035(files['winload.efi'])
    kernel = Kernel(files['ntoskrnl.exe'], files['C_1252.NLS'])
    mask = inspect_mask(files['ntoskrnl.exe'], hives)
    need(all(h['system_sha256'] == SYSTEM_SHA and h['active_set'] == 'ControlSet001' and
             h['hive_sequences'] == [5138,5138] and not h['restrictions_present'] and not h['mask_if_unchanged']
             for h in mask['packed_hives'].values()), 'not the three expected unmasked offline hives')
    tables, firmware = routes(pages, loader)
    cases = {}
    def case(label, route='candidate', **kw):
        try:
            cases[label] = dict(route=route, **exercise(binary, kernel, tables[route], **kw))
        except Exception as exc:
            raise ValueError('case '+label+': '+str(exc)) from exc

    # Field cases use the same updated reader as the candidate: the old field reader lacks this query.
    case('field_empty', 'field', expected_status=2)
    case('field_preserves_prior', 'field', expected_name=PRIOR, seed={MODEL:PRIOR})
    case('candidate_publishes', expected_name=NAME, attempts=writes())
    case('candidate_replaces_placeholder', expected_name=NAME, attempts=writes(), seed={MODEL:HIDDEN, 'Identifier':'Separate ID'})
    case('candidate_other_soc', 'candidate_other_soc', expected_status=2)
    case('legacy_normalized', 'candidate_legacy', expected_name=NAME, attempts=writes())
    case('unregistered', 'candidate_unregistered', expected_status=2)
    case('table_map_refused', expected_status=2, deny_map=True)
    case('processor_root_refused', expected_status=2, deny_root=True)
    case('no_children', expected_status=2, children=())
    case('child_refused', expected_status=2, deny_child='0')
    case('name_write_refused', expected_status=2, attempts=writes(denied=MODEL), deny_set=('0',MODEL))
    case('name_write_refused_prior_kept', expected_name=PRIOR, attempts=writes(denied=MODEL),
         deny_set=('0',MODEL), seed={MODEL:PRIOR})
    case('vendor_write_refused', expected_name=NAME, attempts=writes(denied=VENDOR), deny_set=('0',VENDOR))
    case('name_present_read_refused', expected_status=5, attempts=writes(), reader_denied=True)
    case('existing_children_out_of_order', expected_name=NAME, children=('2','1','0'), deny_child='1',
         attempts=writes('2')+writes('0'))
    case('policy_dword_zero', expected_name=NAME, attempts=writes(), guard_value=(4, bytes(4)))
    case('policy_reg_binary', expected_name=NAME, attempts=writes(), guard_value=(3, b'abcd'))
    case('policy_dword_wrong_length', expected_name=NAME, attempts=writes(), guard_value=(4, b'\x01\x00'))
    case('policy_dword_nonzero', expected_name=HIDDEN, attempts=writes(), guard_value=(4, b'\x01\0\0\0'), masked=True)
    case('policy_nonzero_without_firmware_name', 'field', expected_name=HIDDEN, guard_value=(4, b'\x01\0\0\0'), masked=True)
    return dict(format='mocha-arm32-15035-cpu-name-flow-v1',
                scope='Host memory only. Firmware inputs, EFI addresses, pool, locks, registry services and Win32 APIs '
                      'are modeled. No full boot, live hive, screen, added CPU, GPU, speaker or target access.',
                packs=packs, loader_setup_static=loader_layout(loader), firmware_and_loader=firmware,
                kernel_policy=mask, cases=cases, cases_run=len(cases),
                cli_fixture='Every reader is the packed CPU identity console; one active CPU/GICC, fixed native level/revision '
                            'and an unavailable DXGI are supplied independently of the name. Inventory never sets affinity.')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    opts = ap.add_mutually_exclusive_group()
    opts.add_argument('--record', action='store_true', help='create the initial receipt; never replace a file')
    opts.add_argument('--verify', action='store_true', help='compare freshly measured results without writing')
    args = ap.parse_args()
    result = measure()
    encoded = (json.dumps(result, ensure_ascii=False, indent=2)+'\n').encode()
    if args.record:
        with RECEIPT.open('xb') as f:
            f.write(encoded)
    elif args.verify:
        need(RECEIPT.read_bytes() == encoded, 'name flow differs from the retained receipt')
    print(f"{result['cases_run']} comparisons; {len(result['packs'])} packed WIMs; receipt sha256 {hashlib.sha256(encoded).hexdigest()}")
    for label in ('field_empty','candidate_publishes','name_write_refused','name_present_read_refused','policy_dword_nonzero'):
        print(label, result['cases'][label]['reader']['stdout_name_row'])


if __name__ == '__main__':
    main()
