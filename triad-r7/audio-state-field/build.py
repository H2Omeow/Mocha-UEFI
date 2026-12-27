#!/usr/bin/python3 -B
"""Build or independently verify the separate, file-only audio-state RAM candidate."""
import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from types import SimpleNamespace

sys.dont_write_bytecode = True
import overlay

HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
CPU_HELPER = overlay.checked(TRIAD / 'cpu-identity-console/build.py',
    'eb3369f0a2ee12c7e2041dacd693439f64db43a35cffb0d506e9f3920147c3a9')
spec = importlib.util.spec_from_file_location('state_cpu_base', CPU_HELPER)
cpu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cpu)
v, p, r, media, image, checks = cpu.v, cpu.p, cpu.r, cpu.media, cpu.image, cpu.checks
need, sha, digest = cpu.need, cpu.sha, cpu.digest
SRC = cpu.OUT / cpu.NAME
SOURCE_SHA = '8bef76116173e3aa9d299a98ed89c033dc58455de6b1f9449a2b71264bca66df'
SOURCE_RECEIPT = 'c1474b5cf057c4c52dcc08dd0d3e7e03dff3e133f1e2e8253760c36cf9943510'
SOURCE_WIM = '232b9a306415782877a68587a90c09b11e34cdecf4aaa8256963202a7b184604'
MENU, READER = cpu.MENU, 'AUSTATE.EXE'
READER_DIR = TRIAD / 'audio-state-origin'
READER_SHA = '06ea815aa9d08ef13cc4dcfffa37b98b4e1179525a60c39114f87384e91d6f87'
READER_RECEIPT = 'c2c1598fd2a60ba312581bd0c12f0149277b83ac9a88cc903b06c4370a8b9f36'
OUT = cpu.B / 'ram-passive-audio-state-origin-1'
NAME = 'mocha-triad-passive-audio-state-origin-1.img'
ADDED = '/' + (media.NAME + '/' + READER).lower()
KEY = r.MENU_KEY


def production_inputs():
    return {n: sha(HERE / n) for n in ('build.py', 'overlay.py', 'menu.h')}


def source(work):
    v.roster(SRC.parent, SRC.name)
    proof = r.pinned_json(SRC.parent / 'verification.json', SOURCE_RECEIPT)
    older = r.pinned_json(v.OUT / 'verification.json', cpu.V2_PROOF)
    need((proof['format'], proof['image'], proof['sha256'], proof['wim_sha256']) ==
         ('mocha-passive-cpu-identity-console-v1', SRC.name, SOURCE_SHA, SOURCE_WIM) and
         proof['cpu0_firmware_unchanged'] and proof['source_build_sha256'] == sha(CPU_HELPER),
         'Wrong archived CPU-name image or source receipt')
    src = r.unpack(SRC, proof['layout'], work)
    need(src.sha256 == SOURCE_SHA and src.disk_sha256 == proof['disk_sha256'] and
         proof['bytes'] == SRC.stat().st_size == 269516800, 'Wrong full RAM container or GPT')
    src.layout, src.proof, src.older = proof['layout'], proof, older
    src.vol = media.volume(src.disk)
    src.tree, src.fat = v.fat(src.vol)
    src.gpt = media.check_disk(src.disk)
    need((src.tree, src.fat, src.gpt, media.boot_chain(src.vol)) ==
         (older['fat_tree'], older['non_wim_fat_sha256'], older['gpt'], proof['boot_chain']) and
         proof['boot_chain'] == older['boot_chain'], 'Wrong FAT, EFI, BCD or boot roster')
    src.wim = work / 'source.wim'
    image.copy_wim(src.vol, src.wim)
    need(sha(src.wim) == SOURCE_WIM and media.wim_index(src.wim) == proof['wim_index'] == p.INDEX,
         'Wrong source WIM bytes/index/architecture/build')
    media.run('wimlib-imagex', 'verify', src.wim)
    src.inventory = media.ref.names(src.wim)
    src.policy = v.policy(src.wim, src.inventory, work)
    need(src.policy == proof['policy'] == older['offline_policy'] and
         src.policy['system']['values'] == {'SanPolicy': 3, 'NoAutoMount': 1}, 'Source startup/storage policy changed')
    src.names = {n: item['group'] for n, item in proof['pin_table'].items()}
    src.pins = {n: item['sha256'] for n, item in proof['pin_table'].items()}
    need(src.names == older['runtime_groups'] and len(src.names) == 18 and 29 not in src.names.values() and
         ADDED not in src.inventory and READER not in src.names and src.pins[cpu.CPU] == cpu.NEW_CPU and
         src.pins['AUPATH.EXE'] == older['programs']['AUPATH.EXE']['sha256'], 'Wrong archived runtime roster')
    src.menu = media.ref.file_in(src.wim, src.inventory, media.NAME + '/' + MENU)
    need(digest(src.menu) == proof['programs'][MENU]['sha256'] == cpu.NEW_MENU and
         cpu.pin_table(src.menu, src.pins, src.names) == proof['pin_table'], 'Wrong base menu or compiled pins')
    return src


