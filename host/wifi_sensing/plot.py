"""CSI charts and live collector metadata in one optional matplotlib window."""
from collections import deque
import math
import time
import textwrap
import matplotlib.pyplot as plt

from .protocol import (COLLECT_ONLINE, COLLECT_OFFLINE, ONLINE, OFFLINE, FULL,
                       collector_records)


class LivePlot:
    DEVICE_TTL = 10
    MAX_DEVICES = 256
    DISPLAY_ROWS = 10

    def __init__(self, collector=False, infrastructure=(), clock=time.monotonic, recognized_macs=()):
        plt.ion()
        self.figure = plt.figure(figsize=(14, 8))
        self.figure.canvas.manager.set_window_title("Wi-Fi Sensing — ruch i MAC")
        self.clock = clock
        self.panels = {}
        self.show_collector = collector
        self.infrastructure = set(infrastructure)
        self.recognized_macs = frozenset(mac.lower() for mac in recognized_macs)
        self.devices = {}
        self.collector_key = None
        self.collector_seq = None
        self.collector_last = None
        self.collector_channel = None
        self.collector_drops = 0
        self.collector_gaps = 0
        self.device_evictions = 0
        self.next_draw = 0
        self.session_message = ""
        self.group_message = ""
        self._layout()

    def is_open(self):
        return plt.fignum_exists(self.figure.number)

    def _enable_collector(self):
        if not self.show_collector:
            self.show_collector = True
            self._layout()

    def _layout(self):
        self.figure.clear()
        self.figure.suptitle("Wi-Fi Sensing — ruch i urządzenia", fontsize=16, fontweight="bold")
        outer = self.figure.add_gridspec(1, 2 if self.show_collector else 1,
                                       left=0.07, right=0.98, top=0.84, bottom=0.22, wspace=0.22,
                                       width_ratios=[1.15, 1] if self.show_collector else [1])
        count = max(1, len(self.panels))
        columns = 1 if self.show_collector else min(2, count)
        plots = outer[0].subgridspec(math.ceil(count / columns), columns, hspace=0.9)
        if not self.panels:
            ax = self.figure.add_subplot(plots[0])
            ax.set_axis_off()
            ax.text(0.5, 0.5, "CZEKAM NA DANE CSI\nWłącz matkę i satelitę.",
                    transform=ax.transAxes, ha="center", va="center", fontsize=14, color="#52616b")
        for index, (key, panel) in enumerate(self.panels.items()):
            ax = self.figure.add_subplot(plots[index])
            satellite = key[1]
            ax.set(xlabel="Numer pomiaru", ylabel="Wariancja amplitudy CSI")
            ax.grid(alpha=0.2)
            panel["ax"] = ax
            panel["lines"] = [ax.plot([], [], style, label=label)[0] for style, label in (
                ("-", f"Matka → satelita {satellite}"), ("-", f"Satelita {satellite} → matka"),
                ("--", "Próg matka → satelita"), ("--", "Próg satelita → matka"))]
            ax.legend(fontsize=8, loc="upper left")
        self.collector_ax = self.figure.add_subplot(outer[1]) if self.show_collector else None
        self.session_text = self.figure.text(0.07, 0.12, "", fontsize=11, va="top")
        self.group_text = self.figure.text(0.07, 0.055, "", fontsize=10, va="top", color="#52616b")
        self.next_draw = 0

    def message(self, text):
        """Show session outcomes without replacing them with per-device log lines."""
        if text.startswith(("GOTOWY:", "NIEGOTOWY:", "RUCH:", "SESJA ")):
            self.session_message = text
            if text.startswith(("RUCH:", "SESJA ", "NIEGOTOWY:")):
                self.group_message = ""
        elif text.startswith("Grupa:"):
            self.group_message = text
        elif text.startswith("Zapis wymaga"):
            self.group_message += "\n" + text + " (w terminalu)"
        elif text.startswith(("ZAPISANO:", "Błąd komendy:")):
            self.session_message = text

    @staticmethod
    def _state(states):
        if states == "offline":
            return "SATELITA OFFLINE", "#b45309"
        parts = states.split(" / ")
        if any(s in ("warming_up", "calibrating") for s in parts):
            return "KALIBRACJA — STÓJ NIERUCHOMO", "#b45309"
        if any(s not in ("quiet", "motion") for s in parts):
            return "BRAK WIARYGODNEGO POMIARU", "#b45309"
        return ("RUCH", "#c62828") if "motion" in parts else ("BRAK RUCHU", "#237a3b")

    def _draw(self, panel, key, now):
        history = panel["history"]
        for line, values in zip(panel["lines"], history[1:]):
            line.set_data(history[0], values)
        title, color = self._state(panel["state"])
        if now - panel["last"] > 2:
            title, color = "BRAK AKTUALNYCH DANYCH CSI", "#b45309"
        panel["ax"].set_title(f"Satelita {key[1]}: {title}\n{panel['metrics']}",
                             fontsize=10, fontweight="bold", color=color)
        panel["ax"].relim()
        panel["ax"].autoscale_view()

    def _prune(self, now):
        for mac, device in list(self.devices.items()):
            if now - device["seen"] > self.DEVICE_TTL:
                del self.devices[mac]

    def _draw_collector(self, now):
        ax = self.collector_ax
        ax.clear()
        ax.set_axis_off()
        self._prune(now)
        fresh = self.collector_last is not None and now - self.collector_last <= 1
        if not fresh:
            title = "ŁAPACZ: BRAK AKTUALNYCH RAPORTÓW"
            color = "#b45309"
        elif self.devices:
            title = f"WIDOCZNE MAC (OSTATNIE {self.DEVICE_TTL} s): {len(self.devices)}"
            color = "#237a3b"
        else:
            title = "ŁAPACZ DZIAŁA — BRAK PRÓBEK MAC"
            color = "#b45309"
        ax.text(0, 1.12, title, transform=ax.transAxes, fontsize=11, weight="bold", color=color)
        channel = self.collector_channel if self.collector_channel is not None else "—"
        age = "—" if self.collector_last is None else f"{now - self.collector_last:.1f} s temu"
        ax.text(0, 1.02, f"Kanał: {channel}  |  Ostatni raport: {age}\n"
                f"Utracone próbki: {self.collector_drops}  |  Brakujące raporty: {self.collector_gaps}",
                transform=ax.transAxes, fontsize=10, va="top", linespacing=1.6)
        ax.text(0, 0.87, f"Obserwacje z ostatnich {self.DEVICE_TTL} s (bez ESP zestawu)",
                transform=ax.transAxes, fontsize=10, color="#52616b")
        rows = sorted(self.devices.items(), key=lambda item: (-item[1]["seen"], item[0]))[:self.DISPLAY_ROWS]
        if rows:
            table = ax.table(cellText=[[
                mac, str(d["rssi"]), str(d["channel"]), str(d["samples"]), f"{now - d['seen']:.1f} s"
            ] for mac, d in rows], colLabels=["MAC", "dBm", "Kanał", "Próbki", "Wiek"],
                colWidths=[0.47, 0.12, 0.12, 0.13, 0.16], cellLoc="center",
                bbox=[0, 0.80 - 0.05 * (len(rows) + 1), 1, 0.05 * (len(rows) + 1)])
            table.auto_set_font_size(False)
            table.set_fontsize(9)
            for (row, column), cell in table.get_celld().items():
                cell.set_edgecolor("#dce2e5")
                cell.set_facecolor("#e8eef2" if row == 0 else ("#f4f7f8" if row % 2 else "white"))
                if row == 0:
                    cell.set_text_props(weight="bold")
                elif column == 0:
                    cell.set_text_props(fontfamily="monospace")
        else:
            hint = ("Raporty dochodzą. Zapewnij aktywność urządzeń\nw paśmie 2,4 GHz na kanale łapacza."
                    if fresh else "Włącz łapacz i sprawdź połączenie z matką.\nUSB komputera musi być podłączone do matki.")
            ax.text(0, 0.68, hint, transform=ax.transAxes, fontsize=11, va="top", linespacing=1.7)
        if fresh and self.recognized_macs and self.recognized_macs <= self.devices.keys():
            ax.text(0, 0.80 - 0.05 * (len(rows) + 1) - 0.055, "Użytkownik rozpoznany",
                    transform=ax.transAxes, fontsize=14, fontweight="bold", color="#237a3b", va="top")
        note = "Brak próbki nie oznacza nieobecności urządzenia."
        if len(self.devices) > self.DISPLAY_ROWS:
            note = f"Pokazano {self.DISPLAY_ROWS} z {len(self.devices)} adresów.\n" + note
        if self.device_evictions:
            note += "\nLimit tabeli: starsze adresy są usuwane."
        ax.text(0, 0.04, note, transform=ax.transAxes, fontsize=9, color="#52616b", va="bottom")

    def idle(self):
        now = self.clock()
        if now < self.next_draw or not self.is_open():
            return
        self.next_draw = now + 0.2  # Rendering must not block the USB stream per CSI frame.
        for key, panel in self.panels.items():
            self._draw(panel, key, now)
        if self.show_collector:
            self._draw_collector(now)
        self.session_text.set_text(textwrap.fill(self.session_message, 110))
        self.group_text.set_text(textwrap.fill(self.group_message, 120))
        self.figure.canvas.draw_idle()
        plt.pause(0.001)

    def status(self, frame):
        if frame.frame_type in (ONLINE, OFFLINE, FULL, COLLECT_ONLINE, COLLECT_OFFLINE):
            mac = frame.csi_data.hex(":")
            self.infrastructure.add(mac)
            self.devices.pop(mac, None)
        if frame.frame_type in (COLLECT_ONLINE, COLLECT_OFFLINE):
            self._enable_collector()
            key = frame.system_id, frame.session_id, frame.seq_id
            if key != self.collector_key or frame.frame_type == COLLECT_OFFLINE:
                self.devices.clear()
                self.collector_last = None
                self.collector_seq = None
                self.collector_gaps = 0
                self.collector_drops = 0
                self.device_evictions = 0
            self.collector_key = key
        key = frame.system_id, frame.satellite_id
        if key in self.panels and frame.frame_type == OFFLINE:
            self.panels[key]["state"] = "offline"
        self.idle()

    def collector_report(self, frame):
        self._enable_collector()
        now = self.clock()
        self._prune(now)
        key = frame.system_id, frame.session_id, int.from_bytes(frame.csi_data[:4], "little")
        if key != self.collector_key:
            self.devices.clear()
            self.collector_seq = None
            self.collector_gaps = 0
            self.device_evictions = 0
        if self.collector_seq is not None:
            if frame.seq_id <= self.collector_seq:
                return
            self.collector_gaps += frame.seq_id - self.collector_seq - 1
        self.collector_key, self.collector_seq = key, frame.seq_id
        self.collector_last, self.collector_channel = now, frame.channel
        self.collector_drops = int.from_bytes(frame.csi_data[4:8], "little")
        for record in collector_records(frame):
            mac = record["mac"]
            if mac in self.infrastructure:
                continue
            seen = now - record["age_ms"] / 1000
            previous = self.devices.get(mac)
            if previous is not None and seen < previous["seen"]:
                continue
            if previous is None and len(self.devices) >= self.MAX_DEVICES:
                oldest = min(self.devices, key=lambda address: self.devices[address]["seen"])
                del self.devices[oldest]
                self.device_evictions += 1
            self.devices[mac] = dict(rssi=record["rssi"], channel=record["channel"], seen=seen,
                                     samples=(previous["samples"] if previous else 0) + 1)
        self.idle()

    def update(self, pair, results):
        frame = pair[0]
        key = frame.system_id, frame.satellite_id
        if key not in self.panels:
            if len(self.panels) >= 16:
                return
            self.panels[key] = {"history": [deque(maxlen=400) for _ in range(5)],
                                "count": 0, "session": frame.session_id, "state": "warming_up",
                                "last": self.clock(), "metrics": ""}
            self._layout()
        panel = self.panels[key]
        if panel["session"] != frame.session_id:
            panel["history"] = [deque(maxlen=400) for _ in range(5)]
            panel["count"] = 0
            panel["session"] = frame.session_id
        panel["count"] += 1
        panel["last"] = self.clock()
        panel["state"] = " / ".join(result.state for result in results)
        number = lambda value: "—" if value is None else f"{value:.2f}"
        panel["metrics"] = "\n".join(
            f"{f.direction}: wynik {number(r.score)} / próg {number(r.threshold)} | RSSI {f.rssi} dBm"
            for f, r in zip(pair, results))
        history = panel["history"]
        history[0].append(panel["count"])
        for values, value in zip(history[1:], [r.score for r in results] + [r.threshold for r in results]):
            values.append(float("nan") if value is None else value)
        self.idle()
