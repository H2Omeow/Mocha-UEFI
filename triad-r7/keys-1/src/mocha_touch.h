/* The patched touch/mocha_touch_decoder.c as the Windows driver sees it. sample and probe are those of touch-efi/overlay/mocha_touch.h. */
#ifndef MOCHA_TOUCH_DRIVER_H
#define MOCHA_TOUCH_DRIVER_H

struct mocha_touch_sample {
    unsigned char source, down;
    unsigned short x, y, max_x, max_y;
};
struct mocha_touch_probe {
    unsigned int rmi_evidence, mxt_evidence;
    int rmi_result, mxt_result;
    unsigned char mode;
};
struct mocha_touch_keys_info {
    unsigned char variant, report_id, control;
};
void mocha_touch_decoder_evidence(struct mocha_touch_probe *out);
int mocha_touch_poll(struct mocha_touch_sample *out);

int mocha_touch_find_rmi_keys(unsigned short *data);
int mocha_touch_read_rmi_keys(unsigned short data, unsigned char *bits);
int mocha_touch_attach_mxt(unsigned char mode, struct mocha_touch_keys_info *info);
unsigned char mocha_touch_mxt_keys(void);
void mocha_touch_forget(void);

#endif
