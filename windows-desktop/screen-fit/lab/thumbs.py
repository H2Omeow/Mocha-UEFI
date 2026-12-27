import sys
from PIL import Image
out = sys.argv[1]; ims = [Image.open(p).convert('RGB') for p in sys.argv[2:]]
h = 700; ims = [i.resize((round(i.width * h / i.height), h), Image.LANCZOS) for i in ims]
s = Image.new('RGB', (sum(i.width for i in ims) + 10 * (len(ims) - 1), h), (255, 0, 255)); x = 0
for i in ims: s.paste(i, (x, 0)); x += i.width + 10
s.save(out); print(s.size)
