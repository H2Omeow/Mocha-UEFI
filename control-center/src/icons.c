/* All pictures of the program except the sleeping cat girl, as shapes: they stay sharp at every size. */
#include "icons.h"

static void chip(float cx, float cy, float s, float inner) {    /* s: the body; pins outside of it */
	float b = s / 2, w = s * 0.135f, l = s * 0.24f, d = s * 0.31f, r = s * 0.05f;
	int i;
	for (i = -1; i <= 1; ++i) {
		float o = (float)i * d - w / 2;
		rrect(cx + o, cy - b - l, w, l + r * 3, r);
		rrect(cx + o, cy + b - r * 3, w, l + r * 3, r);
		rrect(cx - b - l, cy + o, l + r * 3, w, r);
		rrect(cx + b - r * 3, cy + o, l + r * 3, w, r);
	}
	rrect(cx - b, cy - b, s, s, s * 0.2f);
	if (inner > 0) {
		hole();
		rrect(cx - inner / 2, cy - inner / 2, inner, inner, inner * 0.14f);
	}
}
static void gear(float cx, float cy, float r, float in) {
	int i;
	for (i = 0; i < 8; ++i) {
		float a = (float)i * 45, w = 11.5f, t = 8.2f, q = r * 0.76f;
		if (i) line(cx + q * fcos(a - 22.5f + 5), cy + q * fsin(a - 22.5f + 5));
		else move(cx + q * fcos(a - 22.5f + 5), cy + q * fsin(a - 22.5f + 5));
		line(cx + q * fcos(a - w - 2), cy + q * fsin(a - w - 2));
		quad(cx + r * 0.99f * fcos(a - w), cy + r * 0.99f * fsin(a - w), cx + r * fcos(a - t), cy + r * fsin(a - t));
		line(cx + r * fcos(a + t), cy + r * fsin(a + t));
		quad(cx + r * 0.99f * fcos(a + w), cy + r * 0.99f * fsin(a + w), cx + q * fcos(a + w + 2), cy + q * fsin(a + w + 2));
		line(cx + q * fcos(a + 22.5f - 5), cy + q * fsin(a + 22.5f - 5));
	}
	shut();
	hole();
	circle(cx, cy, in);
}
/* The simple ones: drawn in a box of 24 x 24. */
static const char *const shape[ICONS] = {
	[I_HOME] = "M12 2.6 Q12.8 2.6 13.4 3.2 L22.3 11.2 Q23 12 22.4 12.7 Q22 13.1 21.3 13.1 H20 V20 Q20 21.6 18.4 21.6 H15.4 V16 Q15.4 14.6 14 14.6 H10 Q8.6 14.6 8.6 16 V21.6 H5.6 Q4 21.6 4 20 V13.1 H2.7 Q2 13.1 1.6 12.7 Q1 12 1.7 11.2 L10.6 3.2 Q11.2 2.6 12 2.6 Z",
	[I_WINDOWS] = "M3 5.6 L10.8 4.5 V11.5 H3 Z M12 4.3 L21.5 3 V11.5 H12 Z M3 12.7 H10.8 V19.7 L3 18.6 Z M12 12.7 H21.5 V21.2 L12 19.9 Z",
	[I_FLASH] = "M13.6 1.8 L4.8 13.6 H11 L9.8 22.2 L19 10 H12.6 Z",
};

