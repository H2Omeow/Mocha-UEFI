/* Host-only mirror of touch-efi/overlay/mocha_touch.h's sample ABI. */
#ifndef MOCHA_TOUCH_TEST_H
#define MOCHA_TOUCH_TEST_H
struct mocha_touch_sample {
	unsigned char source, down;
	unsigned short x, y, max_x, max_y;
};
struct mocha_touch_probe {
	unsigned int rmi_evidence, mxt_evidence;
	int rmi_result, mxt_result;
	unsigned char mode;
};
void mocha_touch_decoder_evidence(struct mocha_touch_probe *out);
int mocha_touch_decoder_init(void);
int mocha_touch_poll(struct mocha_touch_sample *out);
#endif
