#!/usr/bin/python3 -B
"""Plays the scenarios with a driver file, several at once, each in a process of its own.

play.py FOLDER [WORDS…]     FOLDER has SdhciEmmc.sys; only scenarios with all of these words in their name"""
import multiprocessing
from pathlib import Path
import sys
import time
import traceback

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import machine
import scenarios
import test_core
from small_windows import Windows


def one(function, arguments, pipe):
    try: said = function(*arguments); pipe.send((True, said or ''))
    except BaseException as e: pipe.send((False, f'{type(e).__name__}: {e}' if not isinstance(e, AssertionError) else str(e) + ('' if str(e) else traceback.format_exc()[-600:])))


def run(jobs, workers=5, limit=40, tell=lambda *a: None):
    """jobs: a name, a function and its arguments. Gives name → (whether it went as it has to, what it said, seconds)."""
    fork = multiprocessing.get_context('fork'); waiting, running, results = list(jobs), {}, {}
    while waiting or running:
        while waiting and len(running) < workers:
            name, function, arguments = waiting.pop(0); mine, its = fork.Pipe(False); p = fork.Process(target=one, args=(function, arguments, its)); p.start(); its.close(); running[name] = p, mine, time.time()
        for name, (p, pipe, since) in list(running.items()):
            if pipe.poll():
                try: answer = pipe.recv()
                except EOFError: p.join(); answer = False, f'ended without a word, {p.exitcode}'
            elif time.time() - since > limit: p.kill(); answer = False, f'not over after {limit} seconds'
            else: continue
            p.join(); pipe.close(); del running[name]; results[name] = *answer, round(time.time() - since, 1); tell(name, *results[name])
        time.sleep(.02)
    return results


def scenario(name, files, prepared):
    """prepared: a list with a Windows that nobody has used. Every process has its own copy of it."""
    f, arguments = scenarios.CASES[name]; return f(lambda content, **k: machine.Machine(files, content, windows=prepared.pop() if prepared else None, **k), **arguments)


def prepare(files): return [Windows(files['ntoskrnl'])]
def pick(words): return [n for n in scenarios.CASES if all(w in n for w in words)]
def line(name, ok, said, seconds): print('ok  ' if ok else 'BAD ', f'{seconds:5}', name, said, flush=True)


if __name__ == '__main__':
    build = scenarios.notes.module('mocha_emmc_1_build', HERE.parent / 'build.py'); files = machine.files_of(build.card.target_file, (Path(sys.argv[1]) / 'SdhciEmmc.sys').read_bytes()); since, prepared = time.time(), prepare(files)
    r = run([(n, scenario, (n, files, prepared)) for n in pick(sys.argv[2:])], tell=line)
    print(sum(ok for ok, _, _ in r.values()), 'of', len(r), f'in {time.time() - since:.0f} s'); sys.exit(not all(ok for ok, _, _ in r.values()))
