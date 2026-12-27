#!/usr/bin/python3 -B
"""Host-only packager for the one-launcher ETW RAM candidate. No mount, boot or native build.

--check-base authenticates and decompresses the field image without needing a launcher.
--check-launcher also audits a separately built ARMNT PE without making an image.
--publish creates a new image/receipt pair, atomically, and never replaces any output.
--verify requires an independently supplied full image SHA-256 and re-derives the receipt
from the published image and the frozen field control. It does not rebuild the image.
"""
import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
from xml.etree import ElementTree as ET

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TRI = HERE.parent
BUILD = TRI.parent / 'build/windows-triad-r7'
SRC_DIR = BUILD / 'ram-passive-cpu-mp-channel-1'
SOURCE = SRC_DIR / 'mocha-triad-passive-cpu-mp-channel-1.img'
SOURCE_SHA = '07d8a7bbfd6de3d1ec0172dac561866150d31f88289d7c2ffa73091859238f5b'
SOURCE_PROOF = '1a2a5d7446fe4d1de32e1e530bead21f2c9aea424b11f1af91e6a1ee68e993ff'
FIELD_RECEIPT = BUILD / 'ram-passive-audio-channel-1/verification.json'
FIELD_PROOF = 'a909d61af26f6d7542b4df78ec7f02614e49580e38caa40d1783d9d5ee2574f6'
FIELD_WIM = '7b0ca63fdc05a3a7f91bb403c755189a7085f9fd543aa84a05da69e5010241a9'
OUT = BUILD / 'ram-passive-audio-live-1'
NAME = 'mocha-triad-passive-audio-live-1.img'
MEMBER = '/MochaTriad/TRIAD.EXE'
KEY = MEMBER.lower()
SCRATCH = Path('/var/tmp')
# Only reviewed additions to the archived launcher's named imports. No dynamic
# loading, registry writes, device controls, network imports or new trust APIs.
ETW = {('advapi32.dll', s) for s in ('StartTraceW', 'EnableTraceEx2', 'ControlTraceW',
                                      'OpenTraceW', 'ProcessTrace', 'CloseTrace')}
ADDITIONS = ETW | {('kernel32.dll', 'GetCurrentProcessId')}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unaliased(path):
    require(path.resolve(strict=True) == path and path.is_file(), 'Not a local regular, non-symlink file: ' + str(path))
    return path


def load(name, path, pin=None):
    unaliased(path)
    if pin is not None:
        require(hashlib.sha256(path.read_bytes()).hexdigest() == pin, 'Changed historical helper: ' + str(path))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Reuse reviewed read-only archive routines. Do not call their builders or CLIs.
old = load('live_archive', TRI/'cpu-identity-console/build.py',
           'eb3369f0a2ee12c7e2041dacd693439f64db43a35cffb0d506e9f3920147c3a9')
guard = load('live_media_guard', HERE/'media_guard.py')
v, p, r, media, image, checks = old.v, old.p, old.r, old.media, old.image, old.checks
sha, digest = old.sha, old.digest


def expected_digest(text):
    if not re.fullmatch('[0-9a-f]{64}', text):
        raise argparse.ArgumentTypeError('expected 64 lowercase SHA-256 hex digits')
    return text


def launcher_input(path, expected):
    path = unaliased(path.absolute())
    # lstat/resolve alone is not enough if another build is replacing a file.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= 2 << 20, 'Expected a bounded regular ARMNT executable')
        raw = f.read((2 << 20) + 1)
    require(len(raw) == info.st_size and digest(raw) == expected != guard.OLD_MENU,
            'Launcher is unchanged or does not match the independently supplied SHA-256')
    return raw  # package these bytes, never reopen the caller-controlled path for a WIM command