def programs(src, work, base_only):
    work.mkdir()
    app = work / media.NAME
    r.members(src.wim, src.inventory, src, app)
    providers = media.WinREProviders(work / 'providers', src.wim, src.inventory)
    root = work / 'menu-stage'
    compile_menu = overlay.frozen.loader(root, media)
    original = compile_menu(work, app, src.names, providers, **v.OPTIONS)
    need(original.read_bytes() == src.menu and p.audit_console(original, providers) == src.proof['programs'][MENU],
         'Rebuilt CPU-name/v2 control differs from the archived menu')
    if base_only:
        return None
    receipt = r.pinned_json(READER_DIR / 'build.json', READER_RECEIPT)
    data = r.regular(READER_DIR / READER).read_bytes()
    need(digest(data) == READER_SHA == receipt['sha256'] and
         receipt['reproducible_build_sha256'] == [READER_SHA, READER_SHA] and
         receipt['image'] == READER and receipt['machine'] == 'ARMNT' and
         len(data) == receipt['bytes'] == 15872, 'Wrong reviewed reader bytes')
    (app / READER).write_bytes(data)
    pins, groups = src.pins | {READER: READER_SHA}, src.names | {READER: 29}
    inputs = production_inputs()
    overlay.add_reader(root / 'triad-r7/media')
    exe = compile_menu(work, app, groups, providers, **v.OPTIONS)
    audits = {n: p.audit_console(app / n, providers) for n in (MENU, READER)}
    need(exe == app / MENU and audits[MENU]['sha256'] != cpu.NEW_MENU and audits[READER]['sha256'] == READER_SHA and
         all(audits[MENU][k] == src.proof['programs'][MENU][k] for k in ('imports', 'resolutions')),
         'Candidate menu acquired new imports or changed import resolutions')
    hashes = v.provider_hashes(providers)
    need(all(audits[READER][k] == receipt[k] for k in ('imports', 'resolutions', 'signed')) and
         all(hashes.get(n) == pin for n, pin in receipt['provider_sha256'].items()),
         'Reader dependencies differ from the parent build receipt')
    table = cpu.pin_table(exe.read_bytes(), pins, groups)
    need(inputs == production_inputs(), 'Package sources changed while compiling')
    return SimpleNamespace(app=app, audits=audits, pins=pins, groups=groups, table=table,
                           inputs=inputs, providers=hashes)


