import argparse
from contextlib import ExitStack
import csv
import json
import sys
from .protocol import PairAssembler, StreamParser, CSI, FULL, STATUS_NAMES


def main() -> None:
    parser = argparse.ArgumentParser(description="Dwukierunkowe CSI z ESP32; podczas kalibracji stój nieruchomo.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--port", help="Port USB matki, np. /dev/ttyUSB0")
    source.add_argument("--input", help="Odtworzenie zapisu BIN")
    parser.add_argument("--baud", type=int, default=921600)
    parser.add_argument("--bin", help="Zapis surowego strumienia (łącznie z błędnymi bajtami)")
    parser.add_argument("--csv", help="Zapis poprawnych ramek CSI (przy --port domyślnie recordings/csi-RRRR-MM-DD-GGhMM.csv)")
    parser.add_argument("--no-csv", action="store_true", help="Nie zapisuj automatycznie CSV przy odbiorze z portu")
    parser.add_argument("--no-report", action="store_true", help="Nie twórz raportu PNG po zakończeniu zapisu CSV")
    parser.add_argument("--plot", action="store_true", help="Wykres wyniku i progu obu kierunków")
    parser.add_argument("--window", type=int, default=20)
    parser.add_argument("--calibration", type=int, default=100, help="Liczba okien kalibracji")
    parser.add_argument("--multiplier", type=float, default=6.0)
    parser.add_argument("--median", type=int, default=5,
                        help="Okno filtra mediany kroczącej po normalizacji, w pomiarach (1 = wyłączony)")
    parser.add_argument("--pairs", type=int, help="Zakończ po podanej liczbie pełnych par")
    parser.add_argument("--satellite", type=int, help="Odbieraj/analizuj tylko wskazane ID satelity")
    args = parser.parse_args()
    if args.baud <= 0 or (args.pairs is not None and args.pairs <= 0):
        parser.error("--baud i --pairs muszą być dodatnie")
    if args.satellite is not None and not 2 <= args.satellite <= 254:
        parser.error("ID satelity musi być w zakresie 2–254")
    from pathlib import Path
    if args.csv and args.no_csv:
        parser.error("--csv i --no-csv wykluczają się")
    if args.port and not args.csv and not args.no_csv:
        from datetime import datetime
        recordings = Path(__file__).resolve().parents[2] / "recordings"
        recordings.mkdir(exist_ok=True)
        # Readable start time, e.g. csi-2026-12-01-23h12.csv (':' is not allowed on Windows).
        stem = datetime.now().strftime("csi-%Y-%m-%d-%Hh%M")
        target, suffix = recordings / f"{stem}.csv", 2
        while target.exists():
            target, suffix = recordings / f"{stem}-{suffix}.csv", suffix + 1
        args.csv = str(target)
    # Prevent truncating a replay file, or opening both exports onto the same file.
    paths = [Path(p).resolve() for p in (args.input, args.bin, args.csv) if p]
    if len(set(paths)) != len(paths):
        parser.error("Pliki wejściowe i wyjściowe muszą być różne")
    from .fusion import FusedDetector
    try:
        detectors = FusedDetector(args.window, args.calibration, args.multiplier, args.median)
    except ValueError as exc:
        parser.error(str(exc))
    stream, pairs = StreamParser(), PairAssembler()
    count = 0
    plot = None
    if args.plot:
        from .plot import LivePlot
        plot = LivePlot()
    print("Kalibracja wymaga braku ruchu przez pierwsze kilka sekund (dłużej przy większej liczbie satelitów).", file=sys.stderr)
    try:
        with ExitStack() as stack:
            if args.port:
                import serial
                serial_port = serial.Serial(port=None, baudrate=args.baud, timeout=0.1)
                serial_port.dtr = False
                serial_port.rts = False
                serial_port.port = args.port
                serial_port.open()
                handle = stack.enter_context(serial_port)
            else:
                handle = stack.enter_context(open(args.input, "rb"))
            binary = stack.enter_context(open(args.bin, "wb")) if args.bin else None
            table = csv.writer(stack.enter_context(open(args.csv, "w", newline=""))) if args.csv else None
            if table:
                table.writerow(["version", "system_id", "session_id", "satellite_id", "seq_id", "rx_id", "tx_id", "timestamp_us", "rssi", "channel",
                                "first_word_invalid", "csi_len", "csi_imag_real"])
            while args.pairs is None or count < args.pairs:
                if plot and not plot.is_open():
                    break
                chunk = handle.read(min(max(handle.in_waiting, 1), 4096) if args.port else 4096)
                if not chunk:
                    if not args.port:
                        break
                    if plot:
                        plot.idle()
                    continue
                if binary:
                    binary.write(chunk)
                if plot and args.port:
                    plot.backlog_bytes = handle.in_waiting
                for frame in stream.feed(chunk):
                    if args.satellite is not None and frame.satellite_id != args.satellite and frame.frame_type != FULL:
                        continue
                    if frame.frame_type in STATUS_NAMES:
                        detectors.status(frame)
                        if plot:
                            plot.status(frame)
                        print(json.dumps({"event": STATUS_NAMES[frame.frame_type], "satellite_id": frame.tx_id,
                                          "mac": frame.csi_data.hex(":"), "system_id": frame.system_id,
                                          "session_id": frame.session_id, "registration_nonce": frame.seq_id}), flush=True)
                        continue
                    if frame.frame_type != CSI:
                        continue
                    if table:
                        raw = [v if v < 128 else v - 256 for v in frame.csi_data]
                        table.writerow([frame.version, frame.system_id, frame.session_id, frame.satellite_id,
                                        frame.seq_id, frame.rx_id, frame.tx_id, frame.timestamp_us, frame.rssi,
                                        frame.channel, int(frame.first_word_invalid), len(raw), json.dumps(raw)])
                    pair = pairs.add(frame)
                    if pair is None:
                        continue
                    fused = detectors.update(pair)
                    results = fused.results
                    count += 1
                    print(json.dumps({"seq_id": frame.seq_id, "satellite_id": frame.satellite_id,
                                      "system_id": frame.system_id, "session_id": frame.session_id,
                                      "directions": {f.direction: r.__dict__ for f, r in zip(pair, results)},
                                      "movement": {"state": fused.state, "score": fused.score}}, allow_nan=False), flush=True)
                    if plot:
                        plot.update(fused)
                    if args.pairs is not None and count >= args.pairs:
                        break
    except KeyboardInterrupt:
        pass
    finally:
        print(f"Pary: {count}; błędne ramki: {stream.bad_frames}; odrzucone bajty: {stream.discarded_bytes}; "
              f"niepełne pary: {pairs.incomplete + len(pairs.pending)}; końcowe bajty: {len(stream.buffer)}", file=sys.stderr)
    if count == 0:
        print("Brak kompletnych pomiarów. Sprawdź rejestrację, system_id, kanał i zasilanie satelitów.", file=sys.stderr)
    if args.csv and Path(args.csv).exists():
        print(f"CSV: {Path(args.csv).resolve()}", file=sys.stderr)
        if count and not args.no_report:
            make_report(args)


def make_report(args) -> None:
    """Render host/plot_csv.py's PNG next to the CSV, in a separate process."""
    import subprocess
    from pathlib import Path
    csv_path = Path(args.csv).resolve()
    command = [sys.executable, str(Path(__file__).resolve().parents[1] / "plot_csv.py"), str(csv_path),
               "--save", str(csv_path.with_suffix(".png")), "--window", str(args.window),
               "--calibration", str(args.calibration), "--multiplier", str(args.multiplier),
               "--median", str(args.median)]
    if args.satellite is not None:
        command += ["--satellite", str(args.satellite)]
    print("Tworzenie raportu ruchu…", file=sys.stderr)
    try:
        # Report output goes to stderr so stdout stays pure JSON for pipelines.
        subprocess.run(command, check=True, stdout=sys.stderr)
    except (OSError, subprocess.CalledProcessError, KeyboardInterrupt) as exc:
        print(f"Nie udało się utworzyć raportu: {exc}", file=sys.stderr)


if __name__ == "__main__":
    main()
