#ifndef MOCHA_LIVE_TRACE_ENDPOINT_REPORT_H
#define MOCHA_LIVE_TRACE_ENDPOINT_REPORT_H

#include <stddef.h>
#include <stdint.h>

/* audio-state-field/menu.h caps native stdout before appending this trailer. */
#define ML_REPORT_NATIVE_MAX (384u * 1024u + 128u)
#define ML_REPORT_MAX (ML_REPORT_NATIVE_MAX + sizeof("\r\n[triad] native_exit=21\r\n") - 1u)

struct ml_report_input {
    const unsigned char *p;
    size_t left;
};

/* Only the board instance and the reserved-name check fold ASCII case. */
static unsigned char ml_report_upper(unsigned char c)
{
    return c >= 'a' && c <= 'z' ? (unsigned char)(c - 'a' + 'A') : c;
}

static int ml_report_match(struct ml_report_input *in, const char *text, int fold)
{
    size_t n = 0;
    while (text[n]) {
        if (n == in->left) return 0;
        unsigned char c = in->p[n], expected = (unsigned char)text[n];
        if (c != expected && (!fold || ml_report_upper(c) != ml_report_upper(expected))) return 0;
        ++n;
    }
    in->p += n;
    in->left -= n;
    return 1;
}

static int ml_report_take(struct ml_report_input *in, const char *text)
{
    return ml_report_match(in, text, 0);
}

static int ml_report_nibble(unsigned char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static int ml_report_hex32(struct ml_report_input *in, uint32_t *out)
{
    uint32_t value = 0;
    if (in->left < 8) return 0;
    for (unsigned i = 0; i < 8; ++i) {
        int digit = ml_report_nibble(in->p[i]);
        if (digit < 0) return 0;
        value = (value << 4) | (unsigned)digit;
    }
    in->p += 8;
    in->left -= 8;
    *out = value;
    return 1;
}

static int ml_report_decimal(struct ml_report_input *in, uint32_t *out)
{
    uint32_t value = 0;
    size_t n = 0;
    while (n < in->left && in->p[n] >= '0' && in->p[n] <= '9') {
        unsigned digit = in->p[n] - '0';
        if ((n && !value) || value > UINT32_MAX / 10u ||
            (value == UINT32_MAX / 10u && digit > UINT32_MAX % 10u)) return 0;
        value = value * 10u + digit;
        ++n;
    }
    if (!n) return 0;
    in->p += n;
    in->left -= n;
    *out = value;
    return 1;
}

static int ml_report_board(struct ml_report_input *in)
{
    /* eo_scan compares EO_TARGET case-insensitively. Each board_id requires
     * DN_STARTED and excludes DN_HAS_PROBLEM. Other flags can change. */
    uint32_t flags;
    return ml_report_take(in, "  target.instance=") && ml_report_match(in, "ACPI\\MOCH0002\\0", 1) &&
           ml_report_take(in, "\r\n  target.version=0.2.0.0\r\ntarget.cfgret=0 flags=0x") &&
           ml_report_hex32(in, &flags) && (flags & 8u) && !(flags & 0x400u) &&
           ml_report_take(in, " problem=0\r\n");
}

static int ml_report_id(struct ml_report_input *in, char id[56])
{
    static const char format[] = "{0.0.0.00000000}.{hhhhhhhh-hhhh-hhhh-hhhh-hhhhhhhhhhhh}";
    if (!ml_report_take(in, "  board_render_id=") || in->left < sizeof(format) - 1) return 0;
    for (size_t i = 0; i < sizeof(format) - 1; ++i) {
        unsigned char c = in->p[i];
        if (format[i] == 'h' ? ml_report_nibble(c) < 0 : c != (unsigned char)format[i]) return 0;
        id[i] = (char)c;
    }
    id[sizeof(format) - 1] = 0;
    in->p += sizeof(format) - 1;
    in->left -= sizeof(format) - 1;
    return ml_report_take(in, "\r\n");
}

static int ml_report_states(struct ml_report_input *in)
{
    uint32_t value;
    if (!ml_report_take(in, "public_GetState=0x") || !ml_report_hex32(in, &value) ||
        (value != 1 && value != 2 && value != 4 && value != 8) ||
        !ml_report_take(in, "\r\nregistry_DeviceState=")) return 0;
    if (ml_report_take(in, "0x")) return ml_report_hex32(in, &value) && ml_report_take(in, "\r\n");
    /* Stable registry errors also pass same_snapshot. AP_BAD_ID discards the ID. */
    static const char *const names[] = {
        "OPEN_KEY", "QUERY_VALUE_INFO", "WRONG_TYPE", "WRONG_SIZE", "READ_VALUE", "METADATA_CHANGED"
    };
    for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
        if (ml_report_take(in, names[i]))
            return ml_report_take(in, " win32=") && ml_report_decimal(in, &value) &&
                   ml_report_take(in, " type=") && ml_report_decimal(in, &value) &&
                   ml_report_take(in, " bytes=") && ml_report_decimal(in, &value) && ml_report_take(in, "\r\n");
    }
    return 0;
}

