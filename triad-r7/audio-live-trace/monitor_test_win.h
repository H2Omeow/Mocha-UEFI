/* Host mocks only. The ARM object always uses the Windows headers. */
#ifndef ML_TEST_WIN_H
#define ML_TEST_WIN_H
#include <stddef.h>
#include <stdint.h>
#define WINAPI
#define INVALID_HANDLE_VALUE ((HANDLE)(intptr_t)-1)
#define INVALID_PROCESSTRACE_HANDLE ((TRACEHANDLE)UINT32_MAX) /* ARM32 Vista+ */
#define ERROR_SUCCESS 0
#define ERROR_MORE_DATA 234
#define ERROR_WMI_INSTANCE_NOT_FOUND 4201
#define GENERIC_READ 0x80000000u
#define FILE_LIST_DIRECTORY 1
#define FILE_READ_ATTRIBUTES 128
#define FILE_SHARE_READ 1
#define FILE_SHARE_WRITE 2
#define CREATE_NEW 1
#define OPEN_EXISTING 3
#define FILE_ATTRIBUTE_REPARSE_POINT 0x400
#define FILE_ATTRIBUTE_DIRECTORY 0x10
#define FILE_ATTRIBUTE_NORMAL 0x80
#define FILE_FLAG_BACKUP_SEMANTICS 0x02000000
#define FILE_FLAG_OPEN_REPARSE_POINT 0x00200000
#define WNODE_FLAG_TRACED_GUID 0x20000
#define EVENT_TRACE_FILE_MODE_SEQUENTIAL 1
#define EVENT_TRACE_NO_PER_PROCESSOR_BUFFERING 0x10000000
#define PROCESS_TRACE_MODE_EVENT_RECORD 0x10000000
#define EVENT_CONTROL_CODE_ENABLE_PROVIDER 1
#define EVENT_TRACE_CONTROL_STOP 1

typedef void *HANDLE;
typedef wchar_t WCHAR;
typedef uint32_t ULONG;
typedef uint64_t TRACEHANDLE;
typedef struct { uint32_t Data1; uint16_t Data2,Data3; uint8_t Data4[8]; } GUID;
typedef struct { ULONG dwFileAttributes,nNumberOfLinks,nFileSizeHigh,nFileSizeLow; } BY_HANDLE_FILE_INFORMATION;
typedef struct {
    struct { ULONG BufferSize, Flags, ClientContext; GUID Guid; } Wnode;
    ULONG BufferSize, MinimumBuffers, MaximumBuffers, MaximumFileSize, LogFileMode, FlushTimer;
    ULONG EventsLost, LogBuffersLost, RealTimeBuffersLost, BuffersWritten, LogFileNameOffset, LoggerNameOffset;
} EVENT_TRACE_PROPERTIES;
typedef struct { uint16_t Reserved1,ExtType,Linkage,DataSize; uint64_t DataPtr; } EVENT_HEADER_EXTENDED_DATA_ITEM;
typedef struct {
    struct { GUID ProviderId; struct { uint8_t Level; uint64_t Keyword; } EventDescriptor; } EventHeader;
    uint16_t ExtendedDataCount, UserDataLength;
    EVENT_HEADER_EXTENDED_DATA_ITEM *ExtendedData;
    void *UserData;
} EVENT_RECORD,*PEVENT_RECORD;
typedef struct {
    WCHAR *LogFileName; ULONG ProcessTraceMode; void (*EventRecordCallback)(PEVENT_RECORD);
    struct { ULONG EventsLost,BuffersLost; } LogfileHeader;
} EVENT_TRACE_LOGFILEW;

static HANDLE CreateFileW(const WCHAR *,ULONG,ULONG,void *,ULONG,ULONG,HANDLE);
static int GetFileInformationByHandle(HANDLE,BY_HANDLE_FILE_INFORMATION *);
static int CloseHandle(HANDLE);
static ULONG GetLastError(void), GetCurrentProcessId(void), GetTickCount(void);
static ULONG StartTraceW(TRACEHANDLE *,const WCHAR *,EVENT_TRACE_PROPERTIES *);
static ULONG EnableTraceEx2(TRACEHANDLE,const GUID *,ULONG,uint8_t,uint64_t,uint64_t,ULONG,void *);
static ULONG ControlTraceW(TRACEHANDLE,const WCHAR *,EVENT_TRACE_PROPERTIES *,ULONG);
static TRACEHANDLE OpenTraceW(EVENT_TRACE_LOGFILEW *);
static ULONG ProcessTrace(TRACEHANDLE *,ULONG,void *,void *);
static ULONG CloseTrace(TRACEHANDLE);
#endif
