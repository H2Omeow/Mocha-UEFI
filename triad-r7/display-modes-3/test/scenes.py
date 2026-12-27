#!/usr/bin/python3 -B
"""What Windows may do with the driver, scene by scene, and what the panel has to show then. The driver is the finished ARM file.

scenes.py DRIVER [PART...]     without parts: all of them. Prints one line for each part; an error stops the part."""
import hashlib
import json
from pathlib import Path
import random
import struct
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image                                           # noqa: E402
import unicorn as uc                                            # noqa: E402
from dxgk import Dxgk, L, V, VidPn, good, put                   # noqa: E402
from panel import BYTES, FIRST, H, W, Hardware                  # noqa: E402
from world import NOT_FOUND, PAGE, RO, Card, Machine, Wrong     # noqa: E402

SIZES = [(1536, 2048), (1200, 1600), (1080, 1440), (960, 1280), (768, 1024), (600, 800)]
ROTATIONS = {'IDENTITY': None, 'ROTATE90': Image.ROTATE_90, 'ROTATE180': Image.ROTATE_180, 'ROTATE270': Image.ROTATE_270}
LATCH = '\\systemroot\\system32\\drivers\\mochadisp.dat'
LATCH_FIELDS = 'magic build open at proven mode good blocked refused before'.split()
REFUSED = V['STATUS_DRIVER_BLOCKED']
ENUM = r'\Registry\Machine\System\CurrentControlSet\Enum\ROOT\BasicDisplay\0000'
SERVICE = r'\REGISTRY\MACHINE\SYSTEM\ControlSet001\Services\mochadisp'
DRIVER = None


def need(ok, what):
    if not ok:
        raise Wrong(what)


def noise(rng, size):
    return hashlib.shake_128(rng.randbytes(8)).digest(size)


def new_card():
    return Card().key(ENUM).key(SERVICE)


class Session:
    """One start of Windows with this driver, and a picture of what the frame buffer has to hold."""

    def __init__(self, card=None, hardware=None, seed=1, cpu=None, **knobs):
        self.card, self.hw = card or new_card(), hardware or Hardware()
        self.m = Machine(DRIVER, self.card, self.hw, seed=seed, **({'cpu': cpu} if cpu else {}))
        for k, v in knobs.items():
            setattr(self.m, k, v)
        self.d, self.rng = Dxgk(self.m), random.Random(seed)
        self.black()

    def black(self):
        self.frame = Image.new('RGBA', (W, H), (0, 0, 0, 0))

    def up(self):
        status = self.d.load()
        need(not status, f'DriverEntry: {status:#x}')
        self.d.bring_up()
        need(self.d.told == [1], 'the panel is not there')
        return self

    def choose(self, size, rotation='IDENTITY'):
        status = self.d.choose(size, rotation)
        need(not status, f'{size}, {rotation}: {status:#x}')
        self.size, self.rotation = size, rotation
        self.black()
        self.look()
        return self

    def look(self):
        """The frame buffer, every byte, and the size that the panel is told to enlarge."""
        need(self.hw.picture() == self.frame.tobytes(), 'the frame buffer holds something else')

    def shown(self, size):
        self.m.sleep(0.05)
        need(self.hw.size() == size, f'the panel shows {self.hw.size()}, not {size}')

    def source(self, turned=True):
        w, h = self.size
        return (h, w) if turned and self.rotation in ('ROTATE90', 'ROTATE270') else (w, h)

    def image(self, turned=True, spare=0):
        """A new picture of the desktop, and how it lies in memory: spare bytes behind every line."""
        w, h = self.source(turned)
        data = noise(self.rng, w * h * 4)
        rows = data if not spare else b''.join(data[y * w * 4:(y + 1) * w * 4] + b'\xaa' * spare for y in range(h))[:-spare]
        return Image.frombytes('RGBA', (w, h), data), rows, w * 4 + spare

    def paint(self, image, rect, turned=True):
        """What a rectangle of the desktop does to the frame buffer. Where the pixels go is Microsoft's sample: blthw.cxx."""
        (w, h), (sw, sh) = self.size, image.size
        l, t, r, b = max(rect[0], 0), max(rect[1], 0), min(rect[2], sw), min(rect[3], sh)
        if l >= r or t >= b:
            return
        piece, rotation = image.crop((l, t, r, b)), self.rotation if turned else 'IDENTITY'
        if ROTATIONS[rotation] is not None:
            piece = piece.transpose(ROTATIONS[rotation])
        self.frame.paste(piece, {'IDENTITY': (l, t), 'ROTATE90': (t, h - r), 'ROTATE180': (w - r, h - b),
                                 'ROTATE270': (w - b, l)}[rotation])

    def picture(self, whole=True, dirty=None, moves=(), turned=True, spare=0):
        """One present. whole: the driver owes a complete picture, whatever the rectangles say."""
        image, rows, pitch = self.image(turned, spare)
        w, h = image.size
        dirty = [(0, 0, w, h)] if dirty is None else dirty
        self.send(rows, pitch, dirty, moves, turned)
        for r in [(0, 0, w, h)] if whole else [m[2:] for m in moves] + list(dirty):
            self.paint(image, r, turned)
        self.look()

    def send(self, rows, pitch, *how, **more):
        at = self.d.picture(rows)
        self.d.present(at, pitch, *how, **more)
        self.m.unblock(at)

    def counts(self):
        s = self.card.keys[(SERVICE + '\\Record').lower()].get('Counts')
        return struct.unpack(f'<{len(s[1]) // 4}i', s[1]) if s else None

    def record(self, name):
        return self.card.keys[(SERVICE + '\\Record').lower()][name][1]

    def stage(self, name):
        return struct.unpack('<I', self.record(name))[0]

    def latch(self):
        return latch(self.card)

    def shut_down(self):
        """The kernel tells it at the beginning; the screen is switched off at the end."""
        self.m.power(0)
        need(not self.d.power('PowerDeviceD3'), 'D3')


