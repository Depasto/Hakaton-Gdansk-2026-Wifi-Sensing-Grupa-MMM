"""Variance of normalized LLTF amplitudes with a causal median score filter."""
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
    def __init__(self, window: int = 20, calibration: int = 100, multiplier: float = 8.0,
                 median_window: int = 3):
        if window < 2 or calibration < 10 or not np.isfinite(multiplier) or multiplier <= 0:
            raise ValueError("window >= 2, calibration >= 10, multiplier > 0 required")
        if type(median_window) is not int or median_window < 1 or median_window % 2 == 0:
            raise ValueError("median_window must be a positive odd integer (1 disables filtering)")
        self.window = deque(maxlen=window)
        self.scores = deque(maxlen=median_window)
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
            self.scores.clear()
            return Detection(None, self.threshold, "invalid")
        if (self.last_timestamp is not None and frame.timestamp_us <= self.last_timestamp) or (
                self.last_shape is not None and amplitude.shape != self.last_shape):
            self.window.clear()
            self.scores.clear()
            self.baseline.clear()
            self.threshold = None
            self.period_us = None
        elif self.last_timestamp is not None:
            gap = frame.timestamp_us - self.last_timestamp
            if self.period_us is None:
                self.period_us = float(gap)
            elif gap > max(1_000_000, 3 * self.period_us):
                self.window.clear()
                self.scores.clear()
            else:
                self.period_us = 0.8 * self.period_us + 0.2 * gap
        self.last_timestamp = frame.timestamp_us
        self.last_shape = amplitude.shape
        self.window.append(amplitude / np.median(amplitude))
        if len(self.window) < self.window.maxlen:
            return Detection(None, self.threshold, "warming_up")
        self.scores.append(float(np.mean(np.var(np.stack(self.window), axis=0))))
        # Use the same filtered score for calibration, the plot and motion
        # decisions. Wait for a full window; no padding or future samples.
        if len(self.scores) < self.scores.maxlen:
            return Detection(None, self.threshold, "warming_up")
        score = float(np.median(self.scores))
        if self.threshold is None:
            self.baseline.append(score)
            if len(self.baseline) >= self.calibration:
                center = float(np.median(self.baseline))
                mad = float(np.median(np.abs(np.asarray(self.baseline) - center)))
                self.threshold = max(1e-4, center + self.multiplier * max(1e-5, 1.4826 * mad))
            return Detection(score, self.threshold, "calibrating")
        return Detection(score, self.threshold, "motion" if score > self.threshold else "quiet")
