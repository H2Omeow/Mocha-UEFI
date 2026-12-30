/* The functions of Mesa's src/gallium/winsys/nouveau/drm/nouveau.h, which the Linux version asks of the nouveau kernel driver,
 * on top of the Windows graphics kernel and ../../gpu-windows-driver-4 (or an earlier one, see mocha_screen_kernel_presents).
 *
 * Memory is made resident and mapped when it is made and stays so until it is given back, so a submission is only an address
 * and a length. The graphics kernel runs the submissions of a context in order and finishes them in order; one monitored
 * fence counts them. What a buffer object was last used for is remembered as a value of that fence.
 *
 * The bookkeeping of buffer lists and command buffers follows Mesa's nouveau.c (MIT). */
#include "mocha_winsys.h"
#include <errno.h>
#include <stdlib.h>
#include <string.h>

#include "util/list.h"
#include "util/macros.h"
#include "util/simple_mtx.h"
#include "util/u_atomic.h"
#include "util/u_math.h"
#include "util/u_memory.h"
#include "nouveau.h"
#include "nouveau_screen.h"
#include "nouveau_winsys.h"
#include "nv50/nv50_resource.h"
#include "frontend/winsys_handle.h"
#include "mocha_trace.h"

#define PAGE            4096u
#define PUSHBUFS        8              /* command buffers of one device that may name the same memory */
#define KEEP_BYTES      (48ull << 20)  /* memory that nobody uses, kept for the next one who asks for as much */
#define KEEP_COUNT      96
#define WAIT_MS         10000          /* longer than Windows lets the GPU work on one buffer */

/* Private data of an allocation that others may open: what the kernel driver wants, then what our other half does. */
struct picture {
   MOCHA_GPU_ALLOCATION kernel;
   uint32_t magic, format, bind, kind, tile_mode;
};
#define PICTURE_MAGIC 0x5047504d       /* "MPGP" */

/* The pictures that the graphics kernel has a name for, its D3DDDIFORMAT. Whether the numbers mean light or sRGB is not said
 * there: a copy changes nothing about them. */
static const struct { uint32_t name; enum pipe_format format; } names[] = {
   { D3DDDIFMT_A8R8G8B8, PIPE_FORMAT_B8G8R8A8_UNORM },
   { D3DDDIFMT_X8R8G8B8, PIPE_FORMAT_B8G8R8X8_UNORM },
   { D3DDDIFMT_A8B8G8R8, PIPE_FORMAT_R8G8B8A8_UNORM },
   { D3DDDIFMT_X8B8G8R8, PIPE_FORMAT_R8G8B8X8_UNORM },
   { D3DDDIFMT_A2B10G10R10, PIPE_FORMAT_R10G10B10A2_UNORM },
   { D3DDDIFMT_A2R10G10B10, PIPE_FORMAT_B10G10R10A2_UNORM },
   { D3DDDIFMT_A16B16G16R16F, PIPE_FORMAT_R16G16B16A16_FLOAT },
   { D3DDDIFMT_R5G6B5, PIPE_FORMAT_B5G6R5_UNORM },
};

static uint32_t name_of(enum pipe_format format)
{
   unsigned i;

   for (i = 0; i < ARRAY_SIZE(names); ++i)
      if (names[i].format == util_format_linear(format))
         return names[i].name;
   return 0;
}

static enum pipe_format format_of(uint32_t name)
{
   unsigned i;

   for (i = 0; i < ARRAY_SIZE(names); ++i)
      if (names[i].name == name)
         return names[i].format;
   return PIPE_FORMAT_NONE;
}

struct push;

struct wddm {
   struct nouveau_drm drm;             /* first: the driver knows only this part */
   struct mocha_device dev;
   HANDLE context;
   D3DKMT_HANDLE queue, fence;
   volatile UINT64 *paged, *reached;   /* written by the graphics kernel */
   UINT64 submitted;
   bool lost;                          /* nothing reaches the GPU any more; see plain() */
   bool may_refuse;                    /* the caller can live without the memory that it asks for */
   HANDLE next_resource;
   unsigned next_primary;              /* 1 + the source on which it may be shown */
   struct picture next;
   simple_mtx_t lock;                  /* the lists of buffer objects */
   struct list_head idle, named;
   UINT64 idle_bytes;
   unsigned idle_count, names;
   struct push *users[PUSHBUFS];       /* the command buffers, by their numbers */
};

struct bo {
   struct nouveau_bo base;
   struct list_head link;
   uint32_t refcnt;
   D3DKMT_HANDLE allocation;
   HANDLE resource;                    /* it belongs to one of the runtime's */
   bool foreign, named, mapped;        /* mapped: it has an address of the GPU */
   void *plain;                        /* ordinary memory in its place, once the device is lost */
   uint64_t bytes;
   UINT64 read, write;                 /* values of the fence */
   struct { uint32_t batch, flags; } use[PUSHBUFS];
};

struct segment { UINT64 va; uint32_t bytes; };

struct push {
   struct nouveau_pushbuf base;
   struct wddm *w;
   struct list_head contexts;
   unsigned slot;
   uint32_t batch;
   struct nouveau_bo *bo;              /* the words are written here */
   uint32_t *ptr, *bgn;
   struct bo **refs;
   unsigned refs_nr, refs_max;
   struct segment *segs;
   unsigned segs_nr, segs_max;
   int bo_next, bo_nr;
   struct nouveau_bo *bos[];
};

static inline struct wddm *wddm(struct nouveau_device *dev) { return (struct wddm *)nouveau_drm(&dev->object); }
static inline struct bo *bo_of(struct nouveau_bo *bo) { return (struct bo *)bo; }
static inline struct push *push_of(struct nouveau_pushbuf *p) { return (struct push *)p; }
static inline bool pending(HRESULT hr) { return hr == E_PENDING || hr == (HRESULT)STATUS_PENDING; }

