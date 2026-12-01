"""One movement verdict from every active link, however many satellites there are.

Each link direction keeps its own calibrated MotionDetector. Its score is turned
into a ratio score/threshold (1.0 = exactly at its own threshold). The two
directions of one link see the same radio path, so their ratios are averaged
(geometric mean, which damps single-direction noise). Links cover different
parts of the room, so the fused score is the maximum over active links: an extra
satellite only adds coverage and never dilutes a link that sees movement.

Time is taken from the mother's clock (timestamp of frames received by the
mother), which is common to all links. A link that has not reported for
`stale_s` seconds, or went offline, stops taking part. Links still calibrating
are ignored while any other link is calibrated, so a satellite joining mid-run
does not switch the verdict back to calibration.
"""
from dataclasses import dataclass
import math

from .multi import MultiDetector
from .protocol import OFFLINE, Frame


@dataclass(frozen=True)
class FusedResult:
    time_s: float
    score: float | None  # max over links of score/threshold; > 1 means movement
    state: str  # "motion", "quiet" or "calibrating"
    results: list  # per-direction Detection of the link that produced this pair


class FusedDetector:
    def __init__(self, window=20, calibration=100, multiplier=6.0, median=5, stale_s=1.5):
        self.multi = MultiDetector(window, calibration, multiplier, median)
        self.stale_s = stale_s
        self.links: dict[tuple, tuple[float, float | None]] = {}
        self.last_raw: int | None = None
        self.offset = 0.0
        self.time_s = 0.0

    def status(self, frame: Frame) -> None:
        self.multi.status(frame)
        if frame.frame_type == OFFLINE:
            self.links.pop(frame.link_key, None)

    def _clock(self, raw_us: int) -> float:
        if self.last_raw is None:
            self.offset = -raw_us / 1e6
        elif raw_us < self.last_raw:  # Mother restarted: keep the axis monotonic.
            self.offset = self.time_s + 0.05 - raw_us / 1e6
        self.last_raw = raw_us
        self.time_s = max(self.time_s, raw_us / 1e6 + self.offset)
        return self.time_s

    def update(self, pair: tuple[Frame, Frame]) -> FusedResult:
        results = self.multi.update(pair)
        now = self._clock(pair[1].timestamp_us)
        ratios = [r.score / r.threshold for r in results
                  if r.score is not None and r.threshold and r.state in ("motion", "quiet")]
        link = math.exp(sum(math.log(max(r, 1e-9)) for r in ratios) / len(ratios)) if ratios else None
        self.links[pair[0].link_key] = (now, link)
        for key in [k for k, (seen, _) in self.links.items() if now - seen > self.stale_s]:
            del self.links[key]
        active = [ratio for _, ratio in self.links.values() if ratio is not None]
        if not active:
            return FusedResult(now, None, "calibrating", results)
        score = max(active)
        return FusedResult(now, score, "motion" if score > 1 else "quiet", results)
