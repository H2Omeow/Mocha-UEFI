#!/usr/bin/python3 -B
"""Does the driver do what it should, as far as this computer can tell? Host only: no tablet, no card, no virtual machine. The
finished ARM file runs, function by function, in the small Windows of world.py.

  scenes     everything that Windows may do with it, and what the panel has to show then (scenes.py)
  compare    the same questions and pictures for Microsoft's BasicDisplay.sys 15035 and for this driver (compare.py)
  kernel     that the kernel of 15035 keeps a driver whose own service has no device, if it asks for it (kernel.py)
  imports    that Windows has every function that the driver imports
  defects    the driver with one thing wrong, once for each of DEFECTS: the scene that is named has to notice it

check.py [FOLDER]     the files in FOLDER (build.py --out), normally those of build.py --write; one or two minutes
check.py --write      stores the results in ../checks.json too
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TOP = HERE.parent
sys.path[:0] = [str(TOP), str(HERE), str(TOP.parent / 'qemu-halext-timer')]
import build                                                    # noqa: E402
import compare                                                  # noqa: E402
import kernel                                                   # noqa: E402
import scenes                                                   # noqa: E402

SYSTEM = {'BasicDisplay.sys': 'drivers/', 'ntoskrnl.exe': '', 'hal.dll': ''}     # of the Windows on the card, from its image

# what is wrong, file, what stands there, what stands there instead, the scene that has to notice it
DEFECTS = [
    ('the driver does not ask the kernel to stay', 'driver.c',
     '\t\t\tIoRegisterDriverReinitialization(driver, Later, NULL);\t/* the last step: it cannot be taken back */\n', '', 'start'),
    ('it is unloaded without a device, and the latch stays open', 'driver.c',
     '\t\tMdmStage(L"Unload", STATUS_PLUGPLAY_NO_DEVICE);\n\t\tMdmLatchClose();\n', '', 'no device'),
    ('dxgkrnl does not get the private interface', 'driver.c', '\td.DxgkDdiQueryInterface = QueryInterface;\n', '', 'start'),
    ('another build of Windows is not refused', 'driver.c', ' || version.dwBuildNumber != WINDOWS_BUILD', '', 'refusals'),
    ('the frame buffer stays mapped', 'driver.c', '\tif (frame)\n\t\tMmUnmapIoSpace(frame, SCREEN_BYTES);\n', '', 'start'),
    ('it goes on to draw when another driver has the screen', 'driver.c', '\ts->Mode = 0;\n\ts->Active = FALSE;\n', '\ts->Mode = 0;\n',
     'handover'),
    ('the small size is gone after the sleep', 'driver.c', '\t\tif (s->Mode)\n\t\t\tstatus = MdmPanelSwitch(s->Mode, TRUE);\n', '',
     'hidden'),
    ('the clock of the controller is not looked at', 'panel.c', '\tif (NT_SUCCESS(status))\n\t\tstatus = Alive();\n', '', 'refusals'),
    ('the power state is looked for in the real-time clock', 'panel.c', '((0x400 + 0x038) / 4)', '(0x038 / 4)', 'start'),
    ('the start address of the window is not looked at', 'panel.c', 'if (f->BootInfo ? f->Start != (ULONG)f->Base',
     'if (f->BootInfo ? 0', 'refusals'),
    ('the filter is not loaded', 'panel.c', 'if (m->Smooth && !Table)', 'if (0)', 'size 600x800'),
    ('the enlarging reaches past the picture', 'panel.c', 'return ((from - 1) << 12) / (to - 1);', 'return (from << 12) / to + 1;',
     'size 600x800'),
    ('rectangles are not cut to the picture', 'draw.c', 'right = Clip(wanted->right, 0, sw)', 'right = wanted->right', 'size 600x800'),
    ('a quarter turn the wrong way round', 'draw.c', '(h - 1 - x - i) * PITCH + y * 4', '(x + i) * PITCH + y * 4', 'size 600x800'),
    ('a picture that broke off is not made up for', 'draw.c', 's->Whole = faults != 0;', 's->Whole = FALSE;', 'faults'),
    ('the crash screen keeps the small size', 'draw.c', '\tMdmPanelSwitch(0, FALSE);\n\ts->Mode = 0;\n', '\ts->Mode = 0;\n', 'crash'),
    ('the old picture stays when the size changes', 'vidpn.c', '\t} else if (NT_SUCCESS(status)) {\n\t\tMdmBlack(s);\n',
     '\t} else if (NT_SUCCESS(status)) {\n', 'refused networks'),
    ('it does not go back after a failed switch', 'vidpn.c', '\t\t\t\tMdmPanelSwitch(0, TRUE);\n', '', 'stuck'),
    ('the card does not hear of a new size', 'vidpn.c', '\t\tMdmWatchMode(mode);', '\t\t(void)mode;', 'one size'),
    ('the desktop cannot be turned', 'vidpn.c', '\t\tc->RotationSupport.Offset0 = 1;\n', '', 'start'),
    ('a small size could be shown without enlarging', 'vidpn.c', 'c->ScalingSupport.Identity = !ends.SourceSet || !ends.Source;',
     'c->ScalingSupport.Identity = 1;', 'size 600x800'),
    ('an end without a picture counts as a good one', 'watch.c', '\t\t\tif (s->Counts[N_PRESENTS]) {\n\t\t\t\tchange = Latch.Open',
     '\t\t\tif (1) {\n\t\t\t\tchange = Latch.Open', 'wrong picture'),
    ('a build that never worked is tried again', 'watch.c', 'if (l->Open && !l->Proven) {', 'if (0) {', 'first time'),
    ('a size that made trouble stays in the list', 'watch.c', '\t\tl->Blocked |= 1u << l->Mode;\n', '', 'one size'),
    ('the shutdown does not wait for the card', 'watch.c', '== RUNNING) {\n\t\tAsk(3000);', '== RUNNING) {\n\t\tKeSetEvent(&Watch.Wake, 0, FALSE);',
     'endings'),
]


def defect(what, name, old, new, scene, objects):
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-display-defect-') as tmp:
        tree, work = Path(tmp) / 'tree', Path(tmp) / 'work'
        shutil.copytree(TOP / 'km', tree / 'km')
        shutil.copytree(objects, work)
        text = (tree / 'km' / name).read_text()
        build.need(text.count(old) == 1, f'"{what}": the place in {name} is there {text.count(old)} times')
        (tree / 'km' / name).write_text(text.replace(old, new))
        build.compile_to(work, tree, name)
        build.link(work, tree)
        try:
            scenes.play(scene, tree / (build.NAME + '.sys'))
        except (scenes.Wrong, LookupError) as e:
            return dict(noticed_by=scene, how=str(e)[:160])
    raise SystemExit(f'FAIL: "{what}" goes unnoticed in "{scene}"')


def system(folder):
    """The files of the installed Windows that are needed here."""
    import run as lab
    for name, where in SYSTEM.items():
        data = lab.run('wimlib-imagex', 'extract', lab.MEDIA / 'sources/install.wim', '1', f'/Windows/System32/{where}{name}',
                       '--to-stdout').stdout
        (folder / name).write_bytes(data)


def imports(driver, folder):
    import pefile
    wanted = build.describe(driver)['imports']
    for name, functions in wanted.items():
        pe = pefile.PE(str(folder / name), fast_load=True)
        pe.parse_data_directories(directories=[0])
        have = {e.name.decode() for e in pe.DIRECTORY_ENTRY_EXPORT.symbols if e.name}
        build.need(have >= set(functions), f'no {sorted(set(functions) - have)} in {name}')
    return {name: len(f) for name, f in wanted.items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('folder', type=Path, nargs='?', default=build.OUT)
    ap.add_argument('--write', action='store_true')
    args = ap.parse_args()
    driver, began, results, wrong = args.folder.resolve() / (build.NAME + '.sys'), time.monotonic(), {}, []
    os.nice(5)
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-display-check-') as tmp:
        folder, objects = Path(tmp), Path(tmp) / 'objects'
        objects.mkdir()
        system(folder)
        build.compile_to(objects)
        build.link(objects, folder)
        build.need((folder / driver.name).read_bytes() == driver.read_bytes(), f'{driver} is not what the sources make')
        results['imports'] = imports(driver, folder)
        results['kernel'] = kernel.check(folder / 'ntoskrnl.exe')
        print('kernel', json.dumps(results['kernel']['driver']), flush=True)
        with ProcessPoolExecutor(6, get_context('fork')) as pool:
            jobs = {f'scene {n}': pool.submit(scenes.play, n, driver) for n in scenes.PARTS}
            jobs['stock'] = pool.submit(compare.answers, 'stock', folder / 'BasicDisplay.sys')
            jobs['ours'] = pool.submit(compare.answers, 'ours', driver)
            jobs.update({f'defect {d[0]}': pool.submit(defect, *d, objects) for d in DEFECTS})
            for name, job in jobs.items():
                try:
                    results[name] = job.result()
                    print(name, '' if name in ('stock', 'ours') else json.dumps(results[name], ensure_ascii=False), flush=True)
                except (SystemExit, Exception) as e:            # all of them, not only the first one
                    wrong.append(f'{name}: {type(e).__name__} {e}')
                    print('FAIL:', wrong[-1], flush=True)
    if 'stock' in results and 'ours' in results:
        try:
            results['compare'] = compare.compare(results.pop('stock'), results.pop('ours'))
            print('compare', json.dumps(results['compare']))
        except scenes.Wrong as e:
            wrong.append(f'compare: {e}')
    if wrong:
        raise SystemExit('\n'.join(['', f'FAIL: {len(wrong)} of {len(jobs) + 1}', *wrong]))
    if args.write:
        (TOP / 'checks.json').write_text(json.dumps(dict(
            label='离线', what='checks on the computer; nothing of this is about the real screen',
            driver=build.sha(driver.read_bytes()), latch=f'{build.number():#010x}', results=results,
            scripts_sha256={f.name: build.sha(f.read_bytes()) for f in sorted(HERE.iterdir()) if f.is_file()}), indent=1,
            ensure_ascii=False) + '\n')
    print(f'OK, {len(jobs)} parts, {time.monotonic() - began:.0f} s')


if __name__ == '__main__':
    main()
