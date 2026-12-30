/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Mi Pad 1 touchscreen protocol decoder.  Transport and power are supplied
 * by the board integration.  The runtime path has no dynamic allocation. */
#ifndef MOCHA_TOUCH_HOST
#include <efi_loader.h>
#include <linux/errno.h>
#include <stdio.h>
#else
#include <errno.h>
#include <stdio.h>
#define __efi_runtime
#define __efi_runtime_data
#endif
#include "mocha_touch.h"
#include "mocha_touch_platform.h"

#define SYN_ADDR 0x20
#define MXT_ADDR 0x4a
#define MAX_CONTACTS 10
#define MODE_F11 1
#define MODE_F12 2
#define MODE_MXT 3
#define MODE_MXT_HID 4

/* Xiaomi repeats a transfer that got no answer up to ten times, 20 ms apart. */
#define TRIES 10
#define TRY_MS 20
#define ROUNDS 3
#define ROUND_MS 200
#define STATUS_WAIT_MS 1000
/* The panel, for a chip that does not give its own limits. */
#define PANEL_MAX_X 1535
#define PANEL_MAX_Y 2047

struct contact {
	unsigned short x, y;
	unsigned char down;
};

struct decoder {
	unsigned char mode, address, fingers, stride;
	unsigned short max_x, max_y;         /* effective controller report limits */
	unsigned short screen_max_x, screen_max_y;
	unsigned short data, f01_data, f01_control, f12_ctrl28, f12_data15;
	unsigned char intr_bytes, touch_intr_mask[8];
	unsigned short t5, t7, t44, out_reg;
	unsigned char message_size, hid_read_size, min_id, max_id, touch_type;
	unsigned char report_ids, t5_pending;
	unsigned char ready, last_down, selected, pending_press, split_release;
	unsigned short last_x, last_y;
	struct contact contacts[MAX_CONTACTS];
};

static struct decoder __efi_runtime_data state;
static struct mocha_touch_probe probe_evidence;

/* What the screen says when no chip was recognised. Boot only. */
enum { SYN, MXT };
static struct boot_note {
	unsigned int answers, repeated;
	const char *stop;
	unsigned char id[10], maker, status, q5[5], q8[3], limits[4]; /* SYN */
	unsigned char info[7];                                        /* MXT */
} note[2];
static int patient; /* from the second round on, a silent address is asked again too */

static int stop(unsigned int chip, const char *why)
{
	note[chip].stop = why;
	return 0;
}

static int boot_xfer(unsigned char address, const unsigned char *w, unsigned int nw,
		     unsigned char *r, unsigned int nr)
{
	struct boot_note *n = &note[address == MXT_ADDR ? MXT : SYN];
	unsigned int tries;
	int ret;

	for (tries = 1; ; ++tries) {
		ret = mocha_touch_boot_xfer(0, address, w, nw, r, nr);
		if (!ret) {
			++n->answers;
			return 0;
		}
		/* Anything but a missing answer has switched the controller off. */
		if (ret != -ENXIO || (!n->answers && !patient) || tries == TRIES)
			return -1;
		++n->repeated;
		mocha_touch_boot_delay_ms(TRY_MS);
	}
}

void mocha_touch_decoder_evidence(struct mocha_touch_probe *out)
{
	*out = probe_evidence;
}

static unsigned short le16(const unsigned char *p)
{
	return (unsigned short)(p[0] | ((unsigned short)p[1] << 8));
}

static int boot_syn_read(unsigned short reg, unsigned char *data, unsigned int len)
{
	unsigned char page[2] = { 0xff, (unsigned char)(reg >> 8) };
	unsigned char address = (unsigned char)reg;

	if (boot_xfer(SYN_ADDR, page, 2, 0, 0))
		return -1;
	return boot_xfer(SYN_ADDR, &address, 1, data, len);
}

static int boot_syn_write(unsigned short reg, unsigned char value)
{
	unsigned char page[2] = { 0xff, (unsigned char)(reg >> 8) };
	unsigned char command[2] = { (unsigned char)reg, value };

	if (boot_xfer(SYN_ADDR, page, 2, 0, 0))
		return -1;
	return boot_xfer(SYN_ADDR, command, 2, 0, 0);
}

static unsigned int count_bits_before(const unsigned char *bits, unsigned int n)
{
	unsigned int i, count = 0;
	for (i = 0; i < n; ++i)
		count += (bits[i / 8] >> (i % 8)) & 1;
	return count;
}

struct rmi_function {
	unsigned short query, command, control, data;
	unsigned char intr_start, intr_count, present;
};

struct rmi_pdt {
	struct rmi_function f01, f11, f12;
	unsigned int sources;
};

