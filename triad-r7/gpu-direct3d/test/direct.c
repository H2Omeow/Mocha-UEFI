/* The scenes through our driver file alone: this plays Direct3D for it and hands its wishes to the graphics kernel. */
#include "../um/mocha_winsys.h"
#include <d3dkmthk.h>
#include "gfx.h"

static D3DKMT_HANDLE adapter, device;
static D3D10DDI_HDEVICE h;                   /* the driver's device */
static D3D10DDI_HADAPTER drv_adapter;
/* The functions of the driver's device. Direct3D 10.1 has the same ones and two more behind them; some take more. */
static union { D3D10DDI_DEVICEFUNCS a; D3D10_1DDI_DEVICEFUNCS b; } functions;
#define f functions.a
#define f1 functions.b
C_ASSERT(FIELD_OFFSET(D3D10DDI_DEVICEFUNCS, pfnCreateShaderResourceView) == FIELD_OFFSET(D3D10_1DDI_DEVICEFUNCS, pfnCreateShaderResourceView));
C_ASSERT(FIELD_OFFSET(D3D10DDI_DEVICEFUNCS, pfnSetTextFilterSize) == FIELD_OFFSET(D3D10_1DDI_DEVICEFUNCS, pfnSetTextFilterSize));
static int ten_one;                          /* the device is one for Direct3D 10.1 */
static D3D10_2DDI_ADAPTERFUNCS af;
static HMODULE dll;
static int lost;                             /* the GPU stopped, and Windows took the device away */
static HRESULT last_error;
static int errors;

/* Everything that the driver made, for close(): what destroys it and which kind it is. */
typedef struct OBJ {
   struct OBJ *next;
   int kind;                                 /* the order of destruction: views before what they show */
   void *drv;
   DXGI_FORMAT format;
   UINT bind, layers, levels;                /* the last two: 0 for one */
   int cubes;
} OBJ;
enum { TARGET, DEPTH_VIEW, VIEW, SHADER, LAYOUT, SAMPLER, BLEND, DEPTH, RASTER, QUERY, RESOURCE, KINDS };
static OBJ *all;

static OBJ *object(int kind, SIZE_T bytes)
{
   OBJ *o = zeroed(sizeof(*o));

   o->kind = kind;
   o->drv = zeroed(bytes);
   o->next = all;
   all = o;
   last_error = S_OK;
   return o;
}

static void *made(const char *what, OBJ *o)
{
   if (FAILED(last_error))
      say("  %s: %08lx", what, last_error);
   return FAILED(last_error) ? NULL : o;
}

#define H(type, o) ((type){ (o) ? ((OBJ *)(o))->drv : NULL })

/* ------------------------------------------------------------------ what Direct3D does for a driver */

#define GONE ((NTSTATUS)0xC00002B6)          /* STATUS_DEVICE_REMOVED */

static HRESULT answer_of(NTSTATUS s)
{
   if (s == STATUS_PENDING)
      return E_PENDING;
   if (s >= 0)
      return S_OK;
   if (s == GONE || s == (NTSTATUS)0xC01E0200 || s == (NTSTATUS)0xC000036B)
      return D3DDDIERR_DEVICEREMOVED;
   return s == (NTSTATUS)0xC0000017 || s == (NTSTATUS)0xC01E0100 ? E_OUTOFMEMORY : E_INVALIDARG;
}

static HRESULT kernel(const char *what, NTSTATUS s)
{
   if (s == GONE && lost++)
      return answer_of(s);
   if (s < 0 && ++errors < 20)
      say("  %s: status %08lx", what, s);
   return answer_of(s);
}

static HRESULT APIENTRY cb_query(HANDLE a, const D3DDDICB_QUERYADAPTERINFO *p)
{
   D3DKMT_QUERYADAPTERINFO q = { adapter, KMTQAITYPE_UMDRIVERPRIVATE, p->pPrivateDriverData, p->PrivateDriverDataSize };

   return kernel("QueryAdapterInfo", D3DKMTQueryAdapterInfo(&q));
}

/* What belongs to a resource of the runtime goes with it: the driver names the resource then, and not the memory. */
static struct { HANDLE resource; D3DKMT_HANDLE allocation; } owned[8];

static HRESULT APIENTRY cb_allocate(HANDLE d, D3DDDICB_ALLOCATE *p)
{
   D3DKMT_CREATEALLOCATION c = { 0 };
   HRESULT hr;
   int i;

   c.hDevice = device;
   c.pPrivateDriverData = p->pPrivateDriverData;
   c.PrivateDriverDataSize = p->PrivateDriverDataSize;
   c.NumAllocations = p->NumAllocations;
   c.pAllocationInfo2 = p->pAllocationInfo2;
   hr = kernel("CreateAllocation2", D3DKMTCreateAllocation2(&c));
   if (hr == S_OK && p->hResource) {
      for (i = 0; i < (int)ARRAYSIZE(owned) - 1 && owned[i].resource; ++i)
         ;
      owned[i].resource = p->hResource;
      owned[i].allocation = p->pAllocationInfo2[0].hAllocation;
   }
   return hr;
}

static HRESULT APIENTRY cb_deallocate(HANDLE d, const D3DDDICB_DEALLOCATE2 *p)
{
   D3DKMT_DESTROYALLOCATION2 c = { device, 0, p->HandleList, p->NumAllocations };
   UINT i;

   if (p->hResource) {
      for (i = 0; i < ARRAYSIZE(owned) && owned[i].resource != p->hResource; ++i)
         ;
      if (i == ARRAYSIZE(owned))
         return kernel("the memory of a resource that has none", (NTSTATUS)0xC000000D);
      owned[i].resource = NULL;
      c.phAllocationList = &owned[i].allocation;
      c.AllocationCount = 1;
   }
   c.Flags = p->Flags;
   return kernel("DestroyAllocation2", D3DKMTDestroyAllocation2(&c));
}

static HRESULT APIENTRY cb_lock(HANDLE d, D3DDDICB_LOCK2 *p)
{
   D3DKMT_LOCK2 l = { device, p->hAllocation, p->Flags };
   HRESULT hr = kernel("Lock2", D3DKMTLock2(&l));

   p->pData = l.pData;
   return hr;
}

static HRESULT APIENTRY cb_unlock(HANDLE d, const D3DDDICB_UNLOCK2 *p)
{
   D3DKMT_UNLOCK2 l = { device, p->hAllocation };

   return kernel("Unlock2", D3DKMTUnlock2(&l));
}

static HRESULT APIENTRY cb_resident(HANDLE d, D3DDDI_MAKERESIDENT *p) { return kernel("MakeResident", D3DKMTMakeResident(p)); }
static HRESULT APIENTRY cb_map(HANDLE d, D3DDDI_MAPGPUVIRTUALADDRESS *p) { return kernel("MapGpuVirtualAddress", D3DKMTMapGpuVirtualAddress(p)); }

static HRESULT APIENTRY cb_unmap(HANDLE d, const D3DDDICB_FREEGPUVIRTUALADDRESS *p)
{
   D3DKMT_FREEGPUVIRTUALADDRESS v = { adapter, p->BaseAddress, p->Size };

   return kernel("FreeGpuVirtualAddress", D3DKMTFreeGpuVirtualAddress(&v));
}

static HRESULT APIENTRY cb_queue(HANDLE d, D3DDDICB_CREATEPAGINGQUEUE *p)
{
   D3DKMT_CREATEPAGINGQUEUE q = { device, p->Priority };
   HRESULT hr = kernel("CreatePagingQueue", D3DKMTCreatePagingQueue(&q));

   p->hPagingQueue = q.hPagingQueue;
   p->hSyncObject = q.hSyncObject;
   p->FenceValueCPUVirtualAddress = q.FenceValueCPUVirtualAddress;
   return hr;
}

static HRESULT APIENTRY cb_queue_gone(HANDLE d, const D3DDDI_DESTROYPAGINGQUEUE *p) { return kernel("DestroyPagingQueue", D3DKMTDestroyPagingQueue((D3DDDI_DESTROYPAGINGQUEUE *)p)); }

static HRESULT APIENTRY cb_context(HANDLE d, D3DDDICB_CREATECONTEXTVIRTUAL *p)
{
   D3DKMT_CREATECONTEXTVIRTUAL c = { device, p->NodeOrdinal, p->EngineAffinity, p->Flags, p->pPrivateDriverData,
                                     p->PrivateDriverDataSize, D3DKMT_CLIENTHINT_DX10 };
   HRESULT hr = kernel("CreateContextVirtual", D3DKMTCreateContextVirtual(&c));

   p->hContext = (HANDLE)(ULONG_PTR)c.hContext;
   return hr;
}

