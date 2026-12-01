import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

from scapy.all import Dot11, RadioTap, Raw

from DeviceSensing.channel_hopper import ChannelHopper, available_channels
from DeviceSensing.scanner import (
    HeaderOnlySocket, Interface, MetadataExtractor, ScannerError, WifiScanner,
    detect_interfaces, monitor_mode, normalize_mac, select_interface,
)


TEST_MAC = "02:11:22:33:44:55"
AP_MAC = "02:aa:bb:cc:dd:ee"


def frame(mac=TEST_MAC, **kwargs):
    header = dict(type=2, FCfield=1, addr1=AP_MAC, addr2=mac, addr3="02:00:00:00:00:99")
    header.update(kwargs)
    packet = RadioTap(present="Channel+dBm_AntSignal", ChannelFrequency=2437,
                      ChannelFlags="2GHz", dBm_AntSignal=-47) / Dot11(**header) / Raw(b"private content")
    packet.time = 1234.5
    return packet


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.extractor = MetadataExtractor([TEST_MAC])

    def test_roundtrip_metadata_without_payload(self):
        packet = RadioTap(bytes(frame()))
        packet.time = 1234.5
        result = self.extractor.extract(packet)
        self.assertEqual(vars(result), dict(mac=TEST_MAC, rssi=-47, channel=6, timestamp=1234.5))
        self.assertNotIn("private", repr(result))

    def test_unknown_transmitter_and_receiver_only_are_ignored(self):
        self.assertIsNone(self.extractor.extract(frame(AP_MAC, addr1=TEST_MAC)))

    def test_infrastructure_and_wds_are_ignored(self):
        for kwargs in (dict(FCfield=2), dict(FCfield=3),
                       dict(type=0, subtype=8), dict(type=0, subtype=5),
                       dict(type=0, subtype=11, addr3=TEST_MAC)):
            with self.subTest(kwargs=kwargs):
                self.assertIsNone(self.extractor.extract(frame(**kwargs)))

    def test_control_frames_ignored(self):
        self.assertIsNone(self.extractor.extract(frame(type=1, subtype=13)))

    def test_probe_request_accepted(self):
        self.assertIsNotNone(self.extractor.extract(frame(type=0, subtype=4, FCfield=0)))

    def test_discovery_accepts_unknown_clients_but_excludes_action_frames(self):
        extractor = MetadataExtractor([], discover=True)
        self.assertIsNotNone(extractor.extract(frame(AP_MAC)))
        self.assertIsNone(extractor.extract(frame(type=0, subtype=13, FCfield=0)))
        self.assertIsNone(extractor.extract(frame(type=0, subtype=14, FCfield=0)))

    def test_missing_radiotap_is_not_fabricated(self):
        result = self.extractor.extract(frame()[Dot11])
        self.assertIsNone(result.rssi)
        self.assertIsNone(result.channel)

    def test_missing_fields_and_other_band(self):
        packet = RadioTap() / frame()[Dot11]
        self.assertIsNone(self.extractor.extract(packet).rssi)
        self.assertIsNone(self.extractor.extract(packet).channel)
        packet = frame()
        packet.ChannelFrequency = 5955
        self.assertIsNone(self.extractor.extract(packet).channel)

    def test_bad_fcs_and_invalid_packet(self):
        packet = RadioTap(present="Flags", Flags="badFCS") / frame()[Dot11]
        self.assertIsNone(self.extractor.extract(packet))
        self.assertIsNone(self.extractor.extract(Raw(b"garbage")))
        self.assertIsNone(self.extractor.extract(frame("ff:ff:ff:ff:ff:ff")))
        packet = frame()
        packet.time = float("nan")
        self.assertIsNone(self.extractor.extract(packet))

    def test_allowlist_required_and_no_overlap(self):
        for authorized, infrastructure in (([], []), ([TEST_MAC], [TEST_MAC])):
            with self.assertRaises(ValueError):
                MetadataExtractor(authorized, infrastructure)
        with self.assertRaises(ValueError):
            normalize_mac("not a MAC")
        self.assertEqual(normalize_mac(AP_MAC.upper()), AP_MAC)


