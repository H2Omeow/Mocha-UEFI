#!/usr/bin/python3 -B
"""Package or independently read back the Details 8 local-channel reader in a separate RAM image."""
import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
ROOT = TRIAD.parent
ARCHIVE = TRIAD / 'audio-state-field'
NATIVE = TRIAD / 'audio-channel-source'
BASE = ROOT / 'build/windows-triad-r7/ram-passive-audio-state-origin-1'
SOURCE = BASE / 'mocha-triad-passive-audio-state-origin-1.img'
SOURCE_SHA = '3eefe8e6a428d170bb2ad2c4df307fd993be7b22662f1fd1c31b03f42930970b'
SOURCE_RECEIPT = '8b16167849843a9bebe10ad3b4e2d5e4d0bf17b8713361dfb0a7e594b0e1f00f'
SOURCE_WIM = 'c2e1b28d067d9f5e04259a5951035bbaeed9c6c21790d06a4a5c9769ec4aa07e'
PHOTO_SHA = '02bdbfba86990ff4a57077b78d93a56a8203b967692de2d3a506842310befe68'
OUT = BASE.parent / 'ram-passive-audio-channel-1'
NAME = 'mocha-triad-passive-audio-channel-1.img'
READER = 'AUSTATE.EXE'
NEW_IMPORTS = {('wevtapi.dll', 'EvtOpenChannelConfig'), ('wevtapi.dll', 'EvtGetChannelConfigProperty')}


def frozen(path, expected, name):
    if path.resolve(strict=True) != path or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError('Changed frozen packaging source: ' + str(path))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cpu = frozen(TRIAD / 'cpu-identity-console/build.py',
             'eb3369f0a2ee12c7e2041dacd693439f64db43a35cffb0d506e9f3920147c3a9', 'channel_cpu')
overlay = frozen(ARCHIVE / 'overlay.py',
                 '1b926f125de4b2edebe349cb797e658711f905abfd508a9ce873c2ba72da39d3', 'channel_field_overlay')
v, p, r, media, image, checks = cpu.v, cpu.p, cpu.r, cpu.media, cpu.image, cpu.checks
need, sha, digest = cpu.need, cpu.sha, cpu.digest
MENU = cpu.MENU
REPLACED = {r.MENU_KEY, '/' + (media.NAME + '/' + READER).lower()}


def source(work):
    v.roster(BASE, SOURCE.name)
    proof = r.pinned_json(BASE / 'verification.json', SOURCE_RECEIPT)
    photo = r.pinned_json(TRIAD / '2026-12-05-passive-state-origin-history.json', PHOTO_SHA)
    session = photo['same_session']
    boot = r.pinned_json(TRIAD / session['boot_receipt'], session['boot_receipt_sha256'])['host_image']
    need(boot['sha256'] == session['host_image_sha256'] == proof['sha256'] == SOURCE_SHA and
         boot['media_audit_sha256'] == SOURCE_RECEIPT and (TRIAD / boot['path']).resolve() == SOURCE and
         proof['format'] == 'mocha-audio-state-origin-field-v1' and proof['image'] == SOURCE.name,
         'Wrong photographed source or packaging receipt')
    for name, pin in proof['package_source_sha256'].items():
        overlay.checked(ARCHIVE / name, pin)
    src = r.unpack(SOURCE, proof['layout'], work)
    need(src.sha256 == SOURCE_SHA and src.disk_sha256 == proof['gpt_sha256'] and
         SOURCE.stat().st_size == proof['bytes'] == boot['bytes'], 'Wrong complete archived RAM image')
    vol = media.volume(src.disk)
    need((v.fat(vol), media.check_disk(src.disk), media.boot_chain(vol)) ==
         ((proof['fat_tree'], proof['non_wim_fat_sha256']), proof['gpt'], proof['boot_chain']),
         'Wrong FAT, GPT or boot chain in the photographed release')
    src.wim = work / 'photographed.wim'
    image.copy_wim(vol, src.wim)
    need(sha(src.wim) == proof['wim_sha256'] == SOURCE_WIM and src.wim.stat().st_size == proof['wim_bytes'] and
         media.wim_index(src.wim) == proof['wim_index'] == p.INDEX, 'Wrong source WIM, index or architecture')
    media.run('wimlib-imagex', 'verify', src.wim)
    src.proof, src.inventory = proof, media.ref.names(src.wim)
    need(v.policy(src.wim, src.inventory, work) == proof['offline_policy'], 'Unexpected offline policy')
    table = proof['runtime_pins']
    src.pins = {n: row['sha256'] for n, row in table.items()}
    src.groups = {n: row['group'] for n, row in table.items()}
    src.menu = media.ref.file_in(src.wim, src.inventory, media.NAME + '/' + MENU)
    need(len(table) == 19 and src.groups[READER] == 29 and list(src.groups.values()).count(29) == 1 and
         src.pins[READER] == proof['programs'][READER]['sha256'] == photo['reader_interpretation']['binary_sha256'] and
         digest(src.menu) == proof['programs'][MENU]['sha256'] and cpu.pin_table(src.menu, src.pins, src.groups) == table,
         'Wrong photographed reader, launcher or compiled runtime table')
    return src