static int read_syn_pdt(struct rmi_pdt *pdt)
{
	unsigned char desc[6];
	unsigned int page, pos, count;
	struct rmi_function *fn;

	for (page = 0; page < 10; ++page) {
		for (pos = 0xe9; pos > 0xd0; pos -= 6) {
			if (boot_syn_read((page << 8) | pos, desc, sizeof(desc)))
				return -1;
			if (!desc[5])
				break;
			count = desc[4] & 7;
			fn = 0;
			switch (desc[5]) {
			case 1:
				probe_evidence.rmi_evidence |= 1U << 0;
				fn = &pdt->f01;
				break;
			case 0x11:
				probe_evidence.rmi_evidence |= 1U << 1;
				fn = &pdt->f11;
				break;
			case 0x12:
				probe_evidence.rmi_evidence |= 1U << 2;
				fn = &pdt->f12;
				break;
			}
			if (fn) {
				fn->present = 1;
				fn->query = (page << 8) | desc[0];
				fn->command = (page << 8) | desc[1];
				fn->control = (page << 8) | desc[2];
				fn->data = (page << 8) | desc[3];
				fn->intr_start = pdt->sources;
				fn->intr_count = count;
			}
			pdt->sources += count;
			if (pdt->sources > 64)
				return -1;
		}
	}
	return pdt->f01.present ? 0 : -1;
}

static int probe_syn(struct decoder *d)
{
	struct rmi_pdt pdt;
	const struct rmi_function *touch;
	unsigned char buf[16], q5[5], q8[3], status;
	unsigned int pass, wait, offset8, offset23, offset28, q8_size, bit;
	unsigned short query, control, data;

	/* The bootloader can expose just F01/F34 while checking its firmware.
	 * After that interval even the touch function's PDT address can change.
	 * Where Xiaomi's driver only writes a line into its log, this one goes on
	 * too: another maker number, a status code, limits that are missing. */
	for (pass = 0; ; ++pass) {
		pdt = (struct rmi_pdt){ 0 };
		if (read_syn_pdt(&pdt))
			return stop(SYN, note[SYN].answers ? "list of functions" : "no answer");
		if (boot_syn_read(pdt.f01.query, buf, 1))
			return stop(SYN, "maker");
		note[SYN].maker = buf[0];
		/* The name is only for the screen. */
		if (boot_syn_read(pdt.f01.query + 11, note[SYN].id, sizeof(note[SYN].id)))
			return stop(SYN, "name");
		probe_evidence.rmi_evidence |= 1U << 3;
		if (patient && !pass) {
			/* Xiaomi's driver begins with this reset, 100 ms long. */
			if (boot_syn_write(pdt.f01.command, 1))
				return stop(SYN, "reset");
			mocha_touch_boot_delay_ms(100);
		}
		for (wait = 0; ; wait += 20) {
			if (boot_syn_read(pdt.f01.data, &status, 1))
				return stop(SYN, "status");
			note[SYN].status = status;
			if ((status & 0x0f) != 6)
				break;
			if (wait >= STATUS_WAIT_MS)
				return stop(SYN, "checks its firmware without end");
			mocha_touch_boot_delay_ms(20);
		}
		if (status & 0x40)
			return stop(SYN, "has no firmware (update mode)");
		probe_evidence.rmi_evidence |= 1U << 4;
		if (!wait && !(patient && !pass))
			break;
		if (pass == 3)
			return stop(SYN, "checks its firmware again and again");
	}
	if (!pdt.f11.intr_count && !pdt.f12.intr_count)
		return stop(SYN, "no touch function");
	d->f01_data = pdt.f01.data;
	d->f01_control = pdt.f01.control;
	d->intr_bytes = (pdt.sources + 7) / 8;
	/* F01 status/IRQ and control/IRQ windows must stay on their PDT page. */
	if ((d->f01_data & 0xff) + d->intr_bytes >= 0xff ||
	    (d->f01_control & 0xff) + d->intr_bytes >= 0xff) return stop(SYN, "place of F01");
	d->address = SYN_ADDR;
	if (pdt.f12.intr_count) {
		query = pdt.f12.query;
		control = pdt.f12.control;
		data = pdt.f12.data;
		if (boot_syn_read(query + 5, q5, 5)) return stop(SYN, "F12 query 5");
		for (bit = 0; bit < 5; ++bit) note[SYN].q5[bit] = q5[bit];
		offset8 = count_bits_before(q5 + 1, 8);
		offset23 = count_bits_before(q5 + 1, 23);
		offset28 = count_bits_before(q5 + 1, 28);
		d->fingers = MAX_CONTACTS;
		if (q5[3] & 0x80) {
			if (boot_syn_read(control + offset23, buf, 2)) return stop(SYN, "F12 control 23");
			if (buf[1] && buf[1] < MAX_CONTACTS) d->fingers = buf[1];
		}
		if (boot_syn_read(query + 7, buf, 1)) return stop(SYN, "F12 query 7");
		if (buf[0] < 2) return stop(SYN, "F12 query 8 is too short");
		q8_size = buf[0] < sizeof(q8) ? buf[0] : sizeof(q8);
		if (boot_syn_read(query + 8, q8, q8_size)) return stop(SYN, "F12 query 8");
		for (bit = 0; bit < q8_size; ++bit) note[SYN].q8[bit] = q8[bit];
		if (!(q8[1] & 2)) return stop(SYN, "F12 has no finger data");
		if (q8_size == 3 && (q8[2] & 0x80))
			d->f12_data15 = data + count_bits_before(q8 + 1, 15);
		if (q5[2] & 1) {
			if (boot_syn_read(control + offset8, buf, 4)) return stop(SYN, "F12 control 8");
			for (bit = 0; bit < 4; ++bit) note[SYN].limits[bit] = buf[bit];
			d->max_x = le16(buf);
			d->max_y = le16(buf + 2);
		}
		d->data = data + (q8[1] & 1);
		if (q5[4] & 0x10) {
			if ((control & 0xff) + offset28 >= 0xff) return stop(SYN, "place of F12 control 28");
			d->f12_ctrl28 = control + offset28;
		}
		d->stride = 8;
		d->mode = MODE_F12;
		touch = &pdt.f12;
	} else {
		query = pdt.f11.query;
		control = pdt.f11.control;
		d->data = pdt.f11.data;
		if (boot_syn_read(query, buf, 9)) return stop(SYN, "F11 query");
		if ((buf[1] & 7) <= 4) d->fingers = (buf[1] & 7) + 1;
		else if ((buf[1] & 7) == 5) d->fingers = 10;
		else return stop(SYN, "F11 number of fingers");
		d->stride = (buf[5] & 3) ? 3 : 5;
		if (boot_syn_read(control, buf, 10)) return stop(SYN, "F11 control");
		d->max_x = buf[6] | ((buf[7] & 15) << 8);
		d->max_y = buf[8] | ((buf[9] & 15) << 8);
		d->mode = MODE_F11;
		touch = &pdt.f11;
	}
	for (bit = touch->intr_start; bit < touch->intr_start + touch->intr_count; ++bit)
		d->touch_intr_mask[bit / 8] |= 1U << (bit % 8);
	if (!d->max_x || !d->max_y) {
		d->max_x = PANEL_MAX_X;
		d->max_y = PANEL_MAX_Y;
	}
	return 1;
}