static HRESULT APIENTRY cb_context_gone(HANDLE d, const D3DDDICB_DESTROYCONTEXT *p)
{
   D3DKMT_DESTROYCONTEXT c = { (D3DKMT_HANDLE)(ULONG_PTR)p->hContext };

   return kernel("DestroyContext", D3DKMTDestroyContext(&c));
}

static HRESULT APIENTRY cb_sync(HANDLE d, D3DDDICB_CREATESYNCHRONIZATIONOBJECT2 *p)
{
   D3DKMT_CREATESYNCHRONIZATIONOBJECT2 s = { device, p->Info };
   HRESULT hr = kernel("CreateSynchronizationObject2", D3DKMTCreateSynchronizationObject2(&s));

   p->Info = s.Info;
   p->hSyncObject = s.hSyncObject;
   return hr;
}

static HRESULT APIENTRY cb_sync_gone(HANDLE d, const D3DDDICB_DESTROYSYNCHRONIZATIONOBJECT *p)
{
   D3DKMT_DESTROYSYNCHRONIZATIONOBJECT s = { p->hSyncObject };

   return kernel("DestroySynchronizationObject", D3DKMTDestroySynchronizationObject(&s));
}

static HRESULT APIENTRY cb_wait(HANDLE d, const D3DDDICB_WAITFORSYNCHRONIZATIONOBJECTFROMCPU *p)
{
   D3DKMT_WAITFORSYNCHRONIZATIONOBJECTFROMCPU w = { device, p->ObjectCount, p->ObjectHandleArray, p->FenceValueArray, p->hAsyncEvent, p->Flags };

   return kernel("WaitForSynchronizationObjectFromCpu", D3DKMTWaitForSynchronizationObjectFromCpu(&w));
}

static HRESULT APIENTRY cb_signal(HANDLE d, const D3DDDICB_SIGNALSYNCHRONIZATIONOBJECTFROMGPU *p)
{
   D3DKMT_SIGNALSYNCHRONIZATIONOBJECTFROMGPU s = { (D3DKMT_HANDLE)(ULONG_PTR)p->hContext, p->ObjectCount, p->ObjectHandleArray };

   s.MonitoredFenceValueArray = p->MonitoredFenceValueArray;
   return kernel("SignalSynchronizationObjectFromGpu", D3DKMTSignalSynchronizationObjectFromGpu(&s));
}

static HRESULT APIENTRY cb_submit(HANDLE d, const D3DDDICB_SUBMITCOMMAND *p)
{
   D3DKMT_SUBMITCOMMAND s = { p->Commands, p->CommandLength };
   UINT i;

   s.BroadcastContextCount = p->BroadcastContextCount;
   for (i = 0; i < p->BroadcastContextCount; ++i)
      s.BroadcastContext[i] = (D3DKMT_HANDLE)(ULONG_PTR)p->BroadcastContext[i];
   return kernel("SubmitCommand", D3DKMTSubmitCommand(&s));
}

static void APIENTRY cb_error(D3D10DDI_HRTCORELAYER l, HRESULT hr)
{
   last_error = hr;
   lost |= hr == D3DDDIERR_DEVICEREMOVED;
}

static DXGIDDICB_PRESENT handed;             /* what the driver gave to the graphics kernel for the window */
static int presents;

static HRESULT APIENTRY cb_present(HANDLE d, DXGIDDICB_PRESENT *p)
{
   handed = *p;
   ++presents;
   return S_OK;
}

static DXGI_DDI_BASE_FUNCTIONS dxgi_funcs;
static D3DKMT_HANDLE mode;                   /* the picture that shall be on the screen first */

static HRESULT APIENTRY cb_mode(HANDLE d, D3DDDICB_SETDISPLAYMODE *p)
{
   mode = p->hPrimaryAllocation;
   return S_OK;
}

static const DXGI_DDI_BASE_CALLBACKS dxgi_calls = { .pfnPresentCb = cb_present };
static const D3DDDI_ADAPTERCALLBACKS adapter_calls = { cb_query };
static const D3D10DDI_CORELAYER_DEVICECALLBACKS core_calls = { cb_error };
static const D3DDDI_DEVICECALLBACKS calls = {
   .pfnAllocateCb = cb_allocate, .pfnDeallocate2Cb = cb_deallocate, .pfnLock2Cb = cb_lock, .pfnUnlock2Cb = cb_unlock,
   .pfnMakeResidentCb = cb_resident, .pfnMapGpuVirtualAddressCb = cb_map, .pfnFreeGpuVirtualAddressCb = cb_unmap,
   .pfnCreatePagingQueueCb = cb_queue, .pfnDestroyPagingQueueCb = cb_queue_gone, .pfnCreateContextVirtualCb = cb_context,
   .pfnDestroyContextCb = cb_context_gone, .pfnCreateSynchronizationObject2Cb = cb_sync,
   .pfnDestroySynchronizationObjectCb = cb_sync_gone, .pfnWaitForSynchronizationObjectFromCpuCb = cb_wait,
   .pfnSignalSynchronizationObjectFromGpuCb = cb_signal, .pfnSubmitCommandCb = cb_submit, .pfnSetDisplayModeCb = cb_mode,
};

/* ------------------------------------------------------------------ the interface of the scenes */

static unsigned features;                    /* of the kernel driver */

static D3DKMT_HANDLE our_adapter(MOCHA_GPU_ADAPTER *info)
{
   static D3DKMT_ADAPTERINFO list[16];
   D3DKMT_ENUMADAPTERS2 e = { ARRAYSIZE(list), list };
   ULONG i;

   if (kernel("EnumAdapters2", D3DKMTEnumAdapters2(&e)) != S_OK)
      return 0;
   for (i = 0; i < e.NumAdapters; ++i) {
      D3DKMT_QUERYADAPTERINFO q = { list[i].hAdapter, KMTQAITYPE_UMDRIVERPRIVATE, info, sizeof(*info) };

      memset(info, 0, sizeof(*info));
      if (D3DKMTQueryAdapterInfo(&q) >= 0 && info->magic == MOCHA_GPU_MAGIC)
         return list[i].hAdapter;
   }
   say("  the kernel driver does not run");
   return 0;
}

static int find(void)
{
   static int said;
   MOCHA_GPU_ADAPTER info;

   adapter = our_adapter(&info);
   features = info.features;
   if (adapter && !said++)
      say("  kernel driver: abi %u, chip %08x, %u kHz, ready %u, features %x", info.abi, info.boot0, info.clock_khz, info.graphics_ready, info.features);
   return adapter != 0;
}

/* Where the error was noticed (2 addresses, 3 commands, 4 graphics unit) and the words of the chip: see gpu-windows-driver, hw/gr.c. */
void gpu_words(void)
{
   static MOCHA_GPU_STATE s;
   MOCHA_GPU_ADAPTER info;
   D3DKMT_ESCAPE e = { our_adapter(&info) };

   memset(&s, 0, sizeof(s));
   s.magic = MOCHA_GPU_STATE_MAGIC;
   s.abi = MOCHA_GPU_ABI;
   s.bytes = sizeof(s);
   e.Type = D3DKMT_ESCAPE_DRIVERPRIVATE;
   e.pPrivateDriverData = &s;
   e.PrivateDriverDataSize = sizeof(s);
   if (e.hAdapter && kernel("Escape", D3DKMTEscape(&e)) == S_OK) {
      say("  in %u: %08x %08x %08x %08x", s.fault_in, s.fault[0], s.fault[1], s.fault[2], s.fault[3]);
      say("        %08x %08x %08x %08x; %u stops", s.fault[4], s.fault[5], s.fault[6], s.fault[7], s.stops);
   }
}

/* What Windows' own Direct3D goes by when it chooses the level for a program */
static void offers(void)
{
   UINT64 list[16];
   UINT32 n = ARRAYSIZE(list), i, high = 0;
   D3D11DDI_3DPIPELINESUPPORT_CAPS levels = { 0 };
   D3D10_2DDIARG_GETCAPS c = { D3D11DDICAPS_3DPIPELINESUPPORT, NULL, &levels, sizeof(levels) };

   if (FAILED(af.pfnGetSupportedVersions(drv_adapter, &n, list)))
      n = 0;
   for (i = 0; i < n; ++i)
      high = max(high, (UINT32)(list[i] >> 32));
   af.pfnGetCaps(drv_adapter, &c);
   say("  it offers %u versions, the highest %08x, levels %x", n, high, levels.Caps);
}

