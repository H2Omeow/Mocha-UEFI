#!/usr/bin/python3
"""Package and independently read back the console-only menu 9 revision. Host files only."""
import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRIAD = HERE.parent
FIELD = TRIAD / 'audio-host-path-field'
BASE = TRIAD / 'audio-presence-field/build.py'
BASE_SHA = 'de2c0c43453a2285618c437a5631fd8f7c81c615cd14c17327cdf71d39432d39'
SOURCE_SHA = 'b2718f1448a46bf01949e75b8da5839b7f30e4e216a8eee24540e89e1fb86931'
RECEIPT_SHA = '51fdcde07dfb28f33e1e8229276262014a5610e5cadf8037184f930219378f87'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Import the same pinned offline compiler/packager as v1, without importing
# v1's CLI (which uses an unqualified 'import overlay' shared by both packages).
if BASE.resolve(strict=True) != BASE or hashlib.sha256(BASE.read_bytes()).hexdigest() != BASE_SHA:
    raise ValueError('Frozen presence build helpers changed')
p = load('console_presence_reference', BASE)
r, media, image, checks, passive = p.r, p.media, p.image, p.checks, p.passive
require, sha, digest = r.require, r.sha, r.digest
SRC = image.BASE / 'ram-passive-audio-host-path-1/mocha-triad-passive-audio-host-path-1.img'
OUT = image.BASE / 'ram-passive-audio-host-path-2'
NAME = 'mocha-triad-passive-audio-host-path-2.img'
MENU, KEY, READER = r.MENU, r.MENU_KEY, 'AUPATH.EXE'
OPTIONS = dict(audio_field=True, audio_refresh=True, audio_presence=True, audio_host_path=True)


def roster(directory, name):
    require(directory.is_dir() and directory.resolve() == directory and
            {f.name for f in directory.iterdir()} == {name, 'verification.json'} and
            all(not f.is_symlink() and f.is_file() for f in directory.iterdir()),
            'Expected exactly one regular image and receipt: ' + str(directory))


def fat(vol):
    tree = checks.fat_tree(vol)
    return tree, {n: digest(media.fat_read(vol, n[3:])) for n in tree
                  if not n.endswith('/') and n != '::/sources/boot.wim'}


def policy(wim, inventory, work):
    system = work / 'readback.SYSTEM'
    system.write_bytes(media.ref.file_in(wim, inventory, media.SYS_FILE))
    state = media.ref.protect(system, verify=True)  # read-only hivex
    require(state['cmdline'] == 'winpeshl.exe', 'Changed offline startup command')
    shell = media.ref.file_in(wim, inventory, media.SHELL_FILE)
    init = media.ref.file_in(wim, inventory, media.NAME + '/init.xml')
    require(shell == media.SHELL and init == media.INIT, 'Startup shell/network setup changed')
    return dict(system=state, winpe=media.ref.pe_software(work, wim, inventory),
                shell_sha256=digest(shell), init_sha256=digest(init))


