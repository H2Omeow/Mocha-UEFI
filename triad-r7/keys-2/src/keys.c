#include "keys.h"

/* Same form as the inbox GPIO button driver (msgpiowin32.sys): one bit for each key. */
const unsigned char mocha_keys_descriptor[] = {
    0x05, 0x01, 0x09, 0x06, 0xa1, 0x01,             /* Generic Desktop, Keyboard */
    0x85, REPORT_KEYBOARD,
    0x05, 0x07,
    0x09, 0xe3, 0x09, 0x2b, 0x09, 0x73,             /* Left GUI, Tab, F24 */
    0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x03, 0x81, 0x02,
    0x95, 0x05, 0x81, 0x03,
    0xc0,
    0x05, 0x0c, 0x09, 0x01, 0xa1, 0x01,             /* Consumer Control */
    0x85, REPORT_CONSUMER,
    0x09, 0xe9, 0x09, 0xea, 0x0a, 0x24, 0x02,       /* Volume Up, Volume Down, AC Back */
    0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x03, 0x81, 0x02,
    0x95, 0x05, 0x81, 0x03,
    0xc0,
    0x05, 0x01, 0x09, 0x80, 0xa1, 0x01,             /* Generic Desktop, System Control */
    0x85, REPORT_SYSTEM,
    0x09, 0x81,                                     /* System Power Down */
    0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x01, 0x81, 0x02,
    0x95, 0x07, 0x81, 0x03,
    0xc0
};
const unsigned int mocha_keys_descriptor_size = sizeof(mocha_keys_descriptor);

/* Win+Tab opens the task view. It is a tap: held, it would repeat, and open and close the view again and again. */
static const unsigned char task_view[] = { HID_WIN, HID_WIN | HID_TAB, HID_WIN, 0 };
/* F24 has no meaning of its own, but any key wakes a display that Windows has switched off by itself. */
static const unsigned char wake[] = { HID_F24, 0 };

void mocha_keys_init(MochaKeys *k)
{
    MochaKeys fresh = { 0 };
    fresh.light = 1;
    *k = fresh;
}

void mocha_keys_stop(MochaKeys *k)
{
    MochaKeys was = *k;
    mocha_keys_init(k);
    k->seen = was.seen;
    k->windows = was.windows;
}

void mocha_keys_step(MochaKeys *k, unsigned int raw, int finger, unsigned int display, unsigned int now)
{
    unsigned int buttons = raw & KEY_BUTTONS, touch = raw & KEY_TOUCH, held, pressed, released, same;
    int off = 0;

    if (!k->started) {
        k->started = 1;
        k->last = k->stable = buttons;
        k->ignore = raw;                    /* held since before the start */
        k->touched = now;
    }
    /* Windows switches its display off after a time without input, and the light follows. When the display comes back, so does the light, but
     * not against the power key. "Off" says nothing before the first "on": Windows may begin with it. */
    if (display == DISPLAY_ON || display == DISPLAY_DIM) {
        if (k->by_windows) k->light = 1;
        k->by_windows = 0;
        k->windows = DISPLAY_AWAKE;
    } else if (display == DISPLAY_OFF && k->windows == DISPLAY_AWAKE) {
        k->by_windows = k->light;
        k->light = 0;
        k->windows = DISPLAY_ASLEEP;
    }

    same = ~(buttons ^ k->last);            /* the contacts bounce: a line counts once two readings in a row agree */
    k->stable = (k->stable & ~same) | (buttons & same);
    k->last = buttons;

    held = k->stable | touch;
    k->ignore &= held;
    /* A hand on the screen brushes the keys below it, and a dark screen may be wiped. The stock driver ignores the first case too. */
    if (finger || !k->light) k->ignore |= touch & ~k->down;
    held &= ~k->ignore;
    pressed = held & ~k->down;
    released = k->down & ~held;
    k->down = held;
    k->seen |= held;

    if (pressed & KEY_POWER) {
        k->power_since = now;
        k->used = 0;
        if (!k->light || k->windows == DISPLAY_ASLEEP) {
            k->light = k->used = 1;
            k->by_windows = 0;
            k->macro = wake;
        }
    }
    if ((held & KEY_POWER) && !k->off_sent && now - k->power_since >= KEYS_HOLD_MS) {
        k->light = k->used = k->off_sent = 1;
        off = 1;
    }
    if (released & KEY_POWER) {
        if (!k->used) k->light = k->by_windows = 0;
        k->off_sent = 0;
    }
    if (pressed & KEY_MENU) k->macro = task_view;

    /* The touch keys shine while somebody uses the tablet, and never below a dark screen. */
    if (finger || held) k->touched = now;
    k->glow = k->light && now - k->touched < KEYS_GLOW_MS;

    k->report[REPORT_KEYBOARD - 1] = (held & KEY_HOME) ? HID_WIN : 0;
    if (k->macro) {
        k->report[REPORT_KEYBOARD - 1] |= *k->macro++;
        if (!*k->macro) k->macro = 0;
    }
    k->report[REPORT_CONSUMER - 1] = ((held & KEY_LOUDER) ? HID_LOUDER : 0) | ((held & KEY_QUIETER) ? HID_QUIETER : 0) |
                                     ((held & KEY_BACK) ? HID_GO_BACK : 0);
    k->report[REPORT_SYSTEM - 1] = off ? HID_POWER_DOWN : 0;
}