static int open_as(int newer)
{
   D3D10DDIARG_OPENADAPTER o = { 0 };
   D3D10DDIARG_CREATEDEVICE c = { 0 };
   D3D10DDIARG_CALCPRIVATEDEVICESIZE s = { 0 };
   D3DKMT_CREATEDEVICE d = { 0 };
   PFND3D10DDI_OPENADAPTER start;
   HRESULT hr;

   lost = errors = 0;
   last_error = S_OK;
   ten_one = newer;
   if (!find())
      return 0;
   dll = LoadLibraryW(L"mochaum.dll");
   start = dll ? (PFND3D10DDI_OPENADAPTER)GetProcAddress(dll, "OpenAdapter10_2") : NULL;
   if (!start) {
      say("  mochaum.dll does not load: %lu", GetLastError());
      return 0;
   }
   d.hAdapter = adapter;
   if (kernel("CreateDevice", D3DKMTCreateDevice(&d)) != S_OK)
      return 0;
   device = d.hDevice;
   o.hRTAdapter.handle = &adapter;
   o.Interface = newer ? D3D10_1_7_DDI_INTERFACE_VERSION : D3D10_0_7_DDI_INTERFACE_VERSION;
   o.Version = (newer ? D3D10_1_7_DDI_BUILD_VERSION : D3D10_0_7_DDI_BUILD_VERSION) << 16;
   o.pAdapterCallbacks = &adapter_calls;
   o.pAdapterFuncs_2 = &af;
   hr = start(&o);
   if (FAILED(hr)) {
      say("  OpenAdapter10_2: %08lx", hr);
      return 0;
   }
   drv_adapter = o.hAdapter;
   offers();
   s.Interface = o.Interface;
   s.Version = o.Version;
   h.pDrvPrivate = zeroed(af.pfnCalcPrivateDeviceSize(drv_adapter, &s));
   c.hRTDevice.handle = &device;
   c.Interface = o.Interface;
   c.Version = o.Version;
   c.pKTCallbacks = &calls;
   c.pDeviceFuncs = &f;
   c.hDrvDevice = h;
   c.DXGIBaseDDI.pDXGIBaseCallbacks = (DXGI_DDI_BASE_CALLBACKS *)&dxgi_calls;
   c.DXGIBaseDDI.pDXGIDDIBaseFunctions = &dxgi_funcs;
   c.pUMCallbacks = &core_calls;
   hr = af.pfnCreateDevice(drv_adapter, &c);
   say("  the driver's CreateDevice: %08lx", hr);
   return SUCCEEDED(hr);
}

static int open(void) { return open_as(0); }
static int open_newer(void) { return open_as(1); }

static void destroy(OBJ *o)
{
   UINT i;

   switch (o->kind) {
   case TARGET: f.pfnDestroyRenderTargetView(h, H(D3D10DDI_HRENDERTARGETVIEW, o)); break;
   case DEPTH_VIEW: f.pfnDestroyDepthStencilView(h, H(D3D10DDI_HDEPTHSTENCILVIEW, o)); break;
   case VIEW: f.pfnDestroyShaderResourceView(h, H(D3D10DDI_HSHADERRESOURCEVIEW, o)); break;
   case SHADER: f.pfnDestroyShader(h, H(D3D10DDI_HSHADER, o)); break;
   case LAYOUT: f.pfnDestroyElementLayout(h, H(D3D10DDI_HELEMENTLAYOUT, o)); break;
   case SAMPLER: f.pfnDestroySampler(h, H(D3D10DDI_HSAMPLER, o)); break;
   case BLEND: f.pfnDestroyBlendState(h, H(D3D10DDI_HBLENDSTATE, o)); break;
   case DEPTH: f.pfnDestroyDepthStencilState(h, H(D3D10DDI_HDEPTHSTENCILSTATE, o)); break;
   case RASTER: f.pfnDestroyRasterizerState(h, H(D3D10DDI_HRASTERIZERSTATE, o)); break;
   case QUERY: f.pfnDestroyQuery(h, H(D3D10DDI_HQUERY, o)); break;
   case RESOURCE:
      f.pfnDestroyResource(h, H(D3D10DDI_HRESOURCE, o));
      for (i = 0; i < ARRAYSIZE(owned); ++i)
         if (owned[i].resource == o && ++errors)
            say("  the driver keeps the memory of a resource that is no more");
      break;
   }
   HeapFree(GetProcessHeap(), 0, o->drv);
}

static void unbind(void)
{
   D3D10DDI_HRENDERTARGETVIEW t = { 0 };
   D3D10DDI_HSHADERRESOURCEVIEW v = { 0 };
   D3D10DDI_HRESOURCE r = { 0 };
   D3D10DDI_HSAMPLER s = { 0 };
   UINT zero = 0;

   f.pfnSetRenderTargets(h, &t, 0, 1, H(D3D10DDI_HDEPTHSTENCILVIEW, NULL));
   f.pfnPsSetShaderResources(h, 0, 1, &v);
   f.pfnPsSetShaderResources(h, 1, 1, &v);
   f.pfnGsSetShader(h, H(D3D10DDI_HSHADER, NULL));
   f.pfnPsSetSamplers(h, 0, 1, &s);
   f.pfnVsSetConstantBuffers(h, 0, 1, &r);
   f.pfnIaSetVertexBuffers(h, 0, 1, &r, &zero, &zero);
   f.pfnIaSetIndexBuffer(h, r, DXGI_FORMAT_R16_UINT, 0);
   f.pfnIaSetInputLayout(h, H(D3D10DDI_HELEMENTLAYOUT, NULL));
   f.pfnVsSetShader(h, H(D3D10DDI_HSHADER, NULL));
   f.pfnPsSetShader(h, H(D3D10DDI_HSHADER, NULL));
}

static void close(void)
{
   D3DKMT_DESTROYDEVICE d = { device };
   OBJ *o, **at;
   int k;

   if (h.pDrvPrivate && f.pfnDestroyDevice) {
      unbind();
      for (k = 0; k < KINDS; ++k)
         for (at = &all; (o = *at);) {
            if (o->kind == k) {
               destroy(o);
               *at = o->next;
               HeapFree(GetProcessHeap(), 0, o);
            } else
               at = &o->next;
         }
      f.pfnFlush(h);
      f.pfnDestroyDevice(h);
      HeapFree(GetProcessHeap(), 0, h.pDrvPrivate);
   }
   if (af.pfnCloseAdapter)
      af.pfnCloseAdapter(drv_adapter);
   if (device)
      kernel("DestroyDevice", D3DKMTDestroyDevice(&d));
   if (dll)
      FreeLibrary(dll);
   memset(&h, 0, sizeof(h));
   memset(&functions, 0, sizeof(functions));
   memset(&af, 0, sizeof(af));
   device = adapter = 0;
   dll = NULL;
}

static int alive(void)
{
   D3DKMT_GETDEVICESTATE s = { device, D3DKMT_DEVICESTATE_EXECUTION };

   if (!device || lost || errors)
      return 0;
   return D3DKMTGetDeviceState(&s) >= 0 && s.ExecutionState == D3DKMT_DEVICEEXECUTION_ACTIVE;
}

static void *resource(D3D10DDIRESOURCE_TYPE type, UINT w, UINT hh, DXGI_FORMAT format, UINT bind, UINT usage, UINT map, const void *data, UINT pitch)
{
   D3D10DDI_MIPINFO mip = { w, hh, 1, w, hh, 1 };
   D3D10_DDIARG_SUBRESOURCE_UP up = { (void *)data, pitch, 0 };
   D3D10DDIARG_CREATERESOURCE c = { &mip, data ? &up : NULL, type, usage, bind, map, 0, format, { 1, 0 }, 1, 1, NULL };
   D3D10DDI_HRTRESOURCE rt = { NULL };
   OBJ *o = object(RESOURCE, f.pfnCalcPrivateResourceSize(h, &c));

   rt.handle = o;
   o->format = format;
   o->bind = bind;
   f.pfnCreateResource(h, &c, H(D3D10DDI_HRESOURCE, o), rt);
   return made("resource", o);
}

static void *texture(UINT w, UINT hh, DXGI_FORMAT format, UINT bind, const void *data, UINT pitch)
{
   return resource(D3D10DDIRESOURCE_TEXTURE2D, w, hh, format, bind, bind ? D3D10_DDI_USAGE_DEFAULT : D3D10_DDI_USAGE_STAGING,
                   bind ? 0 : D3D10_DDI_CPU_ACCESS_READ, data, pitch);
}

