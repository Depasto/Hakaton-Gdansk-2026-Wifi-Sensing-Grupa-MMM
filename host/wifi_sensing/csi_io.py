"""CSI-only input shared by the standalone raw reader and visualizer."""
import argparse
import json
import sys

from .protocol import CSI, StreamParser


def positive_int(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("Wartość musi być dodatnia")
    return number


def add_input_arguments(parser):
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--port", help="Port USB matki, np. /dev/ttyUSB0")
    source.add_argument("--input", help="Odczyt zapisanego BIN v1/v2")
    parser.add_argument("--baud", type=positive_int, default=921600)
    parser.add_argument("--satellite", type=int, choices=range(2, 255), metavar="ID")
    parser.add_argument("--direction", choices=("both", "to-satellite", "to-mother"), default="both")
    parser.add_argument("--frames", type=positive_int, help="Zakończ odbiór po N wybranych ramkach CSI")


def open_input(args):
    if args.input:
        return open(args.input, "rb")
    import serial
    port = serial.Serial(port=None, baudrate=args.baud, timeout=0.1)
    port.dtr = port.rts = False
    port.port = args.port
    port.open()
    return port


class CSIReader:
    def __init__(self, args):
        self.args = args
        self.parser = StreamParser()
        self.count = 0

    def batches(self, stop=None):
        """One read at a time; stop is checked even when the serial port is idle."""
        args = self.args
        with open_input(args) as handle:
            while stop is None or not stop.is_set():
                chunk = handle.read(min(max(handle.in_waiting, 1), 4096) if args.port else 4096)
                if not chunk and args.input:
                    return
                selected = []
                for frame in self.parser.feed(chunk):
                    if frame.frame_type != CSI:
                        continue
                    if args.satellite is not None and frame.satellite_id != args.satellite:
                        continue
                    if args.direction == "to-satellite" and frame.tx_id != 1:
                        continue
                    if args.direction == "to-mother" and frame.rx_id != 1:
                        continue
                    selected.append(frame)
                    self.count += 1
                    if args.frames is not None and self.count >= args.frames:
                        yield selected
                        return
                yield selected

    def summary(self):
        print(f"CSI: {self.count}; błędne ramki: {self.parser.bad_frames}; "
              f"odrzucone bajty: {self.parser.discarded_bytes}", file=sys.stderr)


def raw_values(frame):
    # Keep every original byte, including the first word marked invalid.
    return [byte if byte < 128 else byte - 256 for byte in frame.csi_data]


def raw_json(frame, values_only=False):
    values = raw_values(frame)
    if values_only:
        return json.dumps(values)
    return json.dumps({
        "version": frame.version, "system_id": frame.system_id, "session_id": frame.session_id,
        "satellite_id": frame.satellite_id, "seq_id": frame.seq_id,
        "tx_id": frame.tx_id, "rx_id": frame.rx_id, "timestamp_us": frame.timestamp_us,
        "rssi": frame.rssi, "channel": frame.channel,
        "first_word_invalid": bool(frame.first_word_invalid), "csi_imag_real": values,
    })
