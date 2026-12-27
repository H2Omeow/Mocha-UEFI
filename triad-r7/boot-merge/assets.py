#!/usr/bin/python3 -B
"""Pictures, layout and host model of the menu in menu.c: ../boot-menu/assets.py with Android on top.

What is new here: Android is the large card with the countdown and Windows the second one, the version shown,
and the lines that tell why Windows was not started. Everything else (fonts, icons, colours, packing, the drawing
primitives of the model) is ../boot-menu/assets.py, loaded unchanged.

  assets.py --png DIR    write the model screens as PNG files into DIR (must exist)

Host only.
"""
import hashlib, importlib.util, sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
BASE = HERE.parent / 'boot-menu/assets.py'
BASE_SHA = '42ed1776eaf2555248c6ad36a4ee96ff0e408608349d67dd524681d5380a3a92'
VERSION = 6
IDLE = 180                  # seconds without a key before the menu counts down again

if hashlib.sha256(BASE.read_bytes()).hexdigest() != BASE_SHA:
    raise SystemExit(f'FAIL: pinned file changed: {BASE}')
_spec = importlib.util.spec_from_file_location('mocha_menu_assets_base', BASE)
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)

W, H, M, CW, COL, COUNT, GLYPHS = base.W, base.H, base.M, base.CW, base.COL, base.COUNT, base.GLYPHS
L = base.L
for _k in [k for k in L if k.startswith('AND_')]:
    L['WIN' + _k[3:]] = L.pop(_k)               # the second card is Windows now
FAILED = ('MSG_NOCARD_LAST', 'MSG_READ', 'MSG_LAYOUT', 'MSG_EXIT')       # merge.h FAILED_*, from 1
font_hashes, pack = base.font_hashes, base.pack