def volume_checks(disk, proof):
    vol = media.volume(disk)
    gpt, (tree, fat), bcd = media.check_disk(disk), v.fat(vol), media.boot_chain(vol)
    require((gpt, tree, fat, bcd) == (proof['gpt'], proof['fat_tree'], proof['non_wim_fat_sha256'], proof['boot_chain']),
            'Changed partition layout, FAT paths/non-WIM files, BCD, SDI or EFI loader')
    return vol, dict(gpt=gpt, fat_tree=tree, non_wim_fat_sha256=fat, boot_chain=bcd)


def wim_checks(wim, proof, work):
    media.run('wimlib-imagex', 'verify', wim)
    index = media.wim_index(wim)
    require(index == proof['wim_index'] == p.INDEX, 'Wrong boot index, architecture or WinRE version')
    inv = media.ref.names(wim)
    policy = v.policy(wim, inv, work)
    require(policy == proof['offline_policy'] and policy['system']['values'] == {'SanPolicy':3, 'NoAutoMount':1},
            'Changed offline storage, network, service or shell startup policy')
    return inv, policy


def xml_identity(wim):
    # Physical size, logical image size and last update time reflect the repack.
    # Other image metadata (including creation time and complete WINDOWS tree) is frozen.
    root = ET.fromstring(media.run('wimlib-imagex', 'info', wim, '--xml').stdout)
    for name in ('TOTALBYTES', 'IMAGE/TOTALBYTES', 'IMAGE/LASTMODIFICATIONTIME/HIGHPART',
                 'IMAGE/LASTMODIFICATIONTIME/LOWPART'):
        node = root.find(name)
        require(node is not None and not list(node), 'Missing image metadata: ' + name)
        node.text = ''
    return digest(ET.tostring(root, encoding='utf-8'))


def snapshots(wim, work):
    rows, groups = checks.details(wim)  # rejects duplicate/alternate streams
    sd, raw = old.meta.records(wim, rows)
    streams = p.file_bytes(wim, rows, work)  # actually decompresses and hashes every file path, including every hardlink
    return dict(rows=rows, links=checks.links(groups, set(rows)), security=sd, records=raw, files=streams,
                xml=xml_identity(wim))


def protected(src, streams):
    runtime = {'MochaTriad/' + name: value for name, value in src.pins.items()}
    exact = src.proof['wim_delta']['protected_os_sha256'] | runtime
    for name, expected in exact.items():
        require(streams['/' + name.lower()] == expected, 'Changed protected path: ' + name)
    for name in ('Windows/System32/config/DRIVERS', 'Windows/System32/boot/winload.efi'):
        exact[name] = streams['/' + name.lower()]
    return exact


