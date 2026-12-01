from dataclasses import replace
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
from pathlib import Path
import signal
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from DeviceSensing.demo import DemoRuntime, load_config
from DeviceSensing.metadata import Observation
from host.wifi_sensing.multi import MultiDetector
from host.wifi_sensing.protocol import Frame, StreamParser, PairAssembler, ONLINE, OFFLINE

MACS = [f"02:11:22:33:44:{index:02x}" for index in range(1, 4)]


class DemoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "demo.json"
        self.config = json.loads(Path("DeviceSensing/demo_config.json").read_text())
        self.config["analysis"].update(quiet_seconds=0.2, pre_seconds=2, post_seconds=4,
                                       cooldown_seconds=0.2, min_span_seconds=1, bin_seconds=0.5)
        self.path.write_text(json.dumps(self.config))
        self.now = 0.0
        self.lines = []
        self.demo = DemoRuntime(self.path, 2, self.lines.append, StringIO(), lambda: self.now)

    def test_binary_csi_to_motion_to_group_then_manual_save(self):
        parser, assembler, detector = StreamParser(), PairAssembler(), MultiDetector(4, 10)
        # Actual binary protocol and real CSI detector; only the Wi-Fi observations are synthetic.
        for index in range(100):
            self.now = index * 0.1
            data = bytearray([0, 30] * 64)
            if 40 <= index < 65 and index % 2 == 0:
                for position in range(5, 40, 2):
                    data[position] = 100
            for mac, offset in zip(MACS[:2], (0, -3)):
                rssi = int(-45 - min(30, abs(self.now - 4.5) * 9)) + offset
                self.demo.observations.put((self.now, Observation(mac, rssi, 6, 1700000000 + self.now)))
            self.demo.observations.put((self.now, Observation(MACS[2], -35, 6, self.now)))
            a = Frame(index, 2, 1, index * 100000, -40, 6, False, bytes(data))
            b = replace(a, rx_id=1, tx_id=2)
            for frame in parser.feed(a.encode() + b.encode()):
                pair = assembler.add(frame)
                if pair:
                    self.demo.detection(pair, detector.update(pair))
            self.demo.tick()
        self.assertTrue(any("RUCH:" in line for line in self.lines))
        self.assertTrue(any("NEW_GROUP" in line for line in self.lines), self.lines)
        self.assertEqual(self.demo.pending[1], tuple(MACS[:2]))
        self.assertFalse(self.demo.store.path.exists())
        self.demo.command("save 1")
        self.assertEqual(self.demo.store.load()[0]["macs"], MACS[:2])
        self.assertNotIn(1, self.demo.pending)
        from DeviceSensing.group_engine import GroupResult
        self.demo._event("result", 2, GroupResult(tuple(MACS[:2]), "high", "repeat"))
        self.assertTrue(any("SESJA 2: OK" in line for line in self.lines))

    def test_registry_status_excludes_esp_and_offline_cancels(self):
        self.demo.engine.observe(Observation(MACS[0], -40, 6, 0))
        frame = Frame(1, 0, 2, 1, -40, 6, False, bytes.fromhex(MACS[0].replace(":", "")), frame_type=ONLINE)
        self.demo.status(frame)
        self.assertEqual(self.demo.engine.buffer.snapshot(), ())
        self.demo.engine.active = {"id": 1, "trigger": 0, "end": 4}
        self.demo.status(replace(frame, frame_type=OFFLINE))
        self.assertIsNone(self.demo.engine.active)
        self.assertTrue(any("INCONCLUSIVE" in line for line in self.lines))

    def test_queue_loss_cancels_without_approvable_group(self):
        self.demo.engine.active = {"id": 1, "trigger": 0, "end": 4}
        self.demo.overflow.set()
        self.demo.tick()
        self.assertFalse(self.demo.pending)
        self.assertTrue(any("INCONCLUSIVE" in line for line in self.lines))

    def test_commands_cannot_save_unknown_or_rejected_result(self):
        self.demo.command("save 999")
        self.demo.command("save invalid")
        self.demo.command("groups")
        self.assertFalse(self.demo.store.path.exists())
        self.demo.command("quit")
        self.assertTrue(self.demo.stop.is_set())

    def test_config_paths_validation_and_relative_group_file(self):
        self.assertEqual(self.demo.store.path, self.path.parent / "groups.json")
        for key, value in (("channels", [0]), ("channels", [True]), ("channel_dwell_seconds", float("nan")),
                           ("analysis", {"typo": 1}), ("groups_file", "demo.json")):
            data = {**self.config, key: value}
            self.path.write_text(json.dumps(data))
            with self.subTest(key=key), self.assertRaises(ValueError):
                load_config(self.path)

    def test_scanner_worker_shutdown_and_signal_restoration(self):
        from DeviceSensing.scanner import Interface
        previous = signal.getsignal(signal.SIGTERM)
        def scan(interfaces, stop, receive):
            receive(Observation(MACS[0], -40, 6, 0))
            stop.wait(2)
        with patch("DeviceSensing.scanner.detect_interfaces", return_value=[Interface("wlan2", "phy2", "managed", "ath9k_htc")]), patch(
            "DeviceSensing.scanner.WifiScanner.scan", side_effect=scan
        ):
            with self.demo:
                signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
                self.assertTrue(self.demo.stop.is_set())
            self.assertFalse(self.demo.thread.is_alive())
        self.assertEqual(signal.getsignal(signal.SIGTERM), previous)

    def test_scanner_failure_reaches_host(self):
        from DeviceSensing.scanner import Interface
        with patch("DeviceSensing.scanner.detect_interfaces", return_value=[Interface("wlan2", "phy2", "managed", "ath9k_htc")]), patch(
            "DeviceSensing.scanner.WifiScanner.scan", side_effect=OSError("USB removed")
        ), self.assertRaisesRegex(RuntimeError, "USB removed"):
            with self.demo:
                self.demo.thread.join(1)
                self.demo.tick()

    def test_existing_host_entrypoint_owns_usb_and_forwards_detection(self):
        from host.wifi_sensing.__main__ import main
        a = Frame(1, 2, 1, 100000, -40, 6, False, bytes([0, 30] * 64))
        status = replace(a, frame_type=ONLINE, rx_id=0, tx_id=2, csi_data=bytes.fromhex("021122334401"))
        payload = status.encode() + a.encode() + replace(a, rx_id=1, tx_id=2).encode()
        port = MagicMock()
        port.__enter__.return_value = port
        port.in_waiting = len(payload)
        port.read.return_value = payload
        demo = MagicMock()
        demo.stop.is_set.return_value = False
        demo.config_path = self.path
        demo.store.path = self.path.parent / "groups.json"
        with patch.object(sys, "argv", ["wifi_sensing", "--port", "/dev/fake", "--satellite", "2",
                                       "--pairs", "1", "--device-sensing", str(self.path)]), patch(
            "serial.Serial", return_value=port
        ) as serial, patch("DeviceSensing.demo.DemoRuntime", return_value=demo), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            main()
        serial.assert_called_once()
        port.open.assert_called_once()
        demo.status.assert_called_once()
        demo.detection.assert_called_once()
        self.assertEqual(demo.detection.call_args.args[0][0].seq_id, 1)
        demo.__exit__.assert_called_once()

    def test_host_rejects_unsynchronized_replay_before_starting_hardware(self):
        from host.wifi_sensing.__main__ import main
        with patch.object(sys, "argv", ["wifi_sensing", "--input", "recording.bin", "--satellite", "2",
                                       "--device-sensing", str(self.path)]), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exc:
            main()
        self.assertEqual(exc.exception.code, 2)

    def test_newly_identified_infrastructure_cannot_be_approved(self):
        self.demo.pending[1] = tuple(MACS[:2])
        frame = Frame(1, 0, 2, 1, -40, 6, False, bytes.fromhex(MACS[0].replace(":", "")), frame_type=ONLINE)
        self.demo.status(frame)
        self.demo.command("save 1")
        self.assertFalse(self.demo.store.path.exists())


if __name__ == "__main__":
    unittest.main()
