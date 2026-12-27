#!/usr/bin/python3
"""Execute ARMNT GUI startup, handoff, paint and pointer dispatch using a controlled Win32 boundary."""
import argparse
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from PIL import ImageFont
from arm_window_fixture import Window, PATH, OTHER, SCREEN, BUFFER

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
WIMTOOLS = ROOT / '.deps/windows-tools/wimlib-noble-1.14.4/sysroot/usr'


def font_files(wim, index, legacy):
    paths = (('/sources/segoeui.ttf','/Windows/Fonts/seguisb.ttf') if legacy else
             ('/Windows/Fonts/tahoma.ttf','/Windows/Fonts/tahomabd.ttf'))
    return [subprocess.run([WIMTOOLS/'bin/wimlib-imagex','extract',wim,str(index),p,'--to-stdout'], check=True,
                           env={**os.environ,'LD_LIBRARY_PATH':str(WIMTOOLS/'lib/x86_64-linux-gnu')},
                           capture_output=True).stdout for p in paths]


def replay(image, width, height, fonts, legacy):
    w = Window(image,width,height)
    w.call(w.entry)
    assert w.maximized and w.dpi_aware
    w.message(1)  # WM_CREATE as sent by USER32
    assert w.timer == 1000 and w.raw_registration == 1 and len(w.workers) == 2
    w.workers_done()
    w.message(0x113,1)
    w.workers_done()
    assert w.firmware_reads == 2

    def paint(dirty):
        w.actions.clear()
        w.dirty = dirty
        w.message(15)
        rows = [(rect,font,text) for kind,dc,rect,font,text in (a for a in w.actions if a[0]=='text')]
        dcs = [a[1] for a in w.actions if a[0] in ('fill','text','line')]
        if legacy:
            assert dcs and all(dc == SCREEN for dc in dcs)
        else:
            assert dcs and all(dc == BUFFER for dc in dcs)
            x,y,r,b = dirty
            expected = ('blit',SCREEN,(x,y,r-x,b-y),(BUFFER,x,y,0x00cc0020))
            assert [a for a in w.actions if a[0]=='blit'] == [expected] and w.actions[-1] == expected
        return rows

    rows = paint(w.client)
    labels = [r[2] for r in rows]
    new_checker = bool(w.bus_reads)
    assert w.bus_reads in (0, 2)
    prefix = ['Touch check', 'Completed taps', 'Firmware controller ready']
    if new_checker: prefix.extend(['I2C boot', 'Before', 'After'])
    prefix.extend(['RMI4 @20', 'EFI polls', 'PnP source ACPI', 'VHF D0', 'MTCH none', 'Samples down/up',
                   'VHF D/M/U/C', 'Mocha raw HID', 'Mocha PT_TOUCH', 'Excluded injected',
                   'Tap once' if new_checker else 'HID events can come from a controller model'])
    assert len(rows) == len(prefix) and all(t.startswith(p) for t,p in zip(labels,prefix))
    assert 'new 0' in labels[prefix.index('EFI polls')]
    assert 'HID started 1/1' in labels[prefix.index('PnP source ACPI')]
    assert 'C00000A3' in labels[prefix.index('VHF D0')]
    assert paint((width//4,height//9,width//2,height//2)) == rows, 'partial exposure moved or changed rows'
    if not legacy: assert w.bitmaps == 1, 'repaint should reuse the frame'
    extents = []
    for i,((left,top,right,bottom),(family,px,weight),text) in enumerate(rows):
        assert family == ('Segoe UI' if legacy else 'Tahoma')
        font = ImageFont.truetype(BytesIO(fonts[weight>=600]),px)
        l,t,r,b = font.getbbox(text)
        assert left+l >= 0 and left+r <= right, ('clipped',text,(l,t,r,b),right-left)
        next_top = rows[i+1][0][1] if i+1 < len(rows) else w.client[3]
        assert top+t >= 0 and top+b <= min(next_top,w.client[3]), ('overlap',text,top+b,next_top)
        extents.append([left+l,top+t,left+r,top+b])

    bus_frames = {}
    if new_checker:
        before_text = 'Before  P58 81808101  F60 98760080  GPIO FEDC0030  IRQ 12345600  SCL/SDA 1/1'
        after_text = 'After  P58 FEDCAFFE  F60 87650080  GPIO DEAD0020  IRQ 87650080  SCL/SDA 0/1'
        def sample(case):
            w.bus_case = case
            w.message(0x113,1)
            w.workers_done()
            return [row[2] for row in paint(w.client)]
        for case, header, terminal in [
            ('ready', 'I2C boot  stage 17  rc 0  addr 4A  queued 1  result 0  flags 37', after_text),
            ('preflight', 'I2C boot  stage 21  rc -16  addr --  queued 0  result -16  flags 09', 'After  no sample'),
            ('transfer-error', 'I2C boot  stage 15  rc -110  addr 20  queued 1  result -110  flags 1F', after_text)]:
            fields = sample(case)
            first = before_text.replace('98760080', '98760070') if case == 'preflight' else before_text
            assert fields[3:6] == [header,first,terminal], fields[3:6]
            # Measure the longest error and raw text in the WIM fonts, not just the ready frame.
            font = ImageFont.truetype(BytesIO(fonts[0]),rows[3][1][1])
            assert all(font.getbbox(s)[2] <= rows[3][0][2]-rows[3][0][0] for s in fields[2:6])
            if case != 'ready': assert any('EFI polls 0   new 0' in s for s in fields)
            bus_frames[case] = fields[2:6]
        missing = sample('missing')
        assert missing[3] == 'I2C boot record unavailable    Win32 203'
        assert missing[2] == 'Firmware platform failed    stage 20    rc -16    MTSN v1'
        assert missing[4].startswith('none @00') and not any(t.startswith(('Before','After')) for t in missing)
        bus_frames['older-firmware'] = missing[2:5]
        sample('ready')

    # Synthetic messages test attribution only. They are never physical touch evidence.
    def point(msg,xy,path=PATH,source_ok=True,pointer_ok=True,kind=2,device=4,origin=1):
        w.pointer = (source_ok,kind,device,origin,pointer_ok,path,xy,0 if msg==0x247 else 4)
        w.message(msg,5)
    for mismatch in ({'origin':2},{'origin':0},{'source_ok':False},{'pointer_ok':False},{'path':OTHER},{'kind':4}):
        point(0x246,(40,100),**mismatch)
    point(0x246,(45,100)); point(0x247,(45,100))
    point(0x246,(20,90)); point(0x245,(width-25,height-60)); point(0x247,(width-25,height-60))
    w.message(0xff,0,73)
    point(0x247,(10,100),path=OTHER)
    w.message(0xff,0,73)
    events = paint(w.client)
    assert events[1][2].startswith('Completed taps   1       Completed drags   1')
    assert events[prefix.index('Mocha raw HID')][2].startswith('Mocha raw HID 2   tip/lift 1/1   other 1')
    assert events[prefix.index('Mocha PT_TOUCH')][2].startswith('Mocha PT_TOUCH D/M/U 2/1/2')
    assert events[prefix.index('Excluded injected')][2].startswith('Excluded injected 1   unknown 3   other 3')
    assert any(a[0]=='line' and a[2] == (20,66,width-25,height-84) for a in w.actions)

    if not legacy:
        # Resize destroys the old surface. A compatible bitmap allocation failure still paints live data.
        w.client = (0,0,width-1,height-30)
        w.dirty = w.client
        w.bitmap_ok = False
        w.actions.clear(); w.message(15)
        assert all(a[1]==SCREEN for a in w.actions) and sum(a[0]=='text' for a in w.actions)==len(rows)
        w.bitmap_ok = True
        assert len(paint(w.client)) == len(rows)
    w.message(2)
    return {'screen':[width,height], 'client':[width,height-24], 'frame_commit':'direct GDI' if legacy else 'one BitBlt',
            'rows':len(rows), 'bus_frames':bus_frames, 'ink_bottom':max(r[3] for r in extents),'right_space':width-max(r[2] for r in extents),
            'status_row_height_px':rows[2][1][1], 'full_and_partial_layout_identical':True,
            'input_fixture':[row[2] for row in events if row[2].startswith(('Completed','Mocha raw','Mocha PT','Excluded'))]}


def main():
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument('--exe',type=Path,default=HERE/'.build/candidate/TouchCheck.exe')
    arg.add_argument('--legacy-direct-paint',action='store_true',help='exercise the pre-buffered 9c487cc2 GUI')
    arg.add_argument('--wim',type=Path,default=ROOT/'.deps/windows-media/15035-arm32/sources/boot.wim')
    arg.add_argument('--index', type=int, default=2, help='original Setup uses index 2, serviced PE uses index 1')
    arg.add_argument('--json',type=Path)
    args = arg.parse_args()
    fonts = font_files(args.wim,args.index,args.legacy_direct_paint)
    report = {'exe_sha256':hashlib.sha256(args.exe.read_bytes()).hexdigest(),
              'font_wim':str(args.wim), 'font_wim_index':args.index,
              'font_sha256':[hashlib.sha256(data).hexdigest() for data in fonts],
              'scope':'ARMNT checker code in Unicorn, controlled Win32 responses, widths measured with target WIM fonts',
              'screens':[replay(args.exe,w,h,fonts,args.legacy_direct_paint) for w,h in ((768,1024),(1536,2048),(1280,1024))]}
    if args.json: args.json.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()
