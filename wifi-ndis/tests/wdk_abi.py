"""Compile the ARMNT WDK declarations used for packing calls and decoding indications."""
import json
from pathlib import Path
import re
import runpy
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = runpy.run_path(str(ROOT / 'wifi/build_paths.py'))['OUTPUT'] / 'wifi-ndis'
OUT = PACKAGE / 'validation'

# The driver is exercised dynamically. These layouts belong to the test caller,
# so changing a driver allocation or an internal STA member cannot fix a test.
FIELDS = {
    'NDIS_MINIPORT_DRIVER_CHARACTERISTICS': 'MajorNdisVersion MinorNdisVersion InitializeHandlerEx RestartHandler PauseHandler HaltHandlerEx OidRequestHandler CancelOidRequestHandler SendNetBufferListsHandler',
    'NDIS_MINIPORT_ADAPTER_REGISTRATION_ATTRIBUTES': 'MiniportAdapterContext',
    'NDIS_MINIPORT_ADAPTER_GENERAL_ATTRIBUTES': 'MediaType PhysicalMediumType IfType CurrentMacAddress PermanentMacAddress',
    'NDIS_MINIPORT_ADAPTER_NATIVE_802_11_ATTRIBUTES': 'OpModeCapability NumSupportedPhys',
    'NDIS_CONFIGURATION_PARAMETER': 'ParameterType ParameterData.StringData',
    'NDIS_OID_REQUEST': 'RequestType PortNumber RequestId DATA.QUERY_INFORMATION',
    'NDIS_STATUS_INDICATION': 'SourceHandle StatusCode StatusBuffer StatusBufferSize RequestId',
    'NDIS_LINK_STATE': 'MediaConnectState',
    'MDL': 'Next MappedSystemVa ByteCount',
    'NET_BUFFER': 'Next CurrentMdl CurrentMdlOffset DataLength MdlChain DataOffset',
    'NET_BUFFER_LIST': 'Next FirstNetBuffer SourceHandle Status NetBufferListInfo',
    'DOT11_SCAN_REQUEST_V2': 'dot11BSSType dot11BSSID dot11ScanType udot11SSIDsOffset uNumOfdot11SSIDs uNumOfPhyTypeInfos uPhyTypeInfosOffset ucBuffer',
    'DOT11_PHY_TYPE_INFO': 'dot11PhyType bUseParameters ucChannelListBuffer',
    'DOT11_SSID': 'uSSIDLength ucSSID',
    'DOT11_SSID_LIST': 'uNumOfEntries uTotalNumOfEntries SSIDs',
    'DOT11_BSSID_LIST': 'BSSIDs',
    'DOT11_AUTH_ALGORITHM_LIST': 'AlgorithmIds',
    'DOT11_CIPHER_ALGORITHM_LIST': 'AlgorithmIds',
    'DOT11_BYTE_ARRAY': 'uNumOfBytes uTotalNumOfBytes ucBuffer',
    'DOT11_BSS_ENTRY': 'uPhyId PhySpecificInfo.uChCenterFrequency dot11BSSID lRSSI usBeaconPeriod ullTimestamp ullHostTimestamp usCapabilityInformation uBufferLength ucBuffer',
    'DOT11_ASSOCIATION_PARAMS': 'BSSID uAssocRequestIEsOffset uAssocRequestIEsLength',
    'DOT11_ASSOCIATION_START_PARAMETERS': 'MacAddr SSID',
    'DOT11_ASSOCIATION_COMPLETION_PARAMETERS': 'MacAddr uStatus bReAssocReq bReAssocResp uAssocReqOffset uAssocReqSize uAssocRespOffset uAssocRespSize uBeaconOffset uBeaconSize AuthAlgo UnicastCipher MulticastCipher uActivePhyListOffset uActivePhyListSize bPortAuthorized',
    'DOT11_CONNECTION_COMPLETION_PARAMETERS': 'uStatus',
    'DOT11_DISASSOCIATION_PARAMETERS': 'MacAddr uReason',
    'DOT11_ASSOCIATION_INFO_LIST': 'uNumOfEntries dot11AssocInfo',
    'DOT11_ASSOCIATION_INFO_EX': 'BSSID PeerMacAddress dot11AssociationState',
    'DOT11_PORT_STATE_NOTIFICATION': 'PeerMac bOpen',
    'DOT11_CIPHER_KEY_MAPPING_KEY_VALUE': 'PeerMacAddr AlgorithmId Direction bDelete usKeyLength ucKey',
    'DOT11_CIPHER_DEFAULT_KEY_VALUE': 'uKeyIndex AlgorithmId bDelete usKeyLength ucKey',
    'DOT11_KEY_ALGO_CCMP': 'ucIV48Counter ulCCMPKeyLength ucCCMPKey',
    'DOT11_EXTSTA_RECV_CONTEXT': 'uPhyId uChCenterFrequency usNumberOfMPDUsReceived lRSSI',
}
CONSTANTS = '''
NDIS_OBJECT_TYPE_OID_REQUEST NDIS_SIZEOF_OID_REQUEST_REVISION_1 NDIS_OBJECT_TYPE_DEFAULT
NDIS_OBJECT_TYPE_MINIPORT_ADAPTER_REGISTRATION_ATTRIBUTES NDIS_OBJECT_TYPE_MINIPORT_ADAPTER_GENERAL_ATTRIBUTES
NDIS_OBJECT_TYPE_MINIPORT_ADAPTER_NATIVE_802_11_ATTRIBUTES NDIS_OBJECT_TYPE_STATUS_INDICATION
NDIS_STATUS_SUCCESS NDIS_STATUS_PENDING NDIS_STATUS_BUFFER_OVERFLOW NDIS_STATUS_BUFFER_TOO_SHORT
NDIS_STATUS_INVALID_LENGTH NDIS_STATUS_INVALID_DATA NDIS_STATUS_INVALID_STATE NDIS_STATUS_MEDIA_BUSY
NDIS_STATUS_NOT_SUPPORTED NDIS_STATUS_MEDIA_DISCONNECTED NDIS_STATUS_REQUEST_ABORTED NDIS_STATUS_INVALID_PORT
NDIS_STATUS_DOT11_SCAN_CONFIRM NDIS_STATUS_DOT11_CONNECTION_START NDIS_STATUS_DOT11_CONNECTION_COMPLETION
NDIS_STATUS_DOT11_ASSOCIATION_START NDIS_STATUS_DOT11_ASSOCIATION_COMPLETION NDIS_STATUS_DOT11_DISASSOCIATION
NDIS_STATUS_LINK_STATE NDIS_STATUS_FAILURE NDIS_RECEIVE_FLAGS_RESOURCES
NdisMediumNative802_11 NdisPhysicalMediumNative802_11 IF_TYPE_IEEE80211 DOT11_OPERATION_MODE_EXTENSIBLE_STATION
NdisRequestQueryInformation NdisRequestSetInformation NdisRequestMethod NdisParameterString
MediaSpecificInformation MediaConnectStateConnected MediaConnectStateDisconnected NdisHaltDeviceDisabled
OID_DOT11_CURRENT_ADDRESS OID_DOT11_PERMANENT_ADDRESS OID_DOT11_SCAN_REQUEST OID_DOT11_ENUM_BSS_LIST
OID_DOT11_DESIRED_SSID_LIST OID_DOT11_DESIRED_BSSID_LIST OID_DOT11_CURRENT_PACKET_FILTER
OID_DOT11_ENABLED_AUTHENTICATION_ALGORITHM OID_DOT11_ENABLED_UNICAST_CIPHER_ALGORITHM
OID_DOT11_ENABLED_MULTICAST_CIPHER_ALGORITHM OID_DOT11_ASSOCIATION_PARAMS OID_DOT11_CONNECT_REQUEST
OID_DOT11_DISCONNECT_REQUEST OID_DOT11_ENUM_ASSOCIATION_INFO OID_DOT11_PORT_STATE_NOTIFICATION
OID_DOT11_CIPHER_KEY_MAPPING_KEY OID_DOT11_CIPHER_DEFAULT_KEY OID_DOT11_FLUSH_BSS_LIST OID_DOT11_MULTICAST_LIST
OID_GEN_MEDIA_CONNECT_STATUS NdisMediaStateConnected NdisMediaStateDisconnected
DOT11_PACKET_TYPE_DIRECTED_DATA DOT11_PACKET_TYPE_BROADCAST_DATA DOT11_PACKET_TYPE_MULTICAST_DATA
DOT11_DIR_BOTH DOT11_CIPHER_ALGO_CCMP DOT11_CIPHER_ALGO_NONE DOT11_AUTH_ALGO_RSNA_PSK DOT11_AUTH_ALGO_80211_OPEN
dot11_BSS_type_infrastructure dot11_scan_type_active dot11_scan_type_passive dot11_scan_type_auto dot11_scan_type_forced
dot11_phy_type_any dot11_phy_type_erp dot11_phy_type_ofdm dot11_assoc_state_auth_assoc
DOT11_ASSOC_STATUS_SUCCESS DOT11_CONNECTION_STATUS_SUCCESS DOT11_CONNECTION_STATUS_FAILURE
DOT11_CONNECTION_STATUS_CANDIDATE_LIST_EXHAUSTED DOT11_ASSOC_STATUS_DISASSOCIATED_BY_OS
'''.split()


