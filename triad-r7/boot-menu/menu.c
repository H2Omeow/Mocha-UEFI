// SPDX-License-Identifier: GPL-2.0+
/*
 * Mocha: the boot menu shown before Windows is started.
 *
 * Six entries: Windows (default, started after MENU_COUNT seconds), Android, recovery, fastboot, reboot,
 * power off. Volume down/up move the highlight, the power key confirms. The first key press only stops
 * the countdown. A key counts only after it has been seen released, so a key held from power-on does nothing.
 *
 * Windows: the function returns and the start-up goes on as before.
 * Android and reboot: what ../shutdown-reset does, clear the boot-mode bits of PMC_SCRATCH0 and set MAIN_RST.
 *   While this firmware is started from RAM, both end in the tablet's own boot loader starting Android.
 * Recovery and fastboot: the same reset with RECOVERY_MODE or BOOTLOADER_MODE set in PMC_SCRATCH0, as the
 *   Android kernel does for "reboot recovery" and "reboot bootloader" (arch/arm/mach-tegra/common.c).
 * Power off: U-Boot's sysreset_walk(SYSRESET_POWER_OFF), which is its Palmas driver writing DEV_CTRL.
 *
 * The menu is skipped (Windows starts at once) if there is no video device or it is not 1536x2048 at
 * 16 or 32 bits per pixel. It runs once, after the first successful efi_smbios_register(), which
 * efi_init_obj_list() calls before anything in this firmware changes the CPU clock or starts a core.
 */
#include <config.h>
#include <button.h>
#include <dm.h>
#include <efi_loader.h>
#include <mmc.h>
#include <stdio.h>
#include <sysreset.h>
#include <time.h>
#include <video.h>
#include <asm/global_data.h>
#include <asm/io.h>
#include <dm/ofnode.h>
#include <linux/delay.h>
#include "menu_assets.h"

DECLARE_GLOBAL_DATA_PTR;

#define PMC_CNTRL	0x7000e400UL
#define PMC_SCRATCH0	0x7000e450UL
#define MAIN_RST	0x00000010U
#define RECOVERY_MODE	0x80000000U
#define BOOTLOADER_MODE	0x40000000U
#define BOOT_MODES	0xc0000002U
#define HIDREV		0x70000804UL
#define CHIP_T124	0x40
#define POLL_US		10000
#define TICK_MS		100

enum { WINDOWS, ANDROID, RECOVERY, FASTBOOT, REBOOT, OFF, ITEMS };
enum { SKIPPED = 0x100 };

efi_status_t __real_efi_smbios_register(void);

u32 mocha_menu_ran;
u32 mocha_menu_choice;

static u8 *mm_fb;
static int mm_stride, mm_wide;	/* mm_wide: 32 bits per pixel */

static u32 mm_native(u32 rgb)
{
	if (mm_wide)
		return rgb;
	return (rgb >> 8 & 0xf800) | (rgb >> 5 & 0x07e0) | (rgb >> 3 & 0x001f);
}

static void mm_put(int x, int y, u32 v)
{
	if ((unsigned int)x >= MENU_W || (unsigned int)y >= MENU_H)
		return;
	if (mm_wide)
		*(u32 *)(mm_fb + y * mm_stride + x * 4) = v;
	else
		*(u16 *)(mm_fb + y * mm_stride + x * 2) = v;
}

static void mm_rect(int x, int y, int w, int h, u32 rgb)
{
	u32 v = mm_native(rgb);
	int i, j;

	for (j = 0; j < h; j++)
		for (i = 0; i < w; i++)
			mm_put(x + i, y + j, v);
}

/* flip: 1 mirror left-right, 2 mirror top-bottom */
static void mm_blit(int id, int x, int y, u32 fg, u32 bg, int flip)
{
	const struct menu_sprite_info *s = &menu_sprites[id];
	const u8 *p = menu_blob + s->off, *end = p + s->len;
	u32 pal[16];
	int a, c, i = 0, j = 0;

	for (a = 0; a < 16; a++) {
		u32 v = 0;

		for (c = 0; c < 24; c += 8)
			v |= (((bg >> c & 255) * (15 - a) + (fg >> c & 255) * a + 7) / 15) << c;
		pal[a] = mm_native(v);
	}
	for (; p < end; p++) {
		int run = (*p >> 4) + 1;
		u32 v = pal[*p & 15];

		while (run--) {
			if (j >= s->h)
				return;
			mm_put(flip & 1 ? x + s->w - 1 - i : x + i, flip & 2 ? y + s->h - 1 - j : y + j, v);
			if (++i == s->w) {
				i = 0;
				j++;
			}
		}
	}
}

