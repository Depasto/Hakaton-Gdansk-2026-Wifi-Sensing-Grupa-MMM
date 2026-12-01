from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))
from wifi_sensing.protocol import Frame, ONLINE
from wifi_sensing.csi_io import CSIReader, raw_values


def sample(seq=1, satellite=2):
    return Frame(seq, satellite, 1, seq * 50000, -40, 6, True, bytes([128, 127, 3, 4, 255, 0]))


class RawCSITests(unittest.TestCase):
    def test_signed_bytes_preserve_invalid_word(self):
        self.assertEqual(raw_values(sample()), [-128, 127, 3, 4, -1, 0])

    def test_raw_cli_only_csi_filters_and_values_only(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp, "raw.bin")
            a, b = sample(), sample(2, 3)
            status = replace(a, frame_type=ONLINE, rx_id=0, tx_id=2,
                             first_word_invalid=False, csi_data=b"123456")
            frames = [status, a, replace(a, rx_id=1, tx_id=2), b, replace(b, rx_id=1, tx_id=3)]
            source.write_bytes(b"Boot\n" + b"".join(f.encode() for f in frames))
            command = [sys.executable, str(ROOT / "host/raw_csi.py"), "--input", str(source)]
            result = subprocess.run(command, capture_output=True, text=True, check=True)
            rows = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[0]["csi_imag_real"], raw_values(a))
            self.assertTrue(rows[0]["first_word_invalid"])
            self.assertEqual([r["satellite_id"] for r in rows], [2, 2, 3, 3])
            self.assertNotIn("directions", rows[0])
            result = subprocess.run(command + ["--satellite", "3", "--direction", "to-mother",
                                                "--values-only", "--frames", "1"],
                                    capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(result.stdout), raw_values(b))
            self.assertIn("CSI: 1;", result.stderr)

    def test_legacy_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp, "legacy.bin")
            source.write_bytes(replace(sample(), version=1, system_id=0, session_id=0).encode())
            result = subprocess.run([sys.executable, str(ROOT / "host/raw_csi.py"), "--input", str(source)],
                                    capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(result.stdout)["version"], 1)


class CSIPlotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Isolate Matplotlib's cache and use a non-GUI backend for all plot checks.
        cls.temp = tempfile.TemporaryDirectory()
        cls.old_config = os.environ.get("MPLCONFIGDIR")
        os.environ["MPLCONFIGDIR"] = cls.temp.name
        import matplotlib
        matplotlib.use("Agg")
        import plot_csi
        cls.module = plot_csi

    @classmethod
    def tearDownClass(cls):
        if cls.old_config is None:
            os.environ.pop("MPLCONFIGDIR", None)
        else:
            os.environ["MPLCONFIGDIR"] = cls.old_config
        cls.temp.cleanup()

    def test_iq_orientation_amplitude_no_int8_overflow_and_invalid_mask(self):
        import numpy as np
        component = self.module.csi_component
        frame = replace(sample(), first_word_invalid=False)
        np.testing.assert_array_equal(component(frame, "real"), [127, 4, 0])
        np.testing.assert_array_equal(component(frame, "imag"), [-128, 3, -1])
        np.testing.assert_allclose(component(frame, "amplitude"), [np.hypot(127, 128), 5, 1])
        self.assertAlmostEqual(component(frame, "phase")[-1], -np.pi / 2)
        amplitude = component(sample(), "amplitude")
        self.assertTrue(np.all(np.isnan(amplitude[:2])))
        self.assertEqual(amplitude[2], 1)

    def test_session_change_clears_old_direction_and_satellites_are_separate(self):
        plot = self.module.CSIPlot()
        a = sample()
        try:
            plot.update(a, 0)
            plot.update(replace(a, rx_id=1, tx_id=2), 0)
            plot.update(sample(satellite=3), 0)
            plot.update(replace(a, session_id=2), 1)
            plot.draw(2)
            self.assertEqual(len(plot.panels), 2)
            panel = plot.panels[(2, a.system_id, 6, 2)]
            self.assertEqual(len(panel["lines"][1].get_xdata()), 0)
            self.assertEqual(len(panel["lines"][0].get_xdata()), 3)
            self.assertIn("1.0 s temu", panel["lines"][0].get_label())
        finally:
            self.module.plt.close(plot.figure)

    def test_plot_cli_replay_exports_and_drains_final_sample(self):
        with tempfile.TemporaryDirectory() as temp:
            source, output = Path(temp, "raw.bin"), Path(temp, "csi.png")
            frames = [sample(i, 2 + i % 2) for i in range(1, 10)]
            source.write_bytes(b"".join(f.encode() for f in frames))
            from argparse import Namespace
            args = Namespace(input=str(source), port=None, frames=None, satellite=None, direction="both")
            receiver = self.module.LatestCSI(CSIReader(args))
            receiver.thread.start()
            receiver.thread.join(timeout=5)
            self.assertTrue(receiver.done.is_set())
            self.assertIsNone(receiver.error)
            self.assertEqual(sorted(f.seq_id for f, _ in receiver.take()), [8, 9])
            env = dict(os.environ, MPLBACKEND="Agg", MPLCONFIGDIR=temp)
            result = subprocess.run([sys.executable, str(ROOT / "host/plot_csi.py"), "--input", str(source),
                                     "--save", str(output)], capture_output=True, text=True, env=env,
                                    check=True, timeout=20)
            self.assertEqual(result.stdout, "")
            self.assertTrue(output.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertIn("CSI: 9;", result.stderr)


if __name__ == "__main__":
    unittest.main()
