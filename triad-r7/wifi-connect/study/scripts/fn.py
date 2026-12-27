"""fn.py FILE RVA...: listing of whole functions; who calls: fn.py FILE -c RVA..."""
import sys,struct; sys.path.insert(0,'/tmp/claude-1000/s/453446298763/scratchpad/re')
from pearm import *
p=PE(sys.argv[1]); a=sys.argv[2:]
if a[0]=='-c':
    for w in a[1:]:
        w=int(w,16); out=[]
        for i,(x,l) in enumerate(p.fun):
            try: t=p.text(i)
            except Exception: continue
            for y in t:
                if f'sub_{w:x}' in y and ('bl' in y or 'b.w' in y or 'b ' in y) and not x<=w<x+l: out.append((x,y[:60]))
        print(f'callers of {w:#x}:',out[:20])
else:
    for w in a:
        w=int(w,16); i=max(k for k,(x,l) in enumerate(p.fun) if x<=w); x,l=p.fun[i]; print(f'==== sub_{x:x} len {l}'); print('\n'.join(y[:112] for y in p.text(i)))
