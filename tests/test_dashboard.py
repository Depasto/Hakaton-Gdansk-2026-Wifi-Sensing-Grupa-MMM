"""Headless checks for live status; no serial device or GUI is opened."""
from dataclasses import replace
from io import StringIO
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from types import SimpleNamespace
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))
from wifi_sensing.plot import LivePlot
from wifi_sensing.protocol import Frame, COLLECT_REPORT, COLLECT_ONLINE, COLLECT_OFFLINE, ONLINE

MAC = "02:11:22:33:44:55"


def report(seq=1, records=(), timestamp=1000000, boot=123):
    payload = struct.pack("<II", boot, 0)
    for mac, rssi, age in records:
        payload += struct.pack("<6sbBH", bytes.fromhex(mac.replace(":", "")), rssi, 6, age)
    return Frame(seq, 1, 255, timestamp, 0, 6, False, payload, COLLECT_REPORT)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.plot = LivePlot(collector=True, clock=lambda: self.now)
        self.addCleanup(plt.close, self.plot.figure)

    def texts(self):
        self.now += 0.21
        self.plot.idle()
        return "\n".join(text.get_text() for text in self.plot.collector_ax.texts)

    def test_waiting_empty_reports_observations_timeout_and_expiry_are_distinct(self):
        self.assertIn("BRAK AKTUALNYCH RAPORTÓW", self.texts())
        self.plot.collector_report(report())
        self.assertIn("ŁAPACZ DZIAŁA — BRAK PRÓBEK MAC", self.texts())
        self.plot.collector_report(report(2, [(MAC, -48, 250)]))
        self.assertIn("WIDOCZNE MAC", self.texts())
        self.assertAlmostEqual(self.now - self.plot.devices[MAC]["seen"], 0.46)
        self.assertEqual(self.plot.devices[MAC]["rssi"], -48)
        self.now += 1.1
        self.assertIn("BRAK AKTUALNYCH RAPORTÓW", self.texts())
        self.now += 10
        self.plot.collector_report(report(3))
        self.assertIn("BRAK PRÓBEK MAC", self.texts())
        self.assertFalse(self.plot.devices)

    def test_infrastructure_removed_and_duplicate_reports_do_not_refresh_liveness(self):
        self.plot.collector_report(report(records=[(MAC, -40, 0)]))
        last = self.plot.collector_last
        self.now += 2
        self.plot.collector_report(report(records=[(MAC, -40, 0)]))
        self.assertEqual(self.plot.collector_last, last)
        status = replace(report(), frame_type=ONLINE, rx_id=0, tx_id=3,
                         csi_data=bytes.fromhex(MAC.replace(":", "")))
        self.plot.status(status)
        self.plot.collector_report(report(2, [(MAC, -40, 0)]))
        self.assertFalse(self.plot.devices)

    def test_recognition_requires_both_recent_macs_and_live_collector(self):
        phones = ("60:ff:12:60:a4:85", "dc:c4:9c:6c:65:a6")
        plt.close(self.plot.figure)
        self.plot = LivePlot(collector=True, clock=lambda: self.now,
                             recognized_macs=[mac.upper() for mac in phones])
        self.addCleanup(plt.close, self.plot.figure)
        self.assertNotIn("Użytkownik rozpoznany", self.texts())
        self.plot.collector_report(report(1, [(phones[0], -45, 0), (MAC, -40, 0)]))
        self.assertNotIn("Użytkownik rozpoznany", self.texts())
        self.plot.collector_report(report(2, [(phones[1], -50, 0)]))
        self.assertIn("Użytkownik rozpoznany", self.texts())
        self.now += 1.1  # Stored MACs alone cannot keep recognition active.
        self.assertNotIn("Użytkownik rozpoznany", self.texts())
        self.plot.collector_report(report(3))
        self.assertIn("Użytkownik rozpoznany", self.texts())
        self.now += 10.1  # Refreshing only one phone is insufficient.
        self.plot.collector_report(report(4, [(phones[1], -49, 0)]))
        self.assertNotIn("Użytkownik rozpoznany", self.texts())
        self.plot.collector_report(report(5, [(phones[0], -46, 0)]))
        self.assertIn("Użytkownik rozpoznany", self.texts())
        self.plot.collector_report(report(1, boot=456))
        self.assertNotIn("Użytkownik rozpoznany", self.texts())

    def test_restart_offline_and_buffer_bound(self):
        self.plot.MAX_DEVICES = 2
        addresses = [f"02:11:22:33:44:{i:02x}" for i in range(3)]
        self.plot.collector_report(report(records=[(m, -50, 0) for m in addresses]))
        self.assertEqual(len(self.plot.devices), 2)
        self.assertEqual(self.plot.device_evictions, 1)
        self.plot.collector_report(report(3))
        self.assertEqual(self.plot.collector_gaps, 1)
        status = replace(report(456), frame_type=COLLECT_ONLINE, rx_id=0,
                         csi_data=bytes.fromhex("021122334499"))
        self.plot.status(status)
        self.assertFalse(self.plot.devices)
        self.assertEqual(self.plot.collector_gaps, 0)
        self.plot.collector_report(report(1, [(MAC, -44, 0)], boot=456))
        self.plot.status(replace(status, frame_type=COLLECT_OFFLINE))
        self.assertIsNone(self.plot.collector_last)
        self.assertFalse(self.plot.devices)

    def test_motion_labels_numbers_and_csi_timeout_share_window_with_macs(self):
        a = Frame(1, 2, 1, 1000000, -42, 6, False, bytes([0, 30] * 64))
        b = replace(a, rx_id=1, tx_id=2)
        quiet = SimpleNamespace(state="quiet", score=0.25, threshold=0.5)
        motion = SimpleNamespace(state="motion", score=0.9, threshold=0.5)
        self.plot.update((a, b), (quiet, quiet))
        panel = self.plot.panels[a.system_id, 2]
        self.assertIn("BRAK RUCHU", panel["ax"].get_title())
        self.assertIn("0.25 / próg 0.50", panel["ax"].get_title())
        self.now += 0.3
        self.plot.update((a, b), (motion, quiet))
        self.assertIn("Satelita 2: RUCH", panel["ax"].get_title())
        self.plot.collector_report(report(records=[(MAC, -51, 0)]))
        self.now += 0.3
        self.plot.idle()
        self.assertEqual(len(plt.get_fignums()), 1)
        self.assertEqual(len(self.plot.figure.axes), 2)
        self.plot.message("SESJA 1: NEW_GROUP")
        self.plot.message("Grupa: " + MAC)
        self.plot.message("Zapis wymaga komendy: save 1 | pominięcie: discard 1")
        self.now += 2.1
        self.plot.idle()
        self.assertIn("BRAK AKTUALNYCH DANYCH CSI", panel["ax"].get_title())
        self.assertEqual(self.plot.session_text.get_text(), "SESJA 1: NEW_GROUP")
        self.assertIn(MAC, self.plot.group_text.get_text())

    def test_cli_delivers_collector_and_all_infrastructure_before_satellite_filter(self):
        from wifi_sensing.__main__ import main
        status = replace(report(), frame_type=ONLINE, rx_id=0, tx_id=3,
                         csi_data=bytes.fromhex(MAC.replace(":", "")))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sample.bin"
            path.write_bytes(status.encode() + report(records=[(MAC, -40, 0)]).encode())
            with patch.object(sys, "argv", ["wifi_sensing", "--input", str(path), "--plot", "--satellite", "2"]), patch(
                "wifi_sensing.plot.LivePlot", return_value=self.plot
            ), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                main()
        self.assertEqual(self.plot.collector_seq, 1)
        self.assertFalse(self.plot.devices)
        self.assertIn(MAC, self.plot.infrastructure)


if __name__ == "__main__":
    unittest.main()
