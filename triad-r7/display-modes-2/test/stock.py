"""Microsoft's BasicDisplay.sys of build 15035 in the same small world, to compare answers. It is taken from the installation image
on this computer and only run here; nothing of it is kept."""
import struct

from dxgk import Dxgk
from world import Machine, NOT_FOUND


class Stock(Machine):
    """The few more functions that it calls."""

    def import_(self, name):
        at = Machine.import_(self, name)
        if name == 'HalDispatchTable':
            self.poke(at + 4, self.stub('HalQuerySystemInformation', self.hal))
        return at

    def hal(self, t):
        if t.regs[0] != 9 or t.regs[1] != 4:
            self.wrong(f'HalQuerySystemInformation {t.regs[0]}')
        self.write(t.regs[2], struct.pack('<I', 2))             # no BIOS of the old kind
        self.write(t.regs[3], struct.pack('<I', 4))
        return 0

    def scratch(self, t):
        if not hasattr(self, 'entry'):
            self.entry = self.block(b'\0' * 256)
        return self.entry

    def nothing(self, t):
        return 0

    for _kind in ('Assertion', 'Error', 'Event', 'Trace', 'LowResource', 'Warning'):
        locals()[f'WdLogNewEntry5_Wd{_kind}'] = scratch
        locals()[f'WdLogEvent5_Wd{_kind}'] = nothing

    def RtlQueryRegistryValuesEx(self, t):
        return NOT_FOUND

    def _strnicmp(self, t):
        a, b = (self.string(at, t.regs[2]).lower() for at in t.regs[:2])
        return (a > b) - (a < b)

    def string(self, at, most):
        out = b''
        while len(out) < most and (c := self.read(at + len(out), 1)) != b'\0':
            out += c
        return out

    def IoOpenDeviceRegistryKey(self, t):
        return NOT_FOUND

    def ExCreateCallback(self, t):
        """It also wants to hear of a "soft restart", which this tablet does not have."""
        if self.text(self.peek(t.regs[1] + 8)) == '\\Callback\\SoftRestart':
            return NOT_FOUND
        return Machine.ExCreateCallback(self, t)

    def ZwQuerySystemInformation(self, t):
        what, out, size, _ = self.args(t, 4)
        if (what, size) == (90, 32):                            # how Windows was started: with UEFI
            self.write(out, struct.pack('<16sIIQ', b'\x11' * 16, 2, 0, 0))
            return 0
        return Machine.ZwQuerySystemInformation(self, t)

    def unknown(self, t):
        return 0xc00000bb

    KsrQueryMetadata = KsrPersistMetadata = KsrFreePersistedMemory = KsrGetFirmwareInformation = KsrEnumeratePersistedMemory = unknown


class StockDxgk(Dxgk):
    def DxgkCbQueryServices(self, t):
        """Two services: the ACPI tables, where it looks for some chips of Intel's and finds none; and one that tells it the first
        picture together with the panel's EDID, of which there is none on this tablet."""
        nothing = self.m.stub('reference', lambda t: 0)
        if t.regs[1] == 5:
            no_table = self.m.stub('firmware table', lambda t: 0xc0000225)
            self.m.write(t.regs[2], struct.pack('<HH5I', 24, 1, 0, nothing, nothing, no_table, no_table))
        elif t.regs[1] == 4:
            self.m.write(t.regs[2], struct.pack('<HH4I', 20, 1, 0, nothing, nothing, self.m.stub('first picture', self.first)))
        else:
            self.m.wrong(f'service {t.regs[1]}')
        return 0

    def first(self, t):
        status = self.DxgkCbAcquirePostDisplayOwnership(t)
        if not status:
            self.m.write(t.regs[1] + 32, b'\0' * 128)
        return status

    def DxgkCbEvalAcpiMethod(self, t):
        return NOT_FOUND
