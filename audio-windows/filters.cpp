#include "endpoint.h"

static KSDATARANGE_AUDIO pcmRange = {
    { sizeof(KSDATARANGE_AUDIO), 0, 0, 0, {STATIC_KSDATAFORMAT_TYPE_AUDIO},
      {STATIC_KSDATAFORMAT_SUBTYPE_PCM}, {STATIC_KSDATAFORMAT_SPECIFIER_WAVEFORMATEX} },
    2, 16, 16, SampleRate, SampleRate
};
static KSDATARANGE analogRange = {
    sizeof(KSDATARANGE), 0, 0, 0, {STATIC_KSDATAFORMAT_TYPE_AUDIO},
    {STATIC_KSDATAFORMAT_SUBTYPE_ANALOG}, {STATIC_KSDATAFORMAT_SPECIFIER_NONE}
};
static PKSDATARANGE pcmRanges[] = { &pcmRange.DataRange };
static PKSDATARANGE analogRanges[] = { &analogRange };

static const KSDATAFORMAT_WAVEFORMATEXTENSIBLE fixedFormat = {
    { sizeof(KSDATAFORMAT_WAVEFORMATEXTENSIBLE), 0, FrameBytes, 0,
      {STATIC_KSDATAFORMAT_TYPE_AUDIO}, {STATIC_KSDATAFORMAT_SUBTYPE_PCM},
      {STATIC_KSDATAFORMAT_SPECIFIER_WAVEFORMATEX} },
    { { WAVE_FORMAT_EXTENSIBLE, 2, SampleRate, SampleRate * FrameBytes, FrameBytes, 16, 22 },
      { 16 }, KSAUDIO_SPEAKER_STEREO, {STATIC_KSDATAFORMAT_SUBTYPE_PCM} }
};

bool SupportedFormat(PKSDATAFORMAT data) {
    if (!data || data->FormatSize < sizeof(KSDATAFORMAT) + sizeof(PCMWAVEFORMAT) ||
        !IsEqualGUID(data->MajorFormat, KSDATAFORMAT_TYPE_AUDIO) ||
        !IsEqualGUID(data->SubFormat, KSDATAFORMAT_SUBTYPE_PCM) ||
        !IsEqualGUID(data->Specifier, KSDATAFORMAT_SPECIFIER_WAVEFORMATEX) ||
        (data->SampleSize && data->SampleSize != FrameBytes)) return false;
    const WAVEFORMATEX& w = reinterpret_cast<PKSDATAFORMAT_WAVEFORMATEX>(data)->WaveFormatEx;
    if (w.nChannels != 2 || w.nSamplesPerSec != SampleRate || w.wBitsPerSample != 16 ||
        w.nBlockAlign != FrameBytes || w.nAvgBytesPerSec != SampleRate * FrameBytes) return false;
    if (w.wFormatTag == WAVE_FORMAT_PCM) return true;
    if (w.wFormatTag != WAVE_FORMAT_EXTENSIBLE || data->FormatSize < sizeof(fixedFormat) ||
        w.cbSize < 22 || w.cbSize > data->FormatSize - (sizeof(KSDATAFORMAT) + sizeof(WAVEFORMATEX))) return false;
    const WAVEFORMATEXTENSIBLE& e = reinterpret_cast<PKSDATAFORMAT_WAVEFORMATEXTENSIBLE>(data)->WaveFormatExt;
    return e.Samples.wValidBitsPerSample == 16 && (e.dwChannelMask == 0 || e.dwChannelMask == KSAUDIO_SPEAKER_STEREO) &&
           IsEqualGUID(e.SubFormat, KSDATAFORMAT_SUBTYPE_PCM);
}

static bool Matches(REFGUID requested, REFGUID available) {
    return IsEqualGUID(requested, available) || IsEqualGUID(requested, GUID_NULL);
}

