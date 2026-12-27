#!/usr/bin/python3 -B
"""Compares the hand-written battery, graphics and device declarations of src/win.h with Microsoft's own headers (.deps/wdk-rs5), for
the tablet's 32-bit ARM: sizes, offsets, control codes, constants, GUIDs. Nothing is run; the compiler writes the numbers down."""
import json, os, re, subprocess, sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent.parent
ROOT = HERE.parent
LLVM = ROOT / 'desktop/.build/tools/usr'
KIT = ROOT / '.deps/wdk-rs5'
INC = [KIT / p for p in ('Include/10.0.17763.0/km', 'Include/10.0.17763.0/shared', 'Include/10.0.17763.0/km/crt', 'VC/14.15.26726/include')]
PAIRS = {'BAT_QUERY': ('BATTERY_QUERY_INFORMATION', 'tag:BatteryTag level:InformationLevel rate:AtRate'),
         'BAT_INFO': ('BATTERY_INFORMATION', 'caps:Capabilities tech:Technology chem:Chemistry design:DesignedCapacity full:FullChargedCapacity cycles:CycleCount'),
         'BAT_WAIT': ('BATTERY_WAIT_STATUS', 'tag:BatteryTag timeout:Timeout state:PowerState low:LowCapacity high:HighCapacity'),
         'BAT_STATUS': ('BATTERY_STATUS', 'state:PowerState capacity:Capacity mv:Voltage rate:Rate'),
         'GFX_ADAPTER': ('D3DKMT_ADAPTERINFO', 'adapter:hAdapter luid:AdapterLuid sources:NumOfSources'),
         'GFX_ENUM': ('D3DKMT_ENUMADAPTERS2', 'count:NumAdapters list:pAdapters'),
         'GFX_QUERY': ('D3DKMT_QUERYADAPTERINFO', 'adapter:hAdapter type:Type data:pPrivateDriverData bytes:PrivateDriverDataSize'),
         'GFX_ESCAPE': ('D3DKMT_ESCAPE', 'adapter:hAdapter device:hDevice type:Type flags:Flags data:pPrivateDriverData bytes:PrivateDriverDataSize context:hContext'),
         'PROPKEY': ('DEVPROPKEY', 'fmt:fmtid pid:pid')}
VALUES = [('0x294040', 'IOCTL_BATTERY_QUERY_TAG'), ('0x294044', 'IOCTL_BATTERY_QUERY_INFORMATION'), ('0x29404c', 'IOCTL_BATTERY_QUERY_STATUS'),
          ('1', 'BATTERY_POWER_ON_LINE'), ('2', 'BATTERY_DISCHARGING'), ('4', 'BATTERY_CHARGING'), ('0', 'BatteryInformation'), ('2', 'BatteryTemperature'),
          ('0x80000000', 'BATTERY_UNKNOWN_RATE'), ('~0u', 'BATTERY_UNKNOWN_VOLTAGE'), ('~0u', 'BATTERY_UNKNOWN_CAPACITY'),
          ('0', 'KMTQAITYPE_UMDRIVERPRIVATE'), ('0', 'D3DKMT_ESCAPE_DRIVERPRIVATE'), ('0x400', 'DN_HAS_PROBLEM'), ('8', 'DN_STARTED'), ('22', 'CM_PROB_DISABLED'),
          ('sizeof(u32)', 'sizeof(D3DKMT_CLOSEADAPTER)')]
mine, theirs, names = [], [], []
for a, (b, fields) in PAIRS.items():
    mine.append(f'sizeof({a})'); theirs.append(f'sizeof({b})'); names.append(b)
    for f in fields.split():
        x, y = f.split(':')
        mine.append(f'__builtin_offsetof({a}, {x})'); theirs.append(f'__builtin_offsetof({b}, {y})'); names.append(f'{b}.{y}')
for a, b in VALUES:
    mine.append(a); theirs.append(b); names.append(b)
data_c = (HERE / 'src/data.c').read_text()
guid = re.search(r'battery_class = (\{.*?\}\});', data_c).group(1)
date = re.search(r'PROPKEY date = (\{\{.*?\}\}, 2\});', data_c).group(1)
version = re.search(r'PROPKEY version = (\{\{.*?\}\}, 3\});', data_c).group(1)
for code in ('0x294040', '0x294044', '0x29404c', '& 0x400', 'problem == 22', 'status & 8'):
    assert code in data_c, code
