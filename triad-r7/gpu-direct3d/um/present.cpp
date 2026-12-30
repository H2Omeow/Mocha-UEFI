/* mochaum.dll: what DXGI asks for windows and shared pictures. In place of Mesa's DxgiFns.cpp. */
#include "DxgiFns.h"
#include "Format.h"
#include "State.h"
#include "mocha_winsys.h"
#include "mocha_trace.h"
#include "util/u_surface.h"

extern "C" void nvc0_blit_turned(struct pipe_context *pipe, const struct pipe_blit_info *info, bool sideways);

/* turn: so many quarters to the left, as Windows counts them for the screen */
static HRESULT copy(struct pipe_context *pipe, struct pipe_resource *dst, unsigned dst_sub, const RECT *to, struct pipe_resource *src,
                    unsigned src_sub, unsigned turn)
{
   struct pipe_blit_info b = {};

   if (!dst || !src || turn > 3)
      return E_INVALIDARG;
   b.src.resource = src;
   b.src.format = src->format;
   b.src.level = src_sub % (src->last_level + 1);
   b.src.box.z = src_sub / (src->last_level + 1);
   b.dst.resource = dst;
   b.dst.format = dst->format;
   b.dst.level = dst_sub % (dst->last_level + 1);
   b.dst.box.z = dst_sub / (dst->last_level + 1);
   b.src.box.width = u_minify(src->width0, b.src.level);
   b.src.box.height = u_minify(src->height0, b.src.level);
   if (to) {
      b.dst.box.x = to->left;
      b.dst.box.y = to->top;
      b.dst.box.width = to->right - to->left;
      b.dst.box.height = to->bottom - to->top;
   } else {
      b.dst.box.width = u_minify(dst->width0, b.dst.level);
      b.dst.box.height = u_minify(dst->height0, b.dst.level);
   }
   b.src.box.depth = b.dst.box.depth = 1;
   b.mask = PIPE_MASK_RGBA;
   b.filter = b.src.box.width == (turn & 1 ? b.dst.box.height : b.dst.box.width) &&
              b.src.box.height == (turn & 1 ? b.dst.box.width : b.dst.box.height) ? PIPE_TEX_FILTER_NEAREST : PIPE_TEX_FILTER_LINEAR;
   if (!turn) {
      pipe->blit(pipe, &b);
      return S_OK;
   }
   if (turn != 3) {                          /* the right side of the picture comes first */
      b.src.box.x = b.src.box.width;
      b.src.box.width = -b.src.box.width;
   }
   if (turn != 1) {                          /* its lower side */
      b.src.box.y = b.src.box.height;
      b.src.box.height = -b.src.box.height;
   }
   nvc0_blit_turned(pipe, &b, turn & 1);
   return S_OK;
}

/* The kernel driver copies the picture to the window: which memory that is, and which part of it can be seen, only the graphics
 * kernel knows when it is the picture's turn. Version 1 of it copies nothing; then we do, and hand on what comes back. */
HRESULT APIENTRY _Present(DXGI_DDI_ARG_PRESENT *p)
{
   Device *device = CastDevice(p->hDevice);
   Resource *src = CastResource(p->hSurfaceToPresent), *dst = CastResource(p->hDstResource);
   DXGIDDICB_PRESENT cb = {};
   bool ours = !mocha_screen_kernel_presents(device->screen);
   HRESULT hr = S_OK;

   if (dst && ours)
      hr = copy(device->pipe, dst->resource, p->DstSubResourceIndex, NULL, src->resource, p->SrcSubResourceIndex, 0);
   else if (p->SrcSubResourceIndex || p->DstSubResourceIndex)   /* it knows only the first */
      hr = DXGI_DDI_ERR_UNSUPPORTED;
   device->pipe->flush(device->pipe, NULL, 0);
   if (FAILED(hr))
      return hr;
   cb.hSrcAllocation = mocha_resource_allocation(src->resource);
   cb.hDstAllocation = dst ? mocha_resource_allocation(dst->resource) : 0;
   cb.pDXGIContext = p->pDXGIContext;
   cb.hContext = mocha_screen_context(device->screen);
   hr = device->pDXGIBaseCallbacks->pfnPresentCb(device->hDevice, &cb);
   TRACE("Present %ux%u to %ux%u, copied by %s, flags %x, interval %d: %lx", src->resource->width0, src->resource->height0,
         dst ? dst->resource->width0 : 0, dst ? dst->resource->height0 : 0, ours ? "us" : "the kernel driver", p->Flags.Value, p->FlipInterval, hr);
   return hr;
}

