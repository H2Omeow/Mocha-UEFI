"""Where the fields of Windows' structures lie, asked from the compiler and the kit's own headers: nothing here is typed off."""
import re
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import build                                                    # noqa: E402

STRUCTS = {
    'DRIVER_OBJECT': 'DeviceObject Flags DriverName DriverExtension DriverUnload',
    'UNICODE_STRING': 'Length MaximumLength Buffer',
    'OBJECT_ATTRIBUTES': 'Length RootDirectory ObjectName Attributes',
    'KEVENT': '', 'KGUARDED_MUTEX': '',
    'KEY_VALUE_PARTIAL_INFORMATION': 'TitleIndex Type DataLength Data',
    'DXGK_DISPLAY_INFORMATION': 'Width Height Pitch ColorFormat PhysicAddress TargetId AcpiId',
    'DXGK_START_INFO': '', 'DXGK_DEVICE_INFO': '',
    'DXGK_CHILD_DESCRIPTOR': 'ChildDeviceType ChildCapabilities AcpiUid ChildUid',
    'DXGK_CHILD_STATUS': 'Type ChildUid HotPlug.Connected',
    'DXGK_DEVICE_DESCRIPTOR': 'DescriptorOffset DescriptorLength DescriptorBuffer',
    'DXGKARG_QUERYADAPTERINFO': 'Type pInputData InputDataSize pOutputData OutputDataSize Flags',
    'DXGK_DRIVERCAPS': 'HighestAcceptableAddress WDDMVersion SupportNonVGA SupportSmoothRotation MaxPointerWidth MaxPointerHeight PointerCaps',
    'DXGKARG_ISSUPPORTEDVIDPN': 'hDesiredVidPn IsVidPnSupported',
    'DXGKARG_RECOMMENDFUNCTIONALVIDPN': 'hRecommendedFunctionalVidPn',
    'DXGKARG_ENUMVIDPNCOFUNCMODALITY': 'hConstrainingVidPn EnumPivotType EnumPivot.VidPnSourceId EnumPivot.VidPnTargetId',
    'DXGKARG_RECOMMENDMONITORMODES': 'VideoPresentTargetId hMonitorSourceModeSet pMonitorSourceModeSetInterface',
    'DXGKARG_COMMITVIDPN': 'hFunctionalVidPn AffectedVidPnSourceId MonitorConnectivityChecks hPrimaryAllocation Flags',
    'DXGKARG_UPDATEACTIVEVIDPNPRESENTPATH': 'VidPnPresentPathInfo',
    'DXGKARG_SETVIDPNSOURCEVISIBILITY': 'VidPnSourceId Visible',
    'DXGKARG_QUERYVIDPNHWCAPABILITY': 'hFunctionalVidPn SourceId TargetId VidPnHWCaps',
    'DXGKARG_PRESENT_DISPLAYONLY': 'VidPnSourceId pSource BytesPerPixel Pitch Flags NumMoves pMoves NumDirtyRects pDirtyRect '
                                   'pfnPresentDisplayOnlyProgress',
    'D3DKMT_MOVE_RECT': 'SourcePoint DestRect',
    'DXGKARG_SETPOINTERPOSITION': 'VidPnSourceId X Y Flags', 'DXGKARG_SETPOINTERSHAPE': '', 'DXGKARG_ESCAPE': '',
    'QUERY_INTERFACE': 'InterfaceType Size Version Interface InterfaceSpecificData',
    'DXGKARG_SYSTEM_DISPLAY_ENABLE_FLAGS': '',
    'D3DKMDT_VIDPN_PRESENT_PATH': 'VidPnSourceId VidPnTargetId ImportanceOrdinal ContentTransformation.Scaling '
                                  'ContentTransformation.ScalingSupport ContentTransformation.Rotation '
                                  'ContentTransformation.RotationSupport VidPnTargetColorBasis VidPnTargetColorCoeffDynamicRanges '
                                  'Content CopyProtection GammaRamp.Type GammaRamp.DataSize GammaRamp.Data',
    'D3DKMDT_VIDPN_SOURCE_MODE': 'Id Type Format.Graphics.PrimSurfSize Format.Graphics.VisibleRegionSize Format.Graphics.Stride '
                                 'Format.Graphics.PixelFormat Format.Graphics.ColorBasis Format.Graphics.PixelValueAccessMode',
    'D3DKMDT_VIDPN_TARGET_MODE': 'Id VideoSignalInfo WireFormatAndPreference',
    'D3DKMDT_MONITOR_SOURCE_MODE': 'Id VideoSignalInfo ColorBasis ColorCoeffDynamicRanges Origin Preference',
    'D3DKMDT_VIDEO_SIGNAL_INFO': 'VideoStandard TotalSize ActiveSize VSyncFreq HSyncFreq PixelRate ScanLineOrdering',
}
TABLES = ['DXGKRNL_INTERFACE', 'KMDDOD_INITIALIZATION_DATA', 'DXGK_VIDPN_INTERFACE', 'DXGK_VIDPNTOPOLOGY_INTERFACE',
          'DXGK_VIDPNSOURCEMODESET_INTERFACE', 'DXGK_VIDPNTARGETMODESET_INTERFACE', 'DXGK_MONITORSOURCEMODESET_INTERFACE']