static int boot_mxt_read(struct decoder *d, unsigned short reg,
			 unsigned char *data, unsigned int len)
{
	unsigned char address[2] = { reg & 0xff, reg >> 8 };
	unsigned char command[10], reply[64];
	unsigned int chunk, i, tries;

	if (d->mode != MODE_MXT_HID)
		return boot_xfer(MXT_ADDR, address, 2, data, len);
	while (len) {
		chunk = d->hid_read_size - 5;
		if (chunk > len) chunk = len;
		command[0] = d->out_reg & 0xff;
		command[1] = d->out_reg >> 8;
		command[2] = 8; command[3] = 0; command[4] = 6;
		command[5] = 0x51; command[6] = 2; command[7] = chunk;
		command[8] = reg & 0xff; command[9] = reg >> 8;
		if (boot_xfer(MXT_ADDR, command, 10, 0, 0)) return -1;
		for (tries = 0; tries < 8; ++tries) {
			if (boot_xfer(MXT_ADDR, 0, 0, reply, d->hid_read_size))
				return -1;
			if (reply[2] != 6 || reply[3] != 0) continue;
			/* The OEM 0x51 reply counts bytes actually returned. */
			if (!reply[4] || reply[4] > chunk) return -1;
			chunk = reply[4];
			break;
		}
		if (tries == 8) return -1;
		for (i = 0; i < chunk; ++i) data[i] = reply[5 + i];
		data += chunk; reg += chunk; len -= chunk;
	}
	return 0;
}

static unsigned int crc24_pair(unsigned int crc, unsigned char a, unsigned char b)
{
	crc = (crc << 1) ^ (a | ((unsigned int)b << 8));
	if (crc & 0x1000000) crc ^= 0x80001b;
	return crc;
}

enum mxt_probe_flag {
	MXT_HID_ID = 1U << 0, MXT_FAMILY = 1U << 1, MXT_VARIANT = 1U << 2,
	MXT_INFO_CRC = 1U << 3, MXT_T5 = 1U << 4, MXT_T9 = 1U << 5,
	MXT_T100 = 1U << 6, MXT_T7 = 1U << 7, MXT_T7_ASLEEP = 1U << 8,
	MXT_T7_AWAKE = 1U << 9,
};

enum { MXT_T100_GESTURE_CTRL = 0x8d, MXT_T100_RPTEN = 0x02 };