def source(work):
    roster(SRC.parent, SRC.name)
    proof = r.pinned_json(SRC.parent / 'verification.json', RECEIPT_SHA)
    require((proof['format'], proof['image'], proof['sha256']) ==
            ('mocha-audio-host-path-field-v1', SRC.name, SOURCE_SHA), 'Wrong frozen source receipt')
    for n, pin in proof['package_source_sha256'].items():
        require(sha(FIELD / n) == pin, 'Changed frozen v1 package source: ' + n)
    board = r.pinned_json(passive.BOARD / 'verification.json', r.field.BOARD_SHA)
    layout = board['layout']
    require(proof['passive_board_receipt_sha256'] == r.field.BOARD_SHA and
            board['format'] == 'mocha-triad-r7-passive-board-v1' and layout == image.load(passive.BOARD / 'layout.json') and
            sha(passive.BOARD / 'firmware.nm') == board['nm_sha256'], 'Changed passive board/layout/map')
    src = r.unpack(SRC, layout, work)
    require(src.sha256 == SOURCE_SHA and SRC.stat().st_size == proof['bytes'] and src.disk_sha256 == proof['gpt_sha256'] and
            (digest(src.prefix), digest(src.suffix)) == (proof['prefix_sha256'], proof['suffix_sha256']), 'Wrong v1 image bytes')
    src.proof, src.layout = proof, layout
    src.vol = media.volume(src.disk)
    src.tree, src.fat = fat(src.vol)
    require((src.tree, src.fat, media.boot_chain(src.vol), media.check_disk(src.disk)) ==
            (proof['fat_tree'], proof['non_wim_fat_sha256'], proof['boot_chain'], proof['gpt']), 'Wrong v1 GPT/FAT/boot files')
    src.wim = work / 'v1.wim'
    image.copy_wim(src.vol, src.wim)
    require(sha(src.wim) == proof['wim_sha256'] and src.wim.stat().st_size == proof['wim_bytes'] and
            media.wim_index(src.wim) == proof['index'] == p.INDEX, 'Wrong v1 boot WIM')
    media.run('wimlib-imagex', 'verify', src.wim)
    src.inventory = media.ref.names(src.wim)
    src.policy = policy(src.wim, src.inventory, work)
    require(src.policy['system']['values'] == proof['storage'] == {'SanPolicy': 3, 'NoAutoMount': 1}, 'Wrong v1 storage policy')
    src.names = proof['runtime_groups']
    src.pins = proof['wim_delta']['unchanged_payload_sha256'] | {READER: proof['programs'][READER]['sha256']}
    require(set(src.pins) == set(src.names) and src.names.get(READER) == 28 and list(src.names.values()).count(28) == 1,
            'Wrong v1 runtime groups or reader')
    src.menu = media.ref.file_in(src.wim, src.inventory, media.NAME + '/' + MENU)
    require(digest(src.menu) == proof['programs'][MENU]['sha256'], 'Wrong menu bytes from v1 WIM')
    native = r.pinned_json(TRIAD / 'audio-host-path/build.json', proof['native_build_receipt_sha256'])
    require(native['image'] == READER and native['sha256'] == src.pins[READER] == sha(TRIAD / 'audio-host-path' / READER),
            'Wrong frozen native reader identity')
    return src


def provider_hashes(providers):
    return {n: sha(f) for n, f in sorted(providers.files.items())}


def apps(app, providers):
    return {n: p.audit_console(app / n, providers) for n in (MENU, READER)}


def production_inputs():
    return {n: sha(HERE / n) for n in ('build.py', 'overlay.py', 'menu.h')}


def programs(src, work, base_only):
    work.mkdir()
    app = work / media.NAME
    r.members(src.wim, src.inventory, src, app)  # All 18 pins, including the v1 reader; no separate program is injected.
    providers = media.WinREProviders(work / 'providers', src.wim, src.inventory)
    old = load('console_frozen_field_overlay', FIELD / 'overlay.py')
    require(old.PINS == src.proof['overlay_input_sha256'], 'Changed v1 staging pins')
    exe = old.loader(work / 'v1-stage', media)(work, app, src.names, providers, **OPTIONS)
    require(exe == app / MENU and exe.read_bytes() == src.menu and apps(app, providers) == src.proof['programs'],
            'Frozen opt-in did not reproduce the actual v1 menu, reader and target resolutions')
    require(provider_hashes(providers) == src.proof['provider_sha256'], 'Changed source DLLs')
    if base_only:
        return app, src.proof['programs'], None
    inputs = production_inputs()
    new = load('console_current_overlay', HERE / 'overlay.py')
    exe = new.loader(work / 'v2-stage', media)(work, app, src.names, providers, **OPTIONS)
    audited = apps(app, providers)
    require(exe == app / MENU and exe.read_bytes() != src.menu and audited[READER] == src.proof['programs'][READER] and
            all(audited[MENU][n] == src.proof['programs'][MENU][n] for n in ('imports', 'resolutions')) and
            provider_hashes(providers) == src.proof['provider_sha256'], 'New menu imports, target DLLs or immutable reader changed')
    require(inputs == production_inputs(), 'Package sources changed during compilation')
    return app, audited, inputs


