import argparse
from contextlib import ExitStack
import csv
import json
import sys
from .protocol import PairAssembler, StreamParser, CSI, FULL, STATUS_NAMES, COLLECT_REPORT, COLLECTOR_STATUS, collector_records


def main() -> None:
    parser = argparse.ArgumentParser(description="Dwukierunkowe CSI z ESP32; podczas kalibracji stój nieruchomo.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--port", help="Port USB matki, np. /dev/ttyUSB0")
    source.add_argument("--input", help="Odtworzenie zapisu BIN")
    parser.add_argument("--baud", type=int, default=921600)
    parser.add_argument("--bin", help="Zapis surowego strumienia (łącznie z błędnymi bajtami)")
    parser.add_argument("--csv", help="Zapis poprawnych ramek CSI")
    parser.add_argument("--plot", action="store_true", help="Wspólne okno: ruch CSI, progi i tabela MAC/RSSI łapacza")
    parser.add_argument("--window", type=int, default=20)
    parser.add_argument("--calibration", type=int, default=100, help="Liczba okien kalibracji")
    parser.add_argument("--multiplier", type=float, default=8.0,
                        help="Mnożnik marginesu progu ruchu (domyślnie 8); większy = mniejsza czułość")
    parser.add_argument("--median-window", type=int, default=3,
                        help="Okno mediany wyniku CSI: nieparzyste, domyślnie 3; 1 wyłącza filtr")
    parser.add_argument("--pairs", type=int, help="Zakończ po podanej liczbie pełnych par")
    parser.add_argument("--satellite", type=int, help="Odbieraj/analizuj tylko wskazane ID satelity")
    parser.add_argument("--device-sensing", metavar="CONFIG", help="Demo: ruch CSI → grupy MAC; konfiguracja DeviceSensing/demo_config.json")
    # Accept earlier launch commands; ESP is now the sole source.
    parser.add_argument("--device-source", choices=("esp",), default="esp", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.baud <= 0 or (args.pairs is not None and args.pairs <= 0):
        parser.error("--baud i --pairs muszą być dodatnie")
    if args.satellite is not None and not 2 <= args.satellite <= 254:
        parser.error("ID satelity musi być w zakresie 2–254")
    if args.device_sensing and (not args.port or args.satellite is None):
        parser.error("--device-sensing wymaga --port i --satellite; demo wymaga pomiarów ESP na żywo")
    # Prevent truncating a replay file, or opening both exports onto the same file.
    from pathlib import Path
    paths = [Path(p).resolve() for p in (args.input, args.bin, args.csv) if p]
    if len(set(paths)) != len(paths):
        parser.error("Pliki wejściowe i wyjściowe muszą być różne")
    demo = None
    if args.device_sensing:
        # Also support the established invocation from inside host/.
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from DeviceSensing.demo import DemoRuntime
        try:
            demo = DemoRuntime(args.device_sensing, args.satellite, output=lambda text: print(text, flush=True))
            if demo.config_path in paths or demo.store.path.resolve() in paths:
                parser.error("Eksport CSI nie może nadpisać konfiguracji demo ani zapisanych grup.")
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
    from .multi import MultiDetector
    try:
        detectors = MultiDetector(args.window, args.calibration, args.multiplier, args.median_window)
    except ValueError as exc:
        parser.error(str(exc))
    stream, pairs = StreamParser(), PairAssembler()
    count = 0
    plot = None
    if args.plot:
        from .plot import LivePlot
        plot = LivePlot(collector=True,
                        infrastructure=demo.config["infrastructure_macs"] if demo is not None else (),
                        recognized_macs=demo.config["recognized_macs"] if demo is not None else ())
        if demo is not None:
            def demo_output(text):
                print(text, flush=True)
                plot.message(text)
            demo.output = demo_output
    print("Kalibracja każdego satelity wymaga braku ruchu. Przy 20 wymianach/s łącznie: około 6 s × liczba satelitów.", file=sys.stderr)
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
            if demo is not None:
                stack.enter_context(demo)
            binary = stack.enter_context(open(args.bin, "wb")) if args.bin else None
            table = csv.writer(stack.enter_context(open(args.csv, "w", newline=""))) if args.csv else None
            if table:
                table.writerow(["version", "system_id", "session_id", "satellite_id", "seq_id", "rx_id", "tx_id", "timestamp_us", "rssi", "channel",
                                "first_word_invalid", "csi_len", "csi_imag_real"])
            while args.pairs is None or count < args.pairs:
                if demo is not None:
                    demo.tick()
                    if demo.stop.is_set():
                        break
                if plot:
                    plot.idle()
                    if not plot.is_open():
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
                for frame in stream.feed(chunk):
                    # Exclude every registered ESP even when its CSI is filtered out.
                    if plot and frame.frame_type in (STATUS_NAMES.keys() | COLLECTOR_STATUS.keys()):
                        plot.status(frame)
                    # Collector traffic must bypass the satellite ID filter.
                    if frame.frame_type == COLLECT_REPORT:
                        if plot:
                            plot.collector_report(frame)
                        if demo is not None:
                            demo.collector_report(frame)
                        else:
                            print(json.dumps({"event": "collector_report", "seq_id": frame.seq_id,
                                              "dropped": int.from_bytes(frame.csi_data[4:8], "little"),
                                              "devices": collector_records(frame)}), flush=True)
                        continue
                    if frame.frame_type in COLLECTOR_STATUS:
                        if demo is not None:
                            demo.collector_status(frame)
                        print(json.dumps({"event": COLLECTOR_STATUS[frame.frame_type],
                                          "mac": frame.csi_data.hex(":"), "session_id": frame.session_id}), flush=True)
                        continue
                    if demo is not None and frame.frame_type in STATUS_NAMES:
                        demo.status(frame)
                    if args.satellite is not None and frame.satellite_id != args.satellite and frame.frame_type != FULL:
                        continue
                    if frame.frame_type in STATUS_NAMES:
                        detectors.status(frame)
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
                    results = detectors.update(pair)
                    count += 1
                    if demo is not None:
                        demo.detection(pair, results)
                    else:
                        print(json.dumps({"seq_id": frame.seq_id, "satellite_id": frame.satellite_id,
                                          "system_id": frame.system_id, "session_id": frame.session_id,
                                          "directions": {f.direction: r.__dict__ for f, r in zip(pair, results)}}, allow_nan=False), flush=True)
                    if plot:
                        plot.update(pair, results)
                    if args.pairs is not None and count >= args.pairs:
                        break
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, ValueError, ImportError) as exc:
        print(f"Błąd: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    finally:
        print(f"Pary: {count}; błędne ramki: {stream.bad_frames}; odrzucone bajty: {stream.discarded_bytes}; "
              f"niepełne pary: {pairs.incomplete + len(pairs.pending)}; końcowe bajty: {len(stream.buffer)}", file=sys.stderr)
    if count == 0:
        print("Brak kompletnych pomiarów. Sprawdź rejestrację, system_id, kanał i zasilanie satelitów.", file=sys.stderr)


if __name__ == "__main__":
    main()