VALUES = '''STATUS_GRAPHICS_MODE_NOT_PINNED STATUS_GRAPHICS_DATASET_IS_EMPTY STATUS_GRAPHICS_NO_MORE_ELEMENTS_IN_DATASET
STATUS_GRAPHICS_MODE_ALREADY_IN_MODESET STATUS_GRAPHICS_CHILD_DESCRIPTOR_NOT_SUPPORTED STATUS_GRAPHICS_NO_RECOMMENDED_FUNCTIONAL_VIDPN
STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_SOURCE_MODE STATUS_GRAPHICS_INVALID_DISPLAY_ADAPTER STATUS_GRAPHICS_VIDPN_MODALITY_NOT_SUPPORTED
STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_SOURCE STATUS_GRAPHICS_INVALID_VIDEO_PRESENT_TARGET STATUS_GRAPHICS_INVALID_PIXELFORMAT
STATUS_GRAPHICS_GAMMA_RAMP_NOT_SUPPORTED STATUS_GRAPHICS_INVALID_COLORBASIS
STATUS_DRIVER_BLOCKED STATUS_IO_TIMEOUT STATUS_NOT_SUPPORTED STATUS_NOT_IMPLEMENTED STATUS_UNSUCCESSFUL STATUS_INVALID_PARAMETER
STATUS_DEVICE_POWERED_OFF STATUS_OBJECT_NAME_NOT_FOUND STATUS_OBJECT_NAME_INVALID STATUS_NO_SUCH_DEVICE STATUS_TIMEOUT
STATUS_END_OF_FILE STATUS_NO_MEMORY STATUS_INSUFFICIENT_RESOURCES STATUS_IMAGE_ALREADY_LOADED STATUS_BUFFER_TOO_SMALL
STATUS_ACCESS_DENIED STATUS_DEVICE_ALREADY_ATTACHED STATUS_REVISION_MISMATCH STATUS_PENDING STATUS_PLUGPLAY_NO_DEVICE
D3DDDIFMT_A8R8G8B8 D3DDDIFMT_X8R8G8B8 D3DDDI_ID_ALL D3DDDI_ID_UNINITIALIZED DXGKQAITYPE_DRIVERCAPS DXGKQAITYPE_DISPLAY_DRIVERCAPS_EXTENSION
DISPLAY_ADAPTER_HW_ID PowerDeviceD0 PowerDeviceD3
PowerActionShutdown TypeVideoOutput StatusConnection StatusRotation
D3DKMDT_EPT_NOPIVOT D3DKMDT_EPT_VIDPNSOURCE D3DKMDT_EPT_VIDPNTARGET D3DKMDT_EPT_SCALING D3DKMDT_EPT_ROTATION
D3DKMDT_VPPS_UNPINNED D3DKMDT_VPPS_IDENTITY D3DKMDT_VPPS_CENTERED D3DKMDT_VPPS_STRETCHED D3DKMDT_VPPS_ASPECTRATIOCENTEREDMAX D3DKMDT_VPPS_CUSTOM
D3DKMDT_VPPS_NOTSPECIFIED D3DKMDT_VPPS_UNINITIALIZED
D3DKMDT_VPPR_UNPINNED D3DKMDT_VPPR_IDENTITY D3DKMDT_VPPR_ROTATE90 D3DKMDT_VPPR_ROTATE180 D3DKMDT_VPPR_ROTATE270 D3DKMDT_VPPR_NOTSPECIFIED
D3DKMDT_CB_SRGB D3DKMDT_CB_SCRGB D3DKMDT_CB_UNINITIALIZED D3DDDI_GAMMARAMP_DEFAULT D3DDDI_GAMMARAMP_UNINITIALIZED D3DDDI_GAMMARAMP_RGB256x3x16 D3DKMDT_RMT_GRAPHICS
D3DKMDT_PVAM_DIRECT D3DKMDT_MP_PREFERRED D3DKMDT_MP_NOTPREFERRED D3DKMDT_MCO_DRIVER D3DKMDT_VOT_INTERNAL D3DKMDT_VOT_OTHER
D3DKMDT_VSS_OTHER D3DDDI_VSSLO_PROGRESSIVE D3DKMDT_FREQUENCY_NOTSPECIFIED PlatformRole PlatformRoleSlate PlatformRoleMobile
PlatformRoleDesktop PO_CB_SYSTEM_STATE_LOCK DXGKDDI_WDDMv1_2 PAGE_READWRITE PAGE_WRITECOMBINE PAGE_NOCACHE'''.split()


