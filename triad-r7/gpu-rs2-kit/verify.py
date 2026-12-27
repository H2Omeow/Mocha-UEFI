"""Read five exact, public EWDK ZIP member records in memory. No network by default."""
import argparse
from hashlib import sha256
from http.client import HTTPSConnection
from pathlib import Path
import re
import struct
import zlib

HOST = 'download.microsoft.com'
URL_PATH = ('/download/0/7/1/0716C68A-DE38-40FF-A375-D13E32153878/'
            'EnterpriseWDK_rs2_release_15063_20170317-1834.zip')
TOTAL = 2055050584
ROOT = 'Program Files/Windows Kits/10/'
INC = 'Include/10.0.15063.0/'
LIB = 'Lib/10.0.15063.0/km/arm/displib.lib'
# Local-header offset, compressed length, original length, ZIP CRC-32, observed SHA-256.
MEMBERS = {
    LIB: (1431038369, 179391, 605480, 0xd0bbba50, '74b85cc61a0d9222095d4698fa3cea7c2ba1dbb733120ae49986097c07c84551'),
    INC+'km/dispmprt.h': (1402903853, 18129, 101657, 0x6c510b6a, '036607d289f946eecad51f27f25cf63ecfcb5bc56dfd2b278e955a32dc05cdd8'),
    INC+'shared/d3dkmddi.h': (1404997670, 49517, 315954, 0x50c0106e, '4c5af2875caf205b5ae5b31997d8a5edac53d8ceaa0f4552f2a82217b2bb0968'),
    INC+'shared/d3dkmdt.h': (1405047399, 18990, 88113, 0x7ddf128f, '26af267e577a2ea3d229674292691dd3913dd4d898393f7a915f4d5eb449375e'),
    INC+'shared/d3dukmdt.h': (1405066600, 13701, 67430, 0x3a07405c, '6605122156e4ca73c9a45665aee2d1d9d4c068a71a3a7248724f9796c5db99e4'),
}
NAMES = ('DxgkInitialize', 'DxgkInitializeDisplayOnlyDriver')
TYPES = ('DXGK_SUBMITCOMMANDFLAGS', 'DXGKARG_SUBMITCOMMAND')


def need(ok, description):
    if not ok:
        raise ValueError(description)


def fetch_member(relative, spec):
    at, packed, size, crc, digest = spec
    name = (ROOT + relative).encode('ascii')
    # This exact ZIP uses a 30-byte fixed header plus name and 114 extra bytes.
    n = 30 + len(name) + 114 + packed
    need(n < 180000 and 0 <= at < at+n <= TOTAL, 'invalid fixed range')
    span = f'{at}-{at+n-1}'
    c = HTTPSConnection(HOST, timeout=40)  # Default certificate and hostname verification; no redirects.
    try:
        c.request('GET', URL_PATH, headers={'Range': 'bytes='+span, 'Accept-Encoding': 'identity'})
        r = c.getresponse()
        need(r.status == 206 and r.getheader('Content-Range') == f'bytes {span}/{TOTAL}' and
             r.getheader('Content-Length') == str(n) and r.getheader('Content-Encoding', 'identity') == 'identity',
             f'{relative}: not the exact bounded response (HTTP {r.status}); stopped before body')
        data = r.read(n+1)
    finally:
        c.close()
    need(len(data) == n and data[:4] == b'PK\x03\x04' and struct.unpack_from('<HH', data, 6) == (0, 8),
         f'{relative}: short read or different ZIP format')
    need(struct.unpack_from('<IIIHH', data, 14) == (crc, packed, size, len(name), 114) and
         data[30:30+len(name)] == name, f'{relative}: local ZIP member metadata mismatch')
    dz = zlib.decompressobj(-15)
    raw = dz.decompress(data[-packed:], size+1)
    need(dz.eof and not dz.unused_data and not dz.unconsumed_tail and len(raw) == size and
         zlib.crc32(raw) == crc and sha256(raw).hexdigest() == digest, f'{relative}: payload mismatch')
    print(f'{relative}: {len(raw)} bytes, SHA256 {digest}', flush=True)
    return raw


