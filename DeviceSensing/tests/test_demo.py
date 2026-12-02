from dataclasses import replace
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from DeviceSensing.demo import DemoRuntime, load_config
from DeviceSensing.metadata import Observation
from host.wifi_sensing.protocol import Frame, ONLINE, OFFLINE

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

    def test_registry_status_excludes_esp_and_offline_cancels(self):
        self.demo.engine.observe(Observation(MACS[0], -40, 6, 0))
        frame = Frame(1, 0, 2, 1, -40, 6, False, bytes.fromhex(MACS[0].replace(":", "")), frame_type=ONLINE)
        self.demo.status(frame)
        self.assertEqual(self.demo.engine.buffer.snapshot(), ())
        self.demo.engine.active = {"id": 1, "trigger": 0, "end": 4}
        self.demo.status(replace(frame, frame_type=OFFLINE))
        self.assertIsNone(self.demo.engine.active)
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
        for key, value in (("infrastructure_macs", "invalid"), ("infrastructure_macs", ["invalid"]),
                           ("analysis", {"typo": 1}), ("groups_file", "demo.json")):
            data = {**self.config, key: value}
            self.path.write_text(json.dumps(data))
            with self.subTest(key=key), self.assertRaises(ValueError):
                load_config(self.path)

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
        demo.config = load_config(self.path)
        demo.store.path = self.path.parent / "groups.json"
        with patch.object(sys, "argv", ["wifi_sensing", "--port", "/dev/fake", "--satellite", "2",
                                       "--pairs", "1", "--device-sensing", str(self.path), "--plot"]), patch(
            "serial.Serial", return_value=port
        ) as serial, patch("DeviceSensing.demo.DemoRuntime", return_value=demo), patch(
            "host.wifi_sensing.plot.LivePlot"
        ) as plot, redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            main()
        serial.assert_called_once()
        port.open.assert_called_once()
        demo.status.assert_called_once()
        demo.detection.assert_called_once()
        self.assertEqual(demo.detection.call_args.args[0][0].seq_id, 1)
        demo.__exit__.assert_called_once()
        self.assertEqual(plot.call_args.kwargs["recognized_macs"], demo.config["recognized_macs"])

    def test_recognized_macs_are_optional_normalized_and_validated(self):
        data = {**self.config, "recognized_macs": ["60:FF:12:60:A4:85", "DC:C4:9C:6C:65:A6"]}
        self.path.write_text(json.dumps(data))
        self.assertEqual(load_config(self.path)["recognized_macs"],
                         ["60:ff:12:60:a4:85", "dc:c4:9c:6c:65:a6"])
        for value in ("invalid", ["invalid"], [MACS[0], MACS[0]], MACS + ["02:11:22:33:44:04"]):
            self.path.write_text(json.dumps({**data, "recognized_macs": value}))
            with self.subTest(value=value), self.assertRaises(ValueError):
                load_config(self.path)
        self.path.write_text(json.dumps({**data, "infrastructure_macs": [data["recognized_macs"][0]]}))
        with self.assertRaises(ValueError):
            load_config(self.path)
        data.pop("recognized_macs")
        self.path.write_text(json.dumps(data))
        self.assertEqual(load_config(self.path)["recognized_macs"], [])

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
