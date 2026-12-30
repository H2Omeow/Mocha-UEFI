/* The simulated chips of ../../touch/tests/test_decoder.c, with a bus on which answers can be missing and chips that differ from
 * the ones this firmware was written with. Host only. check.py builds it: alone, and on the packet engine of the platform.
 *
 *   (no argument)   all checks
 *   traffic NAME    every transfer of one start, for the comparison with the decoder before */
#include <assert.h>
#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#define main old_main
#define mocha_touch_boot_xfer chip_xfer
#include "test_decoder.c"
#undef main
#undef mocha_touch_boot_xfer

/* ---- the screen ---- */
static char screen[4096];
static unsigned int screen_at;

int screen_printf(const char *format, ...)
{
	va_list args;
	int n;

	if (screen_at > sizeof(screen) - 512) screen_at = 0; /* the checks from before never clear it */
	va_start(args, format);
	n = vsnprintf(screen + screen_at, sizeof(screen) - screen_at, format, args);
	va_end(args);
	assert(n >= 0 && screen_at + n < sizeof(screen));
	screen_at += n;
	return n;
}
int screen_puts(const char *text) { return screen_printf("%s", text); } /* U-Boot's puts adds no line end */
static int shown(const char *text) { return strstr(screen, text) != NULL; }

/* ---- the bus ---- */
static unsigned int transfers, others, resets_of_chip, first_setting;
static unsigned int silent_from, silent_for, silent_every, fault_at;
static int fault, quiet, also_at, log_traffic, ctrl28_keeps;
static unsigned char boot_page;
static const unsigned char *q5_is;

int mocha_touch_platform_fault(void) { return fault; }

int mocha_touch_boot_xfer(void *ctx, unsigned char a, const unsigned char *w, unsigned nw, unsigned char *r, unsigned nr)
{
	unsigned int i, reg;
	int ret;

	if (fault) return -ENODEV;                       /* the platform sends nothing after a fault */
	assert(++transfers < 200000);
	if (log_traffic) {
		printf("%02x w", a);
		for (i = 0; i < nw; ++i) printf(" %02x", w[i]);
		printf(" r %u\n", nr);
	}
	if (a != 0x20 && a != 0x4a) {
		assert(!nw && nr == 1 && a >= 8 && a <= 0x77);   /* only asked who is there */
		++others;
#ifdef MOCHA_TOUCH_INTEGRATION
		assert(mt_transfer(a, 0, 0, r, 1, 1) == -ENXIO);
#endif
		return a == also_at ? 0 : -ENXIO;
	}
	if (fault_at && transfers == fault_at) return fault = -EIO;
	if (quiet || (transfers > silent_from && transfers <= silent_from + silent_for) ||
	    (silent_every && !(transfers % silent_every))) return -ENXIO;
	if (a == 0x20 && have_syn) {
		if (nw == 2 && w[0] == 0xff) boot_page = w[1];
		reg = boot_page * 256U + w[0];
		if (nw == 2 && !nr && reg == 0x18) {             /* F01 command: reset */
			assert(w[1] == 1);
			++resets_of_chip;
			return 0;
		}
		if (syn_f12 && q5_is && reg == 0x45 && nr == 5) { memcpy(r, q5_is, 5); return 0; }
		/* what stands there is something else than the limits */
		if (syn_f12 && q5_is && !(q5_is[2] & 1) && reg == 0x51 && nr == 4) { memset(r, 3, 4); return 0; }
	}
	/* a write that sets something in the chip, no selection of a page or of a place to read */
	if (!first_setting && !nr && !(a == 0x20 && w[0] == 0xff) && !(nw == 10 && w[5] == 0x51)) first_setting = transfers;
	ret = chip_xfer(ctx, a, w, nw, r, nr);
	if (!ret && a == 0x20 && nw == 2 && syn_f12 && ctrl28_keeps && boot_page == 0 && w[0] == test_f12_ctrl28)
		syn[test_f12_ctrl28] &= ctrl28_keeps;
	return ret ? -ENXIO : 0;
}

static void fresh(void)
{
	reset_fixture();
	transfers = others = resets_of_chip = first_setting = silent_from = silent_for = silent_every = fault_at = 0;
	fault = quiet = also_at = ctrl28_keeps = 0;
	boot_page = 0;
	q5_is = NULL;
	screen_at = 0;
	screen[0] = 0;
}

/* ---- the chips ---- */
static const char *const chips[] = { "s7040-f12", "synaptics-f11", "1664t", "1066t", "1664t-hid", "t9", "asleep", "gesture" };
enum { CHIPS = sizeof(chips) / sizeof(chips[0]) };