static void mm_rrect(int x, int y, int w, int h, int corner, u32 rgb, u32 outer)
{
	int r = menu_sprites[corner].w;

	mm_rect(x, y, w, h, rgb);
	mm_blit(corner, x, y, rgb, outer, 0);
	mm_blit(corner, x + w - r, y, rgb, outer, 1);
	mm_blit(corner, x, y + h - r, rgb, outer, 2);
	mm_blit(corner, x + w - r, y + h - r, rgb, outer, 3);
}

static void mm_centered(int id, int cx, int y, u32 fg, u32 bg)
{
	mm_blit(id, cx - menu_sprites[id].w / 2, y, fg, bg, 0);
}

static int mm_glyph(char ch)
{
	const char *set = MENU_GLYPHS;
	int i;

	for (i = 0; set[i]; i++)
		if (set[i] == ch)
			return S_G0 + i;
	return S_G0 + 11;	/* the space */
}

static void mm_glyphs(const char *s, int cx, int y)
{
	int w = 0, i;

	for (i = 0; s[i]; i++)
		w += menu_sprites[mm_glyph(s[i])].w;
	cx -= w / 2;
	for (i = 0; s[i]; i++) {
		mm_blit(mm_glyph(s[i]), cx, y, COL_TEXT, COL_BG, 0);
		cx += menu_sprites[mm_glyph(s[i])].w;
	}
}

static void mm_card(int y, int h, int sel, int icon, int name, int sub, int base_dy, int name_dy, int sub_dy)
{
	u32 bg = sel ? COL_SEL : COL_CARD, base = sel ? COL_SEL_TEXT : COL_BASE;

	mm_rrect(MENU_MARGIN, y, MENU_CW, h, C_CARD, bg, COL_BG);
	mm_rrect(L_BASE_X, y + base_dy, L_BASE, L_BASE, C_BASE, base, bg);
	mm_blit(icon, L_BASE_X + (L_BASE - menu_sprites[icon].w) / 2, y + base_dy + (L_BASE - menu_sprites[icon].h) / 2,
	     sel ? COL_SEL_DARK : COL_BASE_FG, base, 0);
	mm_blit(name, L_NAME_X, y + name_dy, sel ? COL_SEL_TEXT : COL_TEXT, bg, 0);
	mm_blit(sub, L_NAME_X, y + sub_dy, sel ? COL_SEL_SUB : COL_DIM, bg, 0);
}

static void mm_bar(int filled)
{
	int y = L_HERO_Y + L_BAR_DY;

	mm_rrect(L_BAR_X, y, L_BAR_W, L_BAR_H, C_BAR, COL_SEL_DARK, COL_SEL);
	if (filled >= 2 * L_BAR_R)
		mm_rrect(L_BAR_X, y, filled, L_BAR_H, C_BAR, COL_SEL_TEXT, COL_SEL_DARK);
}

static void mm_digit(int secs)
{
	mm_rect(L_DIGIT_CX - 60, L_HERO_Y + L_DIGIT_DY, 120, L_SEC_DY - L_DIGIT_DY, COL_SEL);
	mm_centered(S_D1 + secs - 1, L_DIGIT_CX, L_HERO_Y + L_DIGIT_DY, COL_SEL_TEXT, COL_SEL);
	/* the digit's box reaches into the next line, so that line is drawn again */
	mm_centered(S_T_SEC, L_DIGIT_CX, L_HERO_Y + L_SEC_DY, COL_SEL_SUB, COL_SEL);
}

