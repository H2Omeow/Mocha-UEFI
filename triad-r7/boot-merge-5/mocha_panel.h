/* SPDX-License-Identifier: GPL-2.0+ */
#ifndef MOCHA_PANEL_H
#define MOCHA_PANEL_H

/* panel.c */
void mocha_menu_panel_sleep(void);	/* picture off, panel asleep, supplies still on */
void mocha_menu_panel_off(void);	/* and then the supplies too: before a reset or a power-off */

#endif