/* ------------------------------------------------------------------ the graphics kernel */

static HRESULT failed(struct wddm *w, HRESULT hr)
{
   if (hr == D3DDDIERR_DEVICEREMOVED)
      w->lost = true;
   return hr;
}

/* The device is lost when the fence jumps to its end. */
static bool passed(struct wddm *w, UINT64 value)
{
   UINT64 now = *w->reached;

   if (now == ~0ull)
      w->lost = true;
   return w->lost || now >= value;
}

static bool wait_for(struct wddm *w, UINT64 value)
{
   D3DDDICB_WAITFORSYNCHRONIZATIONOBJECTFROMCPU a = {0};
   ULONGLONG since;
   int i;

   for (i = 0; i < 64; ++i) {
      if (passed(w, value))
         return true;
      YieldProcessor();
   }
   a.ObjectCount = 1;
   a.ObjectHandleArray = &w->fence;
   a.FenceValueArray = &value;
   since = GetTickCount64();
   while (!passed(w, value)) {
      if (FAILED(failed(w, w->dev.call->pfnWaitForSynchronizationObjectFromCpuCb(w->dev.runtime, &a)))) {
         if (GetTickCount64() - since > WAIT_MS)
            w->lost = true;
         Sleep(1);
      }
   }
   return !w->lost;
}

static bool paged(struct wddm *w, HRESULT hr, UINT64 value)
{
   ULONGLONG since;

   if (FAILED(failed(w, hr)) && !pending(hr))
      return false;
   if (!pending(hr))
      return true;
   since = GetTickCount64();
   while (*w->paged < value) {
      if (GetTickCount64() - since > WAIT_MS)
         return false;
      SwitchToThread();
   }
   return true;
}

static bool map_gpu(struct wddm *w, struct bo *bo)
{
   D3DDDI_MAKERESIDENT r = {0};
   D3DDDI_MAPGPUVIRTUALADDRESS m = {0};
   HRESULT hr;

   r.hPagingQueue = w->queue;
   r.NumAllocations = 1;
   r.AllocationList = &bo->allocation;
   hr = w->dev.call->pfnMakeResidentCb(w->dev.runtime, &r);
   if (!paged(w, hr, r.PagingFenceValue))
      return false;
   m.hPagingQueue = w->queue;
   m.MinimumAddress = 1ull << 20;
   m.MaximumAddress = MOCHA_GPU_KERNEL_VA;
   m.hAllocation = bo->allocation;
   m.SizeInPages = bo->bytes / PAGE;
   m.Protection.Write = 1;
   m.DriverProtection = MOCHA_GPU_KIND(bo->base.config.nvc0.memtype);
   hr = w->dev.call->pfnMapGpuVirtualAddressCb(w->dev.runtime, &m);
   if (!paged(w, hr, m.PagingFenceValue))
      return false;
   bo->base.offset = m.VirtualAddress;
   bo->mapped = true;
   return true;
}

static void give_back(struct wddm *w, struct bo *bo)
{
   D3DDDICB_FREEGPUVIRTUALADDRESS f = {0};
   D3DDDICB_DEALLOCATE2 d = {0};
   D3DDDICB_UNLOCK2 u = {0};

   if (bo->base.map && !bo->plain) {
      u.hAllocation = bo->allocation;
      w->dev.call->pfnUnlock2Cb(w->dev.runtime, &u);
   }
   if (bo->mapped) {
      f.BaseAddress = bo->base.offset;
      f.Size = bo->bytes;
      w->dev.call->pfnFreeGpuVirtualAddressCb(w->dev.runtime, &f);
   }
   if (bo->allocation && !bo->foreign) {
      if (bo->resource)
         d.hResource = bo->resource;
      else {
         d.NumAllocations = 1;
         d.HandleList = &bo->allocation;
      }
      w->dev.call->pfnDeallocate2Cb(w->dev.runtime, &d);
   }
   bo->allocation = 0;
   bo->mapped = false;
   if (!bo->plain)
      bo->base.map = NULL;
}

static void release(struct wddm *w, struct bo *bo)
{
   give_back(w, bo);
   _aligned_free(bo->plain);
   free(bo);
}

/* ------------------------------------------------------------------ device, client, channel, engine objects */

static bool open_context(struct wddm *w)
{
   D3DDDICB_CREATEPAGINGQUEUE q = {0};
   D3DDDICB_CREATECONTEXTVIRTUAL c = {0};
   D3DDDICB_CREATESYNCHRONIZATIONOBJECT2 s = {0};

   q.Priority = D3DDDI_PAGINGQUEUE_PRIORITY_NORMAL;
   if (FAILED(w->dev.call->pfnCreatePagingQueueCb(w->dev.runtime, &q)))
      return false;
   w->queue = q.hPagingQueue;
   w->paged = q.FenceValueCPUVirtualAddress;
   c.EngineAffinity = 1;
   if (FAILED(w->dev.call->pfnCreateContextVirtualCb(w->dev.runtime, &c)))
      return false;
   w->context = c.hContext;
   s.Info.Type = D3DDDI_MONITORED_FENCE;
   s.Info.MonitoredFence.EngineAffinity = 1;
   if (FAILED(w->dev.call->pfnCreateSynchronizationObject2Cb(w->dev.runtime, &s)))
      return false;
   w->fence = s.hSyncObject;
   w->reached = s.Info.MonitoredFence.FenceValueCPUVirtualAddress;
   return true;
}

