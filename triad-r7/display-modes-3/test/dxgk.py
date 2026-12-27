"""The part of dxgkrnl that a display-only driver talks to: registration, one device, and the "video present networks" with their
lists of modes. It keeps books: whatever a driver acquires it has to give back, once, and what is pinned must not be replaced.
The order of the calls is that of dxgkrnl 15035, and so is the private interface of the driver with the name BasicDisplay.

The same class serves Microsoft's BasicDisplay.sys of that build, which shows that it is close enough to Windows."""
import struct

import layout
from world import IMAGE, RO, RW, Machine, Wrong

L, V, _TABLES = layout.ask()
FIRST_PICTURE = bytes.fromhex('2bbeea2b095a6448bfed4cc3896e04a0')   # the GUID as it lies in dxgkrnl.sys, at 0x3a150
SCALINGS = {'IDENTITY': 1, 'CENTERED': 2, 'STRETCHED': 4, 'ASPECTRATIOCENTEREDMAX': 8, 'CUSTOM': 16}     # bit in ScalingSupport
ROTATIONS = {'IDENTITY': 1, 'ROTATE90': 2, 'ROTATE180': 4, 'ROTATE270': 8}      # and 16, "no offset", has to be there, too
REQUIRED = ['AddDevice', 'StartDevice', 'StopDevice', 'RemoveDevice', 'DispatchIoRequest', 'QueryChildRelations', 'QueryChildStatus',
            'QueryDeviceDescriptor', 'SetPowerState', 'ResetDevice', 'Unload']      # else dxgkrnl 15035 refuses the driver
PATH, SOURCE, TARGET, MONITOR, SIGNAL = (L[n] for n in ('D3DKMDT_VIDPN_PRESENT_PATH', 'D3DKMDT_VIDPN_SOURCE_MODE',
                                                        'D3DKMDT_VIDPN_TARGET_MODE', 'D3DKMDT_MONITOR_SOURCE_MODE',
                                                        'D3DKMDT_VIDEO_SIGNAL_INFO'))


def good(status):
    return not status >> 31


def put(data, at, *values):
    struct.pack_into(f'<{len(values)}I', data, at, *(v & 0xffffffff for v in values))


def get(data, at, n=1):
    v = struct.unpack_from(f'<{n}I', data, at)
    return v if n > 1 else v[0]


class ModeSet:
    def __init__(self, kind, owner, id_):
        self.kind, self.owner, self.id, self.modes, self.pinned, self.assigned = kind, owner, id_, [], None, False
        self.bytes = {'source': SOURCE, 'target': TARGET, 'monitor': MONITOR}[kind]['']

    def sizes(self):
        at = SOURCE['Format.Graphics.PrimSurfSize'] if self.kind == 'source' else \
            TARGET['VideoSignalInfo'] + SIGNAL['ActiveSize']
        return [get(m, at, 2) for m in self.modes]


class VidPn:
    def __init__(self, paths=((0, 0),)):
        self.paths = []
        for s, t in paths:
            p = bytearray(PATH[''])
            put(p, PATH['VidPnSourceId'], s)
            put(p, PATH['VidPnTargetId'], t)
            put(p, PATH['ImportanceOrdinal'], 1)
            put(p, PATH['ContentTransformation.Scaling'], V['D3DKMDT_VPPS_UNPINNED'])
            put(p, PATH['ContentTransformation.Rotation'], V['D3DKMDT_VPPR_UNPINNED'])
            put(p, PATH['VidPnTargetColorBasis'], V['D3DKMDT_CB_SCRGB'])
            put(p, PATH['GammaRamp.Type'], V['D3DDDI_GAMMARAMP_DEFAULT'])
            self.paths.append(p)
        self.sets = {('source', s): ModeSet('source', self, s) for s, _ in paths}
        self.sets.update({('target', t): ModeSet('target', self, t) for _, t in paths})

    def set_path(self, name, value, n=0):
        put(self.paths[n], PATH[name], value)

    def pin(self, kind, size):
        s = self.sets[kind, 0]
        s.pinned = s.sizes().index(size)

    def lists(self):
        return self.sets['source', 0].sizes(), self.sets['target', 0].sizes()