def delta(src, wim, work, programs):
    before, old_groups = checks.details(src.wim)
    after, new_groups = checks.details(wim)
    original = set(before)
    keep = sorted(original - {KEY})
    need(len(before) == src.proof['wim_delta']['entries'] and ADDED not in before and set(after) == original | {ADDED},
         'Unexpected WIM membership')
    need(all(before[k] == after[k] for k in keep) and before[KEY][:4] == after[KEY][:4] and
         before[KEY][4] != after[KEY][4] and after[ADDED][2:4] == after[KEY][2:4], 'Unexpected WIM metadata or streams')
    links = checks.links(old_groups, original)
    need(links == checks.links(new_groups, set(after)) and not any(KEY in g or ADDED in g for g in links) and
         p.fingerprint(links) == src.proof['wim_delta']['hardlink_manifest_sha256'], 'Changed hardlink relationships')
    exact = cpu.meta.compare(src.wim, wim, before, after, KEY, ADDED)
    need(exact['security_descriptor_table_sha256'] == src.proof['wim_delta']['sd_table_sha256'], 'Changed security descriptors')
    b = p.file_bytes(src.wim, before, work)
    a = p.file_bytes(wim, after, work)
    need(len(b) == src.proof['wim_delta']['files'] and set(a) == set(b) | {ADDED} and
         {k for k in b if a[k] != b[k]} == {KEY} and a[ADDED] == READER_SHA and
         a[KEY] == programs.audits[MENU]['sha256'], 'Unexpected full decompressed file delta')
    need(all(a['/' + (media.NAME + '/' + n).lower()] == pin for n, pin in programs.pins.items()), 'Changed runtime payload')
    protected = src.older['wim_delta']['protected_os_sha256']
    need(all(a['/' + n.lower()] == pin for n, pin in protected.items()), 'Changed offline hive or startup')
    files = sorted(set(b) - {KEY})
    return dict(added=[ADDED], changed=[KEY], removed=[], entries_before=len(before), entries_after=len(after),
                files_before=len(b), files_after=len(a), identical_files=len(files),
                retained_file_sha256_manifest=p.fingerprint([(k, b[k]) for k in files]),
                retained_hardlink_groups=len(links), hardlink_manifest_sha256=p.fingerprint(links),
                protected_os_sha256=protected, exact_metadata=exact)


def inspect(path, src, programs, work, pin):
    final = r.unpack(path, src.layout, work)
    need(final.sha256 == pin != SOURCE_SHA and (final.prefix, final.suffix) == (src.prefix, src.suffix),
         'Wrong image pin or firmware exterior')
    vol = media.volume(final.disk)
    tree, fat = v.fat(vol)
    chain = media.boot_chain(vol)
    edges = checks.disk_edges(src.disk, final.disk)
    need((tree, fat, chain, media.check_disk(final.disk), edges) ==
         (src.tree, src.fat, src.proof['boot_chain'], src.gpt, src.older['gpt_edges']),
         'GPT, non-ESP sectors, boot chain or non-WIM FAT payload changed')
    wim = work / 'from-final.wim'
    image.copy_wim(vol, wim)
    media.run('wimlib-imagex', 'verify', wim)
    need(media.wim_index(wim) == p.INDEX, 'Unexpected recovery boot index')
    changes = delta(src, wim, work, programs)
    inventory = media.ref.names(wim)
    need(v.policy(wim, inventory, work) == src.policy, 'Offline service/storage/trust/startup settings changed')
    app = work / media.NAME
    r.members(wim, inventory, programs, app)
    (app / MENU).write_bytes(media.ref.file_in(wim, inventory, media.NAME + '/' + MENU))
    providers = media.WinREProviders(work / 'providers', wim, inventory)
    audits = {n: p.audit_console(app / n, providers) for n in (MENU, READER)}
    need(audits == programs.audits and v.provider_hashes(providers) == programs.providers and
         cpu.pin_table((app / MENU).read_bytes(), programs.pins, programs.groups) == programs.table,
         'Packed executables, pins, or target DLL resolution changed')
    packages = media.verify_packages(work, app)
    need(packages == src.proof['signed_packages'] and programs.inputs == production_inputs(),
         'Changed package signatures or build inputs')
    return dict(format='mocha-audio-state-origin-field-v1', image=NAME, bytes=path.stat().st_size,
                sha256=final.sha256, source_image=SRC.name, source_image_sha256=SOURCE_SHA,
                source_receipt_sha256=SOURCE_RECEIPT, source_wim_sha256=SOURCE_WIM, source_menu_rebuild_sha256=cpu.NEW_MENU,
                reader_build_receipt_sha256=READER_RECEIPT,
                cpu_reader_sha256=src.pins[cpu.CPU], host_path_v2_reader_sha256=src.pins['AUPATH.EXE'],
                source_gpt_sha256=src.disk_sha256, layout=src.layout, gpt_sha256=final.disk_sha256, gpt=src.gpt,
                gpt_edges=edges, fat_tree=tree, non_wim_fat_sha256=fat, boot_chain=chain, wim_sha256=sha(wim),
                wim_bytes=wim.stat().st_size, wim_index=p.INDEX, wim_delta=changes, programs=audits,
                runtime_pins=programs.table, provider_sha256=programs.providers, signed_packages=packages,
                offline_policy=src.policy, menu_imports_added=[], package_source_sha256=programs.inputs,
                diagnostic_route='4 Details -> 8 Audio state origin', cpu_gicc=1, booted=False,
                device_accessed=False, scheduled_cores=None, gpu_render=None, speaker_playback=None)