static void put_in(unsigned int chip)
{
	fresh();
	if (chip == 0) {                                         /* its F01 query registers apart from the others: it has a name */
		setup_syn(1);
		syn[0xe9] = 0x90; syn[0x90] = 1;
		memcpy(syn + 0x9b, "S7040 test", 10);
	}
	else if (chip == 1) setup_syn(0);
	else if (chip == 7) setup_mxt_gesture(0);
	else {
		setup_mxt(chip == 5, chip == 4);
		if (chip == 3) { mxt[1] = 0x0b; mxt[2] = 0x12; update_mxt_crc(); }
		if (chip == 6) add_mxt_power();
	}
}

/* A finger down and up again through the decoder. */
static void a_touch(unsigned int chip)
{
	struct mocha_touch_sample s;

	if (chip > 1) return;                                    /* the old checks do this for Atmel's */
	irq = 1;
	syn[0x31] = 2; syn[0x60] = 1;
	if (chip == 0) { syn[0x61] = 0x26; syn[0x62] = 1; syn[0x63] = 0x45; syn[0x64] = 3; }
	else { syn[0x61] = 0x12; syn[0x62] = 0x34; syn[0x63] = 0x56; }
	assert(mocha_touch_poll(&s) == 1 && s.source == 1 && s.down && s.x == 0x126 && s.y == 0x345);
	assert(s.max_x == 1535 && s.max_y == 2047);
	syn[0x31] = 2; syn[0x60] = 0;
	assert(mocha_touch_poll(&s) == 1 && !s.down);
}

static void recognised(unsigned int chip)
{
	assert(!mocha_touch_decoder_init() && sealed == (chip < 2 ? 0x20 : 0x4a));
	assert(shown(chip < 2 ? "MTCH chip: Synaptics at 20" : "MTCH chip: Atmel maXTouch a4/") && !shown("not recognised"));
	a_touch(chip);
}

static void refused(const char *why)
{
	assert(mocha_touch_decoder_init() < 0 && !sealed);
	assert(shown("The system starts without touch") && shown("8 seconds") && boot_delay_ms >= 8000);
	if (!shown(why)) { fprintf(stderr, "wanted: %s\n%s", why, screen); assert(0); }
}

/* ---- the checks ---- */
static void test_missing_answers(void)
{
	unsigned int chip, all, i, n, set;

	for (chip = 0; chip < CHIPS; ++chip) {
		put_in(chip); recognised(chip);
		all = transfers;
		set = first_setting ? first_setting - 6 : all;   /* it asks for the other chip and reads before it writes */
		assert(set > 3 && set <= all);
		/* every place, as long as Xiaomi's driver bears it */
		for (i = 0; i < all; ++i) { put_in(chip); silent_from = i; silent_for = 9; recognised(chip); }
		/* so long that only another round helps; there is none once the chip is recognised and gets its settings */
		for (i = 0; i < all; ++i) {
			put_in(chip);
			silent_from = i; silent_for = 25;
			if (i < set) recognised(chip);
			else if (mocha_touch_decoder_init()) assert(!sealed && shown("The system starts without touch"));
		}
		for (n = 2; n < 40; ++n) { put_in(chip); silent_every = n; recognised(chip); }
	}
}

static void test_other_synaptics(void)
{
	static const unsigned char no8[] = { 0, 1, 0, 0x80, 0x10 }, no23[] = { 0, 1, 1, 0, 0x10 }, no28[] = { 0, 1, 1, 0x80, 0 };
	unsigned int i;

	put_in(0); syn[0x90] = 2; recognised(0);                  /* another maker number */
	for (i = 1; i < 6; ++i) { put_in(0); syn[0x30] = 0x80 | i; recognised(0); } /* it complains about its settings */
	for (i = 100; i < 3000; i += 100) { put_in(0); crc_busy_ms = i; recognised(0); }
	put_in(0); q5_is = no8; syn[0x51] = 1; syn[0x52] = 2; test_f12_ctrl28 = 0x52; recognised(0); /* no limits: the panel's */
	put_in(0); q5_is = no23; test_f12_ctrl28 = 0x52; recognised(0);
	put_in(0); q5_is = no28; recognised(0); assert(!syn[0x53]);
	put_in(0); ctrl28_keeps = 0x1f; recognised(0); assert(syn[0x53] == 0x1f);
	/* what the chip does not do is not wanted back after a reset either */
	reset_syn_controls(0x80); ignored_control = test_f12_ctrl28;
	{ struct mocha_touch_sample s; assert(!mocha_touch_poll(&s)); }
	a_touch(0);
	put_in(0); ctrl28_keeps = 0x0f; refused("F12 control 28");
	put_in(1); syn[0x56] = syn[0x57] = 0; recognised(1);
}

