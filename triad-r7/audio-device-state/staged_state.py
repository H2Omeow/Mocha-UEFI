#!/usr/bin/python3 -B
"""Compare the primary hives in the two transmitted WinRE images with their field readings."""
import argparse
import json
import os
from pathlib import Path
import runpy
import struct
import sys
from hashlib import sha256
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RESULT = HERE / 'staged-state.json'
PRIOR = 'f7fe36e20f0c1d78df93f21871711bce1d283599a14a17184a899df26e221650'
MEDIA = ROOT / 'windows-desktop/touch-pe/media.py'
MEDIA_PIN = 'ef30b9c824208b41121a5360088d66218ca0ba5e6d9bcc28bd3f612769f4d187'
DEPLOY_PIN = '02304a123865a2bfe5e0d5039f73499e84144bdffeeac40a7aa4c872dc47dd9b'
FIELD_PIN = 'c856b2cfc3aa65da49ad0aa9dabad60fba6d476dfb9163975e8a3f4b0aa55bdd'
AUDIO = r'Microsoft\Windows\CurrentVersion\MMDevices\Audio'


def need(ok, why):
    if not ok:
        raise ValueError(why)


def pinned(path, expected):
    raw = path.read_bytes()
    need(sha256(raw).hexdigest() == expected, 'Incorrect input: ' + str(path))
    return raw


def examine(hv, name):
    from deploy_media import hive_node, hive_value
    if name == 'SOFTWARE':
        version = hive_value(hv, r'Microsoft\Windows NT\CurrentVersion', 'CurrentBuild')
        need(version == '15035', 'Wrong Windows SOFTWARE hive')
        audio = hive_node(hv, AUDIO)
        need(audio, 'Missing audio parent; cannot establish absence of children')
        children = sorted(hv.node_name(k) for k in hv.node_children(audio))
        by_name = {k.casefold() for k in children}
        need(len(by_name) == len(children), 'Ambiguous audio key names')
        for child in ('RemoteCapture', 'RemoteRender', 'Capture', 'Render'):
            exists = bool(hive_node(hv, AUDIO + '\\' + child))
            need(exists == (child.casefold() in by_name), 'Enumeration/lookup disagree: ' + child)
            need(exists == child.startswith('Remote'), 'Unexpected staged audio key: ' + child)
        return dict(windows_build=version, audio_parent=AUDIO, audio_children=children,
                    local_render_key_present=False, local_capture_key_present=False)
    current = hive_value(hv, 'Select', 'Current')
    need(type(current) is int and 0 < current < 1000, 'Missing current control set')
    cs = f'ControlSet{current:03d}'
    keys = (r'Enum\ACPI\MOCH0002', r'Enum\SWD\MMDEVAPI', r'Services\MochaAud',
            r'Services\AudioEndpointBuilder', r'Services\Audiosrv')
    found = {k: bool(hive_node(hv, cs + '\\' + k)) for k in keys}
    need(list(found.values()) == [False, False, False, True, True], 'Unexpected staged device or service keys')
    return dict(selected_control_set=cs, key_present=found)


def hive_summary(raw, name, hivex_module):
    need(len(raw) >= 4096 and raw[:4] == b'regf', 'Invalid primary hive: ' + name)
    first, second = struct.unpack_from('<II', raw, 4)
    need(first == second, 'Primary hive sequence numbers differ: ' + name)
    with os.fdopen(os.memfd_create('staged-primary-' + name), 'w+b') as fd:
        fd.write(raw)
        fd.flush()
        hive = hivex_module().Hivex('/proc/self/fd/' + str(fd.fileno()), write=False)
        try:
            result = examine(hive, name)
        finally:
            del hive
    return dict(bytes=len(raw), sha256=sha256(raw).hexdigest(), header_sequences=[first, second], **result)


