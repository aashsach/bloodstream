// Optional silero-vad-lite 0.4.0 C API. The controller thread owns the native
// detector. No model or dynamic library work runs on the audio callback.
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#ifdef __APPLE__
#define SILERO_LIBRARY "/data/silero_vad_lite.dylib"
#else
#define SILERO_LIBRARY "/data/silero_vad_lite.so"
#endif

enum { WINDOW = 512, FRAME = 320 };

struct detector {
    void *library;
    void *model;
    void (*destroy)(void *);
    void (*reset)(void *);
    float (*process)(void *, float *, size_t);
    float samples[WINDOW];
    size_t used;
    int32_t score;
};

static _Thread_local struct detector vad;

void bloodstream_silero_close(void) {
    if (vad.model) vad.destroy(vad.model);
    if (vad.library) dlclose(vad.library);
    vad = (struct detector){0};
}

void bloodstream_silero_reset(void) {
    if (vad.model) vad.reset(vad.model);
    vad.used = 0;
    vad.score = 0;
}

int32_t bloodstream_silero_open(const uint8_t *root, size_t length) {
    if (vad.model || !root || length < 1 || length > 4000 ||
        root[0] != '/' || memchr(root, 0, length))
        return -1;
    char library[4096], model[4096];
    snprintf(library, sizeof library, "%.*s" SILERO_LIBRARY, (int)length, (const char *)root);
    snprintf(model, sizeof model, "%.*s/data/silero_vad.onnx", (int)length, (const char *)root);
    vad.library = dlopen(library, RTLD_NOW | RTLD_LOCAL);
    if (!vad.library) return -2;
    void *(*create)(const char *, int) = dlsym(vad.library, "SileroVAD_new");
    size_t (*window)(void *) = dlsym(vad.library, "SileroVAD_get_window_size_samples");
    vad.destroy = dlsym(vad.library, "SileroVAD_delete");
    vad.reset = dlsym(vad.library, "SileroVAD_reset");
    vad.process = dlsym(vad.library, "SileroVAD_process");
    if (create && window && vad.destroy && vad.reset && vad.process) {
        vad.model = create(model, 16000);
        if (vad.model && window(vad.model) == WINDOW) return 0;
    }
    bloodstream_silero_close();
    return -3;
}

// Consume every sample exactly once. Retain the last score until another
// full 32 ms window is available. Probability is in thousandths.
int32_t bloodstream_silero_score(const uint8_t *pcm, size_t length) {
    if (!vad.model || !pcm || length != FRAME * 2) return -1;
    for (size_t i = 0; i < length; i += 2) {
        int16_t sample = (int16_t)(pcm[i] | (pcm[i + 1] << 8));
        vad.samples[vad.used++] = sample / 32768.0f;
        if (vad.used == WINDOW) {
            float p = vad.process(vad.model, vad.samples, WINDOW);
            vad.used = 0;
            if (!(p >= 0 && p <= 1)) return -1;
            vad.score = (int32_t)(p * 1000.0f + 0.5f);
        }
    }
    return vad.score;
}
