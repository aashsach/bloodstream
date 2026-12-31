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

// Continuous mode has one control thread and two independent system callback
// queues. Stop output synchronously on barge-in without interrupting capture.
#include "duplex.h"
#include <signal.h>

static struct {
    AudioQueueRef mic, speaker;
    AudioUnit voice;
    atomic_uint_fast64_t discard;
    AudioQueueBufferRef output_buffers[QUEUE_DEPTH];
    size_t inflight[QUEUE_DEPTH];
    struct pcm_ring input, output;
    atomic_uint_fast64_t played;
    atomic_int failed, resetting, closing;
    int started;
    struct sigaction previous;
} duplex;

static volatile sig_atomic_t stop_requested;

static void request_stop(int signo) {
    (void)signo;
    stop_requested = 1;
}

static void on_mic(void *ctx, AudioQueueRef queue, AudioQueueBufferRef buffer,
                   const AudioTimeStamp *time, UInt32 count,
                   const AudioStreamPacketDescription *packets) {
    if (atomic_load(&duplex.closing)) return;
    size_t n = buffer->mAudioDataByteSize;
    if (n % 2 || pcm_push(&duplex.input, buffer->mAudioData, n) != n ||
        AudioQueueEnqueueBuffer(queue, buffer, 0, NULL)) {
        atomic_store(&duplex.failed, 1);
    }
}

static void refill(AudioQueueRef queue, AudioQueueBufferRef buffer) {
    size_t *bytes = buffer->mUserData;
    // Count only audio actually returned by the device, excluding silence.
    atomic_fetch_add(&duplex.played, *bytes);
    *bytes = pcm_pop(&duplex.output, buffer->mAudioData, PLAY_FRAME, 0);
    memset((uint8_t *)buffer->mAudioData + *bytes, 0, PLAY_FRAME - *bytes);
    buffer->mAudioDataByteSize = PLAY_FRAME;
    if (AudioQueueEnqueueBuffer(queue, buffer, 0, NULL)) atomic_store(&duplex.failed, 1);
}

static void on_speaker(void *ctx, AudioQueueRef queue, AudioQueueBufferRef buffer) {
    if (!atomic_load(&duplex.resetting) && !atomic_load(&duplex.closing))
        refill(queue, buffer);
}

// Feed both directions through one voice-processing unit. Its render path
// supplies the echo reference for the microphone path. Neither callback
// allocates, waits for the network or calls back into Blood.
static OSStatus voice_input(void *ctx, AudioUnitRenderActionFlags *flags,
                            const AudioTimeStamp *stamp, UInt32 bus, UInt32 frames,
                            AudioBufferList *unused) {
    (void)ctx; (void)unused;
    if (atomic_load(&duplex.closing) || !frames) return noErr;
    AudioBufferList list = {.mNumberBuffers = 1, .mBuffers = {{1, frames * 2, NULL}}};
    OSStatus err = AudioUnitRender(duplex.voice, flags, stamp, bus, frames, &list);
    AudioBuffer *b = &list.mBuffers[0];
    if (err || !b->mData || b->mDataByteSize != frames * 2 ||
        pcm_push(&duplex.input, b->mData, frames * 2) != frames * 2)
        atomic_store(&duplex.failed, 1);
    return err;
}

static OSStatus voice_output(void *ctx, AudioUnitRenderActionFlags *flags,
                             const AudioTimeStamp *stamp, UInt32 bus, UInt32 frames,
                             AudioBufferList *list) {
    (void)ctx; (void)flags; (void)stamp; (void)bus;
    if (!frames) return noErr;
    if (!list || list->mNumberBuffers != 1 || !list->mBuffers[0].mData ||
        list->mBuffers[0].mDataByteSize < frames * 2) {
        atomic_store(&duplex.failed, 1);
        return kAudio_ParamError;
    }
    AudioBuffer *b = &list->mBuffers[0];
    b->mDataByteSize = frames * 2;
    // The previous render block has left the queue. Do not mark the block
    // we're about to fill as played until the next callback.
    atomic_store(&duplex.played, atomic_load(&duplex.output.consumed));
    voice_render(&duplex.output, atomic_load(&duplex.discard), b->mData, frames * 2);
    return noErr;
}

