/* Which sizes there are. Windows asks with a "video present network" (VidPN): one source (the desktop), one target (the panel), and
 * the path between them. The panel has one mode, its own. The sizes are modes of the source, and the path enlarges the smaller
 * ones, as the display controller really does it. From ../../display-modes-3/km/vidpn.c, which works on the tablet; new are the
 * frequencies. The picture may be turned, too: the panel knows nothing of it, the pictures are drawn that way (present.c). */
#include "screen.h"

typedef const DXGK_VIDPN_INTERFACE *VIDPN;
typedef const DXGK_VIDPNTOPOLOGY_INTERFACE *TOPOLOGY;
typedef const DXGK_VIDPNSOURCEMODESET_INTERFACE *SOURCES;
typedef const DXGK_VIDPNTARGETMODESET_INTERFACE *TARGETS;

BOOLEAN MgpOffered(ULONG mode)
{
	return mode < MODES;
}

static ULONG ModeOf(const D3DKMDT_2DREGION *size)
{
	ULONG i;

	for (i = 0; i < MODES; ++i)
		if (size->cx == MgpModes[i].W && size->cy == MgpModes[i].H)
			break;
	return i;
}

/* All sizes have the panel's shape, so "stretched" and "as large as the shape allows" are the same. */
static BOOLEAN Enlarges(D3DKMDT_VIDPN_PRESENT_PATH_SCALING scaling)
{
	return scaling == D3DKMDT_VPPS_STRETCHED || scaling == D3DKMDT_VPPS_ASPECTRATIOCENTEREDMAX;
}

/* ------------------------------------------------------------------ the three lists */

/* scaling: what the path has been set to, if it has been set */
static NTSTATUS AddSources(SOURCES i, D3DKMDT_HVIDPNSOURCEMODESET set, D3DKMDT_VIDPN_PRESENT_PATH_SCALING scaling)
{
	D3DKMDT_VIDPN_SOURCE_MODE *mode;
	NTSTATUS status = STATUS_SUCCESS;
	ULONG n;

	for (n = 0; n < MODES; ++n) {
		if (!MgpOffered(n) || (n ? scaling == D3DKMDT_VPPS_IDENTITY : Enlarges(scaling)))
			continue;
		status = i->pfnCreateNewModeInfo(set, &mode);
		if (!NT_SUCCESS(status))
			return status;
		mode->Type = D3DKMDT_RMT_GRAPHICS;
		mode->Format.Graphics.PrimSurfSize.cx = MgpModes[n].W;
		mode->Format.Graphics.PrimSurfSize.cy = MgpModes[n].H;
		mode->Format.Graphics.VisibleRegionSize = mode->Format.Graphics.PrimSurfSize;
		mode->Format.Graphics.Stride = MgpModes[n].W * 4;
		mode->Format.Graphics.PixelFormat = D3DDDIFMT_A8R8G8B8;
		mode->Format.Graphics.ColorBasis = D3DKMDT_CB_SCRGB;
		mode->Format.Graphics.PixelValueAccessMode = D3DKMDT_PVAM_DIRECT;
		status = i->pfnAddMode(set, mode);
		if (!NT_SUCCESS(status)) {
			i->pfnReleaseModeInfo(set, mode);
			if (status != STATUS_GRAPHICS_MODE_ALREADY_IN_MODESET)
				return status;
		}
	}
	return STATUS_SUCCESS;
}

static VOID Signal(D3DKMDT_VIDEO_SIGNAL_INFO *signal)
{
	signal->VideoStandard = D3DKMDT_VSS_OTHER;
	signal->TotalSize.cx = PANEL_W;
	signal->TotalSize.cy = PANEL_H;
	signal->ActiveSize = signal->TotalSize;
	/* The same as in the EDID. What the panel really does is a little beside it; the graphics kernel measures that itself. */
	signal->TotalSize.cx += PANEL_H_BLANK;
	signal->TotalSize.cy += PANEL_V_BLANK;
	signal->VSyncFreq.Numerator = PANEL_HZ;
	signal->VSyncFreq.Denominator = 1;
	signal->HSyncFreq.Numerator = PANEL_HZ * signal->TotalSize.cy;
	signal->HSyncFreq.Denominator = 1;
	signal->PixelRate = (SIZE_T)PANEL_HZ * signal->TotalSize.cx * signal->TotalSize.cy;
	signal->ScanLineOrdering = D3DDDI_VSSLO_PROGRESSIVE;
}

