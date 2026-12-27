/* SPDX-License-Identifier: GPL-2.0+ */
/*
 * Mocha: take the panel down the way the vendor's kernel does before every reset and every power-off.
 *
 * The panel has two driver chips, one on each DSI link. If its supplies go while a picture is on it, that picture stays in
 * the glass as a charge: the pixels are cut off from the chips and keep their voltage. It is seen for minutes afterwards,
 * under whatever is shown then, and the picture flickers. The vendor's tree has the commands against that
 * (nvidia,dsi-suspend-cmd in panel-s-wqxga-7-9-x6.dtsi) and its driver the steps around them (tegra_dc_dsi_disable() in
 * drivers/video/tegra/dc/dsi.c, dsi_s_wqxga_7_9_disable() in panel-s-wqxga-7-9-x6.c). In that order:
 *
 *   backlight off; the display controller stops at the end of a frame; the links stop, are switched off and on again and
 *   send only commands, at low speed; "display off" to both, 100 ms; "enter sleep" to both, 150 ms; the links off;
 *   reset low, 10 ms, VSN off, 10 ms, VSP off, 10 ms.
 *
 * One step is ours: before the controller stops, it sends black for three frames. That discharges the pixels even if the
 * panel should not take the commands. VDDIO stays on: a reset of the board does not switch it, a power-off does.
 *
 * Used in three places: panel.c (the menu, the start-up of the display, and Windows' ResetSystem). There is one copy of the
 * code in each, because that of ResetSystem runs at other addresses, without the rest of the firmware. Nothing here waits
 * for ever, and a block whose clock is off or which is held in reset is not touched: that would hang the chip.
 */
#ifndef MOCHA_PANEL_OFF_H
#define MOCHA_PANEL_OFF_H

#include <asm/io.h>
#include <asm/arch/clock.h>
#include <asm/arch-tegra/clk_rst.h>
#include <asm/arch-tegra/dc.h>
#include <mipi_display.h>
#include "dsi.h"		/* drivers/video/tegra */

#define PANEL_DC	0x54200000UL
#define PANEL_DC_OUT	0x54201000UL	/* the page with DISP_WIN_OPTIONS and WIN_OPTIONS */
#define PANEL_DSI_A	0x54300000UL
#define PANEL_DSI_B	0x54400000UL
#define PANEL_GPIO	0x6000d000UL

/* pins: mode register of the port, bit; how much is driven is 0x10 behind it, the level 0x20 */
#define PIN_RESET	0x10c, 3	/* H3, low holds the panel in reset */
#define PIN_VSP		0x200, 4	/* I4 */
#define PIN_VSN		0x408, 2	/* S2 */
#define PIN_LIGHT	0x60c, 4	/* BB4, the backlight chip */

#define PANEL_BLACK_MS	50	/* three frames of 16.7 ms */
#define PANEL_STOP_MS	34	/* two: the controller stops at the end of the one it is in */
#define PANEL_TRIES	20	/* ms */

struct panel_at {
	void *clocks, *gpio;
	void *dc, *dc_out;	/* dc NULL: the display controller has no power */
	void *dsi[2];
	void *timer;		/* for wait() */
	void (*wait)(void *timer, u32 ms);
};

static __always_inline void panel_pin_low(const struct panel_at *at, u32 port, u32 bit)
{
	void *p = at->gpio + port;

	writel(readl(p + 0x20) & ~BIT(bit), p + 0x20);
	writel(readl(p + 0x10) | BIT(bit), p + 0x10);
	writel(readl(p) | BIT(bit), p);
}

static __always_inline int panel_alive(const struct panel_at *at, u32 id)
{
	struct clk_rst_ctlr *c = at->clocks;

	return (readl(&c->crc_clk_out_enb[PERIPH_REG(id)]) & PERIPH_MASK(id)) &&
	       !(readl(&c->crc_rst_dev[PERIPH_REG(id)]) & PERIPH_MASK(id));
}