NTSTATUS WaveIntersection(ULONG pin, PKSDATARANGE client, PKSDATARANGE mine,
                          ULONG capacity, PVOID output, PULONG size) {
    if (!size || !mine || !client) return STATUS_INVALID_PARAMETER;
    *size = 0;
    if (pin != RenderPin) return STATUS_NOT_IMPLEMENTED;
    if (client->FormatSize < sizeof(KSDATARANGE) || !Matches(client->MajorFormat, mine->MajorFormat) ||
        !Matches(client->SubFormat, mine->SubFormat) || !Matches(client->Specifier, mine->Specifier)) return STATUS_NO_MATCH;
    if (client->FormatSize >= sizeof(KSDATARANGE_AUDIO)) {
        auto range = reinterpret_cast<PKSDATARANGE_AUDIO>(client);
        if (range->MaximumChannels < 2 || range->MinimumBitsPerSample > 16 || range->MaximumBitsPerSample < 16 ||
            range->MinimumSampleFrequency > SampleRate || range->MaximumSampleFrequency < SampleRate) return STATUS_NO_MATCH;
    } else if (client->FormatSize != sizeof(KSDATARANGE)) return STATUS_NO_MATCH;
    *size = sizeof(fixedFormat);
    if (!capacity) return STATUS_BUFFER_OVERFLOW;
    if (capacity < *size) return STATUS_BUFFER_TOO_SMALL;
    if (!output) return STATUS_INVALID_PARAMETER;
    RtlCopyMemory(output, &fixedFormat, *size);
    return STATUS_SUCCESS;
}

static NTSTATUS BasicSupport(PPCPROPERTY_REQUEST request) {
    if (request->ValueSize < sizeof(ULONG)) {
        NTSTATUS status = request->ValueSize ? STATUS_BUFFER_TOO_SMALL : STATUS_BUFFER_OVERFLOW;
        request->ValueSize = sizeof(ULONG);
        return status;
    }
    if (!request->Value) return STATUS_INVALID_PARAMETER;
    if (request->ValueSize >= sizeof(KSPROPERTY_DESCRIPTION)) {
        auto description = static_cast<PKSPROPERTY_DESCRIPTION>(request->Value);
        RtlZeroMemory(description, sizeof(*description));
        description->AccessFlags = request->PropertyItem->Flags;
        description->DescriptionSize = sizeof(*description);
        request->ValueSize = sizeof(*description);
    } else {
        *static_cast<PULONG>(request->Value) = request->PropertyItem->Flags;
        request->ValueSize = sizeof(ULONG);
    }
    return STATUS_SUCCESS;
}

static NTSTATUS JackProperty(PPCPROPERTY_REQUEST request) {
    if (!request->Instance || request->InstanceSize < sizeof(ULONG) ||
        *static_cast<PULONG>(request->Instance) != SpeakerPin) return STATUS_INVALID_DEVICE_REQUEST;
    if (request->Verb & KSPROPERTY_TYPE_BASICSUPPORT) return BasicSupport(request);
    bool first = request->PropertyItem->Id == KSPROPERTY_JACK_DESCRIPTION;
    ULONG needed = sizeof(KSMULTIPLE_ITEM) + (first ? sizeof(KSJACK_DESCRIPTION) : sizeof(KSJACK_DESCRIPTION2));
    ULONG capacity = request->ValueSize;
    request->ValueSize = needed;
    if (!capacity) return STATUS_BUFFER_OVERFLOW;
    if (capacity < needed) return STATUS_BUFFER_TOO_SMALL;
    if (!request->Value) return STATUS_INVALID_PARAMETER;
    auto result = static_cast<PKSMULTIPLE_ITEM>(request->Value);
    RtlZeroMemory(result, needed);
    result->Count = 1;
    result->Size = needed;
    if (first) {
        auto jack = reinterpret_cast<PKSJACK_DESCRIPTION>(result + 1);
        jack->ChannelMapping = KSAUDIO_SPEAKER_STEREO;
        jack->ConnectionType = eConnTypeOtherAnalog;
        jack->GeoLocation = eGeoLocNotApplicable;
        jack->GenLocation = eGenLocInternal;
        jack->PortConnection = ePortConnIntegratedDevice;
        jack->IsConnected = TRUE;
    }
    return STATUS_SUCCESS;
}