/* On a turned screen the source is a picture that a program drew upright, and the target lies as the screen itself does. */
HRESULT APIENTRY _Blt(DXGI_DDI_ARG_BLT *p)
{
   Device *device = CastDevice(p->hDevice);
   RECT to = { (LONG)p->DstLeft, (LONG)p->DstTop, (LONG)p->DstRight, (LONG)p->DstBottom };
   HRESULT hr = copy(device->pipe, CastPipeResource(p->hDstResource), p->DstSubresource, &to, CastPipeResource(p->hSrcResource), p->SrcSubresource,
                     p->Rotate > DXGI_DDI_MODE_ROTATION_IDENTITY ? p->Rotate - DXGI_DDI_MODE_ROTATION_IDENTITY : 0);

   if (p->Flags.Present)
      device->pipe->flush(device->pipe, NULL, 0);
   TRACE("Blt to %ld,%ld,%ld,%ld, flags %x, rotation %d: %lx", to.left, to.top, to.right, to.bottom, p->Flags.Value, p->Rotate, hr);
   return hr;
}

HRESULT APIENTRY _GetGammaCaps(DXGI_DDI_ARG_GET_GAMMA_CONTROL_CAPS *p)
{
   DXGI_GAMMA_CONTROL_CAPABILITIES *caps = p->pGammaCapabilities;
   UINT i;

   memset(caps, 0, sizeof(*caps));
   caps->MaxConvertedValue = 1.0f;
   caps->NumGammaControlPoints = 17;
   for (i = 0; i < 17; ++i)
      caps->ControlPointPositions[i] = i / 16.0f;
   return S_OK;
}

/* The runtime wants this picture on the screen before it changes the pictures there one after the other. */
HRESULT APIENTRY _SetDisplayMode(DXGI_DDI_ARG_SETDISPLAYMODE *p)
{
   Device *device = CastDevice(p->hDevice);
   struct pipe_resource *picture = CastPipeResource(p->hResource);
   D3DDDICB_SETDISPLAYMODE cb = {};
   HRESULT hr = DXGI_DDI_ERR_UNSUPPORTED;

   if (mocha_screen_has_desktop(device->screen) && picture && !p->SubResourceIndex) {
      device->pipe->flush(device->pipe, NULL, 0);
      cb.hPrimaryAllocation = mocha_resource_allocation(picture);
      hr = device->KTCallbacks.pfnSetDisplayModeCb(device->hDevice, &cb);
   }
   TRACE("SetDisplayMode %ux%u: %lx", picture ? picture->width0 : 0, picture ? picture->height0 : 0, hr);
   return hr;
}

HRESULT APIENTRY _SetResourcePriority(DXGI_DDI_ARG_SETRESOURCEPRIORITY *p) { return S_OK; }

HRESULT APIENTRY _QueryResourceResidency(DXGI_DDI_ARG_QUERYRESOURCERESIDENCY *p)
{
   SIZE_T i;

   for (i = 0; i < p->Resources; ++i)
      p->pStatus[i] = DXGI_DDI_RESIDENCY_FULLY_RESIDENT;
   return S_OK;
}

/* Every resource gets the picture of the next one, and the last one that of the first. The runtime does the same with its names of
 * the memory in the graphics kernel, so the memory belongs to the resource that has the picture now. What is bound is bound again;
 * other views are renewed when they are used. */
HRESULT APIENTRY _RotateResourceIdentities(DXGI_DDI_ARG_ROTATE_RESOURCE_IDENTITIES *p)
{
   Device *device = CastDevice(p->hDevice);
   struct pipe_resource *first;
   HANDLE owner, next;
   UINT i, last = p->Resources - 1;

   TRACE("RotateResourceIdentities %u", p->Resources);
   if (p->Resources <= 1)
      return S_OK;
   for (i = 0; i <= last; ++i)
      if (!CastPipeResource(p->pResources[i]))
         return E_INVALIDARG;
   first = CastPipeResource(p->pResources[0]);
   owner = mocha_resource_owner(first);
   for (i = 0; i <= last; ++i) {
      struct pipe_resource *now = i < last ? CastPipeResource(p->pResources[i + 1]) : first;

      next = mocha_resource_owner(now);
      CastResource(p->pResources[i])->resource = now;
      mocha_resource_give(now, owner);
      owner = next;
   }
   RenewTargets(device);
   RenewViews(device);
   return S_OK;
}
