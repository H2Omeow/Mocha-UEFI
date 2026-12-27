"""把几张截图裁剪后拼成一张：sheet.py 输出 x0,y0,x1,y1 每行几张 图…"""
import sys
from PIL import Image
out, box, cols, *f = sys.argv[1:]
a = [Image.open(x).convert('RGB').crop(tuple(map(int, box.split(',')))) for x in f]
w, h = a[0].size; cols = int(cols)
c = Image.new('RGB', ((w + 6) * cols, (h + 6) * -(-len(a) // cols)), 'white')
for k, i in enumerate(a): c.paste(i, (k % cols * (w + 6), k // cols * (h + 6)))
c.save(out)
