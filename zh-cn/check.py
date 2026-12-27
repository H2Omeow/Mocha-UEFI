#!/usr/bin/python3 -B
"""Check the files of build.py against the English ones of Windows 15035 and against Microsoft's language pack. About ten seconds.

  check.py [--work DIR] [--out DIR] [--write]        --write: put the result into checks.json

It does not use the lists of build.py: which program needs what is read again from the English files. The outer shape of the .mui files
is read by pefile, which build.py does not use."""
import argparse
import base64
import hashlib
import json
import re
import struct
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import clr
import decisions as D
import sources
from build import OUT, chinese, mui_of, pri_texts
from pe import NAMES, PE, dialog, menu, messages, strings
from priw import decode
from sources import ROOT, need, sha256

PLACEHOLDER = re.compile(r'%(?:\d+(?:![^!]*!)?|(?:\*|0?\d+)?(?:\.(?:\d+|\*)?)?(?:I64|I32|ll|[hlwL])?[a-zA-Z])|\{\d+[^{}]*\}')
LAYOUT = re.compile(r'%[A-Za-z]{3,}%|%%|%[ntrb0.! ]')                      # a percent sign, line ends, tabs, blanks, %name% (one name for each language)
CHINESE = re.compile('[\u4e00-\u9fff]')


def placeholders(text):
    """(the numbers that a program fills in, the others in their order): the order of numbered ones may differ, that of the others may not"""
    found = PLACEHOLDER.findall(LAYOUT.sub(' ', text))
    return {re.match(r'%\d+|\{\d+', x)[0] for x in found if re.match(r'%\d+(!|$)|\{', x)}, [x for x in found if not re.match(r'%\d+(!|$)|\{', x)]


def shape(resources):
    """{key: text or shape} of everything that a program asks for by number"""
    out, other = {}, {}
    for t, n, l, cp, d in resources:
        if t == 6:
            out.update({('string', i): s for i, s in strings(n, d).items()})
        elif t == 11:
            out.update({('message', i): s for i, (f, s) in messages(d).items()})
        elif t == 5:
            x = dialog(d)
            need(x['end'] == len(d) or not d[x['end']:].strip(b'\0'), 'dialog with a rest')
            other['dialog', n] = [(i[0], i[1]) for i in x['items']]
            out.update({('dialog', n, k): i[2] for k, i in enumerate(x['items']) if isinstance(i[2], str)})
        elif t == 4:
            other['menu', n] = [(m[0], m[3]) for m in menu(d)]
        else:
            other[str(NAMES.get(t, t)), n] = None
    return out, other


def one_mui(job):
    """(path, problems, counts)"""
    path, ours, english, rebuilt = job
    import pefile
    bad, count = [], Counter()
    data, en = Path(ours).read_bytes(), Path(english).read_bytes()
    p = pefile.PE(data=data)
    a, b = PE(en).resources(), PE(data).resources()
    if b'.rsrc' not in [s.Name.rstrip(b'\0') for s in p.sections]:
        bad.append('no resources')
    if p.FILE_HEADER.Machine != 0x14c or p.OPTIONAL_HEADER.AddressOfEntryPoint or any(s.Characteristics & 0x20 for s in p.sections):
        bad.append('it holds program code')
    if rebuilt:
        if not p.verify_checksum():
            bad.append('checksum of the file')
        seen = [(t.id if t.name is None else str(t.name), n.id if n.name is None else str(n.name), l.id, l.data.struct.Size)
                for t in p.DIRECTORY_ENTRY_RESOURCE.entries for n in t.directory.entries for l in n.directory.entries]
        if seen != [(t, n, l, len(d)) for t, n, l, cp, d in b]:
            bad.append('pefile reads other resources')
        if [(t, n) for t, n, *_ in a] != [(t, n) for t, n, *_ in b]:
            bad.append('other resources than the English file')
        va, vb = (next((d for t, n, l, cp, d in r if t == 16), None) for r in (a, b))
        fixed = lambda v: v[v.index(struct.pack('<I', 0xFEEF04BD)):][:52]
        if (va is None) != (vb is None) or va and fixed(va) != fixed(vb):
            bad.append('version')
        if vb and str(D.PACK_BUILD).encode('utf-16le') in vb:
            bad.append('the version of the pack')
    if {l for _, _, l, _, _ in b} != {2052}:
        bad.append('language')
    ma, mb = mui_of(a), mui_of(b)
    if ma is None or mb is None:
        if path.rsplit('/', 1)[1] not in D.NO_MUI_RESOURCE or ma or mb:
            bad.append('MUI resource')
    elif ma.replace('en-US'.encode('utf-16le'), 'zh-CN'.encode('utf-16le')) != mb:
        bad.append('MUI resource')
    (ta, sa), (tb, sb) = shape(a), shape(b)
    missing = [k for k in ta if k not in tb and ta[k].strip() and k[0] != 'dialog']
    if missing and rebuilt:
        bad.append(f'without {missing[:5]}')
    elif missing:                                               # Microsoft's own choice: lines of help that are shorter in Chinese, symbols
        count['texts that the Chinese file leaves out'] += len(missing)
    for k in sa:
        if sb.get(k, 0) != sa[k] and k[0] != 'VERSION':
            bad.append(f'{k} is built differently')
    for k, e in ta.items():
        z = tb.get(k)
        if z is None:
            continue
        count['texts'] += 1
        count['Chinese'] += bool(CHINESE.search(z))
        count['same as English'] += z == e
        if placeholders(e) != placeholders(z):
            count['placeholders'] += 1
            bad.append(f'?{k}: {e[:150]!r} | {z[:110]!r}')
        if e.strip() and not z.strip():
            count['texts that the Chinese file leaves out'] += 1
            if rebuilt:
                bad.append(f'{k}: empty, English {e[:60]!r}')
    return path, bad, count


