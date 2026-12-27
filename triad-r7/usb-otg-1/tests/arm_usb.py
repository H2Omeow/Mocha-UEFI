"""The driver with the plug, executed as it is. New next to ../../battery-1/tests/arm_battery.py: the third timer, the lock of I2C5 that the graphics
driver makes, the registers of the power chip and of the USB port (plug.c)."""
import importlib.util
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'battery-1/tests'))
from arm_battery import *
import arm_battery
HERE = Path(__file__).resolve().parent      # after the names of arm_battery

arm_battery.PAGES[0x60006000] = 0x530       # that much more of the clock registers: the power switch of the transceivers
USB_PAGES = {0x7000d000: ('pmic.obj', 0x100), 0x7d000000: ('port.obj', 0x1000)}
USB_IO = 0x51000000
LOCK = r'\BaseNamedObjects\MochaI2C5BusV1'
NO_NAME, TIMEOUT = 0xc0000034, 0x102
NONE, COMPUTER, WALL, ADAPTER, DIVIDER = range(5)
OPEN, GROUND, OTHER = range(3)
FED, MODE, LIMIT, WATCH, PIN, SENSE, CHARGER_WRITES, CHIP_MESSAGES, CHIP_WRITES, LOOKS, BITTEN, COLLAPSES, BOOSTS, FED_MS, POWER_THERE, DETECT, HOST = range(17)

# The model of the battery's bus lets a driver only read two registers of the charger. This one may do more; what exactly, plug.c says.
CALLS = (
    ('static char fault[240];', 'extern unsigned plug_charger_read(unsigned reg), plug_read(unsigned a), plug_high(int resets);\nextern void plug_charger_write(unsigned reg, unsigned v), plug_write(unsigned a, unsigned v);\nextern int plug_takes(unsigned a);\nstatic int whole;\nvoid bus2_plug(int on) { whole = on; }\nstatic char fault[240];'),
    ('        if (bus.tx[1] != 0 ||', '''        if (whole && bus.tx[1] == 1) {
            if (bus.ntx != 4 || address != 0x6b || bus.tx[2] != (0x6bu << 1 | 1u << 17)) bad("a message that writes: %#x", bus.tx[2]);
            if (bus.config != 0x2c00 || bus.loading || now < free_at + 66) bad("a message that writes, too early");
            bus.chip = 1; ++messages[1]; bus.kind = connected() ? pick(1) : NOBODY; bus.ntx = 0;
            if (now < stuck_until) bus.kind = LOST;
            bus.at[0] = 0; bus.at[1] = now + (bus.kind == HANG ? 1ull << 60 : 285); bus.at[2] = bus.at[1]; bus.step = 6; bus.have = 2;
            if (bus.kind == NOBODY || bus.kind == LOST) { bus.irq |= bus.kind == NOBODY ? 8 : 4; bus.step = 5; free_at = now; return; }
            return;
        }
        if (bus.tx[1] != 0 ||'''),
    ('    if (bus.step == 1 && now >= bus.at[0]) {', '    if (bus.step == 6 && now >= bus.at[1]) { plug_charger_write(bus.tx[3] & 0xff, bus.tx[3] >> 8 & 0xff); ++answers[1]; bus.irq |= 0xc0; bus.step = 4; free_at = bus.at[1]; }\n    if (bus.step == 1 && now >= bus.at[0]) {'),
    ('            if (reg != 8 && reg != 10) bad(', '            if (whole ? reg > 10 : reg != 8 && reg != 10) bad('),
    ('            bus.word = charger[reg % sizeof(charger)];', '            bus.word = whole ? plug_charger_read(reg) : charger[reg % sizeof(charger)];'),
    ('    case 0x60006008: return rst;', '    case 0x60006008: return rst | plug_high(1);'),
    ('    case 0x60006014: return enb;', '    case 0x60006014: return enb | plug_high(0);'),
    ('    bad("the battery reads %#x", address);', '    if (plug_takes(address)) return plug_read(address);\n    bad("the battery reads %#x", address);'),
    ('    bad("the battery writes %#x to %#x", v, address);', '    if (plug_takes(address)) { plug_write(address, v); return; }\n    bad("the battery writes %#x to %#x", v, address);'))


def compile_usb_model(folder):
    text = (HERE.parents[1] / 'battery-1/tests/bus2.c').read_text()
    for old, new in CALLS: need(text.count(old) == 1, f'bus2.c is another one: {old}'); text = text.replace(old, new)
    (Path(folder) / 'bus2.c').write_text(text); return compile_model(folder, [Path(folder) / 'bus2.c', HERE / 'plug.c'])


