"""Bounded metadata buffer, owned by the scanner's single execution thread."""

from collections import deque
from dataclasses import dataclass
import math
import time

from .metadata import Observation, normalize_mac


@dataclass(frozen=True)
class DeviceSnapshot:
    mac: str
    rssi: int | None
    channel: int | None
    timestamp: float
    frame_count: int
    history: tuple[Observation, ...]


@dataclass
class _Device:
    latest: Observation
    last_seen: float
    frame_count: int
    history: deque


class DeviceBuffer:
    def __init__(self, authorized_macs, infrastructure_macs=(), ttl_seconds=30,
                 history_size=30, clock=time.monotonic, discover=False, max_devices=256):
        self.discover = discover
        self.max_devices = max_devices
        self.dropped_devices = 0
        self.authorized = {normalize_mac(m) for m in authorized_macs}
        self.infrastructure = {normalize_mac(m) for m in infrastructure_macs}
        if (not self.authorized and not discover) or self.authorized & self.infrastructure:
            raise ValueError("Wymagana niepusta lista MAC testowych, rozłączna z infrastrukturą.")
        if isinstance(ttl_seconds, bool) or not math.isfinite(ttl_seconds) or ttl_seconds <= 0:
            raise ValueError("TTL musi być dodatnią, skończoną liczbą sekund.")
        if type(history_size) is not int or history_size < 1:
            raise ValueError("history_size musi być dodatnią liczbą całkowitą.")
        if type(max_devices) is not int or max_devices < 1:
            raise ValueError("max_devices musi być dodatnią liczbą całkowitą.")
        self.ttl_seconds = ttl_seconds
        self.history_size = history_size
        self.clock = clock
        self._devices = {}

    def add(self, observation, received_at=None):
        now = self.clock()
        self._prune(now)
        received_at = now if received_at is None else received_at
        if received_at > now or now - received_at >= self.ttl_seconds:
            return False
        mac = normalize_mac(observation.mac)
        if (not self.discover and mac not in self.authorized) or mac in self.infrastructure:
            return False
        observation = Observation(mac, observation.rssi, observation.channel, observation.timestamp)
        device = self._devices.get(mac)
        if device is None:
            if len(self._devices) >= self.max_devices:
                self.dropped_devices += 1
                return False
            device = _Device(observation, now, 0, deque(maxlen=self.history_size))
            self._devices[mac] = device
        if received_at < device.last_seen and device.frame_count:
            return False
        device.latest = observation
        device.last_seen = received_at
        device.frame_count += 1
        device.history.append((received_at, observation))
        return True

    def exclude(self, mac):
        mac = normalize_mac(mac)
        self.infrastructure.add(mac)
        self._devices.pop(mac, None)

    def clear(self):
        self._devices.clear()

    def window(self, start, end):
        self.prune()
        return {mac: tuple((at, observation) for at, observation in device.history if start <= at <= end)
                for mac, device in self._devices.items()}

    def _prune(self, now):
        for mac, device in list(self._devices.items()):
            if now - device.last_seen >= self.ttl_seconds:
                del self._devices[mac]
                continue
            while device.history and now - device.history[0][0] >= self.ttl_seconds:
                device.history.popleft()

    def prune(self):
        self._prune(self.clock())

    def snapshot(self):
        self.prune()
        return tuple(
            DeviceSnapshot(mac, device.latest.rssi, device.latest.channel,
                           device.latest.timestamp, device.frame_count,
                           tuple(observation for _, observation in device.history))
            for mac, device in sorted(self._devices.items())
        )
