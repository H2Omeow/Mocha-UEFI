#!/usr/bin/env python3
"""Generate (stdout) or check the offline Surface RT board-provider metadata receipt."""
import argparse
import csv
import json
import re
import runpy
import struct
import tempfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
helper = runpy.run_path(str(ROOT / 'gpu-r6/board/audit_media.py'))
WIM = helper['MEDIA']['surface_rt']
wim, sha, text_inf, PE = (helper[k] for k in ('wim', 'sha', 'text_inf', 'PE'))
REPO = '/windows/system32/driverstore/filerepository/'
SYS = '/windows/system32/'
USB_INCLUDE = '/windows/inf/usbport.inf'
PRIMARY = ('tegrai2c', 'nvpep', 'pmu', 'halexttegra2', 'usbpowerfilter', 'nv_disp')
# Additional name-screened platform/ACPI INFs; no network packages or payloads.
PLATFORM = set(PRIMARY) | set('acpi acpipagr acpipmi acpitime battery cmbatt cpu hal '
                              'halextpl310 hidi2c machine nvhalextdma nvmem nvthml tegra2gpio'.split())
TERMS = re.compile(r'moch(?:a|0016)|gk20a|tegra[ _-]*(?:124|k1)|\bT124\b|tps[0-9]{3,}|'
                   r'palmas|smps45|vdd[_-]gpu|max(?:im)?[0-9]{4,}|as37[0-9]{2}|'
                   r'lp87[0-9]{2}|\bpmic\b', re.I)
# Strip only comments outside quoted strings. These retained sections have no continuations.
CODE = re.compile(r'(?:"[^"]*"|[^";])*')
TOKEN = re.compile(r'%([^%]+)%')


def fields(line):
    return [v.strip() for v in next(csv.reader([line], skipinitialspace=True))]


class Inf:
    """Small case-insensitive reader for the observed INF forms, not a SetupAPI emulator."""
    def __init__(self, data):
        self.sections = {}
        current = None
        for number, line in enumerate(text_inf(data).splitlines(), 1):
            line = CODE.match(line).group().strip()
            if line.startswith('[') and line.endswith(']'):
                current = line[1:-1].casefold()
                self.sections.setdefault(current, [])
            elif line and current is not None:
                self.sections[current].append((number, line))
        self.strings = {k.casefold(): v.strip('"') for _, k, v in self.items('strings')}

    def items(self, section):
        for number, line in self.sections[section.casefold()]:
            if '=' in line:
                k, v = line.split('=', 1)
                yield number, k.strip(), v.strip()

    def expand(self, v):
        return TOKEN.sub(lambda m: self.strings.get(m[1].casefold(), m[0]), v).strip()

    def values(self, section, key):
        return [self.expand(v) for _, k, v in self.items(section) if k.casefold() == key.casefold()]

    def value(self, section, key):
        (v,) = self.values(section, key)
        return v

    def selected(self, base):
        suffixes = ('',) if '.' in base else ('.NTarm', '.NT', '')
        return next(base + s for s in suffixes if (base + s).casefold() in self.sections)


def services(inf, section):
    out = []
    for n, key, value in inf.items(section):
        if key.casefold() != 'addservice':
            continue
        a = fields(inf.expand(value))
        name, flags = a[0], int(a[1] or '0', 0)
        s = {'line': n, 'name': name or None, 'flags': flags, 'associated_flag': bool(flags & 2)}
        if name:
            sec = a[2]
            s.update(service_section=sec, binary=inf.value(sec, 'ServiceBinary'),
                     service_type=int(inf.value(sec, 'ServiceType'), 0),
                     start_type=int(inf.value(sec, 'StartType'), 0),
                     dependencies=[v for row in inf.values(sec, 'Dependencies') for v in fields(row)])
        out.append(s)
    return out


