import binascii
from dataclasses import replace
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))
from wifi_sensing.protocol import (Frame, StreamParser, PairAssembler, decode, collector_records,
                                  HELLO, COLLECT_POLL, COLLECT_REPORT, COLLECT_ONLINE, COLLECT_OFFLINE)


class CollectorProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.binary = str(Path(cls.temp.name) / "collector")
        cls.bridge = str(Path(cls.temp.name) / "bridge")
        base = ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic", "-I", str(ROOT / "ESP-Firmware/main")]
        subprocess.run(base + [str(ROOT / p) for p in ("tests/collector_test.c", "ESP-Firmware/main/collector.c",
                                                      "ESP-Firmware/main/protocol.c")] + ["-o", cls.binary], check=True)
        subprocess.run(base + [str(ROOT / p) for p in ("tests/native_test.c", "ESP-Firmware/main/matcher.c",
                                                      "ESP-Firmware/main/protocol.c")] + ["-o", cls.bridge], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def report(self):
        payload = struct.pack("<II6sbBH", 123, 0, bytes.fromhex("021122334401"), -53, 6, 250)
        return Frame(1, 1, 255, 1250000, 0, 6, False, payload, COLLECT_REPORT)

    def test_native_filter_bounds_and_c_generated_batch(self):
        frame = decode(subprocess.run([self.binary], capture_output=True, check=True).stdout)
        self.assertEqual(len(collector_records(frame)), 12)
        self.assertEqual(collector_records(frame)[0], dict(mac="02:11:22:33:44:01", rssi=-53, channel=6, age_ms=250))
        self.assertIsNone(PairAssembler().add(frame))

    def test_role_poll_report_and_status_match_c(self):
        report = self.report()
        frames = [report, replace(report, csi_data=report.csi_data[:8]),
                  replace(report, frame_type=COLLECT_POLL, rx_id=255, tx_id=1, csi_data=struct.pack("<I", 123)),
                  replace(report, frame_type=HELLO, rx_id=1, tx_id=0, session_id=0, csi_data=b"\x03")]
        frames += [replace(report, frame_type=t, rx_id=0, csi_data=bytes.fromhex("021122334401"))
                   for t in (COLLECT_ONLINE, COLLECT_OFFLINE)]
        for frame in frames:
            with self.subTest(kind=frame.frame_type):
                encoded = frame.encode()
                result = subprocess.run([self.bridge, "roundtrip"], input=encoded, capture_output=True, check=True)
                self.assertEqual(result.stdout, encoded)

    def test_fragmented_mixed_stream_recovers_after_corruption(self):
        report = self.report()
        csi = replace(report, frame_type=2, rx_id=2, tx_id=1, csi_data=bytes([0, 30] * 64))
        broken = bytearray(report.encode())
        broken[-1] ^= 1
        data = b"boot\r\n" + broken + report.encode() + csi.encode()
        parser = StreamParser()
        frames = []
        for byte in data:
            frames.extend(parser.feed(bytes([byte])))
        self.assertEqual(frames, [report, csi])
        self.assertGreater(parser.bad_frames, 0)

    def test_invalid_metadata_rejected_in_both_languages_with_valid_crc(self):
        # Header IDs, nonce, multicast/zero MAC, RSSI, wrong channel, stale age.
        for position, value in ((10, 2), (11, 2), (33, 0), (41, 3), (47, 0), (48, 7), (50, 255)):
            with self.subTest(position=position):
                raw = bytearray(self.report().encode())
                raw[position] = value
                raw[-2:] = struct.pack("<H", binascii.crc_hqx(raw[:-2], 0xffff))
                with self.assertRaises(ValueError):
                    decode(raw)
                result = subprocess.run([self.bridge, "roundtrip"], input=raw, capture_output=True)
                self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
