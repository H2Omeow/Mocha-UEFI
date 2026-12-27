"""Add one Details key to a private copy of the archived v2 launcher sources."""
import hashlib
import importlib.util
from pathlib import Path
import shutil

HERE = Path(__file__).resolve().parent
V2 = HERE.parent / 'audio-host-path-console'


def checked(path, pin):
    if path.resolve(strict=True) != path or hashlib.sha256(path.read_bytes()).hexdigest() != pin:
        raise ValueError('Changed frozen source: ' + str(path))
    return path


checked(V2 / 'menu.h', '2c89acc27d3675ac1a251c5babf194f9af2a8e0a8f500f7ac894d2a51510b4b0')
spec = importlib.util.spec_from_file_location('state_frozen_v2', checked(V2 / 'overlay.py',
    '2b8be0c1fa118ba8bd95b895f0edeac44435fc5f6a569d0a9dc34fbe910a3460'))
frozen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(frozen)
once = frozen.once


def add_reader(media):
    # Called only on the private tree returned by the pinned v2 staging function.
    stage = media.parent / HERE.name
    stage.mkdir()
    shutil.copyfile(HERE / 'menu.h', stage / 'menu.h')
    path = media / 'triad.c'
    original = path.read_text()
    include = '#include "../audio-host-path-field/menu.h"'
    text = once(original, include, include + '\n#include "../audio-state-field/menu.h"')
    text = once(text, '6 trial reports  9 Host path', '6 trial reports  8 Audio state origin  9 Host path')
    text = once(text, " case '9':hp_field_run();break;", " case '8':state_field_run();break;\n case '9':hp_field_run();break;")
    startup = 'void mainCRTStartup(void)'
    if original.split(startup)[1] != text.split(startup)[1]:
        raise ValueError('Startup or main dispatch changed')
    path.write_text(text)

    # The existing file picker validates names both when enumerating and when
    # opening them. Only make a committed report visible through either path.
    path = media.parent / 'audio-refresh/log-ui/data.h'
    text = once(path.read_text(), 'static unsigned hp_committed;',
                'static unsigned hp_committed;\nstatic unsigned state_committed;')
    gate = '    if (lu_prefix_eq(s,n,L"aupath.txt")'
    text = once(text, gate, '    if (lu_prefix_eq(s,n,L"austate.txt") && '
                '!__atomic_load_n(&state_committed,__ATOMIC_ACQUIRE)) return FALSE;\n' + gate)
    path.write_text(text)
    return media


def stage(root):
    return add_reader(frozen.stage(root))
