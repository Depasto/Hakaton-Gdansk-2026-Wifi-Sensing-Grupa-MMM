import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
HEADER = ["version", "system_id", "session_id", "satellite_id", "seq_id", "rx_id", "tx_id",
          "timestamp_us", "rssi", "channel", "first_word_invalid", "csi_len", "csi_imag_real"]


def write_recording(path, pairs=400, motion_from=250):
    rng = np.random.default_rng(1)
    base = np.tile([5, 30], 64).astype(float)
    with open(path, "w", newline="") as handle:
        table = csv.writer(handle)
        table.writerow(HEADER)
        for seq in range(pairs):
            noise = 12 if seq >= motion_from else 0.3
            for rx, tx, clock in ((2, 1, 9_000_000), (1, 2, 1_000_000)):
                raw = np.clip(np.round(base + rng.normal(0, noise, base.size)), -128, 127).astype(int).tolist()
                table.writerow([2, 1, 7, 2, seq, rx, tx, clock + seq * 50_000, -60, 6, 0, len(raw), json.dumps(raw)])


class PlotCsvTests(unittest.TestCase):
    def test_report_detects_motion_after_quiet_calibration(self):
        with tempfile.TemporaryDirectory() as temp:
            source, image = Path(temp) / "rec.csv", Path(temp) / "rap.png"
            write_recording(source)
            result = subprocess.run([sys.executable, str(ROOT / "host" / "plot_csv.py"), str(source), "--save", str(image)],
                                    capture_output=True, text=True, check=True)
            self.assertIn("Ruch w", result.stdout)
            self.assertIn("ruch ", result.stdout.split("epizody:")[1])
            self.assertGreater(image.stat().st_size, 10_000)


class FusionTests(unittest.TestCase):
    def test_second_satellite_adds_coverage_and_dropout_is_tolerated(self):
        sys.path.insert(0, str(ROOT / "host"))
        from dataclasses import replace
        from wifi_sensing.fusion import FusedDetector
        from wifi_sensing.protocol import Frame
        rng = np.random.default_rng(2)

        def pair(sat, seq, noise):
            raw = np.clip(np.round(np.tile([5, 30], 64) + rng.normal(0, noise, 128)), -128, 127).astype(np.int8)
            a = Frame(seq, sat, 1, 9_000_000 + seq * 50_000, -60, 6, False, raw.tobytes())
            return a, replace(a, rx_id=1, tx_id=sat, timestamp_us=1_000_000 + seq * 50_000)

        fused = FusedDetector(window=4, calibration=10, median=1)
        for seq in range(40):  # Both satellites calibrate on a quiet room.
            for sat in (2, 3):
                result = fused.update(pair(sat, seq, 0.3))
        self.assertEqual(result.state, "quiet")
        for seq in range(40, 50):  # Movement seen only by satellite 3.
            fused.update(pair(2, seq, 0.3))
            result = fused.update(pair(3, seq, 12))
        self.assertEqual(result.state, "motion")
        for seq in range(50, 120):  # Satellite 3 drops out; satellite 2 alone keeps working.
            result = fused.update(pair(2, seq, 0.3))
        self.assertEqual(result.state, "quiet")
        self.assertEqual(len(fused.links), 1)


class LivePlotThrottleTests(unittest.TestCase):
    def test_live_plot_redraw_is_throttled(self):
        import os
        os.environ.setdefault("MPLBACKEND", "Agg")
        sys.path.insert(0, str(ROOT / "host"))
        from wifi_sensing import plot
        from wifi_sensing.detector import Detection
        calls = []
        original = plot.plt.pause
        plot.plt.pause = lambda seconds: calls.append(seconds)
        try:
            from wifi_sensing.fusion import FusedResult
            live = plot.LivePlot(interval=60)
            for seq in range(200):
                live.update(FusedResult(seq * 0.05, 2.0, "motion", [Detection(0.1, 0.05, "motion")] * 2))
            self.assertLessEqual(len(calls), 2)  # Not one redraw per pair.
            live.idle()
            self.assertEqual(live.banner.get_text(), "RUCH")
        finally:
            plot.plt.pause = original
            plot.plt.close("all")


if __name__ == "__main__":
    unittest.main()
