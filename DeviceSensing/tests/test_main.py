from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import signal
import tempfile
import unittest
from unittest.mock import patch

from scapy.all import Dot11, RadioTap

from DeviceSensing.main import load_config, main
from DeviceSensing.scanner import Interface, Observation


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "config.json"
        self.config = json.loads(Path("DeviceSensing/config.json").read_text())
        self.config["authorized_macs"] = ["02:11:22:33:44:55"]
        self.write()

    def write(self):
        self.path.write_text(json.dumps(self.config))

    def test_config_validation(self):
        for key, value in (("device_ttl_seconds", -1), ("channel_dwell_seconds", float("nan")),
                           ("channel_dwell_seconds", True), ("rssi_history_size", 1.5),
                           ("authorized_macs", "02:11:22:33:44:55"), ("interface", [])):
            with self.subTest(key=key, value=value):
                original = self.config[key]
                self.config[key] = value
                self.write()
                with self.assertRaises(ValueError):
                    load_config(self.path)
                self.config[key] = original

    def run_capture(self, authorized):
        self.config["authorized_macs"] = authorized
        self.config["infrastructure_macs"] = ["02:aa:bb:cc:dd:ee"]
        self.write()
        def capture(scanner, interfaces, stop, on_observation, tick):
            for mac in ("02:11:22:33:44:55", "02:11:22:33:44:66", "02:aa:bb:cc:dd:ee"):
                packet = RadioTap(present="Channel+dBm_AntSignal", ChannelFrequency=2437,
                                  dBm_AntSignal=-42) / Dot11(type=2, FCfield=1, addr2=mac,
                                                          addr1="02:00:00:00:00:01", addr3="02:00:00:00:00:02")
                observation = scanner.extractor.extract(packet)
                if observation is not None:
                    on_observation(observation)
            tick()
            stop.set()
        with patch("DeviceSensing.scanner.detect_interfaces", return_value=[
            Interface("wlan2", "phy2", "managed", "ath9k_htc")
        ]), patch("DeviceSensing.scanner.WifiScanner.scan", autospec=True, side_effect=capture), redirect_stdout(StringIO()) as out:
            self.assertEqual(main(["--config", str(self.path)]), 0)
        return out.getvalue()

    def test_empty_allowlist_discovers_mac_and_rssi_without_esp(self):
        output = self.run_capture([])
        self.assertIn("Automatyczne wykrywanie MAC", output)
        self.assertIn("02:11:22:33:44:55", output)
        self.assertIn("02:11:22:33:44:66", output)
        self.assertIn("-42", output)
        self.assertNotIn("02:aa:bb:cc:dd:ee", output)

    def test_optional_allowlist_still_filters_other_devices(self):
        output = self.run_capture(["02:11:22:33:44:55"])
        self.assertIn("02:11:22:33:44:55", output)
        self.assertNotIn("02:11:22:33:44:66", output)
        self.assertNotIn("02:aa:bb:cc:dd:ee", output)

    def test_invalid_json_and_unknown_keys(self):
        for content in ("{", "[]", '{"unexpected": 1}'):
            self.path.write_text(content)
            with self.assertRaises(ValueError):
                load_config(self.path)

    def test_list_does_not_require_config_or_start_scanner(self):
        with patch("DeviceSensing.scanner.detect_interfaces", return_value=[
            Interface("wlan2", "phy2", "managed", "ath9k_htc")
        ]), patch("DeviceSensing.scanner.WifiScanner.scan") as scan, redirect_stdout(StringIO()) as out:
            self.assertEqual(main(["--list-interfaces", "--config", "/nonexistent"]), 0)
            self.assertIn("ath9k_htc", out.getvalue())
            scan.assert_not_called()

    def test_end_to_end_cli_buffer_and_signal_stop(self):
        previous = signal.getsignal(signal.SIGTERM)
        def capture(interfaces, stop, on_observation, tick):
            on_observation(Observation("02:11:22:33:44:55", -42, 6, 1234))
            tick()
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
            self.assertTrue(stop.is_set())
        with patch("DeviceSensing.scanner.detect_interfaces", return_value=[
            Interface("wlan2", "phy2", "managed", "ath9k_htc")
        ]), patch("DeviceSensing.scanner.WifiScanner.scan", side_effect=capture), redirect_stdout(StringIO()) as out:
            self.assertEqual(main(["--config", str(self.path)]), 0)
            self.assertIn("-42", out.getvalue())
            self.assertIn("1234.000", out.getvalue())
        self.assertEqual(signal.getsignal(signal.SIGTERM), previous)


if __name__ == "__main__":
    unittest.main()
