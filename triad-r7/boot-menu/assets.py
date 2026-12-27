#!/usr/bin/python3 -B
"""Boot-menu pictures and layout for menu.c, and a host model of what menu.c draws.

Everything the menu shows is drawn here on the host: text (Noto Sans CJK SC), six icons drawn from
plain shapes, and quarter-circle masks for round corners. Each picture is a one-colour coverage mask
with 16 levels, run-length packed (one byte: high nibble run-1, low nibble level, raster order).
header() is the generated menu_assets.h; render() is an independent model of the screen, used by
build.py to compare with the frame buffer the real linked code writes in emulation.

  assets.py --png DIR    write the model screens as PNG files into DIR (must exist)

Host only.
"""
import hashlib, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

W, H = 1536, 2048
VERSION = 5
FONTS = {'M': '/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc',
         'R': '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'}
FONT_SHA = {'M': None, 'R': None}
SC = 2                      # face index of the Simplified Chinese face in the collections
GLYPHS = '0123456789. GB'
COUNT = 5                   # seconds
ITEMS = ('WINDOWS', 'ANDROID', 'RECOVERY', 'FASTBOOT', 'REBOOT', 'OFF')

COL = dict(BG=0x0b0b0b, CARD=0x191919, SEL=0x0f6e56, TEXT=0xefefef, DIM=0x878787, TILE_FG=0xb3b3b3,
           SEL_TEXT=0xe1f5ee, SEL_SUB=0x9fe1cb, SEL_DARK=0x085041, BASE=0x2c2c2c, BASE_FG=0xd1d1d1,
           PILL=0x04342c, LINE=0x2c2c2c, RED=0xe24b4a)
M, CW = 96, 1344
L = dict(
    TITLE_X=M, TITLE_Y=84, UEFI_Y=196, PILL_W=260, PILL_H=84, PILL_Y=112,
    HERO_Y=330, HERO_H=400, AND_Y=770, AND_H=300, CARD_R=64,
    BASE=200, BASE_R=52, BASE_X=M + 60, HERO_BASE_DY=50, AND_BASE_DY=50, NAME_X=M + 310,
    HERO_NAME_DY=50, HERO_SUB_DY=170, AND_NAME_DY=60, AND_SUB_DY=165,
    DIGIT_CX=M + CW - 150, DIGIT_DY=30, SEC_DY=200,
    BAR_X=M + 60, BAR_W=CW - 120, BAR_DY=318, BAR_H=22, BAR_R=11,
    TILE_Y=1110, TILE_W=312, TILE_H=260, TILE_GAP=32, TILE_R=56, TILE_ICON_DY=36, TILE_TEXT_DY=156,
    MSG_Y=1500, MSG_H=90,
    LINE_Y=1690, LINE_H=4, STAT_W=448, STAT_LABEL_Y=1730, STAT_VALUE_Y=1800, STAT_H=100,
    HINT_Y=1930,
)


def font(kind, size):
    return ImageFont.truetype(FONTS[kind], size, index=SC)


def text(s, size, kind='R', boxes=()):
    """One line in a box of the font's full line height; boxes: substrings to put a key-cap outline round."""
    f = font(kind, size)
    asc, desc = f.getmetrics()
    pad = size // 3 if boxes else 0
    w = int(f.getlength(s) + 0.999) + 2 * pad
    img = Image.new('L', (max(w, 1), asc + desc + 2 * pad), 0)
    d = ImageDraw.Draw(img)
    d.text((pad, pad), s, fill=255, font=f)
    for b in boxes:
        x0 = pad + f.getlength(s[:s.index(b)])
        x1 = x0 + f.getlength(b)
        d.rounded_rectangle((x0 - pad * 0.8, pad * 0.55, x1 + pad * 0.8, pad * 1.25 + asc + desc), radius=size // 4,
                            outline=150, width=3)
    return img


def shape(size, paint):
    big = Image.new('L', (size * 4, size * 4), 0)
    paint(ImageDraw.Draw(big), size * 4)
    return big.resize((size, size), Image.LANCZOS)


def icon_windows(d, s):
    g = s * 0.07
    for i in (0, 1):
        for j in (0, 1):
            x, y = i * (s + g) / 2, j * (s + g) / 2
            d.rectangle((x, y, x + (s - g) / 2, y + (s - g) / 2), fill=255)


