"""Two ARMNT builds plus a Thumb-2 replay on only code and ordinary stack pages."""
from hashlib import sha256
import subprocess
import pefile
import unicorn as uc
from unicorn import arm_const as ar


def need(ok, why):
    if not ok:
        raise ValueError(why)


def run_arm(w, here, root, original):
    tools = root/'desktop/.build/tools/usr'
    cc, ld = tools/'bin/clang-18', tools/'lib/llvm-18/bin/lld-link'
    flags = ['--target=thumbv7-pc-windows-msvc','-mcpu=cortex-a15','-mfpu=none','-ffreestanding',
             '-mno-incremental-linker-compatible',
             '-isystem',root/'.deps/wdk-rs5/VC/14.15.26726/include',
             '-std=c11','-Wall','-Wextra','-Werror','-O2','-c']
    def run(args):
        subprocess.run(args, cwd=w, check=True, stdout=subprocess.DEVNULL)
    digests = []
    for i in range(2):
        obj = w/f'boot{i}.obj'; run([cc,*flags,here/'boot0.c','-o',obj])
        data = obj.read_bytes()
        need(int.from_bytes(data[:2],'little') == 0x1c4 and data[4:8] == bytes(4), 'ARMNT COFF timestamp')
        digests.append(sha256(data).hexdigest())
    need(digests[0] == digests[1], 'ARMNT objects differ')
    run([cc,*flags,'-DMOCHA_ARM_REPLAY',here/'oracle_fixture.c','-o','wrap.obj'])
    run([ld,'/dll','/noentry','/nodefaultlib','/machine:arm','/subsystem:native','/timestamp:0',
         '/export:decoded','/out:replay.dll','boot0.obj','wrap.obj'])
    pe = pefile.PE(str(w/'replay.dll')); h = pe.OPTIONAL_HEADER
    need(pe.FILE_HEADER.Machine == 0x1c4 and h.Magic == 0x10b and h.AddressOfEntryPoint == 0
         and all(h.DATA_DIRECTORY[i].VirtualAddress == 0 for i in (1,9,13)), 'unexpected test PE')
    entry, = pe.DIRECTORY_ENTRY_EXPORT.symbols
    need(entry.name == b'decoded' and not entry.forwarder and entry.address & 1, 'wrong Thumb entry')
    s, = [s for s in pe.sections if s.Characteristics & 0x20000000]
    base, stack, stop = h.ImageBase+s.VirtualAddress, 0x2100000, 0x2200000
    u = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB | uc.UC_MODE_LITTLE_ENDIAN)
    need(s.SizeOfRawData <= 4096 and s.Misc_VirtualSize <= 4096, 'unexpected code size')
    u.mem_map(base,4096,uc.UC_PROT_READ|uc.UC_PROT_EXEC); u.mem_write(base,s.get_data())
    u.mem_map(stack,4096,uc.UC_PROT_READ|uc.UC_PROT_WRITE)
    u.mem_map(stop,4096,uc.UC_PROT_READ|uc.UC_PROT_EXEC); u.mem_write(stop,bytes((0x70,0x47)))
    cases = {k << 20 | ((37*k) & 255) | (0xe00fff00 if k & 1 else 0) for k in range(512)}
    cases.update((0xea << 20) | r | n for r in range(256) for n in (0,0xe00fff00))
    cases.update((0,0xffffffff,(0x1ea << 20) | 0xb3))
    saved = [getattr(ar,'UC_ARM_REG_R'+str(i)) for i in range(4,12)]
    for raw in sorted(cases):
        for i,reg in enumerate(saved): u.reg_write(reg,0xaabb0010+i)
        u.reg_write(ar.UC_ARM_REG_R0,raw); u.reg_write(ar.UC_ARM_REG_LR,stop|1)
        u.reg_write(ar.UC_ARM_REG_SP,stack+4080)
        u.emu_start(h.ImageBase+entry.address,stop,count=200)
        need(u.reg_read(ar.UC_ARM_REG_PC) == stop and u.reg_read(ar.UC_ARM_REG_SP) == stack+4080
             and all(u.reg_read(reg) == 0xaabb0010+i for i,reg in enumerate(saved))
             and u.reg_read(ar.UC_ARM_REG_R0) == original(raw), f'ARM mismatch for {raw:#x}')
    return {'words':len(cases),'object_sha256':digests[0],'object_bytes':(w/'boot0.obj').stat().st_size}
