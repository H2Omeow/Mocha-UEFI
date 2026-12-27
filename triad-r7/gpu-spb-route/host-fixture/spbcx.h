#ifndef MOCHA_ROUTE_HOST_SPBCX_H
#define MOCHA_ROUTE_HOST_SPBCX_H
#include <wdf.h>

typedef struct SPBTARGET__ *SPBTARGET;
WDFFILEOBJECT SpbTargetGetFileObject(SPBTARGET target);
typedef NTSTATUS EVT_SPB_TARGET_CONNECT(WDFDEVICE, SPBTARGET);
typedef void EVT_SPB_TARGET_DISCONNECT(WDFDEVICE, SPBTARGET);
typedef struct { unsigned Size; EVT_SPB_TARGET_CONNECT *EvtSpbTargetConnect;
                 EVT_SPB_TARGET_DISCONNECT *EvtSpbTargetDisconnect; } SPB_CONTROLLER_CONFIG;
typedef struct { unsigned Size; const WCHAR *ConnectionTag; void *ConnectionParameters; } SPB_CONNECTION_PARAMETERS;
#define SPB_CONNECTION_PARAMETERS_INIT(p) (*(p) = (SPB_CONNECTION_PARAMETERS){sizeof(*(p)), NULL, NULL})
void SpbTargetGetConnectionParameters(SPBTARGET t, SPB_CONNECTION_PARAMETERS *p);
#endif