def fields(name, text):
    """The members of a table of functions, in order. text: the headers after the preprocessor"""
    body = re.search(r'typedef struct _' + name + r'\s*\{(.*?)\n\}', text, re.S)[1]
    return re.findall(r'(\w+)\s*;', body)


def ask():
    """{struct: {'': bytes, field: offset}}, {name: value}, {table: [fields in order]}"""
    with tempfile.TemporaryDirectory(dir='/var/tmp', prefix='mocha-display-layout-') as tmp:
        work = Path(tmp)
        (work / 'all.c').write_text('#include <ntddk.h>\n#include <dispmprt.h>\n')
        kit = [*build.FLAGS, *build.overlay(work), '-Wno-everything']
        text = build.tool('clang-18', *kit, '-E', '-P', work / 'all.c').stdout
        return numbers(work, kit, {t: fields(t, text) for t in TABLES})


def numbers(work, kit, tables):
    wanted = [(s, f) for s, names in STRUCTS.items() for f in [''] + names.split()] + \
             [(t, f) for t, names in tables.items() for f in [''] + names]
    lines = ['#include <ntddk.h>', '#include <dispmprt.h>', 'const unsigned Layout[] = {']
    lines += [f'  offsetof({s}, {f}),' if f else f'  sizeof({s}),' for s, f in wanted]
    lines += [f'  (unsigned)({v}),' for v in VALUES] + ['};']
    (work / 'layout.c').write_text('\n'.join(lines) + '\n')
    build.tool('clang-18', *kit, '-S', work / 'layout.c', '-o', work / 'layout.s')
    text = (work / 'layout.s').read_text()
    found = [int(n, 0) for n in re.findall(r'^\s+\.long\s+(-?\w+)', text[text.index('\nLayout:'):], re.M)][:len(wanted) + len(VALUES)]
    build.need(len(found) == len(wanted) + len(VALUES), f'{len(found)} numbers for {len(wanted) + len(VALUES)} questions')
    structs = {}
    for (s, f), n in zip(wanted, found):
        structs.setdefault(s, {})[f] = n
    return structs, dict(zip(VALUES, [n & 0xffffffff for n in found[len(wanted):]])), tables


if __name__ == '__main__':
    structs, values, tables = ask()
    for s, f in structs.items():
        print(s, f)
    print({k: hex(v) for k, v in values.items()})
