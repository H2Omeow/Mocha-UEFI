"""A tablet for the driver: Windows with the genuine sdport.sys and sdstor.sys of 15035, the compiled SdhciEmmc.sys, and the hardware behind it."""
import copy
import hashlib
from pathlib import Path
import re
import struct
import uuid

import hardware
from hardware import Board, Chip, Host
from small_windows import (CREATE, DEVICE_CONTROL, INTERNAL, NOT_SUPPORTED, PNP, POWER, QUERY_CAPABILITIES, QUERY_ID, QUERY_RELATIONS, QUERY_REMOVE, QUERY_STOP, REMOVE, START, STOP,
                           SURPRISE, Windows, need)

TABLET = {'_DSD': [uuid.UUID('daffd814-6eba-4d8c-8a91-bc9bbf4aa301').bytes_le,
                   [['compatible', 'nvidia,tegra124-sdhci'], ['bus-width', 8], ['nvidia,default-tap', 4], ['nvidia,default-trim', 4], ['gpt-sector', 4095]]]}


def switch_on(board): board.host.clocked = True; return 48_000_000


def registry_of(inf, service):
    """The command tables that the INF writes for its service."""
    text = re.sub(r'\\\s*\n\s*', '', re.sub(r';.*', '', inf)); out = {}
    for name, data in re.findall(r'(?im)^\s*HKR,\s*Parameters,\s*(\w+),\s*(?:0x0*1|1),(.*)$', text): out[name.lower()] = 3, bytes(int(b, 16) for b in re.findall(r'[0-9A-Fa-f]{2}', data))
    need(set(out) == {'sdcmdflags', 'sdappcmdflags'}, f'the tables of {service}: {sorted(out)}'); return out


