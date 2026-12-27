#!/usr/bin/python3
"""Run the linked ARMNT channel reader and its process boundaries against synthetic APIs.

/usr/bin/python3 -B test_channel.py [build.json]
"""
import argparse
from dataclasses import replace
import json
from pathlib import Path, PureWindowsPath
import runpy
import struct


HERE = Path(__file__).resolve().parent
P = runpy.run_path(str(HERE.parent / 'audio-state-origin' / 'test_process.py'))
H = P['H']
Binary, HistoryMachine, Process = H['Binary'], H['HistoryMachine'], P['Process']
Row, equal, wide = H['Row'], H['equal'], H['wide']
LOG, CHANNEL, QUERY, ENDPOINT = (H[k] for k in ('LOG', 'CHANNEL', 'QUERY', 'ENDPOINT'))
COMPLETE, QUERY_FAILED, RENDER_FAILED, NEXT_FAILED, INVALID_RECORD, LIMIT = range(6)
SERVICE_UNAVAILABLE = H['SERVICE_UNAVAILABLE']
DIRECTORY, REGULAR, DEVICE, REPARSE = 0x10, 0x20, 0x40, 0x400
SOURCE = 'source=LOCAL_CHANNEL Audio/Operational'
RUNNING = 'EventLog service state=4'
ENABLED = 'channel_enabled=1'
PRESENT, ABSENT = 'channel_file=PRESENT', 'channel_file=ABSENT win32=2'


def probes(path=LOG, leaf=REGULAR):
    """Expected ordered attribute reads on a known absolute path. Negative replies are Win32 errors."""
    target = PureWindowsPath(path)
    parents = [(str(p), DIRECTORY) for p in reversed(target.parents) if p != PureWindowsPath('X:/')]
    return parents + [(str(target), leaf)]


class ChannelAPI:
    """Only the source-specific callbacks differ from the released history and process fixtures."""
    def __init__(self, *args, path=LOG, enabled=1, enabled_fault='', path_fault='',
                 expected_reads=None, query_error=0, **kwargs):
        super().__init__(*args, **kwargs)
        self.path, self.enabled = path, enabled
        self.enabled_fault, self.path_fault = enabled_fault, path_fault
        self.expected_reads = probes() if expected_reads is None else expected_reads
        self.query_error = query_error
        self.scm_calls, self.config_opens, self.properties = 0, 0, []
        self.api('EvtOpenChannelConfig', 3, self.open_config)
        self.api('EvtGetChannelConfigProperty', 6, self.config_property)

    def open_scm(self, host, database, access):
        equal((host, database, access), (0, 0, 1), 'local SC_MANAGER_CONNECT only')
        equal((self.scm_calls, self.config_opens, self.file_checks, self.queries), (0, 0, 0, 0), 'SCM first')
        self.scm_calls += 1
        return self.error(5) if self.fail == 'scm' else self.handle('scm')

    def open_config(self, session, channel, flags):
        equal((session, self.string(channel, True), flags), (0, CHANNEL, 0), 'local named channel, zero flags')
        equal((self.status_checks, self.service_state, self.fail == 'status', self.live, self.config_opens),
              (1, 4, False, {}, 0), 'read configuration only after a running EventLog status')
        self.config_opens += 1
        return self.error(15007) if self.fail == 'config' else self.handle('config')

    def config_property(self, config, prop, flags, size, out, used):
        equal((self.live.get(config), flags, size, out % 8), (('config', None), 0, 1024, 0),
              'open configuration, zero flags, aligned bounded property buffer')
        self.properties.append(prop)
        equal(self.properties, [0, 9][:len(self.properties)], 'only Enabled then LogFilePath, once each')
        fault = self.enabled_fault if prop == 0 else self.path_fault
        if fault in ('error', 'insufficient'):
            self.setword(used, size + 64 if fault == 'insufficient' else 0)
            return self.error(122 if fault == 'insufficient' else 5)

        typ = 13 if prop == 0 else 1
        payload = b'' if prop == 0 else wide(self.path)
        # Only the low DWORD holds the ARM32 BOOL or pointer. Count applies to arrays.
        value = self.enabled if prop == 0 else out + 16
        count = 17 if fault == 'unused-fields' else 0
        if fault == 'unused-fields':
            value |= 0x81828384 << 32
        if fault == 'bad-type':
            typ = 8
        elif fault == 'array':
            typ |= 0x80
        elif fault == 'reserved-flag':
            typ |= 0x100
        elif fault == 'null':
            value = 0
        elif fault == 'before-buffer':
            value = out - 2
        elif fault == 'inside-header':
            value = out + 8
        elif fault == 'unaligned':
            value += 1
        elif fault == 'end-of-used':
            value = out + 16 + len(payload)
        elif fault == 'end-of-buffer':
            value = out + size
        elif fault == 'unterminated':
            payload = payload[:-2]
        elif fault == 'half-terminator':
            payload = payload[:-1]
        data = struct.pack('<QII', value, count, typ) + payload
        equal(len(data) <= size, True, 'property fixture fits native buffer')
        self.write(out, data)
        self.setword(used, 15 if fault == 'short' else size + 1 if fault == 'oversize' else len(data))
        return 7  # BOOL success can be any nonzero value.

    def close_event(self, handle):
        if self.live.get(handle) == ('config', None):
            return self.close(handle, ('config',))
        return super().close_event(handle)

    def file_attributes(self, path):
        equal((self.live, self.properties, self.queries), ({}, [0, 9], 0),
              'release configuration before probing its backing path')
        if self.file_checks >= len(self.expected_reads):
            raise AssertionError('unexpected path access: ' + self.string(path, True))
        expected, reply = self.expected_reads[self.file_checks]
        equal(self.string(path, True).casefold(), expected.casefold(), 'exact ordered RAM path probe')
        self.file_checks += 1
        if reply < 0:
            self.error(-reply)
            return 0xffffffff
        return reply

    def query(self, session, path, xpath, flags):
        equal((session, self.string(path, True), self.string(xpath, True), flags), (0, CHANNEL, QUERY, 0x201),
              'local exact ID65/v0 channel query in reverse order')
        equal((self.live, self.properties, self.file_checks, self.queries), ({}, [0, 9], len(self.expected_reads), 0),
              'checked backing and closed configuration before the only query')
        self.queries += 1
        return self.error(self.query_error) if self.query_error else self.handle('log')