class Dxgk:
    def __init__(self, machine):
        self.m, self.loaded, self.table, self.handles, self.out = machine, False, None, {}, {}
        self.later = []
        machine.dxgk = self
        self.info = (1536, 2048, 6144, 21, machine.hardware.base, 0xffffffff, 0)        # the first picture, as Windows knows it
        self.refuse_registration, self.connected, self.told = 0, None, []
        self.interfaces = {}
        for name in ('DXGK_VIDPN_INTERFACE', 'DXGK_VIDPNTOPOLOGY_INTERFACE', 'DXGK_VIDPNSOURCEMODESET_INTERFACE',
                     'DXGK_VIDPNTARGETMODESET_INTERFACE', 'DXGK_MONITORSOURCEMODESET_INTERFACE', 'DXGKRNL_INTERFACE'):
            self.interfaces[name] = self.functions(name)

    def functions(self, name):
        data = bytearray(L[name][''])
        kind = {'DXGK_VIDPNSOURCEMODESET_INTERFACE': 'source', 'DXGK_VIDPNTARGETMODESET_INTERFACE': 'target',
                'DXGK_MONITORSOURCEMODESET_INTERFACE': 'monitor'}.get(name)
        for f, at in L[name].items():
            if f in ('', 'Size', 'Version', 'DeviceHandle'):
                continue
            answer = getattr(self, f, None)
            if answer and kind:
                handler = lambda t, a=answer, k=kind: a(t, k)
            else:
                handler = answer or (lambda t, f=f: self.m.wrong(f'{f} has no answer here'))
            put(data, at, self.m.stub(f, handler))
        if name == 'DXGK_VIDPN_INTERFACE':
            put(data, 0, 1)
        if name == 'DXGKRNL_INTERFACE':
            put(data, 0, len(data), 0x700a, 0xd0d0)
        return self.m.block(data, RO)

    # ---------------------------------------------------------------- registration

    def control(self, code, out, size):
        if size != 4:
            self.m.wrong('a buffer of another size')
        if code == 0x230043:
            self.m.write(out, struct.pack('<I', self.m.stub('DxgkInitializeDisplayOnly', self.initialize)))
        elif code == 0x232063:
            self.m.write(out, struct.pack('<I', self.m.stub('root device', lambda t: 0)))
        else:
            return V['STATUS_NOT_SUPPORTED']
        return 0

    def initialize(self, t):
        driver, path, data = t.regs[:3]
        if self.m.text(driver + L['DRIVER_OBJECT']['DriverName']) != '\\Driver\\BasicDisplay':
            self.m.wrong('dxgkrnl would not take the driver')
        size = L['KMDDOD_INITIALIZATION_DATA']['']
        raw = self.m.read(data, size)
        self.version = get(raw, 0)
        table = {f[7:]: get(raw, at) for f, at in L['KMDDOD_INITIALIZATION_DATA'].items() if f.startswith('DxgkDdi')}
        if self.version < 0x3001 or not all(table[f] for f in REQUIRED):
            return V['STATUS_INVALID_PARAMETER']
        if self.refuse_registration:
            return self.refuse_registration
        self.table, self.service = table, self.m.text(path)
        return 0

    def load(self, name='\\Driver\\BasicDisplay', service='mochadisp'):
        """Windows loads the driver. Returns what DriverEntry says."""
        def string(text):
            data = text.encode('utf-16le')
            return struct.pack('<HHI', len(data), len(data), self.m.block(data, RO))
        driver = bytearray(L['DRIVER_OBJECT'][''])
        at = L['DRIVER_OBJECT']['DriverName']
        driver[at:at + 8] = string(name)
        put(driver, L['DRIVER_OBJECT']['DriverExtension'], self.m.block(b'\0' * 64))
        self.driver = self.m.block(driver)
        path = self.m.block(string('\\REGISTRY\\MACHINE\\SYSTEM\\ControlSet001\\Services\\' + service), RO)
        status = self.m.call('DriverEntry', IMAGE + self.m.pe.OPTIONAL_HEADER.AddressOfEntryPoint, self.driver, path)
        self.m.unblock(path)
        if good(status) != bool(self.table):
            raise Wrong(f'DriverEntry says {status:#x}, but dxgkrnl has {"" if self.table else "no "}table')
        if not good(status):
            if self.later:
                raise Wrong('DriverEntry fails, but Windows would still call the driver later')
            self.left_over()
        elif not self.later and service != 'BasicDisplay':      # that one has the device. As the kernel does it: kernel.py
            self.unload()
            if not getattr(self.m, 'no_room', False):
                raise Wrong('the kernel unloads the driver at once: its own service has no device')
            return status
        for n, (routine, context) in enumerate(self.later):
            self.m.call('Later', routine, self.driver, context, n + 1)
        return status

    def left_over(self):
        """After a failure or the unloading nothing may be left."""
        m = self.m
        if m.pool or m.hardware.mapped or m.callbacks or m.sleep_blocks or [h for h in m.handles.values() if h] or m.threads:
            raise Wrong(f'left over: {len(m.pool)} pieces of pool, mappings {m.hardware.mapped}, {len(m.callbacks)} callbacks, '
                        f'{[h for h in m.handles.values() if h]}, {len(m.threads)} threads')

    # ---------------------------------------------------------------- the device

    def ddi(self, name, *args):
        status = self.m.call(name, self.table[name], *args)
        if self.out:
            raise Wrong(f'{name} has not given back {[k for k, _ in self.out.values()]}')
        for h, (kind, _) in list(self.handles.items()):
            if kind == 'new set':
                raise Wrong(f'{name} has left a list that nobody owns')
        return status

    def add(self):
        out = self.m.block(b'\0' * 4)
        status = self.ddi('AddDevice', self.m.block(b'\0' * 64), out)
        if good(status):
            self.context = self.m.peek(out)
        return status

    def interface(self, guid=FIRST_PICTURE, size=0x1c, version=1):
        """What dxgkrnl asks the driver BasicDisplay for, right after AddDevice."""
        q, room = L['QUERY_INTERFACE'], self.m.block(b'\0' * 0x1c)
        ask = bytearray(q[''])
        put(ask, q['InterfaceType'], self.m.block(guid, RO))
        struct.pack_into('<HH', ask, q['Size'], size, version)
        put(ask, q['Interface'], room)
        status = self.ddi('QueryInterface', self.context, self.m.block(ask, RO))
        return status, struct.unpack('<HH6I', self.m.read(room, 0x1c))

    def meet(self):
        status, (size, version, context, up, down, *self.private) = self.interface()
        if not good(status) or not all(self.private):
            raise Wrong(f'blue screen 0x113, 0x15: the private interface, {status:#x}')
        if (size, version, context, up, down) != (0x1c, 1, self.context, 0, 0):
            raise Wrong('the private interface is not as in BasicDisplay.sys')
        self.m.call('Look', self.private[0], self.context, self.first_picture())
        return 0

    def first_picture(self, info=None):
        return self.m.block(struct.pack('<4IQ2I', *(info or self.info)) + b'\0' * 128)

    def take(self, boot=1, quiet=0, info=None):
        self.m.call('Take', self.private[1], self.context, self.first_picture(info), boot, quiet)

    def let_go(self):
        """Another display driver comes. Returns the picture that this one leaves to it."""
        at = self.m.block(b'\xee' * 0xa0)
        self.m.call('LetGo', self.private[2], self.context, at)
        return struct.unpack('<4IQ2I128s', self.m.read(at, 0xa0))

    def DxgkCbIndicateChildStatus(self, t):
        c = L['DXGK_CHILD_STATUS']
        said = self.m.read(t.regs[1], c[''])
        if get(said, c['Type']) != V['StatusConnection'] or get(said, c['ChildUid']):
            self.m.wrong('the state of something else')
        self.connected = said[c['HotPlug.Connected']]
        self.told.append(self.connected)
        return 0

    def start(self):
        info, out = self.m.block(b'\0' * L['DXGK_START_INFO'][''], RO), self.m.block(b'\xff' * 8)
        status = self.ddi('StartDevice', self.context, info, self.interfaces['DXGKRNL_INTERFACE'], out, out + 4)
        self.sources, self.children = self.m.peek(out), self.m.peek(out + 4)
        return status

    def bring_up(self):
        """The start of Windows, up to the point where the screen is the driver's."""
        for step in (self.add, self.meet, self.start):
            status = step()
            if not good(status):
                raise Wrong(f'{step.__name__}: {status:#x}')
        self.child, status, connected = self.children_say()
        if (status, connected) != (0, 0) or self.told:
            raise Wrong('a panel before the screen is the driver\'s')
        self.take()

    def stop(self, how='StopDevice'):
        return self.ddi(how, self.context)

    def release(self, target=0):
        at = self.m.block(b'\xee' * L['DXGK_DISPLAY_INFORMATION'][''])
        status = self.ddi('StopDeviceAndReleasePostDisplayOwnership', self.context, target, at)
        return status, struct.unpack('<4IQ2I', self.m.read(at, 32))

    def unload(self):
        self.m.call('Unload', self.table['Unload'])
        self.left_over()

    def DxgkCbAcquirePostDisplayOwnership(self, t):
        """The driver with the private interface has no business here: while it starts, it gets an empty picture, and later on the
        call fails, unless the screen had been lent to the boot driver."""
        if t.name != 'StartDevice':
            return V['STATUS_INVALID_PARAMETER']
        self.m.write(t.regs[1], struct.pack('<4IQ2I', 0, 0, 0, 0, 0, 0xffffffff, 0))
        return 0

    def DxgkCbGetDeviceInformation(self, t):
        self.m.write(t.regs[1], b'\0' * L['DXGK_DEVICE_INFO'][''])
        return 0

    def children_say(self):
        """QueryChildRelations and QueryChildStatus, as dxgkrnl asks: room for the children and an empty entry at the end."""
        size = L['DXGK_CHILD_DESCRIPTOR']['']
        list_ = self.m.block(b'\0' * size * (self.children + 1))
        status = self.ddi('QueryChildRelations', self.context, list_, size * (self.children + 1))
        if not good(status):
            raise Wrong(f'QueryChildRelations: {status:#x}')
        data = self.m.read(list_, size * (self.children + 1))
        if any(data[size:]):
            raise Wrong('the list of children has no end')
        child = L['DXGK_CHILD_STATUS']
        ask = bytearray(child[''])
        put(ask, child['Type'], V['StatusConnection'])
        put(ask, child['ChildUid'], get(data, L['DXGK_CHILD_DESCRIPTOR']['ChildUid']))
        at = self.m.block(ask)
        said = self.ddi('QueryChildStatus', self.context, at, 0)
        return data[:size], said, self.m.read(at + child['HotPlug.Connected'], 1)[0]

    def descriptor(self):
        d = L['DXGK_DEVICE_DESCRIPTOR']
        ask = bytearray(d[''])
        put(ask, 0, 0, 128, self.m.block(b'\0' * 128))
        return self.ddi('QueryDeviceDescriptor', self.context, 0, self.m.block(ask))

    def adapter_info(self, kind, size):
        q = L['DXGKARG_QUERYADAPTERINFO']
        out = self.m.block(b'\xee' * size) if size else 0
        ask = bytearray(q[''])
        put(ask, q['Type'], kind)
        put(ask, q['pOutputData'], out)
        put(ask, q['OutputDataSize'], size)
        status = self.ddi('QueryAdapterInfo', self.context, self.m.block(ask, RO))
        return status, self.m.read(out, size) if size else b''

    # ---------------------------------------------------------------- networks

    def handle(self, kind, what):
        h = 0xe0000000 + 16 * (len(self.handles) + 1)
        while h in self.handles:
            h += 16
        self.handles[h] = (kind, what)
        return h

    def which(self, h, *kinds):
        kind, what = self.handles.get(h, ('nothing', None))
        if kind not in kinds:
            self.m.wrong(f'{h:#x} is {kind}, not {kinds[0]}')
        return what

    def lend(self, kind, what, data, rights=RO):
        at = self.m.block(data, rights)
        self.out[at] = (kind, what)
        return at

    def back(self, at, *kinds):
        kind, what = self.out.pop(at, ('nothing', None))
        if kind not in kinds:
            self.m.wrong(f'{at:#x} is {kind}, not {kinds[0]}')
        return what

    def answer(self, at, *values):
        self.m.write(at, struct.pack(f'<{len(values)}I', *values))

    def DxgkCbQueryVidPnInterface(self, t):
        self.which(t.regs[0], 'network')
        if t.regs[1] != 1:
            self.m.wrong('another version of the interface')
        self.answer(t.regs[2], self.interfaces['DXGK_VIDPN_INTERFACE'])
        return 0

    def pfnGetTopology(self, t):
        self.which(t.regs[0], 'network')
        self.answer(t.regs[1], t.regs[0] | 1)
        self.handles[t.regs[0] | 1] = ('topology', self.handles[t.regs[0]][1])
        self.answer(t.regs[2], self.interfaces['DXGK_VIDPNTOPOLOGY_INTERFACE'])
        return 0

    def acquire_set(self, t, kind):
        n = self.which(t.regs[0], 'network')
        s = n.sets.get((kind, t.regs[1]))
        if not s:
            return V['STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_' + kind.upper()]
        self.answer(t.regs[2], self.handle('set', s))
        self.answer(t.regs[3], self.interfaces[f'DXGK_VIDPN{kind.upper()}MODESET_INTERFACE'])
        self.lent = getattr(self, 'lent', 0) + 1
        self.out[t.regs[2], self.lent] = (f'{kind} list', s)
        return 0

    def release_set(self, t, kind):
        n = self.which(t.regs[0], 'network')
        s = self.which(t.regs[1], 'set', 'new set')
        if s.owner is not n or s.kind != kind:
            self.m.wrong('a list of another network')
        if self.handles.pop(t.regs[1])[0] == 'set':
            key = next(k for k, (what, x) in self.out.items() if x is s and what == f'{kind} list')
            del self.out[key]
        return 0

    def create_set(self, t, kind):
        n = self.which(t.regs[0], 'network')
        if (kind, t.regs[1]) not in n.sets:
            return V['STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_' + kind.upper()]
        self.answer(t.regs[2], self.handle('new set', ModeSet(kind, n, t.regs[1])))
        self.answer(t.regs[3], self.interfaces[f'DXGK_VIDPN{kind.upper()}MODESET_INTERFACE'])
        return 0

    def assign_set(self, t, kind):
        n = self.which(t.regs[0], 'network')
        s = self.which(t.regs[2], 'new set')
        if s.owner is not n or s.id != t.regs[1] or s.kind != kind:
            self.m.wrong('a list for another place')
        if n.sets[kind, s.id].pinned is not None:
            self.m.wrong(f'the {kind} list is replaced although a mode in it is pinned')
        if getattr(self, 'pivot', None) == kind:
            self.m.wrong(f'the {kind} list is replaced although it is the pivot')
        if not s.modes:
            self.m.wrong(f'an empty {kind} list')
        n.sets[kind, s.id] = s
        del self.handles[t.regs[2]]
        return 0

    pfnAcquireSourceModeSet = lambda self, t: self.acquire_set(t, 'source')
    pfnAcquireTargetModeSet = lambda self, t: self.acquire_set(t, 'target')
    pfnReleaseSourceModeSet = lambda self, t: self.release_set(t, 'source')
    pfnReleaseTargetModeSet = lambda self, t: self.release_set(t, 'target')
    pfnCreateNewSourceModeSet = lambda self, t: self.create_set(t, 'source')
    pfnCreateNewTargetModeSet = lambda self, t: self.create_set(t, 'target')
    pfnAssignSourceModeSet = lambda self, t: self.assign_set(t, 'source')
    pfnAssignTargetModeSet = lambda self, t: self.assign_set(t, 'target')

    # modes

    def pfnAcquirePinnedModeInfo(self, t, kind):
        s = self.which(t.regs[0], 'set')
        if s.kind != kind:
            self.m.wrong('the interface of another kind of list')
        self.answer(t.regs[1], 0 if s.pinned is None else self.lend('mode', s, s.modes[s.pinned]))
        return V['STATUS_GRAPHICS_MODE_NOT_PINNED'] if s.pinned is None else 0

    def pfnCreateNewModeInfo(self, t, kind):
        s = self.which(t.regs[0], 'new set', 'monitor list')
        if s.kind != kind:
            self.m.wrong('the interface of another kind of list')
        self.serial = getattr(self, 'serial', 0) + 1
        data = bytearray(s.bytes)
        put(data, 0, self.serial)
        self.answer(t.regs[1], self.lend('new mode', s, data, RW))
        return 0

    def pfnReleaseModeInfo(self, t, kind):
        s = self.which(t.regs[0], 'set', 'new set', 'monitor list')
        if self.back(t.regs[1], 'mode', 'new mode') is not s:
            self.m.wrong('a mode of another list')
        self.m.unblock(t.regs[1])
        return 0

    def pfnAddMode(self, t, kind):
        s = self.which(t.regs[0], 'new set', 'monitor list')
        what, owner = self.out.get(t.regs[1], ('nothing', None))
        if what != 'new mode' or owner is not s:
            self.m.wrong(f'{t.regs[1]:#x} is no new mode of this list')
        data = self.m.read(t.regs[1], s.bytes)
        self.check_mode(kind, data)
        if any(m[4:] == data[4:] for m in s.modes):
            return V['STATUS_GRAPHICS_MODE_ALREADY_IN_MODESET']
        s.modes.append(data)
        self.back(t.regs[1], 'new mode')
        self.m.unblock(t.regs[1])
        return 0

    def check_mode(self, kind, data):
        if kind == 'source':
            w, h, vw, vh, stride, form, basis, access = get(data, SOURCE['Format.Graphics.PrimSurfSize'], 8)
            if get(data, SOURCE['Type']) != V['D3DKMDT_RMT_GRAPHICS'] or (w, h) != (vw, vh) or stride < 4 * w or form != 21 or \
               access != V['D3DKMDT_PVAM_DIRECT'] or not basis:
                self.m.wrong('a source mode that makes no sense')
            return
        f = TARGET['VideoSignalInfo']
        tw, th, aw, ah = get(data, f + SIGNAL['TotalSize'], 4)
        if not aw or not ah or tw < aw or th < ah or not get(data, f + SIGNAL['VideoStandard']) or \
           not get(data, f + SIGNAL['ScanLineOrdering']) & 7:
            self.m.wrong(f'a {kind} mode that makes no sense')

    # paths

    def pfnGetNumPaths(self, t):
        self.answer(t.regs[1], len(self.which(t.regs[0], 'topology').paths))
        return 0

    def pfnGetNumPathsFromSource(self, t):
        n = self.which(t.regs[0], 'topology')
        self.answer(t.regs[2], sum(get(p, PATH['VidPnSourceId']) == t.regs[1] for p in n.paths))
        return 0

    def pfnEnumPathTargetsFromSource(self, t):
        n = self.which(t.regs[0], 'topology')
        found = [get(p, PATH['VidPnTargetId']) for p in n.paths if get(p, PATH['VidPnSourceId']) == t.regs[1]]
        if t.regs[2] >= len(found):
            return V['STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_TARGET']
        self.answer(t.regs[3], found[t.regs[2]])
        return 0

    def pfnAcquirePathInfo(self, t):
        n = self.which(t.regs[0], 'topology')
        for p in n.paths:
            if get(p, PATH['VidPnSourceId'], 2) == (t.regs[1], t.regs[2]):
                self.answer(t.regs[3], self.lend('path', p, p))
                return 0
        return V['STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_TARGET']

    def pfnAcquireFirstPathInfo(self, t):
        n = self.which(t.regs[0], 'topology')
        if not n.paths:
            self.answer(t.regs[1], 0)
            return V['STATUS_GRAPHICS_DATASET_IS_EMPTY']
        self.answer(t.regs[1], self.lend('path', n.paths[0], n.paths[0]))
        return 0

    def pfnAcquireNextPathInfo(self, t):
        n = self.which(t.regs[0], 'topology')
        kind, now = self.out.get(t.regs[1], ('nothing', None))
        if kind != 'path':
            self.m.wrong('the path before is given back already')
        i = next(i for i, p in enumerate(n.paths) if p is now) + 1
        if i == len(n.paths):
            self.answer(t.regs[2], 0)
            return V['STATUS_GRAPHICS_NO_MORE_ELEMENTS_IN_DATASET']
        self.answer(t.regs[2], self.lend('path', n.paths[i], n.paths[i]))
        return 0

    def pfnReleasePathInfo(self, t):
        self.which(t.regs[0], 'topology')
        self.back(t.regs[1], 'path')
        self.m.unblock(t.regs[1])
        return 0

    def pfnUpdatePathSupportInfo(self, t):
        n = self.which(t.regs[0], 'topology')
        new = self.m.read(t.regs[1], PATH[''])
        for p in n.paths:
            if get(p, 0, 2) == get(new, 0, 2):
                for f in ('ContentTransformation.ScalingSupport', 'ContentTransformation.RotationSupport'):
                    put(p, PATH[f], get(new, PATH[f]))
                p[PATH['CopyProtection']:PATH['GammaRamp.Type']] = new[PATH['CopyProtection']:PATH['GammaRamp.Type']]
                return 0
        return V['STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_TARGET']

    # ---------------------------------------------------------------- what Windows does with them

    def monitor_modes(self):
        s = ModeSet('monitor', None, 0)
        a, h = L['DXGKARG_RECOMMENDMONITORMODES'], self.handle('monitor list', s)
        ask = bytearray(a[''])
        put(ask, 0, 0, h, self.interfaces['DXGK_MONITORSOURCEMODESET_INTERFACE'])
        status = self.ddi('RecommendMonitorModes', self.context, self.m.block(ask, RO))
        del self.handles[h]
        return status, s

    def enumerate(self, n, pivot='D3DKMDT_EPT_NOPIVOT'):
        a, h = L['DXGKARG_ENUMVIDPNCOFUNCMODALITY'], self.handle('network', n)
        ask = bytearray(a[''])
        nobody = V['D3DDDI_ID_UNINITIALIZED']
        put(ask, 0, h, V[pivot], nobody if pivot.endswith(('NOPIVOT', 'TARGET')) else 0,
            nobody if pivot.endswith(('NOPIVOT', 'SOURCE')) else 0)
        self.pivot = {'D3DKMDT_EPT_VIDPNSOURCE': 'source', 'D3DKMDT_EPT_VIDPNTARGET': 'target'}.get(pivot)
        status = self.ddi('EnumVidPnCofuncModality', self.context, self.m.block(ask, RO))
        self.pivot = None
        self.forget(h)
        return status

    def forget(self, h):
        self.handles.pop(h)
        self.handles.pop(h | 1, None)

    def supported(self, n):
        a, h = L['DXGKARG_ISSUPPORTEDVIDPN'], self.handle('network', n) if n else 0
        ask = bytearray(a[''])
        put(ask, 0, h)
        ask[a['IsVidPnSupported']] = 0x5a
        at = self.m.block(ask)
        status = self.ddi('IsSupportedVidPn', self.context, at)
        if n:
            self.forget(h)
        return status, self.m.read(at + a['IsVidPnSupported'], 1)[0]

    def recommend(self):
        a, n = L['DXGKARG_RECOMMENDFUNCTIONALVIDPN'], VidPn()
        h = self.handle('network', n)
        ask = bytearray(a[''])
        put(ask, a['hRecommendedFunctionalVidPn'], h)
        status = self.ddi('RecommendFunctionalVidPn', self.context, self.m.block(ask, RO))
        self.forget(h)
        return status

    def hardware_can(self):
        """What of a network the driver does itself, and not the hardware."""
        a, n = L['DXGKARG_QUERYVIDPNHWCAPABILITY'], VidPn()
        h = self.handle('network', n)
        ask = bytearray(a[''])
        put(ask, a['hFunctionalVidPn'], h)
        at = self.m.block(ask)
        status = self.ddi('QueryVidPnHWCapability', self.context, at)
        self.forget(h)
        return status, self.m.peek(at + a['VidPnHWCaps'])

    def commit(self, n, flags=0, source=0):
        a, h = L['DXGKARG_COMMITVIDPN'], self.handle('network', n)
        ask = bytearray(a[''])
        put(ask, 0, h, source, 1, 0, flags)
        status = self.ddi('CommitVidPn', self.context, self.m.block(ask, RO))
        self.forget(h)
        return status

    def visible(self, yes, source=0):
        a = L['DXGKARG_SETVIDPNSOURCEVISIBILITY']
        ask = bytearray(a[''])
        put(ask, 0, source)
        ask[a['Visible']] = yes
        return self.ddi('SetVidPnSourceVisibility', self.context, self.m.block(ask, RO))

    def update_path(self, n):
        return self.ddi('UpdateActiveVidPnPresentPath', self.context, self.m.block(n.paths[0], RO))

    def ask(self, n, pivot):
        """After every step dxgkrnl asks these two, and in this order."""
        if self.supported(n) != (0, 1):
            raise Wrong(f'the network is not supported, {pivot}')
        status = self.enumerate(n, 'D3DKMDT_EPT_' + pivot)
        if status:
            raise Wrong(f'EnumVidPnCofuncModality, {pivot}: {status:#x}')

    def network(self, size, rotation='IDENTITY', scaling='ASPECTRATIOCENTEREDMAX'):
        """A finished network for one size, made as Windows makes it out of a stored setting: source, panel, scaling, rotation, one
        after the other. If a scaling does not fit, it tries others."""
        n = VidPn()
        self.ask(n, 'NOPIVOT')
        if size not in n.lists()[0]:
            raise LookupError(f'{size} is not offered')
        n.pin('source', size)
        self.ask(n, 'VIDPNSOURCE')
        panel, = n.lists()[1]
        n.pin('target', panel)
        self.ask(n, 'VIDPNTARGET')
        support = get(n.paths[0], PATH['ContentTransformation.ScalingSupport'])
        tries = ['IDENTITY'] if size == panel else [scaling, 'STRETCHED', 'ASPECTRATIOCENTEREDMAX', 'CENTERED']
        self.scaling = next((x for x in tries if support & SCALINGS[x]), None)
        if not self.scaling or (size == panel) != bool(support & 1):
            raise Wrong(f'{size} on a panel of {panel}: scaling {support:#x}')
        n.set_path('ContentTransformation.Scaling', V['D3DKMDT_VPPS_' + self.scaling])
        self.ask(n, 'SCALING')
        wanted = ROTATIONS[rotation] | 16
        if get(n.paths[0], PATH['ContentTransformation.RotationSupport']) & wanted != wanted:
            raise Wrong(f'{rotation} is not possible')
        n.set_path('ContentTransformation.Rotation', V['D3DKMDT_VPPR_' + rotation])
        self.ask(n, 'ROTATION')
        return n

    def choose(self, size, rotation='IDENTITY', scaling='ASPECTRATIOCENTEREDMAX'):
        n = self.network(size, rotation, scaling)
        self.visible(0)
        status = self.commit(n)
        if good(status):
            self.visible(1)
        return status

    def power(self, state, what=None):
        return self.ddi('SetPowerState', self.context, V['DISPLAY_ADAPTER_HW_ID'] if what is None else what, V[state],
                        V['PowerActionShutdown'])

    # ---------------------------------------------------------------- pictures

    def picture(self, data, rights=RO):
        return self.m.block(data, rights)

    def present(self, at, pitch, dirty=(), moves=(), rotate=True, source=0, bpp=4, status=0):
        a = L['DXGKARG_PRESENT_DISPLAYONLY']
        d = self.m.block(b''.join(struct.pack('<4i', *r) for r in dirty), RO) if dirty else 0
        v = self.m.block(b''.join(struct.pack('<6i', *r) for r in moves), RO) if moves else 0
        ask = bytearray(a[''])
        for f, x in dict(VidPnSourceId=source, pSource=at, BytesPerPixel=bpp, Pitch=pitch, Flags=int(rotate), NumMoves=len(moves),
                         pMoves=v, NumDirtyRects=len(dirty), pDirtyRect=d).items():
            put(ask, a[f], x)
        ask = self.m.block(ask, RO)
        got = self.ddi('PresentDisplayOnly', self.context, ask)
        for x in (ask, d, v):
            if x:
                self.m.unblock(x)
        if got != status:
            raise Wrong(f'PresentDisplayOnly: {got:#x}')
        return got