def native(receipt_pin):
    receipt = r.pinned_json(NATIVE / 'build.json', receipt_pin)
    data = r.regular(NATIVE / READER).read_bytes()
    pin = digest(data)
    need(receipt['image'] == READER and len(data) == receipt['bytes'] and pin == receipt['sha256'] and
         receipt['reproducible_build_sha256'] == [pin, pin] and receipt['wim_index'] == p.INDEX and
         receipt['source_image_sha256'] == SOURCE_SHA and receipt['wim_sha256'] == SOURCE_WIM and
         not receipt['signed'] and receipt['machine'] == 'ARMNT', 'Reader does not match the native build receipt')
    need(str((NATIVE / 'build.py').relative_to(ROOT)) in receipt['sources'], 'Reader source receipt missing builder')
    for rel, expected in receipt['sources'].items():
        path = ROOT / rel
        need(path.resolve(strict=True).is_relative_to(ROOT) and path.resolve(strict=True) == path and sha(path) == expected,
             'Wrong reader source input: ' + rel)
    return receipt, data


def linker_control(work, src, candidate, old_link, new_link, old_pin, new_pin):
    # Change one data literal in the photographed assembly, retaining the old COFF symbol.
    # Measure how the normal linker orders the result and updates references.
    raw = (work / 'assembly-channel/assembler-input.s').read_bytes()
    old, new = (link['sha256_symbol'].encode() for link in (old_link, new_link))
    need(old not in raw and raw.count(new) == new_link['symbol_uses'], 'Wrong candidate pin symbol sites')
    stage = work / 'control-string-order'
    stage.mkdir()
    asm, obj, exe = stage / 'control.s', stage / 'control.obj', stage / MENU
    baseline_asm = (work / 'assembly-photographed/assembler-input.s').read_bytes()
    changed_literal = baseline_asm.replace(old_pin.encode(), new_pin.encode())
    need(baseline_asm.count(old_pin.encode()) == 1 and raw.replace(new, old) == changed_literal,
         'Restored symbol does not yield the photographed assembler input with just the data literal changed')
    asm.write_bytes(changed_literal)
    subprocess.run([cpu.compute.CLANG, '--target=armv7-pc-windows-msvc', '-mthumb', '-mcpu=cortex-a15',
                    '-mfpu=neon-vfpv4', '-c', asm, '-o', obj], check=True)
    libs = [work / (name + '.lib') for name in ('kernel32', 'advapi32', 'crypt32', 'user32')]
    subprocess.run([cpu.compute.LINK, '/machine:arm', '/nodefaultlib', '/entry:mainCRTStartup', '/subsystem:console,6.02',
                    '/dynamicbase', '/nxcompat', '/timestamp:0', '/opt:ref', '/out:' + str(exe), obj, *libs], check=True)
    old_literal, new_literal = old_pin.encode() + bytes(1), new_pin.encode() + bytes(1)
    need(src.menu.count(old_literal) == 1 and candidate.count(new_literal) == 1, 'Expected unique read-only digest literals')
    replaced = src.menu.replace(old_literal, new_literal)
    literal_only = exe.read_bytes()
    print('Literal-only assembly control', digest(literal_only), 'matches candidate:', literal_only == candidate,
          'matches raw digest substitution:', literal_only == replaced, flush=True)
    with media.pefile.PE(data=src.menu, fast_load=True) as pe:
        spans = {s.Name.rstrip(bytes(1)).decode(): (s.PointerToRawData, s.SizeOfRawData) for s in pe.sections}
    need(len(candidate) == len(src.menu), 'Unexpected size difference between launchers')
    def diff(a, b):
        return sum(x != y for x, y in zip(a, b))
    sections = {name: diff(src.menu[start:start + size], candidate[start:start + size])
                for name, (start, size) in spans.items()}
    outside = diff(src.menu, candidate) - sum(sections.values())
    print('Binary differences outside sections:', outside, 'within:', sections, flush=True)
    need(outside == 0, 'Unexpected difference outside PE sections')
    need(literal_only in (candidate, replaced), 'Changing only the literal at the assembly level did not reproduce either established layout')
    return dict(control=old_link, candidate=new_link, literal_only_assembly_control_sha256=sha(exe),
                literal_only_assembly_control_equals_candidate=(literal_only == candidate),
                literal_only_assembly_control_equals_parent_with_only_digest_replaced=(literal_only == replaced),
                source_sha256_literal_offset=src.menu.index(old_literal), candidate_sha256_literal_offset=candidate.index(new_literal),
                byte_equal_after_substituting_one_literal=(replaced == candidate), differing_bytes_by_section=sections,
                generated_header_only_reader_sha256=True)