static void close_context(struct wddm *w)
{
   D3DDDI_DESTROYPAGINGQUEUE q = {0};
   D3DDDICB_DESTROYCONTEXT c = {0};
   D3DDDICB_DESTROYSYNCHRONIZATIONOBJECT s = {0};

   if (w->reached && w->submitted)
      wait_for(w, w->submitted);
   list_for_each_entry_safe(struct bo, bo, &w->idle, link) {
      list_del(&bo->link);
      release(w, bo);
   }
   s.hSyncObject = w->fence;
   if (w->fence)
      w->dev.call->pfnDestroySynchronizationObjectCb(w->dev.runtime, &s);
   c.hContext = w->context;
   if (w->context)
      w->dev.call->pfnDestroyContextCb(w->dev.runtime, &c);
   q.hPagingQueue = w->queue;
   if (w->queue)
      w->dev.call->pfnDestroyPagingQueueCb(w->dev.runtime, &q);
   w->fence = w->queue = 0;
   w->context = NULL;
}

void nouveau_drm_del(struct nouveau_drm **drm)
{
   struct wddm *w = (struct wddm *)*drm;

   if (w) {
      close_context(w);
      simple_mtx_destroy(&w->lock);
      free(w);
   }
   *drm = NULL;
}

int nouveau_device_new(struct nouveau_object *parent, struct nouveau_device **pdev)
{
   struct wddm *w = (struct wddm *)nouveau_drm(parent);
   struct nouveau_device *dev = calloc(1, sizeof(*dev));
   MEMORYSTATUSEX m = { .dwLength = sizeof(m) };

   if (!dev)
      return -ENOMEM;
   GlobalMemoryStatusEx(&m);
   dev->object.parent = parent;
   dev->chipset = w->dev.info.chipset;
   dev->gart_size = m.ullTotalPhys;
   dev->gart_limit = m.ullTotalPhys / 100 * 60;
   dev->info.type = NV_DEVICE_TYPE_SOC;
   dev->info.chipset = w->dev.info.chipset;
   dev->info.cls_eng3d = w->dev.info.class_3d;
   dev->info.cls_compute = w->dev.info.class_compute;
   dev->info.cls_copy = w->dev.info.class_copy;
   dev->info.cls_eng2d = w->dev.info.class_2d;
   dev->info.cls_m2mf = w->dev.info.class_m2mf;
   *pdev = dev;
   return 0;
}

void nouveau_device_del(struct nouveau_device **pdev)
{
   free(*pdev);
   *pdev = NULL;
}

void nouveau_device_set_classes_for_debug(struct nouveau_device *dev, uint32_t eng3d, uint32_t compute, uint32_t m2mf, uint32_t copy) {}

int nouveau_getparam(struct nouveau_device *dev, uint64_t param, uint64_t *value)
{
   struct wddm *w = wddm(dev);

   switch (param) {
   case NOUVEAU_GETPARAM_GRAPH_UNITS:
      *value = w->dev.info.gpcs | w->dev.info.tpcs << 8;
      return 0;
   default:
      *value = 0;
      return -EINVAL;
   }
}

int nouveau_client_new(struct nouveau_device *dev, struct nouveau_client **pclient)
{
   struct nouveau_client *c = calloc(1, sizeof(*c));

   if (!c)
      return -ENOMEM;
   c->device = dev;
   *pclient = c;
   return 0;
}

void nouveau_client_del(struct nouveau_client **pclient)
{
   free(*pclient);
   *pclient = NULL;
}

/* The channel is the context that open_context() made. The classes are bound by the words of the driver itself. */
int nouveau_object_new(struct nouveau_object *parent, uint64_t handle, uint32_t oclass, void *data, uint32_t length,
                       struct nouveau_object **pobj)
{
   struct nouveau_object *o = calloc(1, sizeof(*o));

   if (!o)
      return -ENOMEM;
   if (length) {
      o->data = malloc(length);
      if (!o->data) {
         free(o);
         return -ENOMEM;
      }
      memcpy(o->data, data, length);
      if (oclass == NOUVEAU_FIFO_CHANNEL_CLASS)
         ((struct nouveau_fifo *)o->data)->pushbuf = NOUVEAU_GEM_DOMAIN_GART;
   }
   o->parent = parent;
   o->handle = handle;
   o->oclass = oclass;
   *pobj = o;
   return 0;
}

void nouveau_object_del(struct nouveau_object **pobj)
{
   if (*pobj)
      free((*pobj)->data);
   free(*pobj);
   *pobj = NULL;
}

int nouveau_object_mclass(struct nouveau_object *obj, const struct nouveau_mclass *mclass)
{
   const MOCHA_GPU_ADAPTER *i = &((struct wddm *)nouveau_drm(obj))->dev.info;
   int n;

   for (n = 0; mclass[n].oclass; ++n) {
      uint32_t c = mclass[n].oclass;

      if (c == i->class_3d || c == i->class_compute || c == i->class_copy || c == i->class_m2mf || c == i->class_2d)
         return n;
   }
   return -ENODEV;
}

/* ------------------------------------------------------------------ buffer objects */

static struct bo *reuse(struct wddm *w, uint64_t bytes, uint32_t kind)
{
   struct bo *found = NULL;

   simple_mtx_lock(&w->lock);
   list_for_each_entry(struct bo, bo, &w->idle, link) {
      if (bo->bytes != bytes || bo->base.config.nvc0.memtype != kind)
         continue;
      if (passed(w, MAX2(bo->read, bo->write))) {
         found = bo;
         list_del(&bo->link);
         w->idle_bytes -= bytes;
         w->idle_count--;
      }
      break;                           /* the ones behind it were given back later */
   }
   simple_mtx_unlock(&w->lock);
   return found;
}

/* Mesa does not look at every failure: its fences, its command buffers and its small change of memory are simply there. So
 * when they cannot be had, or when the GPU is gone, the device is lost for Direct3D, which tells the program at the next
 * opportunity, and Mesa goes on with memory that no GPU sees until it is taken down in good order. */