def install_report(inf):
    models = []
    for _, _, v in inf.items('manufacturer'):
        base, *arches = fields(v)
        for arch in arches:
            if arch.casefold() != 'ntarm':
                continue
            section = base + '.' + arch
            for n, name, val in inf.items(section):
                install, hid, *cids = fields(inf.expand(val))
                models.append({'section': section, 'line': n, 'description': inf.expand(name),
                               'hardware_id': hid, 'compatible_ids': cids, 'install': install})
    (ddinstall,) = {inf.selected(m['install']) for m in models}
    sec = ddinstall + '.Services'
    out = {'class': inf.value('version', 'Class'), 'provider': inf.value('version', 'Provider'),
           'driver_ver': inf.value('version', 'DriverVer'), 'models': models, 'ddinstall': ddinstall,
           'services_section': sec, 'add_service': services(inf, sec), 'registry_evidence': []}
    for name in (ddinstall, ddinstall + '.HW'):
        if name.casefold() not in inf.sections:
            continue
        for row in inf.values(name, 'AddReg'):
            for regsec in fields(row):
                for n, line in inf.sections[regsec.casefold()]:
                    vals = fields(line)
                    if len(vals) >= 5 and vals[2].casefold() in {
                            'halextension', 'lowerfilters', 'upperfilters', 'usermodedrivername', 'processor series'}:
                        out['registry_evidence'].append({'section': regsec, 'line': n, 'key': inf.expand(vals[1]),
                                                         'name': vals[2], 'data': vals[4:]})
    if inc := inf.values(sec, 'Include'):
        out['services_include'] = inc
        out['services_needs'] = inf.values(sec, 'Needs')
    return out


def bin_path(v):
    for d, path in (('%12%', SYS + 'drivers'), ('%11%', SYS.rstrip('/')), ('%10%', '/windows')):
        if v.casefold().startswith(d + '\\'):
            return path + v[len(d):].replace('\\', '/').casefold()
    raise ValueError('unexpected INF binary directory: ' + v)


def pdb_paths(pe):
    # IMAGE_DEBUG_DIRECTORY type 2, CodeView RSDS; retain the path, not PDB data.
    rva, size = struct.unpack_from('<II', pe.data, pe.optional + 96 + 6 * 8)
    if not size:
        return []
    if size % 28:
        raise ValueError('unaligned IMAGE_DEBUG_DIRECTORY')
    out = []
    for offset in range(pe.offset(rva), pe.offset(rva) + size, 28):
        typ, length, _, raw = struct.unpack_from('<IIII', pe.data, offset + 12)
        if typ == 2 and pe.data[raw:raw + 4] == b'RSDS':
            out.append(pe.data[raw + 24:raw + length].split(b'\0', 1)[0].decode('ascii'))
    return out


def binary_info(path):
    pe = PE(path)
    imports = helper['import_table'](pe)
    out = {'bytes': len(pe.data), 'sha256': sha(path), 'machine': f'0x{pe.machine:04x}',
           'optional_header_magic': f'0x{pe.magic:04x}', 'codeview_rsds_paths': pdb_paths(pe),
           'power_imports': [f'{m}!{n}' for m, names in sorted(imports.items()) for n in sorted(names)
                             if n.startswith('PoFx')],
           'power_exports': sorted(pe.exports() & {'DispatchPowerControl'})}
    if path.name.lower() == 'nvpep.sys':
        static = sorted(set(s.decode('ascii') for s in re.findall(rb'[ -~]{7,}', pe.data)))
        out['diagnostic_strings'] = [s for s in static if s.startswith(('Tegra3 ENG SKU:', 'NvPepScaleMilliVolts - cpufreq',
                                                                        'NVPEP: Setting I2C controller', 'NvPepThermalAlert_T30'))]
    return out