static int probe_mxt(struct decoder *d, unsigned short *gesture_t100)
{
	/* Retain extents from the same bytes as the CRC, for boot-only writes. */
	struct { unsigned short first, last; } extents[128];
	unsigned char zero[2] = { 0, 0 }, hid[30], info[7], obj[6], crcbuf[3];
	unsigned char cfg[26], prev = 0, pending = 0;
	unsigned int crc = 0, i, j, count, reports = 0, n, object_size;
	unsigned short t9 = 0, t100 = 0;
	unsigned int t7_index = 0, t100_index = 0, t100_objects = 0, t100_instances = 0;
	unsigned char t9min = 0, t9max = 0, t100min = 0, t100max = 0;

	d->address = MXT_ADDR;
	d->mode = MODE_MXT;
	if (!boot_xfer(MXT_ADDR, zero, 2, hid, 30) &&
	    le16(hid + 20) == 0x03eb && le16(hid + 22) == 0x214f) {
		probe_evidence.mxt_evidence |= MXT_HID_ID;
		d->hid_read_size = le16(hid + 10);
		d->out_reg = le16(hid + 12);
		if (le16(hid + 10) < 11 || le16(hid + 10) > 64 || !d->out_reg)
			return stop(MXT, "HID descriptor");
		d->mode = MODE_MXT_HID;
	}
	if (boot_mxt_read(d, 0, info, 7))
		return stop(MXT, note[MXT].answers ? "first bytes" : "no answer");
	for (i = 0; i < sizeof(info); ++i) note[MXT].info[i] = info[i];
	/* The sum over the list of objects decides, further down. The family and
	 * the variant only name the chip: a4/04 is the 1664T, a4/0b the 1066T. */
	if (info[0] == 0xa4) probe_evidence.mxt_evidence |= MXT_FAMILY;
	if (info[1] == 0x04 || info[1] == 0x0b) probe_evidence.mxt_evidence |= MXT_VARIANT;
	if (!info[6] || info[6] > 128) return stop(MXT, "number of objects");
	count = info[6];
	for (i = 0; i < 7 + 6 * count; ++i) {
		if (i < 7) n = info[i];
		else {
			j = (i - 7) % 6;
			if (!j && boot_mxt_read(d, i, obj, 6)) return stop(MXT, "list of objects");
			n = obj[j];
			if (j == 5) {
				unsigned int ids = ((unsigned int)obj[4] + 1) * obj[5];
				unsigned int first = reports + 1, index = (i - 7) / 6;
				unsigned int start = le16(obj + 1), end;
				object_size = (unsigned int)obj[3] + 1;
				end = start + object_size * ((unsigned int)obj[4] + 1);
				if (reports + ids > 254 || end > 65536) return stop(MXT, "size of an object");
				extents[index].first = start;
				extents[index].last = end - 1;
				reports += ids;
				if (obj[0] == 5) {
					d->t5 = le16(obj + 1);
					d->message_size = object_size - 1;
					probe_evidence.mxt_evidence |= MXT_T5;
				} else if (obj[0] == 7) {
					if (d->t7 || obj[4] || obj[5] || object_size < 3 ||
					    le16(obj + 1) < 7 + 6 * count + 3) return stop(MXT, "T7");
					d->t7 = le16(obj + 1);
					t7_index = index;
				} else if (obj[0] == 44) d->t44 = le16(obj + 1);
				else if (obj[0] == 9 && object_size >= 22 && ids) {
					t9 = le16(obj + 1); t9min = first; t9max = reports;
					probe_evidence.mxt_evidence |= MXT_T9;
				} else if (obj[0] == 100) {
					++t100_objects;
					if (object_size >= 26 && ids > 2) {
						t100 = start; t100min = first; t100max = reports;
						t100_index = index;
						t100_instances = (unsigned int)obj[4] + 1;
						probe_evidence.mxt_evidence |= MXT_T100;
					}
				}
			}
		}
		if (!pending) { prev = n; pending = 1; }
		else { crc = crc24_pair(crc, prev, n); pending = 0; }
	}
	d->report_ids = reports;
	if (pending) crc = crc24_pair(crc, prev, 0);
	crc &= 0xffffff;
	if (boot_mxt_read(d, 7 + 6 * count, crcbuf, 3) || !crc ||
	    crc != ((unsigned int)crcbuf[0] | ((unsigned int)crcbuf[1] << 8) |
	            ((unsigned int)crcbuf[2] << 16))) return stop(MXT, "sum over the objects");
	probe_evidence.mxt_evidence |= MXT_INFO_CRC;
	if (d->t7) probe_evidence.mxt_evidence |= MXT_T7;
	if (!d->t5 || d->message_size < 6 || d->message_size > 59) return stop(MXT, "T5");
	if (!t100 && !t9) return stop(MXT, "no touch object");
	/* The count is only read together with the first message. */
	if (d->t44 + 1 != d->t5) d->t44 = 0;
	if (d->mode == MODE_MXT_HID && d->hid_read_size < d->message_size + 5)
		return stop(MXT, "HID report is too short");
	if (t100) {
		if (boot_mxt_read(d, t100, cfg, 26)) return stop(MXT, "T100");
		if (cfg[0] == MXT_T100_GESTURE_CTRL && d->t7 &&
		    t100_objects == 1 && t100_instances == 1) {
			if (t100 < 7 + 6 * count + 3) return stop(MXT, "place of T100");
			/* The one control byte and three T7 bytes must belong only to
			 * their respective objects, including across object instances. */
			for (i = 0; i < count; ++i) {
				if (i != t100_index && extents[i].first <= t100 &&
				    extents[i].last >= t100) return stop(MXT, "T100 is not alone");
				if (i != t7_index && extents[i].first <= d->t7 + 2 &&
				    extents[i].last >= d->t7) return stop(MXT, "T7 is not alone");
			}
			*gesture_t100 = t100;
		}
		d->max_x = le16(cfg + 13); d->max_y = le16(cfg + 24);
		n = (cfg[1] >> 5) & 1;
		d->touch_type = 100; d->min_id = t100min; d->max_id = t100max;
	} else {
		if (boot_mxt_read(d, t9, cfg, 22)) return stop(MXT, "T9");
		d->max_x = le16(cfg + 18); d->max_y = le16(cfg + 20);
		n = cfg[9] & 1;
		d->touch_type = 9; d->min_id = t9min; d->max_id = t9max;
	}
	if (!d->max_x) d->max_x = 1023;
	if (!d->max_y) d->max_y = 1023;
	/* SWITCHXY is applied by the controller before T9/T100 reports. */
	if (n) { unsigned short tmp = d->max_x; d->max_x = d->max_y; d->max_y = tmp; }
	d->fingers = d->max_id - d->min_id + 1;
	if (d->touch_type == 100) d->fingers -= 2;
	if (d->fingers > MAX_CONTACTS) d->fingers = MAX_CONTACTS;
	return d->fingers ? 1 : stop(MXT, "no fingers");
}

