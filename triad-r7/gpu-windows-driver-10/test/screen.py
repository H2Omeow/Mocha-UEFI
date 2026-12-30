"""The screen for whole.py: the display controller, the lists of sizes ("video present networks"), and a look at the panel.

The controller and the graphics kernel's side of the networks are those of ../../display-modes-3/test, which have played for the
driver that works on the tablet. They were written for another small Windows, so what they expect of it is put on top of this one."""
import ctypes
import importlib
from pathlib import Path
import struct
import sys

from arm import Fault

THERE = Path(__file__).resolve().parents[2] / 'display-modes-3/test'
NAMES = ['build', 'world', 'layout', 'panel', 'dxgk']


def theirs():
    """Their modules; some have the same names as ours."""
    ours, path = {n: sys.modules.pop(n, None) for n in NAMES}, list(sys.path)
    sys.path[:0] = [str(THERE), str(THERE.parent)]
    try:
        return {n: importlib.import_module(n) for n in NAMES}
    finally:
        sys.path[:] = path
        for n, m in ours.items():
            sys.modules.pop(n, None)
            if m:
                sys.modules[n] = m


T = theirs()
L, V, dxgk, panel = T['dxgk'].L, T['dxgk'].V, T['dxgk'], T['panel']
panel.MAY_WRITE.add(0x800)                                      # where the picture begins: new in this driver
SIZES = [(1536, 2048), (1200, 1600), (1080, 1440), (960, 1280), (768, 1024), (600, 800)]
BLACK = 0xffffffff


class Regs:
    def __init__(self, w): self.w = w
    def __getitem__(self, n): return self.w.args(4)[n]


class Call:
    def __init__(self, w): self.regs = Regs(w)


class Machine:
    """What dxgk.py and panel.py call Windows."""
    def __init__(self, w, base):
        self.w, self.u = w, w.uc
        self.hardware = panel.Hardware(base)
        self.hardware.machine = self
        w.uc.mem_map(0xd0000000 - 0x1000, 0x1000)

    now = property(lambda self: self.w.now * 10)
    trouble = property(lambda self: self.w.error, lambda self, v: setattr(self.w, 'error', v))

    def wrong(self, what): raise Fault(what)
    def stub(self, name, handler): return self.w.trap(f'{name} of {handler!r}', lambda: handler(Call(self.w)))
    def peek(self, at): return self.w.u32(at)
    def read(self, at, n): return self.w.read(at, n)
    def write(self, at, data): self.w.write(at, data)
    def call(self, name, address, *args): return self.w.call(address, *args)

    def block(self, data, rights=None):
        at = self.w.malloc(max(len(data), 1))
        self.write(at, bytes(data))
        return at

    def unblock(self, at): self.w.free(at)


