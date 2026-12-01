"""Offline movement report for a CSV recorded with `python -m wifi_sensing --csv`.

The CSV is replayed through the same PairAssembler + FusedDetector as the live
program, so the RUCH / BRAK RUCHU verdict matches what the live window showed.
All links are fused into one result, whatever the number of satellites.

    python host/plot_csv.py recordings/csi.csv
    python host/plot_csv.py recordings/csi.csv --save raport.png
"""
import argparse
import csv
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wifi_sensing.fusion import FusedDetector  # noqa: E402
from wifi_sensing.protocol import CSI, Frame, PairAssembler  # noqa: E402

STATE_COLORS = {"motion": "#e5484d", "quiet": "#30a46c", "calibrating": "#8b8d98"}
STATE_LABELS = {"motion": "Ruch", "quiet": "Spokój", "calibrating": "Kalibracja"}


def row_to_frame(row):
    values = json.loads(row["csi_imag_real"])
    return Frame(seq_id=int(row["seq_id"]), rx_id=int(row["rx_id"]), tx_id=int(row["tx_id"]),
                 timestamp_us=int(row["timestamp_us"]), rssi=int(row["rssi"]), channel=int(row["channel"]),
                 first_word_invalid=bool(int(row["first_word_invalid"])),
                 csi_data=np.asarray(values, dtype=np.int16).astype(np.int8).tobytes(),
                 frame_type=CSI, version=int(row["version"]), system_id=int(row["system_id"]),
                 session_id=int(row["session_id"]))


def analyse(path, args):
    detector = FusedDetector(args.window, args.calibration, args.multiplier, args.median)
    pairs = PairAssembler()
    times, scores, states = [], [], []
    with open(path, newline="") as handle:
        for row in csv.DictReader(handle):
            if args.satellite is not None and int(row["satellite_id"]) != args.satellite:
                continue
            pair = pairs.add(row_to_frame(row))
            if pair is None:
                continue
            result = detector.update(pair)
            times.append(result.time_s)
            scores.append(np.nan if result.score is None else result.score)
            states.append(result.state)
    return np.asarray(times), np.asarray(scores), states, pairs


def episodes(times, states, gap=0.5):
    """Movement intervals, merging pauses shorter than `gap` seconds."""
    step = float(np.median(np.diff(times))) if len(times) > 1 else 0.05
    spans = []
    for t, s in zip(times, states):
        if s != "motion":
            continue
        if spans and t - spans[-1][1] <= gap:
            spans[-1][1] = t
        else:
            spans.append([t, t])
    return [(s, e + step) for s, e in spans]


def segments(times, states):
    step = float(np.median(np.diff(times))) if len(times) > 1 else 0.05
    runs, start = [], 0
    for i in range(1, len(states) + 1):
        if i == len(states) or states[i] != states[start]:
            runs.append((times[start], times[i - 1] + step, states[start]))
            start = i
    return runs


