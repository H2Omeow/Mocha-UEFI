/* SPDX-License-Identifier: GPL-2.0 */
/*
 * The GPU's power: rail, clamp, reset, and the memory controller's hold on it. The order is the stock one
 * (arch/arm/mach-tegra/powergate-t12x.c), run on the board in every step from ../../gpu-power-on on.
 *
 * The rail is register 0x28 of the power chip (TPS65913 at 0x58 on I2C5). The controller is used as U-Boot left it, in
 * packet mode with empty queues, and is left the same way: the firmware's shutdown service uses it once Windows is gone.
 * The packets are those of U-Boot's tegra_i2c.c. The voltage register 0x2b is only read: 0x42, 1.10 V.
 */
#include "regs.h"

#define I2C_CNFG		0x00
#define   I2C_PACKETS		(1u << 11 | 1u << 10)	/* the newer state machine, packet mode */
#define   I2C_SEND		(1u << 9)		/* a transfer without packets is under way */
#define I2C_TX			0x50
#define I2C_RX			0x54
#define I2C_FIFO_CONTROL	0x5c
#define I2C_FIFO_STATUS		0x60
#define   I2C_EMPTY		(8u << 4)		/* room for 8 words to send, none received */
#define I2C_STATUS		0x68
#define   I2C_DONE		(1u << 7)
#define   I2C_REFUSED		(1u << 3 | 1u << 2)	/* no answer, or another master */
#define I2C_READ		(1u << 19)
#define I2C_REPEAT		(1u << 16)
#define CHIP			(0x58u << 1)
#define I2C_US			10000

#define CHIP_RAIL		0x28
#define CHIP_VOLTS		0x2b
#define CHIP_POWER		0x44
#define VOLTS			0x42

static int bus_free(struct gk20a *g)
{
	if (!(gk_soc(g, GK_CAR, CAR_ENB_H) & CAR_H_I2C5) || (gk_soc(g, GK_CAR, CAR_RST_H) & CAR_H_I2C5))
		return 0;
	return (gk_soc(g, GK_I2C, I2C_CNFG) & (I2C_PACKETS | I2C_SEND)) == I2C_PACKETS &&
	       (gk_soc(g, GK_I2C, I2C_FIFO_STATUS) & 0xff) == I2C_EMPTY;
}

/* Waits for bits of a register of the controller, but not after it was refused. */
static int bus_wait(struct gk20a *g, u32 r, u32 mask, u32 want, int any)
{
	u64 end = gk_now(g) + I2C_US;
	u32 v, status;
	int late;

	for (;;) {
		late = gk_now(g) >= end;
		status = gk_soc(g, GK_I2C, I2C_STATUS);
		v = r == I2C_STATUS ? status : gk_soc(g, GK_I2C, r);
		if (status & I2C_REFUSED) {
			gk_say(g, "I2CR", r, status);
			return GK_BUS;
		}
		if (any ? (v & mask) != 0 : (v & mask) == want)
			return GK_OK;
		if (late) {
			gk_say(g, "I2CL", r, status);
			return GK_BUS;
		}
		gk_wait(g, 10);
	}
}

static int bus_packet(struct gk20a *g, u32 address, u32 bytes, u32 *data)
{
	int e;

	gk_soc_put(g, GK_I2C, I2C_STATUS, gk_soc(g, GK_I2C, I2C_STATUS));
	gk_soc_put(g, GK_I2C, I2C_TX, 1u << 4 | 1u << 16);
	gk_soc_put(g, GK_I2C, I2C_TX, bytes - 1);
	gk_soc_put(g, GK_I2C, I2C_TX, address);
	if (address & I2C_READ) {
		e = bus_wait(g, I2C_FIFO_STATUS, 0xf, 0, 1);
		if (!e)
			*data = gk_soc(g, GK_I2C, I2C_RX) & 0xff;
	} else {
		gk_soc_put(g, GK_I2C, I2C_TX, *data);
		e = bus_wait(g, I2C_FIFO_STATUS, 0xf0, I2C_EMPTY, 0);
	}
	if (!e)
		e = bus_wait(g, I2C_STATUS, I2C_DONE, I2C_DONE, 0);
	if (e)					/* leave empty queues behind */
		gk_soc_put(g, GK_I2C, I2C_FIFO_CONTROL, gk_soc(g, GK_I2C, I2C_FIFO_CONTROL) | 3);
	return e;
}

