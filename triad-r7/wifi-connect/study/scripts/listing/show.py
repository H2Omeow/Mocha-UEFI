from pearm import *
import sys
p=PE(B+sys.argv[1]+'.sys')
for a in sys.argv[2:]:
    i=p.of(int(a,16)); print(f'==== sub_{p.fun[i][0]:x} len {p.fun[i][1]}'); print('\n'.join(p.text(i)))
