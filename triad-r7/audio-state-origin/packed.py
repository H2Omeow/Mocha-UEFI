#!/usr/bin/python3
"""Read the final RAM image, replay its event reader and verify the matched format-return evidence."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import pefile
import events15035 as event
import test_history
import test_process
import test_snapshot

HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
HOLD = ROOT / 'build/windows-triad-r7/ram-passive-audio-state-origin-1'
IMAGE = HOLD / 'mocha-triad-passive-audio-state-origin-1.img'
IMG_SHA = '3eefe8e6a428d170bb2ad2c4df307fd993be7b22662f1fd1c31b03f42930970b'
WIM_SHA = 'c2e1b28d067d9f5e04259a5951035bbaeed9c6c21790d06a4a5c9769ec4aa07e'
MEDIA_SHA = '8b16167849843a9bebe10ad3b4e2d5e4d0bf17b8713361dfb0a7e594b0e1f00f'
BUILD_SHA = 'c2c1598fd2a60ba312581bd0c12f0149277b83ac9a88cc903b06c4370a8b9f36'
BASE_SHA = 'a1005eae4f25bef941c51447717bd3e7fd43eb6e68e328d94e8631ac3d35ff82'
RECEIPT = HERE / 'packed.json'
media = runpy.run_path(str(ROOT / 'windows-desktop/touch-pe/media.py'))
eq, digest = test_history.equal, event.digest


def pinned(path, want):
    with event.checked_file(path) as f:
        raw = f.read()
    eq(digest(raw), want, path.name)
    return json.loads(raw)


def staged(wim, proof):
    names = [p for p in media['run']('wimlib-imagex', 'dir', wim, 1).stdout.decode().splitlines() if p.startswith('/')]
    table = {p.casefold():p for p in names}
    eq(len(table), len(names), 'unambiguous WIM paths')
    eq('/windows/system32/winevt/logs' in table, True, 'log directory exists')
    logs = sorted(p for p in names if p.casefold().endswith(('.evtx', '.etl')))
    eq(logs, [], 'no staged EVTX or ETL')
    def extract(name):
        return media['wim_file'](wim, table['/'+name.casefold()])
    def osfile(name):
        return extract('Windows/System32/'+name)
    build = pinned(HERE/'build.json', BUILD_SHA)
    exe = extract('MochaTriad/'+build['image'])
    eq((len(exe), digest(exe)), (build['bytes'], build['sha256']), 'the packed reader matches its native MAP')
    eq(proof['runtime_pins'][build['image']]['sha256'], digest(exe), 'menu pins this reader')
    packages = {}
    for ext in ('cat', 'inf', 'sys'):
        name = 'Drivers/Audio/MochaAud.'+ext
        raw = extract('MochaTriad/'+name)
        eq(digest(raw), proof['runtime_pins'][name]['sha256'], 'unchanged menu-pinned '+ext)
        packages[ext] = digest(raw)
    libs = ('AudioEndpointBuilder.dll', 'MMDevAPI.dll', 'msvcrt.dll', 'ntdll.dll', 'wevtsvc.dll', 'svchost.exe')
    providers = {}
    for name in libs:
        data = osfile(name)
        with pefile.PE(data=data, fast_load=True) as pe:
            eq((pe.FILE_HEADER.Machine, pe.OPTIONAL_HEADER.Magic), (0x1c4, 0x10b), 'ARMNT PE32 '+name)
        providers[name] = dict(sha256=digest(data), bytes=len(data))
    eq(providers['wevtsvc.dll']['sha256'], '4e7c1d750f76dc6ac07349e2e52f6e2e14d85297754798c864592b1a8ef7219e', 'event service library')
    eq(providers['svchost.exe']['sha256'], '3937fb3ad7602127e334186c716efb44efc7937ec484b6d6a9560c65eff0e960', 'service host')
    with event.hive(osfile('config/SYSTEM')) as sy, event.hive(osfile('config/SOFTWARE')) as sw:
        read = event.hive_value
        cs = 'ControlSet%03d' % read(sy, 'Select', 'Current')
        svc = cs + r'\Services\EventLog'
        ch = r'Microsoft\Windows\CurrentVersion\WINEVT\Channels\Microsoft-Windows-Audio/Operational'
        require_group = 'LocalServiceNetworkRestricted'
        config = {k:read(sy, svc, k) for k in ('ImagePath', 'Start', 'ServiceDll', 'ServiceMain')}
        group = read(sw, r'Microsoft\Windows NT\CurrentVersion\Svchost', require_group).decode('utf-16le').rstrip('\0').split('\0')
        eq((cs, config['Start'], config['ServiceDll'].casefold()), ('ControlSet001', 2, r'%systemroot%\system32\wevtsvc.dll'), 'selected event service')
        eq((' -k '+require_group.casefold()) in config['ImagePath'].casefold(), True, 'event service host group')
        eq(config['ServiceMain'], 'ServiceMain', 'event service entry')
        shared = sorted(n.casefold() for n in group if n.casefold() in ('audiosrv', 'eventlog'))
        eq(shared, ['audiosrv','eventlog'], 'registered service-host group members')
        owner, enabled, file_override = (read(sw, ch, k) for k in ('OwningPublisher','Enabled','File'))
        eq((owner.casefold(),enabled,file_override), ('{'+event.AUDIO+'}',1,None), 'configured audio channel')
    evidence = dict(sha256=WIM_SHA, index=media['wim_index'](wim), signed_audio_package=packages,
                    providers=providers, EventLog=config, selected_control_set=cs, relevant_group_members=shared,
                    channel_owner=owner, channel_enabled=enabled, channel_File_value=file_override,
                    staged_evtx_or_etl=logs, log_directory_present=True, reader_sha256=digest(exe))
    return evidence, exe, build


def reader_replay(exe, build, base):
    history = test_history.run(exe, build)
    eq(history, base['reader']['regressions'], 'all history controls on the packed program')
    snapshots = test_snapshot.run(exe, build)
    transcripts = {k:dict(rc=rc, stdout=out.decode('ascii'), sha256=digest(out))
                   for k,(rc,out) in test_process.transcripts(exe, build).items()}
    eq((len(history),len(transcripts),len(snapshots['snapshots']),len(snapshots['processes'])), (49,8,14,2), 'reader coverage')
    return dict(history=history, process=transcripts, native_snapshots=snapshots)


def measure():
    if not __debug__:
        raise RuntimeError('Assertions required; run without -O')
    proof = pinned(HOLD/'verification.json', MEDIA_SHA)
    base = pinned(HERE/'receipt.json', BASE_SHA)
    eq((proof['sha256'],proof['wim_sha256'],proof['reader_build_receipt_sha256']), (IMG_SHA,WIM_SHA,BUILD_SHA), 'parent release pins')
    with event.checked_file(IMAGE) as f:
        eq(hashlib.file_digest(f,'sha256').hexdigest(), IMG_SHA, 'whole final RAM image')
    with tempfile.TemporaryDirectory(prefix='mocha-austate-readback-') as d:
        wim = Path(d)/'verified.wim'
        media['copy_wim'](media['fat_volume'](IMAGE,proof['layout']['disk_offset']), wim)
        eq(media['sha'](wim), WIM_SHA, 'WIM from final image')
        packed, exe, build = staged(wim, proof)
    readers = reader_replay(exe,build,base)
    # The format harness uses separately pinned readbacks and its own ARM machine module paths.
    fmt = json.loads(subprocess.check_output([sys.executable, '-B', str(HERE/'format_return.py')]))
    expected_libs = ('AudioEndpointBuilder.dll', 'MMDevAPI.dll', 'msvcrt.dll', 'ntdll.dll')
    eq(fmt['libraries_sha256'], {n:packed['providers'][n]['sha256'] for n in expected_libs}, 'four format/manager libraries equal final media')
    eq([(r['image'],r['manager_call_count'],r['final_fixture_state']['raw']) for r in fmt['cases']],
       [('signed',1,'0x00000004'), ('candidate',0,'0x00000001'),
        ('guarded-candidate',0,'0x00000001'), ('guarded-candidate',1,'0x00000004')], 'four distinct format controls')
    eq([r['cache'] for r in fmt['cases'][2:]], ['empty','empty-readonly'], 'guarded cache rights compared')
    signed_pin = base['observed']['later_field']['member_sha256']['MochaAud.sys']
    eq(packed['signed_audio_package']['sys'], signed_pin, 'candidate carries the field signed program, not a repair')
    return dict(schema='mocha-15035-state-origin-packed-v1', image_sha256=IMG_SHA, media_receipt_sha256=MEDIA_SHA,
                baseline_receipt_sha256=BASE_SHA, staged=packed, linked_reader=readers, format_return=fmt,
                limits='Preboot configuration and synthetic API responses only. No physical state history, trusted repaired package, playback, or CPU/GPU measurement.')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    action = ap.add_mutually_exclusive_group(required=True)
    action.add_argument('--verify', action='store_true')
    action.add_argument('--record-new', action='store_true')
    args = ap.parse_args()
    observation = measure()
    raw = (json.dumps(observation, indent=2, sort_keys=True)+'\n').encode()
    if args.record_new:
        with RECEIPT.open('xb') as f:
            f.write(raw)
    else:
        eq(raw, RECEIPT.read_bytes(), 'independent final-image readback and replay')
    print('Packed AUSTATE: 49 history, 8 process, 14 snapshot, 2 full-process controls; format-return controls:',
          len(observation['format_return']['cases']), 'receipt SHA-256', digest(raw))


if __name__ == '__main__':
    main()