def source(work):
    fw = r.pinned_json(unaliased(SRC_DIR/'verification.json'), SOURCE_PROOF)
    field = r.pinned_json(unaliased(FIELD_RECEIPT), FIELD_PROOF)
    layout = fw['layout']
    require(fw['sha256'] == SOURCE_SHA and fw['image'] == SOURCE.name and fw['source_receipt_sha256'] == FIELD_PROOF and
            fw['identical_entire_gpt'] and fw['source_image_sha256'] == field['sha256'] and fw['gpt_sha256'] == field['gpt_sha256'] and
            fw['inherited_wim_sha256'] == field['wim_sha256'] == FIELD_WIM and fw['inherited_boot_chain'] == field['boot_chain'],
            'Invalid field/combined receipt chain')
    src = r.unpack(unaliased(SOURCE), layout, work)
    require(src.sha256 == SOURCE_SHA and src.disk_sha256 == fw['gpt_sha256'] and layout['image_bytes'] == fw['bytes'],
            'Incorrect complete combined image, firmware or embedded GPT')
    src.layout, src.proof = layout, field
    vol, _ = volume_checks(src.disk, field)
    src.wim = work/'field.wim'; image.copy_wim(vol, src.wim)
    require(sha(src.wim) == FIELD_WIM and src.wim.stat().st_size == field['wim_bytes'], 'Incorrect WIM in frozen GPT')
    inv, src.policy = wim_checks(src.wim, field, work)
    src.pins = {n:row['sha256'] for n,row in field['runtime_pins'].items()}
    src.groups = {n:row['group'] for n,row in field['runtime_pins'].items()}
    src.menu = media.ref.file_in(src.wim, inv, MEMBER)
    require(digest(src.menu) == field['programs']['TRIAD.EXE']['sha256'] == guard.OLD_MENU and len(src.pins) == 19 and
            old.pin_table(src.menu, src.pins, src.groups) == field['runtime_pins'], 'Frozen launcher/runtime pin table mismatch')
    app = work/media.NAME; r.members(src.wim, inv, src, app)
    require(media.verify_packages(work, app) == field['signed_packages'], 'Frozen package catalogs, signer or embedded signatures differ')
    src.snapshot = snapshots(src.wim, work)
    b = src.snapshot; d = field['wim_delta']
    retained = sorted(set(b['files']) - set(d['changed']))
    require(len(b['rows']) == d['entries'] and len(b['files']) == d['files'] and
            b['security'] == d['security_descriptor_table_sha256'] and p.fingerprint(b['links']) == d['hardlink_manifest_sha256'] and
            p.fingerprint([(k,b['files'][k]) for k in retained]) == d['retained_file_sha256_manifest'] and
            all(b['files'][k] == row['after'] for k,row in d['changed'].items()), 'Decompressed control != archived contents')
    src.protected = protected(src, b['files'])
    print('PASS frozen combined image, field WIM, signed packages and all', len(b['files']), 'file paths', flush=True)
    return src


def launcher_checks(raw, src, wim, inv, work):
    linked_guard = guard.inspect(src.menu, raw)
    frozen = r.symbol_set(src.proof['programs']['TRIAD.EXE']['imports'])
    with media.pefile.PE(data=raw) as pe:
        names = {(d.dll.decode('ascii').lower(), s.name.decode('ascii')) for d in pe.DIRECTORY_ENTRY_IMPORT for s in d.imports}
    added = names - frozen
    required = frozen | ADDITIONS
    require(names == required and added == ADDITIONS, 'Unexpected import set: missing ' + str(sorted(required - names)) +
            '; unapproved ' + str(sorted(names - required)))
    work.mkdir(); local = work/'TRIAD.EXE'; local.write_bytes(raw)
    providers = media.WinREProviders(work/'providers', wim, inv)
    audit = p.audit_console(local, providers)  # resolves every static export/forwarder against this WIM, not a desktop SDK
    require(r.symbol_set(audit['imports']) == names, 'Import audits disagree')
    table = old.pin_table(raw, src.pins, src.groups)
    return dict(pe=audit, guarded_entry=linked_guard, added_imports=sorted(dll+'!'+s for dll,s in added),
                runtime_pins=table, provider_sha256=v.provider_hashes(providers))


def compare(src, a, expected):
    b = src.snapshot
    require(b['rows'].keys() == a['rows'].keys() and b['files'].keys() == a['files'].keys(), 'WIM path added or removed')
    require([k for k in b['rows'] if b['rows'][k] != a['rows'][k]] == [KEY] and
            b['rows'][KEY][:4] == a['rows'][KEY][:4] and b['rows'][KEY][4] != a['rows'][KEY][4],
            'Changed WIM names, attributes, security, or streams outside the launcher')
    require(b['links'] == a['links'] and not any(KEY in group for group in a['links']) and
            b['security'] == a['security'] and b['xml'] == a['xml'], 'Changed WIM hardlinks, ACL table or image properties')
    keep = sorted(set(b['rows']) - {KEY})
    require(all(b['records'][k] == a['records'][k] for k in keep), 'Changed retained serialized WIM metadata')
    x, y = b['records'][KEY], a['records'][KEY]
    require(x[:40] == y[:40] and x[84:] == y[84:], 'Changed launcher metadata outside three FILETIMEs and content hash')
    files = b['files']; updated = a['files']
    require([k for k in files if files[k] != updated[k]] == [KEY] and files[KEY] == guard.OLD_MENU and updated[KEY] == expected,
            'Full decompressed file comparison is not the intended one-launcher change')
    kept = sorted(set(files) - {KEY})
    locked = protected(src, updated)
    require(locked == src.protected, 'Protected paths/content changed')
    return dict(entries=len(keep)+1, files=len(files), identical_files=len(kept), added=[], removed=[],
                changed={MEMBER:dict(before=files[KEY], after=updated[KEY])},
                retained_file_sha256_manifest=p.fingerprint([(k,updated[k]) for k in kept]),
                exact_retained_raw_records=len(keep), retained_record_manifest_sha256=p.fingerprint([(k,digest(a['records'][k])) for k in keep]),
                security_descriptor_table_sha256=a['security'], hardlink_groups=len(a['links']),
                hardlink_manifest_sha256=p.fingerprint(a['links']), image_properties_manifest_sha256=a['xml'], protected_sha256=locked)


