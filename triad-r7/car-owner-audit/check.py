#!/usr/bin/python3
"""Relate the same menu 9 bytes across the clock topology, AML and 15035 driver indexes."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
import aml
import store
import tree

HERE = Path(__file__).resolve().parent
RECEIPT = HERE / 'receipt.json'
ACPI = 'ACPI\\'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def encode(value):
    return (json.dumps(value, indent=2, sort_keys=True) + '\n').encode('ascii')


def join(t, a, s, board, original):
    fw = s['menu9_firmware']
    installed = fw['linked_sha256']
    ram, miui = (t['trees'][key] for key in ('ram_control', 'miui'))
    require(installed['control_dtb'] == ram['source']['sha256'] and
            fw['linked_offsets']['control_dtb'] == ram['source']['packaged_dtb_offsets']['menu_9'], 'wrong control DTB')
    evidence = board['evidence']
    hashes = {key:evidence[key]['dsdt_sha256'] for key in ('original','split')}
    require(hashes['original'] == sha256(original).hexdigest() and
            installed['dsdt_template_body'] == sha256(original[36:]).hexdigest() and
            {key:v['dsdt_sha256'] for key,v in a['tables'].items()} == hashes and
            installed['gpu_ssdt'] == evidence['unchanged_gpu']['sha256'], 'wrong board-table provenance')
    car = ram['providers'][ram['car_path']]
    gpu, = ram['consumers']['gpu']
    sd, = [n for n in ram['consumers']['sd'] if n['path']=='/sdhci@700b0400']
    specs = fw['control_DTB_clock_specifiers']
    require(car['reg']==[0x60006000,0x1000] and all(r['compatible']==car['compatible'] for r in specs) and
            [(r['provider'],r['phandle'],r['args']) for r in gpu['clocks']] ==
            [(r['path'],r['phandle'],[r['argument']]) for r in specs] and
            [(r['name'],r['car_id']) for r in gpu['clocks']]==[('gpu',184),('pwr',267)] and
            [(r['provider'],r['car_id']) for r in sd['clocks']]==[(car['path'],69)], 'different clock consumers')
    require(t['runtime_use']=='unobserved' and not gpu['available_in_tree'] and
            miui['consumers']['gpu'][0]['clocks'] is None, 'DT runtime inference')
    sd_word, root, out5 = (int(a[k],16) for k in ('sd_source_address','pllp_base_address','gpu_pwr_address'))
    require([v-car['reg'][0] for v in (sd_word,root,out5)]==[0x1bc,0xa0,0x67c] and
            all(v['accesses_per_direct_call']==[dict(op='read',bits=32,address=hex(sd_word))] and
                v['sweep_cases']==2048 for v in a['tables'].values()), 'wrong clock word')
    cases = a['parent_comparisons']
    require(a['host_simulation'] and not a['hardware_io'] and
            all(v['aml_report_hz']==102000000 and v['sd_source_word']=='0x6' and not v['frequency_measured']
                for v in cases.values()) and not cases['off']['model_pllp_on'] and
            [cases[k]['modeled_sd_configured_hz'] for k in ('default_12','override_204','override_216')]==
            [102000000,51000000,54000000], 'SD model is not a measurement')
    nodes = fw['nodes']; fixture = board['fixture']; pwr = nodes['PWR5']
    require(pwr['published_in_menu9'] is False and pwr['fixture_aml_sha256']==fixture['aml_sha256'] and
            pwr['resource']==[fixture['access'],hex(out5),4] and
            all(evidence[k]['board_crs_target_bytes']==0 for k in hashes), 'test device is not published')
    require(not nodes['SDC3']['_CID'] and nodes['SDC3']['XCID']=='0x400dd041' and
            fw['separate_desktop_firmware_reference']['SDC3_CID']==['PNP0D40'], 'XCID is not a compatible ID')
    stores = {}
    for image, v in s['images'].items():
        rows, offered = v['exact_DriverDatabase_DeviceIds'], v['firmware_ID_comparison']
        models = {}
        for id_,cfg in [('PNP0D40','SDHost'),('NVDA0112','SDHostNVidia'),('NVDA0212','SDHostNVidiaT40')]:
            hit, = rows[ACPI+id_]
            require((hit['inf'].lower(),hit['configuration'],hit['service'])==('sdbus.inf',cfg,'sdbus'), 'SD host service is not CAR')
            models[id_] = cfg
        require(all(not offered[n]['staged'] and all(not rows[q] for q in node['exact_query_forms'])
                    for n,node in nodes.items()), 'no staged board model')
        loose = {n:m['separately_packaged'] for n,m in offered.items() if m['separately_packaged']}
        require(loose == ({} if image=='desktop' else {'AUD0':[ACPI+'MOCH0002'],'MTCH':[ACPI+'MCHA0001']}), 'loose versus staged')
        refs = v['reference_provider_checks']; outside = v['standalone_development_candidate_checks']
        require(set(refs)=={ACPI+'NVDA0120',ACPI+'NVDAF241'} and all(
            not r['WIM_filename_matches'] and r['service_record'] is None for r in refs.values()), 'known provider present')
        require(set(outside)=={'SDC3','G20A'} and all(
            r['model']==ACPI+nodes[n]['_HID'] and not r['WIM_INF_SYS_filename_matches'] and r['service_record'] is None
            for n,r in outside.items()), 'development versus WIM packages')
        stores[image] = dict(package_count=v['FileRepository_package_count'], sdbus_models=models,
                             staged_board_models=[], loose_board_models=loose, absent_named_references=sorted(refs))
    return dict(menu9_image_sha256=fw['image_sha256'],dtb_sha256=installed['control_dtb'],dsdt_sha256=hashes,
                counts={k:v['counts'] for k,v in t['trees'].items()},gpu_clock_ids=[184,267],sd3_clock_id=69,
                sd_simulated_read=hex(sd_word),parent_not_read=hex(root),gpu_out5_not_read=hex(out5),
                parent_cases=cases,sweep_cases_per_table=2048,stores=stores,
                interpretation='No Windows CAR provider identified by this search. DT references, SD reports and INF rows do not establish a resource assignment, live clock, rendering or speaker output.')


def run(work):
    data = [tree.run(),aml.run(work),store.run(work)]
    board = json.loads(aml.pinned(aml.PRIOR,aml.PINS[aml.PRIOR]))['wire']
    original = (store.BOARD/'dsdt-1cpu.aml').read_bytes()
    findings = join(*data,board,original)
    wrong = [
        ((2,'menu9_firmware','linked_sha256','control_dtb'),'0'*64,'wrong control DTB'),
        ((1,'tables','original','dsdt_sha256'),findings['dsdt_sha256']['split'],'wrong board-table provenance'),
        ((0,'trees','ram_control','consumers','gpu',0,'clocks',1,'car_id'),69,'different clock consumers'),
        ((1,'gpu_pwr_address'),findings['sd_simulated_read'],'wrong clock word'),
        ((1,'parent_comparisons','override_204','frequency_measured'),True,'SD model is not a measurement'),
        ((2,'menu9_firmware','nodes','PWR5','published_in_menu9'),True,'test device is not published'),
        ((2,'menu9_firmware','nodes','SDC3','_CID'),['PNP0D40'],'XCID is not a compatible ID'),
        ((2,'images','menu9','exact_DriverDatabase_DeviceIds',ACPI+'NVDA0212',0,'service'),'CAR','SD host service is not CAR'),
        ((2,'images','menu9','firmware_ID_comparison','AUD0','staged'),[ACPI+'MOCH0002'],'no staged board model'),
    ]
    rejected = []
    for path,value,expected in wrong:
        modified = deepcopy(data); item = modified
        for key in path[:-1]:
            item = item[key]
        item[path[-1]] = value
        try:
            join(*modified,board,original)
        except ValueError as e:
            if str(e)!=expected:
                raise
            rejected.append(expected)
        else:
            raise AssertionError('accepted wrong evidence: '+expected)
    require(not list(work.iterdir()), 'scratch not empty')
    return dict(schema='mocha-car-ownership/1',findings=findings,cross_source_counterexamples_rejected=rejected,
                tree_tests=tree.self_test(),report_sha256={n:sha256(encode(v)).hexdigest() for n,v in zip(('tree','aml','store'),data)},
                code_sha256={n:sha256((HERE/n).read_bytes()).hexdigest() for n in ('tree.py','aml.py','store.py','check.py')})


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--verify',action='store_true')
    group.add_argument('--record',action='store_true',help='create the compact receipt without overwriting')
    args = parser.parse_args()
    with TemporaryDirectory(prefix='mocha-car-') as scratch:
        result = encode(run(Path(scratch)))
    if args.record:
        with RECEIPT.open('xb') as output:
            output.write(result)
        print('recorded',sha256(result).hexdigest())
    elif args.verify:
        require(result==RECEIPT.read_bytes(), 'receipt differs')
        print('verified',sha256(result).hexdigest())
    else:
        sys.stdout.buffer.write(result)