def load():
    kit = ROOT / '.deps/wdk-rs5'
    cc = ROOT / 'desktop/.build/tools/usr/bin/clang-18'
    dirs = [kit / 'Include/10.0.17763.0' / d for d in ('km', 'shared', 'km/crt')]
    dirs.append(kit / 'VC/14.15.26726/include')
    expr = {name: name for name in CONSTANTS}
    for record, fields in FIELDS.items():
        expr[record] = f'sizeof({record})'
        for field in fields.split():
            expr[f'{record}.{field}'] = f'FIELD_OFFSET({record}, {field})'
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT, prefix='wdk-') as directory:
        tmp = Path(directory)
        # Same legacy token-paste compatibility required by the production builder.
        header = dirs[0] / 'ndis.h'
        private = tmp / 'ndis.h'
        pattern = '#define NDIS_API_VERSION_AVAILABLE(major,minor) '
        raw = header.read_text(encoding='utf-8-sig')
        assert raw.count(pattern) == 1
        private.write_text(raw.replace(pattern, pattern + 'ABI_VERSION_EXPAND(major,minor)\n#define ABI_VERSION_EXPAND(major,minor) '))
        roots = [{'type': 'directory', 'name': str(d), 'contents': [
            {'type': 'file', 'name': f.name, 'external-contents': str(private if f == header else f)}
            for f in d.iterdir() if f.is_file()]} for d in dirs]
        overlay = tmp / 'vfs.json'
        overlay.write_text(json.dumps({'version': 0, 'case-sensitive': False, 'roots': roots}))
        source = '#include <ndis.h>\nconst unsigned long values[] = {\n' + ',\n'.join(expr.values()) + '};\n'
        flags = ['--target=thumbv7-pc-windows-msvc', '-fms-extensions', '-fms-compatibility-version=19.15',
                 '-D_ARM_=1', '-D_KERNEL_MODE=1', '-D_WIN32_WINNT=0x0A00', '-DNTDDI_VERSION=0x0A000003',
                 '-DNDIS_MINIPORT_DRIVER=1', '-DNDIS630_MINIPORT=1', '-ivfsoverlay', str(overlay)]
        asm = subprocess.check_output([cc, *flags, *[s for d in dirs for s in ('-isystem', str(d))], '-S', '-x', 'c', '-', '-o', '-'], input=source, text=True)
        body = asm.split('values:', 1)[1]
        values = [int(i, 0) & 0xffffffff for i in re.findall(r'^\s*\.long\s+(-?(?:0x[0-9a-fA-F]+|[0-9]+))', body, re.M)]
        if len(values) != len(expr):
            raise ValueError(f'WDK emitted {len(values)} values, expected {len(expr)}')
        return dict(zip(expr, values))
