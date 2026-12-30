/* mochaum.dll: how Mesa's nouveau driver reaches the GK20A through the Windows graphics kernel. */
#pragma once
#include <windows.h>
#include "winddk_compat.h"
#ifndef D3D10DDI_MINOR_HEADER_VERSION
#define D3D10DDI_MINOR_HEADER_VERSION 2
#endif
#include <d3d10_1.h>
#include <d3d10umddi.h>
#include <stdbool.h>
#include "include/mocha_gpu_abi.h"

#ifdef __cplusplus
extern "C" {
#endif

struct pipe_screen;
struct pipe_resource;

/* What one Direct3D device has of the graphics kernel. Everything goes through the runtime's own functions, as Microsoft
 * wants it from a driver: they belong to the runtime's device, so what the runtime presents or shares is ours as well. */
struct mocha_device {
   HANDLE runtime;                           /* the runtime's device */
   const D3DDDI_DEVICECALLBACKS *call;
   MOCHA_GPU_ADAPTER info;
};

struct pipe_screen *mocha_screen_create(const struct mocha_device *dev);

/* The graphics kernel's context, for the runtime's present function; NULL before the screen is there. */
HANDLE mocha_screen_context(struct pipe_screen *screen);

/* Does the kernel driver copy pictures to windows by itself? Version 1 does not. */
bool mocha_screen_kernel_presents(struct pipe_screen *screen);

/* Does the screen belong to this GPU? Then the desktop program draws with it as well, and everybody may. */
bool mocha_screen_has_desktop(struct pipe_screen *screen);

/* Can the kernel driver show pictures of this kind on the screen? */
bool mocha_screen_shows(struct pipe_screen *screen, unsigned format);

/* Is this the desktop program? */
bool mocha_is_desktop(void);

/* Did the graphics kernel give the device up? */
bool mocha_screen_lost(struct pipe_screen *screen);

/* Between true and false the memory is for something that the program asked for: if there is none, the program is told. All
 * other memory is needed by the driver itself, and the device is lost without it. */
void mocha_screen_may_refuse(struct pipe_screen *screen, bool yes);

/* The next buffer object is for this picture, which others may open or which is presented: it belongs to this resource of the
 * runtime. NULL: no more of that. */
void mocha_screen_next_resource(struct pipe_screen *screen, HANDLE resource, const struct pipe_resource *picture);

/* ... and it may be shown on the screen, on this source. */
void mocha_screen_next_primary(struct pipe_screen *screen, unsigned source);
D3DKMT_HANDLE mocha_resource_allocation(struct pipe_resource *resource);

/* To which resource of the runtime does the memory belong? And from now on to another one. */
HANDLE mocha_resource_owner(struct pipe_resource *resource);
void mocha_resource_give(struct pipe_resource *resource, HANDLE owner);

/* A picture that another device of this driver made, or the memory of a window; NULL if it is something else. */
struct pipe_resource *mocha_screen_open(struct pipe_screen *screen, const D3DDDI_OPENALLOCATIONINFO2 *allocation);

/* The runtime destroys its resource. If others could see the picture, its memory belongs to the runtime's resource, which is no
 * more as soon as the driver returns: so the GPU ends its work, and the graphics kernel gets everything back at once. */
void mocha_screen_close(struct pipe_screen *screen, struct pipe_resource *picture);

#ifdef __cplusplus
}
#endif
