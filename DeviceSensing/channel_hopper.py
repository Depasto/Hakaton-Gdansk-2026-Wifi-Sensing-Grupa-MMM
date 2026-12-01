"""Sequential, passive channel hopping. No active scans or transmissions."""

import math
import re
import time


def available_channels(phy_info):
    """Use enabled 2.4 GHz channels, including no-IR (receive-only allowed)."""
    channels = set()
    for line in phy_info.splitlines():
        match = re.search(r"\*\s+(\d+(?:\.\d+)?) MHz \[(\d+)\]", line)
        if match and "disabled" not in line:
            frequency, channel = float(match[1]), int(match[2])
            if 1 <= channel <= 13 and frequency == 2407 + 5 * channel:
                channels.add(channel)
    return sorted(channels)


class ChannelHopper:
    def __init__(self, interface, channels, dwell_seconds, command):
        if not channels or any(type(c) is not int or not 1 <= c <= 13 for c in channels):
            raise ValueError("Kanały muszą być liczbami całkowitymi 1–13.")
        if not math.isfinite(dwell_seconds) or dwell_seconds < 0.1:
            raise ValueError("Czas na kanale musi wynosić co najmniej 0.1 s.")
        self.interface = interface
        self.channels = tuple(dict.fromkeys(channels))
        self.dwell_seconds = dwell_seconds
        self.command = command

    def run(self, stop, listen, tick=lambda: None):
        """listen(channel, deadline) must honour stop and the monotonic deadline."""
        while not stop.is_set():
            for channel in self.channels:
                if stop.is_set():
                    return
                self.command("iw", "dev", self.interface, "set", "channel", str(channel), "HT20")
                listen(channel, time.monotonic() + self.dwell_seconds)
                tick()