static OSStatus start_voice(void) {
    AudioComponentDescription desc = {
        .componentType = kAudioUnitType_Output,
        .componentSubType = kAudioUnitSubType_VoiceProcessingIO,
        .componentManufacturer = kAudioUnitManufacturer_Apple,
    };
    AudioComponent component = AudioComponentFindNext(NULL, &desc);
    if (!component) return -1;
    OSStatus err = AudioComponentInstanceNew(component, &duplex.voice);
    if (err) return err;
    AudioUnit unit = duplex.voice;
    UInt32 enabled = 1, bypass = 0;
    AudioStreamBasicDescription pcm = format(24000);
    AURenderCallbackStruct input = {voice_input, NULL}, output = {voice_output, NULL};
#define SET_VOICE(property, scope, bus, value) do { \
    err = AudioUnitSetProperty(unit, property, scope, bus, &(value), sizeof(value)); \
    if (err) return err; \
} while (0)
    SET_VOICE(kAudioOutputUnitProperty_EnableIO, kAudioUnitScope_Input, 1, enabled);
    SET_VOICE(kAudioOutputUnitProperty_EnableIO, kAudioUnitScope_Output, 0, enabled);
    SET_VOICE(kAudioUnitProperty_StreamFormat, kAudioUnitScope_Output, 1, pcm);
    SET_VOICE(kAudioUnitProperty_StreamFormat, kAudioUnitScope_Input, 0, pcm);
    SET_VOICE(kAudioOutputUnitProperty_SetInputCallback, kAudioUnitScope_Global, 1, input);
    SET_VOICE(kAudioUnitProperty_SetRenderCallback, kAudioUnitScope_Input, 0, output);
    SET_VOICE(kAUVoiceIOProperty_BypassVoiceProcessing, kAudioUnitScope_Global, 1, bypass);
#undef SET_VOICE
    err = AudioUnitInitialize(unit);
    if (err) return err;
    return AudioOutputUnitStart(unit);
}

void bloodstream_duplex_close(void) {
    if (!duplex.mic && !duplex.speaker && !duplex.voice) return;
    atomic_store(&duplex.closing, 1);
    if (duplex.voice) {
        AudioOutputUnitStop(duplex.voice);
        AudioUnitUninitialize(duplex.voice);
        AudioComponentInstanceDispose(duplex.voice);
    }
    if (duplex.mic) AudioQueueDispose(duplex.mic, true);
    if (duplex.speaker) AudioQueueDispose(duplex.speaker, true);
    sigaction(SIGINT, &duplex.previous, NULL);
    memset(&duplex, 0, sizeof(duplex));
}

int32_t bloodstream_duplex_open(int32_t voice) {
    if (duplex.mic || duplex.speaker || duplex.voice) return -1;
    stop_requested = 0;
    struct sigaction action = {.sa_handler = request_stop};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGINT, &action, &duplex.previous)) return -1;
    if (voice) {
        OSStatus status = start_voice();
        if (status) {
            if (duplex.voice) bloodstream_duplex_close();
            else sigaction(SIGINT, &duplex.previous, NULL);
        }
        return status;
    }
    AudioStreamBasicDescription in = format(16000), out = format(24000);
    OSStatus err = AudioQueueNewInput(&in, on_mic, NULL, NULL, NULL, 0, &duplex.mic);
    if (err) {
        sigaction(SIGINT, &duplex.previous, NULL);
        return err;
    }
    err = AudioQueueNewOutput(&out, on_speaker, NULL, NULL, NULL, 0, &duplex.speaker);
    for (int i = 0; i < QUEUE_DEPTH && !err; i++) {
        AudioQueueBufferRef mic_buffer;
        err = AudioQueueAllocateBuffer(duplex.mic, MIC_FRAME, &mic_buffer);
        if (!err) err = AudioQueueEnqueueBuffer(duplex.mic, mic_buffer, 0, NULL);
        if (!err) err = AudioQueueAllocateBuffer(duplex.speaker, PLAY_FRAME, &duplex.output_buffers[i]);
        if (!err) duplex.output_buffers[i]->mUserData = &duplex.inflight[i];
    }
    if (!err) err = AudioQueueStart(duplex.mic, NULL);
    if (err) bloodstream_duplex_close();
    return err;
}