class HeaderSocketTests(unittest.TestCase):
    def test_only_headers_requested_even_with_fcs_and_qos(self):
        for subtype in (0, 8):
            with self.subTest(subtype=subtype):
                packet = RadioTap(present="Flags+Channel+dBm_AntSignal", Flags=0x10,
                                  ChannelFrequency=2437, dBm_AntSignal=-47) / frame(subtype=subtype)[Dot11]
                raw = bytes(packet)
                length = int.from_bytes(raw[2:4], "little")
                receiver = object.__new__(HeaderOnlySocket)
                receiver.closed = True  # No OS socket to close in this unit test.
                receiver.ins = Mock()
                receiver.ins.recv.return_value = raw[:4]
                receiver.recv_raw = Mock(return_value=(RadioTap, raw[:length + 24], 1234.5))
                received = receiver.recv()
                receiver.recv_raw.assert_called_once_with(length + 24)
                self.assertNotIn(b"private content", bytes(received))
                result = MetadataExtractor([TEST_MAC]).extract(received)
                self.assertEqual((result.mac, result.rssi, result.timestamp), (TEST_MAC, -47, 1234.5))

    def test_invalid_radiotap_discarded_with_short_read(self):
        receiver = object.__new__(HeaderOnlySocket)
        receiver.closed = True
        receiver.ins = Mock()
        receiver.ins.recv.return_value = b"\x00\x00\xff\xff"
        receiver.recv_raw = Mock()
        self.assertIsNone(receiver.recv())
        receiver.recv_raw.assert_not_called()
        self.assertEqual(receiver.ins.recv.call_args.args, (4,))

    def test_wds_truncated_header_is_ignored(self):
        raw = bytes(frame(FCfield=3, addr4=AP_MAC))
        length = int.from_bytes(raw[2:4], "little")
        receiver = object.__new__(HeaderOnlySocket)
        receiver.closed = True
        receiver.ins = Mock()
        receiver.ins.recv.return_value = raw[:4]
        receiver.recv_raw = Mock(return_value=(RadioTap, raw[:length + 24], 1))
        self.assertIsNone(receiver.recv())


