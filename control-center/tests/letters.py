#!/usr/bin/python3 -B
"""Prints every letter that the pages can draw, for letters.exe (outlines for host.c)."""
import re
from pathlib import Path
here = Path(__file__).resolve().parent
text = ''.join((here / p).read_text() for p in ('../src/ui.c', '../src/act.c', '../src/data.c', '../src/model.h', 'numbers.h'))
found = {c for s in re.findall(r'L"((?:[^"\\]|\\.)*)"', text) for c in s} | {chr(i) for i in range(33, 127)}
print(''.join(sorted(c for c in found if ord(c) > 32 and c not in '"\\')))