void icon(int which, float cx, float cy, float s, Paint p) {
	float k = s / 24, x = cx - s / 2, y = cy - s / 2;
	int i;
	switch (which) {
	case I_CHIP: chip(cx, cy, s * 0.68f, s * 0.29f); fill(p); return;
	case I_GEAR: gear(cx, cy, s * 0.5f, s * 0.2f); fill(p); return;
	case I_GAUGE:
		arc(cx, cy + 2 * k, 10.4f * k, 150, 390);
		stroke(2.6f * k, p);
		move(cx, cy + 2.6f * k);
		line(cx + 5.2f * k, cy - 3 * k);
		stroke(2.4f * k, p);
		circle(cx, cy + 2.6f * k, 3 * k);
		circle(cx - 5.4f * k, cy - 1.6f * k, 1.15f * k);
		circle(cx, cy - 5 * k, 1.15f * k);
		fill(p);
		return;
	case I_NUT:
		for (i = 0; i < 6; ++i) {
			float a = (float)i * 60, r = 11.8f * k, t = 9;
			if (i) line(cx + r * fcos(a - t), cy + r * fsin(a - t));
			else move(cx + r * fcos(a - t), cy + r * fsin(a - t));
			quad(cx + r * 1.03f * fcos(a), cy + r * 1.03f * fsin(a), cx + r * fcos(a + t), cy + r * fsin(a + t));
		}
		shut();
		hole();
		circle(cx, cy, 4.7f * k);
		fill(p);
		circle(cx, cy, 2.1f * k);
		fill(p);
		return;
	case I_INFO:
		circle(cx, cy, 10.6f * k);
		stroke(2.4f * k, p);
		circle(cx, cy - 4.8f * k, 1.6f * k);
		rrect(cx - 1.4f * k, cy - 1.8f * k, 2.8f * k, 7.6f * k, 1.2f * k);
		fill(p);
		return;
	case I_CARD:                                            /* a graphics card with one fan */
		rrect(x + 3 * k, y + 5 * k, 20 * k, 12.6f * k, 2.4f * k);
		hole();
		circle(x + 15.6f * k, y + 11.3f * k, 4.5f * k);
		hole();
		rrect(x + 5.6f * k, y + 8 * k, 3.2f * k, 6.6f * k, 1 * k);
		fill(p);
		circle(x + 15.6f * k, y + 11.3f * k, 2.1f * k);
		rrect(x + 0.6f * k, y + 3 * k, 1.8f * k, 18 * k, 0.9f * k);
		rrect(x + 6 * k, y + 18.6f * k, 4.6f * k, 2.2f * k, 0.8f * k);
		rrect(x + 11.6f * k, y + 18.6f * k, 6.4f * k, 2.2f * k, 0.8f * k);
		fill(p);
		return;
	case I_RAM:
		rrect(x + 0.5f * k, y + 5.6f * k, 23 * k, 10.6f * k, 1.8f * k);
		for (i = 0; i < 3; ++i) { hole(); rrect(x + (4.3f + 6 * (float)i) * k, y + 8.4f * k, 3.4f * k, 4.8f * k, 0.5f * k); }
		fill(p);
		for (i = 0; i < 4; ++i) rrect(x + (2.4f + 5.05f * (float)i) * k, y + 17.3f * k, 4.1f * k, 2.2f * k, 0.5f * k);
		fill(p);
		return;
	case I_BATTERY:
		rrect(cx - 7.2f * k, y + 3.4f * k, 14.4f * k, 19.6f * k, 3 * k);
		hole();
		rrect(cx - 5 * k, y + 5.6f * k, 10 * k, 15.2f * k, 1.4f * k);
		fill(p);
		rrect4(cx - 2.8f * k, y + 1 * k, 5.6f * k, 2.4f * k, 1 * k, 1 * k, 0, 0);
		rrect(cx - 3.8f * k, y + 10.5f * k, 7.6f * k, 9.2f * k, 0.8f * k);
		fill(p);
		return;
	case I_THERMO:
		move(cx - 2.6f * k, y + 13.2f * k);
		line(cx - 2.6f * k, y + 4 * k);
		arc(cx, y + 4 * k, 2.6f * k, 180, 360);
		line(cx + 2.6f * k, y + 13.2f * k);
		arc(cx, y + 17.4f * k, 4.9f * k, -58, 238);
		shut();
		stroke(1.8f * k, p);
		move(cx, y + 9 * k);
		line(cx, y + 17 * k);
		stroke(1.7f * k, p);
		circle(cx, y + 17.4f * k, 2.6f * k);
		fill(p);
		return;
	case I_BARS:
		rrect(x + 1.5f * k, y + 10 * k, 5.6f * k, 12 * k, 1.4f * k);
		rrect(x + 9.2f * k, y + 11.6f * k, 5.6f * k, 10.4f * k, 1.4f * k);
		rrect(x + 16.9f * k, y + 3.4f * k, 5.6f * k, 18.6f * k, 1.4f * k);
		fill(p);
		return;
	case I_TABLET:
		rrect(cx - 9 * k, y + 0.4f * k, 18 * k, 23.2f * k, 2.6f * k);
		hole();
		rrect(cx - 6.4f * k, y + 3 * k, 12.8f * k, 15.6f * k, 0.8f * k);
		hole();
		circle(cx, y + 21.1f * k, 1.2f * k);
		fill(p);
		return;
	case I_WIFI:
		circle(cx, y + 18.6f * k, 2.1f * k);
		fill(p);
		for (i = 1; i <= 3; ++i) {
			arc(cx, y + 18.6f * k, (1.2f + 4.3f * (float)i) * k, 225, 315);
			stroke(2.3f * k, p);
		}
		return;
	case I_SOUND:
		svg("M2.4 9 H6.4 L12 4.2 Q13 3.5 13 4.9 V19.1 Q13 20.5 12 19.8 L6.4 15 H2.4 Q1.4 15 1.4 14 V10 Q1.4 9 2.4 9 Z", x, y, k);
		fill(p);
		arc(x + 13 * k, cy, 4.2f * k, -48, 48);
		stroke(2 * k, p);
		arc(x + 13 * k, cy, 8.4f * k, -48, 48);
		stroke(2 * k, p);
		return;
	case I_TOUCH:                                           /* a finger and a ring */
		arc(x + 10.5f * k, y + 7.6f * k, 6 * k, 150, 390);
		stroke(1.9f * k, p);
		svg("M8.6 7.6 Q8.6 5.7 10.5 5.7 Q12.4 5.7 12.4 7.6 V12.6 L18.4 13.8 Q20.2 14.3 20 16.2 L19.2 20.8 Q18.9 22.6 17.1 22.6 H11.9 Q10.6 22.6 9.8 21.7 L4.9 16.4 Q5.9 14.9 7.6 15.6 L8.6 16.1 Z", x, y, k);
		fill(p);
		return;
	case I_SD:
		svg("M8 1.6 H18 Q20 1.6 20 3.6 V20.4 Q20 22.4 18 22.4 H6 Q4 22.4 4 20.4 V5.8 Z", x, y, k);
		for (i = 0; i < 4; ++i) { hole(); rrect(x + (8.2f + 2.7f * (float)i) * k, y + 4 * k, 1.6f * k, 4.6f * k, 0.4f * k); }
		fill(p);
		return;
	case I_SCREEN:
		rrect(x + 1 * k, y + 3 * k, 22 * k, 15 * k, 2.2f * k);
		hole();
		rrect(x + 3.4f * k, y + 5.4f * k, 17.2f * k, 10.2f * k, 0.6f * k);
		fill(p);
		rrect(x + 7 * k, y + 19.6f * k, 10 * k, 2.2f * k, 1.1f * k);
		fill(p);
		return;
	case I_POWER:
		arc(cx, cy + 0.8f * k, 9 * k, -55, 235);
		stroke(2.6f * k, p);
		move(cx, y + 2.4f * k);
		line(cx, y + 11 * k);
		stroke(2.6f * k, p);
		return;
	case I_LIST:
		for (i = 0; i < 3; ++i) {
			circle(x + 3.6f * k, y + (5.2f + 6.8f * (float)i) * k, 1.8f * k);
			rrect(x + 8 * k, y + (3.9f + 6.8f * (float)i) * k, 14 * k, 2.6f * k, 1.3f * k);
		}
		fill(p);
		return;
	case I_ROCKET:
		svg("M12 1.4 Q17.4 5.4 17.4 12.4 L16.4 17.4 H7.6 L6.6 12.4 Q6.6 5.4 12 1.4 Z", x, y, k);
		hole();
		circle(cx, y + 9.4f * k, 2.3f * k);
		fill(p);
		svg("M5.6 11.6 L2.4 15.6 V20 L6.6 17.2 Z M18.4 11.6 L21.6 15.6 V20 L17.4 17.2 Z M9.4 18.8 H14.6 L12 23 Z", x, y, k);
		fill(p);
		return;
	case I_REPORT:
		svg("M6 1.6 H14.6 L20 7 V20.4 Q20 22.4 18 22.4 H6 Q4 22.4 4 20.4 V3.6 Q4 1.6 6 1.6 Z", x, y, k);
		hole();
		rrect(x + 7.4f * k, y + 9.6f * k, 9.2f * k, 1.9f * k, 0.9f * k);
		hole();
		rrect(x + 7.4f * k, y + 13.2f * k, 9.2f * k, 1.9f * k, 0.9f * k);
		hole();
		rrect(x + 7.4f * k, y + 16.8f * k, 5.4f * k, 1.9f * k, 0.9f * k);
		fill(p);
		return;
	case I_SEARCH:                                          /* look again: a ring with an arrow */
		arc(cx, cy, 8.4f * k, -30, 240);
		stroke(2.5f * k, p);
		svg("M9.4 0.2 V8 L3.6 4.4 Z", x, y, k);
		fill(p);
		return;
	}
	svg(shape[which], x, y, k);
	fill(p);
}

