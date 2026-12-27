#include "report.h"

/* The OEM 7.9 inch panel data specifies a 120 by 160 mm active area. */
const uint8_t mocha_report_descriptor[] = {
    0x05, 0x0d,       /* Digitizers */
    0x09, 0x04,       /* Touch Screen */
    0xa1, 0x01,       /* Application */
    0x85, MOCHA_INPUT_REPORT_ID,
    0x09, 0x22,       /* Finger */
    0xa1, 0x02,       /* Logical collection */
    0x09, 0x42,       /* Tip switch */
    0x15, 0x00, 0x25, 0x01,
    0x75, 0x01, 0x95, 0x01, 0x81, 0x02,
    0x95, 0x07, 0x81, 0x03, /* padding */
    0x75, 0x08, 0x95, 0x01,
    0x09, 0x51, 0x81, 0x02, /* Contact identifier, always zero */
    0x05, 0x01,       /* Generic Desktop */
    0x15, 0x00, 0x26, 0xfe, 0x7f, /* logical 0..32766 */
    0x35, 0x00, 0x55, 0x0f, 0x65, 0x11, /* tenths of a centimetre */
    0x75, 0x10, 0x95, 0x01,
    0x46, 0x78, 0x00, 0x09, 0x30, 0x81, 0x02, /* X, 120 mm */
    0x46, 0xa0, 0x00, 0x09, 0x31, 0x81, 0x02, /* Y, 160 mm */
    0xc0,
    0x05, 0x0d,       /* Digitizers */
    0x09, 0x56,       /* Scan time, 100 microseconds */
    0x15, 0x00, 0x27, 0xff, 0xff, 0x00, 0x00,
    0x35, 0x00, 0x47, 0xff, 0xff, 0x00, 0x00,
    0x55, 0x0c, 0x66, 0x01, 0x10,
    0x75, 0x10, 0x95, 0x01, 0x81, 0x02,
    0x09, 0x54,       /* Contact count, including a reported lift */
    0x15, 0x00, 0x25, 0x01, 0x35, 0x00, 0x45, 0x01,
    0x55, 0x00, 0x65, 0x00,
    0x75, 0x08, 0x95, 0x01, 0x81, 0x02,
    0x85, MOCHA_FEATURE_REPORT_ID,
    0x09, 0x55,       /* Contact count maximum */
    0x75, 0x08, 0x95, 0x01, 0xb1, 0x02,
    0xc0
};

const unsigned int mocha_report_descriptor_size = sizeof(mocha_report_descriptor);

void mocha_make_report(uint8_t report[MOCHA_INPUT_REPORT_SIZE], MtAction action,
                       MtPoint point, uint16_t scan_time)
{
    report[0] = MOCHA_INPUT_REPORT_ID;
    report[1] = (action == MT_DOWN || action == MT_UPDATE) ? 1 : 0;
    report[2] = 0;
    report[3] = (uint8_t)point.x;
    report[4] = (uint8_t)(point.x >> 8);
    report[5] = (uint8_t)point.y;
    report[6] = (uint8_t)(point.y >> 8);
    report[7] = (uint8_t)scan_time;
    report[8] = (uint8_t)(scan_time >> 8);
    report[9] = 1;
}

void mocha_suspend_contact(MtContact *contact, MtEmit emit, void *context)
{
    (void)mt_interrupt(contact, emit, context);
    /* The firmware sequence can restart after sleep. Keep the pending release
       and wait-for-lift state until delivery and actual lift, respectively. */
    contact->have_sample = 0;
}

int mocha_get_feature(uint8_t report_id, uint8_t *report, uint32_t length)
{
    if (report_id != MOCHA_FEATURE_REPORT_ID || !report ||
        length < MOCHA_FEATURE_REPORT_SIZE)
        return 0;
    report[0] = MOCHA_FEATURE_REPORT_ID;
    report[1] = 1;
    return 1;
}