class Machine:
    def __init__(self, files, content, seed=None, tegra=True, methods=None, slow=False, sectors=122142720, wake=3, windows=None, chip=None, **host):
        """files: ntoskrnl, sdport, sdstor, driver, inf, sdstor_inf. windows: one that nobody has used yet. chip: more words for Chip."""
        w = self.w = windows or Windows(files['ntoskrnl']); w.random(seed); self.files, self.stor_driver = files, None
        self.port = w.load('sdport.sys', files['sdport']); w.link(self.port)
        for name in ('SdPortReadRegisterUlong', 'SdPortReadRegisterUshort', 'SdPortReadRegisterUchar', 'SdPortWriteRegisterUlong', 'SdPortWriteRegisterUshort', 'SdPortWriteRegisterUchar', 'SdPortWait'):
            w.watch(self.port.exports[name], name)
        self.chip = Chip(sectors, content, wake, **chip or {}); self.host = Host(w, self.chip, tegra, **host); w.io(self.host); self.vector = 63 + 32; w.lines[self.vector] = self.host.line
        self.board = Board(w, self.host, methods if methods is not None else dict(TABLET, SDCK=switch_on, **{'\\_SB.SDC4.EMMC._ADR': 8, '\\_SB.SDC4.EMMC._RMV': 0}), slow)
        need(w.call(self.port.exports['DllInitialize'], w.unicode('\\Registry\\Machine\\System\\CurrentControlSet\\Services\\sdport')) == 0, 'DllInitialize'); self.load('SdhciEmmc', 0x00a00000)

    def another(self, content, sectors, base, vector, name, service=None, **host):
        """A second controller with a chip of its own. service: it has another driver, which uses sdport.sys too."""
        o, w = copy.copy(self), self.w; o.chip = Chip(sectors, content); o.host = Host(w, o.chip, False, base, **host); w.io(o.host); o.vector = vector; w.lines[vector] = o.host.line
        o.board = Board(w, o.host, {name + '.EMMC._ADR': 8, name + '.EMMC._RMV': 0}, name=name)
        if service: o.load(service, 0x00b00000)
        return o

    def load(self, service, base):
        w = self.w; self.image = w.load(service + '.sys', self.files['driver'], base); w.link(self.image); self.driver, path = w.add_driver(service, self.image)
        w.registry[w.text(path).lower() + '\\parameters'] = registry_of(self.files['inf'], service); need(w.call(self.image.entry, self.driver, path) == 0, 'DriverEntry')

    def add(self, status=0):
        w = self.w; need(w.call(w.get(w.get(self.driver + 0x18) + 4), self.driver, self.board.pdo) == status, 'AddDevice'); self.fdo = w.top(self.board.pdo) if status == 0 else None
        if status: w.unload(self.driver)

    def leave(self):
        """Windows takes the controller away."""
        w = self.w; status = w.pnp(self.fdo, REMOVE)[0]; w.unload(self.driver); return status

    def resources(self):
        """Memory and interrupt, as the PnP manager hands them out: raw and translated."""
        def one(interrupt): return struct.pack('<IIIHHI', 1, 0, 0, 1, 1, 2) + struct.pack('<BBHQI', 3, 1, 0, self.host.base, 0x200) + struct.pack('<BBHIII', 2, 1, 0, *interrupt)
        w = self.w; return struct.pack('<II', w.alloc(76, one((self.vector - 32, self.vector - 32, 0xf))), w.alloc(76, one((8, self.vector, 0xf))))

    def start(self):
        """As the PnP manager does it: before and after the start it asks what the device can do. The drivers remember the answer."""
        self.abilities(self.fdo); status, _ = self.w.pnp(self.fdo, START, self.resources())
        if status == 0: self.abilities(self.fdo)
        return status

    def children(self, device):
        """The devices below this one, as the bus driver reports them."""
        w = self.w; status, list_at = w.pnp(device, QUERY_RELATIONS, struct.pack('<I', 0)); need(status == 0 and list_at, f'relations: {status:#x}')
        out = [w.get(list_at + 4 + 4 * i) for i in range(w.get(list_at))]; w.free(list_at)
        for pdo in out:
            w.let_go(pdo)       # the bus driver took a reference for the PnP manager
            flags = self.abilities(pdo)[0]; w.properties.setdefault(pdo, {})[0x13] = struct.pack('<I', 3 if flags & 0x200 else 2 if flags & 0x10 else 1)       # how it may be removed
        return out

    def abilities(self, device):
        """Flags (bit 4 removable, 9 without a warning) and address."""
        w = self.w; p = w.alloc(0x40, struct.pack('<HHIII', 0x40, 1, 0, 0xffffffff, 0xffffffff)); status, _ = w.pnp(device, QUERY_CAPABILITIES, struct.pack('<I', p)); need(status == 0, 'capabilities')
        flags, address = w.get(p + 4), w.get(p + 8); w.free(p); return flags, address

    def ids(self, device, kind):
        """0 device, 1 hardware, 2 compatible, 3 instance."""
        w = self.w; status, p = w.pnp(device, QUERY_ID, struct.pack('<I', kind)); need(status == 0 and p, f'id {kind}: {status:#x}'); out, at = [], p
        while w.get(at, 2):
            out.append(w.wide(at)); at += 2 * len(out[-1]) + 2
            if kind in (0, 3): break
        w.free(p); return out

    def record(self):
        """What the driver has written into the registry of its device, or None."""
        found = [v[1] for path, values in self.w.registry.items() for name, v in values.items() if name == 'emmcnotes' and path.startswith(f'device\\{self.board.pdo:x}\\')]; need(len(found) < 2, 'two records'); return found[0] if found else None

    def storage(self, device, base=0x00c00000):
        """sdstor.sys on top of the device that sdport.sys found."""
        w = self.w
        if not self.stor_driver:
            stor = w.load('sdstor.sys', self.files['sdstor'], base); w.link(stor); self.stor_driver, path = w.add_driver('sdstor', stor)
            w.registry[w.text(path).lower() + '\\parameters'] = registry_of(self.files['sdstor_inf'], 'sdstor'); need(w.call(stor.entry, self.stor_driver, path) == 0, 'DriverEntry of sdstor.sys')
        need(w.call(w.get(w.get(self.stor_driver + 0x18) + 4), self.stor_driver, device) == 0, 'AddDevice of sdstor.sys')
        return w.pnp(device, START)[0]



