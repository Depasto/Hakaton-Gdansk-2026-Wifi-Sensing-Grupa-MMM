import argparse
from collections import deque
from contextlib import ExitStack
import csv
import json
import sys
from .protocol import PairAssembler, StreamParser


def main() -> None:
    parser = argparse.ArgumentParser(description="Dwukierunkowe CSI z ESP32; podczas kalibracji stój nieruchomo.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--port", help="Port USB matki, np. /dev/ttyUSB0")
    source.add_argument("--input", help="Odtworzenie zapisu BIN")
    parser.add_argument("--baud", type=int, default=921600)
    parser.add_argument("--bin", help="Zapis surowego strumienia (łącznie z błędnymi bajtami)")
    parser.add_argument("--csv", help="Zapis poprawnych ramek CSI")
    parser.add_argument("--plot", action="store_true", help="Wykres wyniku i progu obu kierunków")
    parser.add_argument("--window", type=int, default=20)
    parser.add_argument("--calibration", type=int, default=100, help="Liczba okien kalibracji")
    parser.add_argument("--multiplier", type=float, default=6.0)
    parser.add_argument("--pairs", type=int, help="Zakończ po podanej liczbie pełnych par")
    args = parser.parse_args()
    if args.baud <= 0 or (args.pairs is not None and args.pairs <= 0):
        parser.error("--baud i --pairs muszą być dodatnie")
    # Prevent truncating a replay file, or opening both exports onto the same file.
    from pathlib import Path
    paths = [Path(p).resolve() for p in (args.input, args.bin, args.csv) if p]
    if len(set(paths)) != len(paths):
        parser.error("Pliki wejściowe i wyjściowe muszą być różne")
    from .detector import MotionDetector
    try:
        detectors = [MotionDetector(args.window, args.calibration, args.multiplier) for _ in range(2)]
    except ValueError as exc:
        parser.error(str(exc))
    stream, pairs = StreamParser(), PairAssembler()
    count = 0
    plot = None
    if args.plot:
        import matplotlib.pyplot as plt
        plt.ion()
        fig, ax = plt.subplots()
        ax.set(xlabel="Numer pary", ylabel="Wariancja amplitudy", title="Kalibracja: bez ruchu")
        lines = [ax.plot([], [], label=label)[0] for label in ("A → B", "B → A", "Próg A → B", "Próg B → A")]
        ax.legend()
        plot = fig, ax, lines, [deque(maxlen=400) for _ in range(5)]
    print("Kalibracja wymaga pustego pomieszczenia lub braku ruchu przez ok. 6 s (20 Hz).", file=sys.stderr)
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
                table.writerow(["seq_id", "rx_id", "tx_id", "timestamp_us", "rssi", "channel",
                                "first_word_invalid", "csi_len", "csi_imag_real"])
            while args.pairs is None or count < args.pairs:
                if plot and not plt.fignum_exists(plot[0].number):
                    break
                chunk = handle.read(min(max(handle.in_waiting, 1), 4096) if args.port else 4096)
                if not chunk:
                    if not args.port:
                        break
                    if plot:
                        plt.pause(0.001)
                    continue
                if binary:
                    binary.write(chunk)
                for frame in stream.feed(chunk):
                    if frame.frame_type != 2:
                        continue
                    if table:
                        raw = [v if v < 128 else v - 256 for v in frame.csi_data]
                        table.writerow([frame.seq_id, frame.rx_id, frame.tx_id, frame.timestamp_us, frame.rssi,
                                        frame.channel, int(frame.first_word_invalid), len(raw), json.dumps(raw)])
                    pair = pairs.add(frame)
                    if pair is None:
                        continue
                    results = [detector.update(f) for detector, f in zip(detectors, pair)]
                    count += 1
                    print(json.dumps({"seq_id": frame.seq_id,
                                      "directions": {f.direction: r.__dict__ for f, r in zip(pair, results)}}, allow_nan=False))
                    if plot:
                        fig, ax, lines, history = plot
                        history[0].append(count)
                        for values, value in zip(history[1:], [r.score for r in results] + [r.threshold for r in results]):
                            values.append(float("nan") if value is None else value)
                        for line, values in zip(lines, history[1:]):
                            line.set_data(history[0], values)
                        ax.set_title(" / ".join(r.state for r in results))
                        ax.relim()
                        ax.autoscale_view()
                        plt.pause(0.001)
                    if args.pairs is not None and count >= args.pairs:
                        break
    except KeyboardInterrupt:
        pass
    finally:
        print(f"Pary: {count}; błędne ramki: {stream.bad_frames}; odrzucone bajty: {stream.discarded_bytes}; "
              f"niepełne pary: {pairs.incomplete + len(pairs.pending)}; końcowe bajty: {len(stream.buffer)}", file=sys.stderr)
    if count == 0:
        print("Brak kompletnych pomiarów. Sprawdź role, kanał, zasilanie i oba urządzenia.", file=sys.stderr)


if __name__ == "__main__":
    main()
