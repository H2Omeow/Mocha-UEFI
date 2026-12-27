#!/usr/bin/python3 -B
"""Structural check for the 4-CPU MADT firmware candidate.

The firmware allocates the MADT at runtime, so this verifies the linked
4-CPU AML and publisher symbols; source pins establish the four-GICC
construction logic. It does not parse a runtime table or exercise APs.
"""
import argparse
import hashlib
import json
import re
import struct
import subprocess
import sys
import shutil
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
R7   = ROOT / 'build/windows-triad-r7'
CAND = R7 / 'ram-passive-cpu-madt-candidate-4'
VERIF = CAND / 'verification.json'
NM    = CAND / 'firmware.nm'
IMAGE = CAND / 'mocha-triad-passive-cpu-madt-candidate-4.img'
RESULT = HERE / 'candidate-check.json'
DTB = R7 / 'passive-board' / 'board-touch.dtb'

PAGE = 2048
CPU4_SYMBOLS = ('winprobe_install_acpi', 'winprobe_remove_acpi',
                'winprobe_timer_before_ebs', 'cpu_aml', 'cpu_extra_aml',
                'cpu_secondary_init_r', 'board_init_r')


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def check_secondary_call(prefix, start, board, secondary):
    address = board + 0x1f4  # Reviewed A32 call site in candidate 4.
    offset = sym_offset(address, start, PAGE)
    need(address % 4 == 0 and PAGE <= offset <= len(prefix) - 4,
         'secondary call site outside aligned firmware code')
    word = struct.unpack_from('<I', prefix, offset)[0]
    need(word >> 24 == 0xeb, 'expected unconditional A32 BL at secondary call site')
    displacement = int.from_bytes(prefix[offset:offset + 3], 'little', signed=True) * 4
    target = (address + 8 + displacement) & 0xffffffff
    need(target == secondary, 'secondary call target differs from reviewed hook')
    return dict(caller='board_init_r', address=hex(address), instruction=hex(word),
                target=hex(target))


def parse_nm(nm_path):
    syms = {}
    for line in nm_path.read_text().splitlines():
        parts = line.split()
        if len(parts) == 3:
            addr, _kind, name = parts
            syms[name] = int(addr, 16)
    return syms


def read_prefix(image_path, verif):
    """Return the firmware prefix bytes from the candidate image."""
    prefix_bytes = verif['prefix_bytes']
    need(image_path.stat().st_size == verif['bytes'], 'image size mismatch')
    with image_path.open('rb') as f:
        prefix = f.read(prefix_bytes)
    need(hashlib.sha256(prefix).hexdigest() == verif['prefix_sha256'],
         'prefix digest mismatch')
    return prefix


def sym_offset(sym_addr, start_addr, page_offset):
    """Convert a linked symbol address to a byte offset within the prefix."""
    return page_offset + sym_addr - start_addr


def c_array(source, name):
    match = re.search(r'static const u8\s+' + re.escape(name) + r'\[\]\s*=\s*\{(.*?)\};',
                      source, re.S)
    need(match is not None, f'missing source array: {name}')
    body = re.sub(r'/\*.*?\*/|//[^\n]*', '', match.group(1), flags=re.S)
    values = re.findall(r'0[xX][0-9a-fA-F]+|\b\d+\b', body)
    return bytes(int(value, 0) for value in values)


def read_board_cpu_topology(dtb, verif):
    """Check the exact pinned board DTB CPU nodes consumed by the publisher."""
    dtb_sha = sha256(dtb)
    need(dtb_sha == verif['dtb_sha256'], 'board DTB digest differs from build receipt')
    need(dtb_sha == '319a56983e1e3a3f7d1847f199becb19c38a8e78bbfda9d8d620032c69949063',
         'board DTB is not the reviewed Mocha CPU topology')
    fdtget = shutil.which('fdtget')
    need(fdtget is not None, 'fdtget is unavailable')

    def query(node, prop, kind='s'):
        proc = subprocess.run([fdtget, '-t', kind, str(dtb), node, prop],
                              capture_output=True, text=True)
        if proc.returncode:
            return None
        return proc.stdout.strip().split()

    listing = subprocess.run([fdtget, '-l', str(dtb), '/cpus'],
                             capture_output=True, text=True)
    need(listing.returncode == 0, 'cannot list board /cpus nodes')
    nodes = []
    for name in listing.stdout.split():
        path = '/cpus/' + name
        status_words = query(path, 'status')
        status = status_words[0] if status_words else None
        if status not in (None, 'okay', 'ok'):
            continue
        device_type = query(path, 'device_type')
        compatible = query(path, 'compatible')
        reg_words = query(path, 'reg', 'x')
        need(device_type == ['cpu'], f'enabled /cpus/{name} lacks device_type=cpu')
        need(compatible is not None and 'arm,cortex-a15' in compatible,
             f'enabled /cpus/{name} lacks arm,cortex-a15 compatible')
        need(reg_words is not None and len(reg_words) == 1,
             f'enabled /cpus/{name} does not have one MPIDR cell')
        mpidr = int(reg_words[0], 16)
        need(mpidr < 4, f'enabled /cpus/{name} MPIDR is outside 0-3')
        nodes.append(dict(name=name, mpidr=mpidr, status=status or 'enabled-by-default'))
    need(sorted(node['mpidr'] for node in nodes) == [0, 1, 2, 3],
         f'board enabled CPU MPIDRs: {nodes}')
    return dict(nodes=nodes, dtb_sha256=dtb_sha)


