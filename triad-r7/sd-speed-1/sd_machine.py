"""A small computer for the TF card's driver: Microsoft's sdport.sys and sdstor.sys of 15035 and the linked driver, all as they
are, together with a model of the SDHCI controller, of an SD card and of time. Used by speed_test.py; imports of TESTS and
BUILD must be possible before, see there.

The port does everything that it does on the tablet: it looks at the card for the first time (0x7708), starts it (0x6e30),
takes requests from SDSTOR, handles interrupts, timers and its error recovery. What is a model: the kernel's locks, events,
timers, work items and DPCs, the controller, the card. Time only passes in the model, in units of 100 ns.

The model is strict. It stops the test when the driver or the port does something that real hardware would not forgive:
  a command while the lines are busy, or without a clock, or faster than the card allows in its present mode
  DMA outside of the driver's buffer, or across a line where the controller would stop and wait
  reading or writing the data port when there is nothing to read or no room
  touching the buffer while the controller uses it: it moves the data only at the very end
"""
from collections import deque
import ctypes
import hashlib
import heapq
import struct

import pefile

import test_driver
import test_pio_path_15035 as pio
from replay_wp_15035 import CHILD, CONTROLLER, ORIGINALS, PORT_SLOT, TABLE
from test_driver import ARG_REGS, REQUEST, SCRATCH, SLOT, STOP, WIDTH, check
from test_pio_path_15035 import (ARENA, COMPLETE_DPC, FDO, INTERRUPT, IO_STACK, IRP, IRQ_DPC, KERNEL, MDL, PDO, SECTOR, arm)
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn.unicorn_py3.unicorn import uclib

R0, R1, R2, LR, PC, SP = arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R1, arm.UC_ARM_REG_R2, arm.UC_ARM_REG_LR, arm.UC_ARM_REG_PC, arm.UC_ARM_REG_SP
BUFFER, BUFFER_PHYSICAL, BUFFER_BYTES = 0x8000000, 0xa0100000, 0x100000
CALLER, CALLER_BYTES, STACKS, ENTRY, FIFO, SHORT = 0x9000000, 0x202000, 0x3100000, 0x8200000, 0x8210000, 0x8220000
# In front of the port's functions for 32-bit registers, for the data port only (offset 0x20). All words of a block but the last are taken
# from memory (FIFO: words left, pointer; the same for writes) or put there without Python. Then, or for any other register: as usual.
SHORT_READ = (0x2920, 0xd108, 0x4a05, 0x6813, 0xb12b, 0x3b01, 0x6013, 0x6853, 0xcb01, 0x6053, 0x4770, 0x4b02, 0x4718, 0xbf00)
SHORT_WRITE = (0x2920, 0xd10b, 0x4b07, 0xb410, 0x689c, 0xb134, 0x3c01, 0x609c, 0x68dc, 0xc404, 0x60dc, 0xbc10, 0x4770, 0xbc10, 0x4b02, 0x4718, 0xbf00, 0xbf00)
MS, SECOND = 10_000, 10_000_000
CMD_DONE, DATA_DONE, WRITE_READY, READ_READY, INSERTED, REMOVED = 1, 2, 0x10, 0x20, 0x40, 0x80
NO_ANSWER, COMMAND_CRC, DATA_TIMEOUT, DATA_CRC, DATA_END = (1 << n for n in (16, 17, 20, 21, 22))
STATES = ('idle', 'ready', 'ident', 'stby', 'tran', 'data', 'rcv', 'prg', 'dis')
MORE, PENDING, TIMED_OUT = 0xc0000016, 0x103, 0xc00000b5


class Registers:
    """R0 to R3 and SP with a single call of the emulator's library; one by one they took most of the time."""

    def __init__(self, uc):
        numbers = (*ARG_REGS, SP)
        self.handle, self.count = uc._uch, len(numbers)
        self.values = (ctypes.c_uint64 * self.count)()
        self.numbers = (ctypes.c_int * self.count)(*numbers)
        self.places = (ctypes.c_void_p * self.count)(*(ctypes.addressof(self.values) + 8 * i for i in range(self.count)))
        self.result = ctypes.c_uint64()

    def read(self):
        check(uclib.uc_reg_read_batch(self.handle, self.numbers, self.places, self.count) == 0, 'the emulator')
        return self.values[:]

    def answer(self, value):
        self.result.value = value
        check(uclib.uc_reg_write(self.handle, R0, ctypes.byref(self.result)) == 0, 'the emulator')


class Stuck(Exception):
    """Nothing will ever happen again."""