static NTSTATUS ProposeFormat(PPCPROPERTY_REQUEST request) {
    if (!request->Instance || request->InstanceSize < sizeof(ULONG) ||
        *static_cast<PULONG>(request->Instance) != RenderPin) return STATUS_INVALID_DEVICE_REQUEST;
    if (request->Verb & KSPROPERTY_TYPE_BASICSUPPORT) return BasicSupport(request);
    ULONG access = request->Verb & (KSPROPERTY_TYPE_GET | KSPROPERTY_TYPE_SET);
    if (access == KSPROPERTY_TYPE_GET) {
        ULONG capacity = request->ValueSize;
        request->ValueSize = sizeof(fixedFormat);
        if (!capacity) return STATUS_BUFFER_OVERFLOW;
        if (capacity < sizeof(fixedFormat)) return STATUS_BUFFER_TOO_SMALL;
        if (!request->Value) return STATUS_INVALID_PARAMETER;
        RtlCopyMemory(request->Value, &fixedFormat, sizeof(fixedFormat));
        return STATUS_SUCCESS;
    }
    if (access != KSPROPERTY_TYPE_SET) return STATUS_INVALID_DEVICE_REQUEST;
    auto format = static_cast<PKSDATAFORMAT>(request->Value);
    if (!format || request->ValueSize < sizeof(KSDATAFORMAT) || format->FormatSize > request->ValueSize)
        return STATUS_INVALID_PARAMETER;
    return SupportedFormat(format) ? STATUS_SUCCESS : STATUS_NO_MATCH;
}

static const PCPROPERTY_ITEM waveProperties[] = {
    { &KSPROPSETID_Pin, KSPROPERTY_PIN_PROPOSEDATAFORMAT, KSPROPERTY_TYPE_GET | KSPROPERTY_TYPE_SET | KSPROPERTY_TYPE_BASICSUPPORT, ProposeFormat }
};
static const PCPROPERTY_ITEM jackProperties[] = {
    { &KSPROPSETID_Jack, KSPROPERTY_JACK_DESCRIPTION, KSPROPERTY_TYPE_GET | KSPROPERTY_TYPE_BASICSUPPORT, JackProperty },
    { &KSPROPSETID_Jack, KSPROPERTY_JACK_DESCRIPTION2, KSPROPERTY_TYPE_GET | KSPROPERTY_TYPE_BASICSUPPORT, JackProperty }
};
DEFINE_PCAUTOMATION_TABLE_PROP(waveAutomation, waveProperties);
DEFINE_PCAUTOMATION_TABLE_PROP(jackAutomation, jackProperties);

static const PCPIN_DESCRIPTOR wavePins[] = {
    { 1, 1, 0, nullptr, { 0, nullptr, 0, nullptr, 1, pcmRanges, KSPIN_DATAFLOW_IN,
                           KSPIN_COMMUNICATION_SINK, &KSCATEGORY_AUDIO, nullptr, 0 } },
    { 0, 0, 0, nullptr, { 0, nullptr, 0, nullptr, 1, analogRanges, KSPIN_DATAFLOW_OUT,
                           KSPIN_COMMUNICATION_NONE, &KSCATEGORY_AUDIO, nullptr, 0 } }
};
static const PCNODE_DESCRIPTOR waveNodes[] = { { 0, nullptr, &KSNODETYPE_DAC, nullptr } };
static const PCCONNECTION_DESCRIPTOR waveConnections[] = {
    { PCFILTER_NODE, RenderPin, 0, 1 }, { 0, 0, PCFILTER_NODE, WaveBridgePin }
};
PCFILTER_DESCRIPTOR WaveFilter = {
    0, &waveAutomation, sizeof(wavePins[0]), RTL_NUMBER_OF(wavePins), wavePins,
    sizeof(waveNodes[0]), RTL_NUMBER_OF(waveNodes), waveNodes,
    RTL_NUMBER_OF(waveConnections), waveConnections, 0, nullptr
};

static const PCPIN_DESCRIPTOR topologyPins[] = {
    { 0, 0, 0, nullptr, { 0, nullptr, 0, nullptr, 1, analogRanges, KSPIN_DATAFLOW_IN,
                           KSPIN_COMMUNICATION_NONE, &KSCATEGORY_AUDIO, nullptr, 0 } },
    { 0, 0, 0, nullptr, { 0, nullptr, 0, nullptr, 1, analogRanges, KSPIN_DATAFLOW_OUT,
                           KSPIN_COMMUNICATION_NONE, &KSNODETYPE_SPEAKER, nullptr, 0 } }
};
static const PCCONNECTION_DESCRIPTOR topologyConnections[] = { { PCFILTER_NODE, TopologyBridgePin, PCFILTER_NODE, SpeakerPin } };
PCFILTER_DESCRIPTOR TopologyFilter = {
    0, &jackAutomation, sizeof(topologyPins[0]), RTL_NUMBER_OF(topologyPins), topologyPins,
    sizeof(PCNODE_DESCRIPTOR), 0, nullptr, RTL_NUMBER_OF(topologyConnections), topologyConnections, 0, nullptr
};