def inspect_coff(lib):
    need(lib.startswith(b'!<arch>\n'), 'not an archive')
    objects, found, longnames, p = {}, {}, b'', 8
    while p < len(lib):
        h = lib[p:p+60]
        need(h[58:60] == b'\x60\n', 'bad archive member')
        n, name = int(h[48:58]), h[:16].strip()
        obj = lib[p+60:p+60+n]
        p += 60 + n + n%2
        if name == b'/':  # Linker index, not an ordinary COFF object.
            continue
        if name == b'//':
            longnames = obj
            continue
        if name.startswith(b'/'):
            name = longnames[int(name[1:]):].split(b'\0', 1)[0]
        name = re.split(rb'[\\/]', name.rstrip(b'/'))[-1].decode('ascii')
        machine, scount, _, symbols, nsyms, opts, _ = struct.unpack_from('<HHIIIHH', obj)
        need(machine == 0x01c4 and name not in objects, 'non-ARMNT or duplicate object')
        objects[name] = machine
        strings = symbols + 18*nsyms
        i = 0
        while i < nsyms:
            pos = symbols + 18*i
            key, _, sec, _, storage, skip = struct.unpack_from('<8sIhHBB', obj, pos)
            if key[:4] == bytes(4):
                start = strings + int.from_bytes(key[4:], 'little')
                key = obj[start:obj.index(b'\0', start)]
            key = key.rstrip(b'\0')
            if key in (b'DxgkInitialize', b'DxgkInitializeDisplayOnlyDriver') and storage == 2 and sec > 0:
                sh = 20 + opts + 40*(sec-1)
                sname = obj[sh:sh+8].rstrip(b'\0').decode('ascii')
                flags = struct.unpack_from('<I', obj, sh+36)[0]
                need(sec <= scount and flags & 0x20000020 == 0x20000020 and key.decode() not in found,
                     'not a unique external definition in an executable code section')
                found[key.decode()] = (name, sec, sname)
            i += 1 + skip
    need(p == len(lib) and set(objects) == {'libsup.obj','displib.obj'} and
         found == dict(zip(NAMES, [('displib.obj',118,'.text$mn'), ('displib.obj',120,'.text$mn')])),
         'archive identity / public definitions changed')
    print('ARMNT (0x01c4):', ', '.join(objects))
    for symbol in NAMES:
        print(f'{symbol}: {found[symbol]} (defined external, executable code section)')


def declaration(text, typename):
    lines = text.splitlines()
    i = lines.index('typedef struct _'+typename)
    j = lines.index('} '+typename+';', i)
    plain = [s.split('//')[0].strip() for s in lines[i:j+1]]
    return (i+1, j+1), [s for s in plain if s]


def active_at_win8(lines, versions):
    # Only the nested public version comparisons in these two declarations.
    stack = [True]
    result = []
    for s in lines:
        if s.startswith('#if'):
            m = re.fullmatch(r'#if\s*\(DXGKDDI_INTERFACE_VERSION\s*>=\s*DXGKDDI_INTERFACE_VERSION_(\w+)\)', s)
            need(m is not None, 'unrecognized preprocessor condition')
            stack.append(versions['WIN8'] >= versions[m[1]])
        elif s == '#else' and len(stack) > 1:
            stack[-1] = not stack[-1]
        elif s == '#endif' and len(stack) > 1:
            stack.pop()
        elif s.startswith('#'):
            raise ValueError('unrecognized preprocessor directive')
        elif all(stack):
            result.append(s)
    need(len(stack) == 1, 'unclosed version condition')
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--fetch', action='store_true', help='opt into the five pinned HTTPS ranges')
    ap.add_argument('--compare-rs5', action='store_true', help='also compare two declarations to the workspace 17763 header')
    args = ap.parse_args()
    if not args.fetch:
        ap.exit(0, 'No network access. Use --fetch to verify the pinned public kit members.\n')
    raw = {path: fetch_member(path, spec) for path, spec in MEMBERS.items()}
    inspect_coff(raw[LIB])
    mini = raw[INC+'km/dispmprt.h'].decode('latin1')
    for name in NAMES:
        need(re.search(r'^'+name+r'\s*\(', mini, re.M), 'missing public prototype '+name)
    defs = raw[INC+'shared/d3dukmdt.h'].decode('latin1')
    v = {k:int(num,16) for k,num in re.findall(r'^#define\s+DXGKDDI_INTERFACE_VERSION_(\w+)\s+(0x\w+)', defs, re.M)}
    need([v[k] for k in ('WIN7','WIN8','WDDM2_0','WDDM2_2')] == [0x2005,0x300e,0x5023,0x700a], 'version gates')
    ds = raw[INC+'shared/d3dkmddi.h'].decode('latin1')
    if args.compare_rs5:
        rs5 = (Path(__file__).resolve().parents[2] / '.deps/wdk-rs5/Include/10.0.17763.0/shared/d3dkmddi.h').read_text(encoding='latin1')
    for name in TYPES:
        loc, lines = declaration(ds, name)
        active = active_at_win8(lines, v)
        print(f'15063 {name} lines {loc[0]}-{loc[1]} at 0x300e:')
        if name == TYPES[0]:
            flags = re.findall(r'\bUINT\s+(\w+)\s*:\s*(\d+)\s*;', '\n'.join(active))
            expected = 'Paging Present RedirectedPresent NullRendering Flip FlipWithNoWait ContextSwitch'.split()
            need(flags == [(k,'1') for k in expected]+[('Reserved','25')], 'flag layout')
            print('  '+', '.join(f'{key}:{width}' for key,width in flags))
        else:
            fields = [m[1] for s in active if not s.startswith('}') and (m := re.search(r'\b(\w+)\s*;$',s))]
            need(fields[-3:] == ['EngineOrdinal','DmaBufferVirtualAddress','NodeOrdinal'], 'submit tail')
            print('  '+', '.join(fields))
        if args.compare_rs5:
            loc5, lines5 = declaration(rs5, name)
            tokens = lambda ls: [re.findall(r'\w+|[^\s\w]', s) for s in ls]
            need(tokens(lines5) == tokens(lines), 'declaration tokens / gates differ from local 17763')
            print(f'  Same declaration tokens and gates: 17763 lines {loc5[0]}-{loc5[1]}')


if __name__ == '__main__':
    main()