class Screen:
    def __init__(self, w, base):
        self.w, self.base, self.m = w, base, Machine(w, base)
        self.hw, self.d = self.m.hardware, dxgk.Dxgk(self.m)
        self.d.children = 1
        self.pictures, self.views, self.second, self.blits, self.mode = {}, {}, True, 0, 0
        self.visible, self.callback, self.result, self.refused = False, None, None, 0
        self.looks = 0

    def start(self):
        self.hw.tick()
        return self.hw.active[0x800]

    # ---------------------------------------------------------------- rules that hold at any time

    def watch(self):
        """After every step of the GPU: it must not draw into the picture that the panel shows, or will show."""
        n = self.w.model.model_blits()
        if n == self.blits:
            return
        self.blits = n
        pa = self.views.get(self.w.model.model_blit_to())
        if pa and len(self.views) > 1:
            shown = {self.start()} | ({self.hw.armed[0x800]} if self.hw.pending is not None else set())
            if pa in shown:
                self.w.error = self.w.error or 'the GPU draws into the picture that the panel shows'

    def wrong(self, n):
        self.looks += 1
        w, h = self.size()
        a = self.start()
        if n == BLACK:
            return self.w.model.model_wrong(a, None, w, h, 0, 0)
        p = self.pictures[n]
        if (p['w'], p['h']) != (w, h):
            return BLACK
        return self.w.model.model_wrong(a, p['pfn'], w, h, p['pitch'], p['blocks'])

    def size(self):
        self.hw.tick()
        a, given = self.hw.active, self.hw.base
        self.hw.base = a[0x800]                                 # the check there is about the rest
        try:
            return self.hw.size()
        finally:
            self.hw.base = given

    def reported(self, address):
        """Windows is told that a picture is on the panel. Is it? Only a picture that could not be drawn is an exception."""
        if self.w.model.model_off() or not self.visible or self.w.read(self.context() + self.place(4), 1)[0]:     # Dead
            return
        for n, p in self.pictures.items():
            if p['at'] == address and p['there']:
                if (p['w'], p['h']) == self.size() and self.wrong(n) and not self.excused(p):
                    self.w.failed.append(f'picture {n} is reported, and the panel shows something else, at {self.w.now} us; frames before: {self.hw.taken}')

    def excused(self, p):
        return not self.w.u32(self.aperture + 4 * (p['at'] >> 12))      # its pages are gone

    # ---------------------------------------------------------------- what desktop.c asks for

    def picture(self, v):
        at, w, h, pitch, blocks, pages = struct.unpack('<6I', self.w.read(v, 24))
        pfn = (ctypes.c_uint32 * pages).from_buffer_copy(self.w.read(v + 24, 4 * pages))
        self.pictures[(v - self.first) // self.step] = dict(at=at, w=w, h=h, pitch=pitch, blocks=blocks, pfn=pfn, there=True)

    def paint(self, n):
        p = self.pictures[n]
        p['seed'] = p.get('seed', n * 1000) + 1
        self.w.model.model_paint(p['pfn'], p['w'], p['h'], p['pitch'], p['blocks'], p['seed'])

    def table(self):
        names = ['IsSupportedVidPn', 'EnumVidPnCofuncModality', 'CommitVidPn', 'SetVidPnSourceVisibility', 'RecommendMonitorModes',
                 'UpdateActiveVidPnPresentPath', 'QueryVidPnHWCapability', 'RecommendFunctionalVidPn']      # as in desktop.c
        self.d.table = {n: self.w.u32(self.w.u32(self.w.exports['Entries'] + 4 * i)) for i, n in enumerate(names)}
        self.d.context = self.context()

    def context(self): return self.w.u32(self.w.u32(self.w.exports['Entries'] + 4 * 8))
    def place(self, n): return self.w.u32(self.w.exports['Places'] + 4 * n)

    def choose(self, i):
        self.table()
        n = self.d.network(SIZES[i])
        if i % 2 or i == self.mode:                             # Windows hides the old picture first, but nothing says that it must
            self.d.visible(0)
        status = self.d.commit(n)
        if not status >> 31:
            self.d.visible(1)
        if status >> 31:
            return status
        self.mode, self.visible = i, True
        if self.size() != SIZES[i]:
            self.w.failed.append(f'the panel has {self.size()} instead of {SIZES[i]}')
        for across in (True, False):
            self.hw.places(across)                              # looks itself for pixels from outside
        return 0

    def turn(self, v):
        """The user holds the tablet in another way: Windows says it with a new network, or only with the path."""
        self.table()
        n = self.d.network(SIZES[self.mode], ('IDENTITY', 'ROTATE90', 'ROTATE180', 'ROTATE270')[v & 15])
        size, start = self.size(), self.start()
        status = self.d.update_path(n) if v >> 4 else self.d.commit(n)
        if (self.size(), self.start()) != (size, start):
            self.w.failed.append('turning has changed the panel')
        return status

    def see(self, yes):
        self.table()
        self.visible = bool(yes)
        return self.d.visible(int(bool(yes)))

    def modes(self):
        """Every way in which Windows may ask about the networks, and what has to be refused. Returns how many there were."""
        self.table()
        d, done = self.d, 0

        def need(ok, what):
            nonlocal done
            done += 1
            if not ok:
                self.w.failed.append('networks: ' + what)
        status, modes = d.monitor_modes()
        need(not status and [dxgk.get(m, dxgk.MONITOR['VideoSignalInfo'] + dxgk.SIGNAL['ActiveSize'], 2) for m in modes.modes] ==
             [(1536, 2048)], 'the modes of the panel')
        n = dxgk.VidPn()
        d.ask(n, 'NOPIVOT')
        need(n.lists() == (SIZES, [(1536, 2048)]), f'the lists {n.lists()}')
        target = n.sets['target', 0].modes[0]
        at = dxgk.TARGET['VideoSignalInfo']
        need(target[at:at + dxgk.SIGNAL['']] == modes.modes[0][dxgk.MONITOR['VideoSignalInfo']:][:dxgk.SIGNAL['']],
             'the panel says one thing and the target another')
        need(dxgk.get(target, at + dxgk.SIGNAL['VSyncFreq'], 2) == (60, 1), 'no frequency')
        for size in SIZES:
            for scaling in ('STRETCHED', 'ASPECTRATIOCENTEREDMAX'):
                n = d.network(size, scaling=scaling)
                need(d.supported(n) == (0, 1), f'{size} is not supported')
                support = dxgk.get(n.paths[0], dxgk.PATH['ContentTransformation.RotationSupport'])
                need(support & 0x1f == 0x1f and not support >> 5, f'{size}: rotation {support:#x}')
        for turned in 'ROTATE90', 'ROTATE180', 'ROTATE270':
            need(d.supported(d.network((1200, 1600), turned)) == (0, 1), f'{turned} is not supported')
        need(d.recommend() == V['STATUS_GRAPHICS_NO_RECOMMENDED_FUNCTIONAL_VIDPN'], 'a recommendation')
        need(d.hardware_can() == (0, 1), 'only the turning is not done by the panel')
        for field, value, status in (
                ('ContentTransformation.Scaling', V['D3DKMDT_VPPS_CENTERED'], 'VIDPN_MODALITY_NOT_SUPPORTED'),
                ('ContentTransformation.Rotation', 6, 'VIDPN_MODALITY_NOT_SUPPORTED'),      # ROTATE90_OFFSET90
                ('ContentTransformation.Rotation', V['D3DKMDT_VPPR_UNPINNED'], 'VIDPN_MODALITY_NOT_SUPPORTED'),
                ('GammaRamp.Type', V['D3DDDI_GAMMARAMP_RGB256x3x16'], 'GAMMA_RAMP_NOT_SUPPORTED'),
                ('VidPnTargetColorBasis', V['D3DKMDT_CB_SRGB'], 'INVALID_COLORBASIS')):
            n = d.network((960, 1280))
            n.set_path(field, value)
            for how in (d.commit, d.update_path):
                need(how(n) == V['STATUS_GRAPHICS_' + status], f'{field} {value}')
        need(d.commit(d.network((960, 1280)), source=1) == V['STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_SOURCE'], 'source 1')
        need(d.supported(dxgk.VidPn(((0, 0), (0, 1)))) == (0, 0) and d.supported(None) == (0, 1), 'two panels for one desktop')
        need(self.size() == SIZES[self.mode], 'a refused network has changed the size')
        return done

    def history(self, how):
        """What stands in the file on the card, long before Windows ends. 0: all is there."""
        import record
        parts = record.history(self.w.files[record.HISTORY])
        if len(parts) != 1:
            return 1
        lines = parts[0]['lines']
        def times(kind, name=None, a=None): return [l['ms'] for l in lines if l['kind'] == kind and name in (None, l['program']) and a in (None, l['a'])]
        out, back = times('PLUG', a=0), times('PLUG', a=1)
        dwm = times('DEVICE', 'dwm.exe')
        need = [('BEGIN', None), ('DEVICE', 'explorer.exe'), ('CONTEXT', None), ('VISIBLE', None), ('SUMS', None)]
        if not all(times(k, n) for k, n in need) or [l['ms'] for l in lines] != sorted(l['ms'] for l in lines):
            return 2
        if len(dwm) != (how != 4) or len(out) != [1, 3, 3, 0, 1][how] or len(times('GIVEN_UP')) != (how in (1, 2)):
            return 3
        if how < 3 and (not 20000 <= out[0] - dwm[0] <= 21000 or not all(2000 <= b - o <= 3000 for o, b in zip(out, back)) or not times('COMMIT') or
                        not times('CHILD', a=1)):
            return 4
        if len(times('SHUTDOWN')) != (how < 3):                 # with the notice itself, and nothing after it
            return 6
        return 0 if len(times('FLIP', 'dwm.exe')) == (how < 2) else 5

    def history_of_drops(self, how):
        """The same for Dropped of desktop.c."""
        import record
        lines = [l for p in record.history(self.w.files[record.HISTORY]) for l in p['lines']]
        found = [sum(l['kind'] == k for l in lines) for k in ('DROPPED', 'PLUG', 'GIVEN_UP')]
        first = [l for l in lines if l['kind'] == 'UPRIGHT'][:1]
        if found != [[2, 4, 0], [4, 6, 1], [1, 1, 0], [1, 0, 0], [1, 1, 0], [0, 0, 0]][how]:
            self.w.failed.append(f'history: {found}')
            return 1
        return 0 if first and first[0]['a'] == (0 if how == 4 else 2) and not first[0]['b'] else 2

    def edid(self, at):
        e = self.w.read(at, 128)
        t = e[54:72]
        clock, w, wb, h, hb = t[0] | t[1] << 8, t[2] | t[4] >> 4 << 8, t[3] | (t[4] & 15) << 8, t[5] | t[7] >> 4 << 8, t[6] | (t[7] & 15) << 8
        hz = clock * 10000 / ((w + wb) * (h + hb))
        return int(e[:8] == bytes.fromhex('00ffffffffffff00') and not sum(e) & 255 and (w, h, t[12], t[13]) == (1536, 2048, 120, 160) and
                   abs(hz - 60) < 0.01 and e[18:20] == b'\1\4' and not e[126] and e[72:77] == b'\0\0\0\xfc\0')

    def ask(self, what, v):
        w = self.w
        if what == 0:
            self.reported(v)
        elif what == 1:
            self.first, self.step = w.exports['View'], self.place(3)
            self.picture(v)
        elif what == 2:
            self.paint(v)
        elif what == 3:
            return self.choose(v)
        elif what == 4:
            return self.see(v)
        elif what == 5:
            return self.wrong(v)
        elif what == 6:
            return self.start()
        elif what == 7:
            a, b = self.size() if v == BLACK else SIZES[v]
            return a << 16 | b
        elif what == 8:                                         # where the driver's own pictures are for the GPU
            pa, va = self.place(0), self.place(1)
            count = 2 if self.second else 1
            self.views = dict(zip(struct.unpack(f'<{count}Q', w.read(v + va, 8 * count)), struct.unpack(f'<{count}Q', w.read(v + pa, 8 * count))))
            self.aperture = w.u32(self.context() + self.place(2))
        elif what == 9:
            return self.edid(v)
        elif what == 10:
            if v >= 0x100:
                self.result = v - 0x100
            elif v == 2:
                return self.refused
            else:
                f = w.files.get(r'\SystemRoot\System32\drivers\mochagpu.dat', b'')
                return struct.unpack_from('<12I', f)[6 + v] if f else BLACK
        elif what == 11:                                        # Windows begins to shut down (0), or goes on after all (1)
            if not self.callback:
                raise Fault('nobody listens for the shutdown')
            w.over = False
            if v != 2:                                          # 2: the file systems have not ended, and the notice of that comes later;
                w.call(self.callback[0], self.callback[1], 3, v & 1 if v < 2 else 0)        # 3: here it is, and they still work
            w.over = not v                                      # the file systems have ended
        elif what == 12:
            kind, data = w.registry['GraphicsDrivers', 'DisableAutoAcpiPostDeivce']
            listed = struct.unpack('<I', data)[0] if kind == 4 else BLACK
            w.graphics_kernel_enters(not listed)
            return listed
        elif what == 13:
            self.second = bool(v)
        elif what == 14:
            return self.modes()
        elif what == 15:
            return self.m.stub('DxgkCbQueryVidPnInterface', self.d.DxgkCbQueryVidPnInterface)
        elif what == 16:
            return self.turn(v)
        elif what == 17:
            p = self.pictures[v]
            w.model.model_wipe(p['pfn'], p['w'], p['h'], p['pitch'], p['blocks'])
        elif what == 18:                                        # TURNED of desktop.c
            n, start, fw, fh, blocks, turn, left, top, count = struct.unpack('<6I2iI', w.read(v, 36))
            p, r = self.pictures[n], (ctypes.c_int * (4 * count)).from_buffer_copy(w.read(v + 36, 16 * count))
            self.looks += 1
            return w.model.model_turned(p['pfn'], p['w'], p['h'], p['pitch'], start, fw, fh, blocks, turn, left, top, r, count)
        elif what == 19:
            p, (width, height) = self.pictures[v & 15], self.size()
            self.looks += 1
            return w.model.model_wrong_turned(self.start(), p['pfn'], width, height, p['blocks'], v >> 4)
        elif what == 21:                                        # which program is calling from now on
            w.program = ['System', 'dwm.exe', 'explorer.exe'][v]
        elif what == 22:                                        # Windows takes the picture away, because there is no panel any more
            self.table()
            self.visible = False
            return self.d.commit(dxgk.VidPn(()))
        elif what == 23:
            return self.history(v)
        elif what == 24:                                        # 1: the user has turned the desktop, and Windows writes that down; 0: what is written down?
            if v:
                w.lies(4, 3)
            return w.sideways()
        elif what == 25:
            return self.history_of_drops(v)
        elif what == 26:                                        # the latch for the clock: open sessions, and has one ended well
            return struct.unpack_from('<12I', w.files[r'\SystemRoot\System32\drivers\mochagpu.dat'])[9 + v]
        elif what == 20:                                        # word v of the record "Screen", as it is in the registry now
            return struct.unpack_from('<I', w.registry['Record', 'Screen'][1], 4 * v)[0]
        return 0