def report(times, scores, states, path, args):
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    from wifi_sensing.plot import style_intensity_axis

    judged = [s for s in states if s in ("motion", "quiet")]
    share = judged.count("motion") / len(judged) if judged else 0.0
    spans = episodes(times, states, args.gap)
    moving = sum(e - s for s, e in spans)

    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.titleweight": "bold", "axes.titlesize": 11, "axes.titlelocation": "left"})
    fig = plt.figure(figsize=(13, 7.5), facecolor="white")
    grid = fig.add_gridspec(3, 1, height_ratios=[0.6, 0.35, 3], hspace=0.45,
                            left=0.07, right=0.86, top=0.96, bottom=0.08)

    banner = fig.add_subplot(grid[0])
    banner.axis("off")
    if not judged:
        color, verdict = STATE_COLORS["calibrating"], "ZA KRÓTKIE NAGRANIE — kalibracja się nie skończyła"
    elif spans:
        color = STATE_COLORS["motion"]
        verdict = f"WYKRYTO RUCH  ·  {len(spans)} epizod(y/ów), łącznie {moving:.1f} s ({share:.0%} czasu)"
    else:
        color, verdict = STATE_COLORS["quiet"], "BRAK RUCHU  ·  sygnał stabilny przez całe nagranie"
    banner.add_patch(plt.Rectangle((0, 0), 1, 1, transform=banner.transAxes, color=color, alpha=0.12, lw=0))
    banner.add_patch(plt.Rectangle((0, 0), 0.006, 1, transform=banner.transAxes, color=color, lw=0))
    banner.text(0.02, 0.62, verdict, transform=banner.transAxes, fontsize=16, fontweight="bold", color=color, va="center")
    duration = times[-1] - times[0] if len(times) > 1 else 0
    banner.text(0.02, 0.2, f"{Path(path).name}  ·  {duration:.1f} s nagrania  ·  okno {args.window}, "
                f"kalibracja {args.calibration}, mnożnik {args.multiplier:g}, mediana {args.median}",
                transform=banner.transAxes, fontsize=9, color="#60646c", va="center")

    ribbon = fig.add_subplot(grid[1])
    for start, end, state in segments(times, states):
        ribbon.axvspan(start, end, color=STATE_COLORS[state], lw=0)
    ribbon.set_yticks([])
    ribbon.set_title("Stan w czasie")
    for side in ("left", "bottom"):
        ribbon.spines[side].set_visible(False)
    ribbon.tick_params(labelbottom=False, length=0)
    ribbon.legend(handles=[Patch(color=STATE_COLORS[s], label=STATE_LABELS[s]) for s in STATE_LABELS if s in states],
                  loc="upper left", bbox_to_anchor=(1.01, 1.6), frameon=False, fontsize=9)

    ax = fig.add_subplot(grid[2], sharex=ribbon)
    for start, end in spans:
        ax.axvspan(start, end, color=STATE_COLORS["motion"], alpha=0.1, lw=0)
    ax.plot(times, scores, color="#3e63dd", lw=1.4)
    style_intensity_axis(ax, fontsize=10)
    ax.set_xlabel("czas od początku nagrania [s]")
    ax.set_title("Intensywność ruchu w czasie")
    ax.grid(alpha=0.25, which="both")
    ax.set_xlim(times[0], times[-1] if len(times) > 1 else times[0] + 1)
    return fig, spans, share


def main():
    parser = argparse.ArgumentParser(description="Raport ruchu z pliku CSV zapisanego przez `python -m wifi_sensing --csv`.")
    parser.add_argument("csv", help="Plik CSV z nagraniem CSI")
    parser.add_argument("--save", metavar="PNG", help="Zapisz raport do pliku zamiast otwierać okno")
    parser.add_argument("--satellite", type=int, help="Tylko wskazany satelita (domyślnie wszystkie, połączone)")
    parser.add_argument("--window", type=int, default=20, help="Okno detektora w pomiarach (jak w CLI)")
    parser.add_argument("--calibration", type=int, default=100, help="Liczba okien kalibracji (jak w CLI)")
    parser.add_argument("--multiplier", type=float, default=6.0, help="Mnożnik progu (jak w CLI)")
    parser.add_argument("--median", type=int, default=5, help="Okno mediany kroczącej po normalizacji (jak w CLI)")
    parser.add_argument("--gap", type=float, default=0.5, help="Łącz epizody ruchu oddalone o mniej niż N s")
    args = parser.parse_args()
    if args.save and Path(args.save).resolve() == Path(args.csv).resolve():
        parser.error("Raport nie może nadpisać pliku CSV")
    try:
        times, scores, states, pairs = analyse(args.csv, args)
    except ValueError as exc:
        parser.error(str(exc))
    if not len(times):
        print("Brak kompletnych par pomiarów (oba kierunki z tym samym seq_id).", file=sys.stderr)
        return 1

    import matplotlib
    if args.save:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, spans, share = report(times, scores, states, args.csv, args)
    print(f"Ruch w {share:.0%} czasu po kalibracji, epizody: {len(spans)}")
    for start, end in spans:
        print(f"  ruch {start:7.2f} s – {end:7.2f} s  ({end - start:.1f} s)")
    if args.save:
        fig.savefig(args.save, dpi=150)
        print(f"Zapisano {args.save}")
    else:
        plt.show()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
