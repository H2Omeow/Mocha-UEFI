#!/usr/bin/python3
"""给虚拟机测试用：从本机的开源中文字体取出第一个字面，改名为“微软雅黑”，只放进一次性的虚拟机，不要分发。
精简系统里没有中文字体，不这样做中文全是方框。用法：zhfont.py 输出.ttf [字体.ttc]"""
import struct
import sys

src = sys.argv[2] if len(sys.argv) > 2 else '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc'
d = open(src, 'rb').read()
off = struct.unpack('>I', d[12:16])[0] if d[:4] == b'ttcf' else 0
n = struct.unpack('>H', d[off + 4:off + 6])[0]
tabs = {}
for k in range(n):
    tag, _, o, size = struct.unpack('>4sIII', d[off + 12 + 16 * k:off + 28 + 16 * k])
    tabs[tag] = d[o:o + size]
names = []
for lang, face in ((0x409, 'Microsoft YaHei'), (0x804, '微软雅黑')):
    for nid, text in ((1, face), (2, 'Regular'), (3, face + ' test'), (4, face), (5, 'Version 1'), (6, 'MicrosoftYaHei')):
        names.append((3, 1, lang, nid, text.encode('utf-16-be')))
rec, pool = b'', b''
for p, e, lang, nid, text in names:
    rec += struct.pack('>6H', p, e, lang, nid, len(text), len(pool))
    pool += text
tabs[b'name'] = struct.pack('>3H', 0, len(names), 6 + len(rec)) + rec + pool


def csum(b):
    b += b'\0' * (-len(b) % 4)
    return sum(struct.unpack(f'>{len(b) // 4}I', b)) & 0xffffffff


head = bytearray(tabs[b'head'])
head[8:12] = bytes(4)
tabs[b'head'] = bytes(head)
top = 1
while top * 2 <= len(tabs):
    top *= 2
out = struct.pack('>4sHHHH', b'\0\1\0\0', len(tabs), top * 16, top.bit_length() - 1, (len(tabs) - top) * 16)
body, pos = b'', 12 + 16 * len(tabs)
for tag in sorted(tabs):
    b = tabs[tag]
    out += struct.pack('>4sIII', tag, csum(b), pos + len(body), len(b))
    if tag == b'head':
        at = pos + len(body)
    body += b + b'\0' * (-len(b) % 4)
f = bytearray(out + body)
f[at + 8:at + 12] = struct.pack('>I', (0xB1B0AFBA - csum(bytes(f))) & 0xffffffff)
open(sys.argv[1], 'wb').write(f)