static int chip_read(struct gk20a *g, u32 r, u32 *value)
{
	int e;

	if (!bus_free(g)) {
		gk_say(g, "I2CB", gk_soc(g, GK_I2C, I2C_CNFG), gk_soc(g, GK_I2C, I2C_FIFO_STATUS));
		return GK_BUS;
	}
	e = bus_packet(g, CHIP | I2C_REPEAT, 1, &r);
	return e ? e : bus_packet(g, CHIP | 1 | I2C_READ, 1, value);
}

static int chip_write(struct gk20a *g, u32 r, u32 value)
{
	u32 data = r | value << 8;

	return bus_free(g) ? bus_packet(g, CHIP, 2, &data) : GK_BUS;
}

/* The memory controller has finished everything of the GPU's: the word stands still and has the bit. */
static int held(struct gk20a *g, int rounds)
{
	u32 first = 0;
	int i;

	for (rounds *= 100; rounds; --rounds) {
		gk_wait(g, 10);
		first = gk_soc(g, GK_MC, MC_HOTRESET_STAT_1);
		for (i = 0; i < 5; ++i)
			if (gk_soc(g, GK_MC, MC_HOTRESET_STAT_1) != first)
				break;
		if (i == 5 && (first & MC_GPU))
			return 1;
	}
	gk_say(g, "HOLD", first, 0);
	return 0;
}

static void hold(struct gk20a *g, int on)
{
	u32 v = gk_soc(g, GK_MC, MC_HOTRESET_CTRL_1);

	gk_soc_put(g, GK_MC, MC_HOTRESET_CTRL_1, on ? v | MC_GPU : v & ~MC_GPU);
}

struct state { u32 clamp, enabled, reset, clock, held, power, rail, volts; };

static int look(struct gk20a *g, struct state *s)
{
	int e;

	s->clamp = gk_soc(g, GK_PMC, PMC_GPU_RG);
	s->enabled = gk_soc(g, GK_CAR, CAR_ENB_X) & CAR_X_GPU;
	s->reset = gk_soc(g, GK_CAR, CAR_RST_X) & CAR_X_GPU;
	s->clock = gk_soc(g, GK_CAR, CAR_PLLP_OUTC);
	s->held = gk_soc(g, GK_MC, MC_HOTRESET_CTRL_1) & MC_GPU;
	e = chip_read(g, CHIP_POWER, &s->power);
	if (!e)
		e = chip_read(g, CHIP_RAIL, &s->rail);
	if (!e)
		e = chip_read(g, CHIP_VOLTS, &s->volts);
	gk_say(g, "SOC ", (s->clamp & 0xff) | s->enabled | s->reset << 1 | s->held << 8, s->clock);
	gk_say(g, "CHIP", e, s->power << 16 | s->rail << 8 | s->volts);
	return e;
}

static int is_off(const struct state *s)
{
	return s->clamp == 1 && s->enabled && !s->reset && s->clock == CAR_PWR_OFF && !s->held && !s->rail;
}

