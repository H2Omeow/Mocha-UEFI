/* Staged immediately after audio-state-field/menu.h. Startup and Details 8
 * run serially on the launcher thread and share one capture attempt. */
int ml_board_report(const unsigned char **bytes, unsigned *length) {
    if (bytes) *bytes = NULL;
    if (length) *length = 0;
    if (!bytes || !length || !good_io || !safe_pe()) return 0;
    if (!state_used) {
        state_used = TRUE;
        state_capture();
    }
    if (!good_io || !__atomic_load_n(&state_committed, __ATOMIC_ACQUIRE) ||
        !state_count || state_count > sizeof(state_report)) return 0;
    *bytes = state_report;
    *length = (unsigned)state_count;
    return 1;
}
