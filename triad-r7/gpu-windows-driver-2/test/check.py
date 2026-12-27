#!/usr/bin/python3 -B
"""Does the driver do what it should, as far as this computer can tell? Host only: no tablet, no card, no virtual machine.

  board      up to the first copy ../hw stores the same as what ran on the tablet in nine steps (board.py)
  stock      the graphics unit's setup, a context and the page layouts are the same as NVIDIA's code for this tablet (stock.py)
  model      a whole life of the driver against the GPU of ../model, with every kind of answer going wrong (host.py)
  memory     the same with the compiler's checks for addresses and undefined behaviour
  whole      the finished mochagpu.sys, instruction by instruction, with Windows and the GPU played: whole.py
  defects    the driver with one thing wrong, once for each of DEFECTS and WINDOWS_DEFECTS: "model" or "whole" has to notice it
  warnings   ../hw compiles without a warning, for this computer and for the tablet, also about conversions
  imports    both the installed Windows 15035 and its setup system have every function that the driver and the programs import

check.py [FOLDER]     the files in FOLDER (build.py --out), normally those of build.py --write; about two minutes
check.py --write      stores the results in ../checks.json too
"""
import argparse
import contextlib
import io
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TOP = HERE.parent
sys.path[:0] = [str(TOP), str(HERE), str(TOP.parent / 'qemu-halext-timer')]
import build                                                    # noqa: E402
import host                                                     # noqa: E402
import whole                                                    # noqa: E402

WINDOWS = {'installed': ('install.wim', '1'), 'setup': ('boot.wim', '2')}

# what is wrong, file, what stands there, what stands there instead
DEFECTS = [
    ('a channel is taken off and its state stays in the L2', 'fifo.c', 'return e ? e : gk_l2_flush(g, 1);', 'return e;'),
    ('new mappings and no flush of the TLB', 'fifo.c', 'if (c->maps != g->maps) {', 'if (c->maps > g->maps) {'),
    ('the L2 keeps the old page tables', 'mm.c', '\te = gk_l2_invalidate(g);\n\tif (e)', '\te = gk_fb_flush(g);\n\tif (e)'),
    ('the TLB of another address space is flushed', 'mm.c', '(u32)(root >> 12)', '(u32)(root >> 13)'),
    ('the rail stays on when switching on fails', 'power.c', '\te = up(g);\n\tif (e)\n\t\tpower_down(g, 1);', '\te = up(g);'),
    ('the reset is not lifted at switching off', 'power.c', '\tgk_soc_put(g, GK_CAR, CAR_RST_X_CLR, CAR_X_GPU);\n\thold(g, 0);\n\tgk_say',
     '\thold(g, 0);\n\tgk_say'),
    ('the queues of the power chip\'s bus are left full after an error', 'power.c', 'if (e)\t\t\t\t\t/* leave empty', 'if (0)\t\t\t\t\t/* leave empty'),
    ('an error of the graphics unit is taken for a finished job', 'gr.c', '\tif (bad) {\n\t\tif (v & gr_intr_fecs', '\tif (0) {\n\t\tif (v & gr_intr_fecs'),
    ('a fault of the MMU goes unnoticed', 'fifo.c', 'bad = (v & fatal) != 0;', 'bad = (v & fatal) == ~0u;'),
    ('the last line of a copy is missing', 'copy.c', 'count = (u32)bytes;\n\t\t\t\tn += lines(w + n, to, from, count, count, count, 1,',
     'count = (u32)bytes;\n\t\t\t\tn += lines(w + n, to, from, count, count, count - 1, 1,'),
    ('a fill that the engine cannot do is not noticed', 'start.c', '\t\tif (!wrong)\n\t\t\treturn GK_OK;\n\t\tgk_say(g, "FILN"',
     '\t\tif (wrong < WORDS)\n\t\t\treturn GK_OK;\n\t\tgk_say(g, "FILN"'),
    ('the interrupt line is not opened again', 'irq.c', 'if (!e && g->irq) {', 'if (!e && !g->irq) {'),
    ('the wish to stop is not looked at', 'common.c', 'if (g->os.stop(g->os.context))\n\t\t\treturn GK_STOPPED;\n\t\tgk_wait',
     'if (0)\n\t\t\treturn GK_STOPPED;\n\t\tgk_wait'),
    ('the power chip is spoken to without the lock', 'power.c', 'int bus = g->os.bus(g->os.context, 1);', 'int bus = 1;'),
    ('the lock of the bus is kept', 'power.c', '\te = power_up(g);\n\tg->os.bus(g->os.context, 0);', '\te = power_up(g);'),
    ('a part of a picture begins at the wrong place', 'blit.c', '(s64)src.left << 32) + dx * (x0 - b->dst.left)', '(s64)src.left << 32)'),
    ('a picture smaller than its window writes beside it', 'blit.c', 'x1 = x1 < (int)b->to.width ? x1 : (int)b->to.width;', ''),
    ('the size of the blocks is forgotten', 'blit.c', 'w[n++] = s->blocks;', 'w[n++] = 0;'),
    ('a scaled picture is not smooth', 'blit.c', '? SMOOTH : 0', '? 0 : 0'),
    ('programs may have pictures in the driver\'s memory', 'blit.c', 'bytes <= ((u64)GK_KERNEL_ENTRY << 27) - s->va', '1'),
    ('what the channel had set before stays set', 'blit.c', '\t\tw[n++] = IMM(B_OPERATION, SRCCOPY);\n', ''),
]