int32_t bloodstream_duplex_stopping(void) {
    return stop_requested != 0;
}

int32_t bloodstream_duplex_read(uint8_t *dst, size_t n) {
    if (duplex.voice) {
        if (n != PLAY_FRAME || atomic_load(&duplex.failed)) return -1;
        return pcm_pop(&duplex.input, dst, n, 1) == n ? 2 : 0;
    }
    if (!duplex.mic || n < MIC_FRAME || atomic_load(&duplex.failed)) return -1;
    return pcm_pop(&duplex.input, dst, MIC_FRAME, 1) == MIC_FRAME;
}

int32_t bloodstream_duplex_write(const uint8_t *src, size_t n) {
    if ((!duplex.speaker && !duplex.voice) || !n || n > RING_CAP || n % 2 || atomic_load(&duplex.failed)) return -1;
    if (pcm_push(&duplex.output, src, n) != n) return 0;
    if (!duplex.voice && !duplex.started) {
        for (int i = 0; i < QUEUE_DEPTH; i++) refill(duplex.speaker, duplex.output_buffers[i]);
        if (atomic_load(&duplex.failed) || AudioQueueStart(duplex.speaker, NULL)) return -1;
        duplex.started = 1;
    }
    return 1;
}

uint64_t bloodstream_duplex_queued(void) {
    return atomic_load(&duplex.output.produced) - atomic_load(&duplex.played);
}

int32_t bloodstream_duplex_pending(void) {
    if ((!duplex.speaker && !duplex.voice) || atomic_load(&duplex.failed)) return -1;
    return atomic_load(&duplex.played) != atomic_load(&duplex.output.produced);
}

int32_t bloodstream_duplex_interrupt(void) {
    if (duplex.voice) {
        atomic_store(&duplex.discard, atomic_load(&duplex.output.produced));
        return 0;
    }
    if (!duplex.speaker) return -1;
    if (!duplex.started) return 0;
    atomic_store(&duplex.resetting, 1);
    OSStatus err = AudioQueueStop(duplex.speaker, true);
    if (err) return err;
    duplex.started = 0;
    memset(duplex.inflight, 0, sizeof(duplex.inflight));
    uint64_t end = atomic_load(&duplex.output.produced);
    atomic_store(&duplex.output.consumed, end);
    atomic_store(&duplex.played, end);
    atomic_store(&duplex.resetting, 0);
    return 0;
}

#else
int32_t bloodstream_duplex_open(int32_t voice) { return -1; }
void bloodstream_duplex_close(void) {}
int32_t bloodstream_duplex_stopping(void) { return 1; }
int32_t bloodstream_duplex_read(uint8_t *dst, size_t n) { return -1; }
int32_t bloodstream_duplex_write(const uint8_t *src, size_t n) { return -1; }
uint64_t bloodstream_duplex_queued(void) { return 0; }
int32_t bloodstream_duplex_pending(void) { return -1; }
int32_t bloodstream_duplex_interrupt(void) { return -1; }
int32_t bloodstream_record(uint8_t *dst, size_t length) { return -1; }
int32_t bloodstream_play(const uint8_t *src, size_t length, uint32_t rate) { return -1; }
#endif