static NTSTATUS AddTarget(TARGETS i, D3DKMDT_HVIDPNTARGETMODESET set)
{
	D3DKMDT_VIDPN_TARGET_MODE *mode;
	NTSTATUS status = i->pfnCreateNewModeInfo(set, &mode);

	if (!NT_SUCCESS(status))
		return status;
	Signal(&mode->VideoSignalInfo);
	mode->Preference = D3DKMDT_MP_PREFERRED;
	status = i->pfnAddMode(set, mode);
	if (!NT_SUCCESS(status))
		i->pfnReleaseModeInfo(set, mode);
	return status;
}

/* What the "monitor" can do: the one mode of the EDID, word for word as the target has it. */
NTSTATUS APIENTRY MgpRecommendMonitorModes(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_RECOMMENDMONITORMODES_CONST p)
{
	const DXGK_MONITORSOURCEMODESET_INTERFACE *i = p->pMonitorSourceModeSetInterface;
	D3DKMDT_MONITOR_SOURCE_MODE *mode;
	NTSTATUS status = i->pfnCreateNewModeInfo(p->hMonitorSourceModeSet, &mode);

	if (!NT_SUCCESS(status))
		return status;
	Signal(&mode->VideoSignalInfo);
	mode->ColorBasis = D3DKMDT_CB_SRGB;
	mode->ColorCoeffDynamicRanges.FirstChannel = 8;
	mode->ColorCoeffDynamicRanges.SecondChannel = 8;
	mode->ColorCoeffDynamicRanges.ThirdChannel = 8;
	mode->ColorCoeffDynamicRanges.FourthChannel = 8;
	mode->Origin = D3DKMDT_MCO_DRIVER;
	mode->Preference = D3DKMDT_MP_PREFERRED;
	status = i->pfnAddMode(p->hMonitorSourceModeSet, mode);
	if (!NT_SUCCESS(status))
		i->pfnReleaseModeInfo(p->hMonitorSourceModeSet, mode);
	MgpNote(H_MONITOR_MODES, (ULONG)status, 0);
	return status == STATUS_GRAPHICS_MODE_ALREADY_IN_MODESET ? STATUS_SUCCESS : status;
}

/* ------------------------------------------------------------------ what goes together */

typedef struct _ENDS {				/* what a path's ends have been set to */
	ULONG Source;				/* the size */
	BOOLEAN SourceSet, TargetSet;
} ENDS;

static NTSTATUS LookAtEnds(VIDPN v, D3DKMDT_HVIDPN vidpn, const D3DKMDT_VIDPN_PRESENT_PATH *path, ENDS *ends)
{
	D3DKMDT_HVIDPNSOURCEMODESET sources;
	D3DKMDT_HVIDPNTARGETMODESET targets;
	const D3DKMDT_VIDPN_SOURCE_MODE *source = NULL;
	const D3DKMDT_VIDPN_TARGET_MODE *target = NULL;
	SOURCES si;
	TARGETS ti;
	NTSTATUS status;

	ends->Source = 0;
	ends->SourceSet = ends->TargetSet = FALSE;
	status = v->pfnAcquireSourceModeSet(vidpn, path->VidPnSourceId, &sources, &si);
	if (!NT_SUCCESS(status))
		return status;
	status = si->pfnAcquirePinnedModeInfo(sources, &source);
	if (NT_SUCCESS(status) && source) {	/* "not pinned" is no error, there is just no mode */
		ends->Source = ModeOf(&source->Format.Graphics.PrimSurfSize);
		ends->SourceSet = TRUE;
		si->pfnReleaseModeInfo(sources, source);
	}
	v->pfnReleaseSourceModeSet(vidpn, sources);
	if (!NT_SUCCESS(status))
		return status;
	status = v->pfnAcquireTargetModeSet(vidpn, path->VidPnTargetId, &targets, &ti);
	if (!NT_SUCCESS(status))
		return status;
	status = ti->pfnAcquirePinnedModeInfo(targets, &target);
	if (NT_SUCCESS(status) && target) {
		ends->TargetSet = TRUE;
		ti->pfnReleaseModeInfo(targets, target);
	}
	v->pfnReleaseTargetModeSet(vidpn, targets);
	return status;
}

