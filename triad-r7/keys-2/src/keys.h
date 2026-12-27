/* What the six keys of the Mi Pad 1 do in Windows. No Windows and no hardware access here, so the tests compile this file too. */
#ifndef MOCHA_KEYS_H
#define MOCHA_KEYS_H

enum {
    KEY_POWER = 1, KEY_LOUDER = 2, KEY_QUIETER = 4,     /* GPIO lines */
    KEY_MENU = 8, KEY_HOME = 16, KEY_BACK = 32          /* below the screen, part of the touch controller */
};
#define KEY_BUTTONS 7u
#define KEY_TOUCH 56u
#define KEYS_HOLD_MS 2000u      /* holding the power key this long shuts Windows down */
#define KEYS_GLOW_MS 5000u      /* the lights of the touch keys go out so long after the last touch */

/* What Windows says about its own display: GUID_CONSOLE_DISPLAY_STATE. */
enum { DISPLAY_OFF = 0, DISPLAY_ON = 1, DISPLAY_DIM = 2, DISPLAY_UNKNOWN = 3 };

/* HID reports: the id, then one byte with these bits. */
enum { REPORT_KEYBOARD = 1, REPORT_CONSUMER = 2, REPORT_SYSTEM = 3, KEYS_REPORTS = 3, KEYS_REPORT_SIZE = 2 };
enum { HID_WIN = 1, HID_TAB = 2, HID_F24 = 4 };
enum { HID_LOUDER = 1, HID_QUIETER = 2, HID_GO_BACK = 4 };
enum { HID_POWER_DOWN = 1 };
extern const unsigned char mocha_keys_descriptor[];
extern const unsigned int mocha_keys_descriptor_size;

enum { DISPLAY_AWAKE = 1, DISPLAY_ASLEEP = 2 };

typedef struct {
    unsigned char report[KEYS_REPORTS]; /* what Windows has to see now, by report id - 1 */
    unsigned char light;                /* 1: the screen has to be lit */
    unsigned char by_windows;           /* 1: it is dark because Windows has switched its display off, not because of the power key */
    unsigned char windows;              /* that display: 0 not known, else DISPLAY_AWAKE or DISPLAY_ASLEEP */
    unsigned char glow;                 /* 1: the lights of the three touch keys have to be on */
    unsigned char started;
    unsigned char used;                 /* this press of the power key has done its work, its release does nothing */
    unsigned char off_sent;
    const unsigned char *macro;         /* rest of a key sequence, one step for each call */
    unsigned int last, stable;          /* the GPIO lines: previous reading, and after debouncing */
    unsigned int ignore;                /* held, but counts only after a release */
    unsigned int down;                  /* held and counted */
    unsigned int seen;                  /* every key that has counted since the start */
    unsigned int power_since;
    unsigned int touched;               /* the last time that a finger or a key was there */
} MochaKeys;

void mocha_keys_init(MochaKeys *k);
/* raw: every key that reads as held. finger: something touches the screen. display: DISPLAY_*. Call it every 20 ms, and only once Windows has taken the
 * reports of the call before: a report can be a press whose release is in the next one. */
void mocha_keys_step(MochaKeys *k, unsigned int raw, int finger, unsigned int display, unsigned int now_ms);
/* The device stops: nothing is held any more, the screen is lit and the lights of the keys are out. */
void mocha_keys_stop(MochaKeys *k);

#endif