/* Boot-only single-byte writes to validated LENS touch/power objects. */
static int boot_mxt_write_byte(struct decoder *d, unsigned short reg, unsigned char value)
{
	unsigned char native[] = { reg & 0xff, reg >> 8, value };
	unsigned char command[] = { d->out_reg & 0xff, d->out_reg >> 8,
		9, 0, 6, 0x51, 3, 0, reg & 0xff, reg >> 8, value };
	unsigned char reply[64];
	unsigned int i;

	if (d->mode != MODE_MXT_HID)
		return boot_xfer(MXT_ADDR, native, sizeof(native), 0, 0);
	if (boot_xfer(MXT_ADDR, command, sizeof(command), 0, 0)) return -1;
	for (i = 0; i < 8; ++i) {
		if (boot_xfer(MXT_ADDR, 0, 0, reply, d->hid_read_size)) return -1;
		if (reply[2] == 6 && reply[3] == 4) return 0;
	}
	return -1;
}

static int wake_mxt(struct decoder *d, unsigned short gesture_t100)
{
	/* The two LENS profiles use run. The OEM gesture resume uses its own T7. */
	static const unsigned char run[] = { 0x20, 0x09, 0x19 };
	static const unsigned char gesture_resume[] = { 32, 255, 25 };
	unsigned char power[sizeof(run)], check[sizeof(run)], ctrl;
	unsigned int i;
	int gesture, sleeping;

	if (!d->t7) return 0;
	if (boot_mxt_read(d, d->t7, power, sizeof(power))) return -1;
	gesture = gesture_t100 && power[0] == 120 && power[1] == 30 && power[2] == 10;
	sleeping = !power[0] || !power[1];
	if (gesture) {
		/* Gesture scanning leaves T7 awake but disables normal T100 reports. */
		unsigned char normal = MXT_T100_GESTURE_CTRL | MXT_T100_RPTEN;
		if (boot_mxt_write_byte(d, gesture_t100, normal) ||
		    boot_mxt_read(d, gesture_t100, &ctrl, 1) || ctrl != normal) return -1;
		for (i = 0; i < sizeof(gesture_resume); ++i) {
			if (boot_mxt_write_byte(d, d->t7 + i, gesture_resume[i])) return -1;
			power[i] = gesture_resume[i];
		}
	} else if (sleeping) {
		probe_evidence.mxt_evidence |= MXT_T7_ASLEEP;
		/* Resume in OEM order: timeout, active interval, then idle interval. */
		for (i = sizeof(run); i-- > 0;) {
			if (power[i]) continue;
			if (boot_mxt_write_byte(d, d->t7 + i, run[i])) return -1;
			power[i] = run[i];
		}
	}
	if (gesture || sleeping) {
		if (boot_mxt_read(d, d->t7, check, sizeof(check))) return -1;
		for (i = 0; i < sizeof(check); ++i)
			if (check[i] != power[i]) return -1;
	}
	probe_evidence.mxt_evidence |= MXT_T7_AWAKE;
	return 0;
}

static int enable_mxt_hid(struct decoder *d)
{
	unsigned char command[10] = { 0 }, reply[64];
	unsigned int i;
	command[0] = d->out_reg & 0xff; command[1] = d->out_reg >> 8;
	command[2] = 4; command[4] = 6; command[5] = 0x88;
	if (boot_xfer(MXT_ADDR, command, 10, 0, 0)) return -1;
	for (i = 0; i < 8; ++i) {
		if (boot_xfer(MXT_ADDR, 0, 0, reply, d->hid_read_size)) return -1;
		if (reply[2] == 6 && reply[3] == 0x88) return 0;
	}
	return -1;
}