def disassemble_dsdt(body):
    """Disassemble the runtime CPU AML concatenation in a temporary DSDT."""
    length = 36 + len(body)
    header = bytearray(struct.pack('<4sIBB6s8sI4sI', b'DSDT', length, 2, 0,
                                   b'MOCHA ', b'CPU4TEST', 1, b'INTL', 0))
    header.extend(body)
    header[9] = (-sum(header)) & 0xff
    need(sum(header) & 0xff == 0, 'synthetic DSDT checksum')
    iasl = ROOT / '.deps/acpica/usr/bin/iasl'
    need(iasl.is_file(), 'pinned local iASL is unavailable')
    with tempfile.TemporaryDirectory(prefix='mocha-cpu4-aml-') as temp:
        aml = Path(temp) / 'combined.aml'
        aml.write_bytes(header)
        proc = subprocess.run([str(iasl), '-d', str(aml)], cwd=temp,
                              capture_output=True, text=True)
        need(proc.returncode == 0, 'iASL failed to disassemble combined CPU AML: ' + proc.stderr[-800:])
        dsl = aml.with_suffix('.dsl').read_text()
    names = re.findall(r'Device\s*\(CPU([0-3])\)', dsl)
    need(names == ['0', '1', '2', '3'], f'combined DSDT CPU devices: {names}')
    return dict(cpu_devices=['CPU' + x for x in names], dsdt_bytes=len(header),
                checksum=header[9], iasl='offline disassembly passed')


