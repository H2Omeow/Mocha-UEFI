#!/usr/bin/env python3
"""app.ico from the program's own drawing: shot.exe N 2N 99 FILE paints the icon on black and on white; both together give the
transparency. Usage: icon.py IN.bmp OUT.ico"""
import io, struct, sys
from PIL import Image

both = Image.open(sys.argv[1]).convert('RGB')
n = both.width
on_black, on_white = both.crop((0, 0, n, n)).load(), both.crop((0, n, n, 2 * n)).load()
icon = Image.new('RGBA', (n, n))
to = icon.load()
for y in range(n):
    for x in range(n):
        b, w = on_black[x, y], on_white[x, y]
        a = 255 - max(0, min(255, round(sum(w[i] - b[i] for i in range(3)) / 3)))
        to[x, y] = tuple(min(255, round(c * 255 / a)) for c in b) + (a,) if a else (0, 0, 0, 0)
sizes, blobs = [16, 20, 24, 32, 40, 48, 64, 128, 256], []
for s in sizes:
    small = icon.convert('RGBa').resize((s, s), Image.LANCZOS).convert('RGBA')
    if s == 256:                                                # PNG only for the large one: every Windows reads that
        f = io.BytesIO(); small.save(f, 'PNG', optimize=True); blobs.append(f.getvalue()); continue
    px = small.load()
    rows = b''.join(bytes((px[x, y][2], px[x, y][1], px[x, y][0], px[x, y][3])) for y in range(s - 1, -1, -1) for x in range(s))
    mask = b''.join(b'\0' * ((s + 31) // 32 * 4) for _ in range(s))
    blobs.append(struct.pack('<IiiHHIIiiII', 40, s, 2 * s, 1, 32, 0, len(rows) + len(mask), 0, 0, 0, 0) + rows + mask)
at = 6 + 16 * len(sizes)
head = struct.pack('<HHH', 0, 1, len(sizes))
for s, b in zip(sizes, blobs):
    head += struct.pack('<BBBBHHII', s & 255, s & 255, 0, 0, 1, 32, len(b), at)
    at += len(b)
open(sys.argv[2], 'wb').write(head + b''.join(blobs))
