#!/usr/bin/python3 -B
"""Make the Chinese interface files for the Windows 10 15035 (ARM) of the tablet.

  build.py [--work DIR] [--out DIR]

Microsoft never published a language pack for 15035. The nearest one is that of 15063, three weeks younger. An interface file holds
no program code, so the one for x86 serves ARM as well. For every English file of 15035 that has a Chinese partner in that pack:

  unchanged   The program's interface is the same in both versions (the file says so itself: two checksums in its MUI resource, or
              the same names in the same order). Microsoft's Chinese file is taken byte for byte.
  rebuilt     The interface differs. The file is made new on the frame of the English 15035 file: its numbers, names and checksums,
              with the Chinese texts of 15063. Every difference that needs a decision has one in decisions.py; an open one is an error.
  left out    See decisions.LEAVE. Windows falls back to English for each file that is missing.

Nothing is translated here: every text comes from Microsoft or stays English.
"""
import argparse
import json
import re
import struct
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import clr
import decisions as D
import muiw
import priw
import rsrcw
import sources
from pe import PE, NAMES, dialog, messages, strings
from pri import PRI
from sources import ROOT, need, sha256

OUT = ROOT / 'build/windows-triad-r7/zh-cn-1'
NONE = 'no Chinese file in the pack'
EN16, ZH16 = 'en-US'.encode('utf-16le'), 'zh-CN'.encode('utf-16le')


def chinese(path):
    """Where the Chinese partner of an English file belongs"""
    return re.sub('en-us', 'zh-CN', path, flags=re.I)


# ---- .mui -----------------------------------------------------------------------------------------------
def mui_of(resources):
    return next((d for t, n, l, cp, d in resources if t == 'MUI'), None)


def same_program(en, zh):
    """Both checksums of the MUI resource are equal: same English texts and same program interface in both versions"""
    a, b = mui_of(PE(en).resources()), mui_of(PE(zh).resources())
    return bool(a and b) and a[28:60] == b[28:60]


def flat(resources):
    s, m = {}, {}
    for t, n, l, cp, d in resources:
        if t == 6:
            s.update(strings(n, d))
        elif t == 11:
            m.update({i: x for i, (_, x) in messages(d).items()})
    return s, m


def chosen(name, kind, english, zh, rt, log):
    """{id: text} for all ids of 15035"""
    out, special = {}, D.TEXTS.get((name, kind), {})
    unused = set(special) - set(english)
    need(not unused, f'{name}: decisions about texts that do not exist: {sorted(unused)}')
    for i, text in english.items():
        rule = special.get(i)
        if rule is None:
            need(i in zh, f'{name}: {kind} {i} has no Chinese text and no decision: {text!r}')
            out[i] = zh[i]
            continue
        if rule is D.ENGLISH:
            out[i] = text
        elif rule is D.RT:
            need(i in rt, f'{name}: {kind} {i} is not in RT')
            out[i] = rt[i]
        elif isinstance(rule, D.Number):
            out[i] = zh[rule.of]
        else:
            out[i] = rule
        log.append([kind, i, 'English' if rule is D.ENGLISH else 'Windows RT 8.0' if rule is D.RT else 'another number' if isinstance(rule, D.Number) else 'put together'])
    return out


def rebuild(name, en, zh, rt):
    """The Chinese .mui file for the program of 15035: (bytes, list of decisions that were used)"""
    a, b = PE(en).resources(), PE(zh).resources()
    partner = {(t, n): d for t, n, l, cp, d in b}
    need({l for _, _, l, _, _ in a} == {1033} and {l for _, _, l, _, _ in b} == {2052}, f'{name}: another language')
    r = PE(rt).resources() if rt else []
    old = {(t, n): d for t, n, l, cp, d in r}
    (es, em), (zs, zm), (rs, rm) = flat(a), flat(b), flat(r)
    log, out = [], []
    s, m = chosen(name, 'string', es, zs, rs, log), chosen(name, 'message', em, zm, rm, log)
    for t, n, l, cp, d in a:
        rule = D.RESOURCES.get((name, NAMES.get(t, t), n))
        other = partner.get((t, n))
        if rule:
            log.append([str(NAMES.get(t, t)), n, rule.__doc__])
        if t == 'MUI':
            need(d.count(EN16) == 1 and d[28:44] != bytes(16), f'{name}: MUI resource')
            new = d.replace(EN16, ZH16)
        elif t == 6:
            new = rsrcw.put_strings(n, s)
        elif t == 11:
            new = rsrcw.put_messages(d, m)
        elif rule:
            new = rule(d, partner, old)
        elif t == 16:
            need(other, f'{name}: version data')
            new = rsrcw.put_version(other, d, D.PACK_BUILD, D.BUILD)
        else:
            need(other is not None, f'{name}: {NAMES.get(t, t)} {n} has no partner and no decision')
            new = other
        out.append((t, n, 2052, cp, new))
    return muiw.build(en, out), log


