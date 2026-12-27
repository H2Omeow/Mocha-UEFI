/* A few lines about what happens, for finding faults on the tablet. Nothing is written unless mochaum.ini says "log". */
#pragma once
#ifdef __cplusplus
extern "C" {
#endif
extern bool trace_on;
void trace_open(const wchar_t *program);
void trace_line(const char *format, ...) __attribute__((format(printf, 1, 2)));
#define TRACE(...) do { if (trace_on) trace_line(__VA_ARGS__); } while (0)
#ifdef __cplusplus
}
#endif
