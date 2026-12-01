"""One large live window: fused movement verdict and fused score; --plot only."""
from collections import deque
import time

import matplotlib.pyplot as plt

STATES = {
    "motion": ("RUCH", "#e5484d", "#fdecec"),
    "quiet": ("BRAK RUCHU", "#30a46c", "#eaf6ef"),
    "calibrating": ("KALIBRACJA — nie ruszaj się", "#8b8d98", "#f1f1f3"),
    "waiting": ("OCZEKIWANIE NA POMIARY", "#8b8d98", "#ffffff"),
}
HISTORY_S = 30.0


def style_intensity_axis(ax, fontsize=11):
    """Log Y axis read as 'how many times the detection threshold', with labels."""
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
    ax.set_yscale("log")
    ax.yaxis.set_major_locator(LogLocator(base=10, subs=(1.0, 2.0, 5.0)))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}×".replace(".", ",")))
    ax.yaxis.set_minor_formatter(NullFormatter())
    ax.axhline(1.0, color="#1c2024", lw=1.4, ls="--")
    ax.set_ylabel("Intensywność ruchu\n(ile razy powyżej progu wykrycia)", fontsize=fontsize)
    trans = ax.get_yaxis_transform()
    ax.text(0.01, 1.0, "próg wykrycia ruchu (1×)", transform=trans, ha="left", va="center",
            fontsize=fontsize - 1, color="#1c2024", fontweight="bold", zorder=5,
            bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="none", alpha=0.85))
    ax.text(0.995, 0.97, "▲ powyżej linii: RUCH", transform=ax.transAxes, ha="right", va="top",
            fontsize=fontsize - 1, color="#e5484d")
    ax.text(0.995, 0.03, "▼ poniżej linii: spokój", transform=ax.transAxes, ha="right", va="bottom",
            fontsize=fontsize - 1, color="#30a46c")


class LivePlot:
    # A full matplotlib redraw costs 30-100 ms, more than the 50 ms between
    # exchanges. Redrawing every pair let the serial backlog (and so the delay
    # of the RUCH / BRAK RUCHU display) grow for as long as the program ran.
    # Data is recorded for every pair; the screen is refreshed at most this often.
    def __init__(self, interval: float = 0.2):
        self.interval = interval
        self.last_draw = 0.0
        self.dirty = False
        self.backlog_bytes = 0  # Unread serial bytes, set by the reader loop.
        self.state = "waiting"
        self.times, self.scores, self.states = deque(), deque(), deque()
        plt.ion()
        self.figure = plt.figure(figsize=(13, 7.5), facecolor="white")
        try:
            self.figure.canvas.manager.set_window_title("WiFi Sensing — ruch")
        except AttributeError:
            pass
        self.banner = self.figure.text(0.5, 0.91, "", ha="center", va="center", fontsize=40,
                                       fontweight="bold", color="white",
                                       bbox=dict(boxstyle="round,pad=0.45", fc="#8b8d98", ec="none"))
        self.ax = self.figure.add_axes((0.09, 0.09, 0.88, 0.68))
        for side in ("top", "right"):
            self.ax.spines[side].set_visible(False)
        self.line, = self.ax.plot([], [], color="#3e63dd", lw=2)
        style_intensity_axis(self.ax)
        self.ax.set_xlabel("czas [s]", fontsize=11)
        self.ax.grid(alpha=0.25, which="both")
        self.spans = []
        self._render()

    def is_open(self):
        return plt.fignum_exists(self.figure.number)

    def idle(self):
        self.refresh(force=True)

    def refresh(self, force=False):
        now = time.monotonic()
        if not force and now - self.last_draw < self.interval:
            return
        if self.dirty:
            self._render()
            self.dirty = False
        self.last_draw = now
        plt.pause(0.001)

    def status(self, frame):
        """Device status changes are reflected through the fused result."""

    def update(self, result):
        self.times.append(result.time_s)
        self.scores.append(float("nan") if result.score is None else result.score)
        self.states.append(result.state)
        while self.times and self.times[-1] - self.times[0] > HISTORY_S:
            self.times.popleft(), self.scores.popleft(), self.states.popleft()
        self.state = result.state
        self.dirty = True
        self.refresh()

    def _render(self):
        label, color, tint = STATES[self.state]
        self.banner.set_text(label)
        self.banner.get_bbox_patch().set_facecolor(color)
        self.ax.set_facecolor(tint)
        for span in self.spans:
            span.remove()
        self.spans = []
        if not self.times:
            return
        times = list(self.times)
        self.line.set_data(times, list(self.scores))
        start = 0
        for i in range(1, len(times) + 1):
            if i == len(times) or self.states[i] != self.states[start]:
                if self.states[start] == "motion":
                    self.spans.append(self.ax.axvspan(times[start], times[i - 1], color="#e5484d", alpha=0.15, lw=0))
                start = i
        self.ax.set_xlim(max(times[-1] - HISTORY_S, times[0]), max(times[-1], times[0] + 1))
        finite = [s for s in self.scores if s == s and s > 0]
        if finite:
            self.ax.set_ylim(min(min(finite), 0.5) / 1.5, max(max(finite), 2.0) * 1.5)
