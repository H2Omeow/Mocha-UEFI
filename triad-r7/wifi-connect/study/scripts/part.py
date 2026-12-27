"""part.py NAME: copies what a running guest has written so far to conn/part-NAME.txt"""
import glob,importlib.util,sys
s=importlib.util.spec_from_file_location('lab','triad-r7/qemu-halext-timer/run.py'); lab=importlib.util.module_from_spec(s); s.loader.exec_module(lab)
n=sys.argv[1]; img=glob.glob(f'/var/tmp/mocha-wifi-conn-*/{n}/F/private.raw')[0]
t=lab.run('mcopy','-i',img+'@@1048576','::/INFO.TXT','-',check=False).stdout.decode('latin1').replace('\r','')
open(f'/tmp/claude-1000/s/453446298763/scratchpad/conn/part-{n}.txt','w').write(t); print(len(t))
