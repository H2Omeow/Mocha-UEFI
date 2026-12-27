#ifndef MOCHA_HID_REPORT_H
#define MOCHA_HID_REPORT_H

#include "../../touch-win32/contact.h"

enum { MOCHA_INPUT_REPORT_ID = 1, MOCHA_FEATURE_REPORT_ID = 2 };
enum { MOCHA_INPUT_REPORT_SIZE = 10, MOCHA_FEATURE_REPORT_SIZE = 2 };

extern const uint8_t mocha_report_descriptor[];
extern const unsigned int mocha_report_descriptor_size;

void mocha_make_report(uint8_t report[MOCHA_INPUT_REPORT_SIZE], MtAction action,
                       MtPoint point, uint16_t scan_time);
void mocha_suspend_contact(MtContact *contact, MtEmit emit, void *context);
int mocha_get_feature(uint8_t report_id, uint8_t *report, uint32_t length);

#endif