def latch(card):
    return dict(zip(LATCH_FIELDS, struct.unpack('<10I', card.files[LATCH][:40])))


# -------------------------------------------------------------------- the picture

def eye(hw, size):
    """What the panel makes of the picture: even steps from edge to edge, and nothing from outside of the picture."""
    for across, n, count in ((True, size[0], W), (False, size[1], H)):
        places = hw.places(across)                              # looks itself for pixels from outside
        need(places[0][0] == 0 and places[0][3] == 0, 'the edge is not at the edge')
        at = [(a * f + b * s) / 128 for a, f, b, s in places]
        need(all(0 <= y - x <= 1 for x, y in zip(at, at[1:])), 'jumps')
        if size == (W, H):
            need(at == list(range(count)), 'the panel\'s own size is not one to one')
        elif 2 * n == count:
            need(places == [(i // 2, 128, i // 2, 0) for i in range(count)], 'not every pixel twice')
        else:
            worst = max(abs(v - i * (n - 1) / (count - 1)) for i, v in enumerate(at))
            need(worst < 0.6, f'{worst:.2f} pixels away')
            need(at[-1] > n - 1.6, 'the last pixels are missing')


def sizes(index):
    """One size in all four directions: whole pictures, pieces, moves, other line distances, and what the panel makes of it."""
    size, pictures = SIZES[index], 0
    s = Session(seed=index + 1).up()
    for rotation in ROTATIONS:
        s.choose(size, rotation)
        s.shown(size)
        eye(s.hw, size)
        s.picture()                                             # the first one after a change is complete, even if
        w, h = s.source()
        s.choose(size, rotation)
        s.picture(dirty=[(5, 5, 6, 6)])                         # Windows names only one pixel
        s.picture(whole=False, dirty=[])
        for _ in range(3):
            rects = []
            for _ in range(s.rng.randrange(1, 12)):
                x, y = s.rng.randrange(-40, w), s.rng.randrange(-40, h)
                rects.append((x, y, x + s.rng.choice([1, 3, 16, 17, 90, w]), y + s.rng.choice([1, 2, 32, 33, 200])))
            moves = [(7, 9, *rects.pop())]
            s.picture(False, rects, moves, spare=s.rng.choice([0, 4, 64, 256, 1000]))
            pictures += 1
        s.picture(False, [(w - 1, h - 1, w, h), (0, 0, 1, 1), (w - 1, 0, w, 1), (0, h - 1, 1, h), (9, 9, 9, 20), (30, 9, 20, 20)])
        if rotation != 'IDENTITY':                              # already turned by Windows
            s.picture(False, [(0, 0, *size), ], turned=False)
        pictures += 5
    s.shut_down()
    s.shown((W, H))
    need(s.hw.picture() == bytes(BYTES), 'not black at the end')
    return dict(size=size, pictures=pictures, stack=s.m.deepest)


# -------------------------------------------------------------------- the start

def start():
    """The first picture stays until Windows wants another; in the panel's own size no window register is ever written."""
    hw = Hardware()
    before = hw.frame
    s = Session(hardware=hw)
    need(not s.d.load(), 'DriverEntry')
    need(s.latch()['open'] == 1 and s.latch()['at'] == 2, f'the latch: {s.latch()}')
    need([s.stage(n) for n in ('DriverEntry', 'Later', 'AddDevice')] == [0, V['STATUS_PLUGPLAY_NO_DEVICE'], V['STATUS_PENDING']],
         'the record before the device comes')
    s.d.bring_up()
    need(s.stage('AddDevice') == s.stage('StartDevice') == 0 and s.stage('Unload') == V['STATUS_PENDING'], 'the record after it')
    need(hw.picture() == before, 'the first picture is gone too early')
    need(s.latch()['at'] == 3, 'the latch does not know that the device has started')
    status, modes = s.d.monitor_modes()
    need(not status and modes.sizes() == [(W, H)], 'the monitor has to have one mode, or its settings are lost')
    n = VidPn()
    s.d.ask(n, 'NOPIVOT')
    need(n.lists() == (SIZES, [(W, H)]), f'the lists: {n.lists()}')
    s.choose((W, H)).picture()
    s.picture(False, [(100, 100, 200, 300)])
    s.shut_down()
    s.d.stop()
    s.d.ddi('RemoveDevice', s.d.context)
    s.d.unload()
    need({r for r, _ in hw.writes} <= {0x040, 0x042} and hw.taken == 0, 'it wrote to the window')
    need(hw.frame == bytes(BYTES), 'not black at the end')
    need(s.latch()['open'] == 0, 'the latch is still open')
    return dict(latch=s.latch(), calls=len(s.m.calls))


def no_device():
    """The kernel has no memory for the wish to stay, and unloads the driver: Microsoft's takes the screen, and nothing is held
    against this one in the next start."""
    s = Session(no_room=True)
    need(not s.d.load(), 'DriverEntry')                         # unloads it, and looks for what is left over
    need(s.stage('Unload') == V['STATUS_PLUGPLAY_NO_DEVICE'] and s.stage('AddDevice') == V['STATUS_PENDING'], 'the record')
    need(s.latch()['open'] == 0, 'the latch stays open')
    need({r for r, _ in s.hw.writes} <= {0x040, 0x042}, 'it touched the screen')
    s = Session(s.card).up()
    need(s.stage('Unload') == V['STATUS_PENDING'], 'the record still tells of the start before')
    s.choose((W, H)).picture()
    return {}


def refusals():
    """Everything that is not as on this tablet: no start, nothing left over, nothing written to the window."""
    done = []

    def no(what, hardware=None, card=None, name='\\Driver\\BasicDisplay', reg=None, status=None, **knobs):
        s = Session(card, hardware, **knobs)
        if reg:
            s.d.refuse_registration = reg
        before = s.hw.frame
        said = s.d.load(name)                                   # looks itself for what is left over
        need(not good(said) and (not status or said == V[status]), f'{what}: DriverEntry says {said:#x}')
        need({r for r, _ in s.hw.writes} <= {0x040, 0x042} and s.hw.frame == before, f'{what}: it touched the screen')
        need(LATCH not in s.card.files or not s.card.files[LATCH] or not s.latch()['open'], f'{what}: the latch stays open')
        done.append(what)

    no('another name', name='\\Driver\\mochadisp', status='STATUS_OBJECT_NAME_INVALID')
    no('no device', card=Card().key(SERVICE), status='STATUS_NO_SUCH_DEVICE')
    for number in (14393, 15034, 15063):
        no(f'Windows {number}', build=number, status='STATUS_REVISION_MISMATCH')
    no('another processor', cpu=uc.arm_const.UC_CPU_ARM_CORTEX_A9, status='STATUS_NOT_SUPPORTED')
    for r, v in FIRST.items():
        if r in (0x700, 0x703, 0x704, 0x705, 0x706, 0x70a):
            no(f'register {r:#x}', Hardware(**{f'r{r:x}': v ^ 0x100}))
    no('another start address', Hardware(r800=0xfa000000))
    for what in ('clock', 'reset', 'power'):
        for bit in ((18,) if what == 'power' else (27, 28)):
            hw = Hardware()
            setattr(hw, what, getattr(hw, what) ^ 1 << bit)
            no(f'{what} bit {bit}', hw, status='STATUS_DEVICE_POWERED_OFF')
    for i, v in ((0, 0x7f000000), (0, 0xfb000800), (0, 0x1fb000000), (1, 2048), (2, 1536), (3, 1600)):
        hw = Hardware()
        hw.boot = hw.boot[:i] + (v,) + hw.boot[i + 1:]
        no(f'first picture, {i}: {v:#x}', hw)
    hw = Hardware()
    hw.boot = None
    no('no first picture, no name', hw)
    for i, name in enumerate(('Xiaomi Mi Pad 2', 'Xiaomi Mi', 'Virtual Machine')[1:]):
        hw = Hardware()
        hw.boot = None
        no(f'no first picture, another name {i}', hw, new_card().key(r'\Registry\Machine\System\HardwareConfig\Current',
                                                                     SystemProductName=(1, (name + '\0').encode('utf-16le'))))
    broken = new_card()
    broken.broken = 0xc0000022
    no('the file cannot be opened', card=broken)
    broken = new_card()
    broken.read_only = True
    no('the card cannot be written', card=broken)
    no('dxgkrnl refuses', reg=0xc0000059)
    return dict(refused=len(done))


def by_name():
    """Windows does not know the first picture: then the name of the machine and the controller itself have to do."""
    hw = Hardware()
    hw.boot = None
    card = new_card().key(r'\Registry\Machine\System\HardwareConfig\Current',
                          SystemProductName=(1, 'Xiaomi Mi Pad A0101\0'.encode('utf-16le')))
    s = Session(card, hw)
    need(not s.d.load(), 'DriverEntry')
    s.d.info = (0, 0, 0, 0, 0, 0xffffffff, 0)
    s.d.bring_up()
    need(s.d.told == [1], 'no panel')
    s.choose((960, 1280)).picture()
    return {}


def wrong_picture():
    """dxgkrnl hands over another picture than the one that was found: it is not taken, and the latch stays open."""
    for i, v in ((0, 1024), (1, 768), (2, 4096), (4, 0xfa000000)):
        s = Session()
        need(not s.d.load(), 'DriverEntry')
        s.d.info = s.d.info[:i] + (v,) + s.d.info[i + 1:]
        before = s.hw.frame
        s.d.bring_up()
        need(not s.d.told and s.d.children_say()[2] == 0, 'a panel without a picture')
        need(not s.d.commit(s.d.network((1200, 1600))), 'the commit')           # Windows goes on, without a picture
        s.d.visible(1)
        need(s.hw.picture() == before and s.hw.taken == 0, 'it touched the screen')
        s.shut_down()
        need(s.latch()['open'] == 1, 'an end without a picture is no good end')
        need(Session(s.card).d.load() == REFUSED, 'it tries once more')
    return {}


def shortage():
    """No memory, no mapping, no thread, no callback: at every single place."""
    places = {}
    for what in ('pool_fails', 'maps_fail'):
        for n in range(1, 40):
            s = Session(**{what: n})
            status = s.d.load()
            if good(status):
                status = s.d.add()
                if good(status):
                    s.d.meet()
                    status = s.d.start()
                    if good(status):
                        s.d.take()
                        if s.d.told:
                            s.choose((1200, 1600)).picture()
                        s.shut_down()
                    s.d.ddi('RemoveDevice', s.d.context)
                s.d.unload()
            if getattr(s.m, what):
                break                                           # there is no such place any more
        places[what] = n - 1
        need(3 <= n < 39, f'{what}: {n}')
    for knob in ('no_threads', 'no_callbacks'):
        s = Session(**{knob: True})
        need(not s.d.load() and not s.d.add() and not s.d.meet(), 'up to the start')
        need(not good(s.d.start()), f'{knob}: it starts all the same')
        s.d.ddi('RemoveDevice', s.d.context)
        s.d.unload()
    s = Session(slow_dxgkrnl=True).up()
    s.choose((W, H)).picture()
    return places


# -------------------------------------------------------------------- what can go wrong with a picture

def faults():
    """The memory of the desktop picture is gone half-way: no blue screen, and the next picture is complete."""
    count = 0
    for rotation in ROTATIONS:
        s = Session().up().choose((960, 1280), rotation)
        s.picture()
        image, rows, pitch = s.image()
        pages = -(-len(rows) // PAGE)
        base = s.m.places
        s.m.places += (pages + 1) * PAGE
        s.m.u.mem_map(base, pages // 2 * PAGE, RO)              # the second half is not there
        s.m.u.mem_write(base, rows[:pages // 2 * PAGE])
        s.d.present(base, pitch, [(0, 0, *image.size)])
        s.d.present(base, pitch, [], [(0, 0, 0, 0, *image.size)])
        need(s.m.faults == 2, f'{s.m.faults} faults')
        s.picture(whole=True, dirty=[])                         # nothing named, everything drawn
        s.picture(whole=False, dirty=[(1, 1, 50, 50)])
        count += s.m.faults
    for bad in (dict(source=1), dict(bpp=2)):
        s.send(rows, pitch, status=V['STATUS_INVALID_PARAMETER'], **bad)
    s.d.present(0, pitch, status=V['STATUS_INVALID_PARAMETER'])
    s.send(rows, pitch - 4, status=V['STATUS_INVALID_PARAMETER'])
    s.look()
    return dict(faults=count)


def hidden():
    """Not visible, asleep, no network: black, and nothing is drawn; afterwards the picture is complete."""
    s = Session().up().choose((1080, 1440), 'ROTATE90')
    s.picture()

    def ignored():
        image, rows, pitch = s.image()
        s.send(rows, pitch, [(0, 0, *image.size)])
        s.black()
        s.look()
    s.d.visible(0)
    ignored()
    need(not s.d.visible(1, V['D3DDDI_ID_ALL']), 'all sources')
    s.picture(dirty=[])
    need(s.d.visible(1, 1) == V['STATUS_INVALID_PARAMETER'], 'another source')
    need(not s.d.power('PowerDeviceD3'), 'D3')
    s.shown((W, H))
    ignored()
    need(not s.d.power('PowerDeviceD3'), 'D3 once more')
    need(not s.d.power('PowerDeviceD0'), 'D0')
    s.shown((1080, 1440))
    ignored()
    s.d.visible(1)
    s.picture(dirty=[])
    need(not s.d.power('PowerDeviceD0') and not s.d.power('PowerDeviceD3', 0), 'the panel alone')
    s.picture(False, [(3, 3, 700, 9)])
    need(not s.d.commit(VidPn(())), 'an empty network')
    ignored()
    s.choose((1536, 2048)).picture()
    n = s.d.network((1536, 2048))                               # turned without a change of the size
    n.set_path('ContentTransformation.Rotation', V['D3DKMDT_VPPR_ROTATE180'])
    need(not s.d.update_path(n), 'the turn')
    s.rotation = 'ROTATE180'
    s.picture(dirty=[])
    need(not s.d.commit(s.d.network((600, 800)), flags=1 << 1) and s.hw.size() == (W, H), 'a panel that is off')
    return {}


def stuck():
    """The controller does not take the new size: the commit fails, and the panel's own size goes on to work."""
    s = Session().up().choose((W, H))
    s.picture()
    s.hw.stuck = True
    before = s.m.now
    status = s.d.commit(s.d.network((960, 1280)))
    need(status == V['STATUS_IO_TIMEOUT'], f'the commit says {status:#x}')
    need((s.m.now - before) / 1e7 < 1, 'it waits too long')
    s.hw.stuck = False
    s.choose((W, H)).picture()
    s.shown((W, H))
    s.choose((960, 1280)).picture()
    s.shown((960, 1280))
    return {}


def refused_networks():
    """Networks that Windows should not ask for: an error, and the picture stays as it is."""
    s = Session().up().choose((1200, 1600))
    s.picture()
    frame = s.frame
    want = {}
    for field, value, status in (
            ('ContentTransformation.Scaling', V['D3DKMDT_VPPS_CENTERED'], 'VIDPN_MODALITY_NOT_SUPPORTED'),
            ('ContentTransformation.Scaling', V['D3DKMDT_VPPS_CUSTOM'], 'VIDPN_MODALITY_NOT_SUPPORTED'),
            ('ContentTransformation.Rotation', V['D3DKMDT_VPPR_UNPINNED'], 'VIDPN_MODALITY_NOT_SUPPORTED'),
            ('GammaRamp.Type', V['D3DDDI_GAMMARAMP_RGB256x3x16'], 'GAMMA_RAMP_NOT_SUPPORTED'),
            ('VidPnTargetColorBasis', V['D3DKMDT_CB_SRGB'], 'INVALID_COLORBASIS')):
        n = s.d.network((960, 1280))
        n.set_path(field, value)
        for how in (s.d.commit, s.d.update_path):
            said = how(n)
            need(said == V['STATUS_GRAPHICS_' + status], f'{field} {value}: {said:#x}')
        want[field] = status
    need(s.d.commit(s.d.network((960, 1280)), source=1) == V['STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_SOURCE'], 'source 1')
    n = s.d.network((960, 1280))
    m = bytearray(n.sets['source', 0].modes[n.sets['source', 0].pinned])
    put(m, L['D3DKMDT_VIDPN_SOURCE_MODE']['Format.Graphics.PrimSurfSize'], 1024, 768, 1024, 768)
    n.sets['source', 0].modes[n.sets['source', 0].pinned] = m
    need(s.d.commit(n) == V['STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_SOURCE_MODE'], 'a size that is not in the list')
    s.shown((1200, 1600))
    s.frame = frame
    s.look()
    two = VidPn(((0, 0), (0, 1)))
    need(s.d.supported(two) == (0, 0) and s.d.supported(None) == (0, 1), 'two panels for one desktop')
    for name in ('STRETCHED', 'ASPECTRATIOCENTEREDMAX', 'NOTSPECIFIED', 'UNINITIALIZED'):
        n = s.d.network((960, 1280))
        n.set_path('ContentTransformation.Scaling', V['D3DKMDT_VPPS_' + name])
        need(not s.d.commit(n), name)
        s.size = (960, 1280)                                    # Windows need not hide the desktop before
        s.black()
        s.look()
        s.picture()
    return dict(checked=len(want) + 6)


# -------------------------------------------------------------------- ends and new beginnings

def handover():
    """Another display driver takes the screen and gives it back; the device stops, starts and goes."""
    s = Session().up().choose((768, 1024), 'ROTATE270')
    s.picture()
    left = s.d.let_go()
    need(left == (W, H, W * 4, 21, s.hw.base, 0xffffffff, 0, b'\xee' * 128), f'it leaves {left}')
    s.shown((W, H))
    need(s.hw.frame == bytes(BYTES) and s.hw.base not in [p for p, _ in s.hw.mapped.values()], 'it keeps the screen')
    need(s.d.told == [1, 0] and s.d.children_say()[2] == 0 and not s.m.sleep_blocks, 'the panel is still there')
    need(s.d.let_go()[0] == 0 and s.d.told == [1, 0], 'it gives away what it does not have')
    image, rows, pitch = s.image()
    s.send(rows, pitch, [(0, 0, *image.size)])                  # one that was on its way
    s.d.take(0, 0, (1024, 768, 4096, 21, s.hw.base, 0, 0))
    need(s.d.told == [1, 0], 'a picture of another size')
    s.d.take(0, 0, (0,) * 7)
    need(s.d.told == [1, 0], 'no picture at all')
    s.d.take(0, 0)
    need(s.d.told == [1, 0, 1], 'it does not take the screen back')
    s.d.take(0, 0)
    need(s.d.told == [1, 0, 1] and len(s.m.sleep_blocks) == 1, 'it takes it twice')
    s.choose((1200, 1600)).picture()
    status, info = s.d.release(0x77)
    need(not status and info == (W, H, W * 4, 21, s.hw.base, 0x77, 0), f'it gives {info}')
    s.shown((W, H))
    need(not s.m.threads and not s.m.callbacks and s.latch()['open'] == 0, 'the device has not stopped')
    need(not s.d.start(), 'it does not start again')
    need(s.latch()['open'] == 1, 'the latch is not open')
    s.d.take(1, 1)
    need(s.d.told == [1, 0, 1] and s.d.children_say()[2] == 1, 'quiet')
    s.choose((600, 800)).picture()
    need(s.d.add() == V['STATUS_DEVICE_ALREADY_ATTACHED'], 'a second device')
    need(not s.d.ddi('RemoveDevice', s.d.context), 'RemoveDevice')
    s.d.unload()
    s.shown((W, H))
    return {}


def crash():
    """A blue screen: dxgkrnl asks for the screen in the middle of whatever was going on, with interrupts off."""
    a = L['KMDDOD_INITIALIZATION_DATA']
    need(a, 'no table')
    for rotation in ROTATIONS:
        for size in ((1200, 1600), (W, H)):
            s = Session(seed=7).up().choose(size, rotation)
            s.picture()
            s.m.irql = 31
            flags, out = s.m.block(b'\0' * 4), s.m.block(b'\0' * 12)
            status = s.m.call('SystemDisplayEnable', s.d.table['SystemDisplayEnable'], s.d.context, 0xffffffff, flags, out, out + 4,
                              out + 8)
            w, h, form = struct.unpack('<3I', s.m.read(out, 12))
            s.m.now += 200000
            need(not status and form == V['D3DDDIFMT_X8R8G8B8'] and s.hw.size() == (W, H), f'{status:#x} {w}x{h} {form}')
            s.size, s.rotation = (W, H), rotation
            need((w, h) == s.source(), f'{w}x{h}')
            s.black()
            s.look()
            for x, y, cw, ch in ((0, 0, w, 40), (w - 30, h - 20, 30, 20), (w - 10, h - 5, 64, 64), (100, 200, 1, 300)):
                data = noise(s.rng, cw * ch * 4)
                at = s.m.block(data, RO)
                s.m.call('SystemDisplayWrite', s.d.table['SystemDisplayWrite'], s.d.context, at, cw, ch, cw * 4, x, y)
                piece = Image.new('RGBA', (w, h))
                piece.paste(Image.frombytes('RGBA', (cw, ch), data), (x, y))
                s.paint(piece, (x, y, x + cw, y + ch))
            s.look()
    s.m.call('ResetDevice', s.d.table['ResetDevice'], s.d.context)
    s = Session()
    need(not s.d.load() and not s.d.add() and not s.d.meet() and not s.d.start(), 'the start')
    s.m.irql = 31
    status = s.m.call('SystemDisplayEnable', s.d.table['SystemDisplayEnable'], s.d.context, 0xffffffff, out, out, out + 4, out + 8)
    need(not good(status), 'a screen that is not there yet')
    return {}


# -------------------------------------------------------------------- the latch

def begin(card, **knobs):
    """The next start. Returns the session, or None if the latch leaves it to Microsoft's driver."""
    s = Session(card, **knobs)
    status = s.d.load()
    if status == REFUSED:
        return None
    need(not status, f'{status:#x}')
    s.d.bring_up()
    return s


def runs(s, seconds, size=None):
    """Somebody works with it: a change now and then."""
    if size:
        s.choose(size).picture()
    image, rows, pitch = s.image()
    at = s.d.picture(rows)
    for _ in range(int(seconds // 5)):
        s.m.sleep(5)
        s.d.present(at, pitch, [(0, 0, 9, 9)])
    s.m.unblock(at)
    s.m.sleep(seconds % 5)


def first_time():
    """A build that has never gone well for a minute gets one try."""
    card = new_card()
    s = begin(card)                                             # hangs at once, before any picture
    need(latch(card)['open'] == 1 and not latch(card)['proven'], 'the first start')
    for n in (1, 2, 3):
        need(begin(card) is None and latch(card)['refused'] == n, 'it tries again')
    del card.files[LATCH]
    s = begin(card)
    need(s, 'the file is gone, but it does not try')
    runs(s, 40, (W, H))                                         # black, although it draws; 40 seconds, then the power is cut
    need(latch(card)['at'] == 4 and not latch(card)['proven'], f'{latch(card)}')
    need(begin(card) is None, 'it tries again')
    card = new_card()
    card.files[LATCH] = struct.pack('<9I', 0x504d444d, 0x1234, 1, 2, 0, 3, 0, 0x3e, 5).ljust(4096, b'\0')
    s = begin(card)
    need(s and latch(card)['blocked'] == 0, 'the history of another build')
    s.choose((W, H)).picture()
    s.m.sleep(6)
    s.shut_down()
    need(latch(card)['open'] == 0, 'a short, orderly session')
    need(begin(card), 'no second start')
    return {}


def later():
    """A build that is known to work: a hang costs nothing but the start, three in a row bring Microsoft's driver once."""
    card = new_card()
    runs(begin(card), 70, (W, H))
    need(latch(card)['proven'] == 1 and latch(card)['good'] == 1, f'{latch(card)}')
    for n in (2, 3):
        s = begin(card)
        need(s and latch(card)['open'] == n, f'start {n}: {latch(card)}')
        s.choose((W, H)).picture()
        s.m.sleep(9)
    need(begin(card) is None, 'the fourth start is not Microsoft\'s')
    s = begin(card)
    need(s, 'and then?')
    runs(s, 310, (W, H))
    need(latch(card)['open'] == 0, 'after five minutes')
    need(begin(card), 'the next start')
    return {}


def one_size():
    """A size that makes trouble is not offered any more; the others are."""
    card = new_card()
    s = begin(card)
    runs(s, 310, (W, H))
    need(latch(card)['open'] == 0, 'closed')
    writes = card.writes
    n = s.d.network((960, 1280))
    s.d.commit(n)                                               # black: the power is cut right now
    need(card.writes == writes + 1 and latch(card)['open'] == 1 and latch(card)['mode'] == 3, f'{latch(card)}')
    need(s.hw.taken == 1, 'the switch')
    s = begin(card)
    offered = VidPn()
    s.d.ask(offered, 'NOPIVOT')
    need(offered.lists()[0] == [x for x in SIZES if x != (960, 1280)], f'{offered.lists()[0]}')
    try:
        s.d.network((960, 1280))
        raise Wrong('the size is still there')
    except LookupError:
        pass
    n = s.d.network((1200, 1600))                               # it cannot be forced either
    m = bytearray(n.sets['source', 0].modes[n.sets['source', 0].pinned])
    put(m, L['D3DKMDT_VIDPN_SOURCE_MODE']['Format.Graphics.PrimSurfSize'], 960, 1280, 960, 1280)
    n.sets['source', 0].modes[n.sets['source', 0].pinned] = m
    need(s.d.commit(n) == V['STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_SOURCE_MODE'], 'forced')
    runs(s, 40, (1200, 1600))                                   # good for half a minute, then the power fails
    need(latch(card)['good'] & 2, 'good')
    s = begin(card)
    need(s and not latch(card)['blocked'] & 2, 'a good size is blocked after one failure')
    runs(s, 10, (1200, 1600))
    need(begin(card) is None, 'the fourth start is not Microsoft\'s')
    need(latch(card)['blocked'] == 1 << 3 | 1 << 1, f'twice in a row, but still there: {latch(card)}')
    s = begin(card)
    s.choose((W, H)).picture()
    s.shut_down()
    need(latch(card)['open'] == 0, 'closed')
    for blocked in (0x3e, 0xffffffff):                          # all of them: only the panel's own size is left
        l = latch(card)
        card.files[LATCH] = struct.pack('<10I', *{**l, 'blocked': blocked}.values()).ljust(4096, b'\0')
        s = begin(card)
        n = VidPn()
        s.d.ask(n, 'NOPIVOT')
        need(n.lists()[0] == [(W, H)], 'all blocked')
        s.choose((W, H)).picture()
        s.shut_down()
    return {}


def endings():
    """Shutdown, restart that is called off, a slow card, the card pulled out."""
    card = new_card()
    s = begin(card)
    runs(s, 20, (1080, 1440))
    s.m.power(0)
    need(latch(card)['open'] == 0 and latch(card)['mode'] == 0, 'the end is not on the card in time')
    runs(s, 20)
    need(latch(card)['open'] == 0, 'it opens the session again')
    s.m.power(1)
    s.m.sleep(1)
    need(latch(card)['open'] == 1, 'the session goes on, and the card does not know it')
    s.shut_down()
    need(latch(card)['open'] == 0, 'the second end')
    s = begin(card, slow_card=2)
    before = s.m.now
    s.choose((960, 1280))
    need((s.m.now - before) / 1e7 < 0.8, f'the change takes {(s.m.now - before) / 1e7:.1f} s with a slow card')
    s.picture()
    before = s.m.now
    s.m.power(0)
    need(latch(card)['open'] == 0 and (s.m.now - before) / 1e7 < 7, 'the end with a slow card')
    s = begin(card)
    s.choose((960, 1280)).picture()
    card.broken = 0xc000009c                                    # the card does not answer any more
    s.m.sleep(100)
    s.choose((1200, 1600)).picture()
    s.shut_down()
    card.broken = 0
    need(latch(card)['open'] == 1 and not latch(card)['proven'], 'what the card did not hear of cannot be on it')
    need(begin(card) is None, 'an end that the card does not know is no end')
    card = new_card()
    s = begin(card)                                             # an end without any picture
    s.choose((W, H))
    s.shut_down()
    need(latch(card)['open'] == 1, 'no picture, but it counts as gone well')
    return {}


# -------------------------------------------------------------------- everything together

def life(seed):
    """A long session with everything in any order; the threads take turns by chance."""
    s = Session(seed=seed).up().choose((W, H))
    s.picture()
    rng, done = s.rng, {}
    owed = False                                                # a complete picture

    def change():
        nonlocal owed
        s.choose(rng.choice(SIZES), rng.choice(list(ROTATIONS)))
        owed = True

    def draw():
        nonlocal owed
        w, h = s.source()
        rects = [(x, y, x + rng.randrange(1, 300), y + rng.randrange(1, 300)) for x, y in
                 ((rng.randrange(w), rng.randrange(h)) for _ in range(rng.randrange(5)))]
        s.picture(owed, rects)
        owed = False

    def sleep():
        nonlocal owed
        s.d.power('PowerDeviceD3')
        s.m.sleep(rng.random())
        s.d.power('PowerDeviceD0')
        s.d.visible(1)
        s.black()
        owed = True

    def lend():
        nonlocal owed
        s.d.let_go()
        s.m.sleep(rng.random())
        s.d.take(0, 0)
        change()

    def wait():
        s.m.sleep(rng.choice([0.01, 1, 6, 40]))
        s.hw.int_status |= rng.choice([0, 0x100])

    for _ in range(45):
        what = rng.choice([change, draw, draw, draw, wait, wait, sleep, lend])
        what()
        done[what.__name__] = done.get(what.__name__, 0) + 1
    s.shown(s.size)
    s.m.power(0)
    counts = s.counts()
    need(counts[3] == counts[6] == 0 and counts[2] >= 0 and counts[9] == 1, f'the record: {counts}')
    s.d.stop()
    s.d.ddi('RemoveDevice', s.d.context)
    s.d.unload()
    need(s.latch()['open'] == 0 and s.latch()['blocked'] == 0, f'{s.latch()}')
    return done


PARTS = {**{f'size {w}x{h}': (sizes, i) for i, (w, h) in enumerate(SIZES)}, 'start': (start,), 'no device': (no_device,), 'refusals': (refusals,),
         'by name': (by_name,), 'wrong picture': (wrong_picture,), 'shortage': (shortage,), 'faults': (faults,), 'hidden': (hidden,),
         'stuck': (stuck,), 'refused networks': (refused_networks,), 'handover': (handover,), 'crash': (crash,),
         'first time': (first_time,), 'later': (later,), 'one size': (one_size,), 'endings': (endings,),
         **{f'life {n}': (life, n) for n in range(1, 5)}}


def play(name, driver):
    global DRIVER
    DRIVER = driver
    function, *args = PARTS[name]
    began = time.monotonic()
    result = function(*args)
    return dict(part=name, seconds=round(time.monotonic() - began, 1), **result)


def main():
    driver, *names = sys.argv[1:]
    for name in names or PARTS:
        try:
            print(json.dumps(play(name, driver)), flush=True)
        except (Wrong, LookupError) as e:
            raise SystemExit(f'FAIL: {name}: {e}')


if __name__ == '__main__':
    main()