# ---- .pri -----------------------------------------------------------------------------------------------
def pri_texts(data):
    """(file, {(name, position): (kind, bytes)})"""
    x = PRI(data)
    m, s = x.map(x.desc['map'][0]), x.schema(x.desc['schema'][0])
    store = {i: x.data(i) for i in x.desc['data']}
    return x, s, {(s['items'][i], j): (t[2], store[t[5]][t[4]]) for i, cs in m['items'].items() for j, t in enumerate(cs)}


def same_names(en, zh):
    a, b = PRI(en), PRI(zh)
    return a.sections[a.desc['schema'][0]]['body'] == b.sections[b.desc['schema'][0]]['body']


def rebuild_pri(name, en, zh, have):
    """have: lower-case paths, below the folder of the app, of the Chinese files that will be there"""
    x, schema, ours = pri_texts(en)
    _, _, theirs = pri_texts(zh)
    log, special = [], D.PRI.get(name, {})
    need(set(special) <= {q[0] for q in ours}, f'{name}: decisions about names that do not exist')

    def value(item, position, kind, raw):
        what = schema['items'][item]
        path = kind in (1, 5, 6)
        rule = special.get(what)
        if path:                                                # a file of the app, in the folder of the language
            text = chinese(priw.decode(kind, raw))
            if text.replace('\\', '/').lower() not in have:
                text = priw.decode(kind, raw)
                log.append(['path', what, 'English'])
            return priw.encode(text, True)
        if rule is D.ENGLISH:
            log.append(['text', what, 'English'])
            return kind, raw
        if rule:
            log.append(['text', what, 'put together'])
            return priw.encode(rule)
        need((what, position) in theirs, f'{name}: {what} has no Chinese text and no decision: {priw.decode(kind, raw)!r}')
        return theirs[what, position]
    return priw.make(en, value), log


# ---- .adml ----------------------------------------------------------------------------------------------
def rebuild_adml(name, en, zh):
    """The Chinese file and the entries that only 15035 has, in English"""
    a, b = en.decode('utf-8-sig'), zh.decode('utf-8-sig')
    log = []
    for tag, close in (('string', '</stringTable>'), ('presentation', '</presentationTable>')):
        entry = re.compile(rf'[ \t]*<{tag}\s+id="([^"]+)".*?</{tag}>[ \t]*\r?\n', re.S)
        ours, theirs = {m[1]: m[0] for m in entry.finditer(a)}, {m[1]: m[0] for m in entry.finditer(b)}
        for i in D.ADML[name].get(tag, []):
            need(i in ours and i not in theirs, f'{name}: {i}')
            at = b.rindex('\n', 0, b.index(close)) + 1
            b = b[:at] + ours[i] + b[at:]
            log.append([tag, i, 'English'])
        for i in D.ADML[name].get(tag + ' whole', []):          # an entry with other controls: the one of 15035
            need(i in ours and i in theirs, f'{name}: {i}')
            b = b.replace(theirs[i], ours[i])
            log.append([tag, i, 'English'])
    return b'\xef\xbb\xbf' * zh.startswith(b'\xef\xbb\xbf') + b.encode('utf-8'), log


# ---- the set --------------------------------------------------------------------------------------------
def one(job):
    """One English file with its partner -> (path, 'unchanged' or 'rebuilt', bytes, decisions)"""
    path, en, zh, rt = job
    name, kind = path.rsplit('/', 1)[1], Path(path).suffix.lower()
    a, b = Path(en).read_bytes(), Path(zh).read_bytes()
    try:
        if kind == '.mui' and name not in D.NO_MUI_RESOURCE and not same_program(a, b):
            data, log = rebuild(name[:-4], a, b, Path(rt).read_bytes() if rt else None)
        elif kind == '.adml' and name in D.ADML:
            data, log = rebuild_adml(name, a, b)
        else:
            return path, 'unchanged', b, []
    except (ValueError, KeyError, IndexError, struct.error) as e:
        raise SystemExit(f'{path}: {type(e).__name__} {e}')
    return path, 'rebuilt', data, log