static bool plain(struct bo *bo)
{
   if (!bo->plain)
      bo->plain = _aligned_malloc(bo->bytes, PAGE);
   if (!bo->plain)
      return false;
   memset(bo->plain, 0, bo->bytes);
   bo->base.map = bo->plain;
   return true;
}

static struct bo *allocate(struct wddm *w, uint64_t bytes, uint32_t kind, uint32_t tile_mode)
{
   struct picture info = {0};
   D3DDDI_ALLOCATIONINFO2 one = {0};
   D3DDDICB_ALLOCATE a = {0};
   struct bo *bo = calloc(1, sizeof(*bo));

   if (!bo)
      return NULL;
   if (w->next_resource)
      info = w->next;
   info.kernel.magic = MOCHA_GPU_ALLOCATION_MAGIC;
   info.kernel.abi = MOCHA_GPU_ABI;
   info.kernel.bytes = bytes;
   info.kernel.flags = MOCHA_GPU_ALLOC_CPU;
   info.kind = kind;
   info.tile_mode = tile_mode;
   /* how the kernel driver finds the dots of the picture; lines as nvc0_miptree_create() makes them */
   if (w->next_resource && info.kernel.format) {
      if (kind)
         info.kernel.layout = MOCHA_GPU_BLOCKS(tile_mode);
      else
         info.kernel.pitch = align(util_format_get_stride(info.format, info.kernel.width), 128);
   }
   if (w->next_resource && w->next_primary && info.kernel.format) {
      info.kernel.flags = MOCHA_GPU_ALLOC_SCREEN | (kind ? 0 : MOCHA_GPU_ALLOC_CPU);    /* the processor cannot read blocks */
      one.Flags.Primary = 1;
      one.VidPnSourceId = w->next_primary - 1;
   }
   one.pPrivateDriverData = &info;
   one.PrivateDriverDataSize = w->next_resource ? sizeof(info) : sizeof(info.kernel);
   a.hResource = w->next_resource;
   a.NumAllocations = 1;
   a.pAllocationInfo2 = &one;
   if (FAILED(failed(w, w->dev.call->pfnAllocateCb(w->dev.runtime, &a)))) {
      free(bo);
      return NULL;
   }
   bo->allocation = one.hAllocation;
   bo->resource = w->next_resource;
   bo->bytes = bytes;
   bo->base.config.nvc0.memtype = kind;
   if (!map_gpu(w, bo)) {
      release(w, bo);
      return NULL;
   }
   return bo;
}

int nouveau_bo_new(struct nouveau_device *dev, uint32_t flags, uint32_t align, uint64_t size, union nouveau_bo_config *config,
                   struct nouveau_bo **pbo)
{
   struct wddm *w = wddm(dev);
   uint64_t bytes = align64(MAX2(size, 1), PAGE);
   uint32_t kind = config ? config->nvc0.memtype & 0xff : 0;
   uint32_t tile_mode = config ? config->nvc0.tile_mode : 0;
   bool shared = w->next_resource != NULL;
   struct bo *bo = NULL;

   if (!shared)
      bo = reuse(w, bytes, kind);
   if (bo) {
      uint64_t offset = bo->base.offset;
      void *map = bo->base.map;

      memset(&bo->base, 0, sizeof(bo->base));
      memset(bo->use, 0, sizeof(bo->use));
      bo->base.offset = offset;
      bo->base.map = map;
      bo->read = bo->write = 0;
   } else if (!w->lost) {
      bo = allocate(w, bytes, kind, tile_mode);
      if (!bo && !w->may_refuse && !w->lost) {
         TRACE("no memory: %u bytes", (unsigned)bytes);
         w->lost = true;
      }
   }
   w->next_resource = NULL;
   w->next_primary = 0;
   if (!bo) {
      if (!w->lost || shared)
         return -ENOMEM;
      bo = calloc(1, sizeof(*bo));
      if (!bo)
         return -ENOMEM;
      bo->bytes = bytes;
      bo->base.offset = PAGE;
      if (!plain(bo)) {
         free(bo);
         return -ENOMEM;
      }
   }
   p_atomic_set(&bo->refcnt, 1);
   bo->bytes = bytes;
   bo->base.device = dev;
   bo->base.size = bytes;
   bo->base.flags = NOUVEAU_BO_GART | NOUVEAU_BO_MAP;
   bo->base.config.nvc0.memtype = kind;
   bo->base.config.nvc0.tile_mode = tile_mode;
   bo->base.handle = bo->allocation;
   *pbo = &bo->base;
   return 0;
}

static void bo_del(struct bo *bo)
{
   struct wddm *w = wddm(bo->base.device);
   struct bo *old;

   simple_mtx_lock(&w->lock);
   if (bo->named)
      list_del(&bo->link);
   list_addtail(&bo->link, &w->idle);
   w->idle_bytes += bo->bytes;
   w->idle_count++;
   if (bo->foreign || bo->resource)
      bo->base.config.nvc0.memtype = ~0u;    /* for nobody else */
   list_for_each_entry_safe(struct bo, o, &w->idle, link) {
      old = o;
      if (old->base.config.nvc0.memtype != ~0u && w->idle_bytes <= KEEP_BYTES && w->idle_count <= KEEP_COUNT)
         continue;
      if (!passed(w, MAX2(old->read, old->write)))
         continue;
      list_del(&old->link);
      w->idle_bytes -= old->bytes;
      w->idle_count--;
      release(w, old);
   }
   simple_mtx_unlock(&w->lock);
}

void nouveau_bo_ref(struct nouveau_bo *bo, struct nouveau_bo **pref)
{
   struct nouveau_bo *old = *pref;

   if (bo)
      p_atomic_inc(&bo_of(bo)->refcnt);
   if (old && p_atomic_dec_zero(&bo_of(old)->refcnt))
      bo_del(bo_of(old));
   *pref = bo;
}

