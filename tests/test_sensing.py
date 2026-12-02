from dataclasses import replace
import binascii
import csv
import json
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))
from wifi_sensing.protocol import Frame, StreamParser, PairAssembler, decode, HELLO, REGISTER, ACK, ONLINE, OFFLINE, FULL
from wifi_sensing.detector import MotionDetector, complex_csi
from wifi_sensing.multi import MultiDetector
import numpy as np


def sample(seq=1, rx=2, data=None, timestamp=None):
    return Frame(seq, rx, 3 - rx, seq * 50_000 if timestamp is None else timestamp,
                 -50, 6, False, data if data is not None else bytes([0, 30] * 64))


class ProtocolTests(unittest.TestCase):
    def test_control_frames_and_role_validation(self):
        frames = [
            replace(sample(), frame_type=HELLO, rx_id=1, tx_id=0, session_id=0, csi_data=b"\x02"),
            replace(sample(), frame_type=REGISTER, csi_data=(5000).to_bytes(4, "little")),
            replace(sample(rx=1), frame_type=ACK, csi_data=b""),
            replace(sample(), frame_type=ONLINE, rx_id=0, tx_id=3, csi_data=bytes.fromhex("240102030405")),
            replace(sample(), frame_type=OFFLINE, rx_id=0, tx_id=254, csi_data=bytes.fromhex("240102030406")),
            replace(sample(), frame_type=FULL, rx_id=0, tx_id=0, csi_data=bytes.fromhex("240102030407")),
        ]
        parser = StreamParser()
        self.assertEqual(parser.feed(b"".join(f.encode() for f in frames)), frames)
        for frame in frames:
            self.assertEqual(decode(frame.encode()), frame)
        with self.assertRaises(ValueError):
            replace(frames[0], csi_data=b"\x01").encode()
        with self.assertRaises(ValueError):
            replace(frames[1], csi_data=(10).to_bytes(4, "little")).encode()

    def test_v1_recordings_and_mixed_versions(self):
        old = replace(sample(), version=1, system_id=0, session_id=0)
        self.assertEqual(len(old.encode()), 155)
        frames = [old, replace(sample(), rx_id=254), replace(old, rx_id=1, tx_id=2)]
        parser = StreamParser()
        blob = b"".join(f.encode() for f in frames)
        results = []
        for byte in blob:
            results += parser.feed(bytes([byte]))
        self.assertEqual(results, frames)
        with self.assertRaises(ValueError):
            replace(old, rx_id=3).encode()

    def test_pairing_isolates_satellites_sessions_groups_and_channels(self):
        pairs = PairAssembler()
        originals = [sample(), replace(sample(), rx_id=3),
                     replace(sample(), session_id=2), replace(sample(), system_id=10),
                     replace(sample(), channel=7)]
        for frame in originals:
            self.assertIsNone(pairs.add(frame))
        for frame in reversed(originals):
            response = replace(frame, rx_id=1, tx_id=frame.rx_id)
            self.assertEqual(pairs.add(response), (frame, response))
            self.assertIsNone(pairs.add(response))

    def test_roundtrip_and_crc_reference(self):
        self.assertEqual(binascii.crc_hqx(b"123456789", 0xFFFF), 0x29B1)
        for n in (4, 16, 128):
            frame = sample(data=bytes(range(n)))
            self.assertEqual(decode(frame.encode()), frame)
        self.assertEqual(len(sample().encode()), 163)

    def test_all_fragment_boundaries(self):
        frames = [sample(1), sample(1, rx=1), sample(2)]
        blob = b"ROM boot log\r\n" + b"".join(f.encode() for f in frames)
        for split in range(len(blob) + 1):
            parser = StreamParser()
            self.assertEqual(parser.feed(blob[:split]) + parser.feed(blob[split:]), frames)
        parser = StreamParser()
        result = []
        for byte in blob:
            result += parser.feed(bytes([byte]))
        self.assertEqual(result, frames)

    def test_corruption_and_noise_resynchronization(self):
        rng = random.Random(12)
        expected = [sample(i) for i in range(20)]
        wire = bytearray()
        for frame in expected:
            broken = bytearray(frame.encode())
            broken[30] ^= 0xFF
            wire += rng.randbytes(17) + broken + frame.encode()
        parser = StreamParser()
        actual = []
        while wire:
            n = rng.randrange(1, 90)
            actual += parser.feed(wire[:n])
            del wire[:n]
        self.assertEqual(actual, expected)
        self.assertGreaterEqual(parser.bad_frames, 20)
        self.assertLess(len(parser.buffer), 163)

    def test_invalid_length_version_and_semantics(self):
        for offset, value in ((2, 99), (3, 99), (4, 255), (10, 0), (21, 0), (22, 4), (23, 127)):
            broken = bytearray(sample().encode())
            broken[offset] = value
            broken[-2:] = struct.pack("<H", binascii.crc_hqx(broken[:-2], 0xFFFF))
            with self.assertRaises(ValueError):
                decode(broken)
            parser = StreamParser()
            self.assertEqual(parser.feed(broken + sample(2).encode()), [sample(2)])

    def test_pairing_order_duplicates_and_bound(self):
        pairs = PairAssembler(capacity=2)
        self.assertIsNone(pairs.add(sample(1, rx=1)))
        self.assertIsNone(pairs.add(sample(1, rx=1)))
        self.assertEqual(pairs.add(sample(1)), (sample(1), sample(1, rx=1)))
        self.assertIsNone(pairs.add(sample(1)))
        for seq in range(2, 5):
            pairs.add(sample(seq))
        self.assertEqual(pairs.incomplete, 1)
        self.assertEqual(len(pairs.pending), 2)
        self.assertIsNone(pairs.add(replace(sample(5), frame_type=1, csi_data=b"")))


class NativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.binary = str(Path(cls.temp.name) / "native-tests")
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
                        "-I", str(ROOT / "ESP-Firmware/main"), str(ROOT / "tests/native_test.c"),
                        str(ROOT / "ESP-Firmware/main/protocol.c"), str(ROOT / "ESP-Firmware/main/matcher.c"),
                        "-o", cls.binary], check=True)
        cls.network_binary = str(Path(cls.temp.name) / "network-tests")
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
                        "-I", str(ROOT / "ESP-Firmware/main"), str(ROOT / "tests/network_test.c"),
                        str(ROOT / "ESP-Firmware/main/network.c"), str(ROOT / "ESP-Firmware/main/protocol.c"),
                        "-o", cls.network_binary], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_native_assertions_and_c_to_python(self):
        result = subprocess.run([self.binary], check=True, capture_output=True)
        expected = Frame(0x12345678, 2, 1, 0x0102030405060708, -73, 6, True, bytes([128, 127, 255, 0]))
        self.assertEqual(result.stdout, expected.encode())
        self.assertEqual(decode(result.stdout), expected)

    def test_python_to_c_both_directions_and_request(self):
        for frame in (sample(), sample(rx=1), replace(sample(), frame_type=1, csi_data=b"")):
            result = subprocess.run([self.binary, "roundtrip"], input=frame.encode(), capture_output=True, check=True)
            self.assertEqual(result.stdout, frame.encode())

    def test_c_rejects_bad_crc(self):
        data = bytearray(sample().encode())
        data[-1] ^= 1
        result = subprocess.run([self.binary, "roundtrip"], input=data, capture_output=True)
        self.assertEqual(result.returncode, 2)

    def test_multi_satellite_handshake_scheduler_reconnect_and_persistence(self):
        subprocess.run([self.network_binary], check=True)

    def test_control_frames_match_c_and_python(self):
        frames = [
            replace(sample(), frame_type=HELLO, rx_id=1, tx_id=0, session_id=0, csi_data=b"\x02"),
            replace(sample(), frame_type=REGISTER, rx_id=9, csi_data=(49000).to_bytes(4, "little")),
            replace(sample(rx=1), frame_type=ACK, tx_id=9, csi_data=b""),
            replace(sample(), frame_type=ONLINE, rx_id=0, tx_id=9, csi_data=bytes.fromhex("240102030405")),
            replace(sample(), frame_type=OFFLINE, rx_id=0, tx_id=9, csi_data=bytes.fromhex("240102030405")),
            replace(sample(), frame_type=FULL, rx_id=0, tx_id=0, csi_data=bytes.fromhex("240102030405")),
            replace(sample(), rx_id=254),
        ]
        for frame in frames:
            result = subprocess.run([self.binary, "roundtrip"], input=frame.encode(), capture_output=True, check=True)
            self.assertEqual(result.stdout, frame.encode())
        old = replace(sample(), version=1, system_id=0, session_id=0)
        self.assertEqual(subprocess.run([self.binary, "roundtrip"], input=old.encode(), capture_output=True).returncode, 2)

    def test_rejects_wrong_role_even_with_valid_crc(self):
        hello = replace(sample(), frame_type=HELLO, rx_id=1, tx_id=0, session_id=0, csi_data=b"\x02")
        data = bytearray(hello.encode())
        data[33] = 1
        data[-2:] = struct.pack("<H", binascii.crc_hqx(data[:-2], 0xffff))
        with self.assertRaises(ValueError):
            decode(data)
        self.assertEqual(subprocess.run([self.binary, "roundtrip"], input=data, capture_output=True).returncode, 2)