def publish(src, programs, work):
    disk, wim = work / 'candidate.gpt', work / 'candidate.wim'
    shutil.copyfile(src.disk, disk)
    shutil.copyfile(src.wim, wim)
    command = ''.join(f'add "{programs.app / n}" /{media.NAME}/{n}\n' for n in (MENU, READER))
    media.run('wimlib-imagex', 'update', wim, '1', '--rebuild', '--threads=2', input=command.encode())
    media.run('mcopy', '-o', '-i', media.volume(disk), wim, '::/sources/boot.wim')
    with tempfile.TemporaryDirectory(dir=OUT.parent, prefix='.state-origin-field-') as temp:
        stage = Path(temp) / 'verified'
        stage.mkdir()
        path = stage / NAME
        with path.open('xb') as output, disk.open('rb') as inside:
            output.write(src.prefix)
            shutil.copyfileobj(inside, output, length=4 << 20)
            output.write(src.suffix)
        report = inspect(path, src, programs, work / 'readback', sha(path))
        need((report['wim_sha256'], report['gpt_sha256']) == (sha(wim), sha(disk)), 'Packed WIM or GPT differs')
        image.save(stage / 'verification.json', report)
        r.publish_new(stage, OUT)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--check-base', action='store_true')
    modes.add_argument('--check-programs', action='store_true')
    modes.add_argument('--publish', action='store_true')
    modes.add_argument('--verify', metavar='IMAGE_SHA256')
    args = parser.parse_args()
    if args.verify:
        need(re.fullmatch('[0-9a-f]{64}', args.verify), 'Expected independent image SHA-256')
        v.roster(OUT, NAME)
    if args.publish:
        need(OUT.parent.resolve(strict=True) == OUT.parent and not os.path.lexists(OUT) and
             shutil.disk_usage(OUT.parent).free >= 300 << 20, 'Refusing existing/redirected destination or low space')
    scratch = Path('/var/tmp')
    need(shutil.disk_usage(scratch).free >= 4 << 30, 'Need 4 GiB of local scratch')
    with tempfile.TemporaryDirectory(dir=scratch, prefix='mocha-state-origin-field-') as temp:
        work = Path(temp)
        src = source(work / 'baseline')
        progs = programs(src, work / 'programs', args.check_base)
        if args.check_base:
            print('PASS archived image, WIM and byte-identical menu', SOURCE_SHA, SOURCE_WIM, cpu.NEW_MENU)
            return
        for n, audit in progs.audits.items():
            print(n, audit['sha256'], audit['bytes'], 'bytes', flush=True)
        if args.check_programs:
            return
        if args.verify:
            result = inspect(OUT / NAME, src, progs, work / 'readback', args.verify)
            need(result == image.load(OUT / 'verification.json'), 'Independent media readback does not reproduce the receipt')
        else:
            result = publish(src, progs, work)
        print('PASS', result['image'], result['bytes'], result['sha256'], result['wim_sha256'], flush=True)


if __name__ == '__main__':
    main()
