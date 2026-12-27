#!/usr/bin/python3
"""Run the MAP-located ae_history in the linked ARMNT PE; all inputs are synthetic.

/usr/bin/python3 -B test_history.py [build.json]
No Windows log, service, registry, device, or image is opened.  The actual Thumb
filter, enumeration, cleanup, and report formatting call sites execute in Unicorn.
"""
import argparse
from dataclasses import dataclass, replace
import json
from pathlib import Path
import runpy
import struct
from uuid import UUID


FIXTURE = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'cpu-gpu-check/test_arm.py'))
Binary, Machine = FIXTURE['Binary'], FIXTURE['Machine']

COMPLETE, QUERY_FAILED, RENDER_FAILED, NEXT_FAILED, INVALID_RECORD, LIMIT, FILE_UNAVAILABLE, SERVICE_UNAVAILABLE = range(8)
LOG = r'X:\Windows\System32\winevt\Logs\Microsoft-Windows-Audio%4Operational.evtx'
PROVIDER = 'Microsoft-Windows-Audio'
GUID = UUID('ae4bd3be-f36f-45b6-8d21-bdd6fb832853').bytes_le
CHANNEL = PROVIDER + '/Operational'
QUERY = "*[System[Provider[@Name='Microsoft-Windows-Audio'] and EventID=65 and Version=0]]"
ENDPOINT = '{0.0.0.00000000}.{12345678-89ab-4cde-8123-456789abcdef}'
NO_MORE_ITEMS, RUNNING = 259, 4


def equal(actual, expected, what):
    if actual != expected:
        raise AssertionError(f'{what}: expected {expected!r}, got {actual!r}')


def wide(s):
    return (s + '\0').encode('utf-16le')


@dataclass(frozen=True)
class Row:
    endpoint: str = ENDPOINT
    flow: int = 0
    state: int = 0x00000004
    number: int = 0x0000000289abcdef
    timestamp: int = 0x01dae3f4a17328cb
    fault: str = ''
    device_name: str = 'Shared speakers'

    def line(self):
        return f'record=0x{self.number:016x} UTC_FILETIME=0x{self.timestamp:016x} NewState=0x{self.state:08x}'


def render_buffer(row, context, base, capacity):
    """An ARM32 EVT_VARIANT is a u64 union, DWORD Count, DWORD Type (16 bytes).

    Pointer payloads follow the variants at addresses inside the guest buffer.
    Return the bytes separately from used/count so bad metadata tests stay bounded.
    """
    user = context == 'user'
    count = 4 if user else 18  # EvtSystemPropertyIdEND
    data = bytearray(16 * count)
    fault = row.fault

    def put(slot, typ, value):
        struct.pack_into('<QII', data, 16 * slot, value, 0, typ)

    def payload(raw, align=2):
        data.extend(bytes(-len(data) % align))
        address = base + len(data)
        data.extend(raw)
        return address

    if user:
        # Same friendly name even for foreign endpoints: it cannot stand in for DeviceId.
        put(0, 2 if fault == 'name-type' else 1, payload(wide(row.device_name)))
        raw = wide(row.endpoint)
        at = payload(raw[:-2] if fault == 'unterminated-id' else raw)
        if fault == 'id-outside':
            at = base + capacity
        elif fault == 'id-unaligned':
            at += 1
        put(1, 0x81 if fault == 'array-id' else 1, at)
        put(2, 7 if fault == 'flow-type' else 8, row.flow)
        put(3, 7 if fault == 'state-type' else 8, row.state)
    else:
        put(0, 1, payload(wide(PROVIDER + ('X' if fault == 'provider' else ''))))
        put(2, 6, 61 if fault == 'event-id' else 65)
        put(8, 10 if fault == 'time-type' else 17, row.timestamp)
        put(9, 8 if fault == 'number-type' else 10, row.number)
        put(14, 1, payload(wide(PROVIDER + '/PlaybackManager' if fault == 'channel' else CHANNEL)))
        put(17, 4, 1 if fault == 'version' else 0)
        guid = GUID[:-1] + bytes([GUID[-1] ^ 1]) if fault == 'provider-guid' else GUID
        at = payload(guid, 4)
        put(1, 15, at + 8 if fault == 'short-guid' else at)

    if len(data) > capacity:
        raise AssertionError('EVT_VARIANT fixture exceeds guest buffer')
    used = len(data)
    if fault == context + '-count':
        count -= 1
    elif fault == context + '-short':
        used = 16 * count - 1
    elif fault == context + '-oversize':
        used = capacity + 1
    return data, used, count


