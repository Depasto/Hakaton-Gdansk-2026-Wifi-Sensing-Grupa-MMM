"""Independent calibration and device state for each satellite and mother session."""
from collections import OrderedDict
from .detector import MotionDetector
from .protocol import Frame, ONLINE, OFFLINE


class MultiDetector:
    def __init__(self, window=20, calibration=100, multiplier=8.0, median_window=3):
        # Validate options even before the first measurement arrives.
        MotionDetector(window, calibration, multiplier, median_window)
        self.options = window, calibration, multiplier, median_window
        self.detectors: OrderedDict[tuple, list[MotionDetector]] = OrderedDict()
        self.devices: OrderedDict[tuple, tuple[int, int]] = OrderedDict()

    def status(self, frame: Frame) -> None:
        if frame.frame_type not in (ONLINE, OFFLINE):
            return
        key = frame.link_key
        previous = self.devices.get(key)
        if frame.frame_type == OFFLINE or (previous is not None and previous != (ONLINE, frame.seq_id)):
            self.detectors.pop(key, None)
        self.devices[key] = frame.frame_type, frame.seq_id
        self.devices.move_to_end(key)
        if len(self.devices) > 256:
            old, _ = self.devices.popitem(last=False)
            self.detectors.pop(old, None)

    def update(self, pair: tuple[Frame, Frame]):
        a, b = pair
        if a.link_key != b.link_key or a.seq_id != b.seq_id or a.rx_id != a.satellite_id or b.rx_id != 1:
            raise ValueError("Measurements belong to different exchanges or directions")
        key = a.link_key
        if key in self.detectors:
            previous_time = self.detectors[key][0].last_timestamp
            if previous_time is not None and a.timestamp_us <= previous_time:
                # Reset both directions if the satellite rebooted, even if its
                # status notification was lost while the USB reader was absent.
                del self.detectors[key]
        if key not in self.detectors:
            self.detectors[key] = [MotionDetector(*self.options), MotionDetector(*self.options)]
        self.detectors.move_to_end(key)
        if len(self.detectors) > 256:
            self.detectors.popitem(last=False)
        return [detector.update(frame) for detector, frame in zip(self.detectors[key], pair)]