static __always_inline void panel_picture_off(const struct panel_at *at)
{
	struct dc_ctlr *dc = at->dc, *out = at->dc_out - (PANEL_DC_OUT - PANEL_DC);

	writel(WINDOW_A_SELECT | WINDOW_B_SELECT | WINDOW_C_SELECT, &dc->cmd.disp_win_header);
	writel(0, &out->win.win_opt);
	writel(GENERAL_UPDATE | WIN_A_UPDATE | WIN_B_UPDATE | WIN_C_UPDATE, &dc->cmd.state_ctrl);
	writel(GENERAL_ACT_REQ | WIN_A_ACT_REQ | WIN_B_ACT_REQ | WIN_C_ACT_REQ, &dc->cmd.state_ctrl);
	at->wait(at->timer, PANEL_BLACK_MS);

	writel(CTRL_MODE_STOP << CTRL_MODE_SHIFT, &dc->cmd.disp_cmd);
	writel(0, &out->disp.disp_win_opt);
	writel(GENERAL_UPDATE, &dc->cmd.state_ctrl);
	writel(GENERAL_ACT_REQ, &dc->cmd.state_ctrl);
	at->wait(at->timer, PANEL_STOP_MS);
}

static __always_inline void panel_link_power(const struct panel_at *at, u32 on)
{
	int i;

	for (i = 0; i < 2; i++)
		writel(on, &((struct dsi_ctlr *)at->dsi[i])->misc.dsi_pwr_ctrl);
}

/* one command without a parameter to both driver chips */
static __always_inline void panel_command(const struct panel_at *at, u32 command)
{
	struct dsi_misc_reg *link;
	int i, n;

	for (i = 0; i < 2; i++) {
		link = &((struct dsi_ctlr *)at->dsi[i])->misc;
		writel(MIPI_DSI_DCS_SHORT_WRITE | command << 8, &link->dsi_wr_data);
		writel(DSI_TRIGGER_HOST, &link->dsi_trigger);
	}
	for (i = 0; i < 2; i++) {
		link = &((struct dsi_ctlr *)at->dsi[i])->misc;
		for (n = 0; n < PANEL_TRIES && (readl(&link->dsi_trigger) & DSI_TRIGGER_HOST); n++)
			at->wait(at->timer, 1);
	}
}

/* from any state in which the display may be, also the boot loader's; the panel keeps its supplies */
static __always_inline void panel_sleep(const struct panel_at *at)
{
	struct dsi_misc_reg *link;
	int i, n;

	panel_pin_low(at, PIN_LIGHT);
	if (at->dc && panel_alive(at, PERIPH_ID_DISP1))
		panel_picture_off(at);
	if (!panel_alive(at, PERIPH_ID_DSI) || !panel_alive(at, PERIPH_ID_DSIB))
		return;
	for (i = 0; i < 2; i++) {
		link = &((struct dsi_ctlr *)at->dsi[i])->misc;
		writel(readl(&link->dsi_ctrl) & ~DSI_CONTROL_VIDEO_ENABLE, &link->dsi_ctrl);
		for (n = 0; n < PANEL_TRIES && !(readl(&link->dsi_status) & DSI_STATUS_IDLE); n++)
			at->wait(at->timer, 1);
	}
	panel_link_power(at, 0);
	at->wait(at->timer, 1);
	panel_link_power(at, DSI_POWER_CONTROL_ENABLE);
	at->wait(at->timer, 5);
	for (i = 0; i < 2; i++) {	/* as tegra_dsi_host_transfer() does for the commands that switch the panel on */
		link = &((struct dsi_ctlr *)at->dsi[i])->misc;
		writel(0, &link->dsi_trigger);
		writel(DSI_HOST_CONTROL_FIFO_RESET, &link->host_dsi_ctrl);
		at->wait(at->timer, 1);
		writel(DSI_HOST_CONTROL_CRC_RESET | DSI_HOST_CONTROL_TX_TRIG_HOST | DSI_HOST_CONTROL_CS | DSI_HOST_CONTROL_ECC,
		       &link->host_dsi_ctrl);
		writel(DSI_CONTROL_LANES(0) | DSI_CONTROL_HOST_ENABLE, &link->dsi_ctrl);
	}
	panel_command(at, MIPI_DCS_SET_DISPLAY_OFF);
	at->wait(at->timer, 100);
	panel_command(at, MIPI_DCS_ENTER_SLEEP_MODE);
	at->wait(at->timer, 150);
	panel_link_power(at, 0);
}

static __always_inline void panel_supplies_off(const struct panel_at *at)
{
	panel_pin_low(at, PIN_RESET);
	at->wait(at->timer, 10);
	panel_pin_low(at, PIN_VSN);
	at->wait(at->timer, 10);
	panel_pin_low(at, PIN_VSP);
	at->wait(at->timer, 10);
}

#endif
