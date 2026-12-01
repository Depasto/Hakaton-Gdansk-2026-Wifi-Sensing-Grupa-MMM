"""Motion-gated windows on the host's monotonic clock."""
from dataclasses import dataclass, field
import math
import time

from .device_buffer import DeviceBuffer
from .group_engine import GroupResult, propose_group
from .metadata import normalize_mac


@dataclass(frozen=True)
class SessionSettings:
    pre_seconds: float = 4
    post_seconds: float = 6
    quiet_seconds: float = 2
    cooldown_seconds: float = 3
    csi_timeout_seconds: float = 2
    motion_frames: int = 2
    min_samples: int = 6
    min_bins: int = 3
    min_span_seconds: float = 2
    bin_seconds: float = 1
    min_peak_rssi: float = -65
    min_change_db: float = 4
    max_median_gap_db: float = 18
    min_correlation: float = 0.6
    rssi_offsets: dict = field(default_factory=dict)

    def __post_init__(self):
        for name in ("pre_seconds", "post_seconds", "quiet_seconds", "cooldown_seconds",
                     "csi_timeout_seconds", "min_span_seconds", "bin_seconds", "min_change_db", "max_median_gap_db"):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} musi być dodatnią, skończoną liczbą.")
        for name, minimum in (("motion_frames", 1), ("min_samples", 3), ("min_bins", 3)):
            if type(getattr(self, name)) is not int or getattr(self, name) < minimum:
                raise ValueError(f"{name} musi być liczbą całkowitą >= {minimum}.")
        for name, low, high in (("min_peak_rssi", -127, 0), ("min_correlation", 0, 1)):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"{name} poza zakresem {low}–{high}.")
        if not isinstance(self.rssi_offsets, dict):
            raise ValueError("rssi_offsets musi być mapą MAC: korekta dB.")
        offsets = {}
        for mac, offset in self.rssi_offsets.items():
            if type(offset) not in (int, float) or not math.isfinite(offset) or abs(offset) > 40:
                raise ValueError("Korekta RSSI musi być skończona i w zakresie ±40 dB.")
            offsets[normalize_mac(mac)] = offset
        object.__setattr__(self, "rssi_offsets", offsets)


class SessionEngine:
    def __init__(self, settings, emit, infrastructure=(), clock=time.monotonic):
        self.settings, self.emit, self.clock = settings, emit, clock
        self.buffer = DeviceBuffer([], infrastructure, discover=True, history_size=1024, max_devices=256,
                                   ttl_seconds=settings.pre_seconds + settings.post_seconds + 5, clock=clock)
        self.active = None
        self.sequence = 0
        self.last_csi = None
        self.link_key = None
        self.last_esp_timestamp = None
        self.quiet_since = None
        self.motion_since = None
        self.motion_count = 0
        self.armed = False
        self.cooldown_until = 0

    def observe(self, observation, received_at=None):
        dropped = self.buffer.dropped_devices
        self.buffer.add(observation, received_at)
        if self.buffer.dropped_devices != dropped:
            self.invalidate("Przekroczono limit 256 urządzeń w RAM.")

    def invalidate(self, reason):
        if self.armed and self.active is None:
            self.emit("unavailable", None, GroupResult((), "insufficient", reason))
        if self.active is not None:
            session = self.active
            self.active = None
            self.emit("result", session["id"], GroupResult((), "insufficient", reason))
        self.armed = False
        self.quiet_since = self.motion_since = None
        self.motion_count = 0
        self.buffer.clear()

    def detection(self, link_key, esp_timestamp, states):
        now = self.clock()
        if (self.link_key != link_key or
                (self.last_esp_timestamp is not None and esp_timestamp <= self.last_esp_timestamp)):
            self.invalidate("Zmiana sesji lub restart ESP; wymagane ponowne ustabilizowanie detektora.")
        self.link_key, self.last_esp_timestamp, self.last_csi = link_key, esp_timestamp, now
        if len(states) != 2 or any(state not in ("quiet", "motion") for state in states):
            self.invalidate("Detektor nie jest gotowy: " + ", ".join(states))
            return
        if "motion" not in states:
            self.motion_since, self.motion_count = None, 0
            if self.quiet_since is None:
                self.quiet_since = now
            if not self.armed and self.active is None and now >= self.cooldown_until and now - self.quiet_since >= self.settings.quiet_seconds:
                self.armed = True
                self.emit("ready", None, None)
            return
        self.quiet_since = None
        if not self.armed or self.active is not None:
            return
        if self.motion_since is None:
            self.motion_since = now
        self.motion_count += 1
        if self.motion_count >= self.settings.motion_frames:
            self.sequence += 1
            trigger = self.motion_since
            self.active = {"id": self.sequence, "trigger": trigger,
                           "end": trigger + self.settings.post_seconds}
            self.armed = False
            self.emit("motion", self.sequence, None)

    def tick(self):
        now = self.clock()
        self.buffer.prune()
        if self.last_csi is not None and now - self.last_csi > self.settings.csi_timeout_seconds:
            self.invalidate("Przerwa w odbiorze CSI; wynik przejścia jest niewiarygodny.")
            self.last_csi = None
        if self.active is not None and now >= self.active["end"]:
            session, self.active = self.active, None
            window = self.buffer.window(session["trigger"] - self.settings.pre_seconds, session["end"])
            result = propose_group(window, session["trigger"], self.settings)
            self.cooldown_until = now + self.settings.cooldown_seconds
            self.emit("result", session["id"], result)
