"""One plot panel per satellite; matplotlib is imported only for --plot."""
from collections import deque
import math
import matplotlib.pyplot as plt


class LivePlot:
    def __init__(self):
        plt.ion()
        self.figure = plt.figure(figsize=(10, 6))
        self.panels = {}

    def is_open(self):
        return plt.fignum_exists(self.figure.number)

    def idle(self):
        plt.pause(0.001)

    def _layout(self):
        self.figure.clear()
        count = len(self.panels)
        columns = min(2, count)
        for index, (key, panel) in enumerate(self.panels.items(), 1):
            ax = self.figure.add_subplot(math.ceil(count / columns), columns, index)
            satellite = key[1]
            ax.set(xlabel="Numer pomiaru satelity", ylabel="Wariancja amplitudy")
            panel["ax"] = ax
            panel["lines"] = [ax.plot([], [], style, label=label)[0] for style, label in (
                ("-", f"1 → {satellite}"), ("-", f"{satellite} → 1"),
                ("--", f"Próg 1 → {satellite}"), ("--", f"Próg {satellite} → 1"))]
            ax.legend(fontsize="small")
            self._draw(panel, key)
        self.figure.tight_layout()

    def _draw(self, panel, key):
        history = panel["history"]
        for line, values in zip(panel["lines"], history[1:]):
            line.set_data(history[0], values)
        panel["ax"].set_title(f"Satelita {key[1]} · {key[0]:08x}: {panel['state']}", fontsize=9)
        panel["ax"].relim()
        panel["ax"].autoscale_view()

    def status(self, frame):
        key = frame.system_id, frame.satellite_id
        if key in self.panels:
            from .protocol import OFFLINE
            if frame.frame_type == OFFLINE:
                self.panels[key]["state"] = "offline"
                self._draw(self.panels[key], key)
                self.idle()

    def update(self, pair, results):
        frame = pair[0]
        key = frame.system_id, frame.satellite_id
        if key not in self.panels:
            # Firmware supports at most 16 remembered satellites per mother.
            if len(self.panels) >= 16:
                return
            self.panels[key] = {"history": [deque(maxlen=400) for _ in range(5)],
                                "count": 0, "session": frame.session_id, "state": "warming_up"}
            self._layout()
        panel = self.panels[key]
        if panel["session"] != frame.session_id:
            panel["history"] = [deque(maxlen=400) for _ in range(5)]
            panel["count"] = 0
            panel["session"] = frame.session_id
        panel["count"] += 1
        panel["state"] = " / ".join(result.state for result in results)
        history = panel["history"]
        history[0].append(panel["count"])
        for values, value in zip(history[1:], [r.score for r in results] + [r.threshold for r in results]):
            values.append(float("nan") if value is None else value)
        self._draw(panel, key)
        self.idle()