class ChannelHistory(ChannelAPI, HistoryMachine):
    pass


class ChannelProcess(ChannelAPI, Process):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.api('QueryDosDeviceW', 3, self.dos_device)
        self.api('_wcsnicmp', 3, self.device_prefix)

    def snapshot(self, u, pc, size, unused):
        super().snapshot(u, pc, size, unused)
        if len(self.snapshot_addrs) == 2:
            if self.case == 'changed_public':
                self.setword(self.snapshot_addrs[1] + 416, 1)  # public_state in the second snapshot
            elif self.case == 'postcheck_failed':
                u.reg_write(P['R'][0], 22)

    def drive_type(self, path):
        if self.case != 'nonram':
            return super().drive_type(path)
        equal(self.string(path, True), 'X:\\', 'fallback checks X:')
        self.platform.append('drive')
        return 3  # DRIVE_FIXED

    def dos_device(self, name, out, capacity):
        equal((self.case, self.string(name, True), capacity), ('nonram', 'X:', 512), 'local drive mapping')
        path = r'\Device\HarddiskVolume2'
        self.platform.append('dos-device')
        self.write(out, wide(path) + b'\0\0')
        return len(path) + 2

    def device_prefix(self, left, right, size):
        equal((self.string(left, True), self.string(right, True), size),
              (r'\Device\HarddiskVolume2', r'\Device\Ramdisk', 15), 'RAM-device prefix comparison')
        return -1