# the same for the Windows side: "whole" has to notice it
WINDOWS_DEFECTS = [
    ('the memory of a program is read without a look', 'present.c', '(ULONG_PTR)parts < (ULONG_PTR)MmSystemRangeStart', '0'),
    ('the second buffer of a picture begins at the front again', 'present.c', 'p->MultipassOffset = first + j->Count;', ''),
    ('a picture is taken that nobody knows the layout of', 'present.c', 'if (!info->layout && !info->pitch)', 'if (0)'),
    ('the words of a present are run as a program', 'submit.c', 'w->Bytes = flagged ? 0 : p->DmaBufferSize;', 'w->Bytes = p->DmaBufferSize;'),
    ('the rectangles are not copied before Windows uses their place again', 'submit.c',
     'RtlCopyMemory(w->Present, picture, PRESENT_BYTES(picture->Count));', 'w->Present = (PRESENT_JOB *)picture;'),
    ('lines of 64 bytes instead of 128', 'object.c', '(width * bpp + 127) & ~127u', '(width * bpp + 63) & ~63u'),
    ('the lock of the bus is not given back', 'gk20a.c', '\t\t\tKeSetEvent(Bus, IO_NO_INCREMENT, FALSE);\n', '\t\t\t;\n'),
    ('the clock stays fine', 'gk20a.c', '\tCoarse(x);\n\tLock(x);\n\tMakeBus();', '\tLock(x);\n\tMakeBus();'),
    ('the lock of the GPU is not given back when a picture is too late', 'gk20a.c',
     '\tbegan = Time(a);\n\te = x->G.graphics', '\tLock(x);\n\tbegan = Time(a);\n\te = x->G.graphics'),
    ('Windows never learns that this adapter stands beside another', 'query.c', 'c.HybridDiscrete = ', 'c.PresentationCaps.NoScreenToScreenBlt = '),
]


def program(name, *args):
    done = subprocess.run([sys.executable, '-B', str(HERE / name), *args, '--json'], capture_output=True, text=True, timeout=400)
    if done.returncode:
        raise SystemExit(f'FAIL: {name}: {(done.stdout + done.stderr)[-3000:]}')
    return json.JSONDecoder().raw_decode(done.stdout)[0]       # an "OK" may stand behind it