static NTSTATUS NewSources(VIDPN v, D3DKMDT_HVIDPN vidpn, D3DDDI_VIDEO_PRESENT_SOURCE_ID id,
			   D3DKMDT_VIDPN_PRESENT_PATH_SCALING scaling)
{
	D3DKMDT_HVIDPNSOURCEMODESET set;
	SOURCES i;
	NTSTATUS status = v->pfnCreateNewSourceModeSet(vidpn, id, &set, &i);

	if (!NT_SUCCESS(status))
		return status;
	status = AddSources(i, set, scaling);
	if (NT_SUCCESS(status))
		status = v->pfnAssignSourceModeSet(vidpn, id, set);
	if (!NT_SUCCESS(status))
		v->pfnReleaseSourceModeSet(vidpn, set);
	return status;
}

static NTSTATUS NewTargets(VIDPN v, D3DKMDT_HVIDPN vidpn, D3DDDI_VIDEO_PRESENT_TARGET_ID id)
{
	D3DKMDT_HVIDPNTARGETMODESET set;
	TARGETS i;
	NTSTATUS status = v->pfnCreateNewTargetModeSet(vidpn, id, &set, &i);

	if (!NT_SUCCESS(status))
		return status;
	status = AddTarget(i, set);
	if (NT_SUCCESS(status))
		status = v->pfnAssignTargetModeSet(vidpn, id, set);
	if (!NT_SUCCESS(status))
		v->pfnReleaseTargetModeSet(vidpn, set);
	return status;
}

/* Fills in what still fits, everywhere but at the pivot, which Windows is just turning over. */
static NTSTATUS Complete(const DXGKARG_ENUMVIDPNCOFUNCMODALITY *p, VIDPN v, TOPOLOGY t, D3DKMDT_HVIDPNTOPOLOGY topology,
			 const D3DKMDT_VIDPN_PRESENT_PATH *path)
{
	const BOOLEAN source = p->EnumPivotType == D3DKMDT_EPT_VIDPNSOURCE && p->EnumPivot.VidPnSourceId == path->VidPnSourceId;
	const BOOLEAN target = p->EnumPivotType == D3DKMDT_EPT_VIDPNTARGET && p->EnumPivot.VidPnTargetId == path->VidPnTargetId;
	const BOOLEAN both = p->EnumPivot.VidPnSourceId == path->VidPnSourceId && p->EnumPivot.VidPnTargetId == path->VidPnTargetId;
	const BOOLEAN scaling = p->EnumPivotType == D3DKMDT_EPT_SCALING && both;
	const BOOLEAN rotation = p->EnumPivotType == D3DKMDT_EPT_ROTATION && both;
	D3DKMDT_VIDPN_PRESENT_PATH changed = *path;
	D3DKMDT_VIDPN_PRESENT_PATH_TRANSFORMATION *c = &changed.ContentTransformation;
	BOOLEAN change = FALSE;
	NTSTATUS status;
	ENDS ends;

	status = LookAtEnds(v, p->hConstrainingVidPn, path, &ends);
	if (NT_SUCCESS(status) && !source && !ends.SourceSet)
		status = NewSources(v, p->hConstrainingVidPn, path->VidPnSourceId, c->Scaling);
	if (NT_SUCCESS(status) && !target && !ends.TargetSet)
		status = NewTargets(v, p->hConstrainingVidPn, path->VidPnTargetId);
	if (!NT_SUCCESS(status))
		return status;

	if (!scaling && c->Scaling == D3DKMDT_VPPS_UNPINNED) {
		RtlZeroMemory(&c->ScalingSupport, sizeof(c->ScalingSupport));
		c->ScalingSupport.Identity = !ends.SourceSet || !ends.Source;
		c->ScalingSupport.Stretched = !ends.SourceSet || ends.Source;
		c->ScalingSupport.AspectRatioCenteredMax = c->ScalingSupport.Stretched;
		change = TRUE;
	}
	if (!rotation && c->Rotation == D3DKMDT_VPPR_UNPINNED) {
		RtlZeroMemory(&c->RotationSupport, sizeof(c->RotationSupport));
		c->RotationSupport.Identity = 1;
		c->RotationSupport.Rotate90 = 1;
		c->RotationSupport.Rotate180 = 1;
		c->RotationSupport.Rotate270 = 1;
		c->RotationSupport.Offset0 = 1;
		change = TRUE;
	}
	return change ? t->pfnUpdatePathSupportInfo(topology, &changed) : STATUS_SUCCESS;
}

