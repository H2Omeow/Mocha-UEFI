#!/usr/bin/python3 -B
"""Runs the finished window-test.exe on this computer with the processor of the tablet, instruction by instruction (../gpu-direct3d/test/arm.py).
Windows is played: one window, a screen, and a Direct3D that can fill it with a color. No virtual machine, no part of Windows, and nothing
about our driver. Version 1 was only tried on Wine, with another processor, and stopped on the tablet at once.

  on_arm.py FILE [good|stale|scaled]      stale: in every third round the desktop does not fetch the lower third of the window by itself
                                          scaled: Windows shows everything at 200 %, as on the tablet. A program that does not say that it knows
                                          (SetProcessDPIAware) gets halved numbers for all places and sizes, and its window is enlarged; but what it
                                          reads from the screen are real dots at those halved numbers. So version 2 found the title bar on 2026-12-29"""
import json
from pathlib import Path
import struct
import sys

from unicorn import UcError

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'gpu-direct3d/test'))
from arm import Arm, Fault                                      # noqa: E402

BORDER = 8, 31, 8, 8                                            # of a window: left, top, right, bottom
WIDE, HIGH = 1536, 2048
NAME = 'Mocha Tegra K1 graphics (GK20A)'
S_OK, NOT_FOUND = 0, 0x887a0002
# the places of the functions in each kind of object, as d3d11.h and dxgi1_2.h list them; any other one is an error here
KINDS = {
    'factory': {2: 'release', 12: 'adapters', 15: 'chain'}, 'adapter': {2: 'release', 10: 'describe'},
    'device': {2: 'release', 9: 'view', 24: 'query', 39: 'reason'}, 'context': {2: 'release', 28: 'end', 29: 'data', 50: 'clear', 110: 'nothing', 111: 'nothing'},
    'swapchain': {2: 'release', 8: 'present', 9: 'buffer', 13: 'resize'}, 'texture': {2: 'release'}, 'target': {2: 'release'}, 'done': {2: 'release'},
}


class End(Exception):
    pass


class Picture:
    """Dots, line by line."""
    def __init__(self, w, h, color=0):
        self.w, self.h, self.lines = w, h, [bytearray(struct.pack('<I', color) * w) for _ in range(h)]

    def fill(self, x0, y0, x1, y1, color):
        for y in range(y0, y1):
            self.lines[y][4 * x0:4 * x1] = struct.pack('<I', color) * (x1 - x0)

    def put(self, other, x, y, y0=0, y1=None):
        """The lines y0 to y1 of another one, as far as they fit, at x, y."""
        n = min(other.w, self.w - x)
        for k in range(y0, min(other.h if y1 is None else y1, self.h - y)):
            self.lines[y + k][4 * x:4 * (x + n)] = other.lines[k][:4 * n]


    def enlarged(self, z):
        p, seen = Picture(self.w * z, 0), {}                    # most lines are alike
        for line in map(bytes, self.lines):
            if line not in seen:
                seen[line] = line[:4] * p.w if line == line[:4] * self.w else b''.join(line[i:i + 4] * z for i in range(0, len(line), 4))
            p.lines += [seen[line]] * z                         # nobody writes into them
        p.h = len(p.lines)
        return p


