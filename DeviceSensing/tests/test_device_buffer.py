from dataclasses import FrozenInstanceError
import unittest

from DeviceSensing.device_buffer import DeviceBuffer
from DeviceSensing.metadata import Observation


MAC = "02:11:22:33:44:55"
OTHER = "02:aa:bb:cc:dd:ee"


class BufferTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.buffer = DeviceBuffer([MAC], ttl_seconds=10, history_size=3, clock=lambda: self.now)

    def add(self, rssi=-50, timestamp=1000, mac=MAC):
        return self.buffer.add(Observation(mac, rssi, 6, timestamp))

    def test_metadata_count_and_bounded_history(self):
        for i in range(10):
            self.add(-50-i)
        row, = self.buffer.snapshot()
        self.assertEqual((row.mac, row.rssi, row.channel, row.timestamp, row.frame_count),
                         (MAC, -59, 6, 1000, 10))
        self.assertEqual([o.rssi for o in row.history], [-57, -58, -59])

    def test_unknown_and_infrastructure_not_stored(self):
        self.assertFalse(self.add(mac=OTHER))
        buffer = DeviceBuffer([MAC], [OTHER])
        self.assertFalse(buffer.add(Observation(OTHER, -50, 6, 0)))
        self.assertEqual(self.buffer.snapshot(), ())
        self.assertEqual(buffer.snapshot(), ())

    def test_expiry_without_new_frames_at_boundary(self):
        self.add()
        self.now = 9.99
        self.assertEqual(len(self.buffer.snapshot()), 1)
        self.now = 10
        self.buffer.prune()
        self.assertEqual(self.buffer.snapshot(), ())

    def test_old_history_pruned_while_device_is_active(self):
        self.add(-60)
        self.now = 9
        self.add(-40)
        self.now = 11
        row, = self.buffer.snapshot()
        self.assertEqual([o.rssi for o in row.history], [-40])
        self.assertEqual(row.frame_count, 2)

    def test_counter_restarts_after_expiry(self):
        self.add()
        self.now = 11
        self.add()
        self.assertEqual(self.buffer.snapshot()[0].frame_count, 1)

    def test_missing_rssi_remains_missing(self):
        self.add(-40)
        self.add(None)
        row, = self.buffer.snapshot()
        self.assertIsNone(row.rssi)
        self.assertEqual([o.rssi for o in row.history], [-40, None])
        self.assertEqual(row.frame_count, 2)

    def test_timestamp_clock_changes_do_not_affect_ttl(self):
        self.add(timestamp=999999)
        self.now = 2
        self.add(timestamp=1)
        self.now = 11
        self.assertEqual(self.buffer.snapshot()[0].timestamp, 1)
        self.now = 12
        self.assertEqual(self.buffer.snapshot(), ())

    def test_snapshots_cannot_modify_buffer(self):
        self.add()
        row, = self.buffer.snapshot()
        with self.assertRaises(FrozenInstanceError):
            row.frame_count = 100
        self.add(-20)
        self.assertEqual(row.frame_count, 1)
        self.assertEqual(len(row.history), 1)

    def test_validation(self):
        for args in (dict(ttl_seconds=0), dict(ttl_seconds=float("inf")),
                     dict(history_size=0), dict(history_size=True), dict(history_size=1.5)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                DeviceBuffer([MAC], **args)

    def test_multiple_authorized_devices_remain_separate(self):
        buffer = DeviceBuffer([MAC, OTHER])
        for mac in (MAC, OTHER, MAC):
            buffer.add(Observation(mac, -50, 1, 0))
        self.assertEqual([row.frame_count for row in buffer.snapshot()], [2, 1])


if __name__ == "__main__":
    unittest.main()