class ChannelTests(unittest.TestCase):
    def test_only_enabled_24ghz_channels(self):
        self.assertEqual(available_channels("""
          * 2412.0 MHz [1] (20.0 dBm)
          * 2437 MHz [6] (disabled)
          * 2467 MHz [12] (no IR)
          * 2472 MHz [13] (20.0 dBm)
          * 2484 MHz [14] (20.0 dBm)
          * 5955 MHz [1] (20.0 dBm)
        """), [1, 12, 13])

    def test_cycles_and_stops_without_packets(self):
        stop, visited, commands = Event(), [], []
        def listen(channel, deadline):
            visited.append(channel)
            if len(visited) == 5:
                stop.set()
        ChannelHopper("wlan2", [1, 6, 13], 0.5, lambda *args: commands.append(args)).run(stop, listen)
        self.assertEqual(visited, [1, 6, 13, 1, 6])
        self.assertEqual(commands[0][-2:], ("1", "HT20"))

    def test_invalid_dwell_and_channels(self):
        for channels, dwell in (([], 1), ([14], 1), ([True], 1), ([1], 0), ([1], float("nan"))):
            with self.assertRaises(ValueError):
                ChannelHopper("wlan2", channels, dwell, lambda *a: None)

    def test_hopping_failure_is_reported(self):
        def fail(*args):
            raise ScannerError("USB removed")
        with self.assertRaises(ScannerError):
            ChannelHopper("wlan2", [1], 1, fail).run(Event(), lambda *a: None)


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.interface = Interface("wlan2", "phy2", "managed", "ath9k_htc")
        self.calls = []
        self.fail_action = None

    def run_command(self, *args):
        self.calls.append(args)
        if args == self.fail_action:
            raise ScannerError("failure")
        if args[-1] == "link":
            return "Not connected.\n"
        if args[:2] == ("ip", "-j"):
            return json.dumps([{"flags": ["BROADCAST"]}])
        if args[-1] == "info":
            return "channel 6 (2437 MHz), width: 20 MHz, center1: 2437 MHz"
        return ""

    def test_detection_and_ath9k_selection(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "wlan2/device"
            directory.mkdir(parents=True)
            (directory / "driver").symlink_to("/drivers/ath9k_htc")
            result = detect_interfaces(lambda *a: "phy#2\n\tInterface wlan2\n\t\ttype managed\n"
                                       "phy#0\n\tInterface wlan0\n\t\ttype managed\n", Path(root))
        self.assertEqual(select_interface(result), self.interface)
        self.assertEqual(select_interface(result, "wlan0").phy, "phy0")
        with self.assertRaises(ScannerError):
            select_interface(result + [self.interface])

    def test_restore_after_capture_failure(self):
        with self.assertRaisesRegex(RuntimeError, "capture failed"):
            with monitor_mode(self.interface, [self.interface], self.run_command):
                raise RuntimeError("capture failed")
        self.assertEqual(self.calls[-2:], [
            ("iw", "dev", "wlan2", "set", "type", "managed"),
            ("ip", "link", "set", "dev", "wlan2", "down"),
        ])

    def test_partial_setup_failure_restores_state(self):
        self.fail_action = ("ip", "link", "set", "dev", "wlan2", "up")
        with self.assertRaises(ScannerError):
            with monitor_mode(self.interface, [self.interface], self.run_command):
                self.fail("must not enter")
        self.assertEqual(self.calls[-1][-1], "down")
        self.assertIn(("iw", "dev", "wlan2", "set", "type", "managed"), self.calls)

    def test_connected_or_shared_phy_rejected_before_mutation(self):
        with self.assertRaises(ScannerError):
            with monitor_mode(self.interface, [self.interface], lambda *a: "Connected to AP"):
                self.fail("must not enter")
        with self.assertRaises(ScannerError):
            with monitor_mode(self.interface, [self.interface, self.interface], self.run_command):
                self.fail("must not enter")
        self.assertEqual(self.calls, [])

    def test_existing_monitor_restores_channel(self):
        interface = Interface("wlan2", "phy2", "monitor", "ath9k_htc")
        with monitor_mode(interface, [interface], self.run_command):
            pass
        self.assertIn(("iw", "dev", "wlan2", "set", "freq", "2437", "HT20"), self.calls)

    def test_cleanup_failure_visible_and_other_cleanup_attempted(self):
        self.fail_action = ("iw", "dev", "wlan2", "set", "type", "managed")
        with self.assertRaisesRegex(ScannerError, "przywrócić"):
            with monitor_mode(self.interface, [self.interface], self.run_command):
                pass
        self.assertEqual(self.calls[-1][-1], "down")

    def test_capture_callback_and_store_false(self):
        stop, observations = Event(), []
        def run(*args):
            if args[:2] == ("iw", "phy"):
                return "* 2412 MHz [1] (20 dBm)"
            return self.run_command(*args)
        def capture(**kwargs):
            self.assertFalse(kwargs["store"])
            self.assertLessEqual(kwargs["timeout"], 0.2)
            kwargs["prn"](frame())
            stop.set()
        with patch("DeviceSensing.scanner.HeaderOnlySocket") as socket_factory, patch(
            "DeviceSensing.scanner.sniff", side_effect=capture
        ):
            socket_factory.return_value.__enter__.return_value.closed = False
            WifiScanner(self.interface, MetadataExtractor([TEST_MAC]), run=run).scan(
                [self.interface], stop, observations.append
            )
            socket_factory.return_value.__exit__.assert_called_once()
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0].channel, 6)  # RadioTap, not hopper's channel 1
        self.assertEqual(self.calls[-1][-1], "down")

    def test_idle_capture_stops_and_restores_without_callback(self):
        stop, observations = Event(), []
        def run(*args):
            if args[:2] == ("iw", "phy"):
                return "* 2412 MHz [1] (20 dBm)"
            return self.run_command(*args)
        with patch("DeviceSensing.scanner.HeaderOnlySocket") as socket_factory, patch(
            "DeviceSensing.scanner.sniff", side_effect=lambda **kwargs: stop.set()
        ):
            socket_factory.return_value.__enter__.return_value.closed = False
            WifiScanner(self.interface, MetadataExtractor([TEST_MAC]), run=run).scan(
                [self.interface], stop, observations.append
            )
        self.assertEqual(observations, [])
        self.assertEqual(self.calls[-1][-1], "down")


if __name__ == "__main__":
    unittest.main()
