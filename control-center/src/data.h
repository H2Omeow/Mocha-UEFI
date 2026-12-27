#pragma once
#include "win.h"
#include "model.h"
extern H window;
#define WM_NEWS 0x8001
#define WM_DONE 0x8002
enum { ASK_DRIVERS = 1, ASK_CHECK = 2, ASK_SLOW = 4, ASK_ALL = 7 };
void settings_load(void);                                       /* this program's own, from the registry */
void settings_save(const W *name, u32 value);
void data_first(void);                                          /* what is quick, before the window appears */
void data_start(void);                                          /* the reading thread */
void data_ask(int what);                                        /* read that now */
void data_pace(int asleep);                                     /* minimised: hardly ever */
void data_every(int seconds);
int data_take(void);                                            /* copies the news into m; 0: none */
int read_plan(int *plans);
int set_plan(int which);
int read_off(void);
int set_off(int minutes);
void read_fx(int *on);
int read_scale(int *min, int *cur, int *max);                      /* steps of the text size, relative to Windows' own choice */
extern const W class_run[];                                      /* our name in the list of programs started with Windows */
int act_command(const W *line);                                 /* -1: a normal start, else the exit code of one job */
void act_done(int what, int code);
void act_leave(void);
void act_tick(void);
int find_driver(int i, W *id, int max);                          /* the device's instance name, looked up now */
void data_once(void);                                            /* everything, without the thread */
int report_write(const W *file);
extern const W *const link_name[8];
extern const W version_text[];
extern const int off_choice[6];
int may_restart(int i);