def icon_android(d, s):
    d.pieslice((s * 0.08, s * 0.30, s * 0.92, s * 1.14), 180, 360, fill=255)
    d.line((s * 0.27, s * 0.12, s * 0.37, s * 0.36), fill=255, width=int(s * 0.055))
    d.line((s * 0.73, s * 0.12, s * 0.63, s * 0.36), fill=255, width=int(s * 0.055))
    for cx in (0.33, 0.67):
        d.ellipse((s * (cx - 0.045), s * 0.50, s * (cx + 0.045), s * 0.59), fill=0)
    d.rectangle((0, s * 0.72, s, s), fill=0)
    d.rounded_rectangle((s * 0.08, s * 0.76, s * 0.92, s * 0.92), radius=s * 0.05, fill=255)


def icon_recovery(d, s):
    d.rounded_rectangle((s * 0.08, s * 0.08, s * 0.92, s * 0.92), radius=s * 0.2, outline=255, width=int(s * 0.08))
    d.rectangle((s * 0.455, s * 0.28, s * 0.545, s * 0.72), fill=255)
    d.rectangle((s * 0.28, s * 0.455, s * 0.72, s * 0.545), fill=255)


def icon_fastboot(d, s):
    d.rectangle((s * 0.455, s * 0.08, s * 0.545, s * 0.56), fill=255)
    d.polygon(((s * 0.26, s * 0.40), (s * 0.5, s * 0.68), (s * 0.74, s * 0.40)), fill=255)
    d.line((s * 0.14, s * 0.62, s * 0.14, s * 0.88, s * 0.86, s * 0.88, s * 0.86, s * 0.62), fill=255,
           width=int(s * 0.08), joint='curve')


def icon_reboot(d, s):
    d.arc((s * 0.12, s * 0.12, s * 0.88, s * 0.88), 20, 300, fill=255, width=int(s * 0.085))
    d.polygon(((s * 0.60, s * 0.04), (s * 0.60, s * 0.36), (s * 0.86, s * 0.20)), fill=255)


def icon_off(d, s):
    d.arc((s * 0.12, s * 0.16, s * 0.88, s * 0.92), 305, 235, fill=255, width=int(s * 0.085))
    d.rounded_rectangle((s * 0.455, s * 0.06, s * 0.545, s * 0.52), radius=s * 0.04, fill=255)


def corner(r):
    return shape(r, lambda d, s: d.ellipse((0, 0, 2 * s - 1, 2 * s - 1), fill=255))