def model(*args):
    parts = program('host.py', *args)
    return dict(checks=sum(p['checks'] for p in parts), not_true=sum(p['not_true'] for p in parts),
                parts={p['part']: [p['checks'], *p['lines']] for p in parts})


def defect(item):
    what, name, old, new = item
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-defect-') as tmp:
        tree = Path(tmp) / 'tree'
        for folder in ('hw', 'model', 'test', 'reference'):
            shutil.copytree(TOP / folder, tree / folder)
        text = (tree / 'hw' / name).read_text()
        if text.count(old) != 1:
            raise SystemExit(f'FAIL: "{what}": the place in {name} is there {text.count(old)} times')
        (tree / 'hw' / name).write_text(text.replace(old, new))
        exe = host.compile_to(Path(tmp), tree)
        for part in ((['p'], ['b']) if name == 'blit.c' else (['w'], ['o'], ['b'], ['s'], ['2'])):
            try:
                r = host.run(exe, part, timeout=60)
            except subprocess.TimeoutExpired:
                return dict(noticed_by=part[0], how='it never ends')
            if not host.good(r):
                return dict(noticed_by=part[0], how=f'{r["not_true"]} of {r["checks"]} checks not true' if r['not_true'] > 0 else
                            f'{r["unexpected"]} unexpected' if r['unexpected'] > 0 else 'it does not come to the end')
    raise SystemExit(f'FAIL: nobody notices: {what}')


def timed(what, item):
    began = time.monotonic()
    return what(item), time.monotonic() - began


def windows_defect(item):
    what, name, old, new = item
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-defect-') as tmp:
        place = Path(tmp) / 'triad-r7'
        tree = place / TOP.name
        for folder in ('km', 'hw', 'model', 'test', 'reference', 'include'):
            shutil.copytree(TOP / folder, tree / folder)
        for h in build.HEADERS:                                 # the stock headers lie in the folders beside this one
            if h.startswith('..'):
                (place / Path(h).parts[1]).symlink_to(TOP.parent / Path(h).parts[1])
        text = (tree / 'km' / name).read_text()
        if text.count(old) != 1:
            raise SystemExit(f'FAIL: "{what}": the place in {name} is there {text.count(old)} times')
        (tree / 'km' / name).write_text(text.replace(old, new))
        code = (f'import sys; sys.path[:0] = [{str(HERE)!r}, {str(TOP)!r}]; import json; from pathlib import Path; import build, whole; '
                f'build.HERE = Path({str(tree)!r}); w = Path({tmp!r}); build.driver(w, w, "mochagpu"); whole.compile_all(w); '
                f'print(json.dumps(whole.run(w, w / "mochagpu.sys", False)))')
        try:
            done = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, timeout=150)
        except subprocess.TimeoutExpired:
            return dict(noticed_by='whole', how='it never ends')
        if done.returncode:
            raise SystemExit(f'FAIL: "{what}": {done.stderr[-2000:]}')
        r = json.loads(done.stdout)
        if whole.good(r):
            raise SystemExit(f'FAIL: nobody notices: {what}')
        return dict(noticed_by='whole', how=(r['failed'] or [r['problem'] or r['trouble']])[0][:160])


def warnings():
    base = ['-std=gnu11', '-O1', '-Wall', '-Wextra', '-Wconversion', '-Wno-sign-conversion', '-Wno-unused-function', '-Werror',
            *('-I' + h for h in build.HEADERS)]
    files = sorted((TOP / 'hw').glob('*.c'))
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-gpu-warnings-') as tmp:
        for flags in ([], ['--target=thumbv7-pc-windows-msvc']):
            for f in files:
                build.tool('clang-18', *base, *flags, '-c', f.relative_to(TOP), '-o', Path(tmp) / 'x.obj', cwd=TOP)
    return dict(files=len(files), compiled_for=['this computer', 'ARM'])