class HistoryMachine(Machine):
    def __init__(self, binary, rows, *, attributes=0x20, service_state=RUNNING, fail='', end_error=NO_MORE_ITEMS):
        super().__init__(binary)
        self.rows, self.attributes, self.service_state = rows, attributes, service_state
        self.fail, self.end_error, self.last_error = fail, end_error, 0
        self.live, self.serial = {}, 0x80
        self.cursor, self.file_checks, self.status_checks, self.queries = 0, 0, 0, 0
        self.report_start = None
        # Disable unrelated fixture defaults. Dispatch rejects every unmodeled import.
        self.funcs.clear()
        for name, n, fn in (
                ('_vsnprintf', 4, self.format), ('memcmp', 3, self.memcmp), ('memset', 3, self.memset),
                ('GetLastError', 0, lambda: self.last_error), ('GetFileAttributesW', 1, self.file_attributes),
                ('OpenSCManagerW', 3, self.open_scm), ('OpenServiceW', 3, self.open_service),
                ('QueryServiceStatus', 2, self.service_status), ('CloseServiceHandle', 1, self.close_service),
                ('EvtQuery', 4, self.query), ('EvtCreateRenderContext', 3, self.context),
                ('EvtNext', 6, self.next_event), ('EvtRender', 7, self.render_event), ('EvtClose', 1, self.close_event)):
            self.api(name, n, fn)

    def format(self, dst, size, fmt, va):
        if self.report_start is None:
            self.report_start = dst
        return super().format(dst, size, fmt, va)

    def report(self):
        if self.report_start is None:
            return []
        data = self.string(self.report_start)
        equal(data[-2:], '\r\n', 'real note() terminated its report line')
        return data[:-2].split('\r\n')

    def memcmp(self, p, q, n):
        if n > 16384:
            raise AssertionError('unbounded memcmp')
        a, b = self.read(p, n), self.read(q, n)
        return (a > b) - (a < b)

    def error(self, code=5):
        self.last_error = code
        return 0

    def handle(self, kind, index=None):
        self.serial += 1
        self.live[self.serial] = (kind, index)
        return self.serial

    def close(self, h, kinds):
        entry = self.live.get(h)
        if entry is None or entry[0] not in kinds:
            raise AssertionError(f'wrong/double close: handle={h:#x}, live={entry}, expected {kinds}')
        del self.live[h]
        return 1

    def close_service(self, h):
        return self.close(h, ('scm', 'service'))

    def close_event(self, h):
        return self.close(h, ('log', 'user', 'system', 'event'))

    def file_attributes(self, path):
        equal(self.string(path, True), LOG, 'file attributes on fixed RAM file')
        self.file_checks += 1
        if self.attributes == 0xffffffff:
            self.error(2)
        return self.attributes

    def open_scm(self, host, database, access):
        equal((host, database, access), (0, 0, 1), 'local SC_MANAGER_CONNECT only')
        equal((self.file_checks, self.attributes & 0x450), (1, 0), 'regular file before SCM')
        return self.error() if self.fail == 'scm' else self.handle('scm')

    def open_service(self, scm, name, access):
        equal((self.live[scm][0], self.string(name, True), access), ('scm', 'EventLog', 4), 'SERVICE_QUERY_STATUS only')
        return self.error(1060) if self.fail == 'service' else self.handle('service')

    def service_status(self, svc, status):
        equal(self.live[svc][0], 'service', 'query an open EventLog handle')
        self.status_checks += 1
        if self.fail == 'status':
            return self.error()
        self.write(status, struct.pack('<7I', 0x20, self.service_state, 1, 0, 0, 0, 0))
        return 1

    def query(self, session, path, xpath, flags):
        equal((self.file_checks, self.status_checks, self.service_state, self.fail == 'status'),
              (1, 1, RUNNING, False), 'passed preflight before EvtQuery')
        equal((session, self.string(path, True), self.string(xpath, True), flags),
              (0, LOG, QUERY, 0x202), 'local fixed ID65/v0 file query, reverse and not channel/live')
        self.queries += 1
        return self.error(15001) if self.fail == 'query' else self.handle('log')

    def context(self, count, paths, flags):
        equal((count, paths), (0, 0), 'built-in render context')
        kind = {1: 'system', 2: 'user'}[flags]
        return self.error() if self.fail == kind + '-context' else self.handle(kind)

    def next_event(self, log, length, out, timeout, flags, returned):
        equal((self.live[log][0], length, timeout, flags), ('log', 1, 1000, 0), 'bounded single event fetch')
        if self.cursor == len(self.rows):
            self.setword(out, 0)
            self.setword(returned, 0)
            return self.error(self.end_error)
        index = self.cursor
        self.cursor += 1
        self.setword(out, 0 if self.fail == 'next-null' else self.handle('event', index))
        self.setword(returned, 0 if self.fail == 'next-count' else 1)
        return 1

    def render_event(self, ctx, event, flags, capacity, out, used, count):
        kind, _ = self.live[ctx]
        etype, index = self.live[event]
        equal((kind in ('user', 'system'), etype, flags), (True, 'event', 0), 'render typed values on open handles')
        if index >= 128 or not 0 < capacity <= 16384 or out % 8:
            raise AssertionError('out-of-bounds event index, buffer size, or alignment')
        row = self.rows[index]
        if row.fault == kind + '-failure':
            self.setword(used, capacity + 64)
            self.setword(count, 0)
            return self.error(122)  # ERROR_INSUFFICIENT_BUFFER
        data, reported, properties = render_buffer(row, kind, out, capacity)
        self.write(out, data)
        self.setword(used, reported)
        self.setword(count, properties)
        return 1


