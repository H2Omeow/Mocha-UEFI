/* The scenes through our driver file alone: this plays Direct3D for it and hands its wishes to the graphics kernel. */
#include "../um/mocha_winsys.h"
#include <d3dkmthk.h>
#include "gfx.h"

static D3DKMT_HANDLE adapter, device;
static D3D10DDI_HDEVICE h;                   /* the driver's device */
static D3D10DDI_HADAPTER drv_adapter;
static D3D10DDI_DEVICEFUNCS f;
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
   UINT bind;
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
static const DXGI_DDI_BASE_CALLBACKS dxgi_calls = { .pfnPresentCb = cb_present };
static const D3DDDI_ADAPTERCALLBACKS adapter_calls = { cb_query };
static const D3D10DDI_CORELAYER_DEVICECALLBACKS core_calls = { cb_error };
static const D3DDDI_DEVICECALLBACKS calls = {
   .pfnAllocateCb = cb_allocate, .pfnDeallocate2Cb = cb_deallocate, .pfnLock2Cb = cb_lock, .pfnUnlock2Cb = cb_unlock,
   .pfnMakeResidentCb = cb_resident, .pfnMapGpuVirtualAddressCb = cb_map, .pfnFreeGpuVirtualAddressCb = cb_unmap,
   .pfnCreatePagingQueueCb = cb_queue, .pfnDestroyPagingQueueCb = cb_queue_gone, .pfnCreateContextVirtualCb = cb_context,
   .pfnDestroyContextCb = cb_context_gone, .pfnCreateSynchronizationObject2Cb = cb_sync,
   .pfnDestroySynchronizationObjectCb = cb_sync_gone, .pfnWaitForSynchronizationObjectFromCpuCb = cb_wait,
   .pfnSignalSynchronizationObjectFromGpuCb = cb_signal, .pfnSubmitCommandCb = cb_submit,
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

static int open(void)
{
   D3D10DDIARG_OPENADAPTER o = { 0 };
   D3D10DDIARG_CREATEDEVICE c = { 0 };
   D3D10DDIARG_CALCPRIVATEDEVICESIZE s = { 0 };
   D3DKMT_CREATEDEVICE d = { 0 };
   PFND3D10DDI_OPENADAPTER start;
   HRESULT hr;

   lost = errors = 0;
   last_error = S_OK;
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
   o.Interface = D3D10_0_7_DDI_INTERFACE_VERSION;
   o.Version = D3D10_0_7_DDI_BUILD_VERSION << 16;
   o.pAdapterCallbacks = &adapter_calls;
   o.pAdapterFuncs_2 = &af;
   hr = start(&o);
   if (FAILED(hr)) {
      say("  OpenAdapter10_2: %08lx", hr);
      return 0;
   }
   drv_adapter = o.hAdapter;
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
   memset(&f, 0, sizeof(f));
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

static void *view(void *t)
{
   D3D10DDIARG_CREATESHADERRESOURCEVIEW c = { H(D3D10DDI_HRESOURCE, t), ((OBJ *)t)->format, D3D10DDIRESOURCE_TEXTURE2D };
   D3D10DDI_HRTSHADERRESOURCEVIEW rt = { 0 };
   OBJ *o;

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

static void *blend(int on)
{
   D3D10_DDI_BLEND_DESC d = { 0 };
   D3D10DDI_HRTBLENDSTATE rt = { 0 };
   OBJ *o;

   d.BlendEnable[0] = on;
   d.SrcBlend = D3D10_DDI_BLEND_SRC_ALPHA;
   d.DestBlend = D3D10_DDI_BLEND_INV_SRC_ALPHA;
   d.BlendOp = d.BlendOpAlpha = D3D10_DDI_BLEND_OP_ADD;
   d.SrcBlendAlpha = D3D10_DDI_BLEND_ONE;
   d.DestBlendAlpha = D3D10_DDI_BLEND_ZERO;
   d.RenderTargetWriteMask[0] = 15;
   o = object(BLEND, f.pfnCalcPrivateBlendStateSize(h, &d));
   f.pfnCreateBlendState(h, &d, H(D3D10DDI_HBLENDSTATE, o), rt);
   return made("blend state", o);
}

static void *depth(int on)
{
   D3D10_DDI_DEPTH_STENCIL_DESC d = { on, on ? D3D10_DDI_DEPTH_WRITE_MASK_ALL : D3D10_DDI_DEPTH_WRITE_MASK_ZERO, D3D10_DDI_COMPARISON_LESS };
   D3D10DDI_HRTDEPTHSTENCILSTATE rt = { 0 };
   OBJ *o;

   d.FrontFace.StencilFailOp = d.FrontFace.StencilDepthFailOp = d.FrontFace.StencilPassOp = D3D10_DDI_STENCIL_OP_KEEP;
   d.FrontFace.StencilFunc = D3D10_DDI_COMPARISON_ALWAYS;
   d.BackFace = d.FrontFace;
   o = object(DEPTH, f.pfnCalcPrivateDepthStencilStateSize(h, &d));
   f.pfnCreateDepthStencilState(h, &d, H(D3D10DDI_HDEPTHSTENCILSTATE, o), rt);
   return made("depth state", o);
}

static void *raster(void)
{
   D3D10_DDI_RASTERIZER_DESC d = { D3D10_DDI_FILL_SOLID, D3D10_DDI_CULL_NONE, FALSE, 0, 0, 0, TRUE };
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
   D3D10DDI_HRENDERTARGETVIEW t = H(D3D10DDI_HRENDERTARGETVIEW, s->target);
   D3D10DDI_HRESOURCE constants = H(D3D10DDI_HRESOURCE, s->constants), vertices = H(D3D10DDI_HRESOURCE, s->vertices);
   D3D10DDI_HSHADERRESOURCEVIEW picture = H(D3D10DDI_HSHADERRESOURCEVIEW, s->picture), none = { 0 };
   D3D10DDI_HSAMPLER smp = H(D3D10DDI_HSAMPLER, s->sampler);
   UINT zero = 0;

   f.pfnPsSetShaderResources(h, !s->slot, 1, &none);
   f.pfnPsSetShaderResources(h, s->slot, 1, &picture);
   f.pfnSetRenderTargets(h, &t, 1, 0, H(D3D10DDI_HDEPTHSTENCILVIEW, s->depth_view));
   f.pfnSetViewports(h, 1, 0, &v);
   f.pfnSetRasterizerState(h, H(D3D10DDI_HRASTERIZERSTATE, s->raster));
   f.pfnSetBlendState(h, H(D3D10DDI_HBLENDSTATE, s->blend), factor, ~0u);
   f.pfnSetDepthStencilState(h, H(D3D10DDI_HDEPTHSTENCILSTATE, s->depth), 0);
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

const GFX direct = { "driver alone", open, close, alive, texture, buffer, target, depth_view, view, vertex_shader, pixel_shader,
                     geometry_shader, layout, sampler, blend, depth, raster, query, set, clear, clear_depth, update, draw, draw_indexed, begin,
                     end, answer, copy, map, unmap, flush, window };