class Card:
    """An SD memory card at the level of its commands."""

    def __init__(self, sectors=8192, blocks=True, switches=True, csd=None):
        self.data = bytearray(hashlib.shake_256(b'Mocha TF card').digest(sectors * SECTOR))
        self.counts_blocks, self.switches, self.csd = blocks, switches, csd
        self.present, self.log = True, []
        self.start_again()

    def start_again(self):
        self.state, self.rca, self.wide, self.fast, self.app, self.asked, self.errors = 'idle', 0, False, False, False, 0, 0

    def command(self, index, argument, khz):
        """(answer, data): the answer is None, a number, or bytes for a long one; the data are bytes, or (first sector, reading)."""
        if not self.present:
            return None, None
        app, self.app, state = self.app, False, self.state
        limit = 400 if state in ('idle', 'ready', 'ident') else 50_000 if self.fast else 25_000
        check(khz <= limit, f'CMD{index} at {khz} kHz, the card allows {limit}')
        self.log.append(('A' if app else '') + f'CMD{index}')
        word = STATES.index(state) << 9 | (0x100 if state != 'prg' else 0) | (0x20 if app else 0) | self.errors
        self.errors, long = 0, bytes([0x40, 0x0e, 0, self.csd or (0x5a if self.fast else 0x32), 0x5b, 0x59, 0, 0, 0xed, 0xc8, 0x7f, 0x80, 0x0a, 0x40, 0])
        mine = argument >> 16 == self.rca
        if index == 0:
            self.start_again()
            return None, None
        if index == 8 and state == 'idle':
            return argument & 0xfff, None
        if index == 55 and (state == 'idle' or mine):
            self.app = True
            return word | 0x20, None
        if app and index == 41 and state in ('idle', 'ready'):
            self.asked += bool(argument & 0xffffff)
            ready = self.asked > 2
            if ready:
                self.state = 'ready'
            return 0x00ff8000 | (0x80000000 | self.counts_blocks << 30 if ready else 0), None
        if index == 2 and state == 'ready':
            self.state = 'ident'
            return bytes([0x1b]) + b'SMMOCHA' + bytes([0x10, 1, 2, 3, 4, 1, 0x65]), None
        if index == 3 and state in ('ident', 'stby'):
            self.state, self.rca = 'stby', 0xb368
            return self.rca << 16 | STATES.index(state) << 9 | 0x100, None
        if index == 9 and state == 'stby' and mine:
            return long, None
        if index == 10 and state == 'stby' and mine:
            return bytes(15), None
        if index == 7 and state == 'stby' and mine:
            self.state = 'tran'
            return word, None
        if index == 7 and state in ('tran', 'data') and not mine:
            self.state = 'stby'
            return None, None
        if index == 13 and not app and mine and state not in ('idle', 'ready', 'ident'):
            return word, None
        if index == 12 and state in ('data', 'rcv'):
            self.state = 'tran'
            return word, None
        if state == 'tran':
            if app and index == 6:
                self.wide = argument & 3 == 2
                return word, None
            if app and index == 51:
                return word, bytes([2, 0x35, 0x80, 0, 0, 0, 0, 0])
            if app and index == 13:
                return word, bytes([0x80 if self.wide else 0]) + bytes(63)
            if app and index == 42 or index == 16:
                return word, None
            if index == 6 and not app:
                wanted, chosen = argument & 15, int(self.fast)
                if wanted <= 1 or wanted == 15:
                    unable = not self.switches or argument >> 31 and self.switches != True      # noqa: E712  'only says so'
                    chosen = 15 if wanted == 1 and unable else chosen if wanted == 15 else wanted
                    if argument >> 31 and chosen != 15:
                        self.fast = chosen == 1
                status = bytearray(64)
                status[0:2], status[12:14], status[16] = b'\0\xc8', bytes([0x80, 3 if self.switches else 1]), chosen
                return word, bytes(status)
            if index in (17, 18, 24, 25):
                first = argument if self.counts_blocks else argument // SECTOR
                check(first < len(self.data) // SECTOR and (self.counts_blocks or not argument % SECTOR), f'CMD{index} at {argument:#x}, outside of the card')
                self.state = 'data' if index < 20 else 'rcv'
                return word, (first, index < 20)
        self.errors |= 1 << 22                                  # an illegal command; the next answer says so
        return None, None


class Host(test_driver.ArmHost):
    """The controller, and the part of the kernel that the driver calls."""

    sim, card = None, None
    speed, memory, log_entries, words, accesses, interrupts = None, True, True, 0, 0, 0   # speed: the value in the registry
    now, sequence, recording, burst, shows_busy, shows_dat0, exact, entry_bytes = 0, 0, False, True, False, True, False, 0

    def __init__(self, out):
        self.trace = [] if self.recording else None             # everything the driver does outside of itself
        self.events, self.told, self.keys, self.owned = [], [], set(), False
        self.khz, self.command_busy, self.data_busy, self.flow, self.epoch = 0, False, False, None, [0, 0]
        self.commands, self.trouble, self.clock_log = [], lambda **_: None, []
        super().__init__(out)
        self.registers = Registers(self.uc)
        self.data_in, self.data_out = (next(a for a, name in self.stubs.items() if name == f'SdPort{way}RegisterUlong') for way in ('Read', 'Write'))
        for at, size in ((BUFFER, BUFFER_BYTES), (CALLER, CALLER_BYTES), (STACKS, 0x40000), (ENTRY, 0x1000), (FIFO, 0x1000), (SHORT, 0x1000)):
            self.uc.mem_map(at, size)
        for i, (stub, code) in enumerate(((self.data_in, SHORT_READ), (self.data_out, SHORT_WRITE))):
            slot = next(x.address for d in pefile.PE(str(out / 'mochasd3.sys')).DIRECTORY_ENTRY_IMPORT for x in d.imports if x.name.decode() == self.stubs[stub])
            check(self.get(slot) == stub | 1, 'the import table')
            self.uc.mem_write(SHORT + 0x100 * i, struct.pack(f'<{len(code)}HII', *code, FIFO, stub | 1))
            self.put(slot, SHORT + 0x100 * i | 1)

    # time
    def later(self, after, what, line=None):
        """line 0 or 1: only when the command line or the data lines have not been reset until then."""
        self.sequence += 1
        epoch = None if line is None else self.epoch[line]
        heapq.heappush(self.events, (self.now + int(after), self.sequence, what, line, epoch))

    def pass_time(self, units):
        end = self.now + int(units)
        while self.events and self.events[0][0] <= end:
            at, _, what, line, epoch = heapq.heappop(self.events)
            self.now = max(self.now, at)
            if line is None or self.epoch[line] == epoch:
                what()
        self.now = max(self.now, end)

    # the driver's imports
    def external(self, uc, address, size, _):
        flow = self.flow
        a, b, c, d, stack = self.registers.read()
        if flow and flow['short'] and b == 0x20:  # the last word of a block; the others have gone the short way
            left, end = self.get(FIFO + (0 if flow['reading'] else 8)), self.get(FIFO + (4 if flow['reading'] else 12))
            check(not left and end == FIFO + 0x100 + 4 * flow['short'], 'words left in the data port')
            if not flow['reading']:
                flow['words'] = list(struct.unpack(f"<{flow['short']}I", uc.mem_read(FIFO + 0x100, 4 * flow['short'])))
            self.words, self.accesses, self.now, flow['short'] = self.words + flow['short'], self.accesses + flow['short'], self.now + 2 * flow['short'], 0
        if flow and b == 0x20:                                  # the data port, thousands of times: without detours
            write = address == self.data_out
            if write and flow.get('room') or address == self.data_in and flow.get('words') and flow['reading']:
                self.accesses += 1
                self.words += 1
                if self.trace is not None:
                    self.trace.append(('data', c if write else flow['words'][0]))
                if write:
                    flow['words'].append(c)
                    flow['room'] -= 1
                    over = not flow['room']
                else:
                    self.registers.answer(flow['words'].popleft())
                    over = not flow['words']
                if over or self.events and self.events[0][0] <= self.now + 2:
                    if over:
                        (self.block_given if write else self.block_taken)()
                    self.pass_time(2)
                    self.sim.preempt()
                else:
                    self.now += 2
                return
        name = self.stubs[address]
        if self.trace is not None and not name.startswith('SdPortReadRegister'):
            self.trace.append((name, b, c) if name.startswith('SdPortWriteRegister') else (name, a) if name == 'SdPortWait' else name)
        if name.startswith('SdPortReadRegister'):
            value = self.read(b, WIDTH[name[18:]])
            if self.trace is not None:
                self.trace.append((name, b, value))
            self.registers.answer(value)
        elif name.startswith('SdPortWriteRegister'):
            self.write(b, WIDTH[name[19:]], c)
        elif name == 'SdPortWait':
            check(self.irql < 2 or a <= 50 or self.sim is None, f'{a} microseconds at IRQL {self.irql}')
            wait = a * 10
            if self.sim and not self.exact and self.irql < 2 and a <= 50 and self.events:   # a thread may always be away for longer: until something happens,
                wait = max(wait, min(self.events[0][0] - self.now, 2000))   # but not longer than 200 us. This saves thousands of polls
            self.pass_time(wait)
        elif name == 'KeQueryInterruptTimePrecise':
            self.put(a, self.now, 8)
            uc.reg_write(R0, self.now & 0xffffffff), uc.reg_write(R1, self.now >> 32)
        elif name == 'ZwOpenKey':
            check(self.irql == 0 and b == 0x20019 and self.get(c) == 24 and self.get(c + 12) == 0x240 and self.get(c + 8) == 0x22, 'the service\'s key')
            self.keys.add(0x44)
            self.put(a, 0x44)
            uc.reg_write(R0, 0)
        elif name == 'ZwQueryValueKey':
            length, text = self.get(b, 2), self.get(b + 4)
            check(a in self.keys and c == 2 and bytes(uc.mem_read(text, length)).decode('utf-16-le') == 'Speed', 'the value')
            kind, data = (4, struct.pack('<I', self.speed)) if isinstance(self.speed, int) else self.speed or (0, b'')
            reply = struct.pack('<III', 0, kind, len(data)) + data
            if self.speed is None:
                uc.reg_write(R0, 0xc0000034)
            elif len(reply) > self.get(stack):
                uc.reg_write(R0, 0x80000005)
            else:
                uc.mem_write(d, reply)
                uc.reg_write(R0, 0)
            self.put(self.get(stack + 4), len(reply))
        elif name == 'ZwClose':
            self.keys.remove(a)
            uc.reg_write(R0, 0)
        elif name == 'MmAllocateContiguousMemorySpecifyCache':
            check((a, c, d, *(self.get(stack + 4 * i) for i in range(5))) == (BUFFER_BYTES, 0, 0, 0xffffffff, 0, BUFFER_BYTES, 0, 2) and self.irql == 0 and not self.owned, 'the buffer')
            self.owned = bool(self.memory)
            uc.reg_write(R0, BUFFER if self.memory else 0)
        elif name == 'MmGetPhysicalAddress':
            check(b == BUFFER and self.owned, 'physical address of something else')     # R0: where the 8 bytes go
            self.put(a, BUFFER_PHYSICAL + (0x80000 if self.memory == 'crooked' else 0) + (int(self.memory == 'high') << 32), 8)
        elif name == 'MmFreeContiguousMemorySpecifyCache':
            check((a, b, c) == (BUFFER, BUFFER_BYTES, 2) and self.owned, 'freeing')
            self.owned = False
        elif name == 'IoAllocateErrorLogEntry':
            check(self.irql <= 2 and a == test_driver.PORT_OBJECT + 0x80 and 0x30 <= b <= 0x98, 'log entry')    # the limits of 15035
            self.entry_bytes = b
            uc.reg_write(R0, ENTRY if self.log_entries else 0)
        elif name == 'IoWriteErrorLogEntry':
            check(self.irql <= 2 and a == ENTRY, 'log entry')
            size = self.get(a + 2, 2)
            check(40 + size <= self.entry_bytes, 'length of the log entry')
            self.told.append((self.get(a + 12), bytes(uc.mem_read(a + 40, size))))
        else:
            super().external(uc, address, size, _)
        if self.sim:
            self.sim.preempt()

    # registers
    def present_state(self):
        flow, busy = self.flow, self.card is not None and self.card.present and self.card.state == 'prg'
        return (0x1e80000 | (self.shows_dat0 and not busy) << 20 | (0x70000 if self.card is None or self.card.present else 0) | self.command_busy | (self.data_busy or busy and self.shows_busy) << 1 |
                (0x800 if flow and flow.get('words') and flow['reading'] else 0) | (0x400 if flow and flow.get('room') else 0))

    def raise_(self, bits):
        """Normal bits and error bits; only what is enabled shows."""
        self.reg(0x30, 4, self.reg(0x30, 4) | bits & self.reg(0x34, 4) & ~0x8000)

    def status(self):
        value = self.reg(0x30, 4)
        return value | (0x8000 if value >> 16 else 0)

    def line(self):
        return bool(self.status() & self.reg(0x38, 4))

    def read(self, at, width):
        self.accesses += 1
        self.pass_time(2)
        if self.card is None:
            return self.reg(at, width)
        if at == 0x20:
            flow = self.flow
            check(width == 4 and flow and flow['reading'] and flow.get('words'), 'nothing to read at the data port')
            word = flow['words'].popleft()
            self.words += 1
            if not flow['words']:
                self.block_taken()
            return word
        if at in (0x24, 0x30):
            return (self.present_state() if at == 0x24 else self.status()) & ((1 << 8 * width) - 1)
        return self.reg(at, width)

    def write(self, at, width, value):
        self.accesses += 1
        self.pass_time(2)
        if self.card is None or at not in (0x0c, 0x20, 0x2c, 0x2f, 0x30, 0x34):
            if at == 0x2c and value & 1 and self.clock_stable:
                value |= 2
            if at == 0x2f and self.self_clear_reset:
                value = 0
            self.reg(at, width, self.reg(at, width) & ~value if at == 0x30 else value)
        elif at == 0x0c:
            check(width == 4, 'mode and command must be written at once')
            self.reg(at, width, value)
            self.send(value >> 24, value >> 16 & 0xff, value & 0xffff, self.reg(8, 4))
        elif at == 0x20:
            flow = self.flow
            check(width == 4 and flow and not flow['reading'] and flow.get('room'), 'no room at the data port')
            flow['words'].append(value)
            self.words += 1
            flow['room'] -= 1
            if not flow['room']:
                self.block_given()
        elif at == 0x2c:
            check(not self.command_busy and not self.data_busy, 'the clock is changed while the lines are busy')
            stable = value & 1 and self.clock_stable
            self.reg(at, width, value | (2 if stable else 0))
            divisor = (value >> 8 | (value & 0xc0) << 2) * 2 or 1
            self.khz = self.aml['MCKH'] // 1000 // divisor if stable and value & 4 else 0
            if self.khz:
                self.clock_log.append(self.khz)
        elif at == 0x2f:
            self.reset(value)
        elif at == 0x30:
            check(width == 4, 'width of the status register')
            self.reg(at, width, self.reg(at, width) & ~value)
        else:
            self.reg(at, width, value)
            self.reg(0x30, 4, self.reg(0x30, 4) & value)        # what is not enabled does not show

    def reset(self, which):
        if which & 3:
            self.command_busy, self.epoch[0] = False, self.epoch[0] + 1
            self.reg(0x30, 4, self.reg(0x30, 4) & ~CMD_DONE)
        if which & 5:
            self.put(FIFO, 0), self.put(FIFO + 8, 0)
            self.data_busy, self.flow, self.epoch[1] = False, None, self.epoch[1] + 1
            self.reg(0x30, 4, self.reg(0x30, 4) & ~(DATA_DONE | WRITE_READY | READ_READY | 0xc))
        if which & 1:
            kept = {at: self.reg(at, 4) for at in (0x40, 0x44, 0xfc)}
            self.mmio[:] = bytes(len(self.mmio))
            for at, value in kept.items():
                self.reg(at, 4, value)
            self.khz = 0
        self.reg(0x2f, 1, 0 if self.self_clear_reset else which)

    # commands
    def send(self, index, flags, mode, argument):
        check(self.khz and self.reg(0x29, 1) == 0x0f, f'CMD{index} without clock or power')
        check(not self.command_busy and (not self.data_busy or index == 12 or flags & 0x23 not in (0x03, 0x23, 0x22)), f'CMD{index} while the lines are busy')
        data, busy = bool(flags & 0x20), flags & 3 == 3
        check(not data or not self.data_busy, 'a second transfer')
        blocks, block = self.reg(6, 2), self.reg(4, 2)
        dma = bool(data and mode & 1)
        fault = self.trouble(index=index, khz=self.khz, dma=dma, blocks=blocks if data else 0, reading=bool(mode & 0x10), argument=argument) or {}
        self.commands.append(dict(index=index, argument=argument, blocks=blocks if data else 0, khz=self.khz, dma=dma, place=self.reg(0, 4) - BUFFER_PHYSICAL if dma else None))
        self.command_busy = True
        bit = 10_000 / self.khz                                 # one clock, in units of time
        if fault.get('kind') == 'silent':                       # the controller itself says nothing at all
            return
        answer, content = (None, None) if fault.get('kind') == 'no answer' else self.card.command(index, argument, self.khz)
        if not flags & 3:
            check(not data and not busy, 'data without an answer')
            self.later(60 * bit, lambda: self.answered(b''), 0)
            return
        if answer is None:
            self.later(120 * bit, lambda: self.raise_(NO_ANSWER), 0)
            return
        check((flags & 3 == 1) == isinstance(answer, bytes), f'CMD{index}: length of the answer')
        if fault.get('kind') == 'refused':                      # the card says no; after CMD18 or CMD25 it still waits for a CMD12
            answer |= fault['bits']
            if index in (17, 24):
                self.card.state = 'tran'
        self.later((250 if isinstance(answer, bytes) else 120) * bit, lambda: self.answered(answer), 0)
        if busy:
            self.data_busy = True
            self.later(200 * bit + fault.get('busy', 0), self.end_of_data, 1)
        if data:
            check(content is not None, f'CMD{index} has no data')
            self.begin(index, content, blocks, block, mode, fault, bit)

    def answered(self, answer):
        if isinstance(answer, bytes):
            answer = int.from_bytes(answer, 'big') if answer else 0
            self.mmio[0x10:0x20] = answer.to_bytes(16, 'little')
        else:
            self.reg(0x10, 4, answer)
        self.command_busy = False
        self.raise_(CMD_DONE)

    def end_of_data(self):
        self.put(FIFO, 0), self.put(FIFO + 8, 0)
        self.data_busy, self.flow = False, None
        self.raise_(DATA_DONE)

    # data
    def begin(self, index, content, blocks, block, mode, fault, bit):
        width, several = block & 0xfff, bool(mode & 0x20)
        check(blocks and (several or blocks == 1) and bool(mode & 2) == several, 'block count')
        check(bool(mode & 4) == (index in (18, 25)), 'the command that ends a multiple transfer')
        reading = bool(mode & 0x10)
        check(bool(self.reg(0x28, 1) & 2) == self.card.wide, 'width of the bus')
        clocks = width * 8 / (4 if self.card.wide else 1) + 20
        self.data_busy = True
        self.flow = flow = dict(short=0, reading=reading, blocks=blocks, width=width, several=several, fault=fault, done=0, time=clocks * bit, words=deque(), room=0)
        if isinstance(content, bytes):
            check(reading and blocks == 1 and width == len(content), 'length of the data')
            flow['content'], flow['at'] = content, None
        else:
            first, card_reads = content
            check(card_reads == reading and width == SECTOR and (first + blocks) * SECTOR <= len(self.card.data), 'direction or range')
            flow['at'] = first * SECTOR
            flow['content'] = bytes(self.card.data[flow['at']:flow['at'] + blocks * SECTOR]) if reading else None
        if mode & 1:
            place, bytes_ = self.reg(0, 4) - BUFFER_PHYSICAL, blocks * width
            line = 0x1000 << (block >> 12 & 7)
            check(self.owned and 0 <= place and place + bytes_ <= BUFFER_BYTES and not place & 3, 'DMA outside of the buffer')
            check(place // line == (place + bytes_) // line, 'DMA reaches a line where the controller stops')
            check(not self.reg(0x28, 1) & 0x18, 'another kind of DMA')
            flow['place'] = BUFFER + place
            many = fault.get('after', blocks) if fault.get('kind') in ('crc', 'end', 'hang', 'timeout') else blocks
            busy = 0 if reading else 3000
            self.later(3000 + many * flow['time'] + busy + fault.get('late', 0), self.dma_done, 1)
        else:
            self.later(3000 if reading else 150 * bit, self.next_block, 1)

    def lose_card(self):
        """The card has gone. What is under way ends as the controller would notice it: no answer, or no data in time."""
        self.card.present = False
        if self.command_busy:
            self.epoch[0] += 1
            self.later(120 * 10_000 / self.khz, lambda: self.raise_(NO_ANSWER), 0)
        if self.data_busy:
            self.epoch[1] += 1
            self.later(700 * MS, lambda: self.raise_(DATA_TIMEOUT), 1)

    def failed(self, flow):
        """The transfer ends here with an error, or not at all."""
        kind = flow['fault'].get('kind')
        if not flow['several'] and kind != 'hang':
            self.card.state = 'tran'                            # a single block is over for the card in any case
        if kind != 'hang':
            self.raise_({'crc': DATA_CRC, 'end': DATA_END, 'timeout': DATA_TIMEOUT}[kind])

    def fails_now(self, flow):
        return flow['fault'].get('kind') in ('crc', 'end', 'hang', 'timeout') and flow['done'] >= flow['fault'].get('after', 0)

    def finish(self, flow):
        if flow['several']:
            self.reg(0x1c, 4, 0xd1b1d1b1)                       # the answer to the controller's own CMD12
        self.card.state, after = 'tran', flow['fault'].get('busy_after')
        if after and not flow['reading']:                       # the card goes on writing, and the controller has not waited for that
            self.card.state, card = 'prg', self.card
            self.later(after, lambda: setattr(card, 'state', 'tran' if card.state == 'prg' else card.state))
        self.end_of_data()

    def dma_done(self):
        flow, fault = self.flow, self.flow['fault']
        kind, blocks, width = fault.get('kind'), flow['blocks'], flow['width']
        many = min(blocks, fault.get('after', 0)) if kind in ('crc', 'end', 'hang', 'timeout', 'lost') else blocks
        if flow['reading']:
            data = bytearray(flow['content'][:many * width])
            if kind == 'flip':
                data[fault['at'] % len(data)] ^= fault.get('bit', 1)
            if kind == 'elsewhere':
                data = b''
            self.uc.mem_write(flow['place'], bytes(data))
        else:
            data = bytearray(self.uc.mem_read(flow['place'], many * width)) if many else bytearray()
            if kind == 'flip':
                data[fault['at'] % len(data)] ^= fault.get('bit', 1)
            self.card.data[flow['at']:flow['at'] + len(data)] = data
        flow['done'] = many
        if kind in ('crc', 'end', 'hang', 'timeout'):
            self.failed(flow)
        else:
            self.finish(flow)

    def next_block(self):
        flow = self.flow
        if self.fails_now(flow):
            self.failed(flow)
        elif flow['reading']:
            at = flow['done'] * flow['width']
            block = flow['content'][at:at + flow['width']]
            if flow['fault'].get('kind') == 'flip' and flow['done'] == 0:
                block = bytes([block[0] ^ 1]) + block[1:]
            flow['words'] = deque(struct.unpack(f'<{len(block) // 4}I', block))
            if self.burst:
                self.shorten(flow, 0, len(block) // 4 - 1)
                self.uc.mem_write(FIFO + 0x100, block)
                flow['words'] = deque([flow['words'][-1]])
            self.raise_(READ_READY)
        else:
            flow['words'], flow['room'] = [], flow['width'] // 4
            if self.burst:
                self.shorten(flow, 8, flow['room'] - 1)
                flow['room'] = 1
            self.raise_(WRITE_READY)

    def shorten(self, flow, at, words):
        flow['short'] = words
        self.put(FIFO + at, words)
        self.put(FIFO + at + 4, FIFO + 0x100)

    def block_taken(self):
        flow = self.flow
        flow['done'] += 1
        if flow['done'] == flow['blocks']:
            self.later(60, lambda: self.finish(flow), 1)
        else:
            self.later(flow['time'], self.next_block, 1)

    def block_given(self):
        flow = self.flow
        at = flow['at'] + flow['done'] * SECTOR
        self.card.data[at:at + SECTOR] = struct.pack('<128I', *flow['words'])
        flow['done'] += 1
        if flow['done'] == flow['blocks']:
            self.later(flow['time'] + 3000, lambda: self.finish(flow), 1)
        else:
            self.later(flow['time'], self.next_block, 1)


class Storage(pio.Storage):
    """SDSTOR's own code makes the packet; the caller's buffer may be large."""

    def __init__(self, blocks=True):
        super().__init__()
        self.unit = 1 if blocks else SECTOR
        self.m.write(pio.CARD + 0x144, 0x80 if blocks else 0)

    def submit(self, h, reading, lba, length, buffer_address):
        read = self.m.read
        if self.unit != 1:                                      # pio.Storage.submit expects a sector number in the packet
            self.m.read = lambda at, *n: read(at, *n) // (self.unit if at == pio.PACKET + 0x3c else 1)
        try:
            return super().submit(h, reading, lba, length, buffer_address)
        finally:
            self.m.read = read


class Machine(pio.Port):
    """The port with its driver and all of the above."""

    depth, back, waiting, due, quiet = 0, None, None, False, True

    def __init__(self, image, inf, inf_sha, speed=None, memory=True, card=None, log_entries=True):
        self.set, self.work, self.timer, self.returns = {PORT_SLOT + 0xb48}, deque(), None, []
        self.irps, self.timers = 0, 0
        Host.speed, Host.memory, Host.log_entries = speed, memory, log_entries
        pio.RamCard = lambda h: None
        super().__init__(image, inf, inf_sha)
        h, imports = self.h, {i.name.decode(): i.address for d in image.DIRECTORY_ENTRY_IMPORT for i in d.imports if i.name}
        for i, name in enumerate(('IoTryQueueWorkItem', 'IoQueueWorkItemEx', 'IoGetDriverObjectExtension', 'KeWaitForSingleObject', 'KeGetCurrentIrql',
                                  'KeStallExecutionProcessor', 'RtlCompareMemory', 'IoInvalidateDeviceRelations', 'ExAcquireFastMutex', 'ExReleaseFastMutex',
                                  'IoFreeWorkItem'), 32):
            h.put(imports[name], KERNEL + 4 * i | 1)
            h.uc.mem_write(KERNEL + 4 * i, bytes.fromhex('7047'))
            h.uc.hook_add(UC_HOOK_CODE, self.kernel, user_data=name, begin=KERNEL + 4 * i, end=KERNEL + 4 * i)
        self.synchronized = KERNEL + 0x100
        h.uc.mem_write(self.synchronized, bytes.fromhex('7047'))
        h.uc.hook_add(UC_HOOK_CODE, self.leave_synchronized, begin=self.synchronized, end=self.synchronized)
        inner, mdl = ARENA + 0x3800, ARENA + 0x3a00             # for the port's own data commands
        for at, value in ((FDO + 8, ARENA + 0x3f80), (REQUEST + 0xfc, ARENA + 0x3f00), (CONTROLLER + 0x78, ARENA + 0x3f40), (mdl + 4, 5 << 16), (mdl + 12, inner),
                          (mdl + 16, inner & ~0xfff), (mdl + 20, 64), (mdl + 24, inner & 0xfff), (PORT_SLOT + 0xaa0, mdl), (PORT_SLOT + 0xaa4, inner),
                          (PORT_SLOT + 0xc, PDO), (CHILD + 0x90, 0), (PORT_SLOT + 0x1c, 0), (CONTROLLER + 0x130, 0)):
            h.put(at, value)
        h.put(PORT_SLOT + 0xae2, 1, 1)                          # a card is there
        h.card = card or Card()
        h.sim = self
        self.storage = Storage(h.card.counts_blocks)
        self.issues, self.hardware_dpcs, self.phases = [], [], []

    @property
    def card(self):
        return self.h.card

    @card.setter
    def card(self, value):
        pass                                                    # pio.Port sets its own

    # the kernel for the port
    def callback(self, uc, address, size, name):
        check(uc.reg_read(R0) == SLOT, 'another slot')

    def kernel(self, uc, address, size, name):
        h = self.h
        a, b, c, d, stack = h.registers.read()
        result = 0
        if name in ('IoTryQueueWorkItem', 'IoQueueWorkItemEx'):
            self.work.append((b - self.base - 1, d, a))
            result = 1
        elif name == 'IoGetDriverObjectExtension':
            result = ARENA + 0x3fc0
        elif name == 'KeSynchronizeExecution' and b != self.base + 0x4255:
            check(b in (self.base + 0x4811, self.base + 0x4849) and h.irql < 2 and self.back is None, 'the port switches events')
            self.back, h.irql = (uc.reg_read(LR), h.irql), 3
            uc.reg_write(R0, c), uc.reg_write(LR, self.synchronized | 1), uc.reg_write(PC, b)
            return
        elif name == 'KeSynchronizeExecution':
            return super().kernel(uc, address, size, name)
        elif name == 'IofCompleteRequest':
            check(a == IRP, 'another IRP')
            self.irps += 1
            check(self.irps == 1, 'the same IRP was finished twice')
            self.finished.append((h.get(a + 0x18), h.get(a + 0x1c)))
        elif name == 'KeInsertQueueDpc':
            check(a in (IRQ_DPC, COMPLETE_DPC), 'another DPC')
            check(a != COMPLETE_DPC or a not in self.queue, 'a request was completed twice')
            if a not in self.queue:
                self.queue.append(a)
            result = 1
        elif name == 'KeSetTimer':
            check(a == REQUEST + 0xa8 and h.get(stack) == REQUEST + 0xd8, 'the request\'s timer')
            due = -((d << 32 | c) - (1 << 64))
            self.timers += 1
            self.timer = ident = self.timers
            h.later(due, lambda: self.expire(ident))
        elif name == 'KeCancelTimer':
            check(a == REQUEST + 0xa8, 'the request\'s timer')
            result, self.timer = int(self.timer is not None), None
        elif name in ('KeSetEvent', 'KeClearEvent'):
            check(a in (REQUEST + 0x98, PORT_SLOT + 0xb48), 'another event')
            (self.set.add if name == 'KeSetEvent' else self.set.discard)(a)
        elif name == 'KeWaitForSingleObject':
            timeout = h.get(stack)
            check(h.irql < 2, 'a thread waits at an elevated level')
            if a == self.base + 0xd230:                         # an event that nobody sets: a pause
                h.pass_time((1 << 64) - h.get(timeout, 8))
                result = 0x102
            else:
                check(a in (REQUEST + 0x98, PORT_SLOT + 0xb48) and not timeout, 'another event')
                if a not in self.set:
                    self.waiting = a
                    uc.emu_stop()
        elif name == 'KeGetCurrentIrql':
            result = h.irql
        elif name == 'KeStallExecutionProcessor':
            h.pass_time(a * 10)
        elif name == 'RtlCompareMemory':
            one, two = (bytes(uc.mem_read(x, c)) for x in (a, b))
            result = next((i for i in range(c) if one[i] != two[i]), c)
        elif name in ('ExAcquireFastMutex', 'ExReleaseFastMutex'):
            check(a == PORT_SLOT + 0x20 and h.irql == (0 if name[2] == 'A' else 1), 'the slot\'s mutex')
            h.irql = 1 if name[2] == 'A' else 0
        elif name in ('IoInvalidateDeviceRelations', 'IoFreeWorkItem'):
            pass
        elif name in ('KeQueryInterruptTimePrecise', 'KeQueryPerformanceCounter'):
            if a:
                h.put(a, SECOND if name == 'KeQueryPerformanceCounter' else h.now, 8)
            uc.reg_write(R1, h.now >> 32)
            result = h.now & 0xffffffff
        else:
            super().kernel(uc, address, size, name)
            result = uc.reg_read(R0)
        h.registers.answer(result)
        self.preempt()

    def leave_synchronized(self, uc, address, size, _):
        address, self.h.irql = self.back
        uc.reg_write(LR, address)
        self.back = None

    def after_sync(self, uc, address, size, _):
        super().after_sync(uc, address, size, _)

    # one processor
    def preempt(self):
        """Something is waiting that may interrupt what is running."""
        h = self.h
        if self.quiet or self.back:
            return
        if (h.irql < 3 and h.line()) or (h.irql < 2 and self.queue):
            self.due = True
            h.uc.emu_stop()

    def call(self, rva, *args, irql=0):
        h, uc = self.h, self.h.uc
        level, h.irql = h.irql, irql
        locks, self.locks = self.locks, {}
        lock, h.lock = h.lock, None
        self.depth += 1
        check(self.depth < 15, 'too deep')
        for reg, value in ((SP, STACKS + 0x3ff00 - 0x4000 * self.depth), (LR, STOP | 1), *zip(ARG_REGS, args)):
            uc.reg_write(reg, value)
        at = self.base + rva | 1
        while True:
            uc.emu_start(at, STOP, count=60_000_000)
            if not (self.due or self.waiting):
                break
            saved, at = uc.context_save(), uc.reg_read(LR) | 1
            waiting, self.due, self.waiting = self.waiting, False, None
            if waiting:
                while waiting not in self.set:
                    self.step()
            else:
                self.deliver()
            uc.context_restore(saved)
        check(uc.reg_read(PC) == STOP and h.irql == irql and not self.locks and h.lock is None, f'{rva:x} did not return in good order')
        result = uc.reg_read(R0)
        h.irql, self.locks, h.lock = level, locks, lock
        self.depth -= 1
        return result

    def deliver(self):
        """Interrupts and DPCs, as far as the present level allows them."""
        h, some = self.h, False
        while True:
            if h.irql < 3 and h.line():
                h.interrupts += 1
                check(self.call(0x4060, INTERRUPT, CONTROLLER, irql=3) == 1, 'nobody wanted the interrupt')
            elif h.irql < 2 and self.queue:
                dpc = self.queue.popleft()
                if dpc == IRQ_DPC:
                    self.call(0x42a4, dpc, FDO, 0, 0, irql=2)
                else:
                    self.phases.append(h.get(REQUEST + 0x54))
                    self.call(0x2a78, dpc, PORT_SLOT, REQUEST, 0, irql=2)
            else:
                return some
            some = True

    def expire(self, ident):
        if self.timer == ident:
            self.timer = None
            self.expired = True

    expired = False

    def step(self):
        """Nothing runs. What comes next?"""
        h = self.h
        if self.deliver():
            return
        if self.expired:
            self.expired = False
            self.call(0x3134, REQUEST + 0xd8, REQUEST, 0, 0, irql=2)
        elif self.work:
            rva, context, item = self.work.popleft()
            check(rva in (0x9e10, 0x4550, 0x768c), f'work item {rva:x}')
            level, h.irql = h.irql, 0
            self.call(rva, FDO, context, item)
            h.irql = level
        elif h.events:
            h.pass_time(h.events[0][0] - h.now)
        else:
            raise Stuck

    # what the tests do
    def pull(self):
        self.h.lose_card()
        self.h.aml['MCDS'] = 0
        self.h.raise_(REMOVED)

    def insert(self, card=None):
        """Put a card in. The port looks at it by itself; then Windows makes a new device for it and starts that."""
        self.h.card = card or self.h.card
        self.h.card.present = True
        self.h.card.start_again()
        self.storage = Storage(self.h.card.counts_blocks)
        self.h.aml['MCDS'] = 1
        self.h.raise_(INSERTED)
        self.settle()
        self.h.put(CHILD + 4, self.h.get(CHILD + 4) & ~1)

    def settle(self):
        while self.queue or self.work or self.h.line():
            self.step()

    def look(self):
        """The port looks at a card that has just come, or whether it is still the same one: 0x7708."""
        self.quiet = False
        status = self.call(0x7708, PORT_SLOT, irql=1)
        self.gone = self.h.get(CHILD + 4) & 1                   # not the same card: Windows makes a new device
        self.h.put(CHILD + 4, self.h.get(CHILD + 4) & ~1)
        return status

    def sleep(self):
        """The card's device goes to D3: 0x6f00."""
        self.h.put(CHILD + 0x74, 1)
        return self.call(0x6f00, CHILD, irql=1)

    def begin(self):
        """The card's device starts: 0x6e30."""
        return self.call(0x6e30, CHILD, irql=1)

    def submit(self, reading, lba, blocks, data=None):
        h, at = self.h, CALLER + 0x1001
        self.where, self.length, self.reading = at, blocks * SECTOR, reading
        self.sent = b'\xdb' * self.length if reading else data
        h.uc.mem_write(at - 1, b'\xa5' + self.sent + b'\x5a')
        self.irps, self.expired = 0, False
        self.finished.clear()
        self.storage.submit(h, reading, lba, self.length, at)
        check(self.call(0x1a10, PDO, IRP) == PENDING, 'submission')

    def wait(self):
        """Until the request is finished and nothing is left to do for the port."""
        while not self.irps or self.queue or self.work or self.h.line():
            self.step()
        check(self.irps == 1 and self.timer is None, 'finished more than once, or the timer still runs')
        head, entry, get = PORT_SLOT + 0xb58, REQUEST + 0x58, self.h.get
        check([get(head), get(head + 4), get(entry), get(entry + 4)] == [entry, entry, head, head] and get(PORT_SLOT + 0xb60) == PORT_SLOT + 0xb60, 'the request is not back on the list')
        check(self.h.uc.mem_read(self.where - 1, 1) == b'\xa5' and self.h.uc.mem_read(self.where + self.length, 1) == b'\x5a', 'bytes next to the caller\'s buffer')
        status, count = self.finished[0]
        return status, count, bytes(self.h.uc.mem_read(self.where, self.length))

    def disk(self, reading, lba, blocks, data=None, tries=5):
        """One request of the disk's class driver, which repeats it after an error. The number of tries and the data."""
        for i in range(1, tries + 1):
            self.submit(reading, lba, blocks, data)
            status, count, content = self.wait()
            if status == 0:
                check(count == blocks * SECTOR, 'length of the finished transfer')
                region = slice(lba * SECTOR, (lba + blocks) * SECTOR)
                check(content == self.card.data[region], ('read' if reading else 'written') + ' data differ')
                return i
            self.returns.append(hex(status))
        return None
