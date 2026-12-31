// Standalone real-model test. No microphone, Python or provider credentials.
#include "silero.c"
#include <assert.h>
#include <math.h>

static void utterance(int emit) {
    const double tau = 6.283185307179586;
    uint8_t pcm[FRAME * 2] = {0};
    int peak = 0, score = 0;
    double phase = 0;
    for (size_t n = 0; n < 110; ++n) {
        for (size_t i = 0; i < FRAME; ++i) {
            double t = (n * FRAME + i) / 16000.0;
            double freq = 110 + 10 * sin(7 * t) + 16 * t;
            double centers[] = {700 + 120 * sin(16 * t), 1300 + 230 * cos(9 * t), 2400};
            phase += tau * freq / 16000;
            double value = 0;
            // Synthetic voiced vowel with shifting pitch and formant filters.
            if (n < 32) {
                for (int k = 1; k <= 34; ++k) {
                    double gain = 0.15;
                    for (int a = 0; a < 3; ++a) {
                        double d = (k * freq - centers[a]) / 100;
                        gain += exp(-d * d);
                    }
                    value += gain * sin(k * phase) / sqrt(k);
                }
            }
            int16_t sample = (int16_t)(value * 0.06 * (1 - cos(tau * 4 * t)) * 32767);
            pcm[2 * i] = (uint8_t)sample;
            pcm[2 * i + 1] = (uint8_t)((uint16_t)sample >> 8);
        }
        if (emit) assert(fwrite(pcm, 1, sizeof pcm, stdout) == sizeof pcm);
        score = bloodstream_silero_score(pcm, sizeof pcm);
        assert(score >= 0 && score <= 1000);
        assert(vad.used == ((n + 1) * FRAME) % WINDOW);
        if (!n) assert(score == 0);
        if (n < 32 && score > peak) peak = score;
    }
    fprintf(stderr, "Silero vowel peak %d/1000, final silence %d/1000\n", peak, score);
    assert(peak > 700 && score < 100);
}

int main(int argc, char **argv) {
    assert(argc == 2 || (argc == 3 && !strcmp(argv[2], "--pcm")));
    assert(bloodstream_silero_open((const uint8_t *)"relative", 8) < 0);
    assert(bloodstream_silero_open((const uint8_t *)argv[1], strlen(argv[1])) == 0);
    assert(bloodstream_silero_score(NULL, 0) < 0);
    utterance(argc == 3);
    bloodstream_silero_reset();
    utterance(0);
    bloodstream_silero_close();
    assert(bloodstream_silero_score(NULL, 0) < 0);
    return 0;
}
