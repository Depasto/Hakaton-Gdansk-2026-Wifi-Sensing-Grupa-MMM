from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import signal
import struct
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from DeviceSensing.demo import DemoRuntime
from host.wifi_sensing.multi import MultiDetector
from host.wifi_sensing.protocol import (Frame, StreamParser, PairAssembler, COLLECT_REPORT,
                                       COLLECT_ONLINE, COLLECT_OFFLINE)

MACS = [f"02:11:22:33:44:{i:02x}" for i in range(1, 4)]


class EspCollectorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "demo.json"
        config = json.loads(Path("DeviceSensing/demo_config.json").read_text())
        config["analysis"].update(quiet_seconds=0.2, pre_seconds=2, post_seconds=4,
                                   cooldown_seconds=0.2, min_span_seconds=1, bin_seconds=0.5)
        self.path.write_text(json.dumps(config))
        self.now = 0.0
        self.lines = []
        self.demo = DemoRuntime(self.path, 2, self.lines.append, StringIO(), lambda: self.now)

    def report(self, seq=1, records=None, boot=123, dropped=0, session=1):
        payload = struct.pack("<II", boot, dropped)
        for mac, rssi, age in records or []:
            payload += struct.pack("<6sbBH", bytes.fromhex(mac.replace(":", "")), rssi, 6, age)
        return Frame(seq, 1, 255, int(self.now * 1e6), 0, 6, False, payload,
                     COLLECT_REPORT, session_id=session)

    def active(self):
        self.demo.engine.active = dict(id=1, trigger=self.now, end=self.now + 4)

    def test_binary_collector_and_csi_to_group_and_manual_save(self):
        parser, assembler, detector = StreamParser(), PairAssembler(), MultiDetector(4, 10)
        for index in range(100):
            self.now = index * 0.1
            data = bytearray([0, 30] * 64)
            if 40 <= index < 65 and index % 2 == 0:
                for position in range(5, 40, 2):
                    data[position] = 100
            payload = b""
            if index % 2 == 0:
                rssi = int(-45 - min(30, abs(self.now - 4.5) * 9))
                report = self.report(index // 2 + 1, [(MACS[0], rssi, 0), (MACS[1], rssi - 3, 0), (MACS[2], -35, 0)])
                payload += report.encode()
            a = Frame(index, 2, 1, index * 100000, -40, 6, False, bytes(data))
            payload += a.encode() + replace(a, rx_id=1, tx_id=2).encode()
            for frame in parser.feed(payload):
                if frame.frame_type == COLLECT_REPORT:
                    self.demo.collector_report(frame)
                else:
                    pair = assembler.add(frame)
                    if pair:
                        self.demo.detection(pair, detector.update(pair))
            self.demo.tick()
        self.assertTrue(any("RUCH:" in line for line in self.lines), self.lines)
        self.assertTrue(any("NEW_GROUP" in line for line in self.lines), self.lines)
        self.assertEqual(self.demo.pending[1], tuple(MACS[:2]))
        self.assertFalse(self.demo.store.path.exists())
        self.demo.command("save 1")
        self.assertEqual(self.demo.store.load()[0]["macs"], MACS[:2])
        from DeviceSensing.group_engine import GroupResult
        self.demo._event("result", 2, GroupResult(tuple(MACS[:2]), "high", "repeat"))
        self.assertTrue(any("SESJA 2: OK" in line for line in self.lines))

    def test_default_runtime_needs_no_scapy_and_restores_signals(self):
        previous = signal.getsignal(signal.SIGTERM)
        with patch.dict(sys.modules, {"DeviceSensing.scanner": None, "scapy": None}):
            with self.demo:
                signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
                self.assertTrue(self.demo.stop.is_set())
        self.assertEqual(signal.getsignal(signal.SIGTERM), previous)

    def test_ages_are_preserved_and_infrastructure_excluded(self):
        self.now = 10
        status = replace(self.report(), frame_type=COLLECT_ONLINE, rx_id=0,
                         csi_data=bytes.fromhex(MACS[2].replace(":", "")))
        self.demo.collector_status(status)
        self.demo.collector_report(self.report(records=[(MACS[0], -50, 250), (MACS[2], -40, 0)]))
        window = self.demo.engine.buffer.window(0, 10)
        self.assertEqual(set(window), {MACS[0]})
        self.assertAlmostEqual(window[MACS[0]][0][0], 9.75)

    def test_report_loss_queue_overflow_and_restart_cancel_session(self):
        for scenario in ("gap", "overflow", "boot", "mother"):
            with self.subTest(scenario=scenario):
                self.setUp()
                self.demo.collector_report(self.report())
                self.active()
                self.now = 0.2
                report = self.report(3 if scenario == "gap" else 2,
                                     boot=456 if scenario == "boot" else 123,
                                     dropped=1 if scenario == "overflow" else 0,
                                     session=2 if scenario == "mother" else 1)
                self.demo.collector_report(report)
                self.assertIsNone(self.demo.engine.active)
                self.assertFalse(self.demo.pending)
                self.assertTrue(any("INCONCLUSIVE" in line for line in self.lines))

    def test_timeout_and_offline_cannot_finish_a_group(self):
        self.demo.collector_report(self.report())
        self.active()
        self.now = 5
        self.demo.tick()
        self.assertIsNone(self.demo.engine.active)
        self.assertIsNone(self.demo.collector_last)
        self.assertFalse(self.demo.pending)
        self.now = 6
        self.demo.collector_report(self.report(2))
        self.active()
        status = replace(self.report(), frame_type=COLLECT_OFFLINE, rx_id=0, csi_data=bytes.fromhex("021122334499"))
        self.demo.collector_status(status)
        self.assertIsNone(self.demo.collector_last)
        self.assertIsNone(self.demo.engine.active)

    def test_duplicate_cannot_keep_collector_alive(self):
        original = self.report()
        self.demo.collector_report(original)
        self.now = 1.1
        self.demo.collector_report(original)
        self.demo.tick()
        self.assertIsNone(self.demo.collector_last)

    def test_delayed_usb_and_reversed_timestamps_rejected(self):
        self.demo.collector_report(self.report())
        self.now = 0.2
        delayed = self.report(2)
        self.now = 1.5
        self.demo.collector_report(delayed)
        self.assertIsNone(self.demo.collector_last)
        self.now = 1.6
        self.demo.collector_report(self.report(3))
        self.assertIsNotNone(self.demo.collector_last)
        self.demo.collector_report(replace(self.report(4), timestamp_us=1))
        self.assertIsNone(self.demo.collector_last)

    def test_no_ready_without_collector_or_with_other_mother_session(self):
        quiet = (MagicMock(state="quiet"), MagicMock(state="quiet"))
        for index in range(20):
            self.now = index * 0.1
            a = Frame(index, 2, 1, index * 100000, -40, 6, False, bytes([0, 30] * 64))
            if index >= 10:
                self.demo.collector_report(self.report(index, session=2))
            self.demo.detection((a, replace(a, rx_id=1, tx_id=2)), quiet)
        self.assertFalse(self.demo.engine.armed)
        self.assertFalse(any("GOTOWY:" == line[:7] for line in self.lines))

    def test_cli_routes_collector_before_satellite_filter_with_one_usb_owner(self):
        from host.wifi_sensing.__main__ import main
        a = Frame(1, 2, 1, 100000, -40, 6, False, bytes([0, 30] * 64))
        status = replace(self.report(), frame_type=COLLECT_ONLINE, rx_id=0, csi_data=bytes.fromhex("021122334499"))
        payload = status.encode() + self.report().encode() + a.encode() + replace(a, rx_id=1, tx_id=2).encode()
        port = MagicMock()
        port.__enter__.return_value = port
        port.in_waiting = len(payload)
        port.read.return_value = payload
        demo = MagicMock()
        demo.stop.is_set.return_value = False
        demo.config_path = self.path
        demo.store.path = self.path.parent / "groups.json"
        with patch.object(sys, "argv", ["wifi_sensing", "--port", "/dev/fake", "--satellite", "2", "--pairs", "1",
                                       "--device-sensing", str(self.path), "--device-source", "esp"]), patch(
            "serial.Serial", return_value=port
        ) as serial, patch("DeviceSensing.demo.DemoRuntime", return_value=demo) as runtime, redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            main()
        serial.assert_called_once()
        self.assertNotIn("source", runtime.call_args.kwargs)
        demo.collector_report.assert_called_once()
        demo.collector_status.assert_called_once()
        demo.detection.assert_called_once()


if __name__ == "__main__":
    unittest.main()
