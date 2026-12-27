/* Which engine drives the adapter. */
#include "mgp.h"

const ENGINE *MgpChooseEngine(ADAPTER *a)
{
	/* the tablet's node: 16 MiB of registers, a 16 MiB window, two interrupt lines */
	return a->Bar0Bytes == 1u << 24 && a->Bar1Bytes == 1u << 24 && a->Interrupts ? &MgpGk20aEngine : NULL;
}
