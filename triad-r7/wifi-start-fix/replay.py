#!/usr/bin/env python3
"""Why function 2 of the WLAN chip did not start on the board (Code 10, 0xC00000BB).

Runs Microsoft's sdport.sys 15035 and the signed mochawifi.sys that is on the card in one emulated
CPU: sdport identifies the chip, then starts function 2, and every bus operation it asks for is
answered by the real host driver. Only the chip (CMD0/3/5/7/8/52) is a model. No tablet, no card.
Also runs the request routine inside the signed MochaSdio.sys the way mw_sd_open() reaches it first.

  python3 -B replay.py           run and print
  python3 -B replay.py --write   also store replay.json
  python3 -B replay.py --verify  run again and compare with replay.json
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import zipfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / 'windows-desktop/sdmmc3-driver'), str(ROOT / 'wifi-board')]     # both have a build.py; the first one is wanted
import pefile
import test_driver as sd
import verify as board
from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

SDPORT = ROOT / 'build/win15035-idle-check.3nBYD9X5/sdport.sys'
RELEASE = ROOT / 'build/windows-triad-r7/wifi-card-1-release/wifi-43221ae0-7785d40c/Mocha-AVWiFi-15035-ARM32.zip'
BUILD = ROOT / 'build/windows-avwifi-15035/wifi-board'
PINS = {SDPORT: 'ac5249a865f1a233', RELEASE: None}
HOST_ON_CARD = 'fe74523c31fbe790b32792e5972557e91e6fcbe2e1b91ae5d268da62dd0a625d'
F2_ON_CARD = '6920151791bc160fe5acc16be0730911b4adecf5aac51f323a9e652432171385'
R4_ON_BOARD = 0xb0ffff00        # ../2026-12-25b-ap-desk4-wifi-1-field.json
OPS = {1: 'ResetHw', 2: 'ResetHost', 3: 'SetClock', 4: 'SetVoltage', 5: 'SetPower', 6: 'SetBusWidth', 7: 'SetBusSpeed',
       8: 'SetSignalingVoltage', 9: 'SetDriveStrength', 10: 'SetDriverType', 11: 'SetPresetValue', 12: 'SetBlockGapInterrupt', 13: 'ExecuteTuning'}
# functions of sdport.sys 15035 (offsets from its image base)
COMMAND, EVENTS, GET_REQUEST, WAIT_REQUEST, FREE_REQUEST, FREE_REQUEST2, CARD_CHANGED = 0x2fa0, 0x4700, 0x3070, 0x30c4, 0x3098, 0x30f4, 0xa7c8
IDENTIFY, START = 0x7708, 0x6e30
WORK, STUB2 = 0x5000000, 0x6000000
ADAPTER, MINIPORT, SLOT, PDO, REQUEST = WORK, WORK + 0x2000, WORK + 0x3000, WORK + 0x8000, WORK + 0x9000
sha = lambda b: hashlib.sha256(b).hexdigest()


def cis(fn, speed):
    """Card information of one function; only the two identity numbers were read on the board, the rest is made up."""
    size = {0: 0x200, 1: 0x40}.get(fn, 0x200)
    more = bytes([0, *size.to_bytes(2, 'little'), speed]) if not fn else bytes([1, 0, 0x11, *bytes(9), *size.to_bytes(2, 'little'), *bytes(28)])
    return bytes([0x20, 4, 0xd0, 2, 0x54, 0x43, 0x22, len(more), *more, 0xff])


class Pair(board.WinHost):
    """The host driver, with sdport.sys beside it in the same address space."""
    def __init__(self, folder, speed, high_speed, limit=None):
        super().__init__(folder, r4=R4_ON_BOARD)
        self.trace, self.waiting, self.limit = [], None, limit
        self.card = {0: 0x43, 8: 0x02, 0x13: high_speed}
        for fn, ptr in ((0, 0x1000), (1, 0x1100), (2, 0x1200), (3, 0x1300)):
            for i in range(3): self.card[fn * 256 + 9 + i] = ptr >> 8 * i & 255
            for i, b in enumerate(cis(fn, speed)): self.card[ptr + i] = b
        pe = pefile.PE(str(SDPORT)); uc = self.uc; self.port = pe.OPTIONAL_HEADER.ImageBase
        uc.mem_map(self.port, pe.OPTIONAL_HEADER.SizeOfImage + 0xfff & ~0xfff); uc.mem_write(self.port, pe.get_memory_mapped_image())
        uc.mem_map(WORK, 0x10000); uc.mem_map(STUB2, 0x1000); self.stubs2 = {}
        for dll in pe.DIRECTORY_ENTRY_IMPORT:
            for ent in dll.imports:
                at = STUB2 + 4 * len(self.stubs2); self.stubs2[at] = ent.name.decode(); uc.mem_write(at, b'\x70\x47'); self.put(ent.address, at | 1)
        uc.hook_add(UC_HOOK_CODE, self.kernel, begin=STUB2, end=STUB2 + 0xfff)
        for at, does in ((COMMAND, self.command), (EVENTS, lambda: 0), (GET_REQUEST, lambda: REQUEST), (WAIT_REQUEST, lambda: REQUEST),
                         (FREE_REQUEST, lambda: 0), (FREE_REQUEST2, lambda: 0), (CARD_CHANGED, lambda: 0)):
            uc.hook_add(UC_HOOK_CODE, self.replace, does, begin=self.port + at, end=self.port + at)
        self.bus_entry = self.base + self.manifest['symbols']['MochaBusOperation']
        uc.hook_add(UC_HOOK_CODE, self.bus_called, begin=self.bus_entry, end=self.bus_entry)
        uc.hook_add(UC_HOOK_CODE, self.bus_returned, begin=self.port, end=self.port + 0xffff)
        sd.check(self.call('DriverEntry', 0x11, 0x22) == 0 and self.init(0x700b0000) == 0, 'the host driver did not initialise')
        self.put(ADAPTER + 0x9c, MINIPORT); self.put(ADAPTER + 0xbc, sd.SLOT - 8); self.put(ADAPTER + 0x74, 1)
        self.put(MINIPORT + 0x30, self.bus_entry | 1)
        self.put(SLOT + 8, ADAPTER); self.call('MochaGetSlotCapabilities', sd.SLOT, SLOT + 0xab0)
        for at, value in ((0x10, 0), (0x94, 2), (0x98, 1), (0x580, SLOT)): self.put(PDO + at, value)

    def arguments(self, n=4): return [self.uc.reg_read(r) for r in sd.ARG_REGS[:n]]

    def replace(self, uc, address, size, does):
        result, back = does(), uc.reg_read(UC_ARM_REG_LR)
        uc.reg_write(UC_ARM_REG_R0, result); uc.reg_write(UC_ARM_REG_PC, back)

    def kernel(self, uc, address, size, _):
        name = self.stubs2[address]; a, b, c, d = self.arguments(); result = 0
        if name == 'RtlCompareMemory':
            x, y = bytes(uc.mem_read(a, c)), bytes(uc.mem_read(b, c)); result = next((i for i in range(c) if x[i] != y[i]), c)
        elif name not in ('KeGetCurrentIrql', 'KeWaitForSingleObject', 'KeStallExecutionProcessor'): raise AssertionError('unexpected import ' + name)
        uc.reg_write(UC_ARM_REG_R0, result)

    def command(self):
        slot, request, what, argument = self.arguments(); index = self.get(what, 1); reply = 0
        if index == 8: self.trace.append('CMD8 -> no answer'); return sd.TIMEOUT        # an SDIO-only chip stays silent
        if index == 5: reply = R4_ON_BOARD
        elif index == 3: reply = 0x10000
        elif index == 52:
            at = (argument >> 28 & 7) * 0x20000 + (argument >> 9 & 0x1ffff)
            if argument >> 31: self.card[at] = argument & 255
            reply = 0x1000 | self.card.get(at, 0)
        self.trace.append(f'CMD{index} {argument:08x} -> {reply:08x}'); self.put(request + 0x60, reply)
        return 0

    def bus_called(self, uc, address, size, _):
        private, op = self.arguments(2); kind, value = self.get(op), self.get(op + 4)
        if self.limit and kind == 3 and value > self.limit: self.put(op + 4, self.limit)
        self.waiting = uc.reg_read(UC_ARM_REG_LR) & ~1, kind, value

    def bus_returned(self, uc, address, size, _):
        if self.waiting and address == self.waiting[0]:
            _, kind, value = self.waiting; self.waiting = None
            self.trace.append(f'{OPS[kind]}({value}) -> {uc.reg_read(UC_ARM_REG_R0):08x}')

    def run(self, at, argument):
        self.trace = []; uc = self.uc
        uc.reg_write(UC_ARM_REG_SP, sd.STACK + 0xe000); uc.reg_write(UC_ARM_REG_LR, sd.STOP | 1); uc.reg_write(UC_ARM_REG_R0, argument)
        uc.emu_start(self.port + at | 1, sd.STOP, count=3000000)
        sd.check(uc.reg_read(UC_ARM_REG_PC) == sd.STOP, 'the emulated function did not return')
        return uc.reg_read(UC_ARM_REG_R0), self.trace


def on_card(folder):
    """The signed host driver from the release that was copied to the card; symbols from its unsigned build."""
    with zipfile.ZipFile(RELEASE) as z: signed, f2 = z.read('packages/01/mochawifi.sys'), z.read('packages/02/MochaSdio.sys')
    sd.check(sha(signed) == HOST_ON_CARD and sha(f2) == F2_ON_CARD, 'not the files that are on the card')
    build = json.loads((BUILD / 'build.json').read_bytes()); old = (BUILD / 'mochawifi.sys').read_bytes()
    sd.check(sha(old) == build['sha256'], 'the host build changed')
    a, b = pefile.PE(data=signed), pefile.PE(data=old)
    for x, y in zip(a.sections, b.sections):
        sd.check((x.Name, x.VirtualAddress) == (y.Name, y.VirtualAddress), 'layout differs')
        sd.check(x.Name.rstrip(b'\0') != b'.text' or x.get_data() == y.get_data(), 'code differs')
    (folder / 'mochasd3.sys').write_bytes(signed); (folder / 'build.json').write_text(json.dumps(dict(build, sha256=HOST_ON_CARD)))


def first_request(f2):
    """SdBusSubmitRequest() of the signed MochaSdio.sys, before and after InitializeInterface() has stored the target device."""
    pe = pefile.PE(data=f2); base = pe.OPTIONAL_HEADER.ImageBase; submit, inner = 0x2f30, 0x2ea0; answers = {}
    for name, target in (('before InitializeInterface', 0), ('after InitializeInterface', WORK + 0x400)):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB); uc.mem_map(base, pe.OPTIONAL_HEADER.SizeOfImage + 0xfff & ~0xfff); uc.mem_write(base, pe.get_memory_mapped_image())
        uc.mem_map(WORK, 0x10000); uc.mem_map(STUB2, 0x1000); asked = []
        for i, ent in enumerate(e for dll in pe.DIRECTORY_ENTRY_IMPORT for e in dll.imports): uc.mem_write(ent.address, (STUB2 + 4 * i | 1).to_bytes(4, 'little'))
        names = [e.name.decode() if e.name else '?' for dll in pe.DIRECTORY_ENTRY_IMPORT for e in dll.imports]
        uc.mem_write(STUB2, b'\x70\x47\x00\xbf' * 0x400)
        def kernel(uc, address, size, _):
            asked.append(names[address - STUB2 >> 2])
            if asked[-1] != 'KeInitializeEvent': uc.emu_stop()
        uc.hook_add(UC_HOOK_CODE, kernel, begin=STUB2, end=STUB2 + 0xeff)
        uc.mem_write(WORK, b'SDIC' + target.to_bytes(4, 'little') + (WORK + 0x800).to_bytes(4, 'little'))
        for reg, value in ((UC_ARM_REG_SP, WORK + 0xf000), (UC_ARM_REG_LR, STUB2 + 0xf00 | 1), (UC_ARM_REG_R0, WORK), (sd.ARG_REGS[1], WORK + 0x1000)): uc.reg_write(reg, value)
        uc.emu_start(base + submit | 1, STUB2 + 0xf00, count=100000)
        answers[name] = f'{uc.reg_read(UC_ARM_REG_R0):08x}' if uc.reg_read(UC_ARM_REG_PC) == STUB2 + 0xf00 else 'goes on: ' + asked[-1]
    return answers


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--write', action='store_true'); ap.add_argument('--verify', action='store_true'); args = ap.parse_args()
    sd.check(sha(SDPORT.read_bytes()).startswith(PINS[SDPORT]), 'sdport.sys changed')
    with tempfile.TemporaryDirectory() as t:
        folder = Path(t); on_card(folder); runs = []
        for speed, high in ((0x32, 0), (0x32, 1), (0x5a, 1), (0, 1)):
            for limit in (None, 25000):
                p = Pair(folder, speed, high, limit); found, how = p.run(IDENTIFY, SLOT)
                fastest = p.get(SLOT + 0xb8); started, steps = p.run(START, PDO)
                runs.append(dict(chip_says=dict(tran_speed=f'{speed:#04x}', high_speed=high), host='as on the card' if limit is None else 'what if: at most 25 MHz',
                                 identify=f'{found:08x}', sdport_wants_khz=fastest, start_function_2=f'{started:08x}',
                                 identify_steps=len(how), last_steps=steps[-9:], start_steps=[s for s in steps if s.startswith(('Set', 'Reset', 'Exec'))]))
    result = dict(kind='offline replay', label='离线', sdport_sha256=sha(SDPORT.read_bytes()), host_sha256=HOST_ON_CARD, r4=f'{R4_ON_BOARD:08x}',
                  board=dict(photo_sha256='fed87bca88453389fade88102b91511821a4ac2afc9a05b24c3cc53f92492e01', code=10, status='c00000bb'), runs=runs,
                  same_as_board=all(r['start_function_2'] == ('c00000bb' if r['host'] == 'as on the card' else '00000000') and r['identify'] == '00000000' for r in runs))
    with zipfile.ZipFile(RELEASE) as z: result['f2_sha256'], result['f2_first_request'] = F2_ON_CARD, first_request(z.read('packages/02/MochaSdio.sys'))
    out = HERE / 'replay.json'; text = json.dumps(result, ensure_ascii=False, indent=1) + '\n'
    if args.verify: sd.check(out.read_text() == text, 'replay.json differs'); print('verify OK', sha(text.encode())[:16]); return
    for r in runs: print(json.dumps({k: v for k, v in r.items() if k != 'last_steps'}, ensure_ascii=False))
    print('same as on the board:', result['same_as_board']); print('first request of function 2:', result['f2_first_request'])
    if args.write: out.write_text(text); print(out.name, sha(text.encode()))


if __name__ == '__main__':
    main()