class Disk:
    """What disk.sys and classpnp.sys ask of the disk."""
    def __init__(self, w, pdo):
        self.w, self.pdo = w, pdo; need(w.pnp(pdo, START)[0] == 0, 'START_DEVICE of the disk'); w.above[pdo] = self.power

    def power(self, state, go, back, tell):
        """classpnp.sys lets nothing through while the power of the disk changes: lock the queue, wait for it, flush, stop, power, unlock."""
        def ask(function, cdb=()): r = self.begin(cdb, function=function, flags=0x80900); return r, lambda: r['done']
        for step in ((0x18,), (0x1a,), *([(0, [0x35] + [0] * 9), (0, [0x1b, 0, 0, 0, 0, 0])] if state != 1 else []), None, *([(0, [0x1b, 0, 0, 0, 1, 0])] if state == 1 else []), (0x19,)):
            if step is None: go(); yield back
            else: r, over = ask(*step); yield over; self.finish(r, 0)
        tell()

    def ask(self, code, data, room):
        """An IOCTL with a buffer for both directions."""
        w = self.w; buffer = w.alloc(max(room, len(data)), data); status, n = w.send(self.pdo, DEVICE_CONTROL, 0, struct.pack('<III', room, len(data), code), buffer=buffer)
        out = w.read(buffer, min(n, room)); w.free(buffer); return status, out

    def begin(self, cdb, data=b'', into=0, offset=0, wait=30, function=0, flags=0x100):
        """A SCSI request. data: to the disk; into: bytes from the disk; offset: where the buffer begins in its page. Gives what finish() needs."""
        w = self.w; n = len(data) or into; srb = w.alloc(0x40); sense = w.alloc(18); buffer = mdl = 0
        if n: base = w.alloc(n + 0x2000); buffer = (base + 0xfff & ~0xfff) + offset; w.write(buffer, data or b'\xee' * n); mdl = w.mdl(buffer, n); w.put(mdl + 6, 2, 2)
        flags |= 0x80 if data else 0x40 if into else 0
        w.write(srb, struct.pack('<HBBBBBBBBBBIIIIIIIII', 0x40, function, 0, 0, 0, 0, 0, 0, 0, len(cdb), 18, flags, n, wait, buffer, sense, 0, 0, 0, 0) + bytes(cdb).ljust(16, b'\0'))
        done = w.send(self.pdo, INTERNAL, 0, struct.pack('<I', srb), mdl=mdl, wait=False); return dict(done=done, srb=srb, buffer=buffer, into=into, sense=sense, mdl=mdl, base=base if n else 0)

    def finish(self, r, ms=60000):
        """Status, SRB status, length, sense, data."""
        w = self.w; need(w.run(ms, lambda: r['done']), 'a disk request does not come back: ' + w.who())
        out = r['done'][0][0], w.get(r['srb'] + 3, 1), w.get(r['srb'] + 0x10), w.read(r['sense'], 14), w.read(r['buffer'], r['into']) if r['into'] else b''
        for p in (r['srb'], r['sense'], r['mdl'], r['base']):
            if p: w.free(p)
        return out

    def scsi(self, cdb, **more): return self.finish(self.begin(cdb, **more))
    def read(self, sector, count, offset=0): return self.scsi(struct.pack('>BBIBHB', 0x28, 0, sector, 0, count, 0), into=512 * count, offset=offset)
    def write(self, sector, data): return self.scsi(struct.pack('>BBIBHB', 0x2a, 0, sector, 0, len(data) // 512, 0), data=data)


WINDOWS = {'ntoskrnl': ('System32/ntoskrnl.exe', '4d543dcdce34d2dbc110e7d9e3c579d19574b2c68bdc75a205df3c9e0f8756d1'), 'sdport': ('System32/drivers/sdport.sys', 'ac5249a865f1a233eb975d51d4abea867f160d16e0be019caaad02a484782b6b'),
           'sdstor': ('System32/drivers/sdstor.sys', '38e893937da97c09ba9a0641dcc1a2162207f85a88035138172b7afb1a05a420'), 'sdstor_inf': ('INF/sdstor.inf', 'c1aac6f7a47392e88f698633de17dde701e99aa0bcf721f36ab631574ad1f965')}


def files_of(target_file, driver):
    """target_file(path): a file of Windows 15035. driver: the image to test."""
    files = {name: target_file(path) for name, (path, _) in WINDOWS.items()}
    for name, (path, expected) in WINDOWS.items(): need(hashlib.sha256(files[name]).hexdigest() == expected, f'{path} is another one')
    return dict(files, sdstor_inf=files['sdstor_inf'].decode('utf-16'), driver=driver, inf=(Path(__file__).resolve().parent.parent / 'SdhciEmmc.inf').read_text())