int nouveau_bo_map(struct nouveau_bo *nbo, uint32_t access, struct nouveau_client *client)
{
   struct wddm *w = wddm(nbo->device);
   struct bo *bo = bo_of(nbo);
   D3DDDICB_LOCK2 l = {0};

   if (!nbo->map && !w->lost) {
      l.hAllocation = bo->allocation;
      if (SUCCEEDED(failed(w, w->dev.call->pfnLock2Cb(w->dev.runtime, &l))))
         nbo->map = l.pData;
      else {
         TRACE("no room to show %u bytes to the processor", (unsigned)bo->bytes);
         w->lost = true;
      }
   }
   if (!nbo->map && !plain(bo))
      return -ENOMEM;
   return nouveau_bo_wait(nbo, access, client);
}

int nouveau_bo_name_get(struct nouveau_bo *nbo, uint32_t *name) { *name = 0; return -EINVAL; }
int nouveau_bo_set_prime(struct nouveau_bo *nbo, int *prime_fd) { return -EINVAL; }
int nouveau_bo_prime_handle_ref(struct nouveau_device *dev, int fd, struct nouveau_bo **bo) { return -EINVAL; }
int nouveau_bo_wrap(struct nouveau_device *dev, uint32_t handle, struct nouveau_bo **bo) { return -EINVAL; }

int nouveau_bo_name_ref(struct nouveau_device *dev, uint32_t name, struct nouveau_bo **pbo)
{
   struct wddm *w = wddm(dev);
   int ret = -ENOENT;

   simple_mtx_lock(&w->lock);
   list_for_each_entry(struct bo, bo, &w->named, link) {
      if (bo->base.handle == name) {
         p_atomic_inc(&bo->refcnt);
         *pbo = &bo->base;
         ret = 0;
         break;
      }
   }
   simple_mtx_unlock(&w->lock);
   return ret;
}

/* ------------------------------------------------------------------ lists of what the next words use */

struct bufref {
   struct nouveau_bufref base;
   struct bufref *next;
};

struct bufctx {
   struct nouveau_bufctx base;
   struct bufref *free;
   int nr_bins;
   struct bufref *bins[];
};

int nouveau_bufctx_new(struct nouveau_client *client, int bins, struct nouveau_bufctx **pbctx)
{
   struct bufctx *c = calloc(1, sizeof(*c) + bins * sizeof(c->bins[0]));

   if (!c)
      return -ENOMEM;
   list_inithead(&c->base.head);
   list_inithead(&c->base.pending);
   list_inithead(&c->base.current);
   c->base.client = client;
   c->nr_bins = bins;
   *pbctx = &c->base;
   return 0;
}

void nouveau_bufctx_reset(struct nouveau_bufctx *bctx, int bin)
{
   struct bufctx *c = (struct bufctx *)bctx;
   struct bufref *r;

   while ((r = c->bins[bin])) {
      list_delinit(&r->base.thead);
      c->bins[bin] = r->next;
      r->next = c->free;
      c->free = r;
   }
}

void nouveau_bufctx_del(struct nouveau_bufctx **pbctx)
{
   struct bufctx *c = (struct bufctx *)*pbctx;
   struct bufref *r;

   if (!c)
      return;
   while (c->nr_bins--)
      nouveau_bufctx_reset(&c->base, c->nr_bins);
   while ((r = c->free)) {
      c->free = r->next;
      free(r);
   }
   list_delinit(&c->base.head);
   free(c);
   *pbctx = NULL;
}

struct nouveau_bufref *nouveau_bufctx_refn(struct nouveau_bufctx *bctx, int bin, struct nouveau_bo *bo, uint32_t flags)
{
   struct bufctx *c = (struct bufctx *)bctx;
   struct bufref *r = c->free;

   if (r)
      c->free = r->next;
   else if (!(r = malloc(sizeof(*r))))
      return NULL;
   r->base.bo = bo;
   r->base.flags = flags;
   r->base.packet = 0;
   list_addtail(&r->base.thead, &bctx->pending);
   r->next = c->bins[bin];
   c->bins[bin] = r;
   return &r->base;
}

/* Only the drivers for older chips let the kernel fill addresses in. */
struct nouveau_bufref *nouveau_bufctx_mthd(struct nouveau_bufctx *bctx, int bin, uint32_t packet, struct nouveau_bo *bo,
                                           uint64_t data, uint32_t flags, uint32_t vor, uint32_t tor)
{
   abort();
}

void nouveau_pushbuf_reloc(struct nouveau_pushbuf *push, struct nouveau_bo *bo, uint32_t data, uint32_t flags, uint32_t vor,
                           uint32_t tor)
{
   abort();
}

struct nouveau_bufctx *nouveau_pushbuf_bufctx(struct nouveau_pushbuf *push, struct nouveau_bufctx *ctx)
{
   struct nouveau_bufctx *prev = push->bufctx;

   push->bufctx = ctx;
   return prev;
}

/* ------------------------------------------------------------------ command buffers */

static bool grow(void **array, unsigned *max, unsigned need, size_t size)
{
   unsigned n = MAX2(*max * 2, 64);
   void *p;

   if (need <= *max)
      return true;
   while (n < need)
      n *= 2;
   p = realloc(*array, n * size);
   if (!p)
      return false;
   *array = p;
   *max = n;
   return true;
}

/* The words since the last call become a segment. */
static bool close_segment(struct push *p)
{
   if (!p->bo || p->bgn == p->base.cur)
      return true;
   if (!grow((void **)&p->segs, &p->segs_max, p->segs_nr + 1, sizeof(*p->segs)))
      return false;
   p->segs[p->segs_nr].va = p->bo->offset + (p->bgn - p->ptr) * 4;
   p->segs[p->segs_nr++].bytes = (p->base.cur - p->bgn) * 4;
   p->bgn = p->base.cur;
   return true;
}

