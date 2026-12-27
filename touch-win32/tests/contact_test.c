#include "../contact.h"
#include <assert.h>
#include <stdio.h>

static const uint8_t frame[MT_SIZE] = {
    'M','T','C','H',1,24,1,3, 0x78,0x56,0x34,0x12, 0x01,0x02,0x03,0x04,
    0xff,0x07,0xff,0x0f, 0,0,0,0
};

static void decoder(void) {
    uint8_t bytes[MT_SIZE];
    for (unsigned i = 0; i < MT_SIZE; ++i) bytes[i] = frame[i];
    MtSample s = {0};
    assert(mt_decode(bytes, 24, 0, &s) == MT_VALID);
    assert(s.sequence == 0x12345678 && s.source == MT_RMI4 && s.down == 1);
    assert(s.x == 513 && s.y == 1027 && s.max_x == 2047 && s.max_y == 4095);
    for (unsigned n = 0; n <= 48; ++n)
        if (n != 24) assert(mt_decode(bytes, n, 0, &s) == MT_BAD_SIZE);
    assert(mt_decode(NULL, 24, 0, &s) == MT_BAD_SIZE);
    for (unsigned i = 0; i < 6; ++i) {
        bytes[i] ^= 1;
        assert(mt_decode(bytes, 24, 0, &s) == MT_BAD_HEADER);
        bytes[i] ^= 1;
    }
    for (unsigned i = 0; i <= 255; ++i) {
        bytes[6] = (uint8_t)i;
        MtDecode expected = (i == 1 || i == 2) ? MT_VALID : (i == 127) ? MT_FIXTURE_DISABLED : MT_BAD_SOURCE;
        assert(mt_decode(bytes, 24, 0, &s) == expected);
        if (i == 127) assert(mt_decode(bytes, 24, 1, &s) == MT_VALID);
    }
    bytes[6] = MT_MAXTOUCH;
    for (unsigned i = 0; i <= 255; ++i) {
        bytes[7] = (uint8_t)i;
        assert(mt_decode(bytes, 24, 0, &s) == ((i & ~3u) ? MT_BAD_FLAGS : (i & 1) ? MT_VALID : MT_NOT_READY));
    }
    bytes[7] = 1;
    assert(mt_decode(bytes, 24, 0, &s) == MT_VALID && !s.down);
    for (unsigned i = 20; i < 24; ++i) {
        bytes[i] = 1;
        assert(mt_decode(bytes, 24, 0, &s) == MT_BAD_RESERVED);
        bytes[i] = 0;
    }
    bytes[13] = 0xff;
    assert(mt_decode(bytes, 24, 0, &s) == MT_BAD_BOUNDS);
    bytes[13] = frame[13]; bytes[16] = bytes[17] = 0;
    assert(mt_decode(bytes, 24, 0, &s) == MT_BAD_BOUNDS);
    assert(s.x == 513 && s.max_x == 2047); /* No parsing failure overwrote the cache. */
}

static void mapping(void) {
    MtScreen s = {-1280,-200,3200,1200};
    MtSample p = {.max_x = 65535, .max_y = 65535};
    assert(mt_screen_valid(s));
    assert(mt_map(&p, s).x == -1280 && mt_map(&p, s).y == -200);
    p.x = p.y = 65535;
    assert(mt_map(&p, s).x == 1919 && mt_map(&p, s).y == 999);
    p.x = p.y = 32768;
    assert(mt_map(&p, s).x == 320 && mt_map(&p, s).y == 400);
    assert(mt_map(&p, (MtScreen){-1,-9,1,1}).x == -1);
    assert(!mt_screen_valid((MtScreen){0,0,0,1}));
    assert(!mt_screen_valid((MtScreen){32767,0,1,1}));
    assert(!mt_screen_valid((MtScreen){0,-32769,1,1}));
    assert(!mt_screen_valid((MtScreen){INT32_MAX,INT32_MIN,INT32_MAX,1}));
    assert(mt_screen_valid((MtScreen){-32768,-32768,65535,65535}));
    s = (MtScreen){-32768,-32768,65535,65535};
    int32_t previous = -32769;
    for (uint32_t i = 0; i <= 65535; ++i) {
        p.x = p.y = (uint16_t)i;
        MtPoint point = mt_map(&p, s);
        assert(point.x == point.y && point.x >= previous && point.x <= 32766);
        previous = point.x;
    }
    assert(previous == 32766);
    int sizes[] = {1,2,3,600,1080,1536,3200,32768,65534,65535};
    for (unsigned j = 0; j < sizeof(sizes)/sizeof(*sizes); ++j) {
        int size = sizes[j];
        for (int i = 0; i < size; ++i) {
            uint32_t value = mt_absolute(-32768 + i, -32768, size);
            assert(value <= 65535 && (uint64_t)value * size / 65536 == (unsigned)i);
            if (i == 0) assert(value == 0);
            else if (i == size - 1) assert(value == 65535);
        }
    }
}

typedef struct { MtAction actions[40]; MtPoint points[40]; unsigned n; int fail_next; } Trace;
static int emit(void *ctx, MtAction action, MtPoint p, MtScreen screen) {
    Trace *t = ctx;
    assert(t->n < 40 && mt_screen_valid(screen));
    t->actions[t->n] = action;
    t->points[t->n++] = p;
    if (t->fail_next) { t->fail_next = 0; return 0; }
    return 1;
}

