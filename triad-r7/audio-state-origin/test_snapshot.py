#!/usr/bin/python3
"""Host-only replay of the linked ARMNT AUSTATE snapshot and process, not a field reading.

/usr/bin/python3 -B test_snapshot.py
COM, PnP, services, registry and an empty EventLog file are public API fixtures.
The endpoint GUID is synthetic. No Windows service, guest, registry or device is opened.
"""
import json
from collections import Counter
from pathlib import Path
import runpy
import struct
import sys
from uuid import UUID

from unicorn import UC_HOOK_CODE, UC_PROT_EXEC

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / 'audio-host-path-replay'))
try:
    from platform_fixture import BOARD, CLASS, INSTANCE, MEDIA, eq, order, wide
    from topology_fixture import Reader, slots
finally:
    sys.path.pop(0)
P = runpy.run_path(str(HERE / 'test_process.py'))
Process, Binary, ENDPOINT, R = (P[k] for k in ('Process', 'Binary', 'ENDPOINT', 'R'))
PIN = '06ea815aa9d08ef13cc4dcfffa37b98b4e1179525a60c39114f87384e91d6f87'
RENDER = r'SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render' + '\\' + ENDPOINT.split('.')[-1]
SOFTWARE_ENDPOINT = 'SWD\\MMDEVAPI\\' + ENDPOINT
FOREIGN = r'PCI\VEN_1234&DEV_5678\0'
NODES = {BOARD: 0x60, FOREIGN: 0x61, SOFTWARE_ENDPOINT: 0x62}
AUDIOENDPOINT = 'c166523c-fe0c-4a94-a586-f1a80cfbbf3e'
PARENT = ('4340a6c5-93fa-4706-972c-7b648008a5a7', 8)
SERVICES = ['AudioEndpointBuilder', 'Audiosrv']
SIZE = 444  # reader (4 DWORDs), WCHAR[200], public state, ap_result (6 DWORDs)


class Inputs(Reader):
    """Attach Reader's COM vtables and Platform's CM replies to the existing Process VM."""
    def __init__(self, guest, case, layouts):
        self.u, self.alloc, self.api, self.address = guest.u, guest.alloc, guest.api, guest.address
        self.case, self.layouts = case, layouts
        self.live_heap, self.live_strings = set(), set()
        self.objs, self.refs, self.states = {}, Counter(), []
        self.com_initialized, self.board_checks = False, 0
        for name, argc, fn in (
            ('CoInitializeEx', 2, self.co_init), ('CoUninitialize', 0, self.co_done),
            ('CoCreateInstance', 5, self.create), ('CoTaskMemFree', 1, self.co_free), ('PropVariantClear', 1, self.clear),
            ('GetProcessHeap', 0, lambda: 0x45), ('HeapAlloc', 3, self.heap_alloc), ('HeapFree', 3, self.heap_free),
            ('lstrlenW', 1, lambda p: len(self.ws(p))), ('lstrcpynW', 3, self.wcopy),
            ('_wcsnicmp', 3, lambda a,b,n: order(self.ws(a)[:n].lower(), self.ws(b)[:n].lower())),
            ('lstrcmpiW', 2, lambda a,b: order(self.ws(a).lower(), self.ws(b).lower())),
            ('CM_Get_Device_ID_List_SizeW', 3, self.board_size), ('CM_Get_Device_ID_ListW', 4, self.board_list),
            ('CM_Locate_DevNodeW', 3, self.locate), ('CM_Get_Device_IDW', 4, self.device_id),
            ('CM_Get_DevNode_Registry_PropertyW', 6, self.cm_reg), ('CM_Get_DevNode_PropertyW', 6, self.cm_prop),
            ('CM_Get_DevNode_Status', 4, self.cm_status)):
            self.api(name, argc, fn)

    def cm_status(self, st, problem, dev, flags):
        rc = super().cm_status(st, problem, dev, flags)
        if self.case == 'pnp-problem':
            self.setword(st, 0x400); self.setword(problem, 10)  # DN_HAS_PROBLEM, not started
        return rc

    def locate(self, out, p, flags):
        ident = self.ws(p)
        if ident == BOARD:
            return super().locate(out, p, flags)
        eq(flags, 1, 'CM_LOCATE_DEVNODE_PHANTOM')
        self.setword(out, NODES[ident]); return 0

    def device_id(self, dev, p, n, flags):
        if dev == NODES[BOARD]:
            return super().device_id(dev, p, n, flags)
        eq((n, flags), (200, 0), 'canonical ID lookup')
        ident, = [s for s, d in NODES.items() if d == dev]
        self.write(p, wide(ident)); return 0

    def cm_prop(self, dev, key, typ, buf, size, flags):
        if dev == NODES[BOARD]:
            return super().cm_prop(dev, key, typ, buf, size, flags)
        eq(flags, 0, 'CM lookup flags')
        if self.key(key) == PARENT:
            eq(dev, NODES[SOFTWARE_ENDPOINT], 'direct PnP parent only')
            parent = FOREIGN if self.case == 'conflicting-owners' else BOARD
            return self.prop_reply(typ, buf, size, 0x12, wide(parent))
        eq(self.key(key), CLASS, 'CM class key')
        cls = {NODES[SOFTWARE_ENDPOINT]: AUDIOENDPOINT, NODES[FOREIGN]: MEDIA}[dev]
        return self.prop_reply(typ, buf, size, 0x0d, UUID(cls).bytes_le)

    def handler(self, iface, who, name):
        def put(out, value): self.setword(out, value); return 0
        if (iface, who, name) == ('IMMDevice', 'endpoint', 'GetId'):
            ident = ENDPOINT.replace('{0.0.0.', '{0.0.1.') if self.case == 'non-render-id' else ENDPOINT
            return lambda out: put(out, self.ws_alloc(ident))
        if (iface, name) == ('IMMDeviceCollection', 'GetCount') and self.case == 'multiple-render':
            return lambda out: put(out, 2)
        if (iface, name) == ('IDeviceTopology', 'GetConnectorCount') and self.case in ('parent-only', 'ambiguous-topology'):
            return lambda out: put(out, 2)
        if (iface, name) == ('IPropertyStore', 'GetValue'):
            ident = None
            if who == 'endpoint' and self.case in ('parent-only', 'conflicting-owners'):
                ident = SOFTWARE_ENDPOINT
            if who == 'Topology' and self.case == 'foreign-topology':
                ident = FOREIGN
            if ident:
                def value(key, variant):
                    eq(self.key(key), INSTANCE, 'device instance ID only')
                    self.write(variant, struct.pack('<H6xI4x', 31, self.ws_alloc(ident))); return 0
                return value
        return super().handler(iface, who, name)