void app_icon(float x, float y, float s) {
	float k = s / 26, cx = x + s / 2, cy = y + s / 2;
	int i;
	rrect(x, y, s, s, 5.4f * k);
	fill(lin(x, y, x + s * 0.6f, y + s, 0xff2f95ff, 0xff1257f2));
	rrect(cx - 6.4f * k, cy - 6.4f * k, 12.8f * k, 12.8f * k, 2 * k);
	stroke(1.9f * k, flat(0xffffffff));
	for (i = -1; i <= 1; ++i) {
		float o = (float)i * 4.1f * k - 0.8f * k;
		rect(cx + o, cy - 9.6f * k, 1.6f * k, 3 * k);
		rect(cx + o, cy + 6.6f * k, 1.6f * k, 3 * k);
		rect(cx - 9.6f * k, cy + o, 3 * k, 1.6f * k);
		rect(cx + 6.6f * k, cy + o, 3 * k, 1.6f * k);
	}
	fill(flat(0xffffffff));
}

void logo(float x, float y, float w) {
	float s = w / 1024;
	svg("M555 276 L724 209 L612 340 Z", x, y, s);
	fill(lin(x + 560 * s, y + 330 * s, x + 720 * s, y + 215 * s, 0xff1c49dd, 0xff2f63f2));
	svg("M290 134 Q312 112 345 112 Q374 112 396 134 L600 322 Q614 334 604 349 L550 427 Q538 442 516 442 Q496 442 482 428 L376 323 Q352 300 333 326 L214 506 Q192 538 160 538 H104 Q62 536 62 494 Q62 476 74 458 Z", x, y, s);
	fill(lin3(x + 300 * s, y + 110 * s, x + 170 * s, y + 540 * s, 0xff45b8ff, 0.42f, 0xff2f93ff, 0xff1f6cff));
	svg("M926 68 Q940 56 948 66 Q951 71 949 80 L899 316 L881 474 Q874 538 812 538 H764 Q724 536 727 486 L757 340 Q758 318 740 324 L608 402 Q598 406 604 398 L760 236 Z", x, y, s);
	fill(lin3(x + 900 * s, y + 60 * s, x + 800 * s, y + 540 * s, 0xff62c0ff, 0.45f, 0xff3a9bff, 0xff1682ff));
}

