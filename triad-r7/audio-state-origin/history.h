#ifndef MOCHA_AUDIO_STATE_HISTORY_H
#define MOCHA_AUDIO_STATE_HISTORY_H
#include <windows.h>

struct ae_counts {
    unsigned scanned, matched, shown;
};

enum ae_history_result {
    AE_COMPLETE, AE_QUERY_FAILED, AE_RENDER_FAILED, AE_NEXT_FAILED,
    AE_INVALID_RECORD, AE_LIMIT, AE_FILE_UNAVAILABLE, AE_SERVICE_UNAVAILABLE
};

/* Read the existing RAM EVTX, newest first. The caller binds id to the current board. */
enum ae_history_result ae_history(const WCHAR *id, struct ae_counts *counts);
#endif