def dotnet(english, loose):
    """[(English path, place, Chinese file)] of the interface texts of .NET programs (Event Viewer, Task Scheduler, PowerShell …). The folder names
    version and language. Six folders say 1.0.0.0 where the file says 10.0.0.0; so they do in Microsoft's own Chinese Windows RT, and here."""
    by_name, out = {}, []
    for file, language, component in loose:
        if language.lower() == 'zh-cn' and file.lower().endswith('.dll'):
            by_name.setdefault(Path(file).name.lower(), []).append(file)
    for path, file in sorted(english.items()):
        m = re.fullmatch(r'(/Windows/(?:Microsoft\.NET/)?assembly/.*/(?:v4\.0_)?)([\d.]+)_en_([0-9a-f]{16})(/[^/]+\.dll)', path)
        if not m:
            continue
        name, version, culture, token = clr.assembly(file.read_bytes())
        need((culture, token) == ('en', m[3]) and (version == m[2] or '.Windows.Diagnosis.' in path and m[2] == '1.0.0.0'), path + ': the folder does not fit')
        fits = {}
        for f in by_name.get(Path(path).name.lower(), []):          # PowerShell 2 has files of the same names
            n, v, c, t = clr.assembly(Path(f).read_bytes())
            if (n.lower(), v, t) == (name.lower(), version, token) and c.lower() in ('zh-cn', 'zh-hans'):
                fits[f] = c
        need(len(fits) < 2, f'{path}: {len(fits)} partners')
        f, c = next(iter(fits.items()), (None, None))
        out.append((path, f and f'{m[1]}{m[2]}_{c}_{m[3]}{m[4]}', f))
    return out


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument('--work', type=Path, default=sources.WORK)
    cli.add_argument('--out', type=Path, default=OUT)
    a = cli.parse_args()
    start = time.time()
    files = a.out / 'files'
    need(not files.exists(), f'{files} exists already')
    placed, loose = sources.pack(a.work)
    paths, english, _ = sources.image(a.work)
    rt = sources.rt(a.work)
    there = {p.lower() for p in paths}
    left, jobs, apps, result = {}, [], [], {}

    def put(path, how, data, origin, log=()):
        need(path.lower() not in there and path not in result, f'{path}: Windows has this file already')
        need(chinese(path) == path and '..' not in path, path)
        target = files / path.lstrip('/')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        result[path] = dict(how=how, bytes=len(data), sha256=sources.hashlib.sha256(data).hexdigest(), origin=origin, **(dict(decisions=[list(x) for x in log]) if log else {}))
    for path, file in sorted(english.items()):
        found, reason = placed.get(chinese(path).lower()), D.leave(path)
        if reason:
            left[path] = reason
        elif chinese(path) != path and chinese(path).lower() in there:
            left[path] = 'Windows 15035 has a Chinese file here already'
        elif not found:
            if '/assembly/' not in path or not path.lower().endswith('.dll'):
                left[path] = NONE
        elif path.lower().endswith('.pri'):
            apps.append((path, file, found[0]))
        else:
            jobs.append((path, str(file), found[0], str(rt[Path(path).name]) if Path(path).name in rt and path.startswith('/Windows/System32/en-US/') else None))
    shown = lambda f: Path(f).relative_to(a.work).as_posix()
    with ProcessPoolExecutor(6) as pool:
        for (path, _, zh, _), (_, how, data, log) in zip(jobs, pool.map(one, jobs, chunksize=16)):
            put(chinese(path), how, data, shown(zh), log)
    now = {p.lower() for p in result}
    for path, file, zh in apps:                                 # after the others: some name files of the app
        en, partner, folder = file.read_bytes(), Path(zh).read_bytes(), path.rsplit('/pris/', 1)[0].lower() + '/'
        if same_names(en, partner):
            put(chinese(path), 'unchanged', partner, shown(zh))
        else:
            data, log = rebuild_pri(path.split('/')[-3], en, partner, {p[len(folder):] for p in now if p.startswith(folder)})
            put(chinese(path), 'rebuilt', data, shown(zh), log)
    for path, place, file in dotnet(english, loose):
        if file:
            put(place, 'unchanged', Path(file).read_bytes(), shown(file))
        else:
            left[path] = NONE
    for path in D.BY_NUMBER:                                    # folders that carry the number of the language
        need(path.lower() in there, path)
        file, where, _ = placed[path.replace('/0409/', '/0804/').lower()]
        put(path.replace('/0409/', '/0804/'), 'unchanged', Path(file).read_bytes(), shown(file))
    count = Counter((Path(p).suffix.lower(), r['how']) for p, r in result.items())
    summary = dict(kind='Chinese interface files for Windows 10 15035 ARM; Microsoft files, for the owner of the tablet only', time=time.strftime('%Y-%m-%dT%H%M%S%z'),
                   pack_sha256=sources.CAB_SHA256, files=len(result), bytes=sum(r['bytes'] for r in result.values()),
                   counts={f'{k} {h}': n for (k, h), n in sorted(count.items())}, left_out=dict(Counter(left.values()).most_common()),
                   list=dict(sorted(result.items())), english_only=dict(sorted(left.items())))
    (a.out / 'files.json').write_text(json.dumps(summary, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    print(len(result), 'files,', summary['bytes'], 'bytes,', sum(r['how'] == 'rebuilt' for r in result.values()), 'rebuilt;', f'{time.time() - start:.0f} s')
    print(json.dumps(dict(counts=summary['counts'], left_out=summary['left_out']), indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main()