static void lifecycle(void) {
    MtContact c = {0}; Trace t = {0}; MtScreen screen = {-300,40,1000,900};
    MtSample s = {.sequence=UINT32_MAX-1, .x=1024,.y=0, .max_x=2048,.max_y=4096,.source=1,.down=0};
    uint32_t now = UINT32_MAX - 25;
    assert(mt_observe(&c, &s, screen, now, 1, emit, &t) == MT_OK && !t.n);
    s.down = 1; ++s.sequence;
    assert(mt_observe(&c, &s, screen, now, 1, emit, &t) == MT_OK && t.actions[0] == MT_DOWN);
    now += 20;
    assert(mt_observe(&c, &s, screen, now, 1, emit, &t) == MT_OK && t.n == 1);
    now += 40;
    assert(mt_observe(&c, &s, screen, now, 1, emit, &t) == MT_OK && t.actions[1] == MT_UPDATE);
    ++s.sequence; s.x = s.max_x; s.y = s.max_y;
    assert(!s.sequence && mt_observe(&c, &s, screen, now+20, 1, emit, &t) == MT_OK);
    assert(t.actions[2] == MT_UPDATE && t.points[2].x == 699 && t.points[2].y == 939);
    ++s.sequence; s.down = 0; s.x = s.y = 0;
    assert(mt_observe(&c, &s, screen, now+40, 1, emit, &t) == MT_OK);
    assert(t.actions[3] == MT_UP && t.points[3].x == 699 && t.points[3].y == 939 && !c.active);
    assert(mt_observe(&c, &s, screen, now+60, 1, emit, &t) == MT_OK && t.n == 4);
    ++s.sequence; s.down = 1;
    assert(mt_observe(&c, &s, screen, now+80, 0, emit, &t) == MT_OK && t.n == 5);
    assert(mt_observe(&c, &s, screen, now+200, 0, emit, &t) == MT_OK && t.n == 5);
    t.fail_next = 1;
    assert(mt_observe(&c, NULL, screen, now+300, 0, emit, &t) == MT_OUTPUT_FAILED);
    assert(c.active && c.release_pending && c.wait_for_lift && t.actions[5] == MT_CANCEL);
    assert(mt_observe(&c, &s, screen, now+320, 0, emit, &t) == MT_OK && t.n == 7);
    assert(!c.active && !c.release_pending && t.actions[6] == MT_CANCEL);
    ++s.sequence; s.x = 1;
    assert(mt_observe(&c, &s, screen, now+340, 0, emit, &t) == MT_OK && t.n == 7);
    ++s.sequence; s.down = 0;
    assert(mt_observe(&c, &s, screen, now+360, 0, emit, &t) == MT_OK && !c.wait_for_lift);
    ++s.sequence; s.down = 1;
    assert(mt_observe(&c, &s, screen, now+380, 0, emit, &t) == MT_OK && t.actions[7] == MT_DOWN);
    ++s.x;
    assert(mt_observe(&c, &s, screen, now+400, 0, emit, &t) == MT_CONFLICT);
    assert(t.actions[8] == MT_CANCEL && !c.active);
    s.sequence -= 2;
    assert(mt_observe(&c, &s, screen, now+420, 0, emit, &t) == MT_STALE && t.n == 9);
}

static void changes_and_failures(void) {
    MtContact c = {0}; Trace t = {0}; MtScreen a = {0,0,100,200}, b = {-20,30,127,200};
    MtSample s = {.max_x=999,.max_y=999,.source=1,.down=1};
    assert(mt_observe(&c,&s,a,100,1,emit,&t) == MT_OK && c.active);
    assert(mt_display_change(&c,1,emit,&t) == MT_OK && !c.active && t.n == 1);
    assert(mt_observe(&c,&s,b,120,1,emit,&t) == MT_OK && !c.active && t.n == 1);
    ++s.sequence; s.down=0;
    assert(mt_observe(&c,&s,b,140,0,emit,&t) == MT_OK);
    ++s.sequence; s.down=1;
    assert(mt_observe(&c,&s,b,160,0,emit,&t) == MT_OK);
    assert(mt_display_change(&c,0,emit,&t) == MT_OK && t.actions[2] == MT_CANCEL);
    s.down=0; ++s.sequence;
    assert(mt_observe(&c,&s,b,180,1,emit,&t) == MT_OK);
    ++s.sequence; s.down=1; t.fail_next=1;
    assert(mt_observe(&c,&s,b,200,1,emit,&t) == MT_OUTPUT_FAILED && !c.active && c.wait_for_lift);
    assert(mt_observe(&c,&s,b,220,1,emit,&t) == MT_OK && t.n == 4);
    s.source=2; s.sequence=0; s.down=0;
    assert(mt_observe(&c,&s,b,240,1,emit,&t) == MT_OK && !c.wait_for_lift);
    s.down=1; ++s.sequence;
    assert(mt_observe(&c,&s,b,260,1,emit,&t) == MT_OK && c.active);
    s.source=1;
    assert(mt_observe(&c,&s,b,280,1,emit,&t) == MT_OK && t.actions[5]==MT_CANCEL && !c.active);
    s.down=0; ++s.sequence;
    assert(mt_observe(&c,&s,b,300,1,emit,&t) == MT_OK);
    s.down=1; ++s.sequence;
    assert(mt_observe(&c,&s,b,320,1,emit,&t) == MT_OK && c.active);
    s.down=0; ++s.sequence; t.fail_next=1;
    assert(mt_observe(&c,&s,b,340,1,emit,&t)==MT_OUTPUT_FAILED && c.release_pending);
    assert(mt_observe(&c,&s,b,360,1,emit,&t)==MT_OK && !c.active && t.actions[t.n-1]==MT_UP);
}

int main(void) {
    decoder(); mapping(); lifecycle(); changes_and_failures();
    puts("PASS decoder, sequence wrap/duplicates, press/lift, cache, recovery, geometry and absolute pixels");
    return 0;
}