class NativeProcess(Process):
    def __init__(self, binary, case, layouts):
        super().__init__(binary, 'empty')  # ae_history receives zero synthetic events
        self.scenario, self.linked, self.row_inputs = case, [], []
        self.row_pc, self.phase = None, None
        self.services, self.raw_calls = [], []
        self.inputs = Inputs(self, case, layouts)
        self.api('RegOpenKeyExW', 5, self.open_key); self.api('RegQueryValueExW', 6, self.query_value)
        self.api('RegCloseKey', 1, self.close_key)
        for name in ('board_id', 'eo_scan', 'ae_history'):
            pc = binary.symbols[name]
            self.u.hook_add(UC_HOOK_CODE, self.enter, name, begin=pc, end=pc)

    def snapshot(self, u, pc, size, unused):
        # Replace Process's synthetic hook with an observer; never write the
        # output or registers, redirect PC, or stop the emulation here.
        dst = u.reg_read(R[0]); eq(self.read(dst, SIZE), bytes(SIZE), 'zeroed snapshot input')
        self.snapshot_addrs.append(dst); self.linked.append('snapshot'); self.phase = 'snapshot'

    def enter(self, u, pc, size, name):
        self.linked.append(name)
        if name == 'ae_history': self.phase = 'history'
        if name == 'eo_scan':
            # The eighth pointer in eo_api is ops.row. Observe the linked
            # callback; do not assign its address or synthesize its input.
            target = self.word(u.reg_read(R[0]) + 7*4)
            if self.row_pc is None:
                eq(bool(target & 1 and any(a <= target-1 < a+n and prot & UC_PROT_EXEC
                   for a,n,prot in self.b.sections)), True, 'Thumb row callback in linked PE')
                self.row_pc = target - 1
                u.hook_add(UC_HOOK_CODE, self.capture, begin=self.row_pc, end=self.row_pc)
            eq(target, self.row_pc | 1, 'same linked capture_row')

    def capture(self, u, pc, size, unused):
        eq(u.reg_read(R[0]), self.snapshot_addrs[-1], 'row destination is this snapshot')
        row = u.reg_read(R[1]); self.linked.append('capture_row')
        self.row_inputs.append((['unknown','board','foreign'][self.word(row+12)], self.string(self.word(row+16))))

    def open_scm(self, host, database, access):
        if self.phase == 'history': return super().open_scm(host, database, access)
        eq((self.phase, host, database, access), ('snapshot', 0, 0, 1), 'audio SC_MANAGER_CONNECT only')
        return self.handle('scm')

    def open_service(self, scm, name, access):
        if self.phase == 'history': return super().open_service(scm, name, access)
        svc = self.string(name, True)
        eq((self.live[scm][0], svc in SERVICES, access), ('scm', True, 4), 'audio SERVICE_QUERY_STATUS only')
        return self.handle('service', svc)

    def service_status(self, svc, out):
        if self.phase == 'history': return super().service_status(svc, out)
        kind, name = self.live[svc]; eq(kind, 'service', 'open audio service')
        self.services.append(name)
        state = 1 if name == 'Audiosrv' and self.scenario == 'service-stopped' else 4
        self.write(out, struct.pack('<7I', 0x20, state, 0, 0, 0, 0, 0)); return 1

    def open_key(self, hive, path, opts, access, out):
        if self.phase is None: return self.open_minint(hive, path, opts, access, out)
        eq((hive, self.string(path, True), opts, access), (0x80000002, RENDER, 0, 1), 'only exact HKLM render GUID, KEY_QUERY_VALUE')
        self.raw_calls.append('open')
        if self.scenario == 'raw-open-denied': return 5
        self.setword(out, self.handle('render')); return 0

    def query_value(self, h, name, reserved, typ, buf, size):
        eq((self.live[h][0], self.string(name, True), reserved, bool(typ and size)),
           ('render', 'DeviceState', 0, True), 'only typed DeviceState queries')
        self.raw_calls.append('data' if buf else 'metadata')
        if buf:
            eq((self.word(typ), self.word(size)), (4, 4), 'read only after DWORD/4 metadata')
            if self.scenario == 'raw-read-denied': return 5
            raw = 0x20000004 if self.scenario == 'process-raw-changed' and len(self.snapshot_addrs) == 2 else 4
            self.setword(buf, raw)
        elif self.scenario == 'raw-missing':
            return 2
        self.setword(typ, 3 if self.scenario == 'raw-wrong-type' else 4)
        self.setword(size, 8 if self.scenario == 'raw-wrong-size' else 4); return 0

    def close_key(self, h):
        if self.live[h][0] == 'minint': return self.close_minint(h)
        self.close(h, ('render',)); self.raw_calls.append('close'); return 0

    def resources(self):
        i = self.inputs
        eq((self.live, i.live_heap, i.live_strings, any(i.refs.values()), i.com_initialized),
           ({}, set(), set(), False, False), 'all handles, heap, COM references and strings released')