class DetectorTests(unittest.TestCase):
    def test_slow_multi_satellite_cadence_can_calibrate(self):
        detector = MotionDetector(window=2, calibration=10)
        for i in range(15):
            result = detector.update(sample(i, timestamp=i * 2_000_000))
        self.assertEqual(result.state, "quiet")

    def test_independent_detectors_and_status_reset(self):
        detector = MultiDetector(window=2, calibration=10)
        a = sample()
        for i in range(15):
            a = sample(i)
            result = detector.update((a, replace(a, rx_id=1, tx_id=2)))
        self.assertEqual([r.state for r in result], ["quiet", "quiet"])
        b = replace(sample(), rx_id=3)
        result = detector.update((b, replace(b, rx_id=1, tx_id=3)))
        self.assertEqual([r.state for r in result], ["warming_up", "warming_up"])
        online = replace(a, frame_type=ONLINE, rx_id=0, tx_id=2, seq_id=77, csi_data=b"123456")
        detector.status(online)
        detector.status(online)  # Periodic snapshot must not restart calibration.
        a = sample(15)
        self.assertEqual(detector.update((a, replace(a, rx_id=1, tx_id=2)))[0].state, "quiet")
        detector.status(replace(online, frame_type=OFFLINE))
        self.assertNotIn(a.link_key, detector.detectors)
        self.assertIn(b.link_key, detector.detectors)
        detector.status(replace(online, seq_id=78))
        self.assertEqual(detector.update((a, replace(a, rx_id=1, tx_id=2)))[0].state, "warming_up")

    def test_reboot_resets_both_directions_without_status(self):
        detector = MultiDetector(window=2, calibration=10)
        for i in range(15):
            a = sample(i)
            detector.update((a, replace(a, rx_id=1, tx_id=2)))
        a = sample(16, timestamp=0)
        b = replace(a, rx_id=1, tx_id=2, timestamp_us=800000)
        self.assertEqual([r.state for r in detector.update((a, b))], ["warming_up", "warming_up"])

    def test_iq_signed_values_and_invalid_word(self):
        frame = replace(sample(data=bytes([128, 127, 255, 0, 3, 4])), first_word_invalid=True)
        values = complex_csi(frame)
        self.assertTrue(np.all(np.isnan(values[:2])))
        self.assertEqual(values[2], 4 + 3j)
        self.assertEqual(complex_csi(replace(frame, first_word_invalid=False))[0], 127 - 128j)

    def test_calibration_quiet_motion_and_recovery(self):
        detector = MotionDetector(window=4, calibration=10)
        for i in range(20):
            result = detector.update(sample(i))
        self.assertEqual(result.state, "quiet")
        raw = np.tile([0, 30], 64).astype(np.int8)
        raw[5:40:2] = 100
        result = detector.update(sample(20, data=raw.tobytes()))
        self.assertEqual(result.state, "quiet")  # First high score is suppressed.
        result = detector.update(sample(21))
        self.assertEqual(result.state, "motion")
        for i in range(22, 28):
            result = detector.update(sample(i))
        self.assertEqual(result.state, "quiet")

    def test_median_suppresses_isolated_score_but_preserves_sustained_motion(self):
        filtered = MotionDetector(window=2, calibration=10)
        unfiltered = MotionDetector(window=2, calibration=10, median_window=1)
        for i in range(20):
            filtered.update(sample(i))
            unfiltered.update(sample(i))
        changed = bytearray([0, 30] * 64)
        changed[5:40:2] = bytes([100] * len(changed[5:40:2]))
        # A step to a different constant signal creates one high variance score.
        self.assertEqual(unfiltered.update(sample(20, data=bytes(changed))).state, "motion")
        self.assertEqual(filtered.update(sample(20, data=bytes(changed))).state, "quiet")
        for i in range(21, 25):
            self.assertEqual(filtered.update(sample(i, data=bytes(changed))).state, "quiet")
        # Repeated changes still reach the decision logic, after one extra sample.
        self.assertEqual(filtered.update(sample(25)).state, "quiet")
        self.assertEqual(filtered.update(sample(26, data=bytes(changed))).state, "motion")
        self.assertEqual(filtered.update(sample(27)).state, "motion")
        for i in range(28, 32):
            result = filtered.update(sample(i))
        self.assertEqual(result.state, "quiet")

    def test_median_restarts_after_invalid_gap_reboot_or_shape_change(self):
        changed = bytearray([0, 30] * 64)
        changed[5:40:2] = bytes([100] * len(changed[5:40:2]))
        for reset in ("invalid", "gap", "reboot", "shape"):
            with self.subTest(reset=reset):
                detector = MotionDetector(window=2, calibration=10)
                for i in range(20):
                    detector.update(sample(i))
                for i in range(20, 25):
                    result = detector.update(sample(i, data=bytes(changed) if i % 2 == 0 else None))
                self.assertEqual(result.state, "motion")
                start = 25
                if reset == "invalid":
                    self.assertEqual(detector.update(sample(25, data=bytes(128))).state, "invalid")
                    start = 26
                elif reset == "gap":
                    start = 100
                elif reset == "reboot":
                    start = 0
                data = bytes([0, 30] * 32) if reset == "shape" else None
                for i in range(start, start + 3):
                    self.assertEqual(detector.update(sample(i, data=data)).state, "warming_up")
                result = detector.update(sample(start + 3, data=data))
                self.assertEqual(result.score, 0)
                self.assertEqual(result.state, "calibrating" if reset in ("reboot", "shape") else "quiet")

    def test_median_waits_for_full_window_before_calibration(self):
        detector = MotionDetector(window=3, calibration=10, median_window=5)
        for i in range(6):
            result = detector.update(sample(i))
            self.assertEqual(result.state, "warming_up")
            self.assertIsNone(result.score)
        for i in range(6, 15):
            result = detector.update(sample(i))
            self.assertEqual(result.state, "calibrating")
            self.assertIsNone(result.threshold)
        self.assertIsNotNone(detector.update(sample(15)).threshold)
        self.assertEqual(detector.update(sample(16)).state, "quiet")

    def test_median_window_validation(self):
        for size in (0, -1, 2, 4, True, 3.0, "3"):
            with self.subTest(size=size), self.assertRaises(ValueError):
                MultiDetector(median_window=size)
        for size in (1, 3, 5):
            MultiDetector(median_window=size)

    def test_median_directions_remain_independent(self):
        detector = MultiDetector(window=2, calibration=10)
        for i in range(20):
            a = sample(i)
            detector.update((a, replace(a, rx_id=1, tx_id=2)))
        changed = bytearray([0, 30] * 64)
        changed[5:40:2] = bytes([100] * len(changed[5:40:2]))
        for i in range(20, 23):
            a = sample(i, data=bytes(changed) if i % 2 == 0 else None)
            result = detector.update((a, sample(i, rx=1)))
        self.assertEqual([r.state for r in result], ["motion", "quiet"])

    def test_gap_restart_and_invalid_data(self):
        detector = MotionDetector(window=2, calibration=10)
        for i in range(15):
            detector.update(sample(i))
        self.assertEqual(detector.update(sample(100)).state, "warming_up")
        self.assertEqual(detector.update(sample(0)).state, "warming_up")
        self.assertIsNone(detector.threshold)
        self.assertEqual(detector.update(sample(1, data=bytes(128))).state, "invalid")