def inspect(path, expected_image, src, raw, native, work):
    actual = r.unpack(unaliased(path), src.layout, work)
    require(actual.sha256 == expected_image != SOURCE_SHA and (actual.prefix, actual.suffix) == (src.prefix, src.suffix),
            'Wrong full candidate hash or changed firmware exterior')
    vol, disk = volume_checks(actual.disk, src.proof)
    edges = checks.disk_edges(src.disk, actual.disk)
    require(edges == src.proof['gpt_edges'], 'Changed non-ESP data')
    wim = work/'readback.wim'; image.copy_wim(vol, wim); wim_sha = sha(wim)
    require(wim_sha != FIELD_WIM and actual.disk_sha256 != src.disk_sha256, 'Expected a new WIM and GPT')
    inv, policy = wim_checks(wim, src.proof, work)
    delta = compare(src, snapshots(wim, work), digest(raw))
    packed = media.ref.file_in(wim, inv, MEMBER)
    require(packed == raw, 'Packed launcher is not the caller-pinned input')
    packed_audit = launcher_checks(packed, src, wim, inv, work/'native-readback')
    require(packed_audit == native, 'Packed PE audit or WIM provider resolution differs from input')
    app = work/media.NAME; r.members(wim, inv, src, app)
    signed = media.verify_packages(work, app)
    require(signed == src.proof['signed_packages'], 'Packed driver catalogs, signer or embedded signatures changed')
    return dict(format='mocha-passive-audio-live-1', image=NAME, bytes=path.stat().st_size, sha256=actual.sha256,
                source_image=SOURCE.name, source_image_sha256=src.sha256, source_receipt_sha256=SOURCE_PROOF,
                field_receipt_sha256=FIELD_PROOF, source_gpt_sha256=src.disk_sha256, source_wim_sha256=FIELD_WIM,
                layout=src.layout, gpt_sha256=actual.disk_sha256, gpt_edges=edges, **disk, wim_sha256=wim_sha,
                wim_bytes=wim.stat().st_size, wim_index=media.wim_index(wim), wim_delta=delta,
                launcher_sha256=digest(packed), launcher=packed_audit, offline_policy=policy, signed_packages=signed,
                packaging_source_sha256={n:sha(HERE/n) for n in ('media.py','media_guard.py')},
                scope='Host regular-file readback only; no device boot, ETW capture, or playback result.')