static NTSTATUS Network(ADAPTER *s, D3DKMDT_HVIDPN vidpn, VIDPN *v, TOPOLOGY *t, D3DKMDT_HVIDPNTOPOLOGY *topology)
{
	NTSTATUS status = s->Dxgk.DxgkCbQueryVidPnInterface(vidpn, DXGK_VIDPN_INTERFACE_VERSION_V1, v);

	return NT_SUCCESS(status) ? (*v)->pfnGetTopology(vidpn, topology, t) : status;
}

static NTSTATUS Together(ADAPTER *a, const DXGKARG_ENUMVIDPNCOFUNCMODALITY *p)
{
	const D3DKMDT_VIDPN_PRESENT_PATH *path, *next;
	D3DKMDT_HVIDPNTOPOLOGY topology;
	NTSTATUS status, more;
	TOPOLOGY t;
	VIDPN v;

	status = Network(a, p->hConstrainingVidPn, &v, &t, &topology);
	if (!NT_SUCCESS(status))
		return status;
	more = t->pfnAcquireFirstPathInfo(topology, &path);
	if (more == STATUS_GRAPHICS_DATASET_IS_EMPTY)
		return STATUS_SUCCESS;
	while (NT_SUCCESS(more) && more != STATUS_GRAPHICS_NO_MORE_ELEMENTS_IN_DATASET) {
		status = Complete(p, v, t, topology, path);
		next = NULL;
		more = NT_SUCCESS(status) ? t->pfnAcquireNextPathInfo(topology, path, &next)
					  : STATUS_GRAPHICS_NO_MORE_ELEMENTS_IN_DATASET;
		t->pfnReleasePathInfo(topology, path);
		path = next;
	}
	return NT_SUCCESS(more) ? status : more;
}

NTSTATUS APIENTRY MgpEnumCofuncModality(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_ENUMVIDPNCOFUNCMODALITY_CONST p)
{
	NTSTATUS status = Together((ADAPTER *)context, p);

	MgpNote(H_ENUM, p->EnumPivotType, (ULONG)status);
	return status;
}

NTSTATUS APIENTRY MgpIsSupportedVidPn(IN_CONST_HANDLE context, INOUT_PDXGKARG_ISSUPPORTEDVIDPN p)
{
	D3DKMDT_HVIDPNTOPOLOGY topology;
	SIZE_T paths = 0;
	NTSTATUS status;
	TOPOLOGY t;
	VIDPN v;

	p->IsVidPnSupported = TRUE;			/* nothing on the screen is always possible */
	if (!p->hDesiredVidPn)
		return STATUS_SUCCESS;
	p->IsVidPnSupported = FALSE;
	status = Network((ADAPTER *)context, p->hDesiredVidPn, &v, &t, &topology);
	if (NT_SUCCESS(status))
		status = t->pfnGetNumPathsFromSource(topology, 0, &paths);
	if (NT_SUCCESS(status))
		p->IsVidPnSupported = paths <= 1;
	MgpNote(H_SUPPORTED, p->IsVidPnSupported | (ULONG)paths << 8, (ULONG)status);
	return status;
}

