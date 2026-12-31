// Synchronous, single-turn bridge. AudioQueue owns its buffers until disposal.
#include <stdint.h>
#include <stddef.h>
#ifdef __APPLE__
#include <AudioToolbox/AudioToolbox.h>
#include <stdatomic.h>
#include <string.h>
#include <unistd.h>

static AudioStreamBasicDescription format(uint32_t rate) {
    return (AudioStreamBasicDescription){
        .mSampleRate = rate, .mFormatID = kAudioFormatLinearPCM,
        .mFormatFlags = kLinearPCMFormatFlagIsSignedInteger | kLinearPCMFormatFlagIsPacked,
        .mBytesPerPacket = 2, .mFramesPerPacket = 1, .mBytesPerFrame = 2,
        .mChannelsPerFrame = 1, .mBitsPerChannel = 16
    };
}

struct capture {
    uint8_t *dst;
    size_t length, used;
    atomic_int status;
};

static void input(void *ctx, AudioQueueRef queue, AudioQueueBufferRef buffer,
                  const AudioTimeStamp *time, UInt32 count,
                  const AudioStreamPacketDescription *packets) {
    struct capture *c = ctx;
    if (atomic_load(&c->status)) return;
    size_t n = buffer->mAudioDataByteSize;
    if (n > c->length - c->used) n = c->length - c->used;
    memcpy(c->dst + c->used, buffer->mAudioData, n);
    c->used += n;
    if (c->used == c->length) atomic_store(&c->status, 1);
    else if (AudioQueueEnqueueBuffer(queue, buffer, 0, NULL)) atomic_store(&c->status, -1);
}

int32_t bloodstream_record(uint8_t *dst, size_t length) {
    if (!length || length > 32000 * 60 || length % 2) return -1;
    struct capture capture = {.dst = dst, .length = length, .status = 0};
    AudioStreamBasicDescription fmt = format(16000);
    AudioQueueRef queue;
    OSStatus err = AudioQueueNewInput(&fmt, input, &capture, NULL, NULL, 0, &queue);
    if (err) return err;
    for (int i = 0; i < 3; i++) {
        AudioQueueBufferRef buffer;
        err = AudioQueueAllocateBuffer(queue, 640, &buffer); // 20 ms
        if (err) break;
        err = AudioQueueEnqueueBuffer(queue, buffer, 0, NULL);
        if (err) break;
    }
    if (!err) err = AudioQueueStart(queue, NULL);
    if (!err) {
        for (size_t i = 0; i < length / 320 + 500 && !atomic_load(&capture.status); i++)
            usleep(10000);
        if (atomic_load(&capture.status) != 1) err = -1;
    }
    AudioQueueDispose(queue, true);
    return err;
}

static void output(void *ctx, AudioQueueRef queue, AudioQueueBufferRef buffer) {
    // The complete reply is enqueued before playback.
}

int32_t bloodstream_play(const uint8_t *src, size_t length, uint32_t rate) {
    if ((rate != 16000 && rate != 24000) || !length || length % 2 || length > rate * 120)
        return -1;
    AudioStreamBasicDescription fmt = format(rate);
    AudioQueueRef queue;
    OSStatus err = AudioQueueNewOutput(&fmt, output, NULL, NULL, NULL, 0, &queue);
    if (err) return err;
    AudioQueueBufferRef buffer;
    err = AudioQueueAllocateBuffer(queue, (UInt32)length, &buffer);
    if (!err) {
        memcpy(buffer->mAudioData, src, length);
        buffer->mAudioDataByteSize = (UInt32)length;
        err = AudioQueueEnqueueBuffer(queue, buffer, 0, NULL);
    }
    if (!err) err = AudioQueueStart(queue, NULL);
    if (!err) err = AudioQueueStop(queue, false);
    if (!err) {
        UInt32 running = 1, size = sizeof(running);
        for (size_t i = 0; i < length * 50 / rate + 500 && running; i++) {
            usleep(10000);
            err = AudioQueueGetProperty(queue, kAudioQueueProperty_IsRunning, &running, &size);
            if (err) break;
        }
        if (running && !err) err = -1;
    }
    AudioQueueDispose(queue, true);
    return err;
}
#else
int32_t bloodstream_record(uint8_t *dst, size_t length) { return -1; }
int32_t bloodstream_play(const uint8_t *src, size_t length, uint32_t rate) { return -1; }
#endif