static int ml_report_recheck(struct ml_report_input *in)
{
    /* History lines have no authority to name an endpoint. Only the second
     * board block ends this section. Reserve all structural labels in it. */
    static const char *const reserved[] = {"target.", "board_render_id", "public_GetState", "registry_DeviceState",
        "event65", "AUSTATE", "[triad]", "Report truncated", "Board endpoint or state changed", "Worker unavailable;", "20 s timeout;"};
    while (in->left) {
        struct ml_report_input line = *in;
        if (ml_report_take(&line, "  target.instance=")) return ml_report_board(in);
        size_t n = 0;
        while (n < in->left && in->p[n] != '\r') {
            unsigned char c = in->p[n++];
            if ((c < 32 && c != '\t') || c > 126) return 0;
        }
        if (in->left - n < 2 || in->p[n + 1] != '\n') return 0;
        line.left = n;
        while (line.left && (*line.p == ' ' || *line.p == '\t')) { ++line.p; --line.left; }
        if (!line.left) return 0;
        for (size_t i = 0; i < sizeof(reserved) / sizeof(reserved[0]); ++i)
            if (ml_report_match(&line, reserved[i], 1)) return 0;
        in->p += n + 2;
        in->left -= n + 2;
    }
    return 0;
}

static int ml_report_committed(struct ml_report_input *in)
{
    /* collect_history emits event65 only after same_snapshot succeeds. */
    static const char *const incomplete[] = {"QUERY_FAILED", "RENDER_FAILED", "NEXT_FAILED", "INVALID_RECORD",
        "SCAN_LIMIT", "FILE_UNAVAILABLE", "EVENTLOG_UNAVAILABLE"};
    if (!ml_report_take(in, "event65=")) return 0;
    int scanned = ml_report_take(in, "SCANNED");
    if (!scanned) {
        size_t i = 0;
        while (i < sizeof(incomplete) / sizeof(incomplete[0]) && !ml_report_take(in, incomplete[i])) ++i;
        if (i == sizeof(incomplete) / sizeof(incomplete[0])) return 0;
    }
    uint32_t count;
    if (!ml_report_take(in, " scanned=") || !ml_report_decimal(in, &count) ||
        !ml_report_take(in, " matched=") || !ml_report_decimal(in, &count) ||
        !ml_report_take(in, " shown=") || !ml_report_decimal(in, &count) ||
        !ml_report_take(in, " (newest first)\r\n")) return 0;
    const char *tail = scanned ? "AUSTATE SNAPSHOT_ONLY rc=20\r\n\r\n[triad] native_exit=20\r\n" :
                                 "AUSTATE INCOMPLETE rc=21\r\n\r\n[triad] native_exit=21\r\n";
    return ml_report_take(in, tail) && !in->left;
}

/* Read exactly 'bytes' from the launcher's committed in-memory AUSTATE report.
 * Return 1 with the case-preserved, NUL-terminated ID. On failure return 0 and
 * clear all 56 output bytes. A null output pointer also returns 0. */
static int ml_report_endpoint(const unsigned char *data, size_t bytes, char out[56])
{
    if (!out) return 0;
    struct ml_report_input in = {data, bytes};
    char id[56];
    int ok = data && bytes <= ML_REPORT_MAX && ml_report_board(&in) && ml_report_id(&in, id) &&
             ml_report_states(&in) && ml_report_recheck(&in) && ml_report_committed(&in);
    for (size_t i = 0; i < sizeof(id); ++i) out[i] = ok ? id[i] : 0;
    return ok;
}

#endif