static int up(struct gk20a *g)
{
	u32 rail = 0, volts = 0;
	int e;

	hold(g, 1);
	if (!held(g, 1) || !(gk_soc(g, GK_MC, MC_HOTRESET_CTRL_1) & MC_GPU))
		return GK_POWER;
	gk_soc_put(g, GK_CAR, CAR_RST_X_SET, CAR_X_GPU);
	if (!(gk_soc(g, GK_CAR, CAR_RST_X) & CAR_X_GPU))
		return GK_POWER;
	gk_soc_put(g, GK_CAR, CAR_PLLP_OUTC, CAR_PWR_204);
	if (gk_soc(g, GK_CAR, CAR_PLLP_OUTC) != CAR_PWR_204)
		return GK_POWER;
	e = chip_write(g, CHIP_RAIL, 1);
	gk_wait(g, 5000);
	if (!e)
		e = chip_read(g, CHIP_RAIL, &rail);
	if (!e)
		e = chip_read(g, CHIP_VOLTS, &volts);
	gk_say(g, "RAIL", e, rail << 8 | volts);
	if (e)
		return e;
	if ((rail & 3) != 1 || !(rail & 0x30) || volts != VOLTS)
		return GK_POWER;
	gk_wait(g, 10);
	gk_soc_put(g, GK_PMC, PMC_GPU_RG, 0);
	if (gk_soc(g, GK_PMC, PMC_GPU_RG))
		return GK_POWER;
	gk_wait(g, 10);
	gk_soc_put(g, GK_CAR, CAR_RST_X_CLR, CAR_X_GPU);
	if (gk_soc(g, GK_CAR, CAR_RST_X) & CAR_X_GPU)
		return GK_POWER;
	gk_wait(g, 10);
	hold(g, 0);
	if (gk_soc(g, GK_MC, MC_HOTRESET_CTRL_1) & MC_GPU)
		return GK_POWER;
	gk_wait(g, 10);
	g->on = 1;
	g->boot0 = gk_rd(g, mc_boot_0_r());
	gk_say(g, "BOOT", g->boot0, 0);
	return (g->boot0 >> 20 & 0x1ff) == 0x0ea ? GK_OK : GK_CHIP;
}

static void power_down(struct gk20a *g, int bus);

static int power_up(struct gk20a *g)
{
	struct state s;
	int e;

	gk_at(g, GK_AT_STATE);
	e = look(g, &s);
	if (e)
		return e;
	if (!is_off(&s) && s.enabled) {			/* left on: a crash, or a start that was given up */
		power_down(g, 1);
		e = look(g, &s);
		if (e)
			return e;
	}
	if (!is_off(&s) || (s.power & 0x20) || s.volts != VOLTS)
		return GK_START_STATE;
	gk_at(g, GK_AT_POWER);
	e = up(g);
	if (e)
		power_down(g, 1);
	return e;
}

/* From "off" to a GPU that says who it is; or it is off again. Other drivers use the bus, too: from the first word to the
 * last it belongs to one of them. */
int gk_power_up(struct gk20a *g)
{
	int e;

	if (!g->os.bus(g->os.context, 1)) {
		gk_at(g, GK_AT_STATE);
		gk_say(g, "LOCK", 1, 0);
		return GK_BUS;
	}
	e = power_up(g);
	g->os.bus(g->os.context, 0);
	return e;
}

/* Every step is taken whatever the one before it came to. */
static void power_down(struct gk20a *g, int bus)
{
	int quiet, e;

	g->on = 0;
	hold(g, 1);
	quiet = held(g, 50);
	gk_wait(g, 10);
	gk_soc_put(g, GK_PMC, PMC_GPU_RG, 1);
	gk_wait(g, 10);
	gk_soc_put(g, GK_CAR, CAR_RST_X_SET, CAR_X_GPU);
	gk_wait(g, 10);
	e = bus ? chip_write(g, CHIP_RAIL, 0) : GK_BUS;
	gk_wait(g, 5000);
	gk_soc_put(g, GK_CAR, CAR_PLLP_OUTC, CAR_PWR_OFF);
	gk_soc_put(g, GK_CAR, CAR_RST_X_CLR, CAR_X_GPU);
	hold(g, 0);
	gk_say(g, "OFF ", quiet, e);
}

/* From anywhere to "off". If somebody keeps the bus for good, all but the rail is switched off: behind the clamp and in reset
 * the GPU does nothing, and the next start finds it like this and tries again. */
void gk_power_down(struct gk20a *g)
{
	int bus = g->os.bus(g->os.context, 1);

	if (!bus)
		gk_say(g, "LOCK", 0, 0);
	power_down(g, bus);
	if (bus)
		g->os.bus(g->os.context, 0);
}