# rc, row owner/basis (None: no row), ap_result (None: no render-key open).
OK = (7, 0, 4, 4, 4, 4)
BOARD_ROW = ('board', 'TOPOLOGY')
CASES = {
    'verified-topology-state4': (20, BOARD_ROW, OK),
    'pnp-problem': (22, None, None), 'service-stopped': (21, None, None), 'multiple-render': (21, None, None),
    'ambiguous-topology': (21, ('unknown', 'NO_VERIFIED_ADAPTER'), None),
    'parent-only': (22, ('board', 'PNP_PARENT'), None), 'foreign-topology': (22, ('foreign', 'TOPOLOGY'), None),
    'conflicting-owners': (21, ('unknown', 'CONFLICT'), None), 'non-render-id': (22, BOARD_ROW, None),
    'raw-open-denied': (20, BOARD_ROW, (1, 5, 0, 0, 0,0)), 'raw-missing': (20, BOARD_ROW, (2, 2, 0, 0, 0, 0)),
    'raw-wrong-type': (20, BOARD_ROW, (3, 0, 3, 4, 0, 0)), 'raw-wrong-size': (20, BOARD_ROW, (4, 0, 4, 8, 0, 0)),
    'raw-read-denied': (20, BOARD_ROW, (5, 5, 4, 4, 0, 0)),
}
CHAIN = ['snapshot', 'board_id', 'eo_scan', 'capture_row']
RAW_STEPS = ['open', 'metadata', 'data', 'close']


