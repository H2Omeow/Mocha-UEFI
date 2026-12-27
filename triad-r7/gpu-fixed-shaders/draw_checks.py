"""Paired, offline Thumb-2 inspect_display replays. No Windows runtime or GPU.

run() takes the two audited test_arm.Binary objects and the *independently
validated* VS/PS DXBC bytes from the builder, not bytes extracted from the PE
under test. The rasterizer is a model of just those two shaders, not a DXBC
interpreter. A D3D refusal is distinct from a mismatch in the test oracle.
"""
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import unpack_from
import sys
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
HELPERS = (ROOT / 'cpu-gpu-check', ROOT / 'triad-r7/gpu-identity', ROOT / 'triad-r7/gpu-render-interface')
with patch.object(sys, 'path', [*map(str, HELPERS), *sys.path]), patch.object(sys, 'dont_write_bytecode', True):
    import draw_replay as board
    from test_arm import Machine, UC_PROT_READ, check, tile
    from test_display import E_FAIL, Graphics, MODULES, REMOVED

DXGI, D3D, COMPILER = 'dxgi.dll', 'd3d11.dll', 'd3dcompiler_47.dll'
CREATE = {'vs': 'CreateVertexShader', 'ps': 'CreatePixelShader'}
READBACK = ['create_target', 'create_staging', 'clear_blue', 'draw_3_vertices', 'copy', 'map_read', 'unmap',
            'removed_reason']


class ShaderMismatch(AssertionError):
    """A different bytecode argument reached COM, not a driver returning E_FAIL."""


def _static_bytes(m, stage, ptr, n, expected):
    # Compare length before the guest read. The diagnostic promises *embedded*
    # immutable bytes, not a compiler blob, pointer into a stack, or an overlay.
    if n != len(expected):
        raise ShaderMismatch(f'{CREATE[stage]}: size {n}, expected {len(expected)}')
    if not any(start <= ptr and ptr + n <= start + size and prot == UC_PROT_READ
               for start, size, prot in m.b.sections):
        raise ShaderMismatch(f'{CREATE[stage]}: not in a read-only PE data section')
    actual = m.read(ptr, n)
    if actual != expected:
        raise ShaderMismatch(f'{CREATE[stage]}: contents differ from the audited DXBC')
    return actual


class ShaderGraphics(Graphics):
    def __init__(self, m, label, assertion, shaders):
        self.expected = shaders  # None means the original dynamic compiler.
        self.lookups = []
        self.load_grants = []
        self.frees = []
        self.creates = []
        self.mapped_tile = None
        self.pitch = None
        super().__init__(m, label, assertion)

    def load(self, path, file, flags):
        name = self.m.string(path, True)
        self.expect(self.expected is None or name != COMPILER, 'fixed PE attempted a compiler DLL load')
        if self.label == 'no-d3d11' and name == D3D:
            self.expect((file, flags) == (0, 0x800), 'D3D11 load was not System32-only')
            self.loads.append(name)
            return 0
        h = super().load(path, file, flags)
        if h:
            self.load_grants.append(name)
        return h

    def free(self, h):
        name = self.loaded.get(h)
        result = super().free(h)
        self.frees.append(name)
        return result

    def getproc(self, h, s):
        fn = self.m.string(s)
        self.expect(self.expected is None or fn != 'D3DCompile', 'fixed PE looked up the shader compiler')
        address = super().getproc(h, s)
        self.lookups.append(fn)
        if (self.label, fn) in {('no-dxgi-export', 'CreateDXGIFactory1'), ('no-compiler-export', 'D3DCompile')}:
            return 0
        return address

    def compile(self, *args):
        self.expect(self.expected is None, 'fixed PE executed the compiler stub')
        return super().compile(*args)

    def make_shader(self, stage, code, n, link, out):
        self.expect([x['stage'] for x in self.creates] == ([] if stage == 'vs' else ['vs']),
                    'unexpected or repeated shader creation')
        self.expect('actual_adapter_desc' in self.events and link == 0 and out and self.m.word(out) == 0,
                    'shader creation before identity, non-null linkage or invalid output')
        rejected = self.label == 'reject-' + stage
        if self.expected is not None:
            data = _static_bytes(self.m, stage, code, n, self.expected[stage])
            detail = {'source': 'read-only PE section', 'rva': code - self.m.b.base}
        else:
            self.expect((code, n) == self.blobs[stage + 'b'], 'dynamic PE did not use the compiler blob')
            data = self.m.read(code, n)
            detail = {'source': 'modeled D3DCompile output'}
        self.creates.append(dict(stage=stage, method=CREATE[stage], size=n, sha256=sha256(data).hexdigest(),
                                 hr=E_FAIL if rejected else 0, **detail))
        if rejected:
            return E_FAIL  # no interface grant and no mutation of the output pointer
        if self.expected is None:
            return super().make_shader(stage, code, n, link, out)
        # Only the exact, stage-specific byte strings above get the audited
        # full-screen triangle / opaque red behavior in the frozen rasterizer.
        self.shader[stage] = [(-1, 1), (3, 1), (-1, -3)] if stage == 'vs' else bytes((255, 0, 0, 255))
        return self.give(stage, out)

    def map(self, resource, sub, mode, flags, out):
        hr = super().map(resource, sub, mode, flags, out)
        if hr == 0:
            p, self.pitch, _ = unpack_from('<III', self.m.read(out, 12))
            self.mapped_tile = b''.join(self.m.read(p + row * self.pitch, 16) for row in range(4))
        return hr


