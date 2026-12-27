#!/usr/bin/python3 -B
"""What the WLAN driver MochaWlan.sys wrote down about its last runs. Read-only. ../wifi-connect/trail.py, which this uses, tells how to call it:

  trail.py --device /dev/sdX | --copy FOLDER | --record FILE   [--run N] [--full]

New here: how often a search heard the chosen router and how weak at worst, and the signal while connected (first value and steps of 10 dB).
"""
import importlib.util
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('wifi_connect_2_trail', HERE.parent / 'wifi-connect-2/trail.py')
newer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(newer)
before = newer.before
before.COMMAND[127] = '问信号'
_tell = newer.tell


def tell(row):
    _, kind, _, a, b, c = row
    if kind == 22:
        return f'这次搜索听到它 {a} 次，最弱 {before.signed(b)} dBm；用的值是在' + ('它自己的频道上' if c else '旁边的频道上') + '量的', True
    if kind == 23:
        return ('刚连上，用搜索时的信号' if c else '现在的信号') + f' {before.signed(a)} dBm，告诉 Windows {b}（满分 100）', True
    return _tell(row)


before.tell = tell                      # its show() and main() look the name up when they run
parse, attempts, show, main = before.parse, before.attempts, before.show, before.main

if __name__ == '__main__':
    main()