def direct(binary, layouts, case):
    rc, row, ap = CASES[case]
    m = NativeProcess(binary, case, layouts)
    fence = b'\xa7' * 4
    storage = m.alloc(4 + SIZE + 4, fence + bytes(SIZE) + fence); dst = storage + 4
    got = m.call('snapshot', dst)
    eq((got, m.read(storage, 4), m.read(dst+SIZE, 4)), (rc, fence, fence), 'native rc and output bounds')
    eq(m.linked, CHAIN if row else CHAIN[:-1], 'native call coverage')
    eq(m.row_inputs, [row] if row else [], 'owner and basis decided by eo_scan')
    eq((m.inputs.board_checks, m.services, m.inputs.states), (1, [] if case == 'pnp-problem' else SERVICES,
       [4] if row else []), 'board guard, services and public state')
    state, *raw = struct.unpack('<7I', m.read(dst+416, 28))
    ident = m.string(dst+16, True)
    eq((ident, state, tuple(raw)), (ENDPOINT if ap else '', 4 if ap or case == 'non-render-id' else 0,
        ap or (0,)*6), 'entire native ID, public state, raw status/code/type/size/value/mapping')
    steps = [] if not ap else ['open'] if ap[0] == 1 else ['open','metadata','close'] if ap[0] in (2,3,4) else RAW_STEPS
    eq(m.raw_calls, steps, 'exact render-key open and metadata/data call sequence')
    m.resources()
    return dict(case=case, rc=got, native_calls=m.linked, capture_rows=m.row_inputs, queried_services=m.services,
                render_registry_calls=m.raw_calls, public_reads=m.inputs.states, retained_endpoint=ident or None,
                registry=None if ap is None else dict(status=raw[0], win32=raw[1], type=raw[2], bytes=raw[3],
                    raw=raw[4] if raw[0]==7 else None, mapped=raw[5] if raw[0]==7 else None))


def process(binary, layouts, case):
    m = NativeProcess(binary, case, layouts)
    rc, stdout = m.run()  # Process: linked entry, worker, bounded join, stdout and exit
    eq(m.linked, CHAIN + ['ae_history'] + CHAIN, 'two native snapshots bracket native history filtering')
    eq((len(m.snapshot_addrs), abs(m.snapshot_addrs[1] - m.snapshot_addrs[0]) >= SIZE), (2, True), 'independent worker snapshots')
    eq((m.inputs.board_checks, m.services, m.inputs.states, m.row_inputs, m.raw_calls),
       (2, SERVICES*2, [4,4], [BOARD_ROW]*2, RAW_STEPS*2), 'both snapshot input paths')
    eq((m.file_checks, m.status_checks, m.queries, m.cursor), (1,1,1,0), 'fixed RAM file, EventLog and empty synthetic query')
    board = [r'  target.instance=ACPI\MOCH0002\0', '  target.version=0.2.0.0', 'target.cfgret=0 flags=0x00000008 problem=0']
    if case == 'process-stable-empty':
        expected = board + ['  board_render_id='+ENDPOINT, 'public_GetState=0x00000004', 'registry_DeviceState=0x00000004'] + board + [
            'event65=SCANNED scanned=0 matched=0 shown=0 (newest first)', 'AUSTATE SNAPSHOT_ONLY rc=20']
        want = 20
    else:
        expected = ['Board endpoint or state changed or could not be rechecked. History discarded.', 'AUSTATE REFUSED rc=22']
        want = 22
    eq((m.worker_rc, rc, stdout), (want, want, ('\r\n'.join(expected)+'\r\n').encode('ascii')), 'exact native process transcript')
    eq(m.platform, ['arch','version','MiniNT','directory','drive'], 'passed native RAM guard')
    m.resources()
    return dict(case=case, rc=rc, native_calls=m.linked, capture_rows=m.row_inputs,
                render_registry_calls=m.raw_calls, event_query_count=m.queries, synthetic_records_read=m.cursor,
                stdout_lines=stdout.decode('ascii').splitlines())


def run(raw_exe, info):
    """Check the pinned PE and return JSON-serializable observations or raise."""
    eq(info, json.loads((HERE/'build.json').read_bytes()), 'canonical sibling MAP/receipt')
    binary = Binary(raw_exe, info); eq(binary.sha, PIN, 'pinned AUSTATE.EXE')
    eq(binary.symbols['mainCRTStartup']|1, binary.base+int(info['entry'],0), 'native process entry')
    layouts = slots()
    results = {'reader_sha256': binary.sha, 'boundary': 'ARMNT reader instructions; synthetic user-mode API replies only, no hardware or field history.',
               'snapshots': [], 'processes': []}
    for key, cases, replay in [('snapshots', CASES, direct), ('processes', ('process-stable-empty','process-raw-changed'), process)]:
        for case in cases:
            try:
                results[key].append(replay(binary, layouts, case))
            except Exception as exc:
                raise AssertionError(f'{case}: {exc}') from exc
    return results


if __name__ == '__main__':
    info = json.loads((HERE/'build.json').read_bytes())
    print(json.dumps(run((HERE/info['image']).read_bytes(), info), indent=2))