static void *buffer(UINT bytes, UINT bind, const void *data)
{
   int constants = bind == D3D11_BIND_CONSTANT_BUFFER;

   return resource(D3D10DDIRESOURCE_BUFFER, bytes, 1, DXGI_FORMAT_UNKNOWN, bind,
                   constants ? D3D10_DDI_USAGE_DYNAMIC : D3D10_DDI_USAGE_DEFAULT, constants ? D3D10_DDI_CPU_ACCESS_WRITE : 0, data, 0);
}

static void *target(void *t)
{
   D3D10DDIARG_CREATERENDERTARGETVIEW c = { H(D3D10DDI_HRESOURCE, t), ((OBJ *)t)->format, D3D10DDIRESOURCE_TEXTURE2D };
   D3D10DDI_HRTRENDERTARGETVIEW rt = { 0 };
   OBJ *o;

   c.Tex2D.ArraySize = 1;
   o = object(TARGET, f.pfnCalcPrivateRenderTargetViewSize(h, &c));
   f.pfnCreateRenderTargetView(h, &c, H(D3D10DDI_HRENDERTARGETVIEW, o), rt);
   return made("target", o);
}

static void *depth_view(void *t)
{
   D3D10DDIARG_CREATEDEPTHSTENCILVIEW c = { H(D3D10DDI_HRESOURCE, t), ((OBJ *)t)->format, D3D10DDIRESOURCE_TEXTURE2D };
   D3D10DDI_HRTDEPTHSTENCILVIEW rt = { 0 };
   OBJ *o;

   c.Tex2D.ArraySize = 1;
   o = object(DEPTH_VIEW, f.pfnCalcPrivateDepthStencilViewSize(h, &c));
   f.pfnCreateDepthStencilView(h, &c, H(D3D10DDI_HDEPTHSTENCILVIEW, o), rt);
   return made("depth view", o);
}

static void *view_newer(OBJ *t)
{
   D3D10_1DDIARG_CREATESHADERRESOURCEVIEW c = { H(D3D10DDI_HRESOURCE, t), t->format, t->cubes ? D3D10DDIRESOURCE_TEXTURECUBE : D3D10DDIRESOURCE_TEXTURE2D };
   D3D10DDI_HRTSHADERRESOURCEVIEW rt = { 0 };
   OBJ *o;

   if (t->cubes) {
      c.TexCube.NumCubes = t->layers / 6;
      c.TexCube.MipLevels = t->levels ? t->levels : 1;
   } else {
      c.Tex2D.ArraySize = t->layers ? t->layers : 1;
      c.Tex2D.MipLevels = t->levels ? t->levels : 1;
   }
   o = object(VIEW, f1.pfnCalcPrivateShaderResourceViewSize(h, &c));
   f1.pfnCreateShaderResourceView(h, &c, H(D3D10DDI_HSHADERRESOURCEVIEW, o), rt);
   return made("view", o);
}

static void *view(void *t)
{
   D3D10DDIARG_CREATESHADERRESOURCEVIEW c = { H(D3D10DDI_HRESOURCE, t), ((OBJ *)t)->format, D3D10DDIRESOURCE_TEXTURE2D };
   D3D10DDI_HRTSHADERRESOURCEVIEW rt = { 0 };
   OBJ *o;

   if (ten_one)
      return view_newer(t);
   c.Tex2D.ArraySize = 1;
   c.Tex2D.MipLevels = 1;
   o = object(VIEW, f.pfnCalcPrivateShaderResourceViewSize(h, &c));
   f.pfnCreateShaderResourceView(h, &c, H(D3D10DDI_HSHADERRESOURCEVIEW, o), rt);
   return made("view", o);
}

static void *shader(const UINT *words, int kind)
{
   D3D10DDIARG_STAGE_IO_SIGNATURES s = { 0 };
   D3D10DDI_HRTSHADER rt = { 0 };
   OBJ *o = object(SHADER, f.pfnCalcPrivateShaderSize(h, words, &s));

   (kind == 2 ? f.pfnCreateGeometryShader : kind ? f.pfnCreateVertexShader : f.pfnCreatePixelShader)(h, words, H(D3D10DDI_HSHADER, o), rt, &s);
   return made("shader", o);
}

static void *vertex_shader(const UINT *words, const UINT *file, UINT bytes) { return shader(words, 1); }
static void *pixel_shader(const UINT *words, const UINT *file, UINT bytes) { return shader(words, 0); }
static void *geometry_shader(const UINT *words, const UINT *file, UINT bytes) { return shader(words, 2); }

static void *layout(const UINT *file, UINT bytes, UINT first)
{
   const D3D10DDIARG_INPUT_ELEMENT_DESC e[] = {
      { 0, 0, DXGI_FORMAT_R32G32B32A32_FLOAT, D3D10_DDI_INPUT_PER_VERTEX_DATA, 0, first },
      { 0, 16, DXGI_FORMAT_R32G32B32A32_FLOAT, D3D10_DDI_INPUT_PER_VERTEX_DATA, 0, first + 1 },
   };
   D3D10DDIARG_CREATEELEMENTLAYOUT c = { e, 2 };
   D3D10DDI_HRTELEMENTLAYOUT rt = { 0 };
   OBJ *o = object(LAYOUT, f.pfnCalcPrivateElementLayoutSize(h, &c));

   f.pfnCreateElementLayout(h, &c, H(D3D10DDI_HELEMENTLAYOUT, o), rt);
   return made("layout", o);
}

static void *sampler(int smooth)
{
   D3D10_DDI_SAMPLER_DESC d = { smooth ? D3D10_DDI_FILTER_MIN_MAG_MIP_LINEAR : D3D10_DDI_FILTER_MIN_MAG_MIP_POINT,
                                D3D10_DDI_TEXTURE_ADDRESS_CLAMP, D3D10_DDI_TEXTURE_ADDRESS_CLAMP, D3D10_DDI_TEXTURE_ADDRESS_CLAMP,
                                0, 1, D3D10_DDI_COMPARISON_NEVER, { 0 }, 0, 1000 };
   D3D10DDI_HRTSAMPLER rt = { 0 };
   OBJ *o = object(SAMPLER, f.pfnCalcPrivateSamplerSize(h, &d));

   f.pfnCreateSampler(h, &d, H(D3D10DDI_HSAMPLER, o), rt);
   return made("sampler", o);
}

static void *blend_newer(int on, int all_alike)
{
   D3D10_1_DDI_BLEND_DESC d = { FALSE, !all_alike };
   D3D10DDI_HRTBLENDSTATE rt = { 0 };
   OBJ *o;
   int i;

   for (i = 0; i < D3D10_DDI_SIMULTANEOUS_RENDER_TARGET_COUNT; ++i) {
      d.RenderTarget[i].BlendEnable = on == 1 && (all_alike || !i);
      d.RenderTarget[i].SrcBlend = D3D10_DDI_BLEND_SRC_ALPHA;
      d.RenderTarget[i].DestBlend = D3D10_DDI_BLEND_INV_SRC_ALPHA;
      d.RenderTarget[i].BlendOp = d.RenderTarget[i].BlendOpAlpha = D3D10_DDI_BLEND_OP_ADD;
      d.RenderTarget[i].SrcBlendAlpha = D3D10_DDI_BLEND_ONE;
      d.RenderTarget[i].DestBlendAlpha = D3D10_DDI_BLEND_ZERO;
      d.RenderTarget[i].RenderTargetWriteMask = on == 2 ? 0 : 15;
   }
   o = object(BLEND, f1.pfnCalcPrivateBlendStateSize(h, &d));
   f1.pfnCreateBlendState(h, &d, H(D3D10DDI_HBLENDSTATE, o), rt);
   return made("blend state", o);
}

static void *blend(int on)
{
   D3D10_DDI_BLEND_DESC d = { 0 };
   D3D10DDI_HRTBLENDSTATE rt = { 0 };
   OBJ *o;

   if (ten_one)
      return blend_newer(on, 1);
   d.BlendEnable[0] = on == 1;
   d.SrcBlend = D3D10_DDI_BLEND_SRC_ALPHA;
   d.DestBlend = D3D10_DDI_BLEND_INV_SRC_ALPHA;
   d.BlendOp = d.BlendOpAlpha = D3D10_DDI_BLEND_OP_ADD;
   d.SrcBlendAlpha = D3D10_DDI_BLEND_ONE;
   d.DestBlendAlpha = D3D10_DDI_BLEND_ZERO;
   d.RenderTargetWriteMask[0] = on == 2 ? 0 : 15;
   o = object(BLEND, f.pfnCalcPrivateBlendStateSize(h, &d));
   f.pfnCreateBlendState(h, &d, H(D3D10DDI_HBLENDSTATE, o), rt);
   return made("blend state", o);
}

