// ARM32 console harness for the exact filters.obj that is linked into the driver.
#include "endpoint.h"
extern "C" __declspec(dllimport) HANDLE __stdcall GetStdHandle(ULONG number);
extern "C" __declspec(dllimport) BOOL __stdcall WriteFile(HANDLE, const void*, ULONG, ULONG*, void*);
extern "C" __declspec(dllimport) __declspec(noreturn) void __stdcall ExitProcess(ULONG);
static unsigned failures;

static void Check(bool pass, const char* label) {
    HANDLE out = GetStdHandle(static_cast<ULONG>(-11));
    ULONG size = 0, done;
    while (label[size]) ++size;
    WriteFile(out, pass ? "PASS " : "FAIL ", 5, &done, nullptr);
    WriteFile(out, label, size, &done, nullptr);
    WriteFile(out, "\r\n", 2, &done, nullptr);
    if (!pass) ++failures;
}

static bool CheckJackPin(ULONG pin) {
    auto table = TopologyFilter.AutomationTable;
    if (!table || !table->Properties || table->PropertyCount != 2 ||
        table->PropertyItemSize != sizeof(PCPROPERTY_ITEM)) return false;
    struct { ULONG pinId, reserved; } instance = {pin, 0};
    const bool physical = pin == SpeakerPin;
    for (ULONG i = 0; i < table->PropertyCount; ++i) {
        const PCPROPERTY_ITEM& item = table->Properties[i];
        if (!item.Handler || !item.Set || !IsEqualGUID(*item.Set, KSPROPSETID_Jack) ||
            item.Id != (i == 0 ? KSPROPERTY_JACK_DESCRIPTION : KSPROPERTY_JACK_DESCRIPTION2)) return false;
        PCPROPERTY_REQUEST req = {};
        req.Node = PCFILTER_NODE;
        req.PropertyItem = &item;
        req.Instance = &instance;
        req.InstanceSize = sizeof(instance);
        ULONG flags = 0xa5a5a5a5;
        req.Value = &flags;
        req.ValueSize = sizeof(flags);
        req.Verb = KSPROPERTY_TYPE_BASICSUPPORT;
        NTSTATUS status = item.Handler(&req);
        if (req.ValueSize != sizeof(flags) || (physical ?
            (status != STATUS_SUCCESS || flags != (KSPROPERTY_TYPE_BASICSUPPORT | KSPROPERTY_TYPE_GET)) :
            (status != STATUS_INVALID_DEVICE_REQUEST || flags != 0xa5a5a5a5))) return false;

        struct { KSMULTIPLE_ITEM item; KSJACK_DESCRIPTION desc; } v1;
        struct { KSMULTIPLE_ITEM item; KSJACK_DESCRIPTION2 desc; } v2;
        const ULONG bytes = i == 0 ? sizeof(v1) : sizeof(v2);
        req.Value = i == 0 ? static_cast<void*>(&v1) : static_cast<void*>(&v2);
        req.ValueSize = bytes;
        req.Verb = KSPROPERTY_TYPE_GET;
        RtlFillMemory(req.Value, bytes, 0xa5);
        status = item.Handler(&req);
        if (req.ValueSize != bytes) return false;
        if (!physical) {
            if (status != STATUS_INVALID_DEVICE_REQUEST) return false;
            for (ULONG n = 0; n < bytes; ++n) if (static_cast<UCHAR*>(req.Value)[n] != 0xa5) return false;
        } else {
            const KSMULTIPLE_ITEM& header = i == 0 ? v1.item : v2.item;
            if (status != STATUS_SUCCESS || header.Count != 1 || header.Size != bytes) return false;
            if (i == 0 && (!v1.desc.IsConnected || v1.desc.GenLocation != eGenLocInternal ||
                v1.desc.PortConnection != ePortConnIntegratedDevice || v1.desc.ChannelMapping != KSAUDIO_SPEAKER_STEREO)) return false;
            if (i == 1 && (v2.desc.DeviceStateInfo || v2.desc.JackCapabilities)) return false;
        }
    }
    return true;
}