def run(raw_exe, info):
    """Return the stable list of passed cases, or raise on the first discrepancy."""
    binary = Binary(raw_exe, info)  # validates machine, section/RVA, size, and the paired hashes
    cases = []

    def case(name, rows=(), rc=COMPLETE, counts=(0, 0, 0), shown=(), diagnostic=None, **args):
        try:
            m = HistoryMachine(binary, rows, **args)
            target = wide(ENDPOINT)
            device = m.alloc(len(target), target)
            fence = b'\xa5' * 4
            out = m.alloc(20, fence * 5)
            equal(m.call('ae_history', device, out + 4), rc, 'return code')
            equal(m.read(out, 20), fence + struct.pack('<3I', *counts) + fence, 'counts and output bounds')
            equal(m.read(device, len(target)), target, 'caller identity unchanged')
            equal(m.live, {}, 'all service, query, render context, and event handles closed')
            equal((m.file_checks, m.queries), (1, int(rc not in (FILE_UNAVAILABLE, SERVICE_UNAVAILABLE))),
                  'file check and query counts')
            if rc in (COMPLETE, LIMIT):
                equal(m.cursor, len(rows) if rc == COMPLETE else 129, 'events fetched including lookahead')
            lines = m.report()
            records = [line for line in lines if any(tag in line for tag in ('record=', 'UTC_FILETIME=', 'NewState='))]
            equal(records, [row.line() for row in shown], 'printed record identity, UTC time, state, order, and cap')
            if diagnostic is not None:
                equal(any(diagnostic in line for line in lines), True, 'failure detail: ' + diagnostic)
        except Exception as exc:
            raise AssertionError(f'{name}: {exc}') from exc
        cases.append(name)

    match = Row()
    older = replace(match, number=0x1fedcba09, timestamp=0x019cf7b8de75a403, state=1)
    foreign = replace(match, endpoint=ENDPOINT[:-2] + '0}')
    capture = replace(match, flow=1)
    case('empty-log')
    case('matched-64-bit-record-and-utc', [match], counts=(1, 1, 1), shown=[match])
    case('foreign-id-final-nibble', [foreign], counts=(1, 0, 0))
    case('longer-id-with-matching-prefix', [replace(match, endpoint=ENDPOINT + 'x')], counts=(1, 0, 0))
    case('capture-even-with-target-id', [capture], counts=(1, 0, 0))
    case('interleaved-render-rows-newest-first', [match, foreign, capture, older], counts=(4, 2, 2), shown=[match, older])

    for name, attrs in (('missing', 0xffffffff), ('directory', 0x10), ('reparse', 0x420), ('device', 0x40)):
        case('file-' + name + '-no-event-query', rc=FILE_UNAVAILABLE, attributes=attrs)
    for name in ('scm', 'service', 'status'):
        case('guard-' + name + '-failed-no-event-query', rc=SERVICE_UNAVAILABLE, fail=name)
    for name, state in (('stopped', 1), ('starting', 2), ('paused', 7)):
        case('service-' + name + '-no-event-query', rc=SERVICE_UNAVAILABLE, service_state=state)
    for name in ('query', 'user-context', 'system-context'):
        case(name + '-failed', rc=QUERY_FAILED, fail=name, diagnostic='error=')
    case('next-failed-after-one-row', [match], NEXT_FAILED, (1, 1, 1), [match], end_error=1460, diagnostic='1460')
    for name in ('next-null', 'next-count'):
        case(name + '-malformed', [match], INVALID_RECORD, fail=name)
    for ctx in ('user', 'system'):
        case(ctx + '-render-failed', [replace(match, fault=ctx+'-failure')], RENDER_FAILED, (1, 0, 0), diagnostic='122')
    for fault in ('name-type', 'array-id', 'flow-type', 'state-type', 'id-outside', 'id-unaligned', 'unterminated-id',
                  'user-count', 'user-short', 'user-oversize', 'system-count', 'system-short', 'system-oversize',
                  'provider', 'provider-guid', 'short-guid', 'channel', 'event-id', 'version', 'time-type', 'number-type'):
        case('invalid-' + fault, [replace(match, fault=fault)], INVALID_RECORD, (1, 0, 0))
    case('invalid-after-valid', [match, replace(match, fault='version')], INVALID_RECORD, (2, 1, 1), [match])

    # Each visible row has its own record/time/state. Only the 16 newest may be published.
    batch = [replace(match, number=match.number-i, timestamp=match.timestamp-37*i, state=(1, 4, 8)[i % 3])
             for i in range(17)]
    case('sixteen-visible-of-seventeen-matches', batch, counts=(17, 17, 16), shown=batch[:16])
    exact = batch + [foreign] * (128-len(batch))
    case('exactly-128-then-eof', exact, counts=(128, 17, 16), shown=batch[:16])
    # The 129th handle is only a probe: do not render it, and do close it.
    case('129th-not-rendered-even-if-only-match', [foreign]*128 + [match, older], LIMIT, (128, 0, 0))
    return cases


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('build', nargs='?', type=Path, default=Path(__file__).with_name('build.json'))
    args = ap.parse_args()
    info = json.loads(args.build.read_bytes())
    cases = run(args.build.with_name('AUSTATE.EXE').read_bytes(), info)
    print(json.dumps(dict(exe_sha256=info['sha256'], case_count=len(cases), cases=cases), indent=2))
