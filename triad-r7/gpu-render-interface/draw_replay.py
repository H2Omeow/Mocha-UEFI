"""Replay the linked inspect_display with independent CM, SetupAPI, KMT and COM fixtures."""
from collections import Counter
from struct import unpack
from uuid import UUID

from fixtures import LINK, LUID, Model, multi, wide
from test_arm import Machine, check, tile
from test_display import Graphics

ARRIVAL = UUID('1ca05180-a699-450a-9a0c-de4fbe3ddd89').bytes_le
VERIFIED = 'draw.verified=board_luid_and_16_pixels'
LIST_SIZE = 'CM_Get_Device_Interface_List_SizeW'
LIST_READ = 'CM_Get_Device_Interface_ListW'
KMT_OPEN = 'D3DKMTOpenAdapterFromDeviceName'
KMT_QUERY = 'D3DKMTQueryAdapterInfo'
KMT_CLOSE = 'D3DKMTCloseAdapter'
BADPTR = 0xbadf0000


class RenderModel(Model):
    def __init__(self, m, g, fault, phase, flags):
        super().__init__(m, g, 'bound')
        self.fault, self.phase, self.flags = fault, phase, flags
        self.kmt = []
        self.grants, self.live, self.attempts = set(), set(), []
        self.list_reads = Counter()
        self.published = 0
        self.list_data = None
        # A separate SetupAPI snapshot, never inferred from the CM list filter.
        self.owners = {1: {LINK: 71}, 2: {LINK: 71, LINK + '2': 71}}
        if fault == 'foreign-path':
            self.owners[phase][LINK] = 41
        elif fault == 'changed-devinst':
            self.owners[phase][LINK] = 72
        elif fault == 'missing-interface':
            del self.owners[phase][LINK]
        self.opened_path = None
        for name, argc, fn in ((LIST_SIZE, 4, self.interface_size), (LIST_READ, 5, self.interface_list),
                               (KMT_OPEN, 1, self.kmt_open), (KMT_QUERY, 1, self.kmt_query),
                               (KMT_CLOSE, 1, self.kmt_close), ('WriteFile', 5, self.write_file)):
            m.api(name, argc, fn)

    def id_size(self, out, kind, flags):
        after_readback = self.g.events[-1:] == ['removed_reason'] and not self.g.mapped
        self.case = self.fault if self.phase == (2 if after_readback else 1) else 'bound'
        if after_readback:
            self.expect(self.kmt == ['open1', 'query1', 'close1'] and not self.live and
                        self.g.draws == 1 and self.g.surfaces['staging'] == tile(16),
                        'second board check needs a complete first check and readback')
        else:
            self.expect(self.g.loads == ['dxgi.dll'] and not self.g.events, 'first check ran after D3D started')
        return super().id_size(out, kind, flags)

    def scope(self, guid, instance, flags):
        self.expect(self.m.read(guid, 16) == ARRIVAL and flags == 0 and
                    self.m.string(instance, True) == self.node.lower(),
                    'incorrect GUID, canonical board instance or present-only flags')

    def interface_size(self, out, guid, instance, flags):
        self.scope(guid, instance, flags)
        self.trace.append('size' + str(self.view))
        self.list_data = multi(self.path)
        if self.case == 'empty-list':
            self.list_data = bytes(2)
        elif self.case == 'two-paths':
            self.list_data = multi(self.path, self.path + '-second')
        elif self.case == 'duplicate-path':
            self.list_data = multi(self.path, self.path)
        elif self.case == 'missing-list-nul':
            self.list_data = wide(self.path + '\0')
        elif self.case == 'hidden-list-tail':
            self.list_data += multi('hidden')
        self.m.setword(out, 130 if self.case == 'list-cap' else len(self.list_data) // 2)
        return 0x33 if self.case == 'size-failed' else 0

    def interface_list(self, guid, instance, buf, cch, flags):
        self.scope(guid, instance, flags)
        self.expect(self.list_data is not None and len(self.list_data) == 2 * cch, 'bad interface list extent')
        self.list_reads[self.view] += 1
        self.trace.append('list' + str(self.view))
        if self.case == 'list-churn' or (self.case == 'retry-list' and self.list_reads[self.view] == 1):
            return 26  # CR_BUFFER_SMALL
        if self.case != 'unwritten-list':
            self.m.write(buf, self.list_data)
        return 0x33 if self.case == 'list-failed' else 0

    def open_interface(self, handle, path, flags, data):
        name = self.m.string(path, True)
        self.expect(self.trace[-1] == 'list' + str(self.view) and name == self.path,
                    'SetupAPI did not inspect the exact CM-listed path')
        self.expect(self.set_open and handle == 0xabcdef and flags == 0 and self.m.word(data) == 28,
                    'wrong interface lookup set or packet')
        self.trace.append('open' + str(self.view))
        if name not in self.owners[self.view]:
            self.last = 1168
            return 0
        self.opened_path, self.data = name, data
        self.m.write(data + 4, ARRIVAL)
        self.m.setword(data + 20, {'inactive': 0, 'removed-interface': 5}.get(self.case, 3))
        return 1

    def detail(self, handle, data, storage, cap, needed, owner):
        self.expect(self.set_open and handle == 0xabcdef and self.opened_path is not None and data == self.data and
                    self.m.word(owner) == 28 and self.m.word(storage) == 6 and cap == 260, 'wrong detail ABI or set')
        path = self.opened_path + ('_trailer' if self.case == 'path-prefix' else '')
        raw = wide(path.swapcase() + chr(0))
        self.expect(4 + len(raw) <= cap, 'fixture exceeded SetupAPI buffer')
        self.m.write(storage + 4, raw)
        self.m.setword(needed, 4 + len(raw))
        self.m.setword(owner + 20, self.owners[self.view][self.opened_path])
        self.trace.append('owner' + str(self.view))
        return 1

    def destroy(self, handle):
        result = super().destroy(handle)
        self.opened_path = None
        self.trace.append('destroy' + str(self.view))
        return result

    def ccd(self, packet):
        raise AssertionError('The render-interface path called DisplayConfigGetDeviceInfo')

    @property
    def token(self):
        return 0xf010d019 + self.view

    def kmt_open(self, packet):
        v = str(self.view)
        self.expect(self.trace[-2:] == ['owner' + v, 'destroy' + v] and not self.set_open and not self.live,
                    'opened before an independent active-owner lookup and set destruction')
        path, h, lo, hi = unpack('<4I', self.m.read(packet, 16))
        self.expect(self.m.string(path, True) == self.path and (h, lo, hi) == (0, 0, 0),
                    'wrong KMT device name or uninitialized open outputs')
        self.kmt.append('open' + v)
        h = 0 if self.case == 'zero-handle' else self.token
        lo, hi = LUID
        if self.case == 'low-luid':
            lo ^= 0x40000000
        elif self.case == 'high-luid':
            hi ^= 0x80000000
        elif self.case == 'zero-luid':
            lo = hi = 0
        self.m.setword(packet + 4, h)
        self.m.setword(packet + 8, lo)
        self.m.setword(packet + 12, hi)
        if self.case == 'open-path-changed':
            self.m.setword(packet, BADPTR)
        if self.case == 'failed-open':
            return 0xc0000001  # plausible outputs are not grants on a failed open
        if h:
            self.expect(h not in self.grants, 'duplicate grant in one view')
            self.grants.add(h)
            self.live.add(h)
        return 0

    def kmt_query(self, packet):
        h, kind, word, n = unpack('<4I', self.m.read(packet, 16))
        self.expect(h == self.token and h in self.live and self.kmt[-1] == 'open' + str(self.view) and
                    (kind, n) == (15, 4) and self.m.word(word) == 0, 'wrong ADAPTERTYPE query')
        self.kmt.append('query' + str(self.view))
        flags = {'software': 7, 'display-only': 2, 'unwritten-type': 0}.get(self.case, self.flags)
        if self.case != 'unwritten-type':
            self.m.setword(word, flags)
        if self.case == 'query-changed':
            self.m.setword(packet, h ^ 0xffffffff)
            self.m.setword(packet + 8, BADPTR)
        return 0x103 if self.case == 'failed-query' else 0

    def kmt_close(self, packet):
        h = self.m.word(packet)
        self.expect(h == self.token and h in self.live and h not in self.attempts,
                    'close of unissued, substituted or already attempted token')
        self.kmt.append('close' + str(self.view))
        self.attempts.append(h)
        if self.case != 'failed-close-retained':
            self.live.remove(h)
        return 0xc0000001 if self.case in ('failed-close-retained', 'failed-close-consumed') else 0

    def write_file(self, handle, buf, size, written, overlapped):
        if self.m.read(buf, size).startswith(b'draw.verified='):
            self.expect(self.m.read(buf, size) == (VERIFIED + '\r\n').encode() and
                        self.kmt == ['open1', 'query1', 'close1', 'open2', 'query2', 'close2'] and
                        not self.set_open and not self.live and self.g.events[-2:] == ['unmap', 'removed_reason'] and
                        self.g.surfaces['staging'] == tile(16), 'premature or invalid public draw claim')
            self.published += 1
        return self.m.write_file(handle, buf, size, written, overlapped)


def run(binary):
    """Accept the audited test_arm.Binary of the patched EXE. Return JSON-compatible evidence."""
    imports = {name for name, _ in binary.imports}
    check({LIST_SIZE, LIST_READ, KMT_OPEN, KMT_QUERY, KMT_CLOSE} <= imports and
          'DisplayConfigGetDeviceInfo' not in imports, 'incorrect interface witness imports')
    counts = Counter()
    counts.update(cases=0, successes=0, publications=0, early_refusals=0, late_refusals=0,
                  display_controls=0, draws=0, board_scans=0, list_reads=0, kmt_opens=0,
                  kmt_queries=0, grants=0, close_attempts=0)
    passed = []
    full = ('open', 'query', 'close')

    def trial(name, *, phase=0, fault='bound', flags=1, reason='', code=None, partial=(),
              graphics=None, marker='', rc=0, draws=0, controls_scans=0):
        m = Machine(binary)
        g = Graphics(m, graphics or name, check)
        model = RenderModel(m, g, fault, phase, flags)
        status = m.call('inspect_display', int(graphics != 'inventory'))
        ok = not reason and graphics is None
        refusal = bool(reason)
        late = refusal and phase == 2
        scans = (2 if ok or late else 1) if graphics is None else controls_scans
        if ok:
            wanted = [(1, full), (2, full)]
        elif refusal:
            wanted = ([(1, full)] if late else []) + [(phase, partial)]
        else:
            wanted = [(1, full)] if scans else []
        kmt = [event + str(view) for view, sequence in wanted for event in sequence]
        want_rc = (4 if late else 2) if refusal else rc
        observed = [line for line in m.lines if line.startswith('draw.verified=')]
        model.expect(status == want_rc and observed == ([VERIFIED] if ok else []) and model.published == int(ok),
                     f'{name}: rc={status}, reports={m.lines}')
        model.expect(model.scans == scans and model.kmt == kmt, f'{name}: unexpected guard sequence {model.kmt}')
        uncertain = {model.token} if refusal and fault == 'failed-close-retained' else set()
        model.expect(model.live == uncertain and set(model.attempts) == model.grants and
                     len(model.attempts) == len(model.grants), 'unexpected handle disposition')
        model.expect(not model.set_open and not g.loaded and not g.mapped and not any(g.refs.values()),
                     'leaked setup set, DLL, mapping or COM reference')
        model.expect(all('private' not in line.lower() for line in m.lines), 'logged a private interface or instance')
        model.expect(g.draws == (1 if ok or late else draws), 'unexpected draw count')
        if refusal:
            prefix = 'draw.board_refusal=' + reason + ' '
            model.expect(any(line.startswith(prefix) for line in m.lines), f'{name}: missing {prefix}, {m.lines}')
            if code is not None:
                model.expect(prefix + f'code=0x{code:08x}' in m.lines, f'{name}: wrong refusal code')
            if late:
                model.expect(any(line.startswith('draw.failure=board_recheck ') for line in m.lines) and
                             g.surfaces['staging'] == tile(16), 'late refusal did not gate verified readback')
            else:
                model.expect(g.loads == ['dxgi.dll'] and not g.events, 'D3D/compiler work before early refusal')
        elif graphics:
            model.expect(any(line.startswith(marker) for line in m.lines), f'{name}: missing {marker}, {m.lines}')
        if fault in ('list-churn', 'retry-list'):
            model.expect(model.list_reads[phase] == (3 if refusal else 2), 'unbounded or missing retry')
        counts.update(cases=1, successes=int(ok), publications=model.published,
                      early_refusals=int(refusal and not late), late_refusals=int(late),
                      display_controls=int(graphics is not None), draws=g.draws, board_scans=scans,
                      list_reads=sum(model.list_reads.values()), kmt_opens=sum(e.startswith('open') for e in kmt),
                      kmt_queries=sum(e.startswith('query') for e in kmt), grants=len(model.grants),
                      close_attempts=len(model.attempts))
        passed.append(name)

    trial('hardware-render-headless')
    trial('hardware-render-and-display', flags=3)
    trial('interface-list-grew-retry', phase=1, fault='retry-list')
    # Reuse the neighbor's independent ACPI, status and SetupAPI detail behaviors.
    for phase, when in ((1, 'before'), (2, 'after')):
        for fault, reason in (
                ('code-28', 'board_problem'), ('stopped', 'board_not_started'),
                ('foreign-path', 'foreign_interface_owner'), ('path-prefix', 'interface_path_mismatch'),
                ('inactive', 'interface_inactive'), ('removed-interface', 'interface_inactive'),
                ('missing-interface', 'interface_lookup'), ('destroy-failure', 'interface_cleanup'),
                ('empty-list', 'render_interface_not_unique'), ('two-paths', 'render_interface_not_unique'),
                ('duplicate-path', 'render_interface_not_unique'), ('missing-list-nul', 'render_interface_not_unique'),
                ('hidden-list-tail', 'render_interface_not_unique'), ('unwritten-list', 'render_interface_not_unique'),
                ('list-cap', 'render_list_bound'), ('size-failed', 'render_list_size'),
                ('list-failed', 'render_list_read'), ('list-churn', 'render_list_churn')):
            trial(f'{when}-{fault}', phase=phase, fault=fault, reason=reason, code=28 if fault == 'code-28' else None)
        for fault, code, trace in (
                ('failed-open', 2, ('open',)), ('zero-handle', 3, ('open',)),
                ('open-path-changed', 3, ('open', 'close')), ('zero-luid', 3, ('open', 'close')),
                ('low-luid', 4, ('open', 'close')), ('high-luid', 4, ('open', 'close')),
                ('failed-query', 5, full), ('query-changed', 6, full), ('display-only', 7, full),
                ('software', 7, full), ('unwritten-type', 7, full),
                ('failed-close-consumed', 8, full), ('failed-close-retained', 8, full)):
            trial(f'{when}-{fault}', phase=phase, fault=fault, reason='render_capability', code=code, partial=trace)
    for changed in ('changed-link', 'changed-instance', 'changed-devinst'):
        trial('after-' + changed, phase=2, fault=changed, reason='binding_changed')
    for case, rc, marker, scans, draws in (
            ('inventory', 0, 'dxgi.count=3 local_nvidia_count=1', 0, 0),
            ('two-local-nvidia', 2, 'draw.skipped=ambiguous_nvidia_adapters', 0, 0),
            ('remote-software-only', 2, 'draw.skipped=no_local_nvidia', 0, 0),
            ('mismatched-vendor', 4, 'draw.failure=adapter_mismatch ', 1, 0),
            ('mismatched-device', 4, 'draw.failure=adapter_mismatch ', 1, 0),
            ('mismatched-luid', 4, 'draw.failure=adapter_mismatch ', 1, 0),
            ('clear-only-readback', 4, 'draw.failure=pixel_mismatch ', 1, 1),
            ('corrupt-last-alpha', 4, 'draw.failure=pixel_mismatch ', 1, 1),
            ('device-removed', 4, 'draw.failure=device_removed ', 1, 1)):
        trial(case, graphics=case, marker=marker, rc=rc, controls_scans=scans, draws=draws)
    return {'counts': dict(counts), 'passed_cases': passed}
