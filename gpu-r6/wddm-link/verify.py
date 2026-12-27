"""Inspect COFF public symbols, our own generated instructions, and PE tables; never run a PE."""
import hashlib
import re
import struct
from pathlib import PureWindowsPath

from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs
from capstone.arm import ARM_OP_IMM, ARM_OP_REG, ARM_REG_R2
import pefile


def check(ok, why):
    if not ok:
        raise ValueError(why)


def coff(data):
    machine, ns, _, sympos, count, optional, _ = struct.unpack_from('<HHIIIHH', data)
    check(machine == 0x1c4 and optional == 0 and ns > 0, 'not an ARMNT COFF object')
    stringpos = sympos + count * 18
    check(stringpos + 4 <= len(data), 'truncated COFF symbol table')
    sections = []
    for pos in range(20, 20 + ns*40, 40):
        name, size, flags = (data[pos:pos+8].rstrip(b'\0').decode(), struct.unpack_from('<I',data,pos+16)[0],
                             struct.unpack_from('<I',data,pos+36)[0])
        sections.append((name, size, flags))
    syms = {}
    i = 0
    while i < count:
        raw, value, section, typ, storage, aux = struct.unpack_from('<8sIhHBB', data, sympos+18*i)
        if raw[:4] == bytes(4):
            p = stringpos + int.from_bytes(raw[4:],'little')
            name = data[p:data.index(0,p)].decode('ascii',errors='replace')
        else:
            name = raw.rstrip(b'\0').decode('ascii',errors='replace')
        syms.setdefault(name, []).append((section, value, typ, storage))
        i += 1 + aux
    check(i == count,'invalid auxiliary symbol count')
    return sections, syms


def one(syms, key):
    check(len(syms.get(key,[])) == 1, 'missing or ambiguous COFF symbol: '+key)
    return syms[key][0]


def archive(blob, names):
    check(blob.startswith(b'!<arch>\n'), 'not an archive')
    offset = 8
    longnames = b''
    index = {}
    members = []
    definitions = {}
    while offset < len(blob):
        header = blob[offset:offset+60]
        check(header[58:60] == b'\x60\n','bad archive header')
        rawname = header[:16].strip()
        size = int(header[48:58]); data = blob[offset+60:offset+60+size]
        check(len(data) == size,'truncated member')
        if rawname == b'/' and not index:
            # Microsoft COFF archive's first linker member: big-endian offset per C string.
            count = struct.unpack_from('>I',data)[0]
            offsets = struct.unpack_from('>'+str(count)+'I',data,4)
            strings = data[4+4*count:].split(b'\0')
            check(len(strings) == count+1 and strings[-1] == b'', 'bad archive index')
            index = dict(zip((v.decode('ascii') for v in strings[:-1]),offsets))
        elif rawname == b'//':
            longnames = data
        elif rawname != b'/':
            if rawname.startswith(b'/'):
                n = int(rawname[1:]); rawname = longnames[n:longnames.index(0,n)]
            name = PureWindowsPath(rawname.rstrip(b'/').decode()).name
            sections, syms = coff(data)
            members.append(dict(name=name,archive_header_offset=hex(offset),bytes=size,section_count=len(sections),
                                machine='ARMNT (0x01c4)',sha256=hashlib.sha256(data).hexdigest()))
            for target in names:
                if target not in syms:
                    continue
                sec, value, typ, storage = one(syms,target)
                if sec <= 0:
                    continue
                section, length, flags = sections[sec-1]
                check(typ == 0x20 and storage == 2 and value < length and flags & 0x20000020 == 0x20000020,
                      'DDI is not an external function in executable code: '+target)
                check(index.get(target) == offset and target not in definitions, 'linker member mismatch: '+target)
                definitions[target] = dict(member=name,coff_section=section,one_based_section_index=sec,
                                           section_flags=hex(flags),symbol_value=hex(value),archive_index_matches=True)
        offset += 60 + size + (size & 1)
    check(offset == len(blob) and set(definitions) == set(names), 'archive scan incomplete')
    check({m['name'] for m in members} == {'libsup.obj','displib.obj'}, 'unexpected members in pinned library')
    return dict(members=members,public_function_definitions=definitions)


def map_symbol(rows, name, imagebase):
    matches = []
    for line in rows:
        m = re.match(r'^\s*[0-9a-fA-F]{4}:[0-9a-fA-F]+\s+(\S+)\s+([0-9a-fA-F]+)\s+(.+?)\s*$',line)
        if m and m[1] == name:
            matches.append((int(m[2],16)-imagebase, m[3]))
    check(len(matches) == 1,'missing or ambiguous map symbol: '+name)
    return matches[0]


def imports(pe):
    result = {}
    for desc in pe.DIRECTORY_ENTRY_IMPORT:
        module = desc.dll.decode().lower()
        check(module not in result, 'repeated PE import provider')
        result[module] = sorted(t.name.decode() if t.name else '#'+str(t.ordinal) for t in desc.imports)
    return result