void cpu_icon(float cx, float cy, float k) {
	Paint a = lin(cx - 20 * k, cy - 24 * k, cx + 14 * k, cy + 25 * k, 0xff33b0ff, 0xff1f74fb);
	rrect(cx - 22 * k, cy - 22 * k, 44 * k, 44 * k, 8 * k);
	glow(16 * k, flat(0x500f66ff));
	drop_path();
	chip(cx, cy, 38 * k, 0);
	fill(a);
	rrect(cx - 14.7f * k, cy - 14.7f * k, 29.4f * k, 29.4f * k, 2.4f * k);
	fill(lin(cx, cy - 15 * k, cx + 4 * k, cy + 15 * k, 0xff2487ff, 0xff1a5bff));
	rrect(cx - 7.4f * k, cy - 7 * k, 14.8f * k, 4.7f * k, 1.4f * k);
	rrect(cx - 7.2f * k, cy + 0.2f * k, 3.7f * k, 6 * k, 1.3f * k);
	rrect(cx - 1.7f * k, cy - 3.4f * k, 3.4f * k, 9.6f * k, 1.3f * k);
	rrect(cx + 3.5f * k, cy + 0.2f * k, 3.7f * k, 6 * k, 1.3f * k);
	fill(flat(0xfff0f8ff));
}
void gpu_icon(float cx, float cy, float k) {
	float x = cx - 27 * k, y = cy - 20 * k, fx = cx + 9.5f * k, fy = cy - 1.5f * k;
	Paint a = lin(x, y, x + 40 * k, y + 40 * k, 0xff8af03c, 0xff3ecb2e);
	int i;
	rrect(x, y, 54 * k, 38 * k, 6 * k);
	glow(15 * k, flat(0x4046d62e));
	drop_path();
	rrect(x, y, 4.4f * k, 40 * k, 2 * k);                   /* the plate */
	rrect(x + 6 * k, y + 3.2f * k, 48 * k, 28 * k, 4.6f * k);
	hole();
	circle(fx, fy, 10.4f * k);
	hole();
	rrect(x + 11 * k, y + 9 * k, 5.4f * k, 16.4f * k, 1.6f * k);
	rrect(x + 13 * k, y + 32.8f * k, 10 * k, 5 * k, 1.2f * k);
	rrect(x + 25 * k, y + 32.8f * k, 15 * k, 5 * k, 1.2f * k);
	fill(a);
	for (i = 0; i < 5; ++i) {                               /* the fan */
		float t = (float)i * 72 - 90;
		move(fx + 2 * k * fcos(t), fy + 2 * k * fsin(t));
		quad(fx + 6 * k * fcos(t - 20), fy + 6 * k * fsin(t - 20), fx + 8.6f * k * fcos(t + 6), fy + 8.6f * k * fsin(t + 6));
		quad(fx + 8.4f * k * fcos(t + 34), fy + 8.4f * k * fsin(t + 34), fx + 6.6f * k * fcos(t + 46), fy + 6.6f * k * fsin(t + 46));
		quad(fx + 4 * k * fcos(t + 34), fy + 4 * k * fsin(t + 34), fx + 2 * k * fcos(t + 60), fy + 2 * k * fsin(t + 60));
		shut();
	}
	circle(fx, fy, 2.6f * k);
	fill(a);
}
void ram_icon(float cx, float cy, float k) {
	static const float foot[4][2] = {{-21, 7}, {-11.6f, 9.8f}, {1, 10}, {14, 7.4f}};
	float x = cx - 25 * k, y = cy - 15.5f * k;
	Paint a = lin(x, y, x + 50 * k, y + 32 * k, 0xff8d50ff, 0xffa066ff);
	int i;
	rrect(x, y, 50 * k, 24 * k, 3 * k);
	glow(15 * k, flat(0x487a3cff));
	drop_path();
	rrect(x, y, 50 * k, 24 * k, 3.2f * k);
	for (i = 0; i < 3; ++i) { hole(); rrect(x + (7.7f + 13.1f * (float)i) * k, y + 6.8f * k, 8.6f * k, 9.8f * k, 0.8f * k); }
	fill(a);
	for (i = 0; i < 4; ++i) rrect(cx + foot[i][0] * k, y + 26 * k, foot[i][1] * k, 5 * k, 0.8f * k);
	fill(a);
}
void battery_icon(float cx, float cy, float k, float level, int charging, u32 light, u32 deep) {
	float x = cx - 16 * k, y = cy - 21.5f * k, h = 34.6f * k * (level < 0.06f ? 0.06f : level > 1 ? 1 : level);
	Paint a = lin(x, y, x + 20 * k, y + 47 * k, light, deep);
	rrect(x, y, 32 * k, 47 * k, 6.4f * k);
	glow(13 * k, flat(fade(deep, 0.32f)));
	drop_path();
	rrect(x, y, 32 * k, 47 * k, 6.4f * k);
	hole();
	rrect(x + 3.4f * k, y + 3.4f * k, 25.2f * k, 40.2f * k, 3.4f * k);
	rrect4(cx - 5.6f * k, y - 3.8f * k, 11.2f * k, 4.2f * k, 1.6f * k, 1.6f * k, 0, 0);
	fill(a);
	rrect(x + 5.6f * k, y + 6.2f * k + 34.6f * k - h, 20.8f * k, h, 1.6f * k);
	fill(a);
	if (charging)
		svg("M13.6 1.8 L4.8 13.6 H11 L9.8 22.2 L19 10 H12.6 Z", cx - 7.6f * k, cy + 2 * k - 7.6f * k, 0.634f * k);
	else if (level > 0.42f)                                 /* a leaf, as in the picture: running on its own */
		svg("M4.5 18.6 C2.4 9.6 8.2 4.6 20.6 5 C20.8 14.4 16 20 7.4 17.6 L5.6 20.6 Z", cx - 7.4f * k, cy + 2 * k - 7.6f * k, 0.6f * k);
	else
		return;
	fill(flat(level > 0.42f ? 0xf4f4fffa : 0xffeafff4));
}
void check(float cx, float cy, float r, float w, Paint p) {
	move(cx - 0.46f * r, cy + 0.02f * r);
	line(cx - 0.12f * r, cy + 0.36f * r);
	line(cx + 0.5f * r, cy - 0.32f * r);
	stroke(w, p);
}
void warn(float cx, float cy, float r, float w, Paint p) {
	move(cx, cy - 0.5f * r);
	line(cx, cy + 0.1f * r);
	stroke(w, p);
	circle(cx, cy + 0.46f * r, w * 0.62f);
	fill(p);
}
void paw(float cx, float cy, float k, float turn, u32 c) {
	static const float toe[4][5] = {{-17.7f, -8.4f, 4.2f, 5.6f, -28}, {-12.3f, -18.3f, 4.6f, 5.9f, -12}, {0.3f, -22, 4.7f, 6.1f, 4}, {12.7f, -15.3f, 4.6f, 6, 24}};
	float n = fsin(turn), o = fcos(turn);
	int i, j;
	for (i = 0; i < 4; ++i) {                               /* tilted ovals */
		float tn = fsin(toe[i][4] + turn), to = fcos(toe[i][4] + turn), x = cx + k * (toe[i][0] * o - toe[i][1] * n), y = cy + k * (toe[i][0] * n + toe[i][1] * o);
		for (j = 0; j < 24; ++j) {
			float u = toe[i][2] * k * fcos((float)j * 15), v = toe[i][3] * k * fsin((float)j * 15), X = x + u * to - v * tn, Y = y + u * tn + v * to;
			if (j) line(X, Y); else move(X, Y);
		}
		shut();
	}
#define AT(a, b) cx + k * ((a) * o - (b) * n), cy + k * ((a) * n + (b) * o)
	move(AT(0.4f, -10.6f));
	cubic(AT(7.6f, -10.4f), AT(7.6f, -4.6f), AT(11.4f, -0.6f));
	cubic(AT(16.4f, 4.4f), AT(12.8f, 10.8f), AT(7, 9.4f));
	cubic(AT(3.4f, 8.6f), AT(-3, 8.8f), AT(-6.2f, 10));
	cubic(AT(-12, 11.6f), AT(-15.6f, 5.4f), AT(-11, 0));
	cubic(AT(-7.6f, -4), AT(-6.8f, -10.4f), AT(0.4f, -10.6f));
#undef AT
	shut();
	fill(flat(c));
}
void heart(float cx, float cy, float k, Paint p) {
	float n = fsin(-9), o = fcos(-9);
#define AT(a, b) cx + k * ((a) * o - (b) * n), cy + k * ((a) * n + (b) * o)
	move(AT(0, -7.4f));
	cubic(AT(3, -15.6f), AT(17.4f, -15.4f), AT(17.4f, -3.6f));
	cubic(AT(17.4f, 5), AT(7, 11), AT(2, 15.2f));
	cubic(AT(0.8f, 16.2f), AT(-0.8f, 16.2f), AT(-2, 15.2f));
	cubic(AT(-7, 11), AT(-17.4f, 5), AT(-17.4f, -3.6f));
	cubic(AT(-17.4f, -15.4f), AT(-3, -15.6f), AT(0, -7.4f));
#undef AT
	shut();
	fill(p);
}