static void test_other_atmel(void)
{
	struct mocha_touch_sample s;

	put_in(2); mxt[1] = 0x99; update_mxt_crc(); recognised(2);
	put_in(2); mxt[0] = 0xa2; update_mxt_crc();
	assert(!mocha_touch_decoder_init() && shown("maXTouch a2/04"));
	put_in(2); mxt[8] = 0xf0; mxt[9] = 0; update_mxt_crc(); recognised(2); /* the count does not stand before the messages */
	messages[0][0] = 3; messages[0][1] = 0x80; messages[0][2] = 32; messages[0][4] = 64; queued = 1; irq = 1;
	assert(mocha_touch_poll(&s) == 1 && s.down && s.x == 32 && s.y == 64 && t5_reads == 1 && !t44_reads);
	put_in(2); mxt[25] ^= 1; refused("sum over the objects");
	put_in(2); mxt[6] = 0; refused("number of objects");
}

static void test_runtime_status(void)
{
	struct mocha_touch_sample s;
	const unsigned char bad[] = { 0x40, 0x06, 0x86, 0xc0, 0xc1 };
	unsigned int code, i;

	put_in(0); recognised(0);
	for (i = 0; i < sizeof(bad); ++i) {
		syn[0x30] = bad[i]; syn[0x31] = 2; irq = 1;
		assert(mocha_touch_poll(&s) < 0 && !reset_writes);
	}
	for (code = 0; code < 6; ++code) { syn[0x30] = code; a_touch(0); assert(!reset_writes); }
	for (code = 0; code < 6; ++code) {                        /* it was reset, and may complain too */
		put_in(0); recognised(0);
		reset_syn_controls(0x80 | code);
		assert(!mocha_touch_poll(&s) && reset_writes == 3 && syn[0x30] == code);
		a_touch(0);
	}
}

static void test_not_recognised(void)
{
	fresh(); refused("other addresses that answer: none");
	assert(others == 0x77 - 0x08 + 1 - 2 && shown("20 Synaptics: answers=0") && shown("4a Atmel: answers=0") && shown("no answer"));
	assert(boot_delay_ms < 12000);
	fresh(); also_at = 0x26; refused("other addresses that answer: 26\n");
	put_in(0); syn[0x30] = 0x40; refused("has no firmware (update mode)");
	assert(!others && shown("status 40") && shown("name 53 37 30 34 30") && resets_of_chip == 2 && !configuration_writes);
	put_in(0); syn[0xee] = 0x55; refused("list of functions");
	put_in(0); crc_busy_ms = 100000; refused("without end");
	put_in(0); syn[0xe3 + 5] = 0x55; refused("no touch function");
	assert(shown("name 53 37 30 34 30"));
	put_in(0); have_mxt = 1; setup_mxt(0, 0); refused("answers=");  /* both: which one belongs to the panel? */
	/* a fault of the bus: nothing is sent any more, whenever it comes */
	for (fresh(), fault_at = 1; fault_at < 60; ) {
		unsigned int at = fault_at;

		put_in(at & 1 ? 0 : 2); fault_at = at;
		if (mocha_touch_decoder_init()) assert(transfers == at && shown("fault of the bus: -5") && boot_delay_ms == 8000);
		else assert(transfers < at);
		fault_at = at + 1;
	}
}

int main(int argc, char **argv)
{
	unsigned int chip;

	if (argc == 3 && !strcmp(argv[1], "traffic")) {
		for (chip = 0; chip < CHIPS && strcmp(chips[chip], argv[2]); ++chip) ;
		assert(chip < CHIPS);
		put_in(chip);
		log_traffic = 1;
		assert(!mocha_touch_decoder_init());
		return 0;
	}
	if (argc == 3 && !strcmp(argv[1], "screen")) {
		fresh();
		if (!strcmp(argv[2], "update")) { put_in(0); syn[0x30] = 0x40; }
		else if (!strcmp(argv[2], "sum")) { put_in(2); mxt[25] ^= 1; }
		else also_at = 0x26;
		assert(mocha_touch_decoder_init() < 0);
		fputs(screen, stdout);
		return 0;
	}
	/* the checks of the decoder before, as far as they still hold */
	fresh();
	test_syn(0); test_syn(1); test_syn_data15();
	test_mxt(0, 0); test_mxt(1, 0); test_mxt(0, 1); test_mxt(1, 1);
	test_mxt_edges(0, 0, 0); test_mxt_edges(1, 0, 0); test_mxt_edges(0, 1, 0); test_mxt_edges(1, 1, 0);
	test_mxt_edges(0, 0, 1); test_mxt_edges(1, 0, 1);
	test_mxt_t44_batch(); test_mxt_hid_short_reads(); test_mxt_power(0); test_mxt_power(1); test_mxt_gesture(0); test_mxt_gesture(1);
#ifdef MOCHA_TOUCH_INTEGRATION
	test_rmi_transport_plan();
#endif
	test_missing_answers();
	test_other_synaptics();
	test_other_atmel();
	test_runtime_status();
	test_not_recognised();
	puts("all right");
	return 0;
}