def inspect(path, api, defined_by, control_error):
    pe = pefile.PE(str(path)); oh = pe.OPTIONAL_HEADER
    check((pe.FILE_HEADER.Machine,oh.Magic,oh.Subsystem) == (0x1c4,0x10b,1),'not PE32 ARMNT NATIVE')
    check(oh.AddressOfEntryPoint & 1 and oh.DllCharacteristics & 0x80 and pe.verify_checksum(), 'bad entry/checksum/integrity flag')
    for num in (0,4,9,11,13): # export, Authenticode/security, TLS, bound import, delay import
        d = oh.DATA_DIRECTORY[num]
        check(not d.VirtualAddress and not d.Size, 'unexpected directory: '+str(num))
    check(pe.DIRECTORY_ENTRY_LOAD_CONFIG.struct.DynamicValueRelocTable == 0,'unexpected dynamic-value relocation table')
    check(not any(s.Characteristics & 0xa0000000 == 0xa0000000 for s in pe.sections),'writable executable section')
    rows = (path.parent/'probe.map').read_text().splitlines()
    entry, entry_src = map_symbol(rows,'DriverEntry',oh.ImageBase)
    link, link_src = map_symbol(rows,'MochaLinkReference',oh.ImageBase)
    dest, dest_src = map_symbol(rows,api,oh.ImageBase)
    reject, reject_src = map_symbol(rows,'RejectDevice',oh.ImageBase)
    table, table_src = map_symbol(rows,'MochaLinkReference.table',oh.ImageBase)
    check(entry_src == link_src == reject_src == table_src == 'probe.obj','probe symbol provenance changed')
    check(dest_src.startswith('displib:') and PureWindowsPath(dest_src.split(':',1)[1]).name == defined_by,
          'registered DDI not supplied by the verified COFF member')
    check(entry | 1 == oh.AddressOfEntryPoint and len({entry,link,dest,reject,table}) == 5, 'wrong entry or symbol alias')
    sections, syms = coff((path.parent/'probe.obj').read_bytes())
    check(one(syms,api)[0] == 0,'caller does not carry an undefined external DDI reference')

    def body(name, where):
        sec, val, _, _ = one(syms,name)
        check(sec > 0 and val == 0,'expected a per-function/data COFF section: '+name)
        return pe.get_data(where,sections[sec-1][1])

    # Inspect only this experiment's code, never the WDK implementation or Windows kernel code.
    entry_bytes = body('DriverEntry',entry)
    check(entry_bytes == bytes.fromhex('bb20 ccf20000 7047'),'entry is not the pinned side-effect-free Thumb return')
    wrapper = body('MochaLinkReference',link)
    cs = Cs(CS_ARCH_ARM,CS_MODE_THUMB); cs.detail = True
    ins = list(cs.disasm(wrapper,link))
    check([i.mnemonic for i in ins] == ['movw','movt','b.w'] and sum(i.size for i in ins) == len(wrapper),
          'unexpected instructions in the probe wrapper')
    for i in ins[:2]:
        check(len(i.operands) == 2 and i.operands[0].type == ARM_OP_REG and i.operands[0].reg == ARM_REG_R2 and
              i.operands[1].type == ARM_OP_IMM,'wrong table argument')
    check((ins[0].operands[1].imm | ins[1].operands[1].imm<<16) == oh.ImageBase+table,'wrong table pointer')
    check(len(ins[2].operands) == 1 and ins[2].operands[0].type == ARM_OP_IMM and ins[2].operands[0].imm == dest,
          'wrapper does not directly branch to the linked static DDI')
    init = body('MochaLinkReference.table',table)
    check(struct.unpack_from('<II',init) == (0x300e, (oh.ImageBase + reject) | 1) and not any(init[8:]),
          'unexpected initialization table/version/callback')
    normal = imports(pe)
    # Independent count: single descriptor, its terminating descriptor, DWORD ILT and IAT through both terminators.
    impdir = oh.DATA_DIRECTORY[1]; descriptors = pe.get_data(impdir.VirtualAddress, impdir.Size)
    check(len(descriptors) == 40 and descriptors[20:] == bytes(20),'unexpected probe import descriptors')
    ilt, timestamp, _, dll_rva, iat = struct.unpack_from('<IIIII',descriptors)
    dll = pe.get_string_at_rva(dll_rva).decode('ascii').lower()
    check(timestamp == 0 and ilt and iat and dll in normal,'missing/unexpected unbound probe ILT/IAT')
    names = []
    for index in range(128):
        thunk = pe.get_dword_at_rva(ilt+4*index)
        check(thunk is not None and thunk == pe.get_dword_at_rva(iat+4*index),'ILT/IAT mismatch')
        if thunk == 0:
            break
        check(thunk < 0x80000000,'unexpected ordinal import')
        names.append(pe.get_string_at_rva(thunk+2).decode('ascii'))
    else:
        raise ValueError('unterminated probe ILT')
    check(sorted(names) == normal[dll] and len(names) == len(set(names)), 'manual thunks and parsed imports differ')
    check(set(normal) == {'ntoskrnl.exe'} and all(not n.startswith('#') for n in normal['ntoskrnl.exe']),
          'unrecognized import provider or unnamed import')
    return dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(),bytes=path.stat().st_size,
                machine='ARMNT (0x01c4)',format='PE32 (0x10b)',subsystem='NATIVE (1)',
                entry=dict(thumb_rva=hex(oh.AddressOfEntryPoint),map_symbol='probe.obj!DriverEntry',
                           instruction_bytes=entry_bytes.hex(' '),instructions=['movs r0,#0xbb','movt r0,#0xc000','bx lr'],
                           unconditional_return='STATUS_NOT_SUPPORTED (0xc00000bb)'),
                link_only=dict(wrapper_rva=hex(link),wrapper_instructions=[i.mnemonic+' '+i.op_str for i in ins],
                               branch_target_rva=hex(dest),map_target=defined_by+'!'+api,
                               table_rva=hex(table),table_bytes=len(init),reject_add_device_rva=hex(reject),
                               all_other_callbacks_zero=True),
                control_without_displib_undefined_symbol=control_error,
                ordinary_imports=normal,ordinary_import_count=sum(map(len,normal.values())),
                delay_import_directory=False,bound_import_directory=False,exports=False,tls=False,
                authenticode_directory_bytes=oh.DATA_DIRECTORY[4].Size,force_integrity=True,
                valid_pe_checksum=True,dynamic_value_reloc_table=0)