A = f'''#include "{HERE}/src/win.h"
const u32 facts[] = {{ {", ".join(f"(u32)({x})" for x in mine)} }};
const GUID battery = {guid};
const PROPKEY date = {date}, version = {version};
'''
B = f'''#include <ntddk.h>
#include <windef.h>
#include <initguid.h>
#include <poclass.h>
#include <devpropdef.h>
#include <devpkey.h>
#include <cfg.h>
typedef struct {{ UCHAR a, b, c, d; }} PALETTEENTRY;          /* a GDI type the kernel headers lack; not compared */
typedef struct {{ LONG x, y, w, h; }} DUMMYRECT;
#include <d3dkmthk.h>
const ULONG facts[] = {{ {", ".join(f"(ULONG)({x})" for x in theirs)} }};
'''
def compile_(text, extra, d, n):
    c = Path(d, n + '.c'); c.write_text(text)
    env = dict(os.environ, LD_LIBRARY_PATH=os.pathsep.join(str(LLVM / p) for p in ('lib/x86_64-linux-gnu', 'lib/llvm-18/lib')))
    r = subprocess.run([str(LLVM / 'bin/clang-18'), '--target=thumbv7-pc-windows-msvc', '-O1', '-S', '-o', '-', *extra, str(c)], env=env, capture_output=True, text=True)
    if r.returncode: sys.exit(n + r.stderr[:3000])
    return r.stdout
def values(asm, label):                                         # .long/.short/.byte/.zero after a label, as bytes
    out, on = b'', False
    for line in asm.splitlines():
        t = line.strip()
        if re.match(rf'"?{re.escape(label)}"?:', t): on = True; continue
        if not on: continue
        m = re.match(r'\.(long|short|byte|zero|space)\s+([-\w]+)', t)
        if m:
            k, v = m.groups()
            out += bytes(int(v, 0)) if k in ('zero', 'space') else (int(v, 0) & 0xffffffff).to_bytes(4, 'little')[:{'long': 4, 'short': 2, 'byte': 1}[k]]
        elif t.startswith('.ascii') or t.startswith('.asciz'):
            s = re.search(r'"(.*)"', t).group(1)
            out += re.sub(rb'\\([0-7]{3}|.)', lambda q: bytes([int(q.group(1), 8)]) if len(q.group(1)) == 3 else {b'n': b'\n', b't': b'\t', b'f': b'\f', b'r': b'\r', b'b': b'\b'}.get(q.group(1), q.group(1)), s.encode()) + (b'\0' if t.startswith('.asciz') else b'')
        elif t.endswith(':') or t.startswith('.globl'):
            break
    return out
with tempfile.TemporaryDirectory(dir='/dev/shm') as d:
    a = compile_(A, ['-std=c11', '-ffreestanding'], d, 'ours')
    case = Path(d, 'case.json')                                 # the kit's headers do not mind upper and lower case
    case.write_text(json.dumps({'version': 0, 'case-sensitive': False, 'roots': [{'name': str(i), 'type': 'directory', 'contents': [
        {'name': p.name, 'type': 'file', 'external-contents': str(p)} for p in i.iterdir() if p.is_file()]} for i in INC]}))
    b = compile_(B, ['-ivfsoverlay', str(case), '-fms-extensions', '-fms-compatibility-version=19.15', '-w', '-D_ARM_=1', '-D_KERNEL_MODE=1', '-D_WIN32_WINNT=0x0A00', '-DNTDDI_VERSION=0x0A000006',
                     *[q for i in INC for q in ('-isystem', str(i))]], d, 'theirs')
x, y = values(a, 'facts'), values(b, 'facts')
assert len(x) == len(y) == 4 * len(names), (len(x), len(y), len(names))
bad = [(n, int.from_bytes(x[4 * i:4 * i + 4], 'little'), int.from_bytes(y[4 * i:4 * i + 4], 'little')) for i, n in enumerate(names) if x[4 * i:4 * i + 4] != y[4 * i:4 * i + 4]]
for p, q in (('battery', 'GUID_DEVICE_BATTERY'), ('date', 'DEVPKEY_Device_DriverDate'), ('version', 'DEVPKEY_Device_DriverVersion')):
    names.append(q)
    if values(a, p) != values(b, q) or len(values(a, p)) not in (16, 20): bad.append((q, values(a, p).hex(), values(b, q).hex()))
for n, p, q in bad: print('DIFFERENT', n, 'ours', p, 'Microsoft', q)
print(f'{len(names) - len(bad)} of {len(names)} agree')
sys.exit(bool(bad))
