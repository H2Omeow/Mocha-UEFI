#ifndef MOCHA_CONTACT_H
#define MOCHA_CONTACT_H

#if defined(_MSC_VER) && !__STDC_HOSTED__
/* The local freestanding ARM compiler ships without a target CRT or headers. */
typedef unsigned char uint8_t;
typedef unsigned short uint16_t;
typedef unsigned int uint32_t;
typedef int int32_t;
_Static_assert(sizeof(uint16_t) == 2 && sizeof(uint32_t) == 4, "fixed-width ABI");
#else
#include <stdint.h>
#endif

enum { MT_SIZE = 24, MT_POLL_MS = 20, MT_IDLE_MS = 500, MT_HOLD_MS = 60 };
enum { MT_RMI4 = 1, MT_MAXTOUCH = 2, MT_FIXTURE = 127 };

typedef struct {
    uint32_t sequence;
    uint16_t x, y, max_x, max_y;
    uint8_t source, down;
} MtSample;

typedef struct { int32_t left, top, width, height; } MtScreen;
typedef struct { int32_t x, y; } MtPoint;

typedef enum {
    MT_VALID, MT_BAD_SIZE, MT_BAD_HEADER, MT_BAD_SOURCE, MT_FIXTURE_DISABLED,
    MT_BAD_FLAGS, MT_NOT_READY, MT_BAD_BOUNDS, MT_BAD_RESERVED
} MtDecode;

typedef enum { MT_DOWN, MT_UPDATE, MT_UP, MT_CANCEL } MtAction;
/* Terminal recovery distinguishes confirmed delivery from abandoning an expired contact. */
enum { MT_EMIT_FAILED, MT_EMIT_DELIVERED, MT_EMIT_RELEASE_UNCONFIRMED };
typedef int (*MtEmit)(void *context, MtAction action, MtPoint point, MtScreen screen);
typedef enum { MT_OK, MT_STALE, MT_CONFLICT, MT_OUTPUT_FAILED } MtResult;

typedef struct {
    MtSample last_sample;         /* Last accepted source and sequence, even after a lift. */
    MtPoint injected;             /* Last confirmed pixel used for UPDATE/UP. */
    MtScreen contact_screen;
    uint32_t last_sent_ms;
    int have_sample, active, wait_for_lift, release_pending;
    MtAction release_action;
} MtContact;

MtDecode mt_decode(const uint8_t *bytes, uint32_t size, int allow_fixture, MtSample *out);
int mt_screen_valid(MtScreen screen);
MtPoint mt_map(const MtSample *sample, MtScreen screen);
uint32_t mt_absolute(int32_t pixel, int32_t origin, int32_t extent);
MtResult mt_observe(MtContact *contact, const MtSample *sample, MtScreen screen,
                    uint32_t now, int touch_keepalive, MtEmit emit, void *context);
MtResult mt_interrupt(MtContact *contact, MtEmit emit, void *context);
MtResult mt_display_change(MtContact *contact, int os_cancelled_touch, MtEmit emit, void *context);

#endif