static bool CheckFormatQuery(const KSDATAFORMAT_WAVEFORMATEXTENSIBLE& negotiated) {
    const auto table = WaveFilter.AutomationTable;
    if (!table || table->PropertyCount != 1 || table->PropertyItemSize != sizeof(PCPROPERTY_ITEM) || !table->Properties) return false;
    const auto& prop = table->Properties[0];
    const ULONG access = KSPROPERTY_TYPE_GET | KSPROPERTY_TYPE_SET | KSPROPERTY_TYPE_BASICSUPPORT;
    if (!prop.Handler || !prop.Set || !IsEqualGUID(*prop.Set, KSPROPSETID_Pin) ||
        prop.Id != KSPROPERTY_PIN_PROPOSEDATAFORMAT || prop.Flags != access) return false;
    struct { ULONG pin, reserved; } instance = {RenderPin, 0};
    PCPROPERTY_REQUEST req = {};
    req.PropertyItem = &prop;
    req.Node = PCFILTER_NODE;
    req.Instance = &instance;
    req.InstanceSize = sizeof(instance);
    req.Verb = KSPROPERTY_TYPE_BASICSUPPORT;
    ULONG flags = 0;
    req.Value = &flags;
    req.ValueSize = sizeof(flags);
    if (prop.Handler(&req) != STATUS_SUCCESS || flags != access || req.ValueSize != sizeof(flags)) return false;
    req.Verb = KSPROPERTY_TYPE_GET;
    req.Value = nullptr;
    req.ValueSize = 0;
    if (prop.Handler(&req) != STATUS_BUFFER_OVERFLOW || req.ValueSize != sizeof(negotiated)) return false;
    struct { KSDATAFORMAT_WAVEFORMATEXTENSIBLE value; ULONG tail; } output = {};
    output.tail = 0xdecafbad;
    req.Value = &output.value;
    req.ValueSize = sizeof(output);
    if (prop.Handler(&req) != STATUS_SUCCESS || req.ValueSize != sizeof(negotiated) || output.tail != 0xdecafbad) return false;
    const auto got = reinterpret_cast<const UCHAR*>(&output.value);
    const auto wanted = reinterpret_cast<const UCHAR*>(&negotiated);
    for (ULONG i = 0; i < sizeof(negotiated); ++i) if (got[i] != wanted[i]) return false;
    req.Verb = KSPROPERTY_TYPE_SET;
    return prop.Handler(&req) == STATUS_SUCCESS && SupportedFormat(&output.value.DataFormat);
}

static bool CheckFormatRefusals(KSDATAFORMAT_WAVEFORMATEXTENSIBLE sample) {
    const auto& prop = WaveFilter.AutomationTable->Properties[0];
    struct { ULONG pin, reserved; } instance = {RenderPin, 0};
    PCPROPERTY_REQUEST req = {};
    req.PropertyItem = &prop;
    req.Node = PCFILTER_NODE;
    req.Instance = &instance;
    req.InstanceSize = sizeof(instance);
    req.Value = &sample;
    req.ValueSize = sizeof(sample) - 1;
    req.Verb = KSPROPERTY_TYPE_SET;
    if (prop.Handler(&req) != STATUS_INVALID_PARAMETER) return false;
    req.Verb = KSPROPERTY_TYPE_GET;
    RtlFillMemory(&sample, sizeof(sample), 0xa5);
    if (prop.Handler(&req) != STATUS_BUFFER_TOO_SMALL || req.ValueSize != sizeof(sample)) return false;
    instance.pin = WaveBridgePin;
    const ULONG verbs[] = { KSPROPERTY_TYPE_BASICSUPPORT, KSPROPERTY_TYPE_GET, KSPROPERTY_TYPE_SET };
    for (ULONG i = 0; i < RTL_NUMBER_OF(verbs); ++i) {
        req.Verb = verbs[i];
        if (prop.Handler(&req) != STATUS_INVALID_DEVICE_REQUEST || req.ValueSize != sizeof(sample)) return false;
    }
    const auto data = reinterpret_cast<const UCHAR*>(&sample);
    for (ULONG i = 0; i < sizeof(sample); ++i) if (data[i] != 0xa5) return false;
    return true;
}

