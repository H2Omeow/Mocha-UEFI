#!/usr/bin/python3
"""Replay the packed channel reader from its process entry through the Details 8 capture."""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import test_channel as channel

HERE = Path(__file__).resolve().parent
TRIAD, ROOT = HERE.parent, HERE.parents[1]
SNAP = runpy.run_path(str(TRIAD / 'audio-state-origin/test_snapshot.py'))
FIELD = ROOT / 'build/windows-triad-r7/ram-passive-audio-channel-1'
IMAGE = FIELD / 'mocha-triad-passive-audio-channel-1.img'
READER = 'cb5b67f07d323a8384b13b87e037c2d094105c1fef1b46f9569fbdca22a2b3ce'
BUILD = '430ec601ebf8951af9139c0cf92d64033c5f4c58061f241ec91c0b40227e825f'
PARENT = '3eefe8e6a428d170bb2ad2c4df307fd993be7b22662f1fd1c31b03f42930970b'
WIM = '7b0ca63fdc05a3a7f91bb403c755189a7085f9fd543aa84a05da69e5010241a9'
MEDIA_RECEIPT = 'a909d61af26f6d7542b4df78ec7f02614e49580e38caa40d1783d9d5ee2574f6'
MENU = '7be4019c13761a0c2940874c4a4d1ab82f2da42400df0a24e6d0af71b4a202c0'
WEVTAPI = '07312104f4c2e238fcda8530a1bcc5327004392caaa64e1a9d83922813773b04'
STOCK_SYS = '69cf582bc674a4eb300e8fc21f48067aa5fb93f8efed364f787e62a17f78d07d'
eq = channel.equal


def digest(data):
    return hashlib.sha256(data).hexdigest()


class BoardChannel(channel.ChannelAPI, SNAP['NativeProcess']):
    def open_scm(self, host, database, access):
        if self.phase == 'history':
            return channel.ChannelAPI.open_scm(self, host, database, access)
        return SNAP['NativeProcess'].open_scm(self, host, database, access)


def board_process(binary, layouts, case):
    changed = case == 'raw-changed'
    stopped = case == 'eventlog-stopped'
    query_error = 2 if case == 'channel-error-2' else 0
    reads = [] if stopped else channel.probes(leaf=-2)
    machine = BoardChannel(binary, 'process-raw-changed' if changed else 'process-stable-empty', layouts,
                           query_error=query_error, expected_reads=reads)
    machine.service_state = 1 if stopped else 4
    machine.rows = [] if case == 'empty' else [channel.Row()]
    rc, stdout = machine.run()
    eq(machine.linked, SNAP['CHAIN'] + ['ae_history'] + SNAP['CHAIN'], 'both native board and history paths')
    eq((len(machine.snapshot_addrs), machine.platform), (2, ['arch', 'version', 'MiniNT', 'directory', 'drive']),
       'two snapshots after passing the native RAM guard')
    eq((machine.inputs.board_checks, machine.services, machine.inputs.states, machine.row_inputs, machine.raw_calls),
       (2, SNAP['SERVICES'] * 2, [4, 4], [SNAP['BOARD_ROW']] * 2, SNAP['RAW_STEPS'] * 2), 'board and registry twice')
    fetched = int(not stopped and not query_error and bool(machine.rows))
    eq((machine.scm_calls, machine.status_checks, machine.config_opens, machine.properties, machine.file_checks,
        machine.queries, machine.cursor), (1, 1, int(not stopped), [] if stopped else [0, 9], len(reads),
        int(not stopped), fetched), 'service, channel, backing path and event cursor')
    machine.resources()
    board = [r'  target.instance=ACPI\MOCH0002\0', '  target.version=0.2.0.0', 'target.cfgret=0 flags=0x00000008 problem=0']
    header = board + ['  board_render_id=' + channel.ENDPOINT, 'public_GetState=0x00000004',
                      'registry_DeviceState=0x00000004', channel.SOURCE]
    normal = [channel.RUNNING, channel.ENABLED, channel.ABSENT]
    empty_counts = ' scanned=0 matched=0 shown=0 (newest first)'
    incomplete = 'AUSTATE INCOMPLETE rc=21'
    scanned = 'AUSTATE SNAPSHOT_ONLY rc=20'
    outputs = {
        'eventlog-stopped': (21, header + ['EventLog service state=1'] + board +
                             ['event65=EVENTLOG_UNAVAILABLE' + empty_counts, incomplete]),
        'channel-error-2': (21, header + normal + ['EvtQuery Audio/Operational error=2'] + board +
                            ['event65=QUERY_FAILED' + empty_counts, incomplete]),
        'empty': (20, header + normal + board + ['event65=SCANNED' + empty_counts, scanned]),
        'matched': (20, header + normal + [channel.Row().line()] + board +
                    ['event65=SCANNED scanned=1 matched=1 shown=1 (newest first)', scanned]),
        'raw-changed': (22, ['Board endpoint or state changed or could not be rechecked. History discarded.',
                             'AUSTATE REFUSED rc=22']),
    }
    want, lines = outputs[case]
    eq((machine.worker_rc, rc, stdout), (want, want, ('\r\n'.join(lines) + '\r\n').encode('ascii')), 'native receipt')
    return rc, stdout


