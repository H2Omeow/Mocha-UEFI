"""Deliver AvCheck over a new local USB file. Collect the native batch receipt."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import secrets
import subprocess
import tempfile
import time
import zipfile
from PIL import Image

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
OUT=ROOT/'build/windows-avwifi-15035/check'
MTOOLS=ROOT/'.deps/windows-tools/sysroot/usr/bin'
REF=ROOT/'build/mocha15035-storage/pio-1m/enterprise-fixed-driver/board-2g/native-7813-35t2v8_8/visual-reference.json'
MORE_FOCUS='3919e3c836f67425458801f08a277355384831ba11cfd53477585408aa62f6d3'


def save(path, data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')


def mtool(name, work, *args, check=True):
    return subprocess.run([MTOOLS/name,'-i',work/'transfer.fat',*args],capture_output=True,check=check)


def stage_medium(work, package):
    archive, expected=package
    archive=archive.resolve(strict=True)
    with archive.open('rb') as source:
        actual=hashlib.file_digest(source,'sha256').hexdigest()
        if actual!=expected: raise ValueError('Wrong signed package SHA-256')
        source.seek(0)
        with zipfile.ZipFile(source) as z, tempfile.TemporaryDirectory(dir=work) as tmp:
            manifest=json.loads(z.read('RELEASE.json'))
            cert=manifest['certificate']; der=z.read(cert['file'])
            if hashlib.sha1(der).hexdigest()!=cert['thumbprint'].lower() or hashlib.sha256(der).hexdigest()!=cert['der_sha256'].lower():
                raise ValueError('Certificate differs from signed release declaration')
            pins=dict(manifest['controls_sha256'])
            for pkg in manifest['packages']:
                pins.update({pkg['path']+'/'+k:v for k,v in pkg['final_sha256'].items()})
            for name,h in pins.items():
                if hashlib.sha256(z.read(name)).hexdigest()!=h.lower(): raise ValueError('Signed payload mismatch '+name)
            folders=set(); mtool('mmd',work,'::/release')
            for info in z.infolist():
                name=PurePosixPath(info.filename)
                if name.is_absolute() or '..' in name.parts or '\\' in info.filename:
                    raise ValueError('Unsafe package member '+info.filename)
                if info.is_dir(): continue
                for directory in reversed(name.parents):
                    if directory!=PurePosixPath('.') and directory not in folders:
                        mtool('mmd',work,'::/release/'+str(directory)); folders.add(directory)
                data=z.read(info); upload=Path(tmp)/'payload'; upload.write_bytes(data)
                target='::/release/'+str(name); mtool('mcopy',work,upload,target)
                if mtool('mtype',work,target).stdout!=data: raise ValueError('USB signed payload mismatch '+str(name))
    return dict(archive=str(archive),sha256=actual,thumbprint=cert['thumbprint'],install_infs=[i for pkg in manifest['packages'] for i in pkg['install_infs']])


def medium(work, package=None):
    usb=work/'transfer.fat'; app=OUT/'AvCheck.exe'
    token='session='+secrets.token_hex(12)
    (work/'session.id').write_bytes(token.encode()+b'\r\n')
    (work/'avwrun.cmd').write_bytes((HERE/'avwrun.cmd').read_text().replace('\n','\r\n').encode('ascii'))
    with usb.open('xb') as stream:
        stream.truncate(32*1024*1024)
    mtool('mformat',work,'-v','AVWLAB','::')
    items=[app,work/'avwrun.cmd',work/'session.id']
    stage=None
    if package:
        stage=stage_medium(work,package)
        cmd=work/'stage.cmd'; cmd.write_bytes((HERE/'stage.cmd').read_text().replace(chr(10),chr(13)+chr(10)).encode('ascii')); items.append(cmd)
    for src in items:
        mtool('mcopy',work,src,'::/'+src.name)
        if mtool('mtype',work,'::/'+src.name).stdout != src.read_bytes():
            raise RuntimeError('USB readback mismatch '+src.name)
    save(work/'transfer.json',dict(label='AVWLAB',session=token,stage=stage,exe_sha256=hashlib.sha256(app.read_bytes()).hexdigest(),
                                 cmd_sha256=hashlib.sha256((work/'avwrun.cmd').read_bytes()).hexdigest()))
    return usb,token


def screen(mon,work):
    ppm=work/'screen.ppm'
    mon.call('screendump',filename=str(ppm))
    with Image.open(ppm) as img:
        rgb=img.convert('RGB')
    tmp=work/'saving.png'; tmp_rgb=work/'screen-latest.png'
    rgb.save(tmp); tmp.replace(tmp_rgb)
    return rgb


def classify(img, ref):
    if img.getbbox() is None: return 'black'
    def crop(name):
        return hashlib.sha256(img.crop(ref['regions_xyxy'][name]).tobytes()).hexdigest()
    refs=ref['references']; expiry=crop('expiry_notice')
    if expiry==refs['expiry']['crops']['expiry_notice']: return 'expiry-close'
    if expiry==MORE_FOCUS: return 'expiry-more'
    if all(crop(k)==refs['run']['crops'][k] for k in ('run_title','run_prompt','run_buttons')): return 'run'
    if all(crop(k)==refs['desktop']['crops'][k] for k in ('wallpaper','build','start')): return 'desktop'
    return 'other'


def key(mon, *keys):
    mon.call('send-key', keys=[{'type':'qcode','data':k} for k in keys], **{'hold-time':35})
    time.sleep(0.22)


def type_cmd(mon, s):
    mapping={' ':('spc',),':':('shift','semicolon'),chr(92):('backslash',),'.':('dot',),
             '/':('slash',),'%':('shift','5'),'(':('shift','9'),')':('shift','0'),'@':('shift','2')}
    for ch in s:
        key(mon,*mapping.get(ch,(ch,)))


def attach(mon,work,package=None):
    image,token=medium(work,package)
    mon.call('blockdev-add',driver='file',filename=str(image),**{'node-name':'transfer-file'})
    mon.call('blockdev-add',driver='raw',file='transfer-file',**{'node-name':'transfer'})
    mon.call('device_add',driver='usb-storage',id='toolsusb',bus='ehci.0',port='2',drive='transfer',removable=True,
             serial='MochaAVW-',**{'write-cache':'off'})
    save(work/'block-usb.json',mon.call('query-named-block-nodes'))
    return token


def exercise(mon,work,begin,seconds,vm,token):
    ref=json.loads(REF.read_bytes()); last=None; last_input=-999; opened=False; submitted=0; woke=False
    with (work/'observations.jsonl').open('x',buffering=1) as events:
        def record(**v):
            events.write(json.dumps(dict(elapsed_s=round(time.monotonic()-begin,2),**v))+'\n')
        while vm.poll() is None and time.monotonic()-begin<seconds:
            raw=mtool('mtype',work,'::/done.txt',check=False)
            if raw.returncode==0 and token.encode() in raw.stdout and b'AVW_COMPLETE=' in raw.stdout:
                record(done=True); screen(mon,work).save(work/'screen-done.png'); return 'batch-finished'
            img=screen(mon,work)
            now=time.monotonic()-begin; state=classify(img,ref)
            if state!=last:
                img.save(work/f'screen-{round(now)}-{state}.png'); record(screen=state)
                print(f'{now:.1f}s screen={state}',flush=True); last=state
            # Operators can send a single documented private-guest key sequence when an unfamiliar localized dialog appears.
            manual=work/'keys.json'
            if manual.is_file():
                keys=json.loads(manual.read_text()); manual.rename(work/f'operator-{time.time_ns()}.json')
                record(operator_keys=keys)
                if isinstance(keys,str): type_cmd(mon,keys)
                else: key(mon,*keys)
                last_input=now
            elif state=='black' and now>200 and not woke:
                key(mon,'shift'); woke=True; record(keys=['shift'])
            elif now-last_input>10 and state in ('expiry-more','expiry-close'):
                k='tab' if state=='expiry-more' else 'ret'; key(mon,k); last_input=now; record(keys=[k])
            elif state=='desktop' and now-last_input>30 and not opened:
                key(mon,'meta_l','r'); last_input=now; opened=True; record(keys=['meta_l','r'])
            elif state=='run' and not submitted:
                # Normal first data volume is D. The batch is located by name on all ordinary removable letters.
                cmd=r'cmd /d /c for %i in (d e f g h i j k l m n o p q r s t u v w x y z) do @if exist %i:\avwrun.cmd call %i:\avwrun.cmd'
                key(mon,'ctrl','a'); type_cmd(mon,cmd); img=screen(mon,work); img.save(work/'screen-command.png')
                key(mon,'ret'); submitted+=1; last_input=now; record(submitted=cmd)
            time.sleep(8)
        record(deadline=True, screen=last)
    return 'deadline-or-vm-exit'


def collect(work):
    token=(work/'session.id').read_bytes().strip()
    for name in ('guest.txt','done.txt'):
        child=mtool('mtype',work,'::/'+name,check=False)
        if child.returncode:
            save(work/'outcome.json',dict(complete=False,missing=name,mtools=child.stderr.decode(errors='replace')))
            return 32
        (work/name).write_bytes(child.stdout)
    guest=(work/'guest.txt').read_bytes(); done=(work/'done.txt').read_bytes()
    if token not in guest or token not in done or not re.search(rb'EditionID\s+REG_SZ\s+Enterprise\b',guest,re.I):
        raise RuntimeError('Missing same-session Enterprise receipt')
    summary={}; mask=0; stage=None
    if json.loads((work/'transfer.json').read_bytes()).get('stage'):
        for name in ('install.txt','pnp.txt','devices.txt'):
            content=mtool('mtype',work,'::/'+name).stdout
            (work/name).write_bytes(content)
            if name in ('install.txt','pnp.txt') and token not in content: raise RuntimeError('Missing native package session marker '+name)
        rc=re.search(rb'stage.install.exit=(-?\d+)',guest)
        install=re.search(rb'install.exit=(-?\d+)',(work/'install.txt').read_bytes())
        if not rc or not install or rc[1]!=install[1]: raise RuntimeError('Unverified online installation exit')
        stage=int(rc[1]); mask=16 if stage else 0
    for name,bit in [('audio',1),('enum',2),('scan',4),('join',8)]:
        section=re.search(rb'BEGIN '+name.encode()+rb'\r?\n(.*?)END '+name.encode()+rb' rc=(-?\d+)',guest,re.S)
        if not section: raise RuntimeError('Missing batch result '+name)
        data=section[1]; code=int(section[2]); raw=re.search(rb'probe.exit=(\d+)',data)
        if b'windows=10.0.15035 machine=ARMNT' not in data or not raw or int(raw[1])!=code:
            raise RuntimeError('Probe execution or exit propagation unverified '+name)
        summary[name]=dict(exit=code,stdout=data.decode('utf-8',errors='replace').splitlines())
        if code: mask|=bit
    if f'AVW_COMPLETE={mask}\r\n'.encode() not in done or f'batch.exit={mask}\r\n'.encode() not in guest:
        raise RuntimeError('Aggregated status differs from guest results')
    save(work/'outcome.json',dict(complete=True,edition='Enterprise',build=15035,stage_install_exit=stage,mask=mask,operations=summary))
    print(json.dumps(dict(completed=True,guest_mask=mask,results={k:v['exit'] for k,v in summary.items()})),flush=True)
    return mask
