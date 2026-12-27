#!/usr/bin/python3 -B
"""What the WLAN driver MochaWlan.sys wrote down about its last runs. Read-only. ../wifi-connect/trail.py, which this uses, tells how to call it:

  trail.py --device /dev/sdX | --copy FOLDER | --record FILE   [--run N] [--full]

New here: the registers of a chip that did not start, and the commands that end a search or switch the radio while the firmware runs on.
"""
import importlib.util
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('wifi_connect_trail', HERE.parent / 'wifi-connect/trail.py')
before = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(before)

before.COMMAND.update({2: '开射频', 3: '关射频', 50: '停止搜索'})
_tell = before.tell


def functions(v):
    return '、'.join(f'功能 {n}' for n in range(1, 8) if v >> n & 1) or '没有'


def tell(row):
    _, kind, _, step, values, unread = row
    if kind != 21: return _tell(row)
    names = (('要求打开的', functions), ('已经就绪的', functions), ('时钟寄存器', '{:#04x}'.format), ('睡眠寄存器', '{:#04x}'.format))
    parts = [f'{name}: ' + ('读不到' if unread >> i & 1 else show(values >> 8 * i & 255)) for i, (name, show) in enumerate(names)]
    return f'芯片没启动成，停在第 {step} 步（{before.STEP.get(step, "?")}），当时读到 ' + '，'.join(parts), True


before.tell = tell                      # its show() and main() look the name up when they run
parse, attempts, show, main = before.parse, before.attempts, before.show, before.main

if __name__ == '__main__':
    main()