static void *depth(int what)
{
   D3D10_DDI_DEPTH_STENCIL_DESC d = { what == 1, what == 1 ? D3D10_DDI_DEPTH_WRITE_MASK_ALL : D3D10_DDI_DEPTH_WRITE_MASK_ZERO, D3D10_DDI_COMPARISON_LESS };
   D3D10DDI_HRTDEPTHSTENCILSTATE rt = { 0 };
   OBJ *o;

   d.FrontFace.StencilFailOp = d.FrontFace.StencilDepthFailOp = d.FrontFace.StencilPassOp = D3D10_DDI_STENCIL_OP_KEEP;
   d.FrontFace.StencilFunc = what == 3 ? D3D10_DDI_COMPARISON_EQUAL : D3D10_DDI_COMPARISON_ALWAYS;
   if (what == 2)
      d.FrontFace.StencilPassOp = D3D10_DDI_STENCIL_OP_REPLACE;
   d.BackFace = d.FrontFace;
   d.StencilEnable = d.FrontEnable = d.BackEnable = what >= 2;
   d.StencilReadMask = d.StencilWriteMask = 0xff;
   o = object(DEPTH, f.pfnCalcPrivateDepthStencilStateSize(h, &d));
   f.pfnCreateDepthStencilState(h, &d, H(D3D10DDI_HDEPTHSTENCILSTATE, o), rt);
   return made("depth state", o);
}

static void *raster(int cut)
{
   D3D10_DDI_RASTERIZER_DESC d = { D3D10_DDI_FILL_SOLID, D3D10_DDI_CULL_NONE, FALSE, 0, 0, 0, TRUE, cut };
   D3D10DDI_HRTRASTERIZERSTATE rt = { 0 };
   OBJ *o = object(RASTER, f.pfnCalcPrivateRasterizerStateSize(h, &d));

   f.pfnCreateRasterizerState(h, &d, H(D3D10DDI_HRASTERIZERSTATE, o), rt);
   return made("raster state", o);
}

static void *query(int what)
{
   D3D10DDIARG_CREATEQUERY c = { what ? D3D10DDI_QUERY_OCCLUSION : D3D10DDI_QUERY_EVENT, 0 };
   D3D10DDI_HRTQUERY rt = { 0 };
   OBJ *o = object(QUERY, f.pfnCalcPrivateQuerySize(h, &c));

   o->bind = what;
   f.pfnCreateQuery(h, &c, H(D3D10DDI_HQUERY, o), rt);
   return made("query", o);
}

