#!/usr/bin/env python3
"""Run the linked F1 transport's CMD52 entry on ARMNT: the F2 I/O abort and what it refuses. Never opens a device."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
sys.dont_write_bytecode = True
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC
from armnt import REGS, Miniport, model, p32
from wdk_abi import OUT, PACKAGE, ROOT, load

# SDIO CMD52 argument: R/W flag bit 31, function 30:28, RAW 27, register address 25:9, data 7:0.
def cmd52(write, function, address, data=0):
    return (write << 31) | (function << 28) | (address << 9) | data

LAYOUT = {
    'MW_WIN_BUS': 'f1.bus.Context f1.function f1.lastStatus cancelled lastStatus',
    'SDBUS_REQUEST_PACKET': 'RequestFunction ResponseData ResponseLength Parameters.DeviceCommand.CmdDesc '
                            'Parameters.DeviceCommand.Argument Parameters.DeviceCommand.Mdl Parameters.DeviceCommand.Length',
    'SDCMD_DESCRIPTOR': 'Cmd CmdClass TransferDirection TransferType ResponseType',
}
CONSTANTS = ('SDRF_DEVICE_COMMAND SDCMD_IO_RW_DIRECT SDCC_STANDARD SDTD_READ SDTD_WRITE SDTT_CMD_ONLY SDRT_5 '
             'STATUS_SUCCESS STATUS_IO_TIMEOUT STATUS_DEVICE_PROTOCOL_ERROR MW_OK MW_IO MW_RANGE MW_OFFLINE').split()


def layout():
    """Offsets from the driver's own headers and the WDK, compiled as the driver build compiles them."""
    kit = ROOT / '.deps/wdk-rs5'
    cc = ROOT / 'desktop/.build/tools/usr/bin/clang-18'
    dirs = [kit / 'Include/10.0.17763.0' / d for d in ('km', 'shared', 'km/crt')] + [kit / 'VC/14.15.26726/include']
    expr = {name: name for name in CONSTANTS}
    for record, fields in LAYOUT.items():
        expr[record] = f'sizeof({record})'
        for field in fields.split():
            expr[f'{record}.{field}'] = f'FIELD_OFFSET({record}, {field})'
            expr[f'{record}.{field}.size'] = f'sizeof((({record} *)0)->{field})'
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT, prefix='sdbus-') as directory:
        overlay = Path(directory) / 'vfs.json'
        overlay.write_text(json.dumps({'version': 0, 'case-sensitive': False, 'roots': [
            {'type': 'directory', 'name': str(d), 'contents': [
                {'type': 'file', 'name': f.name, 'external-contents': str(f)} for f in sorted(d.iterdir()) if f.is_file()]}
            for d in dirs]}))
        source = '#include "sdbus_io.h"\nconst unsigned long values[] = {\n' + ',\n'.join(expr.values()) + '};\n'
        flags = ['--target=thumbv7-pc-windows-msvc', '-fms-extensions', '-fms-compatibility-version=19.15',
                 '-D_ARM_=1', '-D_KERNEL_MODE=1', '-D_WIN32_WINNT=0x0A00', '-DNTDDI_VERSION=0x0A000003',
                 '-ivfsoverlay', str(overlay), '-I', str(ROOT / 'wifi')]
        asm = subprocess.check_output([cc, *flags, *[s for d in dirs for s in ('-isystem', str(d))], '-S', '-x', 'c', '-', '-o', '-'],
                                      input=source, text=True)
    values = [int(i, 0) & 0xffffffff for i in re.findall(r'^\s*\.long\s+(-?(?:0x[0-9a-fA-F]+|[0-9]+))', asm.split('values:', 1)[1], re.M)]
    if len(values) != len(expr):
        raise ValueError(f'emitted {len(values)} values, expected {len(expr)}')
    return dict(zip(expr, values))


def signed(v):
    return v - (1 << 32) if v & 0x80000000 else v


