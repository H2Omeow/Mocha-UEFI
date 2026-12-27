"""look.py: how far the running guests are (reads their disks with mcopy, touches nothing)"""
import glob,importlib.util,time
s=importlib.util.spec_from_file_location('lab','triad-r7/qemu-halext-timer/run.py'); lab=importlib.util.module_from_spec(s); s.loader.exec_module(lab)
print(time.strftime('%T'))
for img in sorted(glob.glob('/var/tmp/mocha-wifi-conn-*/*/F/private.raw')):
    t=lab.run('mcopy','-i',img+'@@1048576','::/INFO.TXT','-',check=False).stdout.decode('latin1').replace('\r','')
    k=[l for l in t.split('\n') if l.startswith(('STEP','NOW','Reply','   IPv4','TOLD','    Packets','RADIO'))][-9:]
    print(img.split('/')[4],len(t)); print('  '+'\n  '.join(x[:130] for x in k))
