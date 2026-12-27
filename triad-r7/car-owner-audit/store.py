#!/usr/bin/python3
"""Read frozen ARM 15035 model indexes, INF associations and menu 9 firmware IDs."""
import argparse
from functools import cache
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import runpy
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
TRI = ROOT / 'triad-r7'
BOARD = ROOT / 'build/windows-triad-r7/passive-board'
DESKTOP_TABLE = ROOT / 'build/windows-touch-15035-0.2.1.0-r6/desktop/dsdt-no-wifi.aml'
MEDIA = ROOT / 'windows-desktop/touch-pe/media.py'
INDEX = TRI / 'gpu-target-providers/check.py'
INF = TRI / 'gpu-i2c5-handoff/binding.py'
DECODER = TRI / 'gpu-acpi-providers/check.py'
BINDINGS = TRI / 'gpu-board-bindings/receipt.json'
DONOR = TRI / 'gpu-surface-providers/result.json'
FIXTURE = TRI / 'gpu-pwr-resource/receipt.json'
ASL = TRI / 'gpu-pwr-resource/wire.asl'
SD_DEV = ROOT / 'build/mocha15035-storage/wp-native-candidate/cmd-policy-v2/driver/mochasd3.inf'
GPU_DEV = ROOT / 'gpu-r6/miniport-stage1/candidate/MochaGpuGate.inf'
PINS = {
    MEDIA: 'ef30b9c824208b41121a5360088d66218ca0ba5e6d9bcc28bd3f612769f4d187',
    INDEX: '310b690efced4c2b439dc532db16271d8ea150879394a76b95199abc5ddb990d',
    INF: '31fdfa8ee8b2f03583da97a7b13037782d28e16d81d5a4e41f7d28f99d546e5b',
    DECODER: 'ce6a5484685edaf1f36688f96fd11c4298de6b5f16962f1b1900e1c250541469',
    ROOT / '.deps/acpica/usr/bin/iasl': '07f0c8166ff1a65f3d11484fc7597dd6f24a22befe77f1bde81d871367a08327',
    BINDINGS: '142429ae26a6e80c05aa92baf4ad1c8efe159cdef9193b1693b092b3ee9d7dd3',
    DONOR: '1693a3dc7e44b459572e29189973de2ff79a3894a482e13a39525332a15667f9',
    FIXTURE: 'a89640a294a97d19285a5ecf34898118a40761ab8a0520735a96c2ae4a2dbed8',
    ASL: 'f8664b88e31facbb1ac51fd4468bccd7d058cb24f57302fae12aca98a133c30d',
    SD_DEV: '4a551070b619d19b06cd444947c2929a31eee198f91b926c1c51ec8e71b4f869',
    SD_DEV.with_suffix('.sys'): 'b4c8918ad08acd1f3d0cc09a0b761007dce4ac3f44851d9703c0d0edbe2fb730',
    SD_DEV.with_suffix('.cat'): '56ff5ad4417360394adedddaa5185dfcbb89ac83f5d023b357d9588899bf7657',
    GPU_DEV: '488f498c8afd9937cd8171b0236e433cdb051c7298bc022b0f69dbd52adab24b',
    GPU_DEV.with_suffix('.sys'): '3ea40b13b72eb8a596c8cf0999458454b89b9b133b33384a8c68d43631145224',
    BOARD / 'dsdt-1cpu.aml': 'ed1aa7b1f329c4bd16636b6cd4df8bb22220eb79ea17274b38e4237945e11aa5',
    DESKTOP_TABLE: '1b46b15b22976faec878dc1e363ac159f10befc387f52024ec853663486ecca2',
}
ACPI = 'ACPI\\'
DB = 'DriverDatabase\\'
COMMON = {
    ACPI+'PNP0D40': ('sdbus.inf', 'SDHost', 'sdbus'),
    ACPI+'NVDA0112': ('sdbus.inf', 'SDHostNVidia', 'sdbus'),
    ACPI+'NVDA0212': ('sdbus.inf', 'SDHostNVidiaT40', 'sdbus'),
    ACPI+'NVD_USBEHCI': ('usbport.inf', 'EHCI_SOC.Dev.NT', 'usbehci'),
    ACPI+'PNP0C50': ('hidi2c.inf', 'hidi2c_Device.NT', 'hidi2c'),
    ACPI+'CLS_0004&SUBCLS_0003': ('hdaudbus.inf', 'HDAudio_Device.NT', 'HDAudBus'),
    r'MMDEVAPI\AudioEndpoints': ('audioendpoint.inf', 'NO_DRV', ''),
    r'ROOT\BASICDISPLAY': ('basicdisplay.inf', 'MSBDD_Fallback', 'BasicDisplay'),
    r'ROOT\BASICRENDER': ('basicrender.inf', 'BasicRender', 'BasicRender'),
    '*PNP0C02': ('machine.inf', 'NO_DRV_MBRES', ''),
    'TEGRA2_SOC': ('hal.inf', 'ACPI_ARM_HAL', None),
}
DESKTOP_ONLY = {
    ACPI+'ACPI000D': ('acpipmi.inf', 'AcpiPmi_Inst.NT', 'AcpiPmi'),
    ACPI+'CLS_0003&SUBCLS_0000': ('display.inf', 'MSBDA', None),
}
SCREEN = re.compile(r'nvidia|nvda|nvd_|tegra|nvpep|power|clock|pmu', re.I)
PLATFORM_NAME = re.compile(r'nvidia|tegra|nvda|nvpep|nvpmu|nv(?:clk|clock|power|pwr|car)', re.I)