class Transport(Miniport):
    """The linked miniport; the call under test is the static direct(). SdBusSubmitRequest is the sdbus.lib
    wrapper linked into the image: it is replaced at its entry, as the shared harness replaces mw_win_open."""
    def __init__(self, abi, sd):
        super().__init__(abi)
        self.sd = sd
        submit = self.sym['SdBusSubmitRequest']
        self.stubs[submit] = 'SdBusSubmitRequest'
        self.u.hook_add(UC_HOOK_CODE, self.dispatch, begin=submit, end=submit)
        statics = (PACKAGE / 'MochaWlan.map').read_text().split('Static symbols', 1)[1]
        found = re.findall(r'^\s*[\da-f]+:[\da-f]+\s+direct\s+([\da-fA-F]{8,16})\s+(\S+)\s*$', statics, re.M)
        transport = [int(a, 16) for a, obj in found if obj == 'MochaFullmac:sdbus_io.obj']
        assert len(transport) == 1, found
        self.direct = transport[0]
        self.submitted = []
        self.reply = (0, 2, 0x1000)

    def dispatch(self, u, pc, size, unused):
        if self.stubs.get(pc) != 'SdBusSubmitRequest':
            return super().dispatch(u, pc, size, unused)
        context, packet = self.arg(0), self.arg(1)
        k = self.sd
        raw = self.read(packet, k['SDBUS_REQUEST_PACKET'])
        desc = packet + k['SDBUS_REQUEST_PACKET.Parameters.DeviceCommand.CmdDesc']
        field = lambda base, record, name: int.from_bytes(self.read(base + k[f'{record}.{name}'], k[f'{record}.{name}.size']), 'little')
        self.submitted.append(dict(
            context=context,
            function=field(packet, 'SDBUS_REQUEST_PACKET', 'RequestFunction'),
            command=tuple(field(desc, 'SDCMD_DESCRIPTOR', n) for n in LAYOUT['SDCMD_DESCRIPTOR'].split()),
            argument=field(packet, 'SDBUS_REQUEST_PACKET', 'Parameters.DeviceCommand.Argument'),
            mdl=field(packet, 'SDBUS_REQUEST_PACKET', 'Parameters.DeviceCommand.Mdl'),
            length=field(packet, 'SDBUS_REQUEST_PACKET', 'Parameters.DeviceCommand.Length'),
            response_before=raw[k['SDBUS_REQUEST_PACKET.ResponseData']:k['SDBUS_REQUEST_PACKET.ResponseData'] + 16].hex()))
        status, length, response = self.reply
        u.mem_write(packet + k['SDBUS_REQUEST_PACKET.ResponseData'], p32(response))
        u.mem_write(packet + k['SDBUS_REQUEST_PACKET.ResponseLength'], bytes([length]))
        u.reg_write(REGS[0], status & 0xffffffff)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def call(self, fn, write, address, value, *, cancelled=0, reply=(0, 2, 0x1000)):
        k = self.sd
        bus = self.alloc(k['MW_WIN_BUS'])
        self.u.mem_write(bus, bytes(k['MW_WIN_BUS']))
        self.put32(bus + k['MW_WIN_BUS.f1.bus.Context'], 0x5d0c0000)
        self.u.mem_write(bus + k['MW_WIN_BUS.f1.function'], bytes([1]))
        self.put32(bus + k['MW_WIN_BUS.cancelled'], cancelled)
        byte = self.alloc(4, bytes([value]))
        self.reply = reply
        before = len(self.submitted)
        result = signed(self.start(self.direct, [bus, fn, write, address, byte]))
        return dict(result=result, submitted=self.submitted[before:], value=self.read(byte, 1)[0],
                    last_status=self.word(bus + k['MW_WIN_BUS.lastStatus']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    if not __debug__:
        parser.error('Python assertions must be enabled')
    sd = layout()
    m = Transport(load(), sd)
    k = sd
    mw = {n: signed(k[n]) for n in ('MW_OK', 'MW_IO', 'MW_RANGE', 'MW_OFFLINE')}
    write_cmd = (k['SDCMD_IO_RW_DIRECT'], k['SDCC_STANDARD'], k['SDTD_WRITE'], k['SDTT_CMD_ONLY'], k['SDRT_5'])
    read_cmd = (k['SDCMD_IO_RW_DIRECT'], k['SDCC_STANDARD'], k['SDTD_READ'], k['SDTT_CMD_ONLY'], k['SDRT_5'])
    assert write_cmd[0] == 52
    cases = []

    def case(text, got):
        cases.append(dict(case=text, result=got['result'], submitted=[
            dict(s, argument=f"{s['argument']:#010x}") for s in got['submitted']], last_status=f"{got['last_status']:#010x}"))

    # F2 abort: one CMD52 write of 2 to F0 register 6, through the F1 interface, nothing else in the packet.
    got = m.call(0, 1, 6, 2)
    one, = got['submitted']
    assert got['result'] == mw['MW_OK'] and got['last_status'] == 0
    assert (one['context'], one['function'], one['command']) == (0x5d0c0000, k['SDRF_DEVICE_COMMAND'], write_cmd)
    assert one['argument'] == cmd52(1, 0, 6, 2) == 0x80000c02 and one['mdl'] == 0 and one['length'] == 0
    assert one['response_before'] == '00' * 16
    case('F2 abort: CMD52 write, function 0, register 6, data 2, R5, no data phase; MW_OK', got)
    for reply, status, text in [((k['STATUS_IO_TIMEOUT'], 2, 0x1000), k['STATUS_IO_TIMEOUT'], 'bus driver reports a timeout'),
                                ((0, 2, 0x1800), k['STATUS_DEVICE_PROTOCOL_ERROR'], 'R5 ERROR flag set'),
                                ((0, 2, 0x8000), k['STATUS_DEVICE_PROTOCOL_ERROR'], 'R5 COM_CRC_ERROR flag set'),
                                ((0, 0, 0x1000), k['STATUS_DEVICE_PROTOCOL_ERROR'], 'no response bytes')]:
        got = m.call(0, 1, 6, 2, reply=reply)
        assert got['result'] == mw['MW_IO'] and got['last_status'] == status and len(got['submitted']) == 1, (text, got)
        case(f'F2 abort, {text}: MW_IO with the status kept', got)
    # Any other abort value is refused before the bus: RES (bit 3) resets the whole card.
    for value in (0, 1, 3, 4, 7, 8, 0x0a, 0xff):
        got = m.call(0, 1, 6, value)
        assert got['result'] == mw['MW_RANGE'] and not got['submitted'], (value, got)
    case('abort values 0, 1, 3, 4, 7, 8 (RES), 0x0a (RES with F2), 0xff: MW_RANGE, nothing sent', got)
    # Unchanged paths: other F0 writes still refused, IOEx still written, register 6 still readable.
    got = m.call(0, 1, 7, 2)
    assert got['result'] == mw['MW_RANGE'] and not got['submitted']
    case('F0 write to register 7: MW_RANGE, nothing sent (shared helper unchanged)', got)
    got = m.call(0, 1, 2, 6)
    one, = got['submitted']
    assert got['result'] == mw['MW_OK'] and one['command'] == write_cmd and one['argument'] == cmd52(1, 0, 2, 6)
    case('F0 IOEx write (register 2, value 6): still the shared helper, same CMD52', got)
    got = m.call(0, 0, 6, 0, reply=(0, 2, 0x1000 | 0x5a))
    one, = got['submitted']
    assert got['result'] == mw['MW_OK'] and one['command'] == read_cmd and one['argument'] == cmd52(0, 0, 6) and got['value'] == 0x5a
    case('F0 read of register 6: a plain CMD52 read, the response byte returned', got)
    got = m.call(0, 1, 6, 2, cancelled=1)
    assert got['result'] == mw['MW_OFFLINE'] and not got['submitted']
    case('cancelled transport: MW_OFFLINE, nothing sent', got)

    result = dict(boundary='real ARMNT instructions of the linked F1 transport entry (static direct in sdbus_io.obj) and the '
                           'shared helper it calls; the linked sdbus.lib SdBusSubmitRequest replaced at its entry; no device, bus driver or Windows',
                  hardware_tested=False, windows_executed=False,
                  sys_sha256=m.digest, map_sha256=m.map_digest, backend_sha256=m.backend_digest,
                  direct_address=f'{m.direct:#x}', layout=sd,
                  runner_sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in
                                 [Path(__file__), Path(__file__).with_name('armnt.py'), Path(model.__file__)]},
                  cases=cases, result='pass')
    (OUT / 'sdbus-abort-armnt.json').write_text(json.dumps(result, indent=2) + '\n')
    print(f'PASS: {len(cases)} transport cases on {m.digest}')


if __name__ == '__main__':
    main()