def sprites():
    out = base.sprites()

    def text(*a, **kw):
        return base.text(*a, **kw).point(lambda p: (p * 15 + 127) // 255)
    out['T_VER'] = text(f'第 {VERSION} 版', 46, 'M')
    out['T_AND'] = text('Android', 88, 'M')
    out['T_ANDSUB'] = text('机身存储 · 默认', 52)
    out['T_WIN'] = text('Windows', 76, 'M')
    out['T_WINSUB'] = text('存储卡 · Windows 10', 52)
    out['MSG_NOCARD'] = text('没有检测到存储卡，插好后再选一次', 52)
    out['MSG_NOTE'] = text('没有切换成功：重新开机，出现标志后按住音量 +', 52)
    out['MSG_NOCARD_LAST'] = text('上次没有启动 Windows：没有检测到存储卡', 52)
    out['MSG_READ'] = text('上次没有启动 Windows：存储卡读取失败', 52)
    out['MSG_LAYOUT'] = text('上次没有启动 Windows：存储卡里没有找到系统', 52)
    out['MSG_EXIT'] = text('上次没有启动 Windows：启动程序中途退出', 52)
    widest = max(v.width for k, v in out.items() if k.startswith('MSG_'))
    if widest > W - 2 * 40 or max(v.height for k, v in out.items() if k.startswith('MSG_')) > L['MSG_H']:
        raise ValueError(f'a message does not fit its line: {widest}')
    return out


def header(spr=None):
    text = base.header(spr or sprites())
    line = f'#define MENU_COUNT {COUNT}\n'
    if text.count(line) != 1:
        raise ValueError('header')
    return text.replace(line, line + f'#define MENU_IDLE {IDLE}\n')


class Model(base.Model):
    def __init__(self, spr=None):
        super().__init__(spr or sprites())

    def screen(self, sel=0, secs=COUNT, bar=None, msg=None, k1=1, ram_centi_gb=200, card=1):
        """sel: 0 Android, 1 Windows, 2..5 the tiles. secs 0: the countdown is not shown. bar: filled pixels."""
        self.rect(0, 0, W, H, COL['BG'])
        self.blit('T_MOCHA', L['TITLE_X'], L['TITLE_Y'], COL['TEXT'], COL['BG'])
        self.blit('T_UEFI', L['TITLE_X'], L['UEFI_Y'], COL['DIM'], COL['BG'])
        px = M + CW - L['PILL_W']
        self.rrect(px, L['PILL_Y'], L['PILL_W'], L['PILL_H'], L['PILL_H'] // 2, COL['PILL'], COL['BG'])
        v = self.s['T_VER']
        self.centered('T_VER', px + L['PILL_W'] // 2, L['PILL_Y'] + (L['PILL_H'] - v.height) // 2, COL['SEL_SUB'], COL['PILL'])
        y = L['HERO_Y']
        self.card(y, L['HERO_H'], sel == 0, 'I_AND', 'T_AND', 'T_ANDSUB', L['HERO_BASE_DY'], L['HERO_NAME_DY'], L['HERO_SUB_DY'])
        if secs:
            self.centered(f'D{secs}', L['DIGIT_CX'], y + L['DIGIT_DY'], COL['SEL_TEXT'], COL['SEL'])
            self.centered('T_SEC', L['DIGIT_CX'], y + L['SEC_DY'], COL['SEL_SUB'], COL['SEL'])
            self.rrect(L['BAR_X'], y + L['BAR_DY'], L['BAR_W'], L['BAR_H'], L['BAR_R'], COL['SEL_DARK'], COL['SEL'])
            bar = L['BAR_W'] if bar is None else bar
            if bar >= 2 * L['BAR_R']:
                self.rrect(L['BAR_X'], y + L['BAR_DY'], bar, L['BAR_H'], L['BAR_R'], COL['SEL_TEXT'], COL['SEL_DARK'])
        self.card(L['WIN_Y'], L['WIN_H'], sel == 1, 'I_WIN', 'T_WIN', 'T_WINSUB', L['WIN_BASE_DY'], L['WIN_NAME_DY'], L['WIN_SUB_DY'])
        for i, (icon, label) in enumerate((('I_REC', 'T_REC'), ('I_FB', 'T_FB'), ('I_RB', 'T_RB'), ('I_OFF', 'T_OFF'))):
            x = M + i * (L['TILE_W'] + L['TILE_GAP'])
            on = sel == 2 + i
            bg = COL['SEL'] if on else COL['CARD']
            fg = COL['SEL_TEXT'] if on else COL['TILE_FG']
            self.rrect(x, L['TILE_Y'], L['TILE_W'], L['TILE_H'], L['TILE_R'], bg, COL['BG'])
            self.centered(icon, x + L['TILE_W'] // 2, L['TILE_Y'] + L['TILE_ICON_DY'], fg, bg)
            self.centered(label, x + L['TILE_W'] // 2, L['TILE_Y'] + L['TILE_TEXT_DY'], fg, bg)
        if msg:
            self.centered(msg, W // 2, L['MSG_Y'], COL['DIM'] if msg == 'MSG_STOP' else COL['RED'], COL['BG'])
        self.rect(M, L['LINE_Y'], CW, L['LINE_H'], COL['LINE'])
        for i, label in enumerate(('L_CPU', 'L_MEM', 'L_CARD')):
            self.centered(label, M + i * L['STAT_W'] + L['STAT_W'] // 2, L['STAT_LABEL_Y'], COL['DIM'], COL['BG'])
        self.centered('V_K1' if k1 else 'V_UNKNOWN', M + L['STAT_W'] // 2, L['STAT_VALUE_Y'], COL['TEXT'], COL['BG'])
        self.glyphs(f'{ram_centi_gb // 100}.{ram_centi_gb % 100:02d} GB', M + L['STAT_W'] + L['STAT_W'] // 2,
                    L['STAT_VALUE_Y'], COL['TEXT'], COL['BG'])
        self.centered(('V_NO', 'V_IN', 'V_UNKNOWN')[card], M + 2 * L['STAT_W'] + L['STAT_W'] // 2, L['STAT_VALUE_Y'],
                      COL['TEXT'], COL['BG'])
        self.centered('HINT', W // 2, L['HINT_Y'], COL['DIM'], COL['BG'])
        return self.img


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--png':
        out, spr = Path(sys.argv[2]), sprites()
        Model(spr).screen(0, 3, int(L['BAR_W'] * 0.6)).save(out / 'model-countdown.png')
        Model(spr).screen(1, 0).save(out / 'model-windows.png')
        Model(spr).screen(1, 0, msg='MSG_NOCARD', card=0).save(out / 'model-nocard.png')
        for name in ('MSG_NOTE', *FAILED):
            Model(spr).screen(0, 5, msg=name).save(out / f'model-{name.lower()}.png')
        print('header bytes', len(header(spr)))
    else:
        raise SystemExit(__doc__)
