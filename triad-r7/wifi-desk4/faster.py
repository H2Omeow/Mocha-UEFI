"""The older builds' checks in less time, imported by build.py. No check is left out or changed.

The chain below ../cpu-freq-1020-2 replays the CPU publisher four times with 27 scenarios each, one after the other,
and disassembles the same files again and again. The scenarios do not depend on each other: here they run in forked
processes, and what the recorders around Session.published() must see is shown to them again in this process, in
the old order. Every result still goes through the same comparisons with the older receipts.
"""
import collections
import functools
import hashlib
import json
import os
import pickle
import sys
from pathlib import Path
from types import MethodType, SimpleNamespace

PAGE = 4096


class Side:
    """Call functions in forked processes. No threads, nothing to pickle but the results."""

    def __init__(self, folder, name, tasks, workers):
        self.name, self.count, self.running = name, len(tasks), []
        sys.stdout.flush()
        sys.stderr.flush()
        for w in range(min(workers, len(tasks))):
            path = Path(folder) / f'{name}-{w}.pickle'
            pid = os.fork()
            if pid:
                self.running.append((pid, path))
                continue
            code = 1
            try:
                out = {}
                for i in range(w, len(tasks), workers):
                    try:
                        out[i] = True, tasks[i]()
                    except BaseException as error:              # reported by the parent
                        out[i] = False, f'{type(error).__name__}: {error}'
                path.write_bytes(pickle.dumps(out))
                sys.stdout.flush()
                sys.stderr.flush()
                code = 0
            finally:
                os._exit(code)

    def results(self):
        merged = {}
        ended = [(os.waitpid(pid, 0)[1], path) for pid, path in self.running]
        self.running = []
        for status, path in ended:
            if status:
                raise RuntimeError(f'{self.name}: a process ended with status {status}')
            merged.update(pickle.loads(path.read_bytes()))
            path.unlink()
        if sorted(merged) != list(range(self.count)):
            raise RuntimeError(f'{self.name}: results missing')
        bad = [merged[i][1] for i in sorted(merged) if not merged[i][0]]
        if bad:
            raise RuntimeError(f'{self.name}: ' + ' | '.join(bad))
        return [merged[i][1] for i in range(self.count)]

    def stop(self):
        for pid, _ in self.running:
            try:
                os.kill(pid, 9)
                os.waitpid(pid, 0)
            except (ProcessLookupError, ChildProcessError):
                pass
        self.running = []


def remembered(function, keep=4):
    """function(path) once for the same bytes; the last few results are kept."""
    kept = collections.OrderedDict()

    @functools.wraps(function)
    def inner(path):
        key = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        if key in kept:
            kept.move_to_end(key)
        else:
            kept[key] = function(path)
            while len(kept) > keep:
                kept.popitem(last=False)
        return dict(kept[key])
    return inner


class Shot:
    """A published page as Session.published() and the recorders around it read it."""

    def __init__(self, session, linked, table, page, parking):
        self.sdt = MethodType(session.sdt, self)
        self.L, self.table, self.page, self.world = linked, table, page, SimpleNamespace(base=parking)
        self.m = self.vm = self

    def mem_read(self, address, size):
        off = address - self.table
        if not 0 <= off <= off + size <= PAGE:
            raise RuntimeError(f'read outside the published page: {address:#x}')
        return self.page[off:off + size]

    def get(self, address):
        return int.from_bytes(self.mem_read(address, 4), 'little')


def side_by_side(replay, folder, workers):
    """A stand-in for replay.iram_case(): the first call of a replay runs all its cases, the rest hand them out."""
    one, state = replay.iram_case, {'for': None}

    def run(R, linked, sc, S, p, row):
        shots, published = [], R.Session.published

        def recorder(self):
            cpus = published(self)
            shots.append((self.table, bytes(self.m.mem_read(self.table, PAGE)), self.world.base))
            return cpus
        R.Session.published = recorder
        try:
            return one(R, linked, sc, S, p, row), shots
        finally:
            R.Session.published = published

    def case(R, linked, sc, S, p, row):
        if state['for'] is not linked:
            todo = [*zip(R.SCENARIOS, replay.BASE_ROWS), *((x, x['row']) for x in replay.extra_scenarios(R))]
            tasks = [functools.partial(run, R, linked, x, S, p, y) for x, y in todo]
            state.update({'for': linked, 'todo': todo, 'done': Side(folder, 'replay', tasks, workers).results(), 'next': 0})
        i = state['next']
        state['next'] = i + 1
        want, want_row = state['todo'][i]
        if json.dumps([sc, row], default=str) != json.dumps([want, want_row], default=str):
            raise RuntimeError(f"scenario order: {sc['name']}, expected {want['name']}")
        result, shots = state['done'][i]
        for table, page, parking in shots:
            R.Session.published(Shot(R.Session, linked, table, page, parking))
        return result
    return case
