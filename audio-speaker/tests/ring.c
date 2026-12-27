#include <assert.h>
#include <stdio.h>
#include "../ring.h"

int main(void)
{
    unsigned bank, stride, bytes, play, write, request, groups, valid=0;
    unsigned offset, i;
    assert(!MochaRingSize(0, 1, &bytes, &bank, &stride));
    assert(!MochaRingSize(191, 1, &bytes, &bank, &stride));
    assert(!MochaRingSize(MOCHA_RING_MAX+1, 1, &bytes, &bank, &stride));
    assert(!MochaRingSize(288, 2, &bytes, &bank, &stride));
    for (request=192;request<=MOCHA_RING_MAX;request+=127) {
        for (groups=0;groups<=17;++groups) {
            unsigned intervals=groups?groups:1;
            int ok=MochaRingSize(request, groups, &bytes, &bank, &stride);
            assert(ok==(request/intervals>=MOCHA_PERIOD_MIN));
            if (!ok) continue;
            ++valid;
            assert(bank>=MOCHA_PERIOD_MIN && bank<=65536 && bank%16==0);
            assert(bytes<=request && bytes==bank*stride*intervals);
            offset=0;
            for (i=0;i<stride*intervals;i++) {
                MochaRingPosition(offset,bank-4,bank,bytes,0,8,&play,&write);
                assert(play==(offset<32?0:offset-32));
                assert(write==(offset+16)%bytes);
                MochaRingPosition(offset,0,bank,bytes,1,8,&play,&write);
                assert(play==(offset+bank+bytes-36)%bytes);
                assert(write==(offset+bank+12)%bytes);
                offset=MochaNextPeriod(offset,bank,bytes);
                assert(i==stride*intervals-1 || offset!=0);
            }
            assert(offset==0);
        }
    }
    assert(MochaRingSize(1048576, 0, &bytes, &bank, &stride));
    assert(bytes==1048576 && bank==65536 && stride==16);
    assert(MochaRingSize(384, 2, &bytes, &bank, &stride));
    MochaRingPosition(0,188,192,384,0,16,&play,&write);
    assert(play==0 && write==16);
    MochaRingPosition(0,188,192,384,1,16,&play,&write);
    assert(play==320 && write==16);
    printf("Verified %u ring configurations, EOC wrap, FIFO correction and AHB burst lead.\n",valid);
    return 0;
}