/* must: the bits that have to read back. Xiaomi's driver does not look at all. */
static int set_syn_control(unsigned short reg, unsigned char mask, unsigned char value,
			   unsigned char must, unsigned char *now)
{
	if (boot_syn_read(reg, now, 1)) return -1;
	if ((*now & mask) == value) return 0;
	if (boot_syn_write(reg, (*now & ~mask) | value) || boot_syn_read(reg, now, 1))
		return -1;
	return ((*now ^ value) & must) ? -1 : 0;
}

static int enable_syn(struct decoder *d)
{
	unsigned char pending[9], now;
	unsigned int i;

	if (d->f12_ctrl28) {
		/* Kind and place of a finger are needed; pressure and width are not. */
		if (set_syn_control(d->f12_ctrl28, 0xff, 0xff, 0x1f, &now)) return stop(SYN, "F12 control 28") - 1;
		/* The runtime half wants all eight bits back after a reset of the
		 * chip. Do not have it try what this chip does not do. */
		if (now != 0xff) d->f12_ctrl28 = 0;
	}
	for (i = 0; i < d->intr_bytes; ++i) {
		unsigned char mask = d->touch_intr_mask[i];
		if (mask && set_syn_control(d->f01_control + 1 + i, mask, mask, mask, &now)) return stop(SYN, "interrupt mask") - 1;
	}
	/* Normal sleep mode and CONFIGURED, preserving the board's other F01 controls. */
	if (set_syn_control(d->f01_control, 0x83, 0x80, 0x03, &now)) return stop(SYN, "F01 control") - 1;
	if (boot_syn_read(d->f01_data, pending, d->intr_bytes + 1)) return stop(SYN, "pending interrupts") - 1;
	if (mocha_touch_boot_rmi_controls(d->f01_control, d->f12_ctrl28,
					  d->touch_intr_mask, d->intr_bytes)) return stop(SYN, "place of the controls") - 1;
	return 0;
}

static void hex(const char *name, const unsigned char *p, unsigned int n)
{
	printf(" %s", name);
	while (n--) printf(" %02x", *p++);
}

/* The system starts without touch. Everything that is needed to add this chip
 * has to be on one photo: there is no other way to get at it. */
static int not_recognised(void)
{
	static const char *const names[] = { "20 Synaptics", "4a Atmel" };
	unsigned char byte;
	unsigned int i, found = 0;

	puts("\nMTCH The touch chip was not recognised. The system starts without touch.\n");
	for (i = 0; i < 2; ++i)
		printf("MTCH %s: answers=%u repeated=%u, stopped at: %s\n", names[i],
		       note[i].answers, note[i].repeated, note[i].stop ? note[i].stop : "-");
	if (note[SYN].answers) {
		printf("MTCH  bits=%x", probe_evidence.rmi_evidence);
		hex("maker", &note[SYN].maker, 1);
		hex("status", &note[SYN].status, 1);
		hex("name", note[SYN].id, sizeof(note[SYN].id));
		puts("\nMTCH ");
		hex("q5", note[SYN].q5, sizeof(note[SYN].q5));
		hex("q8", note[SYN].q8, sizeof(note[SYN].q8));
		hex("limits", note[SYN].limits, sizeof(note[SYN].limits));
		puts("\n");
	}
	if (note[MXT].answers) {
		printf("MTCH  bits=%x", probe_evidence.mxt_evidence);
		hex("info", note[MXT].info, sizeof(note[MXT].info));
		puts("\n");
	}
	if (!note[SYN].answers && !note[MXT].answers) {
		puts("MTCH  other addresses that answer:");
		for (i = 0x08; i <= 0x77 && !mocha_touch_platform_fault(); ++i) {
			if (i == SYN_ADDR || i == MXT_ADDR || mocha_touch_boot_xfer(0, i, 0, 0, &byte, 1)) continue;
			printf(" %02x", i);
			++found;
		}
		puts(found ? "\n" : " none\n");
	}
	if (mocha_touch_platform_fault())
		printf("MTCH  fault of the bus: %d\n", mocha_touch_platform_fault());
	puts("MTCH Please take a photo of these lines. Going on in 8 seconds.\n");
	for (i = 0; i < 8; ++i) mocha_touch_boot_delay_ms(1000);
	return -1;
}

