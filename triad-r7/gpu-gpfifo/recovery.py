"""Offline comparison with bounded A32 blocks of the pinned Smoke recovery kernel.

No Linux boot, no model of a device, and no job, wait, fence or publication.
"""
import hashlib
from pathlib import Path
import struct
import sys

import unicorn as uc
from unicorn import arm_const as reg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'cpu-os-owner'))
from inputs import RAW_SHA, ZIP_SHA, components, need

KBASE, SYMBOL = 0xc0008000, 0xc04eb0cc
CODE_SHA = '576d4bd2eaa4d05d3b23039303b3d184ac9921dd76335b31c79bd4678f3bbea8'
CH, CMD, RING, SP = 0x10000, 0x11000, 0x12000, 0x14f00
GUARD = bytes((17 + i*23) & 255 for i in range(4096))
REG = [getattr(reg, 'UC_ARM_REG_R'+str(i)) for i in range(13)]

def word(value):
    return struct.pack('<I', value)

def kernel_symbol(raw):
    # Look up symbol 18304 and its successor from their actual names and
    # addresses. RAW_SHA fixes this compressed-name format and table locations.
    ix, names, markers, tokens, offsets = 18304, 0xd9e870, 0xe818a0, 0xe81d30, 0xe820c0
    u32 = lambda off: struct.unpack_from('<I', raw, off)[0]
    need(u32(0xd9e860) == 73983, 'unexpected recovery symbol table')
    where = names + u32(markers + 4*(ix//256))
    got = []
    for i in range(ix//256*256, ix+2):
        n = raw[where]; codes = raw[where+1:where+1+n]; where += 1+n
        if i < ix:
            continue
        chunks = []
        for code in codes:
            at = tokens + struct.unpack_from('<H', raw, offsets+2*code)[0]
            chunks.append(raw[at:raw.index(0,at,offsets)])
        got.append((b''.join(chunks), u32(0xd56460 + 4*i)))
    need(got == [(b'Tgk20a_submit_channel_gpfifo', SYMBOL),
                 (b'Tgk20a_init_channel_support', SYMBOL+0x11e4)], 'wrong recovery symbol extent')
    segment = raw[SYMBOL-KBASE:SYMBOL-KBASE+0x11e4]
    need(hashlib.sha256(segment).hexdigest() == CODE_SHA, 'wrong recovery submit body')

class Recovery:
    def __init__(self, path):
        raw, _, _ = components(path)
        kernel_symbol(raw)
        self.u = u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM | uc.UC_MODE_LITTLE_ENDIAN)
        # Only this submit function and the division helper with its callee
        # need executable pages. All test objects and the stack are ordinary RAM.
        for page in (0xc0366000,0xc0367000,0xc04eb000,0xc04ec000):
            u.mem_map(page,4096,uc.UC_PROT_READ | uc.UC_PROT_EXEC)
            u.mem_write(page,raw[page-KBASE:page-KBASE+4096])
        u.mem_map(CH,0x5000,uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        self.paths = {'total_capacity_rejected':0, 'insufficient_now':0, 'fits_now':0}
        self.private = {'pre':0, 'post':0}

    def block(self, a, b):
        self.u.emu_start(SYMBOL+a, SYMBOL+b, count=512)
        need(self.u.reg_read(reg.UC_ARM_REG_PC) == SYMBOL+b, 'recovery block did not reach '+hex(b))

    def fresh(self):
        self.u.reg_write(reg.UC_ARM_REG_CPSR, 0x13)
        self.u.reg_write(reg.UC_ARM_REG_SP, SP)

    def admission(self, slots, get, put, users, expected_free):
        # Only valid cursors and representable ordinary counts here. Do not
        # ascribe the candidate's stronger null/overflow rules to this kernel.
        u = self.u; self.fresh()
        u.mem_write(CH+0x80, struct.pack('<III',slots,get,put))
        u.reg_write(REG[0],CH); u.reg_write(REG[3],users)
        u.emu_start(SYMBOL+0x4c, SYMBOL+0x70, count=9)
        dest = u.reg_read(reg.UC_ARM_REG_PC)
        need(u.reg_read(REG[9]) == users+2, 'recovery did not reserve the two entries')
        if dest == SYMBOL+0xb04:
            need(users+2 > slots-1, 'unexpected capacity rejection')
            self.paths['total_capacity_rejected'] += 1
            return False
        need(dest == SYMBOL+0x70 and users+2 <= slots-1, 'recovery total capacity branch')
        # Run the real EABI quotient/remainder helper in the source image.
        self.block(0x158,0x174)
        need(u.reg_read(REG[1]) == expected_free and u.reg_read(reg.UC_ARM_REG_SP) == SP,
             'recovery division or stack mismatch')
        u.emu_start(SYMBOL+0x174, SYMBOL+0x17c, count=2)
        pc = u.reg_read(reg.UC_ARM_REG_PC)
        need(pc in (SYMBOL+0x704, SYMBOL+0x17c), 'unexpected recovery space branch')
        fits = pc == SYMBOL+0x704
        self.paths['fits_now' if fits else 'insufficient_now'] += 1
        return fits

    def private_entry(self, which, slots, put, lo, hi, words, expected):
        u=self.u; self.fresh()
        u.mem_write(RING,GUARD); u.mem_write(CH+0x68, word(RING))
        u.mem_write(CH+0x80,struct.pack('<III',slots,put,put))
        u.mem_write(CMD+8,struct.pack('<II',lo,hi)); u.mem_write(CMD+0x14,word(words))
        u.mem_write(CMD+0x1c,word(0xdfdfdfdf))
        u.reg_write(REG[4],CH)
        if which == 'pre':
            u.reg_write(REG[3],CMD); u.mem_write(SP+0x40,word(CMD))
            self.block(0x36c,0x3a4); self.block(0x3cc,0x3e8)
        else:
            u.reg_write(REG[1],CMD); u.reg_write(REG[3],put); u.mem_write(SP+0x44,word(CMD))
            self.block(0x490,0x4c4); self.block(0x4e8,0x504)
        want = bytearray(GUARD); want[put*8:put*8+8]=expected
        advance = word((put+1) % slots)
        need(u.mem_read(RING,4096) == want and u.mem_read(CH+0x88,4) == advance and
             u.mem_read(CMD+0x1c,4) == advance, 'recovery private entry/cursor mismatch')
        self.private[which] += 1

    def report(self):
        return dict(archive_sha256=ZIP_SHA, kernel_sha256=RAW_SHA, submit_symbol='gk20a_submit_channel_gpfifo',
                    function_sha256=CODE_SHA, private_entry_blocks=dict(self.private), admission_blocks=dict(self.paths),
                    scope='Smoke community recovery A32 arithmetic blocks only, not official MIUI, not Windows; no publication or waits')