/* secs 0: no countdown shown */
static void mm_item(int i, int sel, int secs, int filled)
{
	static const u8 icon[] = { S_I_REC, S_I_FB, S_I_RB, S_I_OFF }, label[] = { S_T_REC, S_T_FB, S_T_RB, S_T_OFF };

	if (i == WINDOWS) {
		mm_card(L_HERO_Y, L_HERO_H, sel, S_I_WIN, S_T_WIN, S_T_WINSUB, L_HERO_BASE_DY, L_HERO_NAME_DY, L_HERO_SUB_DY);
		if (secs) {
			mm_digit(secs);
			mm_bar(filled);
		}
	} else if (i == ANDROID) {
		mm_card(L_AND_Y, L_AND_H, sel, S_I_AND, S_T_AND, S_T_ANDSUB, L_AND_BASE_DY, L_AND_NAME_DY, L_AND_SUB_DY);
	} else {
		int x = MENU_MARGIN + (i - 2) * (L_TILE_W + L_TILE_GAP);
		u32 bg = sel ? COL_SEL : COL_CARD, fg = sel ? COL_SEL_TEXT : COL_TILE_FG;

		mm_rrect(x, L_TILE_Y, L_TILE_W, L_TILE_H, C_TILE, bg, COL_BG);
		mm_centered(icon[i - 2], x + L_TILE_W / 2, L_TILE_Y + L_TILE_ICON_DY, fg, bg);
		mm_centered(label[i - 2], x + L_TILE_W / 2, L_TILE_Y + L_TILE_TEXT_DY, fg, bg);
	}
}

static void mm_message(int id)
{
	mm_rect(0, L_MSG_Y, MENU_W, L_MSG_H, COL_BG);
	if (id >= 0)
		mm_centered(id, MENU_W / 2, L_MSG_Y, id == S_MSG_OFFFAIL ? COL_RED : COL_DIM, COL_BG);
}

/* 1 a card is in the slot, 0 none, 2 not known */
noinline int mocha_menu_card(void)
{
	ofnode sd = ofnode_path("/sdhci@700b0400");
	struct udevice *host;
	struct mmc *mmc;

	if (!ofnode_valid(sd) || uclass_get_device_by_ofnode(UCLASS_MMC, sd, &host))
		return 2;
	mmc = mmc_get_mmc_dev(host);
	if (!mmc)
		return 2;
	return mmc_getcd(mmc) ? 1 : 0;
}

/* installed memory in hundredths of a GiB */
noinline u32 mocha_menu_ram(void)
{
	return (u32)(((u64)gd->ram_size * 100 + (1U << 29)) >> 30);
}

static void mm_frame(void)
{
	static const u8 label[] = { S_L_CPU, S_L_MEM, S_L_CARD }, card_text[] = { S_V_NO, S_V_IN, S_V_UNKNOWN };
	int pill = MENU_MARGIN + MENU_CW - L_PILL_W, i;
	u32 ram = mocha_menu_ram();
	char buf[24];

	mm_rect(0, 0, MENU_W, MENU_H, COL_BG);
	mm_blit(S_T_MOCHA, L_TITLE_X, L_TITLE_Y, COL_TEXT, COL_BG, 0);
	mm_blit(S_T_UEFI, L_TITLE_X, L_UEFI_Y, COL_DIM, COL_BG, 0);
	mm_rrect(pill, L_PILL_Y, L_PILL_W, L_PILL_H, C_PILL, COL_PILL, COL_BG);
	mm_centered(S_T_VER, pill + L_PILL_W / 2, L_PILL_Y + (L_PILL_H - menu_sprites[S_T_VER].h) / 2, COL_SEL_SUB, COL_PILL);
	mm_rect(MENU_MARGIN, L_LINE_Y, MENU_CW, L_LINE_H, COL_LINE);
	for (i = 0; i < 3; i++)
		mm_centered(label[i], MENU_MARGIN + i * L_STAT_W + L_STAT_W / 2, L_STAT_LABEL_Y, COL_DIM, COL_BG);
	mm_centered((readl((void *)HIDREV) >> 8 & 0xff) == CHIP_T124 ? S_V_K1 : S_V_UNKNOWN, MENU_MARGIN + L_STAT_W / 2,
		    L_STAT_VALUE_Y, COL_TEXT, COL_BG);
	snprintf(buf, sizeof(buf), "%u.%02u GB", ram / 100, ram % 100);
	mm_glyphs(buf, MENU_MARGIN + L_STAT_W + L_STAT_W / 2, L_STAT_VALUE_Y);
	mm_centered(card_text[mocha_menu_card()], MENU_MARGIN + 2 * L_STAT_W + L_STAT_W / 2, L_STAT_VALUE_Y, COL_TEXT, COL_BG);
	mm_centered(S_HINT, MENU_W / 2, L_HINT_Y, COL_DIM, COL_BG);
}