def run(raw_exe, info):
    binary = Binary(raw_exe, info)
    cases = []
    match = Row()
    foreign = replace(match, endpoint=ENDPOINT[:-2] + '0}')

    def case(name, rows=(), *, rc=COMPLETE, counts=(0, 0, 0), shown=(), reads=None, queries=1,
             enabled_line=ENABLED, detail=(), **args):
        try:
            m = ChannelHistory(binary, rows, expected_reads=reads, **args)
            target = wide(ENDPOINT)
            device = m.alloc(len(target), target)
            fence = b'\xa5' * 4
            out = m.alloc(20, fence * 5)
            equal(m.call('ae_history', device, out + 4), rc, 'native history result')
            equal(m.read(out, 20), fence + struct.pack('<3I', *counts) + fence, 'counts and their bounds')
            equal(m.read(device, len(target)), target, 'caller identity unchanged')
            equal(m.live, {}, 'all configuration, SCM, result, context and event handles closed')
            service_failed = rc == SERVICE_UNAVAILABLE
            config_open = not service_failed and m.fail != 'config'
            equal((m.scm_calls, m.status_checks, m.config_opens, m.properties, m.file_checks, m.queries),
                  (1, int(m.fail not in ('scm', 'service')), int(not service_failed), [0, 9] if config_open else [],
                   len(m.expected_reads), queries), 'exact source access')
            if rc in (COMPLETE, LIMIT):
                equal(m.cursor, len(rows) if rc == COMPLETE else 129, 'events fetched including lookahead')
            lines = [SOURCE]
            if not service_failed:
                lines.append(RUNNING)
            if config_open:
                lines.append(enabled_line)
            if queries:
                lines.append(ABSENT if m.expected_reads[-1][1] == -2 else PRESENT)
            lines.extend(row.line() for row in shown)
            equal(m.report(), lines + list(detail), 'native report, order, and bounded rows')
        except Exception as exc:
            raise AssertionError(f'{name}: {exc}') from exc
        cases.append(name)

    case('valid-empty-query')
    case('missing-physical-file-valid-empty-query', reads=probes(leaf=-2))
    case('missing-physical-file-readable-row', [match], counts=(1, 1, 1), shown=[match], reads=probes(leaf=-2))
    case('missing-file-is-not-a-query-result', rc=QUERY_FAILED, query_error=2,
         reads=probes(leaf=-2), detail=['EvtQuery Audio/Operational error=2'])
    case('query-denied', rc=QUERY_FAILED, query_error=5, detail=['EvtQuery Audio/Operational error=5'])
    case('disabled-with-retained-row', [match], enabled=0, counts=(1, 1, 1), shown=[match],
         enabled_line='channel_enabled=0')
    case('boolean-uses-all-four-bytes', enabled=0x100)
    case('negative-boolean-is-true', enabled=0xffffffff)
    case('scalar-unused-fields', enabled=0, enabled_fault='unused-fields', path_fault='unused-fields',
         enabled_line='channel_enabled=0')

    for fail, diagnostic in (('scm', 'EventLog SCM query error=5'), ('service', 'EventLog status query error=1060'),
                             ('status', 'EventLog status query error=5')):
        case('failed-' + fail, rc=SERVICE_UNAVAILABLE, fail=fail, reads=[], queries=0, detail=[diagnostic])
    for state in (1, 2, 7):
        case('nonrunning-state-' + str(state), rc=SERVICE_UNAVAILABLE, service_state=state, reads=[], queries=0,
             detail=[f'EventLog service state={state}'])
    case('absent-channel-config', fail='config', rc=QUERY_FAILED, reads=[], queries=0,
         detail=['EvtOpenChannelConfig error=15007'])
    for fault in ('error', 'insufficient', 'short', 'oversize', 'bad-type', 'array', 'reserved-flag'):
        reason = {'error': 'error=5', 'insufficient': 'error=122'}.get(fault, 'invalid')
        case('enabled-' + fault + '-still-reads', [match], counts=(1, 1, 1), shown=[match], enabled_fault=fault,
             enabled_line='channel_property=0 ' + reason)
        case('path-property-' + fault, path_fault=fault, rc=QUERY_FAILED, reads=[], queries=0,
             detail=['channel_property=9 ' + reason])
    for fault in ('null', 'inside-header', 'unaligned', 'before-buffer', 'end-of-used', 'end-of-buffer',
                  'unterminated', 'half-terminator'):
        case('path-payload-' + fault, path_fault=fault, rc=QUERY_FAILED, reads=[], queries=0,
             detail=['channel_backing=UNVERIFIED'])

    tail = LOG[len(r'X:\Windows'):]
    case('expanded-SystemRoot', path='%sYsTeMrOoT%' + tail)
    case('expanded-WinDir', path='%WinDir%' + tail)
    alternate = r'X:\Trace\Alternate.EvTx'
    case('configured-path-different-from-conventional-file', path=alternate, reads=probes(alternate))
    long_dir = 'a' * 120
    max_path = 'X:\\' + long_dir + '\\' + 'b' * 130 + '.evtx'
    equal(len(max_path), 259, 'valid MAX_PATH fixture')
    case('last-ordinary-MAX_PATH', path=max_path, reads=probes(max_path))
    invalid_paths = {
        'empty': '', 'relative': r'Logs\Audio.evtx', 'drive-relative': 'X:Audio.evtx', 'other-drive': r'C:\a.evtx',
        'root-relative': r'\Windows\a.evtx', 'UNC': r'\\server\share\a.evtx', 'device': r'\\.\X:\a.evtx',
        'extended': r'\\?\X:\a.evtx', 'dot': r'X:\safe\.\a.evtx', 'parent': r'X:\safe\..\a.evtx',
        'ADS': r'X:\safe\a:other.evtx', 'nested-drive': r'X:\safe\C:\a.evtx', 'slash': 'X:/safe/a.evtx',
        'wildcard': r'X:\safe\*.evtx', 'unresolved-variable': r'%TMP%\a.evtx',
        'second-variable': r'%SystemRoot%\%TEMP%\a.evtx', 'no-root-separator': r'%WinDir%foo\a.evtx',
        'trailing-space': r'X:\safe \a.evtx', 'trailing-dot': r'X:\safe.\a.evtx', 'empty-component': r'X:\safe\\a.evtx',
        'reserved-leaf': r'X:\safe\NUL.evtx', 'reserved-parent': r'X:\safe\CoN.txt\a.evtx',
        'superscript-device': r'X:\safe\LPT².evtx', 'not-evtx': r'X:\safe\audio.etl', 'over-MAX_PATH': max_path[:-5] + 'x.evtx',
    }
    for name, path in invalid_paths.items():
        case('reject-path-' + name, path=path, rc=QUERY_FAILED, reads=[], queries=0, detail=['channel_backing=UNVERIFIED'])

    for where in ('parent', 'file'):
        replies = (-2, -3, -5, REGULAR, DIRECTORY | REPARSE, DIRECTORY | DEVICE) if where == 'parent' else (
            -3, -5, DIRECTORY, REGULAR | REPARSE, REGULAR | DEVICE)
        for reply in replies:
            reads = probes()[:-2] if where == 'parent' else probes()
            reads[-1] = (reads[-1][0], reply)
            reason = f'error={-reply}' if reply < 0 else f'invalid=0x{reply:08x}'
            case(f'{where}-attributes-{reply}', reads=reads, queries=0, rc=QUERY_FAILED,
                 detail=[f'channel_{where}_attributes ' + reason])

    older = replace(match, number=0x1fedcba09, timestamp=0x019cf7b8de75a403, state=1)
    case('filter-render-id-flow-and-order', [match, foreign, replace(match, flow=1), older],
         counts=(4, 2, 2), shown=[match, older])
    for name in ('user', 'system'):
        case(name + '-context-denied', fail=name + '-context', rc=QUERY_FAILED,
             detail=['EvtCreateRenderContext ' + name + ' error=5'])
        case(name + '-render-corruption', [replace(match, fault=name + '-failure')], rc=RENDER_FAILED,
             counts=(1, 0, 0), detail=['EvtRender error=122 bytes=16448'])
    for fault in ('array-id', 'unterminated-id', 'user-oversize', 'provider-guid', 'channel', 'version', 'time-type'):
        case('invalid-row-' + fault, [match, replace(match, fault=fault)], rc=INVALID_RECORD,
             counts=(2, 1, 1), shown=[match])
    for fault in ('next-null', 'next-count'):
        case(fault, [match], fail=fault, rc=INVALID_RECORD)
    case('timeout-is-not-empty', end_error=1460, rc=NEXT_FAILED, detail=['EvtNext error=1460'])
    case('cursor-denied-after-row', [match], counts=(1, 1, 1), shown=[match], end_error=5,
         rc=NEXT_FAILED, detail=['EvtNext error=5'])
    batch = [replace(match, number=match.number-i, timestamp=match.timestamp-37*i) for i in range(17)]
    case('exact-128-then-exhausted-16-shown', batch + [foreign]*111, counts=(128, 17, 16), shown=batch[:16])
    case('129th-row-only-probes-scan-limit', [foreign]*128 + [match], rc=LIMIT, counts=(128, 0, 0))
    return cases


