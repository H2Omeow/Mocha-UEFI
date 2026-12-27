"""rd.py NAME [all|text|trail|ap] [from-step]: what a guest of guest.py told."""
import re, struct, subprocess, sys; sys.dont_write_bytecode = True
from pathlib import Path
C = Path(__file__).resolve().parent; sys.path.insert(0, str(C)); import chip2
name, what = sys.argv[1], (sys.argv[2:] or ['all'])[0]; s = (C / f'{name}.txt').read_text(errors='replace').replace('\r', '')
if what in ('all', 'text'):
    skip = ('Pinging', 'HKEY_', 'REG_', 'Windows IP', 'Host Name', 'Primary Dns', 'Node Type', 'IP Routing', 'WINS Proxy', 'Connection-specific', 'Autoconfiguration Enabled', 'NetBIOS', 'Description', 'Lease', 'DHCPv6', 'Approximate', 'POINT')
    for line in s.split('\n'):
        if not line.strip() or any(x in line for x in skip) or re.match(r'\s{4}(Count|Log|Mocha)', line): continue
        print(line[:210])
    for m in re.finditer(r'(Mocha(?:StartStep|StartResult|BusStatus|FirmwareStatus|OpenStep|OpenStatus|Card\w*|Conn\w*|Join\w*))\s+REG_\w+\s+(\S+)', s): last = globals().setdefault('last', {}); last[m[1]] = m[2]
    print('notes:', globals().get('last'))
counts = re.findall(r'    Count\s+REG_BINARY\s+([0-9A-Fa-f]+)', s); logs = re.findall(r'    Log\s+REG_BINARY\s+([0-9A-Fa-f]+)', s)
for i, c in enumerate(counts):
    v = chip2.decode(bytes.fromhex(c), b'')[0]
    if what != 'trail': print('chip', i, {k: v[k] for k in ('boots', 'broken', 'first_broken', 'first_value', 'joins', 'short_values', 'handshakes', 'wrong_code', 'keys', 'early', 'sent', 'leases', 'pings', 'looked4', 'found4', 'looked6', 'found6', 'blank', 'recoveries', 'late', 'used') if k in v})
if logs and what in ('all', 'ap'):
    v, log = chip2.decode(bytes.fromhex(counts[-1]), bytes.fromhex(logs[-1][:len(logs[-1]) // 32 * 32]))
    print('AP and firmware commands:'); 
    for ms, text in log:
        if text.startswith('AP') or re.match(r'(ioctl|set|get) ', text) and what == 'ap': print(f'{ms:8}', text)
if what in ('all', 'trail'):
    out = subprocess.run([sys.executable, '-B', C.parent / 'wfp/trail.py', C / f'{name}.txt'], capture_output=True, text=True).stdout.split('\n')
    start = next((i for i, x in enumerate(out) if 'CONNECT_REQUEST' in x), None) if what == 'all' else 0
    if start is None: start = max(0, len(out) - 60)
    print('trail:', len(out), 'rows'); print('\n'.join(x[:130] for x in out[max(0, start - 45):start + 75] if what == 'all') if what == 'all' else '\n'.join(x[:130] for x in out))
