#!/usr/bin/python3
"""Read-only speaker model inventory of the desktop and both photographed RAM releases."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import runpy
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRI = HERE.parent
ROOT = TRI.parent
BUILD = ROOT / 'build/windows-triad-r7'
STORE = runpy.run_path(str(TRI / 'gpu-target-providers/check.py'))
sys.path.insert(0, str(TRI / 'audio-release-intake'))
import intake
from models import inspect_models, raw_hits

BOARD = r'ACPI\MOCH0002'
IDS = (BOARD, r'ACPI\VEN_MOCH&DEV_0002', '*MOCH0002', 'MOCH0002')
EP, HD, USB, HID = r'MMDEVAPI\AUDIOENDPOINTS', r'HDAUDIO\FUNC_01', r'USB\CLASS_01', r'ACPI\PNP0C50'
QUERIES = (*IDS, EP, HD, USB, HID)
AUDIO = '/mochatriad/drivers/audio/'
SPLIT = 'a535dab962800d20f8a8ccfc8ae037b64fa00c831134f7f92adccb89fbc68c05'
DSDT = 'ed1aa7b1f329c4bd16636b6cd4df8bb22220eb79ea17274b38e4237945e11aa5'
RAM = {
    'dec04': ('ram-passive-audio-host-path-2', intake.IMAGE_SHA, intake.WIM_SHA, 968704),
    'dec05': ('ram-passive-cpu-mp-channel-1', '07d8a7bbfd6de3d1ec0172dac561866150d31f88289d7c2ffa73091859238f5b',
              '7b0ca63fdc05a3a7f91bb403c755189a7085f9fd543aa84a05da69e5010241a9', 972800),
}


def need(ok, why):
    if not ok:
        raise ValueError(why)


def digest(data):
    return sha256(data).hexdigest()


def pinned(path, expected):
    data = path.read_bytes()
    need(digest(data) == expected, 'Unexpected bytes: ' + str(path))
    return data


def scope(path):
    for prefix, label in [(STORE['REPO'], 'repository'), ('/windows/inf/', 'windows_inf'),
                          ('/windows/winsxs/', 'component_store'), ('/windows/', 'other_windows')]:
        if path.startswith(prefix):
            return label
    return 'loose'


def identity(work):
    one = json.loads(pinned(TRI/'2026-12-04-passive-audio-host-path.json',
                            '2d90cc10f1faad6beaa8045fb919480d0e1a68ab882df0167a5d024c627bd8b5'))
    two = json.loads(pinned(TRI/'2026-12-05-passive-cpu-mp-channel-history.json',
                            '2f42a3b46052c879bb339924cc7be00bedc551ba0c1be95588e9c117ecf73706'))
    instance = BOARD + r'\0'
    need(one['target_before']['instance'] == one['render_endpoint']['topology_verified_media'] ==
         two['observed']['board_instance'] == instance, 'Field audio device instance')
    need(one['image']['host_sha256'] == RAM['dec04'][1] and two['same_session']['host_image_sha256'] == RAM['dec05'][1],
         'Photographs refer to different archived releases')
    dsdt = pinned(BUILD/'passive-board/dsdt-1cpu.aml', DSDT)
    tool = TRI/'gpu-acpi-providers/check.py'
    pinned(tool, 'ce6a5484685edaf1f36688f96fd11c4298de6b5f16962f1b1900e1c250541469')
    api = runpy.run_path(str(tool))
    pinned(api['IASL'], '07f0c8166ff1a65f3d11484fc7597dd6f24a22befe77f1bde81d871367a08327')
    aud = api['decode']('DSDT', dsdt, work)['AUD0']
    need((aud['hid'], aud['uid'], aud['names'], aud['methods']) ==
         ('MOCH0002', 0, ['_HID','_UID','_STA','_CCA','_CRS'], []), 'Unexpected AUD0 identity')
    return dsdt[36:], dict(instance=instance, hid=aud['hid'], uid=aud['uid'], path=aud['path'], names=aud['names'],
                            dsdt_sha256=DSDT, observed_version=two['observed']['driver_version'],
                            observed_state=two['observed']['public_GetState'], search_terms=IDS, runtime_id_lists=None)


def verify_loose(get):
    files = {n:get(AUDIO+n.lower()).read_bytes() for n in intake.NAMES}
    hashes = {n:digest(v) for n,v in files.items()}
    der = get('/mochatriad/trust/audio.cer').read_bytes()
    need(hashes == intake.PINS and digest(der) == intake.LEAF, 'Unknown field audio package')
    sig = intake.verify_catalog_signature(files[intake.CAT])
    need(sig['status'] == 'verified' and [r['certificate_sha256'] for r in sig['verified_signers']] == [intake.LEAF],
         'Field catalog primary signature')
    members = intake.field.ctl.catalog_members(files[intake.CAT], {n:files[n] for n in (intake.INF,intake.SYS)},
                                               local_names=True)['members']
    named = intake.field.named_audio_members(files[intake.CAT])
    need(set(named) == {intake.INF,intake.SYS} and named == {n:r['digest'] for n,r in members.items()}, 'Named members')
    anchor = intake.anchor_verify(files, der)
    need(set(anchor) == {'catalog','embedded_sys','catalog_for_sys'} and all(anchor.values()), 'Field certificate check')
    plain = pinned(BUILD/'audio-field-proposal-1/control'/intake.SYS, intake.field.LINKED)
    split = pinned(BUILD/'audio-car-split-1/unsigned'/intake.SYS, SPLIT)
    need(intake.same_link(files[intake.SYS], plain) and not intake.same_link(files[intake.SYS], split), 'Signed program identity')
    return dict(files=hashes, named_catalog_members=named, signer_sha256=intake.LEAF, anchor_checks=anchor,
                field_program=True, split_program=False)


def registry(get, dirs):
    hives, names, hits = {}, [], {q:[] for q in QUERIES}
    for name in ('SYSTEM', 'DRIVERS'):
        path = get('/windows/system32/config/' + name.lower())
        hive = STORE['hivex_module']().Hivex(str(path))
        packages = STORE['packages'](hive)
        hives[name] = dict(sha256=STORE['sha'](path), packages=len(packages))
        names.extend(k.casefold() for k in packages)
        for q in QUERIES:
            hits[q].extend(dict(hive=name, **r) for r in STORE['resolve'](hive, packages, q))
    need(len(names) == len(set(names)) and set(names) == dirs, 'DriverDatabase vs actual package directories')
    return hives, hits


def audit(label, wim, expected, work):
    need(STORE['sha'](wim) == expected, 'WIM digest: ' + label)
    run = STORE['run']
    image, = ElementTree.fromstring(run('wimlib-imagex', 'info', wim, '--xml').stdout).findall('IMAGE')
    need((image.get('INDEX'), image.findtext('WINDOWS/ARCH'), image.findtext('WINDOWS/VERSION/BUILD')) ==
         ('1','5','15035'), 'Unexpected index or OS build')
    listing = run('wimlib-imagex', 'dir', wim, 1).stdout.decode().splitlines()
    endings = ('.inf', '/mochaaud.sys', '/mochaaud.cat', '/trust/audio.cer', '/system32/config/system', '/system32/config/drivers')
    selected = [p for p in listing if p.startswith('/') and p.casefold().endswith(endings)]
    paths = {p.casefold():p for p in selected}
    need(len(paths) == len(selected), 'Ambiguous case-insensitive path')
    manifest = work/'members.txt'
    manifest.write_text('\n'.join(sorted(selected))+'\n', encoding='utf-8')
    run('wimlib-imagex','extract',wim,1,'@'+str(manifest),'--dest-dir='+str(work),'--no-acls','--preserve-dir-structure')
    def get(p): return work/paths[p].lstrip('/')
    coverage, cache, literals, issues, statuses = {}, {}, {}, {}, Counter()
    matches = {q:[] for q in QUERIES}
    infs = sorted(p for p in paths if p.endswith('.inf'))
    for p in infs:
        data = get(p).read_bytes(); h = digest(data); coverage[paths[p]] = h
        if h not in cache:
            try: cache[h] = inspect_models(data), raw_hits(data, ('MOCH0002','VEN_MOCH'))
            except (ValueError, UnicodeError) as exc: raise ValueError('Cannot read INF: '+paths[p]) from exc
        info, markers = cache[h]
        statuses[info['status']] += 1
        if info['issues']: issues[paths[p]] = info['issues']
        if markers: literals[paths[p]] = markers
        for row in info['rows']:
            for q in set(row['ids']).intersection(QUERIES):
                matches[q].append(dict(path=paths[p], scope=scope(p), **row))
    store_infs = [p for p in infs if scope(p)=='repository']
    dirs = {PurePosixPath(p).parent.name for p in store_infs}
    need(len(dirs)==len(store_infs) and all(p.count('/')==6 for p in store_infs), 'Unexpected repository layout')
    hives, lookup = registry(get, dirs)
    for q in QUERIES:
        declared = {PurePosixPath(r['path']).parent.name.casefold() for r in matches[q]
                    if r['scope']=='repository' and r['applicability']!='excluded'}
        registered = {r['package'].casefold() for r in lookup[q]}
        need(declared==registered, f'{label} {q} Models vs index: {declared} vs {registered}')
    need(any(r['inf'].lower()=='audioendpoint.inf' for r in lookup[EP]) and
         any(r['inf'].lower()=='hidi2c.inf' for r in lookup[HID]), 'Endpoint/HID controls')
    if label=='desktop':
        need(any(r['scope']=='repository' and HD in r['compatible_ids'] for r in matches[HD]) and
             any(r['inf'].lower()=='wdma_usb.inf' for r in lookup[USB]), 'HD compatible ID / USB controls')
    field = None
    if label!='desktop':
        need(any(r['path'].casefold()==AUDIO+intake.INF.lower() and r['install'].casefold()=='render' and
                 r['applicability']!='excluded' for r in matches[BOARD]), 'Field model missing')
        field = verify_loose(get)
    return dict(wim_sha256=expected, index=1, architecture=5, build=15035, name=image.findtext('NAME'),
                inf_paths=len(infs), scope_counts=dict(Counter(scope(p) for p in infs)), unique_inf_hashes=len(cache),
                status_paths=dict(statuses), parser_issues=issues, literal_hits=literals, paths_sha256=coverage,
                staged_hives=hives, staged_ids=lookup, model_hits=matches, loose_audio=field,
                named_sys={paths[p]:digest(get(p).read_bytes()) for p in paths if p.endswith('/mochaaud.sys')})


def measure():
    with TemporaryDirectory(prefix='mocha-speaker-models-') as temp:
        base = Path(temp); body, board = identity(base); images = {}
        for label in ('desktop', *RAM):
            with TemporaryDirectory(dir=base) as sub:
                work = Path(sub)
                if label=='desktop':
                    wim=STORE['DESKTOP']; expected=STORE['PINS']['desktop']; origin=dict(path=wim.relative_to(ROOT).as_posix())
                else:
                    name, image_sha, expected, offset = RAM[label]
                    image = BUILD/name/('mocha-triad-'+name.removeprefix('ram-')+'.img')
                    need(STORE['sha'](image)==image_sha, 'Whole RAM release digest: '+label)
                    with image.open('rb') as stream: prefix = stream.read(offset)
                    need(len(prefix)==offset and prefix.count(body)==1, 'Embedded namespace body: '+label)
                    wim=work/'boot.wim'; STORE['copy_wim'](STORE['fat_volume'](image,offset),wim)
                    origin=dict(path=image.relative_to(ROOT).as_posix(), sha256=image_sha, disk_offset=offset,
                                dsdt_body_offset=prefix.index(body), dsdt_body_sha256=digest(body))
                images[label] = dict(origin=origin, **audit(label,wim,expected,work))
    return dict(schema='mocha-speaker-store-match/1', board=board, images=images,
                scripts={p.name:digest(p.read_bytes()) for p in (Path(__file__), HERE/'models.py')},
                runtime_driver_selection=None, guest_code_integrity_evaluated=False, physical_audio_output=None)


def main():
    p=argparse.ArgumentParser(description=__doc__); action=p.add_mutually_exclusive_group(required=True)
    action.add_argument('--record',action='store_true'); action.add_argument('--verify',action='store_true'); opts=p.parse_args()
    report=measure(); data=(json.dumps(report,sort_keys=True,indent=2,ensure_ascii=False)+'\n').encode('utf-8')
    output=HERE/'receipt.json'
    if opts.record:
        with output.open('xb') as stream: stream.write(data)
    else: need(output.read_bytes()==data, 'Inventory differs from receipt')
    for label, items in report['images'].items():
        print(label, items['scope_counts'], [(q,r['path']) for q in IDS for r in items['model_hits'][q]])
    print(digest(data))


if __name__=='__main__':
    main()
