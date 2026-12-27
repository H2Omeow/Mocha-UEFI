#!/usr/bin/python3
"""Assemble and replay the read-only two-probe Windows 15035 desktop bundle."""
import argparse
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent))
from package import digest, json_bytes, member_hashes, text_payload
from test_arm import verify

OUT = ROOT/'build/windows-cpu-gpu-15035-r6/desktop'
COMPONENT = OUT.parent/'check-v2/MochaCompute-ARM32-15035.zip'
BOARD = ROOT/'gpu-r6/board'
NAME = 'Mocha-R6-Desktop-Check.zip'
CPU_ZIP = '57492d3d434ac922b18bb11c434e172857c14117faeedd955a6694e845ae5270'
CPU_SHA = 'ac779bf1893ae88cd05f648a7386c276ce006e12220e94fb38a4c89e33f46687'
PNP_SHA = '2bb8f82093ffc729204652c2cffd446a7065f2e5e887072e7bbd60402f6734e8'
MEMBERS = ('StartHere.cmd', 'README.txt', 'MochaCompute.exe', 'MochaPnP.exe', 'Cores.cmd', 'Draw.cmd')
CPU_KEYS = ('probe=', 'target=', 'madt.gicc_count=', 'madt.unavailable=', 'madt.error=', 'cpu.arch=', 'cpu.core[', 'cpu.process_mask=', 'cpu.windows_core_records=', 'dxgi.index=', 'dxgi.count=', 'dxgi.unavailable=', 'dxgi.factory_hr=', 'dxgi.enum_hr=', 'dxgi.desc_hr=', 'inventory.cpu=')
PNP_KEYS = ('NODES=', 'RESULT=')


def need(ok, message):
    if not ok:
        raise ValueError(message)