class UsbDriver(BatteryDriver):
    def __init__(self, image, mapping, model, battc, chip=S7040, usb=True, lock=True, percent=60, **k):
        """usb: False for the tests of the battery alone: Windows refuses the third timer, and the charger is the simple one of battery-1. lock: the graphics driver has made it. More things
        to refuse: 'usb timer', 'usb map 0' and 'usb map 1'."""
        self.usb, self.lock_there, self.lock_owner = usb, lock, None
        self.usb_timer = self.usb_due = self.usb_callback = None; self.usb_windows, self.usb_mapped, self.usb_handles = {}, {}, {}; self.usb_rounds = self.usb_writes = self.usb_longest = self.usb_stalled = 0; self.references = 0; self.plugged = False
        k['refuse'] = [*k.get('refuse', ()), *([] if usb else ['usb timer'])]
        super().__init__(image, mapping, model, battc, chip, **k)
        self.m.plug_fault.restype = ctypes.c_char_p
        for f in ('plug_now', 'plug_read'): getattr(self.m, f).restype = ctypes.c_uint
        self.m.plug_start(); self.m.bus2_plug(int(usb)); self.plugged = True; self.lock_object = self.alloc(16)
        if k.get('battery', True): self.cell(percent)

    def it(self, what): return self.m.plug_now(what)
    @property
    def fed(self): return bool(self.it(FED))
    @property
    def limit(self): return self.it(LIMIT) & 7

    # ---- the third timer ----
    def create(self, kind, original):
        if kind != 'timer' or sum(k == kind for k in self.objects.values()) != 2: return super().create(kind, original)
        config, attributes = self.arg(1), self.arg(2); need(self.get(attributes + 20) == self.device and self.get(config + 8) == 0 and not self.get(config + 12, 1) and self.get(attributes + 12) == 2, 'timer of the plug: not passive, or periodic')
        if 'usb timer' in self.refuse: return 0xc000009a
        self.usb_timer = 0x7200 + len(self.objects); self.objects[self.usb_timer] = kind; self.usb_callback = self.get(config + 4); self.put(self.arg(3), self.usb_timer); return 0

    def WdfTimerStart(self):
        if self.arg(1) != self.usb_timer or self.usb_timer is None: return super().WdfTimerStart()
        due = self.signed64(self.arg(2) | self.arg(3) << 32); need(-2000 * 10000 <= due <= -100 * 10000, 'timer of the plug'); was = self.usb_due; self.usb_due = self.now - due // 10; return was is not None

    def WdfTimerStop(self):
        if self.arg(1) != self.usb_timer or self.usb_timer is None: return super().WdfTimerStop()
        need(self.arg(2), 'does not wait'); was, self.usb_due = self.usb_due, None; running = [t for t in self.threads if t.name == 'usb round']; need(self.current not in running, 'the timer waits for itself')
        if running: raise Suspend('the round of the plug', lambda: all(t.done for t in running), lambda: was is not None)
        return was is not None

    def WdfWaitLockAcquire(self):
        taken = super().WdfWaitLockAcquire()
        if self.due_at_stop and self.arg(1) == self.round_lock and self.current.name == 'call' and self.usb_due is not None: self.usb_due = self.now; self.fire()
        return taken

    def fire(self):
        super().fire()
        if self.usb_due is not None and self.now >= self.usb_due and not any(t.name == 'usb round' for t in self.threads):
            self.usb_due = None; self.usb_rounds += 1; begin = self.now; t = self.spawn('usb round', self.usb_callback, self.usb_timer); t.stalled = 0
            def end(_): self.usb_longest = max(self.usb_longest, self.now - begin); self.usb_stalled = max(self.usb_stalled, t.stalled)
            t.at_end = end

    def next_due(self):
        due = super().next_due()
        if self.usb_due is not None and not any(t.name == 'usb round' for t in self.threads): due = min(due, self.usb_due) if due is not None else self.usb_due
        return due

    def slice(self, t):
        super().slice(t)
        if self.plugged: fault = self.m.plug_fault().decode(); need(not fault, f'{t.name}: {fault}')

    def KeStallExecutionProcessor(self):
        if self.current.name == 'usb round': self.current.stalled += self.arg(0)
        super().KeStallExecutionProcessor()

    # ---- the lock ----
    def ZwOpenEvent(self):
        a = self.arg(2); need(self.get(a) == 24 and not self.get(a + 4) and self.get(a + 12) == 0x240 and self.text(self.get(a + 8)) == LOCK, 'name of the lock')
        if not self.lock_there: self.put(self.arg(0), 0); return NO_NAME
        handle = 0x80000500 + len(self.usb_handles) * 4; self.usb_handles[handle] = True; self.put(self.arg(0), handle); return 0

    def ObReferenceObjectByHandle(self):
        need(self.usb_handles.get(self.arg(0)) and not self.arg(3), 'handle'); self.references += 1; self.put(self.arg(4), self.lock_object); return 0

    def ObfDereferenceObject(self): need(self.arg(0) == self.lock_object and self.references > 0, 'reference'); self.references -= 1
    def ZwClose(self): return 0 if self.usb_handles.pop(self.arg(0), None) else super().ZwClose()
    def take_lock(self, owner): need(self.lock_owner is None, 'model: lock'); self.lock_owner = owner; self.m.plug_lock(int(owner != 'graphics'))
    def KeWaitForSingleObject(self):
        if self.arg(0) != self.lock_object: return super().KeWaitForSingleObject()
        need(self.arg(4) and self.references, 'waits for ever'); due = self.now - self.signed64(self.get(self.arg(4), 8)) // 10; t = self.current
        def take():
            if self.lock_owner is not None: return TIMEOUT
            self.take_lock(t); return 0
        if self.lock_owner is None: return take()
        raise Suspend('the lock of I2C5', lambda: self.lock_owner is None or self.now >= due, take, due=due)

    def KeSetEvent(self):
        if self.arg(0) != self.lock_object: return super().KeSetEvent()
        need(self.lock_owner is self.current, 'the lock of I2C5 is not ours'); self.lock_owner = None; self.m.plug_lock(0); return 0

    # ---- registers ----
    def MmMapIoSpace(self):
        address = self.arg(0); place = self.place(self.back)[1]
        if address not in USB_PAGES or place != USB_PAGES[address][0]: return super().MmMapIoSpace()
        need(not self.arg(1) and self.arg(3) == 0 and self.arg(2) == USB_PAGES[address][1], 'mapping')
        if f'usb map {list(USB_PAGES).index(address)}' in self.refuse: return 0
        if address not in self.usb_windows: va = self.usb_windows[address] = USB_IO + 0x1000 * len(self.usb_windows); self.uc.mmio_map(va, 0x1000, self.usb_read, address, self.usb_write, address)
        va = self.usb_windows[address]; need(va not in self.usb_mapped, 'mapped twice'); self.usb_mapped[va] = address; return va

    def MmUnmapIoSpace(self):
        if self.arg(0) not in self.usb_mapped: return super().MmUnmapIoSpace()
        need(USB_PAGES[self.usb_mapped.pop(self.arg(0))][1] == self.arg(1), 'unmapping')

    def usb_look(self, offset, size, address):
        if size != 4 or address not in self.usb_mapped.values() or offset >= USB_PAGES[address][1]: self.error = self.error or AssertionError(f'register {address + offset:#x}, {size} bytes')
        self.battery_looks += 1
        if self.battery_preempt and self.battery_looks % self.battery_preempt[0] == 0: self.m.model_advance(self.battery_preempt[1])

    def usb_read(self, uc, offset, size, address): self.m.model_advance(1); v = self.m.plug_read(ctypes.c_uint(address + offset)); self.usb_look(offset, size, address); return v
    def usb_write(self, uc, offset, size, value, address): self.usb_look(offset, size, address); self.m.model_advance(1); self.m.plug_write(ctypes.c_uint(address + offset), ctypes.c_uint(value & 0xffffffff))

    # ---- the notes ----
    def WdfDeviceOpenRegistryKey(self):
        if self.place(self.back)[1] != 'usbdev.obj': return super().WdfDeviceOpenRegistryKey()
        need((self.arg(1), self.arg(2)) == (self.device, 1), 'registry key'); self.put(self.arg(5), 0x700a); return 0xc0000034 if 'registry' in self.refuse else 0

    def WdfRegistryAssignValue(self):
        if self.arg(1) != 0x700a: return super().WdfRegistryAssignValue()
        need(self.arg(3) == 3 and self.text(self.arg(2)) == 'MochaUsb', 'registry value'); self.registry['MochaUsb'] = bytes(self.uc.mem_read(self.arg(5), self.arg(4))); self.usb_writes += 1; return 0

    def WdfRegistryClose(self): return None if self.arg(1) == 0x700a else super().WdfRegistryClose()

    # ---- the tablet ----
    def power(self, source=NONE, ma=0): self.m.plug_power(source, ma)
    def adapter(self, kind): self.m.plug_id(kind)
    def chip_trouble(self, count, kind, skip=0): self.m.plug_trouble(skip, count, kind)

    def power_off(self):
        super().power_off(); need(not any(t.name == 'usb round' for t in self.threads), 'a round goes on after the end'); need(not self.usb_mapped and self.usb_due is None and not self.usb_handles and not self.references and self.lock_owner is None, 'something of the plug is left behind')
