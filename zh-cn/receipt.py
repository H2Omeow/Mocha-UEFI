#!/usr/bin/python3 -B
"""Hashes of the scripts, what goes in and what comes out.

  receipt.py --write     write receipt.json
  receipt.py --verify    compare everything with receipt.json, and all files of build.py with files.json; a few seconds
"""
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sources

OUT = sources.ROOT / 'build/windows-triad-r7/zh-cn-1'
need, sha = sources.need, sources.sha256


def now():
    checks = json.loads((HERE / 'checks.json').read_text())
    need(not checks['problems'] and checks['files_json_sha256'] == sha(OUT / 'files.json'), 'checks.json is about other files')
    return dict(
        what='Chinese interface files for Windows 10 15035 ARM32, built and checked on the computer, written to the TF card', label='离线',
        on_card=sorted(p.name for p in HERE.glob('*-card-zh-cn-1*.json')), on_board=False,
        scripts={p.name: sha(p) for p in sorted(HERE.glob('*.py'))}, readme_sha256=sha(HERE / 'README.md'), checks_sha256=sha(HERE / 'checks.json'),
        card_receipts={p.name: sha(p) for p in sorted(HERE.glob('*-card-zh-cn-1*.json'))},
        language_pack={sources.CAB.name: sources.CAB_SHA256}, output=dict(files_json_sha256=sha(OUT / 'files.json'), files=len(json.loads((OUT / 'files.json').read_text())['list'])))


if __name__ == '__main__':
    need(sys.argv[1:] in (['--write'], ['--verify']), __doc__)
    is_now, kept = now(), HERE / 'receipt.json'
    if sys.argv[1] == '--write':
        kept.write_text(json.dumps(is_now, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    then = json.loads(kept.read_text())
    different = sorted(k for k in {*then, *is_now} if then.get(k) != is_now.get(k))
    need(not different, f'differs from receipt.json: {different}')
    need(sha(sources.CAB) == sources.CAB_SHA256, 'the language pack')
    files = json.loads((OUT / 'files.json').read_text())['list']
    bad = [p for p, x in files.items() if sha(OUT / 'files' / p[1:]) != x['sha256']]
    need(not bad, f'{len(bad)} files differ, such as {bad[:3]}')
    print('OK:', len(is_now['scripts']), 'scripts,', len(files), 'files;', 'receipt.json', sha(kept))
