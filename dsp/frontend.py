"""One stateful, single-threaded voice front end per duplex stream."""

from collections import deque

import numpy as np
from silero_vad_lite import SileroVAD

RATE = 16000
N = 512  # Silero processes 32 ms at a time.
DEVICE_RATE = 48000
BLOCK = 3 * N


class Downsample:
    """Causal FIR with a 7 kHz cutoff before 3:1 decimation."""

    def __init__(self):
        t = np.arange(-48, 49)
        h = np.sinc(t * 14000 / DEVICE_RATE) * np.hamming(len(t))
        self.h = h / h.sum()
        self.history = np.zeros(len(t) - 1)

    def process(self, samples):
        x = np.concatenate((self.history, samples))
        self.history[:] = x[-len(self.history) :]
        return np.convolve(x, self.h, mode="valid")[::3]


class EchoCanceller:
    """Partitioned frequency-domain normalized LMS with a 256 ms echo tail."""

    def __init__(self):
        self.reference = np.zeros((8, N + 1), dtype=complex)
        self.weights = np.zeros_like(self.reference)
        self.previous = np.zeros(N)

    def process(self, mic, played, freeze=False):
        self.reference[1:] = self.reference[:-1]
        self.reference[0] = np.fft.rfft(np.concatenate((self.previous, played)))
        self.previous[:] = played
        # Overlap-save: the first half is contaminated by circular convolution.
        echo = np.fft.irfft((self.reference * self.weights).sum(axis=0))[N:]
        residual = mic - echo
        power = (np.abs(self.reference) ** 2).sum(axis=0)
        if not freeze and power.mean() > 0.01:
            error = np.fft.rfft(np.pad(residual, (N, 0)))
            update = self.reference.conj() * (error / (power + 0.01))
            # Keep each filter partition causal and within its own time span.
            taps = np.fft.irfft(update)
            taps[:, N:] = 0
            self.weights += 0.6 * np.fft.rfft(taps)
        return residual


class Suppressor:
    """Spectral subtraction with 50% overlap-add and a bounded gain floor."""

    def __init__(self):
        self.window = np.sqrt(np.hanning(2 * N + 1)[:-1])
        self.previous = np.zeros(N)
        self.tail = np.zeros(N)
        self.noise = np.zeros(N + 1)

    def process(self, mic, freeze=False):
        spectrum = np.fft.rfft(np.concatenate((self.previous, mic)) * self.window)
        self.previous[:] = mic
        power = np.abs(spectrum) ** 2
        if not freeze:
            self.noise += 0.08 * (power - self.noise)
        gain = np.sqrt(np.maximum(0.06, 1 - 1.4 * self.noise / (power + 1e-10)))
        out = np.fft.irfft(spectrum * gain) * self.window
        result = out[:N] + self.tail
        self.tail = out[N:]
        return result


class FrontEnd:
    def __init__(self, echo=True, suppress=True):
        self.mic = Downsample()
        self.reference = Downsample()
        self.echo = EchoCanceller() if echo else None
        self.suppress = Suppressor() if suppress else None
        self.vad = SileroVAD(RATE)
        self.hold = 0

    def process(self, microphone, played):
        samples = self.mic.process(microphone)
        if self.echo:
            samples = self.echo.process(
                samples, self.reference.process(played), self.hold > 0
            )
        if self.suppress:
            samples = self.suppress.process(samples, self.hold > 0)
        signal = np.clip(samples, -1, 1).astype(np.float32)
        confidence = self.vad.process(memoryview(signal))
        # Pause adaptation during probable near-end speech, including short gaps.
        self.hold = 6 if confidence > 0.35 else max(0, self.hold - 1)
        return (signal * 32767).astype("<i2").tobytes(), confidence


class Turns:
    """Return speech onset, PCM to transmit, and the explicit turn boundary."""

    def __init__(self, threshold=0.5, quiet_frames=16):
        self.threshold = threshold
        self.quiet_frames = quiet_frames
        self.preroll = deque(maxlen=8)
        self.active = False
        self.speech = self.quiet = self.length = 0

    def step(self, frame, probability):
        if not self.active:
            self.preroll.append(frame)
            self.speech = self.speech + 1 if probability >= self.threshold else 0
            if self.speech < 2:
                return False, b"", False
            self.active = True
            payload = b"".join(self.preroll)
            self.length = len(self.preroll)
            self.preroll.clear()
            return True, payload, False

        self.length += 1
        self.quiet = self.quiet + 1 if probability < self.threshold * 0.7 else 0
        # Leave headroom below the server's 60-second input limit.
        if self.quiet >= self.quiet_frames or self.length >= 1800:
            self.active = False
            self.speech = self.quiet = self.length = 0
            return False, frame, True
        return False, frame, False
