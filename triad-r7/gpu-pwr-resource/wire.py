#!/usr/bin/python3 -B
"""Verify an uninstalled, name-only private clock SSDT. No device or OS access."""

from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ASL = HERE / 'wire.asl'
IASL = ROOT / '.deps/acpica/usr/bin/iasl'
BOARD = ROOT / 'build/windows-triad-r7/passive-board'
PAIR = HERE.parent / 'audio-car-split/table-pair.json'
CLOCK = HERE.parent / 'gpu-pwr-clock/receipt.json'
AUDIO = ROOT / 'audio-speaker/AUD0.asl'
PINS = {
    IASL: '07f0c8166ff1a65f3d11484fc7597dd6f24a22befe77f1bde81d871367a08327',
    BOARD / 'dsdt-1cpu.aml': 'ed1aa7b1f329c4bd16636b6cd4df8bb22220eb79ea17274b38e4237945e11aa5',
    BOARD / 'gpu.aml': 'b1eb27d826af58bc55201a698061c3aab806900ac4be76798ea5cf82a9c084fc',
    PAIR: 'cf32d81da97602397b9d489e96f550da9ede4b5dc92510c99488a266152716b4',
    CLOCK: '22e2aa87e294aea94a94c3f62734a3216bf318a805410632aace07d53a006628',
    AUDIO: 'b57791b68e8f5148c2f7a108f17d15ecccfd275f9be4e17174a531974acd406b',
}
CAR, WORD = 0x60006000, 0x6000667c
READ_ONLY = ('ReadOnly', WORD, 4)
END = b'\x79\x00'
FIXED = struct.Struct('<BHBII')  # tag, payload size, write status, base, byte length
IRQ = struct.Struct('<BHBBI')    # extended interrupt, one GSI
MEM_ASL = re.compile(r'Memory32Fixed\((ReadOnly|ReadWrite),(0x[0-9A-F]+),(0x[0-9A-F]+),\)')
IRQ_ASL = re.compile(r'Interrupt\(ResourceConsumer,Level,ActiveHigh,Exclusive,,,\)\{(0x[0-9A-F]+),\}')


def need(condition, why):
    if not condition:
        raise ValueError(why)


def digest(data):
    return sha256(data).hexdigest()


def pinned(path):
    need(path.is_file() and not path.is_symlink(), f'Not a regular frozen input: {path}')
    data = path.read_bytes()
    need(digest(data) == PINS[path], f'Input SHA-256 mismatch: {path}')
    return data