def programs(src, work, receipt_pin):
    work.mkdir()
    app = work / media.NAME
    r.members(src.wim, src.inventory, src, app)
    providers = media.WinREProviders(work / 'providers', src.wim, src.inventory)
    root = work / 'menu-stage'
    compile_menu = overlay.frozen.loader(root, media)
    overlay.add_reader(root / 'triad-r7/media')
    menu = compile_menu(work, app, src.groups, providers, **v.OPTIONS)
    original = {n: p.audit_console(app / n, providers) for n in (MENU, READER)}
    need(menu.read_bytes() == src.menu and original == src.proof['programs'] and
         v.provider_hashes(providers) == src.proof['provider_sha256'], 'Frozen Details 8 build differs from its archived bytes')
    old_pin = src.pins[READER]
    old_header, old_asm, old_link = cpu.menu_assembly(work, 'photographed', menu, old_pin)
    print('PASS photographed image and freshly linked Details 8 menu', SOURCE_SHA, digest(src.menu), flush=True)
    if not receipt_pin:
        return None
    receipt, data = native(receipt_pin)
    pin = digest(data)
    need(pin != old_pin, 'Expected a different local-channel reader')
    (app / READER).write_bytes(data)
    menu = compile_menu(work, app, src.groups, providers, **v.OPTIONS)
    new_header, new_asm, new_link = cpu.menu_assembly(work, 'channel', menu, pin)
    need(old_header.count(old_pin.encode()) == 1 and new_header == old_header.replace(old_pin.encode(), pin.encode()) and
         new_asm == old_asm, 'Launcher changes beyond the reader pin in the generated header or compiler output')
    pins = src.pins | {READER: pin}
    raw = menu.read_bytes()
    table = cpu.pin_table(raw, pins, src.groups)
    expected_table = {name: row | {'sha256': pins[name]} for name, row in src.proof['runtime_pins'].items()}
    need(table == expected_table, 'Runtime pin layout, group or other payload changed')
    launcher = linker_control(work, src, raw, old_link, new_link, old_pin, pin)
    launcher['normalized_assembly_sha256'] = digest(new_asm)
    audits = {n: p.audit_console(app / n, providers) for n in (MENU, READER)}
    need(all(audits[MENU][k] == original[MENU][k] for k in ('imports', 'resolutions', 'entry', 'bytes')) and
         r.symbol_set(audits[READER]['imports']) == r.symbol_set(original[READER]['imports']) | NEW_IMPORTS and
         r.symbol_set(original[READER]['imports']).isdisjoint(NEW_IMPORTS), 'Wrong compiled import delta')
    need(all(audits[READER][k] == receipt[k] for k in ('sha256', 'bytes', 'entry', 'machine', 'subsystem', 'imports', 'resolutions', 'signed')),
         'Reader PE or target export resolution differs from the native receipt')
    hashes = v.provider_hashes(providers)
    need(hashes == src.proof['provider_sha256'] and all(hashes.get(k) == value for k, value in receipt['provider_sha256'].items()),
         'Changed WinRE DLLs or provider resolution')
    return SimpleNamespace(app=app, audits=audits, pins=pins, table=table, launcher=launcher,
                           providers=hashes, receipt_pin=receipt_pin, receipt=receipt, inputs=sha(HERE / 'build.py'))


