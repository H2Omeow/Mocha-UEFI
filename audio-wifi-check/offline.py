#!/usr/bin/env python3
"""Identify the read-only Enterprise base independently of the live USB transcript."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import struct
import sys

sys.dont_write_bytecode = True
from guest import BASE, OUT, ROOT, stamp
sys.path.insert(0, str(ROOT / 'build/mocha15035-storage/pio-1m/client-lab'))
import readback
sys.path.insert(0, str(ROOT / 'build/win15035-qemu/panther-etl-zf1fj72_'))
from late_registry import apply
from deploy_media import hive_node, hive_value, hivex_module

PART = dict(start=673792, size=32878592, uuid='d2692e87-e2fb-503c-992b-d6fccc19e1dd',
            type='ebd0a0a2-b9e5-4433-87c0-68b6b72699c7')


@contextmanager
def registry(fs, name, evidence):
    prefix='Windows/System32/config/'+name
    data=readback.nt_read(fs,prefix)
    first,last=struct.unpack_from('<II',data,4)
    logs=[]
    if first!=last:
        for suffix in ('.LOG1','.LOG2'):
            log=readback.nt_read(fs,prefix+suffix)
            if log: logs.append((name+suffix,log))
    try:
        checked,receipt=apply(data,logs)
        evidence[name]={k:receipt[k] for k in ('method','primary_sha256','verified_view_sha256')}
    except ValueError as error:
        checked=data
        evidence[name]=dict(method='unreplayed primary',sequence=[first,last],replay_error=str(error),primary_sha256=hashlib.sha256(data).hexdigest())
    with os.fdopen(os.memfd_create('avw-offline-registry',os.MFD_CLOEXEC),'w+b') as scratch:
        scratch.write(checked); scratch.flush()
        yield hivex_module().Hivex('/proc/self/fd/'+str(scratch.fileno()))


def run():
    files=['Windows/System32/'+f for f in ('cmd.exe','sc.exe','net.exe','pnputil.exe','certutil.exe','mmdevapi.dll','audioclient.dll','audioses.dll','wlanapi.dll','wbem/wmic.exe','WindowsPowerShell/v1.0/powershell.exe')]
    with os.fdopen(os.open(BASE,os.O_RDONLY|os.O_NOFOLLOW),'rb') as disk:
        before=stamp(os.fstat(disk.fileno())); fs=readback.filesystem(disk,PART,before['size'])
        report=dict(base=str(BASE),before=before,windows_partition=PART,registry_views={},file_identity={},services={})
        for path in files:
            data=readback.nt_read(fs,path)
            report['file_identity'][path]=None if data is None else dict(bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
        with registry(fs,'SOFTWARE',report['registry_views']) as hive:
            path=r'Microsoft\Windows NT\CurrentVersion'
            report['windows']={key:hive_value(hive,path,key) for key in ('ProductName','EditionID','CurrentBuild','BuildLabEx')}
            report['winlogon']={key:hive_value(hive,path+chr(92)+'Winlogon',key) for key in ('Shell','AutoAdminLogon')}
        with registry(fs,'SYSTEM',report['registry_views']) as hive:
            report['setup']={key:hive_value(hive,'Setup',key) for key in ('SystemSetupInProgress','OOBEInProgress','SetupType','SetupPhase')}
            current=hive_value(hive,'Select','Current'); report['selected_control_set']=current
            for name in ('AudioEndpointBuilder','Audiosrv','WlanSvc','Wcmsvc','mochawifi','MochaAud','MochaSdio','MochaWlan'):
                path=rf'ControlSet{current:03d}\Services\{name}'
                report['services'][name]=None if not hive_node(hive,path) else {key:hive_value(hive,path,key) for key in ('Start','Type','ImagePath')}
        assert report['windows']['EditionID']=='Enterprise' and report['windows']['CurrentBuild']=='15035'
        report['after']=stamp(os.fstat(disk.fileno())); assert report['after']==before
    (OUT/'base-offline.json').write_text(json.dumps(report,indent=2)+chr(10))
    print(json.dumps(report['windows']))
    for path,value in report['file_identity'].items(): print(path,value and value['bytes'])


if __name__=='__main__': run()