static int submit(struct push *p)
{
   struct wddm *w = p->w;
   D3DDDICB_SUBMITCOMMAND c = {0};
   D3DDDICB_SIGNALSYNCHRONIZATIONOBJECTFROMGPU s = {0};
   UINT64 value;
   unsigned i;

   passed(w, 0);                       /* the GPU may have stopped since the last look */
   for (i = 0; i < p->segs_nr && !w->lost; ++i) {
      c.Commands = p->segs[i].va;
      c.CommandLength = p->segs[i].bytes;
      c.BroadcastContextCount = 1;
      c.BroadcastContext[0] = w->context;
      if (FAILED(failed(w, w->dev.call->pfnSubmitCommandCb(w->dev.runtime, &c))))
         w->lost = true;
   }
   if (p->segs_nr && !w->lost) {
      value = w->submitted + 1;
      s.hContext = w->context;
      s.ObjectCount = 1;
      s.ObjectHandleArray = &w->fence;
      s.MonitoredFenceValueArray = &value;
      if (FAILED(failed(w, w->dev.call->pfnSignalSynchronizationObjectFromGpuCb(w->dev.runtime, &s))))
         w->lost = true;
      else
         w->submitted = value;
   }
   p->segs_nr = 0;
   return 0;
}

static int flush(struct push *p)
{
   int ret;
   unsigned i;

   if (p->base.kick_notify)
      p->base.kick_notify(&p->base);
   close_segment(p);
   ret = submit(p);
   for (i = 0; i < p->refs_nr; ++i) {
      struct bo *bo = p->refs[i];
      struct nouveau_bo *ref = &bo->base;

      bo->read = p->w->submitted;
      if (bo->use[p->slot].flags & NOUVEAU_BO_WR)
         bo->write = p->w->submitted;
      bo->use[p->slot].batch = bo->use[p->slot].flags = 0;
      nouveau_bo_ref(NULL, &ref);
   }
   p->refs_nr = 0;
   if (!++p->batch)
      p->batch = 1;
   list_for_each_entry_safe(struct nouveau_bufctx, bctx, &p->contexts, head) {
      list_splice(&bctx->current, &bctx->pending);
      list_inithead(&bctx->current);
      list_delinit(&bctx->head);
   }
   return ret;
}

static int refer(struct push *p, struct nouveau_bo *nbo, uint32_t flags)
{
   struct bo *bo = bo_of(nbo);

   if (bo->use[p->slot].batch != p->batch) {
      if (!grow((void **)&p->refs, &p->refs_max, p->refs_nr + 1, sizeof(*p->refs)))
         return -ENOMEM;
      p->refs[p->refs_nr++] = bo;
      p_atomic_inc(&bo->refcnt);
      bo->use[p->slot].batch = p->batch;
      bo->use[p->slot].flags = 0;
   }
   bo->use[p->slot].flags |= flags & NOUVEAU_BO_RDWR;
   return 0;
}

static int validate(struct push *p)
{
   struct nouveau_bufctx *bctx = p->base.bufctx;
   int ret = nouveau_pushbuf_space(&p->base, 0, 0, 0);

   if (ret || !bctx)
      return ret;
   list_del(&bctx->head);
   list_add(&bctx->head, &p->contexts);
   list_for_each_entry(struct nouveau_bufref, r, &bctx->pending, thead) {
      ret = refer(p, r->bo, r->flags);
      if (ret)
         return ret;
   }
   list_splice(&bctx->pending, &bctx->current);
   list_inithead(&bctx->pending);
   return 0;
}

int nouveau_pushbuf_new(struct nouveau_client *client, struct nouveau_object *chan, int nr, uint32_t size,
                        struct nouveau_pushbuf **ppush)
{
   struct wddm *w = wddm(client->device);
   struct push *p = calloc(1, sizeof(*p) + nr * sizeof(p->bos[0]));
   int ret;

   if (!p)
      return -ENOMEM;
   while (p->slot < PUSHBUFS && w->users[p->slot])
      ++p->slot;
   if (p->slot == PUSHBUFS) {
      free(p);
      return -ENOSPC;
   }
   p->w = w;
   p->batch = 1;
   p->base.client = client;
   p->base.channel = chan;
   p->base.flags = NOUVEAU_BO_RD | NOUVEAU_BO_GART;
   list_inithead(&p->contexts);
   w->users[p->slot] = p;
   *ppush = &p->base;
   for (; p->bo_nr < nr; ++p->bo_nr) {
      ret = nouveau_bo_new(client->device, NOUVEAU_BO_GART | NOUVEAU_BO_MAP, 0, size, NULL, &p->bos[p->bo_nr]);
      if (ret) {
         nouveau_pushbuf_del(ppush);
         return ret;
      }
   }
   return 0;
}

/* What was not kicked is dropped, as in the Linux version. */
void nouveau_pushbuf_del(struct nouveau_pushbuf **ppush)
{
   struct push *p = push_of(*ppush);
   unsigned i;

   if (!p)
      return;
   for (i = 0; i < p->refs_nr; ++i) {
      struct nouveau_bo *ref = &p->refs[i]->base;

      p->refs[i]->use[p->slot].batch = p->refs[i]->use[p->slot].flags = 0;
      nouveau_bo_ref(NULL, &ref);
   }
   p->w->users[p->slot] = NULL;
   while (p->bo_nr--)
      nouveau_bo_ref(NULL, &p->bos[p->bo_nr]);
   nouveau_bo_ref(NULL, &p->bo);
   free(p->refs);
   free(p->segs);
   free(p);
   *ppush = NULL;
}

