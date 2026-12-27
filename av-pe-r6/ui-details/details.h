#ifndef MOCHA_AV_DETAILS_H
#define MOCHA_AV_DETAILS_H

/* Only scalars and pointers to compiled-in labels survive a line. No filesystem,
   Win32, process control, or verdict dependency in this module. */
enum dt_kind { DT_WIFI, DT_SPEAKER };
enum dt_file { DT_MISSING, DT_READY, DT_EMPTY, DT_TOO_BIG, DT_UNREADABLE };
enum { DT_MAX_FILE = 1024 * 1024, DT_MAX_LINE = 255, DT_MAX_ANON = 16,
       DT_MAX_EVENTS = 96, DT_ROWS = 4, DT_TEXT = 268 };
typedef struct { unsigned v; int seen; } DtNum; /* 0 missing; 1 value; 2 explicit NA */
typedef struct { const char *prefix, *label; } DtFinal;
typedef struct {
    DtNum matches, flags, problem, status;
    const char *reason;
    unsigned samples;
} DtRole;
typedef struct { DtNum flags, problem; } DtAnon;
typedef struct { const char *step; DtNum index, hr; } DtEvent;
typedef struct {
    enum dt_kind kind;
    enum dt_file file;
    unsigned incomplete;
    DtFinal final;
    DtRole roles[3];
    unsigned all_started, n_anon, extra_anon;
    DtAnon anon[DT_MAX_ANON];
    unsigned version[4], version_seen;
    DtNum cfgret, flags, problem, active, bound;
    unsigned n_event, extra_event;
    DtEvent events[DT_MAX_EVENTS];
} DtLog;
typedef struct {
    char line[DT_MAX_LINE + 2]; /* optional CR then NUL */
    unsigned n;
    int drop, after_role, after_flags;
} DtReader;
void dt_init(DtLog *, enum dt_kind, enum dt_file);
void dt_begin(DtReader *);
void dt_feed(DtLog *, DtReader *, const char *, unsigned);
void dt_finish(DtLog *, DtReader *);
/* Only recognised constants, otherwise a fixed message plus formatted process rc. */
void dt_safe_result(enum dt_kind, const char *terminal, unsigned rc, char *, unsigned);
unsigned dt_pages(const DtLog *);
void dt_title(const DtLog *, unsigned page, char *, unsigned);
void dt_meta(const DtLog *, unsigned page, char *, unsigned);
void dt_row(const DtLog *, unsigned page, unsigned row, char *, unsigned);
#endif
