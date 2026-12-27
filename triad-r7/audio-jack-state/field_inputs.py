"""Read four stock DLLs and the signed driver from the photographed RAM release."""
from pathlib import Path
import json
import runpy
import tempfile

from builder_jack import ABI, eq

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TRANSCRIPT = HERE.parent/'2026-12-04-passive-audio-host-path.json'
STEM = 'passive-audio-host-path-2'
IMAGE = ROOT/'build/windows-triad-r7'/('ram-'+STEM)/('mocha-triad-'+STEM+'.img')
PHOTO_TEXT_SHA = '2d90cc10f1faad6beaa8045fb919480d0e1a68ab882df0167a5d024c627bd8b5'
IMAGE_SHA = '79aba4c268166f93c5be8091edf71b562d126641827d1041c29a4df8a653e3ff'
WIM_SHA = '2d438ddbc45588db811ded12252c5c5f40806c37a7ed8ce62e6b422304388d48'
SYS_SHA = '69cf582bc674a4eb300e8fc21f48067aa5fb93f8efed364f787e62a17f78d07d'
DLLS = ('AudioEndpointBuilder.dll','MMDevAPI.dll','ntdll.dll','msvcrt.dll')
SYSTEM_PATH = 'Windows/System32/'
SYS_PATH = 'MochaTriad/Drivers/Audio/MochaAud.sys'


def read_field():
    raw = TRANSCRIPT.read_bytes()
    eq(ABI['digest'](raw),PHOTO_TEXT_SHA,'unchanged field transcription')
    photo = json.loads(raw)
    eq(((TRANSCRIPT.parent/photo['image']['path']).resolve(),photo['image']['host_sha256']),
       (IMAGE,IMAGE_SHA),'release referred to by field transcription')
    parts = photo['upstream_parts']
    eq([(r['part'],r['topology'],r['local'],r['subtype']) for r in parts[:2]],
       [(0,1,'0x00010001','speaker'),(1,1,'0x00010000','audio')],'physical speaker vs internal bridge on topology 1')
    eq((photo['render_endpoint']['state'],photo['render_endpoint']['topology_verified_media'],
        photo['target_before'],photo['target_after']['problem'],photo['limits']['physical_audio_output']),
       ('not-present',r'ACPI\MOCH0002\0',photo['target_after'],0,None),'limits and attribution of field observation')
    media = runpy.run_path(str(ROOT/'windows-desktop/touch-pe/media.py'))
    eq((IMAGE.stat().st_size,media['sha'](IMAGE)),(269516800,IMAGE_SHA),'held regular RAM candidate')
    with tempfile.TemporaryDirectory(prefix='mocha-jack-field-') as tmp:
        wim = Path(tmp)/'field.wim'
        media['copy_wim'](media['fat_volume'](IMAGE,968704),wim)
        eq(media['sha'](wim),WIM_SHA,'boot WIM read from candidate')
        idx = media['wim_index'](wim)
        eq((idx['index'],idx['architecture'],idx['build']),(1,'ARM','15035'),'expected WIM index')
        bins = {n:media['wim_file'](wim,SYSTEM_PATH+n) for n in DLLS}
        signed = media['wim_file'](wim,SYS_PATH)
    hashes = {n:ABI['digest'](raw) for n,raw in bins.items()}
    eq(hashes,{n:ABI['SHA'][n] for n in DLLS},'exact target system DLLs')
    eq(ABI['digest'](signed),SYS_SHA,'packed signed miniport')
    proof = dict(transcript_sha256=PHOTO_TEXT_SHA,image_sha256=IMAGE_SHA,boot_wim_sha256=WIM_SHA,
                 wim_index=idx,member_sha256={**hashes,'MochaAud.sys':SYS_SHA},
                 field_instance=photo['target_before']['instance'],field_endpoint_state=photo['render_endpoint']['state'],
                 field_parts=parts[:2],field_format_pair=photo['format_answers'],physical_output=None)
    return bins,proof