static void mm_reset_with(u32 mode)
{
	writel((readl((void *)PMC_SCRATCH0) & ~BOOT_MODES) | mode, (void *)PMC_SCRATCH0);
	writel(readl((void *)PMC_CNTRL) | MAIN_RST, (void *)PMC_CNTRL);
	for (;;)
		;
}

noinline void mocha_menu(void)
{
	static const char *const names[3] = { "Volume Down", "Volume Up", "Power" };
	struct udevice *vid, *key[3] = { NULL, NULL, NULL };
	struct video_priv *priv;
	int armed[3] = { 0, 0, 0 }, sel = WINDOWS, counting = 1, shown = MENU_COUNT, ticks = 0, i;
	ulong start;

	mocha_menu_choice = SKIPPED;
	if (uclass_first_device_err(UCLASS_VIDEO, &vid))
		return;
	priv = dev_get_uclass_priv(vid);
	if (!priv->fb || priv->xsize != MENU_W || priv->ysize != MENU_H ||
	    (priv->bpix != VIDEO_BPP32 && priv->bpix != VIDEO_BPP16))
		return;
	mm_fb = priv->fb;
	mm_stride = priv->line_length;
	mm_wide = priv->bpix == VIDEO_BPP32;
	for (i = 0; i < 3; i++)
		if (button_get_by_label(names[i], &key[i]))
			key[i] = NULL;

	mm_frame();
	for (i = 0; i < ITEMS; i++)
		mm_item(i, i == sel, i == WINDOWS ? shown : 0, L_BAR_W);
	video_sync_all();
	start = get_timer(0);

	for (;;) {
		int press = -1, was = sel;

		udelay(POLL_US);
		for (i = 0; i < 3; i++) {
			int down = key[i] && button_get_state(key[i]) == BUTTON_ON;

			if (!down)
				armed[i] = 1;
			else if (armed[i] && press < 0) {
				armed[i] = 0;
				press = i;
			}
		}
		if (counting) {
			ulong ms = get_timer(start);

			if (press >= 0) {
				counting = 0;
				mm_item(WINDOWS, 1, 0, 0);
				mm_message(S_MSG_STOP);
				video_sync_all();
				continue;
			}
			if (ms >= MENU_COUNT * 1000)
				break;
			if ((int)(ms / TICK_MS) != ticks) {
				int left = MENU_COUNT - ms / 1000;

				ticks = ms / TICK_MS;
				if (left != shown) {
					shown = left;
					mm_digit(shown);
				}
				mm_bar(L_BAR_W - (int)(ms * L_BAR_W / (MENU_COUNT * 1000)));
				video_sync_all();
			}
			continue;
		}
		if (press < 0)
			continue;
		if (press == 0)
			sel = (sel + 1) % ITEMS;
		else if (press == 1)
			sel = (sel + ITEMS - 1) % ITEMS;
		else if (sel == WINDOWS)
			break;
		else if (sel == OFF) {
			mocha_menu_choice = OFF;
			sysreset_walk(SYSRESET_POWER_OFF);
			mm_message(S_MSG_OFFFAIL);
			video_sync_all();
			continue;
		} else {
			mocha_menu_choice = sel;
			mm_reset_with(sel == RECOVERY ? RECOVERY_MODE : sel == FASTBOOT ? BOOTLOADER_MODE : 0);
		}
		if (sel != was) {
			mm_message(-1);
			mm_item(was, 0, 0, 0);
			mm_item(sel, 1, 0, 0);
			video_sync_all();
		}
	}
	mocha_menu_choice = WINDOWS;
	mm_rect(0, 0, MENU_W, MENU_H, 0);
	video_sync_all();
}

efi_status_t __wrap_efi_smbios_register(void)
{
	efi_status_t ret = __real_efi_smbios_register();

	if (ret == EFI_SUCCESS && !mocha_menu_ran) {
		mocha_menu_ran = 1;
		mocha_menu();
	}
	return ret;
}
