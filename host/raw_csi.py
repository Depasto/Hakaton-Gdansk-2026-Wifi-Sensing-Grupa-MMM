"""Print only CSI frames as JSON lines; no motion detection or calibration."""
import argparse
import sys

from wifi_sensing.csi_io import CSIReader, add_input_arguments, raw_json


def main():
    parser = argparse.ArgumentParser(description="Surowe CSI: jeden pomiar na linię JSON.")
    add_input_arguments(parser)
    parser.add_argument("--values-only", action="store_true", help="Tylko tablice int8 imaginary/real, bez metadanych")
    args = parser.parse_args()
    reader = CSIReader(args)
    try:
        for batch in reader.batches():
            for frame in batch:
                print(raw_json(frame, args.values_only), flush=True)
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        print(f"Błąd odczytu/zapisu: {exc}", file=sys.stderr)
        return 1
    finally:
        reader.summary()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