def sprites():
    out = {}
    out['T_MOCHA'] = text('Mocha', 84, 'M')
    out['T_UEFI'] = text('UEFI', 56)
    out['T_VER'] = text(f'第 {VERSION} 版', 46, 'M')
    out['T_WIN'] = text('Windows', 88, 'M')
    out['T_WINSUB'] = text('存储卡 · 默认', 52)
    out['T_AND'] = text('Android', 76, 'M')
    out['T_ANDSUB'] = text('机身存储 · 原厂系统', 52)
    out['T_SEC'] = text('秒', 48)
    for n in range(1, COUNT + 1):
        out[f'D{n}'] = text(str(n), 132, 'M')
    for key, s in (('T_REC', '恢复'), ('T_FB', '线刷'), ('T_RB', '重启'), ('T_OFF', '关机'),
                   ('L_CPU', '处理器'), ('L_MEM', '内存'), ('L_CARD', '存储卡')):
        out[key] = text(s, 48)
    out['V_IN'] = text('已插入', 64, 'M')
    out['V_NO'] = text('未检测到', 64, 'M')
    out['V_UNKNOWN'] = text('未知', 64, 'M')
    out['V_K1'] = text('Tegra K1', 64, 'M')
    for i, ch in enumerate(GLYPHS):
        out[f'G{i}'] = text(ch, 64, 'M')
    out['MSG_STOP'] = text('倒计时已停止', 52)
    out['MSG_OFFFAIL'] = text('关机没有成功，请长按电源键', 52)
    out['HINT'] = text('音量 ±  选择        电源  确认', 46, boxes=('音量 ±', '电源'))
    out['I_WIN'] = shape(112, icon_windows)
    out['I_AND'] = shape(120, icon_android)
    out['I_REC'] = shape(96, icon_recovery)
    out['I_FB'] = shape(96, icon_fastboot)
    out['I_RB'] = shape(96, icon_reboot)
    out['I_OFF'] = shape(96, icon_off)
    for r in sorted({L['CARD_R'], L['BASE_R'], L['TILE_R'], L['PILL_H'] // 2, L['BAR_R']}):
        out[f'C{r}'] = corner(r)
    return {k: v.point(lambda p: (p * 15 + 127) // 255) for k, v in out.items()}


def pack(img):
    data, out = img.tobytes(), bytearray()
    i = 0
    while i < len(data):
        j = i
        while j < len(data) and j - i < 16 and data[j] == data[i]:
            j += 1
        out.append((j - i - 1) << 4 | data[i])
        i = j
    return bytes(out)


def header(spr=None):
    spr = spr or sprites()
    names = list(spr)
    blob, table = bytearray(), []
    for n in names:
        p = pack(spr[n])
        table.append((spr[n].width, spr[n].height, len(blob), len(p)))
        blob += p
    out = ['/* Generated by assets.py. Do not edit. */', '#ifndef MOCHA_MENU_ASSETS_H', '#define MOCHA_MENU_ASSETS_H',
           f'#define MENU_W {W}', f'#define MENU_H {H}', f'#define MENU_COUNT {COUNT}', f'#define MENU_MARGIN {M}',
           f'#define MENU_CW {CW}', f'#define MENU_GLYPHS "{GLYPHS}"']
    out += [f'#define COL_{k} 0x{v:06x}U' for k, v in COL.items()]
    out += [f'#define L_{k} {v}' for k, v in L.items()]
    out += [f'#define C_CARD S_C{L["CARD_R"]}', f'#define C_BASE S_C{L["BASE_R"]}', f'#define C_TILE S_C{L["TILE_R"]}',
            f'#define C_PILL S_C{L["PILL_H"] // 2}', f'#define C_BAR S_C{L["BAR_R"]}']
    out.append('enum menu_sprite { ' + ', '.join(f'S_{n}' for n in names) + ', S_COUNT };')
    out.append('struct menu_sprite_info { unsigned short w, h; unsigned int off, len; };')
    out.append('static const struct menu_sprite_info menu_sprites[S_COUNT] = {')
    out += [f'\t{{ {w}, {h}, {o}, {n} }},' for w, h, o, n in table]
    out.append('};')
    out.append(f'static const unsigned char menu_blob[{len(blob)}] = {{')
    out += ['\t' + ','.join(str(b) for b in blob[i:i + 32]) + ',' for i in range(0, len(blob), 32)]
    out += ['};', '#endif', '']
    return '\n'.join(out)


class Model:
    """What the screen should hold, drawn with PIL from the same pictures and numbers, in its own code."""

    def __init__(self, spr=None):
        self.s = spr or sprites()
        self.img = Image.new('RGB', (W, H), 0)

    @staticmethod
    def rgb(c):
        return (c >> 16 & 255, c >> 8 & 255, c & 255)

    def rect(self, x, y, w, h, c):
        self.img.paste(self.rgb(c), (x, y, x + w, y + h))

    def blit(self, name, x, y, fg, bg, flip=0):
        a = self.s[name]
        if flip & 1:
            a = a.transpose(Image.FLIP_LEFT_RIGHT)
        if flip & 2:
            a = a.transpose(Image.FLIP_TOP_BOTTOM)
        f, b = self.rgb(fg), self.rgb(bg)
        chans = [a.point([(b[i] * (15 - v) + f[i] * v + 7) // 15 if v < 16 else 0 for v in range(256)]) for i in range(3)]
        self.img.paste(Image.merge('RGB', chans), (x, y))

    def rrect(self, x, y, w, h, r, c, outer):
        n = f'C{r}'
        self.rect(x, y, w, h, c)
        self.blit(n, x, y, c, outer, 0)
        self.blit(n, x + w - r, y, c, outer, 1)
        self.blit(n, x, y + h - r, c, outer, 2)
        self.blit(n, x + w - r, y + h - r, c, outer, 3)

    def centered(self, name, cx, y, fg, bg):
        self.blit(name, cx - self.s[name].width // 2, y, fg, bg)

    def card(self, y, h, sel, icon, name, sub, base_dy, name_dy, sub_dy):
        bg = COL['SEL'] if sel else COL['CARD']
        self.rrect(M, y, CW, h, L['CARD_R'], bg, COL['BG'])
        base = COL['SEL_TEXT'] if sel else COL['BASE']
        self.rrect(L['BASE_X'], y + base_dy, L['BASE'], L['BASE'], L['BASE_R'], base, bg)
        i = self.s[icon]
        self.blit(icon, L['BASE_X'] + (L['BASE'] - i.width) // 2, y + base_dy + (L['BASE'] - i.height) // 2,
                  COL['SEL_DARK'] if sel else COL['BASE_FG'], base)
        self.blit(name, L['NAME_X'], y + name_dy, COL['SEL_TEXT'] if sel else COL['TEXT'], bg)
        self.blit(sub, L['NAME_X'], y + sub_dy, COL['SEL_SUB'] if sel else COL['DIM'], bg)

    def glyphs(self, s, cx, y, fg, bg):
        names = [f'G{GLYPHS.index(ch)}' for ch in s]
        x = cx - sum(self.s[n].width for n in names) // 2
        for n in names:
            self.blit(n, x, y, fg, bg)
            x += self.s[n].width

    def screen(self, sel=0, secs=COUNT, bar=None, msg=None, k1=1, ram_centi_gb=200, card=1):
        """secs 0: the countdown is not shown. bar: width of the bar's filled part in pixels."""
        self.rect(0, 0, W, H, COL['BG'])
        self.blit('T_MOCHA', L['TITLE_X'], L['TITLE_Y'], COL['TEXT'], COL['BG'])
        self.blit('T_UEFI', L['TITLE_X'], L['UEFI_Y'], COL['DIM'], COL['BG'])
        px = M + CW - L['PILL_W']
        self.rrect(px, L['PILL_Y'], L['PILL_W'], L['PILL_H'], L['PILL_H'] // 2, COL['PILL'], COL['BG'])
        v = self.s['T_VER']
        self.centered('T_VER', px + L['PILL_W'] // 2, L['PILL_Y'] + (L['PILL_H'] - v.height) // 2, COL['SEL_SUB'], COL['PILL'])
        y = L['HERO_Y']
        self.card(y, L['HERO_H'], sel == 0, 'I_WIN', 'T_WIN', 'T_WINSUB', L['HERO_BASE_DY'], L['HERO_NAME_DY'], L['HERO_SUB_DY'])
        if secs:
            self.centered(f'D{secs}', L['DIGIT_CX'], y + L['DIGIT_DY'], COL['SEL_TEXT'], COL['SEL'])
            self.centered('T_SEC', L['DIGIT_CX'], y + L['SEC_DY'], COL['SEL_SUB'], COL['SEL'])
            self.rrect(L['BAR_X'], y + L['BAR_DY'], L['BAR_W'], L['BAR_H'], L['BAR_R'], COL['SEL_DARK'], COL['SEL'])
            bar = L['BAR_W'] if bar is None else bar
            if bar >= 2 * L['BAR_R']:
                self.rrect(L['BAR_X'], y + L['BAR_DY'], bar, L['BAR_H'], L['BAR_R'], COL['SEL_TEXT'], COL['SEL_DARK'])
        self.card(L['AND_Y'], L['AND_H'], sel == 1, 'I_AND', 'T_AND', 'T_ANDSUB', L['AND_BASE_DY'], L['AND_NAME_DY'], L['AND_SUB_DY'])
        for i, (icon, label) in enumerate((('I_REC', 'T_REC'), ('I_FB', 'T_FB'), ('I_RB', 'T_RB'), ('I_OFF', 'T_OFF'))):
            x = M + i * (L['TILE_W'] + L['TILE_GAP'])
            on = sel == 2 + i
            bg = COL['SEL'] if on else COL['CARD']
            fg = COL['SEL_TEXT'] if on else COL['TILE_FG']
            self.rrect(x, L['TILE_Y'], L['TILE_W'], L['TILE_H'], L['TILE_R'], bg, COL['BG'])
            self.centered(icon, x + L['TILE_W'] // 2, L['TILE_Y'] + L['TILE_ICON_DY'], fg, bg)
            self.centered(label, x + L['TILE_W'] // 2, L['TILE_Y'] + L['TILE_TEXT_DY'], fg, bg)
        if msg:
            self.centered(msg, W // 2, L['MSG_Y'], COL['RED'] if msg == 'MSG_OFFFAIL' else COL['DIM'], COL['BG'])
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


def font_hashes():
    return {k: hashlib.sha256(Path(p).read_bytes()).hexdigest() for k, p in FONTS.items()}


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--png':
        out, spr = Path(sys.argv[2]), sprites()
        Model(spr).screen(0, 3, int(L['BAR_W'] * 0.6)).save(out / 'model-countdown.png')
        Model(spr).screen(1, 0, msg='MSG_STOP').save(out / 'model-android.png')
        Model(spr).screen(5, 0, msg='MSG_OFFFAIL', card=0).save(out / 'model-off.png')
        print('header bytes', len(header(spr)))
    else:
        raise SystemExit(__doc__)