def pack(src, raw, native, work):
    # Mutable copies only. The old image and WIM are never write targets.
    wim, disk = work/'changed.wim', work/'changed.gpt'
    shutil.copyfile(src.wim, wim); shutil.copyfile(src.disk, disk)
    local = work/'native-input/TRIAD.EXE'
    require(local.read_bytes() == raw, 'Staged launcher changed')
    command = f'add "{local}" {MEMBER}\n'.encode('utf-8')
    media.run('wimlib-imagex', 'update', wim, '1', '--rebuild', '--threads=2', input=command)
    media.run('mcopy', '-o', '-i', media.volume(disk), wim, '::/sources/boot.wim')
    # Stage on the publication filesystem. No partial image/receipt becomes public.
    with tempfile.TemporaryDirectory(prefix='.audio-live-', dir=OUT.parent) as d:
        stage = Path(d)/'release'; stage.mkdir(); path = stage/NAME
        made = hashlib.sha256()
        with path.open('xb') as out, disk.open('rb') as inside:
            out.write(src.prefix); made.update(src.prefix)
            while chunk := inside.read(4 << 20):
                out.write(chunk); made.update(chunk)
            out.write(src.suffix); made.update(src.suffix)
            out.flush(); os.fsync(out.fileno())
        report = inspect(path, made.hexdigest(), src, raw, native, work/'readback')
        require((report['wim_sha256'], report['gpt_sha256']) == (sha(wim), sha(disk)), 'Packed readback differs from staging')
        image.save(stage/'verification.json', report)
        v.roster(stage, NAME)
        require(image.load(stage/'verification.json') == report, 'Receipt write/read mismatch')
        r.publish_new(stage, OUT)  # Linux renameat2(RENAME_NOREPLACE), even for an empty/raced-in target
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check-base', action='store_true', help='read both control receipts and fully decompress the field WIM')
    mode.add_argument('--check-launcher', action='store_true', help='also audit the pinned launcher, without repacking')
    mode.add_argument('--publish', action='store_true', help='create the new, fixed RAM candidate directory; never overwrite')
    mode.add_argument('--verify', type=expected_digest, metavar='IMAGE_SHA256', help='compare actual published bytes with this independent hash')
    parser.add_argument('--launcher', type=Path, help='separately built local ARMNT launcher, not a device or symlink')
    parser.add_argument('--launcher-sha256', type=expected_digest, help='independently reviewed native launcher digest')
    args = parser.parse_args()
    if args.check_base:
        if args.launcher or args.launcher_sha256:
            parser.error('--check-base takes no launcher')
    elif not (args.launcher and args.launcher_sha256):
        parser.error('--launcher PATH and --launcher-sha256 SHA256 are both required')
    if args.publish:
        require(OUT.parent.resolve(strict=True) == OUT.parent and not os.path.lexists(OUT), 'Refusing existing or redirected publication directory')
        require(shutil.disk_usage(OUT.parent).free >= 300 << 20, 'Need 300 MiB of output space')
    elif args.verify:
        v.roster(OUT, NAME)
        require(sha(unaliased(OUT/NAME)) == args.verify, 'Published image does not match independent --verify digest')
    require(shutil.disk_usage(SCRATCH).free >= 4 << 30, 'Need 4 GiB of local scratch under /var/tmp')
    raw = None if args.check_base else launcher_input(args.launcher, args.launcher_sha256)
    with tempfile.TemporaryDirectory(prefix='mocha-live-media-', dir=SCRATCH) as tmp:
        work = Path(tmp); tempfile.tempdir = tmp; os.environ['TMPDIR'] = tmp
        src = source(work/'control')
        if args.check_base:
            print('PASS field ARMNT entry guard/control', guard.inspect(src.menu, src.menu)); return
        native = launcher_checks(raw, src, src.wim, media.ref.names(src.wim), work/'native-input')
        print('PASS guarded ARMNT launcher', native['pe']['sha256'], flush=True)
        if args.check_launcher:
            return
        if args.verify:
            report = inspect(OUT/NAME, args.verify, src, raw, native, work/'readback')
            require(report == image.load(unaliased(OUT/'verification.json')),
                    'Published receipt does not reproduce from the two actual images')
        else:
            report = pack(src, raw, native, work)
        print('PASS', NAME, report['bytes'], report['sha256'], 'WIM', report['wim_sha256'],
              'changed', MEMBER, 'identical file paths', report['wim_delta']['identical_files'], flush=True)


if __name__ == '__main__':
    main()