def measure():
    verif = json.loads(VERIF.read_bytes())
    need(sha256(IMAGE) == verif['sha256'], 'image digest mismatch')
    syms = parse_nm(NM)
    # Verify required 4-CPU symbols are present
    for sym in CPU4_SYMBOLS:
        need(sym in syms, f'missing symbol: {sym}')
    # Find _start to compute prefix offset for symbol addresses
    start_addr = syms['_start']
    prefix = read_prefix(IMAGE, verif)
    board_topology = read_board_cpu_topology(DTB, verif)
    # This legacy Android image appends the board tree to the kernel payload.
    need(prefix[:8] == b'ANDROID!', 'missing Android boot header')
    kernel_size = struct.unpack_from('<I', prefix, 8)[0]
    page_size = struct.unpack_from('<I', prefix, 36)[0]
    need(page_size == PAGE, 'unexpected boot header page size')
    dtb_bytes = DTB.read_bytes()
    offset = page_size + kernel_size - len(dtb_bytes)
    need(offset >= verif['prefix_bytes'] + verif['disk_bytes'] and
         page_size + kernel_size <= IMAGE.stat().st_size, 'DTB outside image suffix')
    with IMAGE.open('rb') as stream:
        stream.seek(offset)
        need(stream.read(len(dtb_bytes)) == dtb_bytes, 'embedded board DTB differs')
    board_topology.update(image_offset=offset, embedded_bytes=len(dtb_bytes))
    # The linked U-Boot default hook must not be mistaken for an AP starter.
    secondary_addr = syms['cpu_secondary_init_r']
    secondary_off = sym_offset(secondary_addr, start_addr, PAGE)
    secondary_code = prefix[secondary_off:secondary_off + 8]
    need(secondary_code == bytes.fromhex('0000a0e31eff2fe1'),
         'secondary CPU hook is not the reviewed no-op return')
    secondary_hook = dict(address=hex(secondary_addr), offset=hex(secondary_off),
                          bytes=secondary_code.hex(), behavior='mov r0,#0; bx lr')
    secondary_hook['call_site'] = check_secondary_call(
        prefix, start_addr, syms['board_init_r'], secondary_addr)
    page = PAGE
    # The MADT is allocated at runtime. Check the linked CPU AML and separately
    # pin the source construction in cpu-mp-madt/passive-acpi-4cpu.c.
    cpu_aml_addr = syms['cpu_aml']
    aml_off = sym_offset(cpu_aml_addr, start_addr, page)
    # Compare both embedded AML arrays byte-for-byte with the pinned publisher source.
    source_path = HERE.parent / 'cpu-mp-madt' / 'passive-acpi-4cpu.c'
    source_sha = sha256(source_path)
    need(source_sha == verif['cpu_publisher_sha256'], 'publisher source digest mismatch')
    need(source_sha == 'd63b28bd8deda95d9f2634a01084962ca4d4ba388a991d0a1ade24de8940429a',
         'publisher source is not the reviewed 4-CPU source')
    source_text = source_path.read_text()
    aml0 = c_array(source_text, 'cpu_aml')
    aml_extra = c_array(source_text, 'cpu_extra_aml')
    extra_addr = syms['cpu_extra_aml']
    extra_off = sym_offset(extra_addr, start_addr, page)
    need(prefix[aml_off:aml_off+len(aml0)] == aml0, 'cpu_aml bytes differ from pinned source')
    need(prefix[extra_off:extra_off+len(aml_extra)] == aml_extra,
         'cpu_extra_aml bytes differ from pinned source')
    need(aml0[:1] == b'\x10' and aml_extra[:1] == b'\x10',
         'CPU AML arrays do not start with Scope opcode')
    cpu_names = [b'CPU0', b'CPU1', b'CPU2', b'CPU3']
    need(all(name in aml0 + aml_extra for name in cpu_names), 'CPU AML missing processor name')
    aml_sha = hashlib.sha256(aml0 + aml_extra).hexdigest()
    aml_disassembly = disassemble_dsdt(aml0 + aml_extra)
    # Confirm winprobe_install_acpi and winprobe_remove_acpi are linked
    install_addr = syms['winprobe_install_acpi']
    remove_addr  = syms['winprobe_remove_acpi']
    timer_addr   = syms['winprobe_timer_before_ebs']
    need(install_addr != remove_addr and timer_addr != install_addr,
         'duplicate publisher entry addresses')
    # Verify image geometry
    need(verif['prefix_bytes'] + verif['disk_bytes'] + verif['suffix_bytes'] == verif['bytes'],
         'image geometry inconsistent')
    # Verify source GPT SHA matches cpu-mp-field reference
    CPU_MP_GPT = '921cb4285da38cf6bdad9a8b0ab318cfd95810f3a42862e7bbbfa1242352e06a'
    need(verif['source_gpt_sha256'] == CPU_MP_GPT, 'source GPT SHA mismatch vs cpu-mp-field')
    return dict(
        schema='mocha-cpu-madt-candidate-check/1',
        image_sha256=verif['sha256'],
        prefix_sha256=verif['prefix_sha256'],
        image_bytes=verif['bytes'],
        symbols=dict(
            winprobe_install_acpi=hex(install_addr),
            winprobe_remove_acpi=hex(remove_addr),
            winprobe_timer_before_ebs=hex(timer_addr),
            cpu_aml=hex(cpu_aml_addr),
            cpu_extra_aml=hex(extra_addr),
        ),
        cpu_aml_bytes={'cpu0':len(aml0),'cpu1_3':len(aml_extra),'combined_sha256':aml_sha},
        secondary_cpu_hook=secondary_hook,
        cpu_aml_scope_opcode=hex(aml0[0]),
        cpu_aml_disassembly=aml_disassembly,
        board_cpu_topology=board_topology,
        geometry=dict(
            prefix_bytes=verif['prefix_bytes'],
            disk_bytes=verif['disk_bytes'],
            suffix_bytes=verif['suffix_bytes'],
            total_bytes=verif['bytes'],
        ),
        source_gpt_sha256=verif['source_gpt_sha256'],
        cpu_publisher=verif['cpu_publisher'],
        cpu_publisher_sha256=verif['cpu_publisher_sha256'],
        note='Host-only image/source check. The MADT is assembled at runtime; this '
             'verifies linked CPU AML arrays against source, disassembles their runtime '
             'concatenation into CPU0-CPU3, checks publisher symbols and image geometry, '
             'and parses the pinned board DTB CPU topology. The source gates four enabled '
             'GICCs on four unique enabled FDT CPU nodes with device_type=cpu, '
             'compatible=arm,cortex-a15, and MPIDR 0-3. No runtime table, AP startup, '
             'or hardware was exercised. It also confirms board_init_r+0x1f4 calls the '
             'linked cpu_secondary_init_r weak no-op, so this image has no AP startup '
             'at that hook.'
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--candidate-dir', type=Path, help='candidate output directory')
    parser.add_argument('--image-name', default='mocha-triad-passive-cpu-madt-candidate-4.img')
    args = parser.parse_args()
    if args.candidate_dir is not None:
        global CAND, VERIF, NM, IMAGE
        CAND = args.candidate_dir if args.candidate_dir.is_absolute() else ROOT / args.candidate_dir
        VERIF = CAND / 'verification.json'
        NM = CAND / 'firmware.nm'
        IMAGE = CAND / args.image_name
    result = measure()
    if args.verify:
        stored = json.loads(RESULT.read_bytes())
        need(result == stored, 'candidate check differs from stored')
        print('OK:', result['image_sha256'])
    else:
        RESULT.write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