int mocha_touch_decoder_init(void)
{
	struct decoder syn, mxt;
	unsigned short gesture_t100;
	unsigned char *dst = (unsigned char *)&state;
	const unsigned char *src;
	unsigned int i, round;
	int have_syn, have_mxt;

	state.ready = 0;
	probe_evidence = (struct mocha_touch_probe){ 0 };
	note[SYN] = note[MXT] = (struct boot_note){ 0 };
	/* The first round is what this firmware always did. Only a tablet on
	 * which it finds nothing gets the others. */
	for (round = 0; ; ++round) {
		syn = mxt = (struct decoder){ 0 };
		gesture_t100 = 0;
		patient = round != 0;
		have_syn = probe_syn(&syn);
		probe_evidence.rmi_result = have_syn ? 1 : -1;
		have_mxt = probe_mxt(&mxt, &gesture_t100);
		probe_evidence.mxt_result = have_mxt ? 1 : -1;
		if (have_syn + have_mxt || round + 1 == ROUNDS || mocha_touch_platform_fault()) break;
		mocha_touch_boot_delay_ms(ROUND_MS);
	}

	if (have_syn + have_mxt != 1) return not_recognised();
	src = (const unsigned char *)(have_syn ? &syn : &mxt);
	for (i = 0; i < sizeof(state); ++i) dst[i] = src[i];
	probe_evidence.mode = state.mode;
	state.screen_max_x = state.max_x;
	state.screen_max_y = state.max_y;
	if (have_mxt && state.max_x > state.max_y) {
		/* Mocha reports X along the short panel edge. Android InputReader
		 * keeps orientation 0 and scales X and Y to the 1536x2048 panel. */
		state.screen_max_x = 1535;
		state.screen_max_y = 2047;
	}
	if (have_syn && enable_syn(&state)) return not_recognised();
	if (have_mxt && wake_mxt(&state, gesture_t100)) {
		stop(MXT, "waking it");
		return not_recognised();
	}
	if (state.mode == MODE_MXT_HID && enable_mxt_hid(&state)) {
		stop(MXT, "HID reports");
		return not_recognised();
	}
	if (mocha_touch_platform_seal(state.address)) {
		stop(have_syn ? SYN : MXT, "handing it over");
		return not_recognised();
	}
	state.ready = 1;
	if (have_syn) printf("MTCH chip: Synaptics at 20, name %.10s\n", (const char *)note[SYN].id);
	else printf("MTCH chip: Atmel maXTouch %02x/%02x at 4a\n", note[MXT].info[0], note[MXT].info[1]);
	return 0;
}

static int __efi_runtime runtime_syn_read(unsigned short reg, unsigned char *data,
					unsigned int len)
{
	unsigned char page[2] = { 0xff, (unsigned char)(reg >> 8) };
	unsigned char address = reg;
	if (mocha_touch_xfer(0, SYN_ADDR, page, 2, 0, 0)) return -1;
	return mocha_touch_xfer(0, SYN_ADDR, &address, 1, data, len);
}

static unsigned short __efi_runtime runtime_le16(const unsigned char *p)
{
	return p[0] | ((unsigned short)p[1] << 8);
}

static int __efi_runtime poll_syn(void)
{
	unsigned char data[80], status[9];
	unsigned int i, count, fingers = state.fingers;

	/* F01 status and attention bits are one read-to-clear sample. */
	if (runtime_syn_read(state.f01_data, status, state.intr_bytes + 1)) return -1;
	if ((status[0] & 0xc0) == 0x80 && (status[0] & 0x0f) < 6) {
		/* A reset ends every old contact. Never use the stale IRQ bits or
		 * object data from this snapshot, even if recovery succeeds. */
		for (i = 0; i < fingers; ++i) state.contacts[i].down = 0;
		state.pending_press = state.split_release = 0;
		if (mocha_touch_rmi_recover() ||
		    runtime_syn_read(state.f01_data, status, 1) || (status[0] & 0xc0))
			state.ready = 0;
		/* Deliver exactly one known lift, including on terminal failure. */
		return state.last_down || state.ready ? 1 : -1;
	}
	/* The other codes complain about the settings. Xiaomi's driver reads on. */
	if ((status[0] & 0xc0) || (status[0] & 0x0f) >= 6) return -1;
	for (i = 0; i < state.intr_bytes; ++i)
		if (status[1 + i] & state.touch_intr_mask[i]) break;
	if (i == state.intr_bytes) return 0;
	if (state.mode == MODE_F12) {
		if (state.f12_data15) {
			if (runtime_syn_read(state.f12_data15, status, (fingers + 7) / 8)) return -1;
			/* The S7040 can clear Data15 before the last Data1 lift. Read
			 * through the highest active or previously reported slot. */
			while (fingers && !state.contacts[fingers - 1].down &&
			       !(status[(fingers - 1) / 8] & (1U << ((fingers - 1) % 8))))
				--fingers;
			if (!fingers) return 0;
		}
		if (runtime_syn_read(state.data, data, fingers * 8)) return -1;
		for (i = 0; i < fingers; ++i) {
			state.contacts[i].down = data[i * 8] == 1;
			if (state.contacts[i].down) {
				state.contacts[i].x = runtime_le16(data + i * 8 + 1);
				state.contacts[i].y = runtime_le16(data + i * 8 + 3);
			}
		}
	} else {
		count = (fingers + 3) / 4;
		if (runtime_syn_read(state.data, status, count)) return -1;
		for (i = 0; i < fingers; ++i) {
			unsigned int finger_status = (status[i / 4] >> (2 * (i % 4))) & 3;
			state.contacts[i].down = finger_status == 1 || finger_status == 2;
			if (state.contacts[i].down) {
				if (runtime_syn_read(state.data + count + i * state.stride,
						     data, state.stride)) return -1;
				state.contacts[i].x = (data[0] << 4) | (data[2] & 15);
				state.contacts[i].y = (data[1] << 4) | (data[2] >> 4);
			}
		}
	}
	return 1;
}