def need(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pin(path, expected):
    need(path.is_file() and not path.is_symlink(), 'Expected regular input: '+str(path))
    with path.open('rb') as f:
        need(hashlib.file_digest(f, 'sha256').hexdigest() == expected, 'SHA-256 mismatch: '+str(path))


def spellings(hid):
    # Include the legacy bare/star forms and the expanded ACPI bus form as distinct exact queries.
    return [ACPI+hid, ACPI+'VEN_'+hid[:-4]+'&DEV_'+hid[-4:], '*'+hid, hid]


def firmware(image, work):
    board = json.loads(BINDINGS.read_bytes())
    packed = board['images']['menu_9']
    need(ROOT/packed['path'] == image, 'Different menu 9 board')
    dsdt = (BOARD/'dsdt-1cpu.aml').read_bytes()
    sizes = {'dsdt_template_body':len(dsdt)-36, 'gpu_ssdt':133, 'control_dtb':28861}
    pieces = {}
    with image.open('rb') as f:
        for name, size in sizes.items():
            f.seek(packed['offsets'][name]); pieces[name] = f.read(size)
            need(digest(pieces[name]) == packed['extracted_sha256'][name], 'Wrong linked '+name)
    need(dsdt[36:] == pieces['dsdt_template_body'], 'Menu 9 DSDT body')
    decode = runpy.run_path(str(DECODER))['decode']
    devices = {**decode('DSDT', dsdt, work), **decode('SSDT', pieces['gpu_ssdt'], work)}
    need(set(devices) == {'CPU0','SDC3','AUD0','MTCH','G20A'}, 'Menu 9 namespace')
    nodes = {}
    for name in ('SDC3','AUD0','MTCH','G20A'):
        d = devices[name]
        need('_CID' not in d['names'] and '_CLS' not in d['names'] and d['sta'] == 15, name+' identity')
        nodes[name] = {'path':d['path'], 'table':d['table'], '_HID':d['hid'], '_CID':[], '_CLS':None,
                       '_UID':d['uid'], '_STA':d['sta'], 'exact_query_forms':spellings(d['hid'])}
    sd = devices['SDC3']
    need(sd['XCID_not_CID'] == '0x400dd041', 'SDC3 XCID')
    nodes['SDC3'].update(XCID=sd['XCID_not_CID'], _DSD_compatible=sd['dsd_compatible'])
    # EISA compressed PNP0D40 is 41 d0 0d 40 in AML. The archived desktop firmware table
    # differs here by the name of the term. A desktop OS install.wim contains no such handoff.
    term = b'\x08XCID\x0c\x41\xd0\x0d\x40'
    desktop = DESKTOP_TABLE.read_bytes()
    need(dsdt.count(term) == 1 and desktop[36:] == dsdt[36:].replace(term, term.replace(b'XCID',b'_CID')),
         'SDC3 desktop reference compatible ID')
    fixture = json.loads(FIXTURE.read_bytes())['wire']; p = fixture['fixture']
    need(p['asl_sha256'] == PINS[ASL] and p['names'] == ['_HID','_CRS'] and p['hid'] == 'MKPW0001'
         and p['path'] == r'\_SB.PWR5' and not fixture['os_delivery'], 'Standalone test node')
    clocks = board['ram_control_dtb']['clocks']
    need(all(c['path'] == '/clock@60006000' and c['compatible'] == ['nvidia,tegra124-car'] for c in clocks)
         and [c['argument'] for c in clocks] == [184,267], 'Control DT clock provider')
    nodes['PWR5'] = {'path':p['path'], 'table':'standalone test SSDT', '_HID':p['hid'], '_CID':[], '_CLS':None,
                     'published_in_menu9':False, 'exact_query_forms':spellings(p['hid']),
                     'fixture_aml_sha256':p['aml_sha256'], 'resource':[p['access'],hex(p['base']),p['length']]}
    return {'image':packed['path'], 'image_sha256':packed['sha256'], 'linked_offsets':packed['offsets'],
            'linked_sha256':packed['extracted_sha256'], 'nodes':nodes, 'control_DTB_clock_specifiers':clocks,
            'separate_desktop_firmware_reference':{'path':str(DESKTOP_TABLE.relative_to(ROOT)), 'SDC3_HID':sd['hid'],
                'SDC3_CID':['PNP0D40'], 'scope':'Archived firmware table, independent of the enterprise install WIM.'}}


def pe_info(raw, pefile):
    with pefile.PE(data=raw, fast_load=True) as pe:
        need((pe.FILE_HEADER.Machine, pe.OPTIONAL_HEADER.Magic) == (0x1c4,0x10b), 'Expected ARMNT PE32')
        cert = pe.OPTIONAL_HEADER.DATA_DIRECTORY[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_SECURITY']]
        need(not cert.Size or 0 < cert.VirtualAddress <= len(raw)-cert.Size, 'PE certificate table bounds')
        return {'machine':'0x01c4', 'optional_header_magic':'0x010b', 'bytes':len(raw), 'sha256':digest(raw),
                'certificate_table_bytes':cert.Size}


def development_candidates(nodes, inf_lib):
    """Two positive board-ID controls from retained standalone development directories."""
    out = {}
    for name, path, config in [('SDC3',SD_DEV,'MochaSD3.NT'), ('G20A',GPU_DEV,'Gate.NT')]:
        model = ACPI+nodes[name]['_HID']
        inf = inf_lib['Inf'](path.read_bytes())
        chain = inf.chain(model, config, path.stem)
        sysfile = path.with_suffix('.sys')
        need(chain['binary'].lower() == '%12%\\'+sysfile.name.lower(), 'Standalone service binary')
        record = {'model':model, 'class':inf.item('Version','Class')[1], 'inf_path':str(path.relative_to(ROOT)),
                  'inf_sha256':PINS[path], 'DriverVer':inf.item('Version','DriverVer')[1], 'inf_evidence':chain,
                  'binary':{'path':str(sysfile.relative_to(ROOT)), **pe_info(sysfile.read_bytes(),inf_lib['pefile'])}}
        if name == 'SDC3':
            cat = path.with_name(inf.item('Version','CatalogFile')[1])
            record.update(catalog=str(cat.relative_to(ROOT)), catalog_sha256=PINS[cat])
        out[name] = record
    return out


def model_without_service(inf, model, config):
    """The ARM HAL has no Services section. The display class INF includes the fallback service."""
    section = 'GENDEV_SYS.NTarm' if model == 'TEGRA2_SOC' else 'Std.Mfg.NTarm'
    rows = []
    for n, key, value in inf.sections[section.lower()]:
        install, *ids = inf.parts(inf.expand(value))
        if install.lower() == config.lower() and model.upper() in [s.upper() for s in ids]:
            rows.append((n, inf.expand(key)))
    (line, description), = rows
    need(config.lower() in inf.sections, 'Missing install section '+config)
    chain = {'model_section':section, 'model_line':line, 'description':description, 'install':config}
    if model == 'TEGRA2_SOC':
        need(config.lower()+'.services' not in inf.sections, 'Unexpected HAL service')
    else:
        services = config+'.Services'
        include = inf.item(services,'Include')
        needs = inf.item(services,'Needs')
        need((include[1].lower(),needs[1]) == ('basicdisplay.inf','MSBDD_Fallback.Services'), 'Display fallback inheritance')
        chain.update(service_section=services, Include=list(include), Needs=list(needs), inherited_service='BasicDisplay')
    return chain


def reference_models():
    source = json.loads(DONOR.read_bytes())
    out = {}
    for key in ('nvpep','pmu'):
        p = source['packages'][key]
        model, = p['models']
        svc, = p['add_service']
        need(svc['associated_flag'] and source['build'] == 9200, 'NVIDIA reference model')
        out[model['hardware_id']] = {'description':model['description'], 'inf':PurePosixPath(p['inf']).name, 'inf_sha256':p['sha256'],
                                     'model_section':model['section'], 'model_line':model['line'], 'install':p['ddinstall'],
                                     'service':svc['name'], 'binary':svc['binary'].split('\\')[-1]}
    return out


def audit(label, wim, expected, work, nodes, references, candidates, media, reg, inf_lib):
    pin(wim, expected)
    run, get_node, val, parse = media['run'], reg['hive_node'], reg['val'], inf_lib['Inf']
    xml = ElementTree.fromstring(run('wimlib-imagex','info',wim,'--xml').stdout)
    image, = xml.findall('IMAGE')
    need((image.get('INDEX'),image.findtext('WINDOWS/ARCH'),image.findtext('WINDOWS/VERSION/BUILD')) == ('1','5','15035'), 'Image identity')
    paths = {p.lower():p for p in run('wimlib-imagex','dir',wim,1).stdout.decode().splitlines() if p.startswith('/')}
    store = {p.rsplit('/',2)[-2]:p for p in paths if p.startswith(reg['REPO']) and p.count('/') == 6 and p.endswith('.inf')}
    loose = sorted(p for p in paths if not p.startswith('/windows/') and p.endswith('.inf'))
    @cache
    def read(p):
        return media['wim_file'](wim, paths[p])

    hives, packages, evidence, named = {}, {}, {}, {}
    known = COMMON | DESKTOP_ONLY if label == 'desktop' else COMMON
    queries = set(COMMON) | set(DESKTOP_ONLY) | {r'ROOT\MCHA0001'}
    for hid in [n['_HID'] for n in nodes.values()] + ['PNP0D40','PNP0C50','PNP0C02','PRP0001','ACPI000D','NVDA0112','NVDA0212']:
        queries.update(spellings(hid))
    for model in references:
        queries.update(spellings(model.split('\\')[-1]))
    rows = {s:[] for s in sorted(queries)}
    for n in ('SYSTEM','DRIVERS'):
        member = '/windows/system32/config/'+n.lower()
        f = work/(label+'-'+n)
        f.write_bytes(read(member))
        h = hives[n] = reg['hivex_module']().Hivex(str(f))
        pk = packages[n] = reg['packages'](h)
        for model in rows:
            rows[model].extend(dict(hive=n, **v) for v in reg['resolve'](h,pk,model))
        leaves = h.node_children(get_node(h, DB+'DeviceIds\\ACPI'))
        for leaf in leaves:
            need(not h.node_children(leaf), 'Unexpected nested ACPI model')
            model = ACPI+h.node_name(leaf).upper()
            items = reg['resolve'](h,pk,model)
            need(items, 'Empty ACPI index: '+model)
            for v in items:
                if SCREEN.search(' '.join([model]+[x for x in v.values() if isinstance(x,str)])):
                    named.setdefault(model,[]).append(dict(hive=n, **v))
        evidence[n] = {'path':paths[member], 'sha256':digest(read(member)), 'packages':len(pk), 'direct_ACPI_leaves':len(leaves)}
    directories = [p.lower() for pk in packages.values() for p in pk]
    need(set(directories) == set(store) and len(directories) == len(store) == (324 if label == 'desktop' else 179), 'Both package indexes vs FileRepository')
    need({s for s,r in rows.items() if r} == set(known), 'Positive exact model set: '+label)
    need(set(named) == {ACPI+'NVDA0112',ACPI+'NVDA0212',ACPI+'NVD_USBEHCI'} | ({ACPI+'ACPI000D'} if label=='desktop' else set()), 'Unexpected named platform match')
    sy = hives['SYSTEM']
    selected = {k:val(sy,'Select',k) for k in ('Current','Default')}
    need(selected == {'Current':1,'Default':1}, 'Selected control set')
    service_root = 'ControlSet%03d\\Services\\'%selected['Current']
    @cache
    def service(s):
        key = service_root+s
        if get_node(sy,key):
            return {k:val(sy,key,k) for k in ('Type','Start','ImagePath','DependOnService','DisplayName')}

    services, infs = {}, {}
    for model in sorted(known):
        row, = rows[model]
        cfg, svc, package = row['configuration'], row['service'], row['package']
        need((row['inf'].lower(),cfg,svc) == known[model], 'Index configuration: '+model)
        h = hives[row['hive']]
        base = DB+'DriverPackages\\'+package
        p = store[package.lower()]
        inf = parse(read(p))
        if package not in infs:
            active = val(h, DB+'DriverInfFiles\\'+row['inf'],'Active')
            need(active.lower() == package.lower(), 'DriverInfFiles registration: '+package)
            infs[package] = {'inf_path':paths[p], 'inf_sha256':digest(read(p)), 'class':inf.item('version','Class')[1],
                             'DriverVer':inf.item('version','DriverVer')[1], 'DriverInfFiles_Active':active,
                             'registration':{k:val(h,base,k) for k in ('Provider','SignerScore','StatusFlags')}}
        if svc is None:
            chain = model_without_service(inf,model,cfg)
        else:
            chain = inf.chain(model,cfg,svc)
            if svc:
                entry = service(svc)
                need(entry is not None, 'Missing SYSTEM service '+svc)
                syspath = entry['ImagePath'].replace('\\','/').lower().lstrip('/').removeprefix('systemroot/')
                need(syspath.startswith('system32/drivers/') and chain['binary'].lower() == '%12%\\'+syspath.split('/')[-1], 'INF/service binary disagreement: '+svc)
                syspath = '/windows/'+syspath
                if svc not in services:
                    services[svc] = {'key':service_root+svc, **entry, 'path':paths[syspath], **pe_info(read(syspath),inf_lib['pefile'])}
        row['inf_evidence'] = chain
    loose_models, separate = {}, {}
    for p in loose:
        inf = parse(read(p))
        (_,_,mfg), = inf.sections['manufacturer']
        base,dec = inf.parts(mfg)
        need(dec == 'NTarm.10.0...15035', 'Separate package architecture/build')
        pkg, binaries = {}, set()
        for _,_,v in inf.sections[(base+'.'+dec).lower()]:
            install,model = inf.parts(inf.expand(v))
            cfg = install+'.NT'
            _,s = inf.item(cfg+'.Services','AddService')
            svc = inf.parts(s)[0]
            chain = pkg[model] = inf.chain(model,cfg,svc)
            need(chain['binary'].lower().startswith('%12%\\') and service(svc) is None, 'Separate service registration: '+svc)
            binaries.add(str(PurePosixPath(p).with_name(chain['binary'][5:].lower())))
            loose_models[model] = svc
        binary, = binaries
        cat = str(PurePosixPath(p).with_name(inf.item('Version','CatalogFile')[1].lower()))
        separate[paths[p]] = {'inf_sha256':digest(read(p)), 'DriverVer':inf.item('Version','DriverVer')[1], 'models':pkg,
                              'catalog':paths[cat], 'catalog_sha256':digest(read(cat)), 'catalog_bytes':len(read(cat)),
                              'service_key_in_selected_SYSTEM':False, 'binary':{'path':paths[binary], **pe_info(read(binary),inf_lib['pefile'])}}
    want_loose = {} if label=='desktop' else {ACPI+'MOCH0002':'MochaAud',ACPI+'MCHA0001':'MochaTouchVhf',r'ROOT\MCHA0001':'MochaTouchVhf'}
    need(loose_models == want_loose and len(loose) == (0 if label=='desktop' else 2), 'Separate package model set')
    # Screen all service and package KEY NAMES too. A non-ACPI service can lack a DeviceIds entry.
    service_names = [sy.node_name(n) for n in sy.node_children(get_node(sy,service_root))]
    name_screen = {'regex':PLATFORM_NAME.pattern, 'service_names_checked':len(service_names),
                   'service_key_matches':sorted(s for s in service_names if PLATFORM_NAME.search(s)),
                   'DriverPackages_name_matches':sorted(p for p in directories if PLATFORM_NAME.search(p))}
    need(not name_screen['service_key_matches'] and not name_screen['DriverPackages_name_matches'], 'New platform name')
    probe = {}
    for model, ref in references.items():
        filenames = {ref['inf'].lower(),ref['binary'].lower()}
        svc = ref['service']
        probe[model] = {'service_key':service_root+svc, 'service_record':service(svc),
                        'WIM_filename_matches':sorted(v for p,v in paths.items() if p.rsplit('/',1)[-1] in filenames)}
        need(service(svc) is None and not probe[model]['WIM_filename_matches'], 'Unexpected NVIDIA reference package')
    candidate_checks = {}
    for name, candidate in candidates.items():
        svc = candidate['inf_evidence']['associated_service']
        leaves = {PurePosixPath(candidate['inf_path']).name.lower(), PurePosixPath(candidate['binary']['path']).name.lower()}
        matches = sorted(v for p,v in paths.items() if p.rsplit('/',1)[-1] in leaves)
        need(service(svc) is None and not matches, 'Standalone candidate found in WIM: '+name)
        candidate_checks[name] = {'model':candidate['model'], 'service_key':service_root+svc,
                                  'service_record':service(svc), 'WIM_INF_SYS_filename_matches':matches}
    comparison = {name:{'staged':[s for s in dev['exact_query_forms'] if rows[s]],
                        'separately_packaged':[s for s in dev['exact_query_forms'] if s in loose_models]}
                  for name,dev in nodes.items()}
    return {'name':image.findtext('NAME'), 'index':1, 'architecture_code':5, 'build':15035, 'wim_sha256':expected,
            'hives':evidence, 'FileRepository_package_count':len(store), 'package_directory_sets_equal':True,
            'selected_control_set':selected, 'firmware_ID_comparison':comparison, 'exact_DriverDatabase_DeviceIds':rows,
            'registered_packages':infs, 'SYSTEM_services':services, 'separate_non_Windows_INFs':separate,
            'direct_ACPI_name_screen':{'regex':SCREEN.pattern,'fields':['model','inf','package','configuration','service','description'],
                                       'matches':named}, 'platform_registration_name_screen':name_screen, 'reference_provider_checks':probe,
            'standalone_development_candidate_checks':candidate_checks}


def run(work: Path) -> dict:
    """Return deterministic evidence. All extracted members are private to this call's scratch directory."""
    for path, expected in PINS.items():
        pin(path,expected)
    reg = runpy.run_path(str(INDEX))
    media = runpy.run_path(str(MEDIA))
    inf_lib = runpy.run_path(str(INF))
    image, desktop, pins = reg['IMAGE'], reg['DESKTOP'], reg['PINS']
    pin(image,pins['image'])
    references = reference_models()
    with TemporaryDirectory(prefix='car-store-', dir=work) as directory:
        scratch = Path(directory)
        fw = firmware(image,scratch)
        candidates = development_candidates(fw['nodes'],inf_lib)
        ram = scratch/'boot.wim'
        volume = media['fat_volume'](image,968704)
        media['copy_wim'](volume,ram)
        images = {name:audit(name,wim,pins[name],scratch,fw['nodes'],references,candidates,media,reg,inf_lib)
                  for name,wim in [('desktop',desktop),('menu9',ram)]}
        bcd = scratch/'menu9.bcd'
        bcd.write_bytes(media['fat_read'](volume,'efi/microsoft/boot/bcd'))
        pin(bcd,media['BCD_SHA'])
        h = reg['hivex_module']().Hivex(str(bcd))
        value = media['value']
        loader = value(h,media['BOOTMGR'],'23000003')
        flag = value(h,loader,'16000049')
        need(flag == b'\x01', 'Menu 9 loader BCD element 16000049')
        bcd_info = {'member':'/efi/microsoft/boot/bcd', 'sha256':media['BCD_SHA'], 'default_loader':loader,
                    'loader_path':value(h,loader,'12000002'), 'testsigning_element_16000049_hex':flag.hex()}
    return {'schema':'mocha-car-owner-store/1', 'inputs':{str(p.relative_to(ROOT)):v for p,v in PINS.items()},
            'desktop_wim_path':str(desktop.relative_to(ROOT)), 'menu9_wim_member':'/sources/boot.wim', 'menu9_gpt_offset':968704,
            'menu9_firmware':fw, 'menu9_BCD':bcd_info, 'images':images, 'reference_9200_models_from_frozen_receipt':references,
            'standalone_development_candidates_outside_both_WIMs':candidates,
            'comparison_controls':{'SDC3':[ACPI+'PNP0D40',ACPI+'NVDA0112',ACPI+'NVDA0212'],
                'AUD0':[ACPI+'CLS_0004&SUBCLS_0003',r'MMDEVAPI\AudioEndpoints'], 'MTCH':[ACPI+'PNP0C50',r'ROOT\MCHA0001'],
                'G20A':[ACPI+'CLS_0003&SUBCLS_0000',r'ROOT\BASICDISPLAY',r'ROOT\BASICRENDER'],
                'PWR5':['*PNP0C02',ACPI+'ACPI000D',ACPI+'PRP0001',*references]},
            'conclusion':'The NVIDIA SD model rows associate sdbus with SD hosts. The other NVIDIA-named direct ACPI row associates usbehci with EHCI. This search identified no named NVIDIA Tegra124 CAR provider in the two targets.',
            'scope':'Static package registration, INF associations and file identity. Alternatives are exact comparison queries. The clock compatible belongs to the control device tree. PnP selection, resource arbitration, catalog or policy acceptance, live binding and hardware ownership were not measured.'}


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--work', type=Path, help='existing scratch parent (default: system temporary directory)')
    args = ap.parse_args()
    if args.work is None:
        with TemporaryDirectory() as tmp:
            result = run(Path(tmp))
    else:
        result = run(args.work)
    print(json.dumps(result, indent=2, sort_keys=True))
