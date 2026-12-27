#ifndef MOCHA_AV_VERDICT_H
#define MOCHA_AV_VERDICT_H

/* The exit code, terminal stdout record, and original load evidence are independent. */
enum av_state { AV_PENDING, AV_RUNNING, AV_PASS, AV_FAIL, AV_UNTESTABLE };
static int same(const char *a, const char *b) { while (*a && *a == *b) { ++a; ++b; } return *a == *b; }
static int begins(const char *s, const char *p) { while (*p && *p == *s) { ++p; ++s; } return !*p && *s; }
static enum av_state classify(int speaker, unsigned rc, const char *line) {
    if (!speaker) {
        if (rc == 0 && same(line, "WIFI PASS: board AP scan + verified local gateway echo (TX/RX)")) return AV_PASS;
        if (rc == 1 && begins(line, "WIFI FAIL: ")) return AV_FAIL;
        return AV_UNTESTABLE;
    }
    if (rc == 0 && same(line, "SPK_RESULT rc=0 status=PASS_PHYSICAL")) return AV_PASS;
    if (rc == 11 && same(line, "SPK_RESULT rc=11 status=TARGET_NOT_READY")) return AV_FAIL;
    if (rc == 15 && same(line, "SPK_RESULT rc=15 status=PLAYBACK_FAILED")) return AV_FAIL;
    /* No listener, no endpoint or missing infrastructure is not positive evidence. */
    return AV_UNTESTABLE;
}
static int eligible(int loads, enum av_state wifi, enum av_state speaker) {
    return loads && wifi == AV_PASS && speaker == AV_PASS;
}
/* One complete, printable final line; never accept a success-looking substring in other output. */
static int tail_line(const char *p, unsigned n, int truncated_head, char *out, unsigned cap) {
    unsigned a = n, b, i;
    if (cap) out[0] = 0;
    if (!cap || !a || p[a-1] != '\n') return 0;
    --a;
    if (a && p[a-1] == '\r') --a;
    b = a;
    while (a && p[a-1] != '\n') --a;
    if (a == b || (!a && truncated_head) || b-a >= cap) return 0;
    for (i = a; i < b; ++i) if ((unsigned char)p[i] < 32 || (unsigned char)p[i] > 126) return 0;
    for (i = a; i < b; ++i) out[i-a] = p[i];
    out[b-a] = 0; return 1;
}
#endif