NTSTATUS APIENTRY MgpRecommendFunctionalVidPn(IN_CONST_HANDLE context,
					      IN_CONST_PDXGKARG_RECOMMENDFUNCTIONALVIDPN_CONST arguments)
{
	return STATUS_GRAPHICS_NO_RECOMMENDED_FUNCTIONAL_VIDPN;
}

NTSTATUS APIENTRY MgpQueryHwCapability(IN_CONST_HANDLE context, INOUT_PDXGKARG_QUERYVIDPNHWCAPABILITY p)
{
	RtlZeroMemory(&p->VidPnHWCaps, sizeof(p->VidPnHWCaps));
	p->VidPnHWCaps.DriverRotation = 1;		/* not by the panel */
	return STATUS_SUCCESS;
}

/* ------------------------------------------------------------------ the change itself */

static NTSTATUS CheckPath(const D3DKMDT_VIDPN_PRESENT_PATH *path, ULONG *turn)
{
	const D3DKMDT_VIDPN_PRESENT_PATH_TRANSFORMATION *t = &path->ContentTransformation;

	if (path->VidPnSourceId)
		return STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_SOURCE;
	if (path->VidPnTargetId != CHILD_ID)
		return STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_TARGET;
	if (path->GammaRamp.Type != D3DDDI_GAMMARAMP_DEFAULT && path->GammaRamp.Type != D3DDDI_GAMMARAMP_UNINITIALIZED)
		return STATUS_GRAPHICS_GAMMA_RAMP_NOT_SUPPORTED;
	if (t->Scaling != D3DKMDT_VPPS_IDENTITY && !Enlarges(t->Scaling) && t->Scaling != D3DKMDT_VPPS_NOTSPECIFIED &&
	    t->Scaling != D3DKMDT_VPPS_UNINITIALIZED)
		return STATUS_GRAPHICS_VIDPN_MODALITY_NOT_SUPPORTED;
	switch (t->Rotation) {
	case D3DKMDT_VPPR_UNINITIALIZED:
	case D3DKMDT_VPPR_NOTSPECIFIED:
	case D3DKMDT_VPPR_IDENTITY:
		*turn = 0;
		break;
	case D3DKMDT_VPPR_ROTATE90:
	case D3DKMDT_VPPR_ROTATE180:
	case D3DKMDT_VPPR_ROTATE270:
		*turn = t->Rotation - D3DKMDT_VPPR_IDENTITY;
		break;
	default:
		return STATUS_GRAPHICS_VIDPN_MODALITY_NOT_SUPPORTED;
	}
	if (path->VidPnTargetColorBasis != D3DKMDT_CB_SCRGB && path->VidPnTargetColorBasis != D3DKMDT_CB_UNINITIALIZED)
		return STATUS_GRAPHICS_INVALID_COLORBASIS;
	return STATUS_SUCCESS;
}

