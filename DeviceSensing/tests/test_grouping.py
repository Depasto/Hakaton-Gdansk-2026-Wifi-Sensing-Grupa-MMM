from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from DeviceSensing.anomaly_engine import compare_group
from DeviceSensing.configuration_engine import GroupStore
from DeviceSensing.group_engine import GroupResult, propose_group
from DeviceSensing.metadata import Observation
from DeviceSensing.scan_session import SessionEngine, SessionSettings

MACS = [f"02:11:22:33:44:{i:02x}" for i in range(1, 6)]


def trace(mac, values=(-70, -64, -56, -46, -52, -62, -70), offset=0):
    return tuple((7 + index * 0.9, Observation(mac, value + offset, 6, 1000 + index))
                 for index, value in enumerate(values))


class GroupingTests(unittest.TestCase):
    def test_three_matching_devices_and_stationary_background(self):
        window = {mac: trace(mac, offset=-2 * index) for index, mac in enumerate(MACS[:3])}
        window[MACS[3]] = trace(MACS[3], values=(-40,) * 7)
        result = propose_group(window, 10, SessionSettings())
        self.assertEqual(result.macs, tuple(MACS[:3]))
        self.assertEqual(result.confidence, "high")
        self.assertFalse(result.candidates[-1]["eligible"])

    def test_more_than_three_never_truncated_to_top_three(self):
        result = propose_group({mac: trace(mac) for mac in MACS[:4]}, 10, SessionSettings())
        self.assertEqual(result.macs, ())
        self.assertIn("3", result.reason)

    def test_incompatible_motion_is_inconclusive(self):
        window = {MACS[0]: trace(MACS[0]), MACS[1]: trace(MACS[1], values=(-40, -46, -54, -64, -58, -48, -40))}
        self.assertEqual(propose_group(window, 10, SessionSettings()).macs, ())

    def test_sparse_missing_rssi_and_missing_channel(self):
        for samples in (trace(MACS[0])[:2],
                        tuple((at, replace(obs, rssi=None)) for at, obs in trace(MACS[0])),
                        tuple((at, replace(obs, channel=None)) for at, obs in trace(MACS[0]))):
            self.assertEqual(propose_group({MACS[0]: samples}, 10, SessionSettings()).macs, ())

    def test_requires_samples_both_sides_of_motion(self):
        self.assertEqual(propose_group({MACS[0]: trace(MACS[0])}, 5, SessionSettings()).macs, ())

    def test_far_devices_and_stationary_background_rejected(self):
        for samples in (trace(MACS[0], offset=-30), trace(MACS[0], values=(-40,) * 7)):
            self.assertEqual(propose_group({MACS[0]: samples}, 10, SessionSettings()).macs, ())

    def test_calibration_offsets_and_missing_common_bins(self):
        window = {MACS[0]: trace(MACS[0]), MACS[1]: trace(MACS[1], offset=-25)}
        self.assertNotEqual(propose_group(window, 10, SessionSettings()).macs, tuple(MACS[:2]))
        settings = SessionSettings(rssi_offsets={MACS[1]: 25})
        self.assertEqual(propose_group(window, 10, settings).macs, tuple(MACS[:2]))
        shifted = tuple((at + 0.5, obs) for at, obs in trace(MACS[1]))
        settings = replace(settings, bin_seconds=0.1)
        window[MACS[1]] = shifted
        self.assertEqual(propose_group(window, 10, settings).macs, ())


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.groups = [{"id": "reference", "macs": MACS[:3]}]

    def result(self, macs):
        return GroupResult(tuple(macs), "moderate", "test")

    def test_all_five_statuses(self):
        for macs, status in ((MACS[:3], "OK"), (MACS[:2], "WARNING"),
                             ([MACS[0], MACS[1], MACS[3]], "ALERT"),
                             (MACS[3:], "NEW_GROUP"), ([], "INCONCLUSIVE")):
            with self.subTest(status=status):
                self.assertEqual(compare_group(self.result(macs), self.groups).status, status)

    def test_ambiguous_reference_is_not_selected_arbitrarily(self):
        self.groups.append({"id": "other", "macs": [MACS[0], MACS[3]]})
        self.assertEqual(compare_group(self.result([MACS[0]]), self.groups).status, "INCONCLUSIVE")


class StoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "groups.json"
        self.store = GroupStore(self.path)

    def test_only_approval_creates_file_and_existing_group_is_not_duplicated(self):
        self.assertEqual(self.store.load(), [])
        self.assertFalse(self.path.exists())
        first = self.store.approve(MACS[:2])
        before = self.path.read_bytes()
        self.assertEqual(self.store.approve(list(reversed(MACS[:2]))), first)
        self.assertEqual(self.path.read_bytes(), before)
        self.store.approve(MACS[2:4])
        self.assertEqual(self.store.load()[0], first)
        self.assertEqual(len(self.store.load()), 2)

    def test_corrupt_file_never_overwritten(self):
        self.path.write_text("broken JSON")
        with self.assertRaises(ValueError):
            self.store.approve(MACS[:2])
        self.assertEqual(self.path.read_text(), "broken JSON")

    def test_invalid_or_duplicate_group_rejected(self):
        for macs in ([], MACS[:4], [MACS[0], MACS[0]], ["ff:ff:ff:ff:ff:ff"]):
            with self.assertRaises(ValueError):
                self.store.approve(macs)
        self.path.write_text(json.dumps({"version": 1, "groups": [{"id": "x", "macs": [MACS[0], MACS[0]]}]}))
        with self.assertRaises(ValueError):
            self.store.load()


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.now, self.seq = 0.0, 0
        self.events = []
        self.engine = SessionEngine(SessionSettings(), lambda *event: self.events.append(event), clock=lambda: self.now)

    def detect(self, at, state="quiet", link=(1, 1, 2)):
        self.now = at
        self.seq += 1
        self.engine.detection(link, self.seq, [state, state])
        self.engine.tick()

    def ready(self):
        for at in (0, 1, 2, 3):
            self.detect(at)

    def test_one_event_for_sustained_motion_and_rearm_after_quiet(self):
        self.ready()
        for index in range(4, 25):
            self.detect(index, "motion")
        self.assertEqual(sum(event[0] == "motion" for event in self.events), 1)
        self.assertEqual(sum(event[0] == "result" for event in self.events), 1)
        for at in (25, 26, 27):
            self.detect(at)
        self.detect(28, "motion")
        self.detect(29, "motion")
        self.assertEqual(sum(event[0] == "motion" for event in self.events), 2)

    def test_single_noise_spike_does_not_trigger(self):
        self.ready()
        self.detect(4, "motion")
        self.detect(5, "quiet")
        self.assertFalse(any(event[0] == "motion" for event in self.events))

    def test_idle_csi_loss_revokes_ready_state(self):
        self.ready()
        self.now = 6
        self.engine.tick()
        self.assertFalse(self.engine.armed)
        self.assertEqual(self.events[-1][0], "unavailable")

    def test_timeout_and_restart_cancel_active_session(self):
        for fault in ("timeout", "restart", "calibration"):
            with self.subTest(fault=fault):
                self.setUp()
                self.ready()
                self.detect(4, "motion")
                self.detect(4.1, "motion")
                if fault == "timeout":
                    self.now = 7
                    self.engine.tick()
                elif fault == "restart":
                    self.detect(5, "motion", (1, 2, 2))
                else:
                    self.detect(5, "calibrating")
                self.assertIsNone(self.engine.active)
                result = [e[2] for e in self.events if e[0] == "result"][-1]
                self.assertEqual(result.macs, ())
                self.assertFalse(self.engine.armed)

    def test_bounded_discovery_and_exclusion(self):
        self.engine.buffer.max_devices = 2
        for mac in MACS[:2]:
            self.engine.observe(Observation(mac, -50, 6, 1))
        self.assertEqual(len(self.engine.buffer.snapshot()), 2)
        self.engine.buffer.exclude(MACS[0])
        self.engine.observe(Observation(MACS[0], -50, 6, 1))
        self.assertEqual(len(self.engine.buffer.snapshot()), 1)
        self.engine.observe(Observation(MACS[2], -50, 6, 1))
        self.engine.observe(Observation(MACS[3], -50, 6, 1))
        self.assertEqual(self.engine.buffer.dropped_devices, 1)
        self.assertFalse(self.engine.armed)

    def test_invalid_parameters(self):
        for values in ({"pre_seconds": float("nan")}, {"motion_frames": True}, {"min_correlation": 2},
                       {"min_bins": 1}, {"rssi_offsets": {MACS[0]: float("inf")}}):
            with self.assertRaises(ValueError):
                SessionSettings(**values)


if __name__ == "__main__":
    unittest.main()
