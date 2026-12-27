"""一个 x86 程序（连同它带的库）在 15035 上缺什么：needs.py 文件… [--dir 附加目录]…"""
import sys, pathlib, pefile, functools
SYS = pathlib.Path(__file__).resolve().parent.parent / 'build/sys15035'
args = sys.argv[1:]; dirs = []
while '--dir' in args:
    k = args.index('--dir'); dirs.append(pathlib.Path(args[k + 1])); del args[k:k + 2]
RT = {e.name.decode() for e in pefile.PE(str(SYS.parent / 'guest/x86rt.dll')).DIRECTORY_ENTRY_EXPORT.symbols if e.name}
CRT = ('msvcr', 'msvcp', 'ucrtbase', 'vcruntime', 'mfc', 'atl', 'crtdll', 'api-ms-win-crt-')
@functools.lru_cache(None)
def exports(p):
    e = getattr(pefile.PE(p), 'DIRECTORY_ENTRY_EXPORT', None)
    return ({s.name.decode() for s in e.symbols if s.name}, {s.ordinal for s in e.symbols}) if e else (set(), set())
done = set()
def visit(path):
    if str(path).lower() in done: return
    done.add(str(path).lower())
    pe = pefile.PE(str(path))
    for kind in ('DIRECTORY_ENTRY_IMPORT', 'DIRECTORY_ENTRY_DELAY_IMPORT'):
        for d in getattr(pe, kind, []):
            n = d.dll.decode().lower(); n = n if '.' in n else n + '.dll'
            crt = n.startswith(CRT)
            if n.startswith('api-ms-win-crt-'): n = 'ucrtbase.dll'
            local = next((q for b in [pathlib.Path(path).parent, *dirs] for q in b.iterdir() if q.name.lower() == n), None) if crt or not (SYS / n).exists() else None
            tag = '' if kind.endswith('Y_IMPORT') else '（延迟）'
            if local and not crt: print(f'{pathlib.Path(path).name}: {n}{tag} 用附带的')
            if local: visit(local); names, ords = exports(str(local))
            elif (SYS / n).exists() and not crt: names, ords = exports(str(SYS / n)); names = names | RT
            else: print(f'{pathlib.Path(path).name}: 没有核对 {n}{tag}（{len(d.imports)} 个函数）'); continue
            miss = [i.name.decode() if i.name else f'#{i.ordinal}' for i in d.imports if (i.name.decode() not in names if i.name else i.ordinal not in ords)]
            if miss: print(f'{pathlib.Path(path).name}: {n}{tag} 缺 {", ".join(miss)}')
for a in args: print('==', pathlib.Path(a).name); visit(pathlib.Path(a))