/* What the network that is to be shown says. mode: MODES if there is to be no picture */
static NTSTATUS ReadCommit(ADAPTER *s, const DXGKARG_COMMITVIDPN *p, ULONG *mode, ULONG *turn)
{
	const D3DKMDT_VIDPN_SOURCE_MODE *source = NULL;
	const D3DKMDT_VIDPN_PRESENT_PATH *path;
	const D3DKMDT_GRAPHICS_RENDERING_FORMAT *g;
	D3DKMDT_HVIDPNSOURCEMODESET sources;
	D3DDDI_VIDEO_PRESENT_TARGET_ID target;
	D3DKMDT_HVIDPNTOPOLOGY topology;
	SIZE_T paths = 0;
	NTSTATUS status;
	TOPOLOGY t;
	SOURCES si;
	VIDPN v;

	*mode = MODES;
	*turn = 0;
	status = Network(s, p->hFunctionalVidPn, &v, &t, &topology);
	if (NT_SUCCESS(status))
		status = t->pfnGetNumPaths(topology, &paths);
	if (!NT_SUCCESS(status) || !paths)
		return status;
	status = v->pfnAcquireSourceModeSet(p->hFunctionalVidPn, p->AffectedVidPnSourceId, &sources, &si);
	if (!NT_SUCCESS(status))
		return status;
	status = si->pfnAcquirePinnedModeInfo(sources, &source);
	if (NT_SUCCESS(status) && source) {
		g = &source->Format.Graphics;
		*mode = ModeOf(&g->PrimSurfSize);
		if (source->Type != D3DKMDT_RMT_GRAPHICS || !MgpOffered(*mode) || g->VisibleRegionSize.cx != g->PrimSurfSize.cx ||
		    g->VisibleRegionSize.cy != g->PrimSurfSize.cy)
			status = STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_SOURCE_MODE;
		else if (g->PixelFormat != D3DDDIFMT_A8R8G8B8 && g->PixelFormat != D3DDDIFMT_X8R8G8B8)
			status = STATUS_GRAPHICS_INVALID_PIXELFORMAT;
		si->pfnReleaseModeInfo(sources, source);
	}
	v->pfnReleaseSourceModeSet(p->hFunctionalVidPn, sources);
	if (!NT_SUCCESS(status) || !source)
		return status;
	status = t->pfnEnumPathTargetsFromSource(topology, p->AffectedVidPnSourceId, 0, &target);
	if (NT_SUCCESS(status))
		status = t->pfnAcquirePathInfo(topology, p->AffectedVidPnSourceId, target, &path);
	if (!NT_SUCCESS(status))
		return status;
	status = CheckPath(path, turn);
	t->pfnReleasePathInfo(topology, path);
	return status;
}

NTSTATUS APIENTRY MgpCommitVidPn(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_COMMITVIDPN_CONST p)
{
	ADAPTER *a = (ADAPTER *)context;
	ULONG mode, turn;
	NTSTATUS status;

	if (p->Flags.PathPoweredOff) {			/* told once more when the panel is switched on */
		MgpNote(H_COMMIT, 0xff | *(const UINT *)&p->Flags << 16, 0);
		return STATUS_SUCCESS;
	}
	if (p->AffectedVidPnSourceId)
		return STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_SOURCE;
	status = ReadCommit(a, p, &mode, &turn);
	if (NT_SUCCESS(status))
		status = MgpScreenMode(a, mode, turn);
	MgpNote(H_COMMIT, mode | turn << 8 | *(const UINT *)&p->Flags << 16, (ULONG)status);
	return status;
}

NTSTATUS APIENTRY MgpUpdatePath(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_UPDATEACTIVEVIDPNPRESENTPATH_CONST p)
{
	const SCREEN *s = ((ADAPTER *)context)->Screen;
	ULONG turn = s ? s->Turn : 0;			/* stays if the path does not say */
	NTSTATUS status = CheckPath(&p->VidPnPresentPathInfo, &turn);

	if (NT_SUCCESS(status))
		MgpScreenTurn((ADAPTER *)context, turn);
	MgpNote(H_PATH, turn, (ULONG)status);
	return status;
}

NTSTATUS APIENTRY MgpSetVisibility(IN_CONST_HANDLE context, IN_CONST_PDXGKARG_SETVIDPNSOURCEVISIBILITY p)
{
	if (p->VidPnSourceId && p->VidPnSourceId != D3DDDI_ID_ALL)
		return STATUS_INVALID_PARAMETER;
	MgpNote(H_VISIBLE, p->Visible != 0, 0);
	MgpScreenVisible((ADAPTER *)context, p->Visible != 0);
	return STATUS_SUCCESS;
}
