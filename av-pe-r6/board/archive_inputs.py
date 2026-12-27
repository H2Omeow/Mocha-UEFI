#!/usr/bin/env python3
"""Record regular files opened by the successful link/check/pack and final build intermediates."""
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tarfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def decoded(b):
    return os.fsdecode(re.sub(rb'\\([0-7]{3})',lambda m:bytes([int(m[1],8)]),b))

def trace_calls(trace):
    pending={}
    with trace.open('rb') as f:
        for row in f:
            pid, sep, call = row.strip().partition(b' ')
            if not sep: continue
            if call.endswith(b'<unfinished ...>'):
                pending[pid] = call[:-len(b'<unfinished ...>')].rstrip()
                continue
            if call.startswith(b'<... '):
                marker = call.find(b' resumed>')
                if marker >= 0:
                    call = pending.pop(pid) + call[marker+len(b' resumed>'):]
            yield call
    if pending: raise ValueError('Incomplete strace')

def collect(work, release):
    stages = ('link','check','pack')
    files, attempted_write, transient, system_io = {}, set(), set(), set()
    exe, uid = {}, os.getuid()
    def key(p):
        if p.is_relative_to(work): return '$WORK/'+str(p.relative_to(work))
        if p.is_relative_to(ROOT): return '$ROOT/'+str(p.relative_to(ROOT))
        return str(p)
    def add(p, stage, op):
        p = p.resolve()
        if not p.is_file():
            if p.is_relative_to(work): transient.add(key(p))
            else: system_io.add(key(p))
            return
        files.setdefault(p,set()).add(stage+':'+op)
    for stage in stages:
        trace = work/(stage+'.trace')
        for call in trace_calls(trace):
            if call.startswith(b'execve(') and re.search(rb'= 0$',call):
                m = re.match(rb'execve\("([^"]+)"',call)
                if not m: raise ValueError('Unable to decode successful exec')
                p=Path(decoded(m[1]))
                if not p.is_absolute(): raise ValueError('Nonabsolute successful exec: '+str(p))
                exe.setdefault(key(p.resolve()),set()).add(stage)
                add(p, stage,'execve')
                continue
            if not call.startswith(b'openat('): continue
            m = re.search(rb'= \d+<([^>]+)>$',call)
            if not m: continue  # failed or no FD annotation
            p=Path(decoded(m[1]).removesuffix(' (deleted)'))
            if not p.is_absolute(): raise ValueError('Non-absolute FD: '+str(p))
            p=p.resolve()
            if not p.is_relative_to(work) and (b'O_WRONLY' in call or b'O_RDWR' in call or b'O_CREAT' in call or b'O_TRUNC' in call):
                attempted_write.add(key(p))
            if p.is_dir() or b'O_WRONLY' in call: continue
            if not p.is_relative_to(work) and (p.is_relative_to('/dev') or p.is_relative_to('/sys') or p.is_relative_to('/proc')):
                system_io.add(key(p)); continue
            add(p,stage,'openat')
            if p.suffix == '.pyc':
                try: source=Path(importlib.util.source_from_cache(str(p)))
                except ValueError: continue
                if source.is_file(): add(source,stage,'pyc-source')
    if attempted_write - {'/dev/null','/dev/tty'}:
        raise ValueError('Unexpected nonprivate open-for-write: '+repr(sorted(attempted_write)))
    # Capture the final generated stage, including staged overlays, ARM ELF/bin, actual final link archive list and compiled objects.
    for p in work.rglob('*'):
        if p.is_file() and not p.is_symlink() and p.suffix != '.trace': add(p,'retained','postbuild')
    for p in HERE.iterdir():
        if p.suffix in ('.py','.h','.sh','.md'): add(p,'recipe','source')
    old_parts = json.loads((work/'parts/link-inputs.json').read_bytes())
    for row in old_parts:
        p = work / row['path'][6:] if row['path'].startswith('$WORK/') else ROOT/row['path']
        if sha(p)!=row['sha256']: raise ValueError('Link dependency changed '+str(p))
        add(p,'link','final-link-order')
    files_by_key={key(p):dict(bytes=p.stat().st_size,sha256=sha(p),seen=sorted(seen)) for p,seen in sorted(files.items())}
    prov=release/'provenance'
    prov.mkdir(mode=0o700)
    if not (release/'parts').is_dir(): shutil.copytree(work/'parts',release/'parts')
    # Refuse a stale or foreign bundle before writing the supporting material.
    for p in (work/'parts').iterdir():
        if not p.is_file() or sha(p)!=sha(release/'parts'/p.name): raise ValueError('Published/artifact mismatch '+str(p))
    all_files=prov/'dependencies.json'
    all_files.write_text(json.dumps(dict(schema=1, notation={'$ROOT':'mocha-uefi', '$WORK':'fresh private /dev/shm build'},
        files=files_by_key, executables={k:sorted(v) for k,v in sorted(exe.items())},
        final_link_inputs=len(old_parts), allowed_external_write_opens=sorted(attempted_write),
        transient_scratch_removed=sorted(transient), nonregular_or_ephemeral_system=sorted(system_io),
        scope='Successful openat and execve in the link, ARM/ACPICA check and empty-pack runs; post-run SHA256 of existing regular inputs, resolved symlinks. Successful openat for write outside scratch is reported above. This is not a syscall security sandbox or a physical trace.'),
        ensure_ascii=False,sort_keys=True,indent=2)+'\n')
    for stage in stages:
        p=work/(stage+'.trace')
        with p.open('rb') as src, gzip.open(prov/(p.name+'.gz'),'xb',compresslevel=6) as dst: shutil.copyfileobj(src,dst)
    def archive(target, members):
        with tarfile.open(prov/target,mode='x:gz',compresslevel=3) as tar:
            for p,name in sorted(members,key=lambda t:t[1]): tar.add(p,arcname=name,recursive=False)
    archive('generated-arm-work.tar.gz',[(p,str(p.relative_to(work))) for p in files if p.is_relative_to(work)])
    # Keep source, headers, prebuilt archives, board config and recipes. Avoid copying the immutable reference image containing the original WIM;
    # the full SHA of that file, and every other independent root/tool dependency, remains in dependencies.json.
    def include_root(p):
        if not p.is_relative_to(ROOT): return False
        rel=p.relative_to(ROOT)
        return rel.parts[0] != '.deps' and p.suffix not in ('.img','.wim','.pyc')
    archive('board-source-objects.tar.gz',[(p,str(p.relative_to(ROOT))) for p in files if include_root(p)])
    shutil.copyfile(work/'blank-pack.json',prov/'blank-pack.json')
    with (release/'SHA256SUMS').open('x') as f:
        for p in sorted(release.rglob('*')):
            if p.is_file() and p!=release/'SHA256SUMS': f.write(sha(p)+'  '+str(p.relative_to(release))+'\n')
    print('Regular dependencies & stages:',len(files_by_key),'link inputs:',len(old_parts),'executables:',len(exe),'external write opens:',sorted(attempted_write))
    print('Dependency manifest:',sha(all_files),'bundle checksums:',sha(release/'SHA256SUMS'))

if __name__ == '__main__':
    work,release=(Path(p).resolve() for p in sys.argv[1:])
    assert work.is_relative_to('/dev/shm') and work.parent==Path('/dev/shm') and work.stat().st_uid==os.getuid() and work.stat().st_mode & 0o077==0
    assert release.parent==Path('/var/tmp') and release.stat().st_uid==os.getuid() and release.stat().st_mode & 0o077==0
    collect(work,release)
