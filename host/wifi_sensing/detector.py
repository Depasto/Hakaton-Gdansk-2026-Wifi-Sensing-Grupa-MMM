"""Experimental baseline: variance of normalized, rolling-median-filtered LLTF amplitudes."""
from collections import deque
from dataclasses import dataclass
import numpy as np
from .protocol import Frame


def complex_csi(frame: Frame) -> np.ndarray:
    iq = np.frombuffer(frame.csi_data, dtype=np.int8).astype(np.float64).reshape(-1, 2)
    values = iq[:, 1] + 1j * iq[:, 0]
    if frame.first_word_invalid:
        values[:2] = complex(float("nan"), float("nan"))
    return values


@dataclass(frozen=True)
class Detection:
    score: float | None
    threshold: float | None
    state: str


class MotionDetector:
    def __init__(self, window: int = 20, calibration: int = 100, multiplier: float = 6.0, median: int = 5):
        if window < 2 or calibration < 10 or not np.isfinite(multiplier) or multiplier <= 0 or median < 1:
            raise ValueError("window >= 2, calibration >= 10, multiplier > 0, median >= 1 required")
        self.window = deque(maxlen=window)
        # Causal rolling median per subcarrier over the last `median` normalized
        # frames; removes single-packet spikes before the variance is computed.
        self.median = deque(maxlen=median)
        self.calibration = calibration
        self.multiplier = multiplier
        self.baseline: list[float] = []
        self.threshold: float | None = None
        self.last_timestamp: int | None = None
        self.last_shape: tuple | None = None
        self.period_us: float | None = None

    def update(self, frame: Frame) -> Detection:
        amplitude = np.abs(complex_csi(frame))
        # LLTF bins: 0..31, -32..-1. Exclude DC, guard bands and the first word
        # consistently, even when first_word_invalid changes between packets.
        if len(amplitude) == 64:
            amplitude = amplitude[np.r_[2:27, 38:64]]
        else:
            amplitude = amplitude[2:]
        if not len(amplitude) or not np.all(np.isfinite(amplitude)) or np.median(amplitude) <= 0:
            self.window.clear()
            self.median.clear()
            return Detection(None, self.threshold, "invalid")
        if (self.last_timestamp is not None and frame.timestamp_us <= self.last_timestamp) or (
                self.last_shape is not None and amplitude.shape != self.last_shape):
            self.window.clear()
            self.median.clear()
            self.baseline.clear()
            self.threshold = None
            self.period_us = None
        elif self.last_timestamp is not None:
            gap = frame.timestamp_us - self.last_timestamp
            if self.period_us is None:
                self.period_us = float(gap)
            elif gap > max(1_000_000, 3 * self.period_us):
                self.window.clear()
                self.median.clear()
            else:
                self.period_us = 0.8 * self.period_us + 0.2 * gap
        self.last_timestamp = frame.timestamp_us
        self.last_shape = amplitude.shape
        self.median.append(amplitude / np.median(amplitude))
        if len(self.median) < self.median.maxlen:
            return Detection(None, self.threshold, "warming_up")
        self.window.append(np.median(np.stack(self.median), axis=0))
        if len(self.window) < self.window.maxlen:
            return Detection(None, self.threshold, "warming_up")
        score = float(np.mean(np.var(np.stack(self.window), axis=0)))
        if self.threshold is None:
            self.baseline.append(score)
            if len(self.baseline) >= self.calibration:
                center = float(np.median(self.baseline))
                mad = float(np.median(np.abs(np.asarray(self.baseline) - center)))
                self.threshold = max(1e-4, center + self.multiplier * max(1e-5, 1.4826 * mad))
            return Detection(score, self.threshold, "calibrating")
        return Detection(score, self.threshold, "motion" if score > self.threshold else "quiet")