def delta(src, wim, work, audited):
    before, bg = checks.details(src.wim)
    after, ag = checks.details(wim)
    keys = set(before)
    require(len(keys) == src.proof['wim_delta']['entries_after'] and keys == set(after) and KEY in keys, 'WIM entry added/removed')
    keep = sorted(keys - {KEY})
    require(all(before[k] == after[k] for k in keep) and before[KEY][:4] == after[KEY][:4] and
            before[KEY][4] != after[KEY][4], 'Unapproved WIM stream, name, attribute or security change')
    links = checks.links(bg, keys)
    require(links == checks.links(ag, keys) and not any(KEY in group for group in links) and
            p.fingerprint(links) == src.proof['wim_delta']['hardlink_manifest_sha256'], 'Changed hard-link relationships')
    b = p.file_bytes(src.wim, before, work)
    a = p.file_bytes(wim, after, work)
    require(len(b) == src.proof['wim_delta']['files_after'] and set(b) == set(a) and {k for k in b if b[k] != a[k]} == {KEY} and
            (b[KEY], a[KEY]) == (digest(src.menu), audited[MENU]['sha256']), 'Unexpected decompressed file SHA-256 delta')
    payload = {n: a['/' + (media.NAME + '/' + n).lower()] for n in src.pins}
    protected = {n: a['/' + n.lower()] for n in src.proof['wim_delta']['protected_os_sha256']}
    require(payload == src.pins and protected == src.proof['wim_delta']['protected_os_sha256'], 'Protected OS or runtime pin changed')
    # The original raw-record comparer permits one optional added path. Passing the
    # *existing* menu makes its own set-union check strict equality, as checked above.
    meta = load('console_field_metadata', FIELD / 'metadata.py')
    raw = meta.compare(src.wim, wim, before, after, menu=KEY, added=KEY)
    kept_files = sorted(set(b) - {KEY})
    return dict(changed=[KEY], added=[], removed=[], entries_before=len(before), entries_after=len(after),
                files_before=len(b), files_after=len(a), identical_files=len(kept_files),
                source_menu_sha256=b[KEY], menu_sha256=a[KEY], retained_file_sha256_manifest=p.fingerprint([(k, b[k]) for k in kept_files]),
                equal_metadata_entries=len(keep), retained_rows_sha256=p.fingerprint([before[k] for k in keep]),
                retained_hardlink_groups=len(links), hardlink_manifest_sha256=p.fingerprint(links), exact_metadata=raw,
                protected_os_sha256=protected, unchanged_payload_sha256=payload)


def inspect(path, src, work, audited, inputs, expected):
    proof = src.proof
    final = r.unpack(path, src.layout, work)
    require(final.sha256 == expected and final.sha256 != src.sha256 and
            (final.prefix, final.suffix) == (src.prefix, src.suffix), 'Wrong final digest/firmware exterior')
    publisher = passive.require_passive(passive.inspect_publisher(passive.BOARD, final.prefix))
    tables = image.table_bytes(final.prefix, board=passive.BOARD)
    require((publisher, tables) == (proof['publisher'], proof['tables']), 'Changed passive CPU0 publisher/firmware tables')
    gpt = media.check_disk(final.disk)
    edges = checks.disk_edges(src.disk, final.disk)
    vol = media.volume(final.disk)
    tree, non_wim = fat(vol)
    chain = media.boot_chain(vol)
    require((gpt, edges, tree, non_wim, chain) == (proof['gpt'], proof['gpt_edges'], src.tree, src.fat, proof['boot_chain']),
            'GPT, non-ESP bytes, FAT roster, EFI/BCD, SDI or marker changed')
    wim = work / 'v2.wim'
    image.copy_wim(vol, wim)
    media.run('wimlib-imagex', 'verify', wim)
    require(media.wim_index(wim) == proof['index'], 'Wrong packed WIM architecture/version/boot index')
    d = delta(src, wim, work, audited)
    inv = media.ref.names(wim)
    current_policy = policy(wim, inv, work)
    require(current_policy == src.policy, 'Offline registry, startup or WinPE guard differs')
    app = work / media.NAME
    r.members(wim, inv, src, app)
    (app / MENU).write_bytes(media.ref.file_in(wim, inv, media.NAME + '/' + MENU))
    providers = media.WinREProviders(work / 'providers', wim, inv)
    require(apps(app, providers) == audited and provider_hashes(providers) == proof['provider_sha256'], 'Packed programs/exports differ')
    packages = media.verify_packages(work, app)
    require(packages == proof['signed_packages'], 'Driver catalog, leaf, version or signature changed')
    require(inputs == production_inputs(), 'Package sources changed during readback')
    return dict(format='mocha-audio-host-path-console-v2', image=NAME, bytes=path.stat().st_size, sha256=final.sha256,
                source_image=SRC.name, source_image_sha256=src.sha256, source_receipt_sha256=RECEIPT_SHA,
                source_menu_rebuild_sha256=digest(src.menu), source_gpt_sha256=src.disk_sha256,
                source_wim_sha256=proof['wim_sha256'], source_wim_bytes=proof['wim_bytes'],
                passive_board_receipt_sha256=r.field.BOARD_SHA, prefix_sha256=digest(final.prefix), suffix_sha256=digest(final.suffix),
                publisher=publisher, tables=tables, gpt_sha256=final.disk_sha256, gpt=gpt, gpt_edges=edges, fat_tree=tree,
                non_wim_fat_sha256=non_wim, boot_chain=chain, wim_sha256=sha(wim), wim_bytes=wim.stat().st_size, index=p.INDEX,
                wim_delta=d, programs=audited, runtime_groups=src.names, provider_sha256=provider_hashes(providers),
                menu_imports_added=[], menu_imports_removed=[], signed_packages=packages, storage=current_policy['system']['values'],
                offline_policy=current_policy, native_build_receipt_sha256=proof['native_build_receipt_sha256'],
                package_source_sha256=inputs, frozen_package_source_sha256=proof['package_source_sha256'],
                frozen_overlay_input_sha256=proof['overlay_input_sha256'], diagnostic_only=True, booted=False,
                device_accessed=False, board_measurement=None, playback=None)