class Windows(Arm):
    def __init__(self, how):
        super().__init__()
        self.how, self.now, self.said, self.file, self.code = how, 1000, '', '', None
        self.zoom, self.aware = 2 if how == 'scaled' else 1, False
        self.objects, self.brushes, self.presents, self.resizes = {}, {}, 0, 0
        self.window, self.shown = None, None                    # x, y, own memory; what the desktop has fetched of it
        self.shot, self.shot_size, self.proc, self.chain, self.color, self.fetch_wrong = 0, None, 0, None, 0, False
        for k, functions in KINDS.items():
            for i in range(120):
                f = functions.get(i)
                self.trap(f'{k}.{i}', (lambda f=f: getattr(self, 'o_' + f)()) if f else None)

    # ------------------------------------------------------------------ the console
    def w_GetStdHandle(self): return 1
    def w_CreateFileW(self): return 2
    def w_FlushFileBuffers(self): return 1
    def w_GetLastError(self): return 0
    def w_SetThreadExecutionState(self): return 1
    def w_GetModuleHandleW(self): return 0x400000

    def w_GetCommandLineW(self):
        a = self.malloc(100)
        self.write(a, 'window-test.exe go\0'.encode('utf-16le'))
        return a

    def w_WriteFile(self):
        h, p, n, count, _ = self.args(5)
        text = self.read(p, n).decode('latin-1')
        self.said, self.file = (self.said + text, self.file) if h == 1 else (self.said, self.file + text)
        self.put32(count, n)
        return 1

    def w_wvsprintfA(self):
        s = self.format(self.text(self.arg(1)), self.arg(2)).encode('latin-1')[:1024]
        self.write(self.arg(0), s + b'\0')
        return len(s)

    def w_ExitProcess(self):
        self.code = self.arg(0)
        raise End

    def w_GetTickCount(self): return self.now

    def w_Sleep(self):
        self.now += self.arg(0)

    # ------------------------------------------------------------------ the window
    def w_SetProcessDPIAware(self):
        if self.window or self.shot:
            raise Fault('too late to say that')
        self.aware = True
        return 1

    def halved(self): return self.zoom if not self.aware else 1

    def border(self):                                           # in the program's own numbers
        return [b * self.zoom // self.halved() for b in BORDER]

    def w_GetSystemMetrics(self): return {0: WIDE, 1: HIGH}[self.arg(0)] // self.halved()
    def w_LoadCursorW(self): return 7
    def w_PeekMessageW(self): return 0
    def w_DefWindowProcW(self): return 1

    def w_RegisterClassW(self):
        self.proc = self.u32(self.arg(0) + 4)
        return 1

    def w_AdjustWindowRect(self):
        r, b = struct.unpack('<4i', self.read(self.arg(0), 16)), self.border()
        self.write(self.arg(0), struct.pack('<4i', r[0] - b[0], r[1] - b[1], r[2] + b[2], r[3] + b[3]))
        return 1

    def client(self, w, h):
        b = self.border()
        w, h = w - b[0] - b[2], h - b[1] - b[3]
        if not (0 < w <= WIDE and 0 < h <= HIGH):
            raise Fault(f'a window of {w} x {h}')
        return w, h

    def w_CreateWindowExW(self):
        x, y, w, h = self.args(8)[4:]
        w, h = self.client(w, h)
        self.window = [x, y, Picture(w, h)]
        self.shown = Picture(w, h)
        for message in (0x81, 0x14, 0xf):                       # it comes, its background, its contents
            self.call(self.proc, 0x77, message, 0, 0)
        return 0x77

    def w_ValidateRect(self): return 1
    def w_DispatchMessageW(self): return 0

    def w_SetWindowPos(self):
        win, _, x, y, w, h, flags = self.args(7)
        if win != 0x77:
            raise Fault('another window')
        if not flags & 2:
            self.window[:2] = x, y
        if not flags & 1:
            w, h = self.client(w, h)
            old, self.window[2] = self.window[2], Picture(w, h)
            self.window[2].put(old, 0, 0)
            self.fetch()
        return 1

    def w_DestroyWindow(self):
        self.window = None
        return 1

    def w_ClientToScreen(self):
        x, y = struct.unpack('<2i', self.read(self.arg(1), 8))
        b = self.border()
        self.write(self.arg(1), struct.pack('<2i', x + self.window[0] + b[0], y + self.window[1] + b[1]))
        return 1

    def fetch(self, y0=0, y1=None):
        """The desktop takes the window's memory over, all or some lines of it."""
        own = self.window[2]
        if (self.shown.w, self.shown.h) != (own.w, own.h):
            self.shown = Picture(own.w, own.h)
        self.shown.put(own, 0, 0, y0, y1)

    def w_GetDC(self): return 0x55 if self.arg(0) else 0x56
    def w_ReleaseDC(self): return 1
    def w_CreateCompatibleDC(self): return 0x57
    def w_SelectObject(self): return 1
    def w_GdiFlush(self): return 1
    def w_DeleteObject(self): return 1

    def w_CreateSolidBrush(self):
        c = self.arg(0)
        at = 0x1000 + len(self.brushes)
        self.brushes[at] = (c & 255) << 16 | c & 0xff00 | c >> 16 & 255
        return at

    def w_FillRect(self):
        dc, rect, brush = self.args(3)
        x0, y0, x1, y1 = struct.unpack('<4i', self.read(rect, 16))
        own = self.window[2]
        if dc != 0x55 or not 0 <= x0 < x1 <= own.w or not 0 <= y0 < y1 <= own.h:
            raise Fault(f'painted at {x0}, {y0}, {x1}, {y1}')
        own.fill(x0, y0, x1, y1, self.brushes[brush])
        self.fetch(y0, y1)                                      # what was painted, and nothing else
        return 1

    def w_CreateDIBSection(self):
        _, info, _, bits, _, _ = self.args(6)
        size, w, h, _, depth, kind = struct.unpack('<IiiHHI', self.read(info, 20))
        if (size, depth, kind) != (40, 32, 0) or h >= 0:
            raise Fault('another picture')
        self.shot, self.shot_size = self.malloc(4 * w * -h), (w, -h)
        self.put32(bits, self.shot)
        return 0x58

    def w_BitBlt(self):
        to, x, y, w, h, dc, sx, sy, rop = self.args(9)
        if (to, x, y, rop) != (0x57, 0, 0, 0xcc0020) or w > self.shot_size[0] or h > self.shot_size[1]:
            raise Fault('another copy')
        if dc == 0x55:
            part = self.window[2]
        else:
            part, z, b = Picture(WIDE, sy + h, 0x203040), self.halved(), self.border()
            shown = self.shown if z == 1 else self.shown.enlarged(z)
            wx, wy = self.window[0] * z, self.window[1] * z
            part.fill(wx, wy, min(WIDE, wx + b[0] * z + shown.w), min(part.h, wy + b[1] * z), 0xffffff)          # the title bar
            part.put(shown, wx + b[0] * z, wy + b[1] * z)
        for line in range(h):
            self.write(self.shot + 4 * self.shot_size[0] * line, part.lines[sy + line][4 * sx:4 * (sx + w)])
        return 1

    # ------------------------------------------------------------------ Direct3D
    def w_LoadLibraryW(self): return {'d3d11.dll': 0x61, 'dxgi.dll': 0x62}[self.wide(self.arg(0))]

    def w_GetProcAddress(self):
        name = self.text(self.arg(1))
        return self.trap(name, {'D3D11CreateDevice': self.o_create, 'CreateDXGIFactory1': self.o_factory}[name])

    def object(self, kind):
        table = self.malloc(480)
        self.put32(table, *(self.known[f'{kind}.{i}'] | 1 for i in range(120)))
        at = self.malloc(16)
        self.put32(at, table)
        self.objects[at] = kind
        return at

    def give(self, place, kind):
        self.put32(place, self.object(kind))
        return S_OK

    def needs(self, at, kind):
        if self.objects.get(at) != kind:
            raise Fault(f'{at:#x} is {self.objects.get(at)} and not {kind}')

    def o_factory(self): return self.give(self.arg(1), 'factory')
    def o_nothing(self): return S_OK
    def o_reason(self): return S_OK

    def o_create(self):
        a = self.args(10)                                       # adapter, kind, module, flags, levels, count, version, device, level, context
        self.needs(a[0], 'adapter')
        if a[1:4] != [0, 0, 0] or a[5:7] != [1, 7] or self.u32(a[4]) != 0xa000 or a[8]:
            raise Fault(f'a device made in another way: {a}')
        self.give(a[7], 'device')
        return self.give(a[9], 'context')

    def o_release(self):
        if self.objects.pop(self.arg(0), None) is None:
            raise Fault('released twice')
        return 0

    def o_adapters(self):
        return NOT_FOUND if self.arg(1) > 1 else self.give(self.arg(2), 'adapter') or self.names_of(self.arg(1), self.u32(self.arg(2)))

    def names_of(self, i, at):
        self.objects[at, 'name'] = ['Microsoft Basic Render Driver', NAME][i]
        return S_OK

    def o_describe(self):
        self.write(self.arg(1), self.objects[self.arg(0), 'name'].encode('utf-16le').ljust(256, b'\0') + bytes(40))
        return S_OK

    def o_chain(self):
        _, device, win, d, full, output, place = self.args(7)
        self.needs(device, 'device')
        w, h, form, stereo, samples, quality, usage, count, scaling, effect, alpha, flags = struct.unpack('<12I', self.read(d, 48))
        if (w, h, form, stereo, samples, quality, usage, alpha, flags, full, output, win) != (640, 480, 87, 0, 1, 0, 32, 0, 0, 0, 0, 0x77) or \
                (count, effect) not in ((1, 0), (2, 3)):
            raise Fault('a chain made in another way')
        self.chain = [w, h, effect == 3]
        return self.give(place, 'swapchain')

    def o_buffer(self): return self.give(self.arg(3), 'texture')

    def o_view(self):
        self.needs(self.arg(1), 'texture')
        return self.give(self.arg(3), 'target')

    def o_query(self): return self.give(self.arg(2), 'done')

    def o_end(self):
        self.needs(self.arg(1), 'done')

    def o_data(self):
        self.needs(self.arg(1), 'done')
        self.now += 1
        self.waited = getattr(self, 'waited', 0) + 1
        return self.waited % 3 != 0                             # S_FALSE twice, then done

    def o_clear(self):
        self.needs(self.arg(1), 'target')
        r, g, b, a = struct.unpack('<4f', self.read(self.arg(2), 16))
        if a != 1 or not all(0 <= v <= 1 for v in (r, g, b)):
            raise Fault(f'a color that is none: {r} {g} {b} {a}')
        self.color = round(r * 255) << 16 | round(g * 255) << 8 | round(b * 255)

    def o_resize(self):
        _, count, w, h, form, flags = self.args(6)
        if count or form or flags:
            raise Fault('another change of size')
        self.chain[:2] = w, h
        self.resizes += 1
        return S_OK

    def o_present(self):
        if self.args(3)[1:] != [0, 0]:
            raise Fault('shown in another way')
        w, h, flip = self.chain
        self.window[2].fill(0, 0, w, h, self.color)
        self.presents += 1
        late = self.how == 'stale' and self.resizes % 3 == 2 and not flip and self.resizes != getattr(self, 'helped', 0)
        self.fetch(0, 2 * h // 3 if late else None)
        if late:
            self.helped = self.resizes
        return S_OK


def play(path, how='good'):
    w = Windows(how)
    entry, _ = w.load(Path(path))
    problem = None
    try:
        w.call(entry)
        problem = 'it came back'
    except End:
        pass
    except (Fault, UcError) as e:
        problem = f'it stops: {e}'
    left = sorted(k for k in w.objects.values() if k in KINDS and k in ('texture', 'target', 'swapchain', 'done', 'adapter'))
    return dict(code=w.code, problem=problem, text=w.said.replace('\r', ''), same_in_the_file=w.said == w.file, left=left, pictures=w.presents)


def main():
    r = play(sys.argv[1], *sys.argv[2:3])
    print(r.pop('text'))
    print(json.dumps(r))


if __name__ == '__main__':
    main()