void nouveau_pushbuf_data(struct nouveau_pushbuf *push, struct nouveau_bo *bo, uint64_t offset, uint64_t length)
{
   struct push *p = push_of(push);

   if (!close_segment(p) || !bo)
      return;
   /* The bits above the length tell the command unit not to read ahead. Nothing is read ahead over the end of a submission. */
   length &= 0x7fffff;
   if (!length || !grow((void **)&p->segs, &p->segs_max, p->segs_nr + 1, sizeof(*p->segs)))
      return;
   p->segs[p->segs_nr].va = bo->offset + offset;
   p->segs[p->segs_nr++].bytes = length;
}

int nouveau_pushbuf_kick(struct nouveau_pushbuf *push)
{
   int ret = flush(push_of(push)), more = validate(push_of(push));

   return ret ? ret : more;
}

int nouveau_pushbuf_refn(struct nouveau_pushbuf *push, struct nouveau_pushbuf_refn *refs, int nr)
{
   int i, ret = 0;

   for (i = 0; i < nr && !ret; ++i)
      ret = refer(push_of(push), refs[i].bo, refs[i].flags);
   return ret;
}

int nouveau_pushbuf_space(struct nouveau_pushbuf *push, uint32_t dwords, uint32_t relocs, uint32_t pushes)
{
   struct push *p = push_of(push);
   struct nouveau_bo *bo;
   bool flushed = false;
   int ret;

   if (!p->bo || push->cur + dwords >= push->end) {
      if (dwords + 64 > p->bos[0]->size / 4)
         return -ENOSPC;
      bo = p->bos[p->bo_next++];
      if (p->bo_next == p->bo_nr)
         p->bo_next = 0;
      if (p->bo && p->refs_nr) {
         flush(p);
         flushed = true;
      }
      ret = nouveau_bo_map(bo, NOUVEAU_BO_WR, push->client);
      if (ret)
         return ret;
      close_segment(p);
      nouveau_bo_ref(bo, &p->bo);
      p->ptr = p->bgn = push->cur = bo->map;
      push->end = push->cur + bo->size / 4 - 2 - push->rsvd_kick;
   }
   ret = refer(p, p->bo, push->flags);
   return ret ? ret : flushed ? validate(p) : 0;
}

int nouveau_pushbuf_validate(struct nouveau_pushbuf *push) { return validate(push_of(push)); }

int nouveau_bo_wait(struct nouveau_bo *nbo, uint32_t access, struct nouveau_client *client)
{
   struct wddm *w = wddm(nbo->device);
   struct bo *bo = bo_of(nbo);
   UINT64 value;
   int i;

   if (!(access & NOUVEAU_BO_RDWR))
      return 0;
   for (i = 0; i < PUSHBUFS; ++i) {
      struct push *p = w->users[i];

      if (p && bo->use[i].batch == p->batch && ((bo->use[i].flags | access) & NOUVEAU_BO_WR))
         nouveau_pushbuf_kick(&p->base);
   }
   value = access & NOUVEAU_BO_WR ? MAX2(bo->read, bo->write) : bo->write;
   if (passed(w, value))
      return 0;
   if (access & NOUVEAU_BO_NOBLOCK)
      return -EBUSY;
   wait_for(w, value);
   return 0;
}

/* ------------------------------------------------------------------ for the Direct3D side */

struct pipe_screen *mocha_screen_create(const struct mocha_device *dev)
{
   struct wddm *w;
   struct nouveau_drm *drm;
   struct nouveau_device *device;
   struct nouveau_screen *screen;

   if (dev->info.magic != MOCHA_GPU_MAGIC || dev->info.abi != MOCHA_GPU_ABI || !dev->info.graphics_ready ||
       dev->info.engine != MOCHA_GPU_ENGINE_GK20A)
      return NULL;
   w = calloc(1, sizeof(*w));
   if (!w)
      return NULL;
   w->dev = *dev;
   drm = &w->drm;
   simple_mtx_init(&w->lock, mtx_plain);
   list_inithead(&w->idle);
   list_inithead(&w->named);
   if (!open_context(w) || nouveau_device_new(&drm->client, &device)) {
      nouveau_drm_del(&drm);
      return NULL;
   }
   screen = nvc0_screen_create(device);
   if (!screen) {
      nouveau_device_del(&device);
      nouveau_drm_del(&drm);
      return NULL;
   }
   if (!screen->base.context_create) {
      TRACE("the driver for the 3D class did not start");
      close_context(w);                /* its own memory stays; Mesa cannot take down half a screen */
      return NULL;
   }
   screen->initialized = true;
   if (w->lost) {
      screen->base.destroy(&screen->base);
      return NULL;
   }
   return &screen->base;
}

static struct wddm *of_screen(struct pipe_screen *screen) { return (struct wddm *)nouveau_screen(screen)->drm; }

HANDLE mocha_screen_context(struct pipe_screen *screen) { return of_screen(screen)->context; }

bool mocha_screen_kernel_presents(struct pipe_screen *screen)
{
   return of_screen(screen)->dev.info.features & MOCHA_GPU_FEATURE_PRESENT;
}

bool mocha_screen_has_desktop(struct pipe_screen *screen)
{
   return of_screen(screen)->dev.info.features & MOCHA_GPU_FEATURE_DESKTOP;
}

bool mocha_screen_shows(struct pipe_screen *screen, unsigned format)
{
   switch (name_of(format)) {
   case D3DDDIFMT_A8R8G8B8:
   case D3DDDIFMT_X8R8G8B8:
   case D3DDDIFMT_A8B8G8R8:
   case D3DDDIFMT_X8B8G8R8:
      return mocha_screen_has_desktop(screen);
   default:
      return false;
   }
}

bool mocha_screen_lost(struct pipe_screen *screen)
{
   passed(of_screen(screen), 0);
   return of_screen(screen)->lost;
}

bool mocha_device_lost(struct nouveau_device *dev) { return wddm(dev)->lost; }

void mocha_screen_may_refuse(struct pipe_screen *screen, bool yes) { of_screen(screen)->may_refuse = yes; }