static void set(const STATE *s)
{
   static const FLOAT factor[4];
   D3D10_DDI_VIEWPORT v = { 0, 0, (float)s->width, (float)s->height, 0, 1 };
   D3D10DDI_HRENDERTARGETVIEW t[2] = { H(D3D10DDI_HRENDERTARGETVIEW, s->target), H(D3D10DDI_HRENDERTARGETVIEW, s->second) };
   D3D10DDI_HRESOURCE constants = H(D3D10DDI_HRESOURCE, s->constants), vertices = H(D3D10DDI_HRESOURCE, s->vertices);
   D3D10DDI_HSHADERRESOURCEVIEW picture = H(D3D10DDI_HSHADERRESOURCEVIEW, s->picture), none = { 0 };
   D3D10DDI_HSAMPLER smp = H(D3D10DDI_HSAMPLER, s->sampler);
   UINT zero = 0;

   f.pfnPsSetShaderResources(h, !s->slot, 1, &none);
   f.pfnPsSetShaderResources(h, s->slot, 1, &picture);
   f.pfnSetRenderTargets(h, t, s->second ? 2 : 1, s->second ? 0 : 1, H(D3D10DDI_HDEPTHSTENCILVIEW, s->depth_view));
   f.pfnSetViewports(h, 1, 0, &v);
   f.pfnSetRasterizerState(h, H(D3D10DDI_HRASTERIZERSTATE, s->raster));
   f.pfnSetBlendState(h, H(D3D10DDI_HBLENDSTATE, s->blend), factor, s->keep ? s->keep : ~0u);
   f.pfnSetDepthStencilState(h, H(D3D10DDI_HDEPTHSTENCILSTATE, s->depth), s->mark);
   if (s->frame)
      f.pfnSetScissorRects(h, 1, 0, (const D3D10_DDI_RECT *)s->frame);
   f.pfnVsSetShader(h, H(D3D10DDI_HSHADER, s->vs));
   f.pfnGsSetShader(h, H(D3D10DDI_HSHADER, s->gs));
   f.pfnPsSetShader(h, H(D3D10DDI_HSHADER, s->ps));
   f.pfnVsSetConstantBuffers(h, 0, 1, &constants);
   f.pfnIaSetInputLayout(h, H(D3D10DDI_HELEMENTLAYOUT, s->layout));
   f.pfnIaSetTopology(h, D3D10_DDI_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
   f.pfnIaSetVertexBuffers(h, 0, 1, &vertices, &s->stride, &zero);
   if (s->indices)
      f.pfnIaSetIndexBuffer(h, H(D3D10DDI_HRESOURCE, s->indices), DXGI_FORMAT_R16_UINT, 0);
   if (s->sampler)
      f.pfnPsSetSamplers(h, 0, 1, &smp);
}

static void clear(void *t, const float *c) { f.pfnClearRenderTargetView(h, H(D3D10DDI_HRENDERTARGETVIEW, t), (FLOAT *)c); }
static void clear_depth(void *t, float d) { f.pfnClearDepthStencilView(h, H(D3D10DDI_HDEPTHSTENCILVIEW, t), D3D10_DDI_CLEAR_DEPTH, d, 0); }
static void clear_marks(void *t, UINT mark) { f.pfnClearDepthStencilView(h, H(D3D10DDI_HDEPTHSTENCILVIEW, t), D3D10_DDI_CLEAR_STENCIL, 0, (UINT8)mark); }

static void update(void *b, const void *data, UINT bytes)
{
   D3D10DDI_MAPPED_SUBRESOURCE m = { 0 };

   f.pfnDynamicConstantBufferMapDiscard(h, H(D3D10DDI_HRESOURCE, b), 0, D3D10_DDI_MAP_WRITE_DISCARD, 0, &m);
   if (m.pData)
      memcpy(m.pData, data, bytes);
   f.pfnDynamicConstantBufferUnmap(h, H(D3D10DDI_HRESOURCE, b), 0);
}

static void draw(UINT count, UINT first) { f.pfnDraw(h, count, first); }
static void draw_indexed(UINT count, UINT first, int base) { f.pfnDrawIndexed(h, count, first, base); }
static void begin(void *q) { f.pfnQueryBegin(h, H(D3D10DDI_HQUERY, q)); }
static void end(void *q) { f.pfnQueryEnd(h, H(D3D10DDI_HQUERY, q)); }

static int answer(void *q, UINT64 *v)
{
   *v = 0;
   last_error = S_OK;
   f.pfnQueryGetData(h, H(D3D10DDI_HQUERY, q), v, ((OBJ *)q)->bind ? 8 : 4, 0);
   return last_error == S_OK;
}

static void copy(void *to, void *from) { f.pfnResourceCopy(h, H(D3D10DDI_HRESOURCE, to), H(D3D10DDI_HRESOURCE, from)); }

static const void *map(void *t, UINT *pitch)
{
   D3D10DDI_MAPPED_SUBRESOURCE m = { 0 };

   last_error = S_OK;
   f.pfnStagingResourceMap(h, H(D3D10DDI_HRESOURCE, t), 0, D3D10_DDI_MAP_READ, 0, &m);
   *pitch = m.RowPitch;
   if (FAILED(last_error))
      say("  map: %08lx", last_error);
   return FAILED(last_error) ? NULL : m.pData;
}

static void unmap(void *t) { f.pfnStagingResourceUnmap(h, H(D3D10DDI_HRESOURCE, t), 0); }
static void flush(void) { f.pfnFlush(h); }

/* ------------------------------------------------------------------ Direct3D 10.1 */

static int newer(void) { return ten_one; }

static void *picture(const PICTURE *p)
{
   UINT layers = p->layers ? p->layers : 1, levels = p->levels ? p->levels : 1, i;
   D3D10DDI_MIPINFO mips[16];
   D3D10_DDIARG_SUBRESOURCE_UP up[24] = { { 0 } };
   D3D10DDIARG_CREATERESOURCE c = { mips, p->data ? up : NULL, p->cubes ? D3D10DDIRESOURCE_TEXTURECUBE : D3D10DDIRESOURCE_TEXTURE2D, D3D10_DDI_USAGE_DEFAULT, p->bind,
                                    0, 0, p->format, { p->samples ? p->samples : 1, 0 }, levels, layers, NULL };
   D3D10DDI_HRTRESOURCE rt = { NULL };
   OBJ *o;

   for (i = 0; i < levels && i < ARRAYSIZE(mips); ++i) {
      D3D10DDI_MIPINFO m = { max(p->w >> i, 1), max(p->h >> i, 1), 1, max(p->w >> i, 1), max(p->h >> i, 1), 1 };

      mips[i] = m;
   }
   for (i = 0; p->data && i < layers && i < ARRAYSIZE(up); ++i)
      up[i].pSysMem = (void *)p->data[i], up[i].SysMemPitch = p->pitch;
   o = object(RESOURCE, f.pfnCalcPrivateResourceSize(h, &c));
   rt.handle = o;
   o->format = p->format, o->bind = p->bind, o->layers = p->layers, o->levels = p->levels, o->cubes = p->cubes;
   f.pfnCreateResource(h, &c, H(D3D10DDI_HRESOURCE, o), rt);
   return made("picture", o);
}

static void *blend_first(void) { return blend_newer(1, 0); }

static void resolve(void *to, void *from, DXGI_FORMAT format)
{
   f.pfnResourceResolveSubresource(h, H(D3D10DDI_HRESOURCE, to), 0, H(D3D10DDI_HRESOURCE, from), 0, format);
}

static void convert(void *to, void *from, int whole)
{
   if (whole)
      f1.pfnResourceConvert(h, H(D3D10DDI_HRESOURCE, to), H(D3D10DDI_HRESOURCE, from));
   else
      f1.pfnResourceConvertRegion(h, H(D3D10DDI_HRESOURCE, to), 0, 0, 0, 0, H(D3D10DDI_HRESOURCE, from), 0, NULL);
}

static UINT quality(DXGI_FORMAT format, UINT samples)
{
   UINT n = 0, can = 0;

   f.pfnCheckFormatSupport(h, format, &can);
   f.pfnCheckMultisampleQualityLevels(h, format, samples, &n);
   return can & D3D10_DDI_FORMAT_SUPPORT_MULTISAMPLE_RENDERTARGET ? n : 0;
}

/* ------------------------------------------------------------------ the memory of a window */

/* As the kernel driver makes it when the graphics kernel asks for a window's memory: dots in lines, and nobody of our half
 * has written into its private data. */
static void *surface(UINT w, UINT hh, UINT format, UINT pitch, D3DKMT_HANDLE *allocation)
{
   MOCHA_GPU_ALLOCATION info = { MOCHA_GPU_ALLOCATION_MAGIC, MOCHA_GPU_ABI, (pitch * ((hh + 3) & ~3u) + 4095) & ~4095u, MOCHA_GPU_ALLOC_CPU,
                                 format, w, hh, pitch };
   D3DDDI_ALLOCATIONINFO2 one = { 0 };
   D3DKMT_CREATEALLOCATION c = { 0 };
   D3DDDI_OPENALLOCATIONINFO2 opened = { 0 };
   D3D10DDIARG_OPENRESOURCE open = { 1 };
   D3D10DDI_HRTRESOURCE rt = { &info };
   OBJ *o;

   one.pPrivateDriverData = &info;
   one.PrivateDriverDataSize = sizeof(info);
   c.hDevice = device;
   c.NumAllocations = 1;
   c.pAllocationInfo2 = &one;
   *allocation = 0;
   if (kernel("CreateAllocation2", D3DKMTCreateAllocation2(&c)) != S_OK)
      return NULL;
   *allocation = opened.hAllocation = one.hAllocation;
   opened.pPrivateDriverData = &info;
   opened.PrivateDriverDataSize = sizeof(info);
   open.pOpenAllocationInfo2 = &opened;
   o = object(RESOURCE, f.pfnCalcPrivateOpenedResourceSize(h, &open));
   o->format = DXGI_FORMAT_B8G8R8A8_UNORM;
   f.pfnOpenResource(h, &open, H(D3D10DDI_HRESOURCE, o), rt);
   return FAILED(last_error) ? NULL : o;
}

static void surface_gone(D3DKMT_HANDLE allocation)
{
   D3DKMT_DESTROYALLOCATION2 c = { device, 0, &allocation, 1 };

   if (allocation)
      kernel("DestroyAllocation2", D3DKMTDestroyAllocation2(&c));
}

static void drop(OBJ *o)
{
   OBJ **p;

   for (p = &all; *p && *p != o; p = &(*p)->next)
      ;
   if (*p)
      *p = o->next;
   destroy(o);
   HeapFree(GetProcessHeap(), 0, o);
}

/* the dots of the surface as the desktop would read them */
static int dots(D3DKMT_HANDLE allocation, UINT pitch, const UINT (*want)[3], UINT count)
{
   D3DKMT_LOCK2 l = { device, allocation };
   D3DKMT_UNLOCK2 u = { device, allocation };
   int bad = 0;
   UINT i;

   if (kernel("Lock2", D3DKMTLock2(&l)) != S_OK)
      return 0;
   for (i = 0; i < count; ++i) {
      UINT have = *(const UINT *)((const BYTE *)l.pData + want[i][1] * pitch + want[i][0] * 4);

      if (have != want[i][2] && !bad++)
         say("  dot %u,%u is %08x and not %08x", want[i][0], want[i][1], have, want[i][2]);
   }
   kernel("Unlock2", D3DKMTUnlock2(&u));
   return !bad;
}

static int finished(void)
{
   void *q = query(0);
   UINT64 v;
   int i, there = 0;

   if (!q)
      return 0;
   end(q);
   flush();
   for (i = 0; i < 2000 && !(there = answer(q, &v)) && alive(); ++i)
      Sleep(1);
   return there;
}

static int window(void)
{
   enum { W = 300, HH = 200, PITCH = 1280, OLD = 0x5a5a5a5a };
   static const float orange[4] = { 1, 0.6f, 0.2f, 1 }, blue[4] = { 0, 0, 1, 1 };
   const UINT o = 0xffff9933, b = 0xff0000ff;
   const UINT bind = D3D10_DDI_BIND_RENDER_TARGET | D3D10_DDI_BIND_SHADER_RESOURCE | D3D10_DDI_BIND_PRESENT;
   OBJ *from = resource(D3D10DDIRESOURCE_TEXTURE2D, W, HH, DXGI_FORMAT_B8G8R8A8_UNORM, bind, D3D10_DDI_USAGE_DEFAULT, 0, NULL, 0), *to, *no;
   void *t = from ? target(from) : NULL;
   D3DKMT_HANDLE memory, other;
   DXGI_DDI_ARG_PRESENT p = { 0 };
   DXGI_DDI_ARG_BLT part = { 0 };
   D3DKMT_LOCK2 l = { 0 };
   D3DKMT_UNLOCK2 u = { 0 };
   int good = 1, before = presents;
   UINT i;

   if (!t)
      return 0;
   /* one that cannot be: lines shorter than its dots */
   no = surface(W, HH, D3DDDIFMT_A8R8G8B8, 1152, &other);
   if (no) {
      say("  a surface with lines that are too short is taken");
      good = 0;
   }
   last_error = S_OK;
   surface_gone(other);

   to = surface(W, HH, D3DDDIFMT_A8R8G8B8, PITCH, &memory);
   if (!to) {
      say("  the memory of a window is not opened: %08lx", last_error);
      last_error = S_OK;
      surface_gone(memory);
      return 0;
   }
   l.hDevice = u.hDevice = device;
   l.hAllocation = u.hAllocation = memory;
   if (kernel("Lock2", D3DKMTLock2(&l)) == S_OK) {
      for (i = 0; i < PITCH / 4 * HH; ++i)
         ((UINT *)l.pData)[i] = OLD;
      kernel("Unlock2", D3DKMTUnlock2(&u));
   }

   clear(t, orange);
   p.hDevice = (DXGI_DDI_HDEVICE)h.pDrvPrivate;
   p.hSurfaceToPresent = (DXGI_DDI_HRESOURCE)from->drv;
   p.hDstResource = (DXGI_DDI_HRESOURCE)to->drv;
   p.pDXGIContext = &p;
   p.Flags.Blt = 1;
   if (dxgi_funcs.pfnPresent(&p) != S_OK || presents != before + 1 || handed.hDstAllocation != memory || !handed.hSrcAllocation ||
       handed.hSrcAllocation == memory || !handed.hContext || handed.pDXGIContext != &p) {
      say("  Present: %d times, from %x to %x (%x), context %p", presents - before, handed.hSrcAllocation, handed.hDstAllocation, memory, handed.hContext);
      good = 0;
   }
   good &= finished();
   {
      /* a kernel driver that copies by itself gets the picture and nobody else touches the window */
      UINT c = features & MOCHA_GPU_FEATURE_PRESENT ? OLD : o;
      const UINT want[][3] = { { 0, 0, c }, { W - 1, 0, c }, { 0, HH - 1, c }, { W - 1, HH - 1, c }, { 150, 77, c }, { W, 0, OLD }, { PITCH / 4 - 1, HH - 1, OLD } };

      good &= dots(memory, PITCH, want, ARRAYSIZE(want));
   }

   clear(t, blue);
   part.hDevice = p.hDevice;
   part.hDstResource = p.hDstResource;
   part.hSrcResource = p.hSurfaceToPresent;
   part.DstLeft = 0, part.DstTop = 0, part.DstRight = W, part.DstBottom = HH;
   part.Rotate = DXGI_DDI_MODE_ROTATION_IDENTITY;
   part.Flags.Present = 1;
   if (dxgi_funcs.pfnBlt(&part) != S_OK)
      good = 0;
   good &= finished();
   {
      const UINT want[][3] = { { 0, 0, b }, { W - 1, 0, b }, { 0, HH - 1, b }, { W - 1, HH - 1, b }, { 150, 77, b }, { W, 0, OLD }, { PITCH / 4 - 1, HH - 1, OLD } };

      good &= dots(memory, PITCH, want, ARRAYSIZE(want));
   }
   /* both go while there is work for them that the GPU has not even got */
   clear(t, orange);
   part.Flags.Present = 0;
   if (dxgi_funcs.pfnBlt(&part) != S_OK)
      good = 0;
   drop(to);
   surface_gone(memory);
   clear(t, blue);
   unbind();
   drop(t);
   drop(from);
   return good && !errors && alive();
}

/* A picture that a program drew upright, W x HH dots, goes to the picture of a screen that is turned: every dot is compared. As Windows
 * counts, the screen is turned to the left, so the first line of the picture is the left side of the screen after one quarter. */
static int turned(void)
{
   enum { W = 90, HH = 50, X = 6, Y = 11, MORE = 20 };
   static UINT drawn[HH][W], doubled[2 * HH][2 * W];
   static const float grey[4] = { 0.2f, 0.4f, 0.6f, 1 };
   const UINT bind = D3D10_DDI_BIND_RENDER_TARGET | D3D10_DDI_BIND_SHADER_RESOURCE | D3D10_DDI_BIND_PRESENT, around = 0xff336699;
   UINT x, y, turn, twice, pitch, bad = 0;
   OBJ *from[2];

   for (y = 0; y < 2 * HH; ++y)
      for (x = 0; x < 2 * W; ++x)
         drawn[y / 2][x / 2] = doubled[y][x] = 0xff000000 | ((x / 2) * 2 + 7) << 16 | ((y / 2) * 5 + 3) << 8 | ((x / 2) * 31 + (y / 2) * 17 & 255);
   from[0] = texture(W, HH, DXGI_FORMAT_B8G8R8A8_UNORM, bind, drawn, sizeof(drawn[0]));
   from[1] = texture(2 * W, 2 * HH, DXGI_FORMAT_B8G8R8A8_UNORM, bind, doubled, sizeof(doubled[0]));
   if (!from[0] || !from[1])
      return 0;
   for (twice = 0; twice < 2; ++twice)
      for (turn = 0; turn < 4; ++turn) {
         const UINT w = turn & 1 ? HH : W, hh = turn & 1 ? W : HH;
         OBJ *to = texture(w + MORE, hh + MORE, DXGI_FORMAT_B8G8R8A8_UNORM, bind, NULL, 0), *t = to ? target(to) : NULL;
         void *read = texture(w + MORE, hh + MORE, DXGI_FORMAT_B8G8R8A8_UNORM, 0, NULL, 0);
         DXGI_DDI_ARG_BLT part = { 0 };
         const BYTE *p;

         if (!t || !read)
            return 0;
         clear(t, grey);
         part.hDevice = (DXGI_DDI_HDEVICE)h.pDrvPrivate;
         part.hDstResource = (DXGI_DDI_HRESOURCE)to->drv;
         part.hSrcResource = (DXGI_DDI_HRESOURCE)from[twice]->drv;
         part.DstLeft = X, part.DstTop = Y, part.DstRight = X + w, part.DstBottom = Y + hh;
         part.Rotate = DXGI_DDI_MODE_ROTATION_IDENTITY + turn;
         part.Flags.Present = 1;
         if (dxgi_funcs.pfnBlt(&part) != S_OK)
            ++bad;
         copy(read, to);
         p = finished() ? map(read, &pitch) : NULL;
         for (y = 0; p && y < hh + MORE; ++y)
            for (x = 0; x < w + MORE; ++x) {
               const UINT px = x - X, py = y - Y, have = ((const UINT *)(p + y * pitch))[x];
               UINT want = around;

               if (px < w && py < hh)
                  want = turn == 0 ? drawn[py][px] : turn == 1 ? drawn[px][W - 1 - py] : turn == 2 ? drawn[HH - 1 - py][W - 1 - px] : drawn[HH - 1 - px][py];
               if (have != want && !bad++)
                  say("  %u quarters, %s: dot %u,%u is %08x and not %08x", turn, twice ? "from a larger one" : "as large as it is", x, y, have, want);
            }
         bad += !p;
         if (p)
            unmap(read);
         unbind();
         drop(t);
         drop(read);
         drop(to);
      }
   drop(from[0]);
   drop(from[1]);
   if (bad)
      say("  %u wrong", bad);
   return !bad && !errors && alive();
}

/* ------------------------------------------------------------------ pictures for the screen */

static void *primary(DXGI_FORMAT format, UINT flags, UINT rotation, UINT *driver_flags)
{
   D3D10DDI_MIPINFO mip = { 160, 224, 1, 160, 224, 1 };
   DXGI_DDI_PRIMARY_DESC desc = { flags };
   D3D10DDIARG_CREATERESOURCE c = { &mip, NULL, D3D10DDIRESOURCE_TEXTURE2D, D3D10_DDI_USAGE_DEFAULT,
                                    D3D10_DDI_BIND_RENDER_TARGET | D3D10_DDI_BIND_SHADER_RESOURCE | D3D10_DDI_BIND_PRESENT, 0, 0, format, { 1, 0 }, 1, 1, &desc };
   OBJ *o = object(RESOURCE, f.pfnCalcPrivateResourceSize(h, &c));
   D3D10DDI_HRTRESOURCE rt = { o };

   desc.ModeDesc.Rotation = rotation;
   o->format = format;
   o->bind = c.BindFlags;
   f.pfnCreateResource(h, &c, H(D3D10DDI_HRESOURCE, o), rt);
   *driver_flags = desc.DriverFlags;
   return FAILED(last_error) ? NULL : o;
}

/* The picture of this resource has everywhere this colour. */
static int has_colour(void *t, UINT colour)
{
   void *read = texture(160, 224, DXGI_FORMAT_B8G8R8A8_UNORM, 0, NULL, 0);
   const BYTE *p;
   UINT pitch, x, y, bad = 0;

   if (!read)
      return 0;
   copy(read, t);
   p = finished() ? map(read, &pitch) : NULL;
   if (p) {
      for (y = 0; y < 224; y += 31)
         for (x = 0; x < 160; x += 13)
            bad += ((const UINT *)(p + y * pitch))[x] != colour;
      unmap(read);
   }
   drop(read);
   return p && !bad;
}

/* The runtime knows the memory by its resources, too: after a turn each has that of the next one. */
static void turn(OBJ **o, UINT n)
{
   DXGI_DDI_HRESOURCE list[4];
   DXGI_DDI_ARG_ROTATE_RESOURCE_IDENTITIES r = { (DXGI_DDI_HDEVICE)h.pDrvPrivate, list, n };
   D3DKMT_HANDLE had[4] = { 0 };
   UINT i, k;

   for (i = 0; i < n; ++i) {
      list[i] = (DXGI_DDI_HRESOURCE)o[i]->drv;
      for (k = 0; k < ARRAYSIZE(owned); ++k)
         if (owned[k].resource == o[i])
            had[i] = owned[k].allocation;
   }
   if (dxgi_funcs.pfnRotateResourceIdentities(&r) != S_OK)
      ++errors;
   for (i = 0; i < n; ++i)
      for (k = 0; k < ARRAYSIZE(owned); ++k)
         if (owned[k].resource == o[i])
            owned[k].allocation = had[(i + 1) % n];
}

static int screen(const STATE *drawing, int desktop)
{
   enum { N = 3 };
   static const float colours[N][4] = { { 1, 0, 0, 1 }, { 0, 1, 0, 1 }, { 0, 0, 1, 1 } }, white[4] = { 1, 1, 1, 1 };
   static const UINT want[N] = { 0xffff0000, 0xff00ff00, 0xff0000ff };
   DXGI_DDI_ARG_PRESENT p = { 0 };
   DXGI_DDI_ARG_SETDISPLAYMODE m = { (DXGI_DDI_HDEVICE)h.pDrvPrivate };
   const int ours = (features & MOCHA_GPU_FEATURE_DESKTOP) != 0;
   D3DKMT_HANDLE memory[N];
   OBJ *o[N], *t, *v, *no;
   STATE s = *drawing, back = *drawing;
   UINT i, k, flags;
   int good = 1;

   /* a window's picture that might be shown alone; one in a format that the screen has not */
   no = primary(DXGI_FORMAT_B8G8R8A8_UNORM, DXGI_DDI_PRIMARY_OPTIONAL, 1, &flags);
   if (!no || flags != (UINT)!(ours && desktop)) {
      say("  a picture that may be for the screen: %p, flags %x, %08lx", no, flags, last_error);
      good = 0;
   }
   if (no)
      drop(no);
   if (primary(DXGI_FORMAT_R16G16B16A16_FLOAT, 0, 0, &flags) || last_error != DXGI_DDI_ERR_UNSUPPORTED) {
      say("  a picture for the screen in a format that it has not: %08lx", last_error);
      good = 0;
   }
   drop(all);
   no = primary(DXGI_FORMAT_R16G16B16A16_FLOAT, DXGI_DDI_PRIMARY_OPTIONAL, 0, &flags);
   if (!no || flags != DXGI_DDI_PRIMARY_DRIVER_FLAG_NO_SCANOUT) {
      say("  one that may be copied: %p, flags %x, %08lx", no, flags, last_error);
      good = 0;
   }
   if (no)
      drop(no);

   /* a turned screen: what is drawn upright is not for it, unless the program has turned it itself */
   for (i = 2; i <= 4; ++i) {
      if (primary(DXGI_FORMAT_B8G8R8A8_UNORM, 0, i, &flags) || last_error != DXGI_DDI_ERR_UNSUPPORTED || flags != DXGI_DDI_PRIMARY_DRIVER_FLAG_NO_SCANOUT) {
         say("  an upright picture for a screen that is turned (%u): flags %x, %08lx", i, flags, last_error);
         good = 0;
      }
      drop(all);
      last_error = S_OK;
      no = primary(DXGI_FORMAT_B8G8R8A8_UNORM, DXGI_DDI_PRIMARY_OPTIONAL, i, &flags);
      if (!no || flags != DXGI_DDI_PRIMARY_DRIVER_FLAG_NO_SCANOUT) {
         say("  one that may be copied to a turned screen (%u): %p, flags %x, %08lx", i, no, flags, last_error);
         good = 0;
      }
      if (no)
         drop(no);
   }
   no = ours ? primary(DXGI_FORMAT_B8G8R8A8_UNORM, DXGI_DDI_PRIMARY_NONPREROTATED, 4, &flags) : NULL;
   if (ours && (!no || flags)) {
      say("  one that lies as the screen does: %p, flags %x, %08lx", no, flags, last_error);
      good = 0;
   }
   if (no)
      drop(no);

   o[0] = primary(DXGI_FORMAT_B8G8R8A8_UNORM, 0, 1, &flags);
   if (!ours) {
      no = resource(D3D10DDIRESOURCE_TEXTURE2D, 64, 64, DXGI_FORMAT_B8G8R8A8_UNORM, D3D10_DDI_BIND_RENDER_TARGET, D3D10_DDI_USAGE_DEFAULT, 0, NULL, 0);
      m.hResource = (DXGI_DDI_HRESOURCE)no->drv;
      if (o[0] || last_error != S_OK || dxgi_funcs.pfnSetDisplayMode(&m) != DXGI_DDI_ERR_UNSUPPORTED || mode) {
         say("  the screen is not ours, and yet: %p, %08lx, %x", o[0], last_error, mode);
         good = 0;
      }
      drop(no);
      drop(all);
      last_error = S_OK;
      return good && !errors;
   }
   for (i = 1; i < N; ++i)
      o[i] = primary(DXGI_FORMAT_B8G8R8A8_UNORM, 0, 1, &flags);
   if (!o[0] || !o[1] || !o[2] || flags) {
      say("  no pictures for the screen: %08lx", last_error);
      return 0;
   }
   m.hResource = (DXGI_DDI_HRESOURCE)o[0]->drv;
   mode = 0;
   for (k = 0; k < ARRAYSIZE(owned) && owned[k].resource != o[0]; ++k)
      ;
   if (dxgi_funcs.pfnSetDisplayMode(&m) != S_OK || k == ARRAYSIZE(owned) || mode != owned[k].allocation) {
      say("  SetDisplayMode asks for %x", mode);
      good = 0;
   }

   /* Everything is done with the first one: a view to draw on it and one to read it, both made once and always bound. */
   t = target(o[0]);
   v = view(o[0]);
   back.picture = v;
   p.hDevice = (DXGI_DDI_HDEVICE)h.pDrvPrivate;
   p.hSurfaceToPresent = (DXGI_DDI_HRESOURCE)o[0]->drv;
   p.pDXGIContext = &p;
   p.Flags.Flip = 1;
   for (i = 0; i < 2 * N; ++i) {
      if (i & 1) {                           /* bound before the turn, and after it only drawn */
         s.target = t;
         s.width = 160;
         s.height = 224;
         set(&s);
         draw(3, 0);
      }
      clear(t, colours[i % N]);
      if (dxgi_funcs.pfnPresent(&p) != S_OK || handed.hDstAllocation || !handed.hSrcAllocation || !handed.hContext) {
         say("  Present: from %x to %x", handed.hSrcAllocation, handed.hDstAllocation);
         good = 0;
      }
      if (i < N) {
         memory[i] = handed.hSrcAllocation;
         good &= !i || memory[i] != memory[i - 1];
      } else if (memory[i - N] != handed.hSrcAllocation) {
         say("  picture %u is %x and not %x", i, handed.hSrcAllocation, memory[i - N]);
         good = 0;
      }
      if (!(i & 1)) {
         set(&back);
         draw(3, 0);
      }
      turn(o, N);
      draw(3, 0);
      flush();
   }
   /* the last three pictures, the oldest first */
   for (i = 0; i < N; ++i)
      if (!has_colour(o[i], want[i])) {
         say("  picture %u has another colour", i);
         good = 0;
      }
   /* what is drawn now touches the oldest one only */
   clear(t, white);
   if (!has_colour(o[0], 0xffffffff) || !has_colour(o[1], want[1]) || !has_colour(o[2], want[2])) {
      say("  drawn into another picture");
      good = 0;
   }
   turn(o, 2);
   if (!has_colour(o[0], want[1]) || !has_colour(o[1], 0xffffffff))
      good = 0;
   unbind();
   drop(o[1]);                               /* views do not live longer than what they show, and the others stay */
   good &= has_colour(o[0], want[1]) && has_colour(o[2], want[2]);
   drop(t);
   drop(v);
   drop(o[0]);
   drop(o[2]);
   return good && !errors && alive();
}

#define THE_SAME alive, texture, buffer, target, depth_view, view, vertex_shader, pixel_shader, geometry_shader, layout, sampler, blend, depth, raster, \
                 query, set, clear, clear_depth, clear_marks, update, draw, draw_indexed, begin, end, answer, copy, map, unmap, flush, window, screen, turned, \
                 newer, picture, blend_first, resolve, convert, quality
const GFX direct = { "driver alone", open, close, THE_SAME };
const GFX direct_new = { "driver alone, 10.1", open_newer, close, THE_SAME };
