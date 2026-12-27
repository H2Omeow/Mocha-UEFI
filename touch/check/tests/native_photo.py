#!/usr/bin/python3
"""Check whether each diagnostic row reached the native WinPE framebuffer in a captured PNG."""
import argparse
import json
from pathlib import Path
from PIL import Image

BACKGROUND = (19, 33, 42)
TEXT = (228, 237, 241)
ACCENT = (111, 226, 196)
MUTED = (175, 193, 201)
ROWS = ('title', 'gestures', 'firmware', 'probe', 'EFI', 'PnP', 'driver', 'MTCH',
        'samples', 'VHF', 'raw HID', 'PT_TOUCH', 'excluded', 'model notice')


R6_ROWS = (*ROWS[:3], 'I2C boot', 'Before', 'After', *ROWS[3:-1], 'gesture instructions')
LAYOUTS = {'r4': ROWS, 'r6': R6_ROWS, 'r6-missing-mtib': tuple(row for row in R6_ROWS if row not in ('Before', 'After'))}


def visible_rows(path, layout='r4'):
    with Image.open(path) as source:
        image = source.convert('RGB')
    width, height = image.size
    # The maximized 15035 shell has a nonclient title bar above the uniform client area.
    # Sample the left edge, outside the text and the panel fixture's drag trace.
    top = next((y for y in range(height // 4) if image.getpixel((2, y)) == BACKGROUND), None)
    if top is None:
        return []
    scale = max(11, min(width // 49, (height - top) // (26 if layout == 'r4' else 28), 38))
    y = top + scale
    seen = []
    muted = {'raw HID', 'PT_TOUCH', 'excluded', 'model notice', 'gesture instructions'}
    for i, name in enumerate(LAYOUTS[layout]):
        step = scale * 2 if i == 0 else scale * 3 // 2
        color = ACCENT if i == 1 else MUTED if name in muted else TEXT
        # Check the leading text in its own row and palette; the colored trace cannot
        # masquerade as raw reports/pointer/exclusions in the low-contrast lower rows.
        band = image.crop((scale, y, width // 3, y + step))
        colors = {value: count for count, value in band.getcolors(band.width * band.height)}
        if colors.get(color, 0) >= scale * 3:
            seen.append(name)
        y += step
    return seen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--layout', choices=LAYOUTS, default='r4')
    parser.add_argument('frames', nargs='+', type=Path, help='native full-screen Mocha PNG captures')
    args = parser.parse_args()
    results = []
    expected = LAYOUTS[args.layout]
    for path in args.frames:
        seen = visible_rows(path, args.layout)
        results.append({'frame': str(path), 'rows': len(seen), 'missing': [name for name in expected if name not in seen]})
    print(json.dumps(results, indent=2))
    return 0 if all(row['rows'] == len(expected) for row in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