def delta(src, wim, work, progs):
    before, old_groups = checks.details(src.wim)
    after, new_groups = checks.details(wim)
    baseline = src.proof['wim_delta']
    keep = sorted(set(before) - REPLACED)
    need(set(before) == set(after) and len(before) == baseline['entries_after'] and
         all(before[k] == after[k] for k in keep) and all(before[k][:4] == after[k][:4] and before[k][4] != after[k][4]
                                                            for k in REPLACED), 'Unexpected WIM membership, attributes, ACL or streams')
    links = checks.links(old_groups, set(before))
    need(links == checks.links(new_groups, set(after)) and not any(REPLACED.intersection(group) for group in links) and
         p.fingerprint(links) == baseline['hardlink_manifest_sha256'], 'Changed hardlink relationships')
    sd, original = cpu.meta.records(src.wim, before)
    packed_sd, packed = cpu.meta.records(wim, after)
    need(sd == packed_sd == baseline['exact_metadata']['security_descriptor_table_sha256'] and
         all(original[k] == packed[k] for k in keep), 'Changed security descriptors or retained WIM metadata')
    for key in REPLACED:
        a, b = original[key], packed[key]
        need(a[:40] == b[:40] and a[84:] == b[84:], 'Replacement changed fields beyond its three FILETIMEs and data hash: ' + key)
    old_files = p.file_bytes(src.wim, before, work)
    new_files = p.file_bytes(wim, after, work)
    need(len(old_files) == baseline['files_after'] and set(old_files) == set(new_files) and
         {k for k in old_files if old_files[k] != new_files[k]} == REPLACED, 'Unexpected decompressed file SHA-256 delta')
    for name, audit in progs.audits.items():
        key = '/' + (media.NAME + '/' + name).lower()
        need((old_files[key], new_files[key]) == (src.proof['programs'][name]['sha256'], audit['sha256']), 'Packed payload mismatch: ' + name)
    retained = sorted(set(old_files) - REPLACED)
    manifest = p.fingerprint([(k, new_files[k]) for k in retained])
    protected = {n: new_files['/' + n.lower()] for n in baseline['protected_os_sha256']}
    need(protected == baseline['protected_os_sha256'] and manifest == baseline['retained_file_sha256_manifest'],
         'Changed protected OS, startup or retained file contents')
    return dict(entries=len(before), files=len(old_files), identical_files=len(retained), added=[], removed=[],
                changed={k: dict(before=old_files[k], after=new_files[k]) for k in sorted(REPLACED)},
                exact_retained_raw_records=len(keep), retained_file_sha256_manifest=manifest, protected_os_sha256=protected,
                hardlink_groups=len(links), hardlink_manifest_sha256=p.fingerprint(links), security_descriptor_table_sha256=sd)


def inspect(path, src, progs, work, pin):
    proof = src.proof
    final = r.unpack(path, proof['layout'], work)
    need(final.sha256 == pin != SOURCE_SHA and (final.prefix, final.suffix) == (src.prefix, src.suffix), 'Wrong full image or firmware exterior')
    vol = media.volume(final.disk)
    edges = checks.disk_edges(src.disk, final.disk)
    need((media.check_disk(final.disk), edges, v.fat(vol), media.boot_chain(vol)) ==
         (proof['gpt'], proof['gpt_edges'], (proof['fat_tree'], proof['non_wim_fat_sha256']), proof['boot_chain']),
         'Changed GPT, non-ESP sectors, non-WIM payloads, BCD or EFI chain')
    wim = work / 'readback.wim'
    image.copy_wim(vol, wim)
    media.run('wimlib-imagex', 'verify', wim)
    need(media.wim_index(wim) == proof['wim_index'], 'Wrong boot WIM index')
    changes = delta(src, wim, work, progs)
    inv = media.ref.names(wim)
    policy = v.policy(wim, inv, work)
    need(policy == proof['offline_policy'], 'Changed storage, service, network or startup policy')
    app = work / media.NAME
    r.members(wim, inv, progs, app)
    (app / MENU).write_bytes(media.ref.file_in(wim, inv, media.NAME + '/' + MENU))
    providers = media.WinREProviders(work / 'providers', wim, inv)
    audits = {n: p.audit_console(app / n, providers) for n in (MENU, READER)}
    need(all((app / n).read_bytes() == (progs.app / n).read_bytes() for n in audits) and
         audits == progs.audits and v.provider_hashes(providers) == progs.providers and
         cpu.pin_table((app / MENU).read_bytes(), progs.pins, src.groups) == progs.table,
         'Packed reader or launcher bytes, import resolutions or runtime pin table changed')
    signed = media.verify_packages(work, app)
    need(signed == proof['signed_packages'] and native(progs.receipt_pin)[1] == (app / READER).read_bytes() and
         progs.inputs == sha(HERE / 'build.py'), 'Package signatures, staged input bytes or build source changed')
    return dict(format='mocha-audio-channel-field-v1', image=NAME, bytes=path.stat().st_size, sha256=final.sha256,
                source_image=SOURCE.name, source_image_sha256=SOURCE_SHA, source_receipt_sha256=SOURCE_RECEIPT,
                source_wim_sha256=SOURCE_WIM, source_gpt_sha256=src.disk_sha256, same_session_photograph_receipt_sha256=PHOTO_SHA,
                reader_build_receipt_sha256=progs.receipt_pin, reader_build_wim_sha256=progs.receipt['wim_sha256'],
                package_source_sha256={'build.py': progs.inputs}, frozen_launcher_sources=proof['package_source_sha256'],
                layout=proof['layout'], gpt_sha256=final.disk_sha256, gpt=proof['gpt'], gpt_edges=edges,
                fat_tree=proof['fat_tree'], non_wim_fat_sha256=proof['non_wim_fat_sha256'], boot_chain=proof['boot_chain'],
                wim_sha256=sha(wim), wim_bytes=wim.stat().st_size, wim_index=proof['wim_index'], wim_delta=changes,
                programs=audits, runtime_pins=progs.table, launcher_pin_proof=progs.launcher, provider_sha256=progs.providers,
                reader_added_imports=sorted(dll + '!' + n for dll, n in NEW_IMPORTS), signed_packages=signed, offline_policy=policy,
                diagnostic_route=proof['diagnostic_route'], booted=False, device_accessed=False)