def unpack(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = z.namelist()
        need(len(set(names)) == len(names) and z.testzip() is None, 'duplicate name or bad ZIP CRC')
        return {n: z.read(n) for n in names}


def pack(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for n in MEMBERS:
            entry = zipfile.ZipInfo(n, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 0
            entry.external_attr = 0x20
            z.writestr(entry, files[n], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return out.getvalue()


def check_launcher(raw):
    lines = raw.decode('ascii').splitlines()
    labels = {s[1:] for s in lines if s.startswith(':')}
    need(all(t in labels for s in lines for t in re.findall(r'(?:goto |call :)(\w+)', s)), 'missing batch target')
    probes = [s for s in lines if s.startswith('"%~dp0')]
    need(probes == ['"%~dp0MochaCompute.exe" inventory >> "%private%" 2>&1', '"%~dp0MochaPnP.exe" >> "%private%" 2>&1'], 'unexpected probe invocation')
    gate = '"%SystemRoot%\\System32\\findstr.exe" /X /L /C:"probe=MochaCompute/2 build=15035 arch=5 mode=inventory" "%private%" >nul'
    gi = lines.index(gate)
    need(lines[gi+1] == 'if errorlevel 1 goto notarget' and lines.index(probes[0]) < gi < lines.index(probes[1]), 'target gate order')
    options = lambda line: tuple(re.findall(r'/C:"([^"]+)"', line))
    filters = [options(s) for s in lines if 'findstr.exe" /B /L ' in s and s.endswith('"%private%" >> "%summary%"')]
    need(filters == [CPU_KEYS, PNP_KEYS], 'private log allowlist changed')
    rows = ['dxgi.description=name??NODES=not a new line', r'DEV=USB\SERIAL-PRIVATE\u000d\u000aRESULT=invalid', '  IRQ_ALLOC=0x1234', 'madt.gicc[0].uid=0 mailbox=0x1234', 'cpu.arch=5 active_logical=1', 'dxgi.count=1 local_nvidia_count=0', 'NODES=0x1', 'RESULT=NO_MATCHING_ALLOCATED_SHAPE']
    need([s for s in rows if s.startswith(CPU_KEYS + PNP_KEYS)] == rows[4:], 'private fixture leaked')
    rules = []
    for i, line in enumerate(lines):
        if 'findstr.exe" /' in line and line.endswith('"%summary%" >nul'):
            need(lines[i+1] == 'if errorlevel 1 goto gaps' and i < lines.index('set "overall=0"'), 'incomplete success gate')
            rules.append((' /X /L ' in line, options(line)))
    def passes(rows):
        return all(any((row == opt if exact else row.startswith(opt)) for row in rows for opt in opts) for exact, opts in rules)
    good = ['cpu.arch=5 active_logical=1', 'cpu.windows_core_records=1 logical_in_records=1', 'madt.gicc_count=1 enabled=1', 'dxgi.count=1 local_nvidia_count=0', 'inventory.cpu=0 display=0', 'NODES=0x1', 'RESULT=NO_MATCHING_ALLOCATED_SHAPE']
    need(len(rules) == 7 and passes(good) and all(not passes(good[:i] + good[i+1:]) for i in range(7)), 'missing fields misclassified')
    need(passes(good[:-1] + ['RESULT=RESOURCE_SHAPE_ONLY']) and not passes(good[:-1] + ['RESULT=INCOMPLETE']), 'PnP result misclassified')
    return dict(scope='Static cmd inspection and fixtures, not Windows cmd execution.', required_fields=7, missing_field_controls=7, private_fixture_lines_excluded=4)


def publish(out):
    seed = COMPONENT.read_bytes()
    need(digest(seed) == CPU_ZIP, 'unexpected input component archive')
    original = unpack(seed)
    cpu = json.loads(original['validation.json'])
    items = {n: original[n] for n in ('Cores.cmd', 'Draw.cmd', 'MochaCompute.exe')}
    items['MochaPnP.exe'] = (BOARD/'out/MochaPnP.exe').read_bytes()
    items['StartHere.cmd'] = text_payload(HERE/'StartHere.cmd', 'ascii')
    items['README.txt'] = text_payload(HERE/'README.txt', 'utf-8-sig')
    need(digest(items['MochaCompute.exe']) == CPU_SHA and digest(items['MochaPnP.exe']) == PNP_SHA, 'wrong frozen executable')
    raw = pack(items)
    need(raw == pack(items), 'ZIP not deterministic')
    with tempfile.TemporaryDirectory(prefix='mocha-desktop-check-') as d:
        archive = Path(d)/NAME
        archive.write_bytes(raw)
        saved = unpack(archive.read_bytes())
        need(tuple(saved) == MEMBERS and saved == items, 'different ZIP members')
        launcher = check_launcher(saved['StartHere.cmd'])
        compute = verify(saved['MochaCompute.exe'], cpu['build'])
        need(compute == cpu['tests'], 'compute member replay differs')
        data = subprocess.check_output([sys.executable, '-B', BOARD/'arm-replay/replay.py', '--exe', archive, '--member', 'MochaPnP.exe'])
    pnp = json.loads(data)
    need(pnp['input']['archive_sha256'] == digest(raw) and pnp['exe_sha256'] == PNP_SHA and pnp['coverage']['passes'] == 11, 'PnP member replay differs')
    baseline = json.loads((BOARD/'arm-replay/raw.json').read_bytes())
    need({k:v for k,v in pnp.items() if k != 'input'} == {k:v for k,v in baseline.items() if k != 'input'}, 'PnP outcomes differ from frozen raw baseline')
    receipt = dict(archive=NAME, bytes=len(raw), sha256=digest(raw), members=member_hashes(saved), crc='passed; unique members', identical_zip_serializations=2, source_compute_zip_sha256=CPU_ZIP, compute_readback=cpu['cases_passed'], pnp_readback=pnp['coverage'], launcher=launcher, scope='Frozen ARMNT instructions with modeled APIs; not a native Windows or board run. No driver, firmware, card image or trust changes.')
    artifacts = {NAME: raw, 'pnp-zip-replay.json': data, 'release.json': json_bytes(receipt)}
    out.mkdir(parents=True, exist_ok=True)
    for n, content in artifacts.items():
        dest = out/n
        need(not dest.exists() or dest.read_bytes() == content, 'refusing to replace different existing artifact: '+str(dest))
    for n, content in artifacts.items():
        dest = out/n
        if not dest.exists():
            with dest.open('xb') as f:
                f.write(content)
        need(dest.read_bytes() == content, 'published bytes differ: '+str(dest))
    print(NAME, len(raw), digest(raw), receipt['compute_readback'], 'PnP cases:', pnp['coverage']['passes'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=OUT)
    publish(parser.parse_args().out)