def the_whole(folder):
    """The finished driver, and whether ../test/record.py can read what it leaves in the registry."""
    import record
    runs = program('whole.py', str(folder))
    if not all(map(whole.good, runs)):
        raise SystemExit('FAIL: whole.py')
    kept = {n: bytes.fromhex(v) if isinstance(v, str) else v for n, v in runs[0]['record'].items()}
    kept['Stage'] = kept['Stage'].decode('utf-16le').rstrip('\0')
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        record.show(kept)
    for words in ('pictures copied to windows', 'line 189 / 190', 'present', 'last stage'):
        if words not in said.getvalue():
            raise SystemExit(f'FAIL: record.py does not say "{words}"')
    return dict(checks=sum(r['checks'] for r in runs), runs=[{k: v for k, v in r.items() if k != 'record'} for r in runs])


def imports(folder):
    import pefile
    import run as lab
    wanted = {f.name: build.imports_of(f) for f in sorted([*folder.glob('*.sys'), *folder.glob('*.exe')])}
    if not {'mochagpu.sys', 'gputest.exe'} <= wanted.keys():
        raise SystemExit(f'FAIL: no driver in {folder}')
    names = sorted({d for w in wanted.values() for d in w})
    result = {}
    for windows, (image, index) in WINDOWS.items():
        for name in names:
            data = lab.run('wimlib-imagex', 'extract', lab.MEDIA / 'sources' / image, index, f'/Windows/System32/{name}',
                           '--to-stdout').stdout
            pe = pefile.PE(data=data, fast_load=True)
            pe.parse_data_directories(directories=[0])
            have = {e.name.decode() for e in pe.DIRECTORY_ENTRY_EXPORT.symbols if e.name}
            for f, w in wanted.items():
                missing = [x for x in w.get(name, []) if x not in have]
                if missing:
                    raise SystemExit(f'FAIL: {f}: {windows} has no {name}!{missing}')
        result[windows] = {f: sum(map(len, w.values())) for f, w in wanted.items()}
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('folder', type=Path, nargs='?', default=build.OUT)
    ap.add_argument('--write', action='store_true')
    args = ap.parse_args()
    began = time.monotonic()
    results = {}
    with ThreadPoolExecutor(8) as pool:
        todo = {'whole': pool.submit(the_whole, args.folder.resolve()), 'board': pool.submit(program, 'board.py'), 'stock': pool.submit(program, 'stock.py'), 'model': pool.submit(model),
                'memory': pool.submit(model, '--sanitize'), 'warnings': pool.submit(warnings),
                'imports': pool.submit(imports, args.folder.resolve())}
        defects = {d[0]: pool.submit(timed, defect, d) for d in DEFECTS}
        defects.update({d[0]: pool.submit(timed, windows_defect, d) for d in WINDOWS_DEFECTS})
        for name, job in todo.items():
            results[name] = job.result()
            print(f'{name}: OK', results[name].get('checks', ''), flush=True)
        results['defects'], unnoticed = {}, []
        for what, job in defects.items():
            try:
                r, took = job.result()
            except (Exception, SystemExit) as e:                # all of them are worth knowing
                unnoticed.append(what)
                print(e, flush=True)
                continue
            results['defects'][what] = r
            print(f'defect "{what}": noticed, part {r["noticed_by"]}, {r["how"]} ({took:.0f} s)', flush=True)
    if unnoticed:
        raise SystemExit(f'FAIL: {len(unnoticed)} defects')
    if args.write:
        (TOP / 'checks.json').write_text(json.dumps(dict(
            label='离线', what='checks on the computer; nothing of this is about the real chip', driver=build.sha(
                (args.folder / 'mochagpu.sys').read_bytes()), latch=f'{build.number():#010x}', results=results,
            scripts_sha256={f.name: build.sha(f.read_bytes()) for f in sorted(HERE.iterdir()) if f.is_file()}), indent=1,
            ensure_ascii=False) + '\n')
    print(f'OK, {time.monotonic() - began:.0f} s')


if __name__ == '__main__':
    main()
