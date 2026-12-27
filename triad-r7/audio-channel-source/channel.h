/* Open the existing local Audio/Operational result set for the guarded RAM reader. */
#define CHANNEL_PROPERTY_BYTES 1024u
union channel_property {
    EVT_VARIANT value;
    BYTE data[CHANNEL_PROPERTY_BYTES];
};

static int channel_property(EVT_HANDLE config, EVT_CHANNEL_CONFIG_PROPERTY_ID id, DWORD type,
                            union channel_property *property, DWORD *used) {
    *used = 0;
    memset(property, 0, sizeof(*property));
    if (!EvtGetChannelConfigProperty(config, id, 0, sizeof(*property), &property->value, used)) {
        note("channel_property=%u error=%lu", (unsigned)id, GetLastError());
        return 0;
    }
    if (*used < sizeof(EVT_VARIANT) || *used > sizeof(*property) || property->value.Type != type) {
        note("channel_property=%u invalid", (unsigned)id);
        return 0;
    }
    return 1;
}

/* The returned string belongs to the property buffer, after the scalar header. */
static unsigned path_chars(const union channel_property *p, DWORD used) {
    uintptr_t base = (uintptr_t)p->data, text = (uintptr_t)p->value.StringVal;
    if ((text & 1u) || text < base || text - base < sizeof(EVT_VARIANT) || text - base >= used) return 0;
    unsigned capacity = (used - (text - base)) / sizeof(WCHAR);
    for (unsigned i = 0; i < capacity; ++i) if (!p->value.StringVal[i]) return i;
    return 0;
}

static WCHAR ascii_upper(WCHAR c) { return c >= L'a' && c <= L'z' ? c - (L'a' - L'A') : c; }

static int text_is(const WCHAR *s, unsigned len, const WCHAR *upper) {
    unsigned i = 0;
    while (i < len && upper[i] && ascii_upper(s[i]) == upper[i]) ++i;
    return i == len && !upper[i];
}

/* Win32 may interpret a DOS device name even when it has a file extension. */
static int device_component(const WCHAR *part, unsigned len) {
    unsigned n = 0;
    while (n < len && part[n] != L'.') ++n;
    while (n && part[n-1] == L' ') --n;
    if (n == 4 && (text_is(part, 3, L"COM") || text_is(part, 3, L"LPT"))) {
        WCHAR c = part[3];
        return (c >= L'0' && c <= L'9') || c == 0xb9 || c == 0xb2 || c == 0xb3;
    }
    return text_is(part, n, L"CON") || text_is(part, n, L"PRN") || text_is(part, n, L"AUX") ||
           text_is(part, n, L"NUL") || text_is(part, n, L"CONIN$") || text_is(part, n, L"CONOUT$") ||
           text_is(part, n, L"CLOCK$");
}

/* Validate the whole path before touching any part of it. The calling worker
 * has verified that the local system directory is X:\Windows on a RAM drive. */
static int ram_log_path(const WCHAR *s, unsigned n, WCHAR path[MAX_PATH]) {
    unsigned skip, prefix;
    static const WCHAR windows[] = L"X:\\Windows";
    if (n > 2 && text_is(s, 2, L"X:")) { skip = 2; prefix = 2; }
    else if (n > 12 && text_is(s, 12, L"%SYSTEMROOT%")) { skip = 12; prefix = 10; }
    else if (n > 8 && text_is(s, 8, L"%WINDIR%")) { skip = 8; prefix = 10; }
    else return 0;
    if (s[skip] != L'\\' || prefix + n - skip >= MAX_PATH || n < 5 || !text_is(s+n-5, 5, L".EVTX")) return 0;
    unsigned first = skip + 1, percent = 0;
    for (unsigned i = first; i <= n; ++i) {
        WCHAR c = s[i];
        if (c == L'\\' || c == 0) {
            if (i == first || s[i-1] == L'.' || s[i-1] == L' ' || device_component(s+first, i-first)) return 0;
            first = i+1;
        } else if (c < 32 || c == L'<' || c == L'>' || c == L':' || c == L'"' ||
                   c == L'/' || c == L'|' || c == L'?' || c == L'*') return 0;
        /* The default channel filename uses one literal %4 for its slash. */
        else if (c == L'%' && (++percent > 1 || s[i+1] != L'4')) return 0;
    }
    for (unsigned i = 0; i < prefix; ++i) path[i] = windows[i];
    for (unsigned i = skip; i <= n; ++i) path[prefix + i - skip] = s[i];
    return 1;
}

/* Check each parent before descending. A missing leaf is precisely the case
 * where the channel and direct-file APIs can give different observations. */
static int ram_backing(WCHAR path[MAX_PATH]) {
    for (unsigned i = 3; ; ++i) {
        WCHAR saved = path[i];
        if (saved && saved != L'\\') continue;
        path[i] = 0;
        DWORD attributes = GetFileAttributesW(path);
        path[i] = saved;
        if (attributes == INVALID_FILE_ATTRIBUTES) {
            DWORD error = GetLastError();
            if (!saved && error == ERROR_FILE_NOT_FOUND) { note("channel_file=ABSENT win32=2"); return 1; }
            note("channel_%s_attributes error=%lu", saved ? "parent" : "file", error);
            return 0;
        }
        if ((attributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE)) ||
            !!(attributes & FILE_ATTRIBUTE_DIRECTORY) != !!saved) {
            note("channel_%s_attributes invalid=0x%08lx", saved ? "parent" : "file", attributes);
            return 0;
        }
        if (!saved) { note("channel_file=PRESENT"); return 1; }
    }
}

static enum ae_history_result open_audio_channel(EVT_HANDLE *log) {
    note("source=LOCAL_CHANNEL Audio/Operational");
    if (!eventlog_running()) return AE_SERVICE_UNAVAILABLE;
    note("EventLog service state=4");
    EVT_HANDLE config = EvtOpenChannelConfig(NULL, channel, 0);
    if (!config) { note("EvtOpenChannelConfig error=%lu", GetLastError()); return AE_QUERY_FAILED; }
    union channel_property prop;
    DWORD used;
    if (channel_property(config, EvtChannelConfigEnabled, EvtVarTypeBoolean, &prop, &used))
        note("channel_enabled=%u", prop.value.BooleanVal != 0);
    WCHAR path[MAX_PATH];
    int valid = 0;
    if (channel_property(config, EvtChannelLoggingConfigLogFilePath, EvtVarTypeString, &prop, &used)) {
        unsigned n = path_chars(&prop, used);
        valid = n && ram_log_path(prop.value.StringVal, n, path);
        if (!valid) note("channel_backing=UNVERIFIED");
    }
    EvtClose(config);
    if (!valid || !ram_backing(path)) return AE_QUERY_FAILED;
    *log = EvtQuery(NULL, channel, query, EvtQueryChannelPath | EvtQueryReverseDirection);
    if (!*log) { note("EvtQuery Audio/Operational error=%lu", GetLastError()); return AE_QUERY_FAILED; }
    return AE_COMPLETE;
}