def capture(work, rows):
    field = TRIAD / 'audio-state-field'
    sys.path.insert(0, str(field))
    try:
        fixture = runpy.run_path(str(field / 'test_field.py'))
    finally:
        sys.path.remove(str(field))
    source = fixture['overlay'].stage(work / 'tree')
    # The staged sources produce the same Details 8 capture logic as the new menu.
    with contextlib.redirect_stdout(sys.stderr):
        fixture['capture'](work, source, False)
    for rc, stdout in rows.values():
        for observed, outcome in [(rc, 'ok'), (21 if rc == 20 else 20, 'STOP stage=report_transcript')]:
            subprocess.run([work / 'capture', 'base', str(observed), '1', outcome], check=True, input=stdout,
                           stdout=subprocess.DEVNULL)
    return len(rows)*2


def readback(expected, work):
    media = runpy.run_path(str(ROOT / 'windows-desktop/touch-pe/media.py'))
    with IMAGE.open('rb') as f:
        eq(hashlib.file_digest(f, 'sha256').hexdigest(), expected, 'whole published RAM candidate')
    receipt = (FIELD / 'verification.json').read_bytes()
    eq(digest(receipt), MEDIA_RECEIPT, 'independent media receipt')
    proof = json.loads(receipt)
    eq((proof['image'], proof['sha256'], proof['source_image_sha256'], proof['reader_build_receipt_sha256']),
       (IMAGE.name, expected, PARENT, BUILD), 'photographed parent and candidate identity')
    wim = work / 'readback.wim'
    media['copy_wim'](media['fat_volume'](IMAGE, proof['layout']['disk_offset']), wim)
    eq((media['sha'](wim), proof['wim_sha256'], proof['layout']['disk_offset']), (WIM, WIM, 968704), 'packed WIM and offset')
    def app(name):
        return media['wim_file'](wim, '/MochaTriad/' + name)
    raw, menu = app('AUSTATE.EXE'), app('TRIAD.EXE')
    eq((digest(raw), proof['runtime_pins']['AUSTATE.EXE']['sha256'], digest(menu), menu.count(READER.encode() + b'\0')),
       (READER, READER, proof['programs']['TRIAD.EXE']['sha256'], 1), 'extracted group-pinned reader and launcher')
    eq(digest(menu), MENU, 'reviewed launcher')
    eq(digest(app('Drivers/Audio/MochaAud.sys')), STOCK_SYS, 'stock audio driver from the same WIM')
    api = media['wim_file'](wim, '/Windows/System32/wevtapi.dll')
    eq(digest(api), WEVTAPI, 'field EventLog API provider')
    return raw, dict(image_sha256=expected, wim_sha256=WIM, launcher_sha256=MENU,
                     audio_sys_sha256=STOCK_SYS, wevtapi_sha256=WEVTAPI)


def main():
    if not __debug__:
        raise RuntimeError('Run the replay with assertions enabled')
    ap = argparse.ArgumentParser(description=__doc__)
    modes = ap.add_mutually_exclusive_group(required=True)
    modes.add_argument('--reader-only', action='store_true')
    modes.add_argument('--image-sha256', metavar='SHA256')
    args = ap.parse_args()
    receipt = (HERE / 'build.json').read_bytes()
    eq(digest(receipt), BUILD, 'reviewed reader receipt')
    info = json.loads(receipt)
    with tempfile.TemporaryDirectory(prefix='mocha-channel-replay-') as tmp:
        work = Path(tmp)
        raw, packed = readback(args.image_sha256, work) if args.image_sha256 else ((HERE / 'AUSTATE.EXE').read_bytes(), None)
        eq(digest(raw), READER, 'reviewed reader')
        histories = channel.run(raw, info)
        processes = channel.transcripts(raw, info)
        binary, layouts = channel.Binary(raw, info), SNAP['slots']()
        snapshots = [SNAP['direct'](binary, layouts, case) for case in SNAP['CASES']]
        board_cases = ('eventlog-stopped', 'channel-error-2', 'empty', 'matched', 'raw-changed')
        full = {case: board_process(binary, layouts, case) for case in board_cases}
        all_rows = processes | {'board-' + name: row for name, row in full.items()}
        capture_count = capture(work, all_rows)
    report = dict(packed=packed, reader_sha256=READER, history_cases=len(histories), process_cases=len(processes),
                  native_board_snapshots=len(snapshots), launcher_transcript_cases=capture_count,
                  full_native_board_cases={k: dict(rc=rc, stdout=stdout.decode('ascii').splitlines())
                                           for k, (rc,stdout) in full.items()},
                  evidence='Host ARMNT execution with synthetic Windows services, endpoints and retained events.')
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