def _board_matrix(binary, shaders):
    # run() in the frozen module has no Graphics factory parameter. Replace
    # only its in-process fixture binding during this call; its 77 inputs,
    # ordered KMT/COM guards, status and cleanup assertions execute unchanged.
    traces = []

    def graphics(m, label, assertion):
        g = ShaderGraphics(m, label, assertion, shaders)
        traces.append((g.loads, g.lookups, g.creates))  # do not retain Unicorn machines
        return g

    with patch.object(board, 'Graphics', graphics):
        result = board.run(binary)
    calls = Counter(row['stage'] for _, _, creates in traces for row in creates)
    observed = dict(shader_calls=dict(calls), compiler_load_attempts=sum(a.count(COMPILER) for a, _, _ in traces),
                    compiler_lookups=sum(b.count('D3DCompile') for _, b, _ in traces))
    check(len(traces) == result['counts']['cases'] == 77, 'lost frozen board cases')
    return result, observed


# Failure stages for the dynamic PE. Only compiler-absent cases become positive
# in the fixed PE. In particular, a missing DXGI/D3D11 module is not equivalent
# to loading one but failing its GetProcAddress lookup.
CASES = {
    'all-present': 'ok', 'no-dxgi': 'dxgi', 'no-dxgi-export': 'dxgi',
    'no-d3d11': 'runtime', 'no-device-export': 'runtime',
    'no-compiler': 'runtime', 'no-compiler-export': 'runtime',
    'reject-vs': 'create_vs', 'reject-ps': 'create_ps', 'map-failure': 'map',
    'clear-only-readback': 'pixel_mismatch', 'corrupt-last-alpha': 'pixel_mismatch',
    'device-removed': 'device_removed',
}


def _trial(binary, shaders, label, stage):
    fixed = shaders is not None
    if fixed and label in ('no-compiler', 'no-compiler-export'):
        stage = 'ok'
    m = Machine(binary)
    g = ShaderGraphics(m, label, check, shaders)
    guard = board.RenderModel(m, g, 'bound', 0, 1)
    rc = m.call('inspect_display', 1)
    ok = stage == 'ok'
    if ok:
        want_rc, marker = 0, board.VERIFIED
    elif stage == 'dxgi':
        want_rc, marker = 2, 'dxgi.unavailable=1'
    else:
        want_rc = 2 if stage == 'runtime' else 4
        hr = {'runtime': 0x8007007f, 'device_removed': REMOVED}.get(stage, E_FAIL)
        marker = f'draw.failure={stage} hr=0x{hr:08x}'
    g.expect(rc == want_rc and m.lines.count(marker) == 1, f'rc={rc}, reports={m.lines}')
    g.expect([s for s in m.lines if s.startswith('draw.verified=')] == ([board.VERIFIED] if ok else []) and
             guard.published == int(ok), 'false or missing publication')
    g.expect(not any('private' in s.lower() for s in m.lines), 'logged a private instance or interface')

    scans = 0 if stage == 'dxgi' else 2 if ok else 1
    kmt = [f'{op}{i}' for i in range(1, scans + 1) for op in ('open', 'query', 'close')]
    g.expect(guard.scans == scans and guard.kmt == kmt and not guard.live and not guard.set_open and
             len(guard.attempts) == len(guard.grants) == scans and set(guard.attempts) == guard.grants,
             'unexpected board guard ordering, grants or close attempts')
    attempts = [DXGI] + ([D3D] + ([] if fixed else [COMPILER]) if scans else [])
    absent = {'no-dxgi': DXGI, 'no-d3d11': D3D, 'no-compiler': COMPILER}.get(label)
    grants = [name for name in attempts if name != absent]
    g.expect(g.loads == attempts and g.load_grants == grants and g.lookups == [MODULES[n][0] for n in grants] and
             g.frees == grants[::-1] and not g.loaded, 'unexpected System32 loads, export lookups or frees')
    g.expect(not g.mapped and not any(g.refs.values()), 'unbalanced COM references or mapping')

    drawing = stage in ('ok', 'map', 'pixel_mismatch', 'device_removed')
    creates = [] if stage in ('runtime', 'dxgi') else ['vs'] if stage == 'create_vs' else ['vs', 'ps']
    g.expect([c['stage'] for c in g.creates] == creates and g.draws == int(drawing), 'unexpected shader calls/draw')
    events = []
    if creates:
        events += ['create_device', 'actual_adapter_desc'] + ([] if fixed else ['compile_vs', 'compile_ps'])
        if drawing:
            events += READBACK[:-2] if stage == 'map' else READBACK
        events.append('clear_state')
    g.expect(g.events == events, f'incomplete or reordered D3D events: {g.events!r}')
    expected_tile = tile(16)
    if label == 'clear-only-readback':
        expected_tile = bytes((0, 0, 255, 255)) * 16
    elif label == 'corrupt-last-alpha':
        expected_tile = expected_tile[:-1] + bytes([expected_tile[-1] ^ 1])
    did_map = drawing and stage != 'map'
    g.expect(g.mapped_tile == (expected_tile if did_map else None) and g.pitch == (28 if did_map else None),
             'unexpected mapped pixels or row pitch')
    row = dict(rc=rc, report=marker, publications=guard.published, system32_loads=g.loads,
               lookups=g.lookups, frees=g.frees, shaders=g.creates, draws=g.draws, d3d_events=g.events,
               kmt=guard.kmt, grants=len(guard.grants), close_attempts=len(guard.attempts),
               outstanding_com_refs=sum(g.refs.values()), map_row_pitch=g.pitch,
               mapped_tile_sha256=sha256(g.mapped_tile).hexdigest() if did_map else None)
    if fixed and label == 'all-present':
        row['oracle_negative_controls'] = _wrong_arguments(m, g.creates, shaders)
    return row