class CliTests(unittest.TestCase):
    def test_cli_median_window_controls_decisions_and_rejects_even_sizes(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "median.bin"
            changed = bytearray([0, 30] * 64)
            changed[5:40:2] = bytes([100] * len(changed[5:40:2]))
            frames = []
            for i in range(21):
                a = sample(i, data=bytes(changed) if i == 20 else None)
                frames.extend((a, replace(a, rx_id=1, tx_id=2)))
            source.write_bytes(b"".join(f.encode() for f in frames))
            command = [sys.executable, "-m", "wifi_sensing", "--input", str(source),
                       "--window", "2", "--calibration", "10", "--median-window"]
            for size, state in (("1", "motion"), ("3", "quiet")):
                result = subprocess.run(command + [size], cwd=ROOT / "host", capture_output=True,
                                        text=True, timeout=30, check=True)
                last = json.loads(result.stdout.splitlines()[-1])
                self.assertTrue(all(d["state"] == state for d in last["directions"].values()))
            result = subprocess.run(command + ["2"], cwd=ROOT / "host", capture_output=True,
                                    text=True, timeout=30)
            self.assertEqual(result.returncode, 2)
            self.assertIn("median_window", result.stderr)

    def test_multi_satellite_plot_headless(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "multi.bin"
            frames = []
            for i in range(3):
                for satellite in (2, 3):
                    a = replace(sample(i), rx_id=satellite)
                    frames.extend((a, replace(a, rx_id=1, tx_id=satellite)))
            frames.append(replace(sample(), frame_type=OFFLINE, rx_id=0, tx_id=3, csi_data=b"123456"))
            source.write_bytes(b"".join(f.encode() for f in frames))
            env = dict(os.environ, MPLBACKEND="Agg", MPLCONFIGDIR=temp)
            result = subprocess.run([sys.executable, "-m", "wifi_sensing", "--input", str(source), "--plot"],
                                    cwd=ROOT / "host", env=env, capture_output=True, text=True, timeout=30, check=True)
            self.assertEqual(len(result.stdout.splitlines()), 7)

    def test_multi_satellite_replay_and_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "multi.bin"
            frames = []
            for satellite in (2, 3):
                frames.append(replace(sample(), frame_type=ONLINE, rx_id=0, tx_id=satellite,
                                      csi_data=bytes([0x24, 1, 2, 3, 4, satellite])))
            for i in range(15):
                for satellite in (2, 3):
                    a = replace(sample(i), rx_id=satellite)
                    frames.extend((a, replace(a, rx_id=1, tx_id=satellite)))
            frames.append(replace(frames[1], frame_type=OFFLINE))
            source.write_bytes(b"".join(f.encode() for f in frames))
            command = [sys.executable, "-m", "wifi_sensing", "--input", str(source), "--window", "2", "--calibration", "10"]
            result = subprocess.run(command, cwd=ROOT / "host", capture_output=True, text=True, check=True)
            rows = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(len(rows), 33)
            self.assertEqual(rows[0]["event"], "satellite_online")
            self.assertEqual(rows[-1]["event"], "satellite_offline")
            for satellite in (2, 3):
                measurements = [r for r in rows if r["satellite_id"] == satellite and "directions" in r]
                self.assertEqual(len(measurements), 15)
                self.assertEqual(measurements[-1]["directions"][f"1->{satellite}"]["state"], "quiet")
            result = subprocess.run(command + ["--satellite", "3", "--pairs", "5"], cwd=ROOT / "host",
                                    capture_output=True, text=True, check=True)
            rows = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(len(rows), 6)  # Online event + five pairs.
            self.assertTrue(all(r["satellite_id"] == 3 for r in rows))

    def test_binary_replay_csv_and_pair_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            source, csv_path, copy = [Path(temp) / p for p in ("source.bin", "data.csv", "copy.bin")]
            source.write_bytes(b"Boot\r\n" + b"".join(sample(i, rx).encode() for i in range(20) for rx in (2, 1)))
            result = subprocess.run([sys.executable, "-m", "wifi_sensing", "--input", str(source),
                                     "--csv", str(csv_path), "--bin", str(copy), "--pairs", "5",
                                     "--window", "2", "--calibration", "10"], cwd=ROOT / "host",
                                    capture_output=True, text=True, check=True)
            rows = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(len(rows), 5)
            self.assertEqual(set(rows[0]["directions"]), {"1->2", "2->1"})
            with csv_path.open() as handle:
                self.assertEqual(len(list(csv.reader(handle))), 11)
            self.assertTrue(copy.read_bytes().startswith(b"Boot\r\n"))

    def test_replay_rejects_overwriting_input(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source.bin"
            source.write_bytes(b"saved data")
            result = subprocess.run([sys.executable, "-m", "wifi_sensing", "--input", str(source),
                                     "--bin", str(source)], cwd=ROOT / "host", capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(source.read_bytes(), b"saved data")


if __name__ == "__main__":
    unittest.main()