def transcripts(raw_exe, info):
    binary = Binary(raw_exe, info)
    equal(binary.symbols['mainCRTStartup'] | 1, binary.base + int(info['entry'], 0), 'linked startup')
    prefix = ['  board_render_id=' + ENDPOINT, 'public_GetState=0x00000004', 'registry_DeviceState=0x00000004', SOURCE]
    row = Row().line()
    empty = ' scanned=0 matched=0 shown=0 (newest first)'
    matched = 'event65=SCANNED scanned=1 matched=1 shown=1 (newest first)'
    change = ['Board endpoint or state changed or could not be rechecked. History discarded.']
    platform_refusal = ['Expected X: RAM WinPE ARM32 15035.']
    scenarios = {
        'matched': (20, prefix + [RUNNING, ENABLED, PRESENT, row, matched], {}),
        'empty': (20, prefix + [RUNNING, ENABLED, PRESENT, 'event65=SCANNED'+empty], {}),
        'missing_evtx': (20, prefix + [RUNNING, ENABLED, ABSENT, 'event65=SCANNED'+empty], {'expected_reads': probes(leaf=-2)}),
        'absent_match': (20, prefix + [RUNNING, ENABLED, ABSENT, row, matched], {'expected_reads': probes(leaf=-2)}),
        'missing_query': (21, prefix + [RUNNING, ENABLED, ABSENT, 'EvtQuery Audio/Operational error=2', 'event65=QUERY_FAILED'+empty],
                          {'expected_reads': probes(leaf=-2), 'query_error': 2}),
        'unsafe_backing': (21, prefix + [RUNNING, ENABLED, 'channel_backing=UNVERIFIED', 'event65=QUERY_FAILED'+empty],
                           {'path': r'C:\private-name.evtx', 'expected_reads': []}),
        'changed_endpoint': (22, change, {}), 'changed_raw': (22, change, {}),
        'changed_public': (22, change, {}), 'postcheck_failed': (22, change, {}),
        'guard_refused': (22, platform_refusal, {'expected_reads': []}),
        'nonram': (22, platform_refusal, {'expected_reads': []}),
        'timeout': (23, ['20 s timeout; history discarded.'], {}),
        'launch_failure': (21, ['Worker unavailable; no history.'], {'expected_reads': []}),
    }
    names = {20: 'SNAPSHOT_ONLY', 21: 'INCOMPLETE', 22: 'REFUSED', 23: 'TIMEOUT'}
    results = {}
    for name, (rc, lines, args) in scenarios.items():
        try:
            m = ChannelProcess(binary, name, **args)
            observed = m.run()
            expected = ('\r\n'.join(lines + [f'AUSTATE {names[rc]} rc={rc}']) + '\r\n').encode('ascii')
            equal(observed, (rc, expected), 'exact CRLF stdout and exit')
            absent = name in ('guard_refused', 'nonram', 'launch_failure')
            equal((m.config_opens, m.file_checks, m.queries), (int(not absent), len(m.expected_reads),
                  int(not absent and name != 'unsafe_backing')), 'channel and backing access across process boundary')
            equal(len(m.snapshot_addrs), 0 if absent else 1 if name == 'timeout' else 2, 'snapshot boundaries')
            if name in ('timeout', 'changed_endpoint', 'changed_raw', 'changed_public', 'postcheck_failed'):
                for line in (SOURCE, RUNNING, ENABLED, PRESENT, row):
                    equal(line in m.pending_report, True, 'channel data collected before native discard')
            results[name] = observed
        except Exception as exc:
            raise AssertionError(f'{name}: {exc}') from exc
    return results


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('build', nargs='?', type=Path, default=HERE / 'build.json')
    receipt = ap.parse_args().build
    info = json.loads(receipt.read_bytes())
    exe = receipt.with_name(info['image']).read_bytes()
    cases = run(exe, info)
    outputs = transcripts(exe, info)
    print(json.dumps(dict(exe_sha256=info['sha256'], history_cases=cases,
                          process_exit={name: rc for name, (rc, _) in outputs.items()}), indent=2))