def _wrong_arguments(m, creates, shaders):
    # Only exercise the checker here, at the actual successful COM argument
    # addresses. These are not extra ARM executions or driver/PE refusals.
    rejected = []
    for row in creates:
        stage = row['stage']
        ptr, n, original = m.b.base + row['rva'], row['size'], shaders[stage]
        changed = original[:-1] + bytes([original[-1] ^ 1])
        for fault, length, expected in [('short-size', n - 1, original), ('one-byte-change', n, changed)]:
            try:
                _static_bytes(m, stage, ptr, length, expected)
            except ShaderMismatch:
                rejected.append(stage + '-' + fault)
            else:
                raise AssertionError(f'{CREATE[stage]}: oracle accepted {fault}')
    return rejected


def run(dynamic, fixed, vs_bytes, ps_bytes):
    """Return JSON-compatible board and graphics evidence for two audited ARMNT PEs."""
    shaders = {'vs': vs_bytes, 'ps': ps_bytes}
    for stage, data in shaders.items():
        check(isinstance(data, bytes) and len(data) >= 32 and data[:4] == b'DXBC' and
              unpack_from('<I', data, 24)[0] == len(data), 'expected full audited DXBC bytes for ' + stage)
    check(vs_bytes != ps_bytes and dynamic.sha != fixed.sha, 'expected distinct shaders and distinct PEs')
    for binary in (dynamic, fixed):
        check(not ({name for name, _ in binary.imports} & {pair[0] for pair in MODULES.values()}),
              'graphics/compiler exports must not be static imports')
    baseline, dynamic_board = _board_matrix(dynamic, None)
    candidate, fixed_board = _board_matrix(fixed, shaders)
    check(baseline == candidate, 'fixed draw changed a frozen board/grant outcome')
    pairs = {name: {'dynamic': _trial(dynamic, None, name, stage), 'fixed': _trial(fixed, shaders, name, stage)}
             for name, stage in CASES.items()}
    return dict(pe_sha256={'dynamic': dynamic.sha, 'fixed': fixed.sha},
                expected_dxbc={s: dict(size=len(data), sha256=sha256(data).hexdigest()) for s, data in shaders.items()},
                expected_tile_sha256=sha256(tile(16)).hexdigest(),
                counts=dict(arm_executions=2 * (baseline['counts']['cases'] + len(pairs)),
                            board_cases_per_binary=baseline['counts']['cases'], runtime_pairs=len(pairs)),
                frozen_board_matrix=baseline, board_observations={'dynamic': dynamic_board, 'fixed': fixed_board},
                runtime_pairs=pairs,
                scope='Cortex-A15 Thumb-2 and modeled COM/KMT calls; no real GPU, compiler, Windows or device.')