def tool(folder, *args):
    p = subprocess.run([IASL, *args], cwd=folder, env={'LC_ALL': 'C', 'TZ': 'UTC'},
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    need(p.returncode == 0, f'iASL {args}: {p.stdout.decode(errors="replace")}')


def body(aml, signature):
    need(len(aml) >= 36 and aml[:4] == signature and int.from_bytes(aml[4:8], 'little') == len(aml)
         and sum(aml) % 256 == 0, 'Bad ACPI signature, table length or checksum')
    return aml[36:]


def compile_asl(folder, source):
    folder.mkdir()
    (folder / 'wire.asl').write_bytes(source)
    tool(folder, '-we', '-p', 'wire', 'wire.asl')
    return (folder / 'wire.aml').read_bytes()


def disassemble(folder, aml):
    folder.mkdir()
    (folder / 'wire.aml').write_bytes(aml)
    tool(folder, '-d', 'wire.aml')
    text = (folder / 'wire.dsl').read_text(encoding='ascii')
    # iASL's banner includes wall time; compare the terms, not the banner.
    return re.sub(r'\s+', '', re.sub(r'/\*.*?\*/|//[^\n]*', '', text, flags=re.S))


def whole_package(data, opcode):
    """Consume one AML package and no siblings. PkgLength includes its own encoding."""
    pos = len(opcode)
    need(data.startswith(opcode) and pos < len(data), 'Missing AML package opcode')
    lead = data[pos]
    extra = lead >> 6
    need(pos + extra < len(data) and (not extra or lead & 0x30 == 0), 'Invalid PkgLength')
    size = lead & (0x0f if extra else 0x3f)
    for i in range(extra):
        size |= data[pos + i + 1] << (4 + 8*i)
    need(pos + size == len(data), 'Incomplete AML package or extra terms')
    return data[pos + extra + 1:]


def buffer(data):
    buf = whole_package(data, b'\x11')
    need(len(buf) >= 2 and buf[0] == 0x0a and buf[1] == len(buf)-2, 'Buffer size/data mismatch')
    return buf[2:]


def wire_resources(template):
    items, pos = [], 0
    while template[pos:] != END:
        need(pos < len(template), 'Missing resource EndTag')
        if template[pos] == 0x86 and len(template)-pos >= FIXED.size:
            _, count, rw, base, size = FIXED.unpack_from(template, pos)
            need(count == 9 and rw in (0, 1) and 0 < size <= 2**32-base, 'Invalid fixed-memory descriptor')
            items.append((('ReadOnly', 'ReadWrite')[rw], base, size))
            pos += FIXED.size
        elif template[pos] == 0x89 and len(template)-pos >= IRQ.size:
            _, count, flags, n, gsi = IRQ.unpack_from(template, pos)
            need((count, flags, n) == (6, 1, 1), 'Unexpected interrupt attributes')
            items.append(('IRQ', gsi))
            pos += IRQ.size
        else:
            raise ValueError('Unknown descriptor, bad EndTag or trailing resource bytes')
    return items


def asl_resources(text):
    items, pos = [], 0
    while pos < len(text):
        if m := MEM_ASL.match(text, pos):
            items.append((m[1], int(m[2], 16), int(m[3], 16)))
        elif m := IRQ_ASL.match(text, pos):
            items.append(('IRQ', int(m[1], 16)))
        else:
            raise ValueError('Unaccounted disassembled resource: ' + text[pos:pos+48])
        pos = m.end()
    return items


def private_table(aml, dsl):
    raw = body(aml, b'SSDT')
    need((aml[8], aml[10:16], aml[16:24], struct.unpack_from('<I4sI', aml, 24)) ==
         (2, b'TEST\0\0', b'PWR5TEST', (1, b'INTL', 0x20230628)), 'Unexpected fixture table identity')
    scope = whole_package(raw, b'\x10')
    need(scope.startswith(b'\\_SB_'), 'Not the root system-bus scope')
    device = whole_package(scope[5:], b'\x5b\x82')
    # No AML evaluation: accept only this device, its string HID, and a static _CRS.
    names = b'PWR5\x08_HID\x0dMKPW0001\0\x08_CRS'
    need(device.startswith(names), 'Different private function or device terms')
    template = buffer(device[len(names):])
    resources = wire_resources(template)
    prefix = (r'DefinitionBlock("","SSDT",2,"TEST","PWR5TEST",0x00000001){Scope(\_SB){'
              'Device(PWR5){Name(_HID,"MKPW0001")Name(_CRS,ResourceTemplate(){')
    suffix = '})}}}'
    need(dsl.startswith(prefix) and dsl.endswith(suffix), 'Unexpected disassembled namespace')
    need(asl_resources(dsl[len(prefix):-len(suffix)]) == resources, 'Disassembly versus AML resources')
    return resources, template


class ContractMismatch(ValueError):
    """A well-formed compiled table does not meet the private resource contract."""


def require_private(items):
    if len(items) != 1:
        raise ContractMismatch('descriptor_count')
    access, base, size = items[0] if len(items[0]) == 3 else (None, None, None)
    for got, want, reason in zip((access, base, size), READ_ONLY, ('access', 'word', 'length')):
        if got != want:
            raise ContractMismatch(reason)


def replace_once(source, old, new):
    need(source.count(old) == 1, 'Missing or ambiguous ASL control operand: ' + repr(old))
    return source.replace(old, new)


def controls(work, source):
    line = b'Memory32Fixed (ReadOnly, 0x6000667C, 0x00000004)'
    cases = {
        'wrong_word': (b'0x6000667C', b'0x60006678', [('ReadOnly', WORD-4, 4)], 'word'),
        'wrong_length': (b'0x00000004', b'0x00000008', [('ReadOnly', WORD, 8)], 'length'),
        'wrong_access': (b'ReadOnly', b'ReadWrite', [('ReadWrite', WORD, 4)], 'access'),
        'extra': (line, line + b'\n                Memory32Fixed (ReadOnly, 0x60006680, 4)',
                  [READ_ONLY, ('ReadOnly', WORD+4, 4)], 'descriptor_count'),
    }
    result = {}
    for label, (before, after, expected, reason) in cases.items():
        aml = compile_asl(work / label, replace_once(source, before, after))
        items, raw = private_table(aml, disassemble(work / (label+'-dsl'), aml))
        need(items == expected, f'Compiled control did not change just {reason}')
        try:
            require_private(items)
        except ContractMismatch as err:
            need(str(err) == reason, f'{label} rejected for the wrong reason: {err}')
            result[label] = dict(rejected_for=str(err), resources=[list(i) for i in items],
                                 template_hex=raw.hex(), aml_bytes=len(aml), aml_sha256=digest(aml))
        else:
            raise ValueError(f'Accepted negative control: {label}')
    return result


def board_resource_list(dsl, device):
    # Frozen board devices of interest each end with Name(_CRS, ResourceTemplate()).
    # Split at the exact device header first: do not attribute a sibling's _CRS to it.
    tag = 'Device(' + device + '){'
    need(dsl.count(tag) == 1, 'Missing or duplicate board device: ' + device)
    tail = dsl.split(tag)[1]
    depth = 1
    for i, char in enumerate(tail):
        depth += (char == '{') - (char == '}')
        if not depth:
            break
    need(depth == 0, 'Unbalanced board device: ' + device)
    terms = tail[:i]
    crs = 'Name(_CRS,ResourceTemplate(){'
    need(terms.count(crs) == 1, 'Missing or duplicate static _CRS: ' + device)
    # SDC3 has methods/regions after its _CRS. IRQ braces end with '}', never '})'.
    text, delim, _ = terms.split(crs)[1].partition('})')
    need(delim, 'Unterminated board template: ' + device)
    return asl_resources(text)


def board_wire(aml):
    # In both pinned speaker SSDTs and the GPU SSDT _CRS is the last named object.
    data = body(aml, b'SSDT')
    name = b'\x08_CRS'
    need(data.count(name) == 1, 'Ambiguous frozen _CRS buffer')
    return buffer(data.split(name)[1])


def covered(items, word):
    return sum(any(i[0] != 'IRQ' and i[1] <= b < i[1]+i[2] for i in items) for b in range(word, word+4))


def frozen(work, inputs):
    pair, clock = (json.loads(inputs[path]) for path in (PAIR, CLOCK))
    tables, field = pair['tables'], clock['field']
    original, gpu, source = (inputs[p] for p in (BOARD/'dsdt-1cpu.aml', BOARD/'gpu.aml', AUDIO))
    old_body = body(original, b'DSDT')
    need(pair['input_sha256']['dsdt'] == digest(original) and pair['input_sha256']['asl'] == digest(source)
         and pair['distinct_gpu_table_sha256'] == pair['input_sha256']['gpu'] == digest(gpu)
         and pair['input_sha256']['iasl'] == PINS[IASL], 'Mixed frozen table/compiler evidence')
    gpu_dsl = disassemble(work/'gpu-dsl', gpu)
    gpu_items = board_resource_list(gpu_dsl, 'G20A')
    expected_gpu = [('ReadWrite', 0x57000000, 0x1000000), ('ReadWrite', 0x58000000, 0x1000000),
                    ('IRQ', 189), ('IRQ', 190)]
    old_gpu = field['unchanged_gpu_ssdt']
    need(re.findall(r'Device\((\w+)\)', gpu_dsl) == ['G20A'] and 'Name(_HID,"MOCH0016")' in gpu_dsl
         and gpu_items == wire_resources(board_wire(gpu)) == expected_gpu and covered(gpu_items, WORD) == 0
         and old_gpu['sha256'] == digest(gpu) and old_gpu['bytes'] == len(gpu) and old_gpu['hid'] == 'MOCH0016'
         and old_gpu['gsi'] == [189, 190] and old_gpu['fixed_rw_base_length'] == [[hex(b),hex(n)] for _,b,n in gpu_items[:2]],
         'Frozen GPU SSDT is not the two original windows / two IRQs')
    gpu_evidence = dict(sha256=digest(gpu), bytes=len(gpu), path=r'\_SB.G20A', hid=old_gpu['hid'],
                        fixed_rw_base_length=old_gpu['fixed_rw_base_length'], gsi=old_gpu['gsi'], target_bytes=0)

    # Reproduce the frozen split solely in scratch. The non-audio prefix and separate GPU table are unchanged.
    indent = b'                Memory32Fixed (ReadWrite, '
    old = indent + b'0x60006000, 0x00000500) // CAR'
    new = indent + b'0x60006000, 0x00000280) // CAR low\n' + indent + b'0x60006298, 0x00000268) // CAR high'
    prefix_bytes = pair['unchanged_dsdt_body_prefix_bytes']
    need(pair['field_audio_body_matches'] is True and prefix_bytes == 384, 'Changed frozen DSDT prefix')
    result = {}
    for label, asl in [('original', source), ('split', replace_once(source, old, new))]:
        row = tables[label]
        audio = compile_asl(work / (label+'-audio'), asl)
        need((digest(asl), len(audio), digest(audio)) == (row['asl_sha256'], row['audio_ssdt_bytes'], row['audio_ssdt_sha256']),
             'Changed speaker table: ' + label)
        dsdt = bytearray(original[:36+prefix_bytes] + body(audio, b'SSDT'))
        struct.pack_into('<I', dsdt, 4, len(dsdt))
        dsdt[9] = 0
        dsdt[9] = -sum(dsdt) & 255
        body(dsdt, b'DSDT')
        prior = field['fixtures'][label]
        need((label != 'original' or dsdt == original) and digest(dsdt) == row['reference_dsdt_fixture_sha256'] == prior['dsdt_sha256']
             and len(dsdt) == row['reference_dsdt_fixture_bytes'] == prior['dsdt_bytes'], 'Frozen DSDT mismatch: ' + label)
        dsl = disassemble(work / (label+'-dsl'), dsdt)
        need(re.findall(r'Device\((\w+)\)', dsl) == ['CPU0', 'SDC3', 'MTCH', 'AUD0'] and dsl.count('Name(_CRS,') == 2,
             'Unexpected board device or _CRS: ' + label)
        sd, aud = (board_resource_list(dsl, k) for k in ('SDC3', 'AUD0'))
        raw = board_wire(audio)
        need(aud == wire_resources(raw) == [('ReadWrite', int(b,16), int(n,16)) for b,n in row['spans']] + [('IRQ', 136)]
             and row['gsi'] == 136 and digest(raw) == row['raw_resource_bytes_sha256'], 'Frozen audio resources: ' + label)
        claims = sd + aud + gpu_items
        target = prior['words']['pll_p_out5']
        six_bytes = sum(covered(aud, CAR+off) for off in range(0x280, 0x298, 4))
        need(covered(claims, WORD) == target['covered_unique_bytes'] == 0 and target['byte_overlaps'] == []
             and target['half_open'] == [hex(WORD), hex(WORD+4)] and target['classification'] == 'page_only'
             and covered(aud, CAR+0xa0) == 4 and six_bytes == prior['gpu_six_covered_bytes'] == (24 if label=='original' else 0),
             'Static claims disagree with the frozen clock evidence: ' + label)
        result[label] = dict(dsdt_bytes=len(dsdt), dsdt_sha256=digest(dsdt), gpu_ssdt_sha256=digest(gpu),
                             board_crs_target_bytes=covered(claims, WORD), reported_same_page_only=target['same_page_only'],
                             aud0_pllp_base_bytes=4, aud0_six_gpu_word_bytes=six_bytes)
    return {**result, 'unchanged_gpu': gpu_evidence}


def run(work: Path) -> dict:
    """Return deterministic JSON-compatible facts; create and remove all compiler outputs under work."""
    inputs = {path: pinned(path) for path in PINS}
    source = ASL.read_bytes()
    work.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='pwr5-wire-', dir=work) as tmp:
        scratch = Path(tmp)
        first, second = (compile_asl(scratch / name, source) for name in ('first', 'second'))
        need(first == second, 'Independent AML builds differ')
        items, raw = private_table(first, disassemble(scratch/'candidate-dsl', first))
        require_private(items)
        need(raw == bytes.fromhex('860900007c660060040000007900'), 'Private descriptor or EndTag bytes differ')
        negatives = controls(scratch, source)
        evidence = frozen(scratch, inputs)
    return dict(schema='mocha-private-pwr5-wire/1',
                command='/usr/bin/python3 -B -W error triad-r7/gpu-pwr-resource/wire.py',
                compiler=dict(sha256=PINS[IASL], version='20230628', compile_args=['-we','-p','wire','wire.asl'],
                              disassemble_args=['-d','wire.aml']),
                fixture=dict(path=r'\_SB.PWR5', hid='MKPW0001', names=['_HID','_CRS'], methods=[], operation_regions=[],
                             descriptor_count=len(items), access=items[0][0], base=items[0][1], length=items[0][2],
                             half_open=[hex(WORD), hex(WORD+4)], descriptor_hex=raw[:-2].hex(), descriptor_bytes=len(raw)-2,
                             end_tag_hex=raw[-2:].hex(), template_hex=raw.hex(), template_bytes=len(raw),
                             aml_sha256=digest(first), aml_bytes=len(first), asl_sha256=digest(source), identical_builds=2),
                controls=negatives, evidence=evidence, frozen_sha256={str(p.relative_to(ROOT)):h for p,h in PINS.items()},
                os_delivery=False, board_authority=False, hardware_accessed=False, firmware_modified=False,
                scope='Standalone host-test descriptor, not part of either board table. No OS allocation, mapping, or IO.')


if __name__ == '__main__':
    with TemporaryDirectory(prefix='pwr5-host-') as directory:
        print(json.dumps(run(Path(directory)), indent=2, sort_keys=True))