def publish(src, progs, work):
    disk, wim = work / 'candidate.gpt', work / 'candidate.wim'
    shutil.copyfile(src.disk, disk)
    shutil.copyfile(src.wim, wim)
    commands = ''.join(f'add "{progs.app / name}" /{media.NAME}/{name}\n' for name in (MENU, READER))
    media.run('wimlib-imagex', 'update', wim, '1', '--rebuild', '--threads=2', input=commands.encode())
    media.run('mcopy', '-o', '-i', media.volume(disk), wim, '::/sources/boot.wim')
    stage = work / 'release'
    stage.mkdir()
    path = stage / NAME
    with path.open('xb') as out, disk.open('rb') as inside:
        out.write(src.prefix)
        shutil.copyfileobj(inside, out, length=4 << 20)
        out.write(src.suffix)
    report = inspect(path, src, progs, work / 'readback', sha(path))
    need((report['wim_sha256'], report['gpt_sha256']) == (sha(wim), sha(disk)), 'Packed WIM or GPT differs from staging')
    image.save(stage / 'verification.json', report)
    r.publish_new(stage, OUT)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check-base', action='store_true')
    mode.add_argument('--check-programs', action='store_true')
    mode.add_argument('--publish', action='store_true')
    mode.add_argument('--verify', metavar='IMAGE_SHA256')
    parser.add_argument('--reader-receipt', metavar='SHA256', help='Independent SHA-256 of the native build receipt')
    args = parser.parse_args()
    need(args.check_base or re.fullmatch('[0-9a-f]{64}', args.reader_receipt or ''), 'Supply the reader build receipt SHA-256')
    if args.verify:
        need(re.fullmatch('[0-9a-f]{64}', args.verify), 'Expected an independent full-image SHA-256')
        v.roster(OUT, NAME)
    if args.publish:
        need(OUT.parent.resolve(strict=True) == OUT.parent and not os.path.lexists(OUT) and
             HERE.stat().st_dev == OUT.parent.stat().st_dev, 'Refusing existing or redirected output, or non-atomic release')
    need(shutil.disk_usage(HERE).free >= 4 << 30, 'Need 4 GiB of local file scratch')
    with tempfile.TemporaryDirectory(dir=HERE, prefix='.channel-work-') as scratch:
        work = Path(scratch)
        os.environ['TMPDIR'] = scratch
        tempfile.tempdir = scratch
        src = source(work / 'baseline')
        progs = programs(src, work / 'programs', None if args.check_base else args.reader_receipt)
        if args.check_base:
            return
        print('PASS channel reader and frozen launcher', progs.audits[READER]['sha256'], progs.audits[MENU]['sha256'],
              'binary equals single digest substitution:', progs.launcher['byte_equal_after_substituting_one_literal'], flush=True)
        if args.check_programs:
            return
        if args.verify:
            report = inspect(OUT / NAME, src, progs, work / 'readback', args.verify)
            need(report == image.load(OUT / 'verification.json'), 'Independent final image readback differs from the media receipt')
        else:
            report = publish(src, progs, work)
        print('PASS', report['image'], report['bytes'], report['sha256'], 'WIM', report['wim_sha256'], flush=True)


if __name__ == '__main__':
    main()
