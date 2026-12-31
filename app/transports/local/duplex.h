// Each ring has one producer and one consumer. The callbacks never block,
// allocate memory, or keep pointers to Blood-owned buffers.
#include <stdatomic.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>

enum { MIC_FRAME = 640, PLAY_FRAME = 960, RING_CAP = 48000, QUEUE_DEPTH = 3 };

struct pcm_ring {
    uint8_t bytes[RING_CAP];
    atomic_uint_fast64_t produced, consumed;
};

static size_t pcm_push(struct pcm_ring *ring, const uint8_t *src, size_t n) {
    uint64_t end = atomic_load(&ring->produced);
    if (n > RING_CAP - (end - atomic_load(&ring->consumed))) return 0;
    size_t offset = end % RING_CAP;
    size_t first = RING_CAP - offset;
    if (first > n) first = n;
    memcpy(ring->bytes + offset, src, first);
    memcpy(ring->bytes, src + first, n - first);
    atomic_store(&ring->produced, end + n);
    return n;
}

static size_t pcm_pop(struct pcm_ring *ring, uint8_t *dst, size_t n, int require_full) {
    uint64_t begin = atomic_load(&ring->consumed);
    size_t available = atomic_load(&ring->produced) - begin;
    if (available < n) {
        if (require_full) return 0;
        n = available;
    }
    size_t offset = begin % RING_CAP;
    size_t first = RING_CAP - offset;
    if (first > n) first = n;
    memcpy(dst, ring->bytes + offset, first);
    memcpy(dst + first, ring->bytes, n - first);
    atomic_store(&ring->consumed, begin + n);
    return n;
}

// Only the render callback advances consumed. An interrupt atomically marks
// the old audio to discard without racing new writes from the control thread.
static size_t voice_render(struct pcm_ring *ring, uint64_t discard, uint8_t *dst, size_t n) {
    if (discard > atomic_load(&ring->consumed))
        atomic_store(&ring->consumed, discard);
    size_t used = pcm_pop(ring, dst, n, 0);
    memset(dst + used, 0, n - used);
    return used;
}