def text_of(data):
    for mark, code in ((b'\xef\xbb\xbf', 'utf-8-sig'), (b'\xff\xfe', 'utf-16'), (b'\xfe\xff', 'utf-16')):
        if data.startswith(mark):
            return data.decode(code)
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return data.decode('gb18030')


def names_in(kind, text):
    """What a program looks for in a text file"""
    if kind == '.adml':
        return Counter(re.findall(r'<string\s+id="([^"]+)"', text)) + Counter('P ' + x for x in re.findall(r'<presentation\s+id="([^"]+)"', text)) + Counter(
            'R ' + x for x in re.findall(r'refId="([^"]+)"', text))
    if kind == '.psd1':
        return Counter(x.lower() for x in re.findall(r'(?m)^\s*([A-Za-z_]\w*)\s*=', text))
    if kind == '.msc':
        return Counter(re.findall(r'(?:ID|CLSID|Name|Value)="([^"]*)"', text))
    if kind == '.inf_loc':
        out, section = Counter(), None
        for line in text.splitlines():
            line = line.strip()
            if line.startswith('['):
                section = re.sub(r'\.0[48]0[49]$', '', line.strip('[]').lower())
            elif '=' in line and not line.startswith(';'):
                out[section, line.split('=', 1)[0].strip().strip('"').lower()] = 1
        return out
    return Counter(re.findall(r'<([\w:]+)', text))


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument('--work', type=Path, default=sources.WORK)
    cli.add_argument('--out', type=Path, default=OUT)
    cli.add_argument('--write', action='store_true')
    a = cli.parse_args()
    start = time.time()
    files = a.out / 'files'
    said = json.loads((a.out / 'files.json').read_text())['list']
    ours = {'/' + p.relative_to(files).as_posix(): p for p in files.rglob('*') if p.is_file()}
    need(set(ours) == set(said), 'files.json lists other files')
    need(len({p.lower() for p in ours}) == len(ours), 'two names that Windows takes for one')
    paths, english, _ = sources.image(a.work)
    there = {p.lower(): p for p in paths}
    folders = {p.rsplit('/', n)[0].lower() for p in paths for n in range(1, p.count('/'))}
    bad, notes, count = [], [], Counter()

    # 1. where the bytes come from
    official = set()
    for m in (a.work / 'pack').glob('*.manifest'):
        official |= {base64.b64decode(x).hex() for x in re.findall(rb'<(?:\w+:)?DigestValue[^>]*>([^<]+)<', m.read_bytes())}
    for p, f in ours.items():
        h = sha256(f)
        if h != said[p]['sha256'] or f.stat().st_size != said[p]['bytes']:
            bad.append(f'{p}: files.json')
        if (h in official) != (said[p]['how'] == 'unchanged'):
            bad.append(f'{p}: {said[p]["how"]}, but its SHA-256 is {"" if h in official else "not "}in a manifest of the pack')
        count[said[p]['how']] += 1

    # 2. places: nothing that Windows has already; each beside an English one
    partner = {}
    for p in ours:
        if p.lower() in there:
            bad.append(f'{p}: Windows has this file')
        en = [q for q in (re.sub('zh-cn', 'en-us', p, flags=re.I), p.replace('/0804/', '/0409/'), re.sub(r'_zh-hans_', '_en_', p, flags=re.I)) if q != p and q.lower() in there]
        if len(en) != 1:
            bad.append(f'{p}: no English file beside it')
            continue
        partner[p] = there[en[0].lower()]
        if not re.fullmatch(r'/(Windows|Program Files|ProgramData)/[\w .,(){}#~&+\-/]+', p):
            bad.append(f'{p}: a strange name')

    # 3. .mui
    jobs = [(p, str(f), str(english[partner[p]]), said[p]['how'] == 'rebuilt') for p, f in sorted(ours.items()) if p.lower().endswith('.mui') and p in partner]
    with ProcessPoolExecutor(6) as pool:
        for path, problems, c in pool.map(one_mui, jobs, chunksize=16):
            count.update(c)
            count['.mui files'] += 1
            bad += [f'{path}: {x}' for x in problems if x[0] != '?']
            notes += [f'{path}: {x[1:]}' for x in problems if x[0] == '?']

    # 4. .pri: the same names in the same order, the language, and every file that is named must be there
    every = set(there) | {p.lower() for p in ours}
    for p, f in ours.items():
        if not p.lower().endswith('.pri'):
            continue
        (x, sx, tx), (y, sy, ty) = pri_texts(english[partner[p]].read_bytes()), pri_texts(f.read_bytes())
        count['.pri files'] += 1
        if x.sections[x.desc['schema'][0]]['body'] != y.sections[y.desc['schema'][0]]['body'] or set(tx) != set(ty):
            bad.append(f'{p}: other names')
        d = [{(q[0], q[1], q[3]) for cs in z.decisions(z.desc['decision'][0]) for s in cs for q in s if q[0] == 'Language'} for z in (x, y)]
        if d[1] != {('Language', 'ZH-CN', 0)} or {q[:2] for q in d[0]} != {('Language', 'EN-US')}:
            bad.append(f'{p}: languages {d}')
        base = p.rsplit('/pris/', 1)[0]
        for k, (kind, raw) in ty.items():
            text, e = decode(kind, raw), decode(*tx[k])
            if kind in (1, 5, 6):
                count['files named in .pri'] += 1
                if (base + '/' + text.replace('\\', '/')).lower() not in every:
                    bad.append(f'{p}: {k[0]} names {text}, which is not there')
                continue
            count['texts of apps'] += 1
            count['texts of apps, Chinese'] += bool(CHINESE.search(text))
            if placeholders(e) != placeholders(text):
                count['placeholders'] += 1
                notes.append(f'{p}: {k[0]}: {e[:150]!r} | {text[:110]!r}')
            if e.strip() and not text.strip():
                notes.append(f'{p}: {k[0]}: empty, English {e[:60]!r}')

    # 5. the rest
    for p, f in ours.items():
        kind = Path(p).suffix.lower()
        if kind in ('.mui', '.pri', '.chm') or p not in partner:
            continue
        data = f.read_bytes()
        if kind == '.dll':
            n, v, c, t = clr.assembly(data)
            en = clr.assembly(english[partner[p]].read_bytes())
            if (n.lower(), v, t) != (en[0].lower(), en[1], en[3]) or f'_{c}_{t}/' not in p:
                bad.append(f'{p}: another assembly')
            count['.NET files'] += 1
            continue
        if kind in ('.mshc', '.mshi'):
            if data[:4] != english[partner[p]].read_bytes()[:4]:
                bad.append(f'{p}: another kind of file')
            continue
        text = text_of(data)
        if kind in ('.adml', '.xml', '.xsl', '.msc'):
            try:
                ET.fromstring(data)
            except ET.ParseError as e:
                bad.append(f'{p}: {e}')
        if partner[p] in english:
            x, y = names_in(kind, text_of(english[partner[p]].read_bytes())), names_in(kind, text)
            count['text files'] += 1
            if x - y:
                (notes if kind in ('.inf_loc', '.htm', '.html', '.css', '.xml', '.txt') else bad).append(f'{p}: without {list((x - y).items())[:4]}')
    need(not {p.lower() for p in ours} & folders, 'a file where Windows has a folder')
    sizes = Counter()
    for p, r in said.items():
        sizes[p.split('/')[1]] += r['bytes']
    result = dict(kind='checks on the computer; nothing of this has run in a Windows yet', time=time.strftime('%Y-%m-%dT%H%M%S%z'), files_json_sha256=sha256(a.out / 'files.json'),
                  counts=dict(count), bytes=dict(sizes), problems=bad, notes=notes, seconds=round(time.time() - start))
    print(json.dumps(result['counts'], ensure_ascii=False))
    print('notes:', len(notes), *notes, sep='\n  ')
    print('PROBLEMS:' if bad else 'no problems', *bad[:60], sep='\n  ')
    if a.write:
        (HERE / 'checks.json').write_text(json.dumps(result, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    sys.exit(bool(bad))


if __name__ == '__main__':
    main()