extern "C" void FilterMain() {
    Check(WaveFilter.PinCount == 2 && WaveFilter.Pins[RenderPin].MaxGlobalInstanceCount == 1 &&
          WaveFilter.Pins[RenderPin].KsPinDescriptor.Communication == KSPIN_COMMUNICATION_SINK &&
          WaveFilter.Pins[RenderPin].KsPinDescriptor.DataFlow == KSPIN_DATAFLOW_IN &&
          WaveFilter.Pins[WaveBridgePin].KsPinDescriptor.DataFlow == KSPIN_DATAFLOW_OUT &&
          WaveFilter.PinCount == 2 && WaveFilter.NodeCount == 1 && IsEqualGUID(*WaveFilter.Nodes[0].Type, KSNODETYPE_DAC) &&
          WaveFilter.ConnectionCount == 2 && WaveFilter.Connections[0].FromNode == PCFILTER_NODE &&
          WaveFilter.Connections[0].FromNodePin == RenderPin && WaveFilter.Connections[0].ToNode == 0 &&
          WaveFilter.Connections[1].FromNode == 0 && WaveFilter.Connections[1].ToNode == PCFILTER_NODE &&
          WaveFilter.Connections[1].ToNodePin == WaveBridgePin, "render pin to DAC to outgoing Wave bridge");
    Check(TopologyFilter.PinCount == 2 && TopologyFilter.Pins[TopologyBridgePin].KsPinDescriptor.DataFlow == KSPIN_DATAFLOW_IN &&
          TopologyFilter.Pins[SpeakerPin].KsPinDescriptor.DataFlow == KSPIN_DATAFLOW_OUT &&
          IsEqualGUID(*TopologyFilter.Pins[SpeakerPin].KsPinDescriptor.Category, KSNODETYPE_SPEAKER) &&
          TopologyFilter.ConnectionCount == 1 && TopologyFilter.Connections[0].FromNode == PCFILTER_NODE &&
          TopologyFilter.Connections[0].FromNodePin == TopologyBridgePin && TopologyFilter.Connections[0].ToNode == PCFILTER_NODE &&
          TopologyFilter.Connections[0].ToNodePin == SpeakerPin, "Topology bridge to physical speaker pin");
    auto supported = reinterpret_cast<PKSDATARANGE_AUDIO>(WaveFilter.Pins[RenderPin].KsPinDescriptor.DataRanges[0]);
    KSDATARANGE_AUDIO client = *supported;
    KSDATAFORMAT_WAVEFORMATEXTENSIBLE result = {};
    ULONG size = 0;
    Check(WaveIntersection(RenderPin, &client.DataRange, &supported->DataRange, 0, nullptr, &size) == STATUS_BUFFER_OVERFLOW &&
          size == sizeof(result), "size query returns required extended format");
    Check(WaveIntersection(RenderPin, &client.DataRange, &supported->DataRange, size - 1, &result, &size) == STATUS_BUFFER_TOO_SMALL,
          "undersized output rejected");
    Check(WaveIntersection(RenderPin, &client.DataRange, &supported->DataRange, sizeof(result), &result, &size) == STATUS_SUCCESS &&
          result.WaveFormatExt.dwChannelMask == KSAUDIO_SPEAKER_STEREO && SupportedFormat(&result.DataFormat),
          "negotiates 48000 Hz stereo signed 16-bit PCM");
    client.MaximumSampleFrequency = 44100;
    Check(WaveIntersection(RenderPin, &client.DataRange, &supported->DataRange, sizeof(result), &result, &size) == STATUS_NO_MATCH,
          "44100 Hz-only range rejected");
    client = *supported;
    client.MaximumChannels = 1;
    Check(WaveIntersection(RenderPin, &client.DataRange, &supported->DataRange, sizeof(result), &result, &size) == STATUS_NO_MATCH,
          "mono-only range rejected");
    auto changed = result;
    changed.WaveFormatExt.Format.wBitsPerSample = 24;
    Check(!SupportedFormat(&changed.DataFormat), "24-bit format rejected");
    changed = result;
    changed.WaveFormatExt.SubFormat = KSDATAFORMAT_SUBTYPE_IEEE_FLOAT;
    Check(!SupportedFormat(&changed.DataFormat), "float format rejected");
    changed = result;
    changed.DataFormat.FormatSize--;
    Check(!SupportedFormat(&changed.DataFormat), "truncated extended format rejected");
    changed = result;
    changed.WaveFormatExt.Format.wFormatTag = WAVE_FORMAT_PCM;
    changed.DataFormat.FormatSize = sizeof(KSDATAFORMAT) + sizeof(PCMWAVEFORMAT);
    Check(SupportedFormat(&changed.DataFormat), "legacy PCM stereo format accepted");
    Check(CheckFormatQuery(result), "render default matches intersection byte-for-byte and round-trips through SET");
    Check(CheckFormatRefusals(result), "format property rejects short buffers and all requests on internal Wave bridge");
    Check(CheckJackPin(SpeakerPin), "speaker pin supports and returns both internal jack descriptions");
    Check(CheckJackPin(TopologyBridgePin), "bridge pin rejects support and GET for both jack descriptions");
    ExitProcess(failures ? 1 : 0);
}