def publish(src, app, audited, inputs, work):
    # The only WIM update command names TRIAD.EXE. Neither the distributed v1
    # image nor a device is ever opened for writing. Both updates target copies.
    disk, wim = work / 'candidate.gpt', work / 'candidate.wim'
    shutil.copyfile(src.disk, disk)
    shutil.copyfile(src.wim, wim)
    command = f'add "{app / MENU}" /{media.NAME}/{MENU}\n'
    media.run('wimlib-imagex', 'update', wim, '1', '--rebuild', '--threads=2', input=command.encode())
    media.run('mcopy', '-o', '-i', media.volume(disk), wim, '::/sources/boot.wim')
    with tempfile.TemporaryDirectory(dir=OUT.parent, prefix='.audio-console-') as temp:
        stage = Path(temp) / 'verified'
        stage.mkdir()
        packed = image.pack_span(passive.BOARD, disk, 0, stage / NAME, sha(disk))
        result = inspect(stage / NAME, src, work / 'readback', audited, inputs, packed['image_sha256'])
        require(result['gpt_sha256'] == packed['disk_sha256'] and result['wim_sha256'] == sha(wim), 'Packing changed GPT/WIM bytes')
        image.save(stage / 'verification.json', result)
        r.publish_new(stage, OUT)  # renameat2(RENAME_NOREPLACE), including races with an empty destination.
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--check-base', action='store_true', help='Check the distributed v1 and reproduce its menu without v2 sources')
    modes.add_argument('--check-programs', action='store_true', help='Also compile/audit v2 and print its pin; do not publish')
    modes.add_argument('--verify', action='store_true', help='Independently reproduce the complete receipt from both distributed images')
    parser.add_argument('--expected-menu-sha256', help='Separately measured v2 TRIAD.EXE pin; required to publish or verify')
    parser.add_argument('--expected-sha256', help='Independently measured final image pin; required with --verify')
    args = parser.parse_args()
    for pin in (args.expected_menu_sha256, args.expected_sha256):
        require(pin is None or re.fullmatch('[0-9a-f]{64}', pin), 'Invalid SHA-256')
    require(args.verify == bool(args.expected_sha256), '--expected-sha256 is required only with --verify')
    require(args.check_base or args.check_programs or args.expected_menu_sha256, 'A measured --expected-menu-sha256 is required')
    require(not args.check_base or not args.expected_menu_sha256, '--check-base does not build a v2 menu')
    if args.verify:
        roster(OUT, NAME)
    elif not (args.check_base or args.check_programs):
        require(OUT.parent.resolve(strict=True) == OUT.parent and not os.path.lexists(OUT) and
                shutil.disk_usage(OUT.parent).free >= 300 << 20, 'Refusing publication: existing output, redirected parent or insufficient space')
    scratch = Path('/var/tmp')
    require(shutil.disk_usage(scratch).free >= 4 << 30, 'Need 4 GiB of local scratch')
    with tempfile.TemporaryDirectory(dir=scratch, prefix='mocha-audio-console-') as t:
        work = Path(t)
        src = source(work / 'baseline')
        app, audited, inputs = programs(src, work / 'programs', args.check_base)
        for n, facts in audited.items():
            print(n, facts['sha256'], facts['bytes'], sum(map(len, facts['imports'].values())), 'resolved named imports', flush=True)
        require(not args.expected_menu_sha256 or args.expected_menu_sha256 == audited[MENU]['sha256'], 'Measured v2 menu pin mismatch')
        if args.check_base or args.check_programs:
            return
        if args.verify:
            result = inspect(OUT / NAME, src, work / 'readback', audited, inputs, args.expected_sha256)
            require(result == image.load(OUT / 'verification.json'), 'Published verification receipt does not reproduce')
        else:
            result = publish(src, app, audited, inputs, work)
    print(OUT / NAME, result['bytes'], result['sha256'])


if __name__ == '__main__':
    main()
