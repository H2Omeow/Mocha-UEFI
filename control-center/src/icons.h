#pragma once
#include "draw.h"
enum {
	I_HOME, I_CHIP, I_GAUGE, I_GEAR, I_NUT, I_INFO, I_CARD, I_RAM, I_BATTERY, I_THERMO, I_BARS, I_TABLET, I_WIFI, I_SOUND, I_TOUCH,
	I_SD, I_SCREEN, I_WINDOWS, I_POWER, I_LIST, I_ROCKET, I_REPORT, I_SEARCH, I_FLASH, ICONS
};
void icon(int which, float cx, float cy, float size, Paint p);  /* one colour, size = height of the box it fits into */
void app_icon(float x, float y, float size);
void logo(float x, float y, float w);                           /* the M; 0.86 as high as wide with its margins */
void cpu_icon(float cx, float cy, float k);                     /* the large coloured ones of the home page, k = 1 there */
void gpu_icon(float cx, float cy, float k);
void ram_icon(float cx, float cy, float k);
void battery_icon(float cx, float cy, float k, float level, int charging, u32 light, u32 deep);
void check(float cx, float cy, float r, float width, Paint p);
void warn(float cx, float cy, float r, float width, Paint p);   /* an exclamation mark */
void paw(float cx, float cy, float k, float turn, u32 c);
void heart(float cx, float cy, float k, Paint p);
