"""Latest CSI across subcarriers, with serial input independent of rendering."""
import argparse
from collections import OrderedDict
import math
from pathlib import Path
import sys
import threading
import time

import matplotlib.pyplot as plt
import numpy as np

from wifi_sensing.csi_io import CSIReader, add_input_arguments


def csi_component(frame, component):
    iq = np.frombuffer(frame.csi_data, dtype=np.int8).astype(float).reshape(-1, 2)
    values = iq[:, 1] + 1j * iq[:, 0]
    if frame.first_word_invalid:
        values[:2] = complex(float("nan"), float("nan"))
    return {"amplitude": np.abs, "phase": np.angle, "real": np.real, "imag": np.imag}[component](values)


class LatestCSI:
    """Bounded mailbox: rendering intentionally takes the latest sample per direction."""
    def __init__(self, reader):
        self.reader = reader
        self.pending = OrderedDict()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.done = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self._read, daemon=True)

    def _read(self):
        try:
            for batch in self.reader.batches(self.stop):
                now = time.monotonic()
                with self.lock:
                    for frame in batch:
                        key = frame.version, frame.system_id, frame.channel, frame.satellite_id, frame.rx_id
                        self.pending[key] = frame, now
                        self.pending.move_to_end(key)
                        if len(self.pending) > 32:
                            self.pending.popitem(last=False)
        except Exception as exc:
            self.error = str(exc)
        finally:
            self.done.set()

    def take(self):
        with self.lock:
            result = list(self.pending.values())
            self.pending.clear()
        return result


class CSIPlot:
    LABELS = {"amplitude": "Amplituda |CSI| (jednostki surowe)", "phase": "Faza CSI (rad)",
              "real": "Część rzeczywista CSI (int8)", "imag": "Część urojona CSI (int8)"}

    def __init__(self, component="amplitude"):
        self.component = component
        self.figure = plt.figure(figsize=(11, 6))
        self.figure.suptitle("CSI — oczekiwanie na pomiary")
        self.panels = OrderedDict()

    def update(self, frame, received_at):
        key = frame.version, frame.system_id, frame.channel, frame.satellite_id
        if key not in self.panels:
            if len(self.panels) >= 16:
                self.panels.popitem(last=False)
            self.panels[key] = {"session": frame.session_id, "samples": {}}
            self._layout()
        self.panels.move_to_end(key)
        panel = self.panels[key]
        if panel["session"] != frame.session_id:
            panel["samples"].clear()
            panel["session"] = frame.session_id
        panel["samples"][frame.rx_id == 1] = (frame, received_at)

    def _layout(self):
        self.figure.clear()
        self.figure.suptitle("CSI — ostatni pomiar w każdym kierunku")
        columns = min(2, len(self.panels))
        for index, (key, panel) in enumerate(self.panels.items(), 1):
            axis = self.figure.add_subplot(math.ceil(len(self.panels) / columns), columns, index)
            axis.set(xlabel="Indeks wartości zespolonej w buforze CSI", ylabel=self.LABELS[self.component])
            axis.grid(alpha=0.25)
            panel["axis"] = axis
            panel["lines"] = [axis.plot([], [], label=direction)[0]
                              for direction in (f"1 → {key[3]}", f"{key[3]} → 1")]
        self.figure.tight_layout(rect=(0, 0, 1, 0.94))

    def draw(self, now, finished=False):
        for key, panel in self.panels.items():
            satellite = key[3]
            for index, line in enumerate(panel["lines"]):
                direction = f"1 → {satellite}" if index == 0 else f"{satellite} → 1"
                sample = panel["samples"].get(bool(index))
                if sample is None:
                    line.set_data([], [])
                    line.set_label(f"{direction}: brak pomiaru")
                    continue
                frame, received_at = sample
                values = csi_component(frame, self.component)
                line.set_data(np.arange(len(values)), values)
                age = "" if finished else f" · {max(0, now - received_at):.1f} s temu"
                line.set_label(f"{direction}: seq {frame.seq_id}{age}")
            axis = panel["axis"]
            axis.set_title(f"Satelita {satellite} · system {key[1]:08x} · kanał {key[2]}\n"
                           f"sesja {panel['session']:08x}" + (" · odbiór zakończony" if finished else ""), fontsize=9)
            axis.relim()
            axis.autoscale_view()
            if self.component == "phase":
                axis.set_ylim(-np.pi, np.pi)
            elif self.component == "amplitude":
                axis.set_ylim(bottom=0)
            axis.legend(fontsize="small")
        self.figure.canvas.draw_idle()


def main():
    parser = argparse.ArgumentParser(description="Wykres samego CSI, bez detektora i kalibracji.")
    add_input_arguments(parser)
    parser.add_argument("--component", choices=tuple(CSIPlot.LABELS), default="amplitude")
    parser.add_argument("--save", metavar="PNG", help="Zapis ostatniego wykresu i wyjście; wymaga --input lub --frames")
    args = parser.parse_args()
    if args.save and not (args.input or args.frames):
        parser.error("--save wymaga --input lub --frames")
    if args.save and args.input and Path(args.save).resolve() == Path(args.input).resolve():
        parser.error("Wykres nie może nadpisać pliku wejściowego")
    reader = CSIReader(args)
    receiver = LatestCSI(reader)
    plot = CSIPlot(args.component)
    if not args.save:
        plt.ion()
        plt.show(block=False)
    receiver.thread.start()
    try:
        while plt.fignum_exists(plot.figure.number):
            # Check completion before draining, so EOF cannot strand a final batch.
            finished = receiver.done.is_set()
            for frame, received_at in receiver.take():
                plot.update(frame, received_at)
            plot.draw(time.monotonic(), finished)
            if finished:
                if receiver.error:
                    print(f"Błąd odbioru: {receiver.error}", file=sys.stderr)
                    return 1
                if not plot.panels:
                    print("Nie odebrano wybranych ramek CSI.", file=sys.stderr)
                    return 1
                if args.save:
                    plot.figure.savefig(args.save, dpi=150)
                    break
                plt.ioff()
                plt.show(block=True)
                break
            # Limit rendering to about 10 Hz; the reader continues on its thread.
            if args.save:
                receiver.done.wait(0.1)
            else:
                plt.pause(0.1)
    except KeyboardInterrupt:
        pass
    finally:
        receiver.stop.set()
        receiver.thread.join(timeout=2)
        plt.close(plot.figure)
        reader.summary()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
