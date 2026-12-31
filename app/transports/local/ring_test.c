// cc -std=c11 -pthread app/transports/local/ring_test.c -o /tmp/ring-test && /tmp/ring-test
// Exercise the actual callback FIFOs with uneven packets and no audio hardware.
#include "duplex.h"
#include <assert.h>
#include <pthread.h>
#include <sched.h>

enum { SAMPLES = 10000 };
static struct pcm_ring fifo;

static void *record(void *unused) {
    (void)unused;
    uint8_t block[MIC_FRAME];
    for (size_t i = 0; i < SAMPLES; i++) {
        memset(block, i % 251, sizeof(block));
        while (!pcm_push(&fifo, block, sizeof(block))) sched_yield();
    }
    return NULL;
}

int main(void) {
    uint8_t data[RING_CAP] = {1};
    assert(pcm_push(&fifo, data, RING_CAP) == RING_CAP);
    assert(pcm_push(&fifo, data, 2) == 0);
    assert(pcm_pop(&fifo, data, RING_CAP - 2, 1) == RING_CAP - 2);
    assert(pcm_pop(&fifo, data, MIC_FRAME, 1) == 0);
    assert(pcm_pop(&fifo, data, MIC_FRAME, 0) == 2);

    pthread_t thread;
    assert(pthread_create(&thread, NULL, record, NULL) == 0);
    size_t offset = 0;
    while (offset < SAMPLES * MIC_FRAME) {
        size_t got = pcm_pop(&fifo, data, PLAY_FRAME, 0);
        if (!got) sched_yield();
        for (size_t i = 0; i < got; i++)
            assert(data[i] == ((offset + i) / MIC_FRAME) % 251);
        offset += got;
    }
    assert(pthread_join(thread, NULL) == 0);
    assert(offset == SAMPLES * MIC_FRAME);
    return 0;
}