def audit_row(media, field, row):
    photo = field.record(row['photo_record'], row['photo_record_sha256'])
    detail = field.history(photo, row['history'] == 'QUERY_FAILED')
    session = photo['same_session']
    need(session['boot_receipt'] == row['boot'], 'Different field boot')
    boot = field.record(row['boot'], session['boot_receipt_sha256'])
    host = boot['host_image']
    audit = field.record(host['media_audit'], host['media_audit_sha256'])
    img = (field.TRIAD / host['path']).resolve()
    actual = media['sha'](img)
    need(actual == session['host_image_sha256'] == row['image_sha256'] == host['sha256'] == audit['sha256']
         and img.stat().st_size == host['bytes'] == audit['bytes'], 'Image does not match the field boot')
    with TemporaryDirectory(prefix='mocha-primary-hives-') as tmp:
        wim = Path(tmp) / 'boot.wim'
        media['copy_wim'](media['fat_volume'](img, audit['layout']['disk_offset']), wim)
        wim.chmod(0o400)
        wim_sha = media['sha'](wim)
        need(wim_sha == row['wim_sha256'] == audit.get('wim_sha256', audit.get('inherited_wim_sha256')),
             'Incorrect packed WIM')
        index = media['wim_index'](wim)
        hives = {}
        for name in ('SOFTWARE', 'SYSTEM'):
            raw = media['wim_file'](wim, 'Windows/System32/config/' + name)
            hives[name] = hive_summary(raw, name, media['hivex_module'])
        startup = {}
        for name, expected in [('startnet.cmd', '1b2b28bb133dccbba85b381926cb8474df6217c6740ee9ccea613ad45c6e89a3'),
                               ('winpeshl.ini', '276c513b44d0bd16d1edfae0bf33ab11ac1208201ca6d73b7e4a5c8490ebb085')]:
            raw = media['wim_file'](wim, 'Windows/System32/' + name)
            need(sha256(raw).hexdigest() == expected, 'Changed startup file: ' + name)
            startup[name] = dict(sha256=expected, lines=raw.decode('ascii').strip().splitlines())
        for name, expected in [(field.DRIVER, row['packaged_driver_sha256']), (field.READER, row['details_reader_sha256'])]:
            need(sha256(media['wim_file'](wim, 'MochaTriad/' + name)).hexdigest() == expected,
                 'Mismatched field program: ' + name)
    observed = detail['observed']
    return dict(photo=row['photo_record'], photo_sha256=row['photo_record_sha256'], host_start=boot['host_start'],
                image_sha256=actual, wim_sha256=wim_sha, image_index=index, primary_hives=hives,
                startup_files=startup, packaged_driver_sha256=row['packaged_driver_sha256'],
                field=dict(board=observed['board_instance'], public_state=observed['public_GetState'],
                           raw_state=observed['registry_DeviceState'], raw_type=detail['raw_type'],
                           history_events_scanned=observed['scanned'], playback=detail['playback_attempted_by_reader']))


def measure():
    prior = json.loads(pinned(HERE / 'receipt.json', PRIOR))
    pinned(HERE / 'field.py', FIELD_PIN)
    pinned(MEDIA, MEDIA_PIN)
    pinned(ROOT / 'windows-desktop/deploy_media.py', DEPLOY_PIN)
    import field
    media = runpy.run_path(str(MEDIA))
    rows = [audit_row(media, field, row) for row in prior['field_sessions']]
    need(len(rows) == len({r['image_sha256'] for r in rows}) == len({r['wim_sha256'] for r in rows}) == 2,
         'Expected distinct photographed images')
    need(rows[0]['primary_hives'] == rows[1]['primary_hives'], 'Staged primary hives differ')
    return dict(schema='mocha-speaker-primary-hives/1', prior_field_receipt_sha256=PRIOR, boots=rows,
                scope='Preboot primary hives only; no transaction logs replayed. Startup files are configuration, not a runtime trace. No evidence of the writer, HRESULT, transition time, activation or sound.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    report = (json.dumps(measure(), indent=2, sort_keys=True) + '\n').encode('ascii')
    if args.verify:
        need(report == RESULT.read_bytes(), 'Stored primary-hive evidence differs')
        print('Verified original WIMs, primary hives and both archived field observations.')
    else:
        sys.stdout.buffer.write(report)
