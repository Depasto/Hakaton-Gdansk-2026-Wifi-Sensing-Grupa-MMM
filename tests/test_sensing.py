from dataclasses import replace
import binascii
import csv
import json
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))
from wifi_sensing.protocol import Frame, StreamParser, PairAssembler, decode
from wifi_sensing.detector import MotionDetector, complex_csi
import numpy as np


def sample(seq=1, rx=2, data=None, timestamp=None):
    return Frame(seq, rx, 3 - rx, seq * 50_000 if timestamp is None else timestamp,
                 -50, 6, False, data if data is not None else bytes([0, 30] * 64))


class ProtocolTests(unittest.TestCase):
    def test_roundtrip_and_crc_reference(self):
        self.assertEqual(binascii.crc_hqx(b"123456789", 0xFFFF), 0x29B1)
        for n in (4, 16, 128):
            frame = sample(data=bytes(range(n)))
            self.assertEqual(decode(frame.encode()), frame)
        self.assertEqual(len(sample().encode()), 155)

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
        self.assertLess(len(parser.buffer), 155)

    def test_invalid_length_version_and_semantics(self):
        for offset, value in ((2, 99), (3, 99), (4, 255), (10, 8), (21, 0), (22, 4), (23, 127)):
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


class DetectorTests(unittest.TestCase):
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
        self.assertEqual(result.state, "motion")
        for i in range(21, 26):
            result = detector.update(sample(i))
        self.assertEqual(result.state, "quiet")

    def test_gap_restart_and_invalid_data(self):
        detector = MotionDetector(window=2, calibration=10)
        for i in range(15):
            detector.update(sample(i))
        self.assertEqual(detector.update(sample(100)).state, "warming_up")
        self.assertEqual(detector.update(sample(0)).state, "warming_up")
        self.assertIsNone(detector.threshold)
        self.assertEqual(detector.update(sample(1, data=bytes(128))).state, "invalid")


class CliTests(unittest.TestCase):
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