static int __efi_runtime process_mxt(const unsigned char *msg)
{
	unsigned int id, slot, x, y, i;
	if (msg[0] == 0xff) return 0;
	if (msg[0] < state.min_id || msg[0] > state.max_id) return 1;
	id = msg[0] - state.min_id;
	if (state.touch_type == 100) {
		if (!id && (msg[1] & 0x40)) {
			for (i = 0; i < state.fingers; ++i) state.contacts[i].down = 0;
			return 1;
		}
		if (id < 2) return 1;
		slot = id - 2;
		if (slot >= state.fingers) return 1;
		state.contacts[slot].down = !!(msg[1] & 0x80);
		x = runtime_le16(msg + 2); y = runtime_le16(msg + 4);
	} else {
		slot = id;
		if (slot >= state.fingers) return 1;
		if ((msg[1] & 0xa0) == 0xa0 && state.last_down && slot == state.selected)
			state.split_release = 1;
		state.contacts[slot].down = !!(msg[1] & 0x80);
		x = (msg[2] << 4) | (msg[4] >> 4);
		y = (msg[3] << 4) | (msg[4] & 15);
		if (state.max_x < 1024) x >>= 2;
		if (state.max_y < 1024) y >>= 2;
	}
	if (state.contacts[slot].down) {
		state.contacts[slot].x = x; state.contacts[slot].y = y;
	}
	return 1;
}

static int __efi_runtime poll_mxt(void)
{
	unsigned char data[64], reg[2];
	const unsigned char *msg = data;
	unsigned int first;
	unsigned short addr;

	if (state.mode == MODE_MXT_HID) {
		if (mocha_touch_xfer(0, MXT_ADDR, 0, 0, data, state.hid_read_size)) return -1;
		if (data[3] != 0xfa || data[4] != 0) return 0;
		return process_mxt(data + 5);
	}
	/* T44 includes the first T5 message. Read the advertised remainder at
	 * T5 across polls so MTCH can deliver a press and its lift separately. */
	first = state.t44 && !state.t5_pending;
	addr = first ? state.t44 : state.t5;
	reg[0] = addr; reg[1] = addr >> 8;
	if (mocha_touch_xfer(0, MXT_ADDR, reg, 2, data, state.message_size + first)) return -1;
	if (first) {
		unsigned int count = *msg++;

		if (!count) return 0;
		state.t5_pending = count < state.report_ids ? count : state.report_ids;
	}
	if (*msg == 0xff) state.t5_pending = 0;
	else if (state.t5_pending) --state.t5_pending;
	return process_mxt(msg);
}

/* Exact floor(value * screen_max / wire_max) for inclusive 16-bit ranges.
 * ARM32 -Os emits a boot-only __aeabi_uidiv for ordinary division. */
static unsigned short __efi_runtime screen_coord(unsigned short value, unsigned short wire_max,
					       unsigned short screen_max)
{
	unsigned int remainder, divisor, bit, quotient = 0;

	if (wire_max == screen_max)
		return value;
	remainder = (unsigned int)value * screen_max;
	divisor = (unsigned int)wire_max << 15;
	for (bit = 1U << 15; bit; bit >>= 1, divisor >>= 1) {
		if (remainder >= divisor) {
			remainder -= divisor;
			quotient |= bit;
		}
	}
	return quotient;
}

int __efi_runtime mocha_touch_poll(struct mocha_touch_sample *out)
{
	unsigned int i, selected;
	int irq, result;
	unsigned char down = 0;
	unsigned short x = state.last_x, y = state.last_y;
	if (!out || !state.ready) return -1;
	if (state.pending_press) {
		state.pending_press = 0;
	} else {
		irq = mocha_touch_irq();
		if (irq < 0) return -1;
		if (!irq && !state.t5_pending) return 0;
		result = state.mode <= MODE_F12 ? poll_syn() : poll_mxt();
		if (result <= 0) return result;
	}
	selected = state.fingers;
	if (state.last_down && state.contacts[state.selected].down && !state.split_release)
		selected = state.selected;
	else {
		for (i = 0; i < state.fingers; ++i) {
			if (state.contacts[i].down) { selected = i; break; }
		}
	}
	if (state.last_down && (state.split_release || selected != state.selected)) {
		state.split_release = 0;
		state.pending_press = selected < state.fingers;
	} else if (selected < state.fingers) {
		down = 1; x = state.contacts[selected].x; y = state.contacts[selected].y;
		if (x > state.max_x || y > state.max_y) return -1;
		x = screen_coord(x, state.max_x, state.screen_max_x);
		y = screen_coord(y, state.max_y, state.screen_max_y);
		state.selected = selected;
	}
	if (down == state.last_down && (!down || (x == state.last_x && y == state.last_y)))
		return 0;
	state.last_down = down; state.last_x = x; state.last_y = y;
	out->source = state.mode <= MODE_F12 ? 1 : 2;
	out->down = down; out->x = x; out->y = y;
	out->max_x = state.screen_max_x; out->max_y = state.screen_max_y;
	return 1;
}