void mocha_screen_next_resource(struct pipe_screen *screen, HANDLE resource, const struct pipe_resource *picture)
{
   struct wddm *w = of_screen(screen);

   w->next_resource = resource;
   w->next_primary = 0;
   if (resource) {
      memset(&w->next, 0, sizeof(w->next));
      w->next.kernel.width = picture->width0;
      w->next.kernel.height = picture->height0;
      if (picture->target == PIPE_TEXTURE_2D && picture->nr_samples <= 1)
         w->next.kernel.format = name_of(picture->format);
      w->next.magic = PICTURE_MAGIC;
      w->next.format = picture->format;
      w->next.bind = picture->bind;
   }
}

void mocha_screen_next_primary(struct pipe_screen *screen, unsigned source) { of_screen(screen)->next_primary = source + 1; }

HANDLE mocha_resource_owner(struct pipe_resource *resource) { return bo_of(nv04_resource(resource)->bo)->resource; }

void mocha_resource_give(struct pipe_resource *resource, HANDLE owner) { bo_of(nv04_resource(resource)->bo)->resource = owner; }

D3DKMT_HANDLE mocha_resource_allocation(struct pipe_resource *resource)
{
   return bo_of(nv04_resource(resource)->bo)->allocation;
}

struct pipe_resource *mocha_screen_open(struct pipe_screen *screen, const D3DDDI_OPENALLOCATIONINFO2 *allocation)
{
   struct wddm *w = of_screen(screen);
   const MOCHA_GPU_ALLOCATION *kernel = allocation->pPrivateDriverData;
   struct picture info = {0};
   struct pipe_resource templ = {0}, *made;
   struct winsys_handle handle = {0};
   struct bo *bo;

   if (!kernel || allocation->PrivateDriverDataSize < sizeof(*kernel) || kernel->magic != MOCHA_GPU_ALLOCATION_MAGIC ||
       kernel->abi != MOCHA_GPU_ABI || !kernel->bytes)
      return NULL;
   if (allocation->PrivateDriverDataSize >= sizeof(info)) {
      info = *(const struct picture *)kernel;
      if (info.magic != PICTURE_MAGIC || info.format >= PIPE_FORMAT_COUNT)
         return NULL;
      handle.stride = align(util_format_get_stride(info.format, info.kernel.width), info.kind ? 64 : 128);
   } else {
      /* What the kernel driver made for the graphics kernel, in lines: the memory of a window. */
      info.kernel = *kernel;
      info.format = format_of(kernel->format);
      info.bind = PIPE_BIND_RENDER_TARGET | PIPE_BIND_SAMPLER_VIEW;
      handle.stride = kernel->pitch;
      if (info.format == PIPE_FORMAT_NONE || !kernel->width || !kernel->height || kernel->layout || kernel->pitch & 127 ||
          kernel->pitch < util_format_get_stride(info.format, kernel->width) ||
          kernel->bytes < (uint64_t)kernel->pitch * kernel->height) {
         TRACE("a surface that we cannot use: %ux%u, format %u, %u bytes from line to line", kernel->width, kernel->height,
               kernel->format, kernel->pitch);
         return NULL;
      }
   }
   bo = calloc(1, sizeof(*bo));
   if (!bo)
      return NULL;
   p_atomic_set(&bo->refcnt, 1);
   bo->allocation = allocation->hAllocation;
   bo->foreign = bo->named = true;
   bo->bytes = align64(info.kernel.bytes, PAGE);
   bo->base.device = nouveau_screen(screen)->device;
   bo->base.size = bo->bytes;
   bo->base.flags = NOUVEAU_BO_GART | NOUVEAU_BO_MAP;
   bo->base.config.nvc0.memtype = info.kind;
   bo->base.config.nvc0.tile_mode = info.tile_mode;
   bo->base.handle = bo->allocation;
   if (!map_gpu(w, bo)) {
      release(w, bo);
      return NULL;
   }
   simple_mtx_lock(&w->lock);
   list_add(&bo->link, &w->named);
   simple_mtx_unlock(&w->lock);

   templ.target = PIPE_TEXTURE_2D;
   templ.format = info.format;
   templ.width0 = info.kernel.width;
   templ.height0 = info.kernel.height;
   templ.depth0 = templ.array_size = 1;
   templ.bind = info.bind;
   handle.type = WINSYS_HANDLE_TYPE_SHARED;
   handle.handle = (HANDLE)(uintptr_t)bo->allocation;
   made = screen->resource_from_handle(screen, &templ, &handle, 0);
   if (made)                           /* the picture holds it now */
      p_atomic_dec(&bo->refcnt);
   else {
      struct nouveau_bo *ref = &bo->base;

      nouveau_bo_ref(NULL, &ref);
   }
   return made;
}

/* All that was drawn so far is finished when this returns. */
static void finish(struct pipe_screen *screen)
{
   struct wddm *w = of_screen(screen);
   int i;

   simple_mtx_lock(&nouveau_screen(screen)->fence.lock);
   for (i = 0; i < PUSHBUFS; ++i)
      if (w->users[i])
         nouveau_pushbuf_kick(&w->users[i]->base);
   wait_for(w, w->submitted);
   simple_mtx_unlock(&nouveau_screen(screen)->fence.lock);
}

void mocha_screen_close(struct pipe_screen *screen, struct pipe_resource *picture)
{
   struct wddm *w = of_screen(screen);
   struct bo *bo = bo_of(nv04_resource(picture)->bo);

   if (!bo || !(bo->resource || bo->foreign))
      return;
   finish(screen);
   simple_mtx_lock(&w->lock);
   if (bo->named)
      list_del(&bo->link);
   bo->named = false;
   give_back(w, bo);
   simple_mtx_unlock(&w->lock);
}
