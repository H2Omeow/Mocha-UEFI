/* What the compiled parts of Mesa name of the parts that are not compiled: the recorder of calls, video, the older chips. */
#include <stdlib.h>
#include "nouveau_screen.h"
#include "nouveau_context.h"
#include "nv50/nv50_context.h"
#include "nv50/nv50_screen.h"
#include "driver_trace/tr_dump.h"
#include "driver_trace/tr_context.h"
#include "util/u_qsort.h"

void trace_dumping_start_locked(void) {}
void trace_dumping_stop_locked(void) {}
bool trace_dumping_enabled_locked(void) { return false; }

struct pipe_context *trace_context_create_threaded(struct pipe_screen *screen, struct pipe_context *pipe,
                                                   tc_replace_buffer_storage_func *replace, struct threaded_context_options *options)
{
   return pipe;
}

/* no video */
void nouveau_context_init_vdec(struct nouveau_context *nv) {}
void nouveau_screen_init_vdec(struct nouveau_screen *screen) {}
int nouveau_vp3_screen_get_video_param(struct pipe_screen *s, enum pipe_video_profile p, enum pipe_video_entrypoint e,
                                       enum pipe_video_cap c) { return 0; }
bool nouveau_vp3_screen_video_supported(struct pipe_screen *s, enum pipe_format f, enum pipe_video_profile p,
                                        enum pipe_video_entrypoint e) { return false; }
struct pipe_video_codec *nv84_create_decoder(struct pipe_context *c, const struct pipe_video_codec *t) { return NULL; }
struct pipe_video_codec *nv98_create_decoder(struct pipe_context *c, const struct pipe_video_codec *t) { return NULL; }
struct pipe_video_buffer *nv84_video_buffer_create(struct pipe_context *c, const struct pipe_video_buffer *t) { return NULL; }
struct pipe_video_buffer *nv98_video_buffer_create(struct pipe_context *c, const struct pipe_video_buffer *t) { return NULL; }
int nv84_screen_get_video_param(struct pipe_screen *s, enum pipe_video_profile p, enum pipe_video_entrypoint e,
                                enum pipe_video_cap c) { return 0; }
bool nv84_screen_video_supported(struct pipe_screen *s, enum pipe_format f, enum pipe_video_profile p,
                                 enum pipe_video_entrypoint e) { return false; }

/* Windows' qsort_s hands the caller's pointer over first, Mesa wants it last. */
int util_qsort_adapter(void *ctx, const void *a, const void *b)
{
   struct util_qsort_adapter_data *d = ctx;

   return d->compar(a, b, d->args);
}