def audit():
    image = ET.fromstring(wim('info', WIM, '--xml')).find("IMAGE[@INDEX='1']")
    if image is None or (image.findtext('WINDOWS/ARCH'), image.findtext('WINDOWS/VERSION/BUILD')) != ('5', '9200'):
        raise ValueError('not the retained ARM build 9200 image index 1')
    listed = wim('dir', WIM, '1').decode().splitlines()
    paths = {p.casefold(): p for p in listed if p.startswith('/')}
    infs = [p for p in paths if p.startswith(REPO) and p.count('/') == 6 and p.endswith('.inf')]
    scoped = sorted(p for p in infs if PurePosixPath(p).stem in PLATFORM or TERMS.search(PurePosixPath(p).name))
    result = {'wim': str(WIM.relative_to(ROOT)), 'wim_sha256': sha(WIM), 'index': 1, 'name': image.findtext('NAME'),
              'arch': 5, 'build': 9200, 'driverstore_inf_count': len(infs)}
    with tempfile.TemporaryDirectory(prefix='.audit-', dir=HERE) as tmp:
        td = Path(tmp)

        def extract(keys):
            batch = td / 'paths.txt'
            batch.write_text(''.join(paths[k] + '\n' for k in sorted(set(keys))), encoding='utf-8')
            wim('extract', WIM, '1', '@' + str(batch), '--dest-dir=' + str(td), '--no-acls', '--preserve-dir-structure')

        def local(k):
            return td / paths[k][1:]

        extract(scoped + [USB_INCLUDE])
        search_hits = []
        result['term_screen'] = {'regex_case_insensitive': TERMS.pattern,
                                 'scope': 'Non-comment entries in the listed platform INFs, plus INF/SYS/DLL leaf names in the image; not a whole-image content search.',
                                 'inspected_infs': [paths[p] for p in scoped],
                                 'leaf_name_hits': sorted({PurePosixPath(v).name for v in paths.values()
                                                           if v.lower().endswith(('.inf', '.sys', '.dll')) and TERMS.search(PurePosixPath(v).name)}),
                                 'inf_hits': search_hits}
        packages, binaries = {}, {}
        for p in scoped:
            inf = Inf(local(p).read_bytes())
            for section, rows in inf.sections.items():
                for n, line in rows:
                    if hit := TERMS.search(line):
                        search_hits.append({'inf': paths[p], 'section': section, 'line': n, 'term': hit[0]})
            name = PurePosixPath(p).stem
            if name not in PRIMARY:
                continue
            if name in packages:
                raise ValueError('ambiguous primary package: ' + name)
            row = install_report(inf)
            packages[name] = {'inf': paths[p], 'sha256': sha(local(p)), **row}
            for s in row['add_service']:
                if s['name']:
                    binaries[bin_path(s['binary'])] = p
                    for dep in s['dependencies']:
                        binaries[SYS + 'drivers/' + dep.casefold() + '.sys'] = None
            for reg in row['registry_evidence']:
                if reg['name'].casefold() in {'halextension', 'usermodedrivername'}:
                    binaries[SYS + reg['data'][0].casefold()] = p
            if 'services_include' in row:
                if [v.casefold() for v in row['services_include']] != ['usbport.inf']:
                    raise ValueError('unexpected included INF')
                inc = Inf(local(USB_INCLUDE).read_bytes())
                (needed,) = row['services_needs']
                inherited = services(inc, needed)
                packages[name]['included_service_evidence'] = {'inf': paths[USB_INCLUDE], 'sha256': sha(local(USB_INCLUDE)),
                                                                'services_section': needed, 'add_service': inherited}
                for s in inherited:
                    binaries[bin_path(s['binary'])] = None
        if set(packages) != set(PRIMARY):
            raise ValueError('incomplete primary package set')
        peers = {k: str(PurePosixPath(p).parent / PurePosixPath(k).name) for k, p in binaries.items() if p}
        extract([k for k in (*binaries, *peers.values()) if k in paths])
        result['packages'] = {n: packages[n] for n in PRIMARY}
        result['binaries'] = {}
        for k in sorted(binaries):
            if k not in paths:
                result['binaries'][k] = None
                continue
            b = binary_info(local(k))
            if k in peers:
                copy = peers[k]
                b['package_copy'] = ({'path': paths[copy], 'same_sha256': sha(local(copy)) == b['sha256']}
                                     if copy in paths else None)
            result['binaries'][paths[k]] = b
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='compare against the retained JSON; never overwrite it')
    args = parser.parse_args()
    data = json.dumps(audit(), indent=2) + '\n'
    if args.check:
        if data != (HERE / 'result.json').read_text(encoding='utf-8'):
            raise SystemExit('Surface donor receipt differs')
        print('Surface RT 9200 index 1: receipt reproduced.')
    else:
        print(data, end='')
