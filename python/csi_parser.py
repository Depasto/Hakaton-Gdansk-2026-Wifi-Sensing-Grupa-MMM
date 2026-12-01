"""Parser danych CSI (Channel State Information) z ESP32.

Obsługuje standardowe linie CSV z ESP-IDF (esp-csi) oraz ESP32-CSI-Tool,
zarówno z plików offline, jak i ze strumienia na żywo z portu szeregowego (UART).
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import numpy as np

# Indeksy podnośnych nieużywanych (guard + DC) dla standardowych 64 podnośnych (20 MHz, HT20/L-LTF)
DEFAULT_NULL_SUBCARRIERS_64 = (0, 1, 2, 3, 4, 5, 32, 59, 60, 61, 62, 63)


@dataclass
class CSIFrame:
    """Pojedyncza sparsowana ramka CSI."""

    timestamp: float
    mac: str
    rssi: int
    amplitude: np.ndarray
    phase: np.ndarray
    raw_complex: np.ndarray


def filter_null_subcarriers(
    values: np.ndarray,
    null_indices: tuple[int, ...] = DEFAULT_NULL_SUBCARRIERS_64,
) -> np.ndarray:
    """Usuwa puste/krawędziowe podnośne (guard + DC), jeśli rozmiar wektora to 64."""
    if values.size == 64:
        mask = np.ones(64, dtype=bool)
        mask[list(null_indices)] = False
        return values[mask]
    return values


def extract_timestamp(fields: list[str], fallback_timestamp: float | None = None) -> float:
    """Odczytuje local_timestamp z nagłówka CSI_DATA.

    Klasyczny ESP-IDF (ESP32/S3): indeks 18.
    Krótszy nagłówek ESP32-C5/C6: indeks 9.
    """
    ts_index: int | None = None
    # Klasyczny format: type..sgi(13)..local_timestamp(18)..first_word
    if len(fields) >= 19:
        ts_index = 18
    # C5/C6: type,seq,mac,rssi,...,channel,local_timestamp(9),...
    elif len(fields) >= 10:
        ts_index = 9

    if ts_index is not None:
        try:
            return float(fields[ts_index])
        except ValueError:
            pass

    if fallback_timestamp is not None:
        return fallback_timestamp
    return time.time()


def parse_csi_line(
    line: str,
    target_mac: str | None = None,
    drop_null_subcarriers: bool = True,
    fallback_timestamp: float | None = None,
) -> CSIFrame | None:
    """Parsuje pojedynczą linię CSI_DATA do obiektu CSIFrame.

    Zwraca None, jeśli linia nie jest poprawną ramką CSI lub nie pasuje do target_mac.
    """
    line = line.strip()
    if not line.startswith("CSI_DATA"):
        return None

    bracket_start = line.find("[")
    bracket_end = line.rfind("]")
    if bracket_start == -1 or bracket_end == -1 or bracket_end <= bracket_start:
        return None

    head = line[:bracket_start].rstrip(" ,\"'")
    fields = [f.strip().strip("\"'") for f in head.split(",")]
    if len(fields) < 4:
        return None

    mac = fields[2]
    if target_mac and mac.lower() != target_mac.lower():
        return None

    try:
        rssi = int(fields[3])
    except ValueError:
        return None

    ts = extract_timestamp(fields, fallback_timestamp=fallback_timestamp)

    raw_str = line[bracket_start + 1 : bracket_end].strip()
    if not raw_str:
        return None

    # Obsługa separatora przecinkowego lub spacji (ESP-IDF vs ESP32-CSI-Tool)
    sep = "," if "," in raw_str else " "
    raw = np.fromstring(raw_str, sep=sep, dtype=np.int8)
    if raw.size == 0 or raw.size % 2 != 0:
        return None

    # ESP-IDF zwraca pary [imag, real]
    imag = raw[0::2].astype(np.float32)
    real = raw[1::2].astype(np.float32)
    csi_complex = real + 1j * imag

    if drop_null_subcarriers:
        csi_complex = filter_null_subcarriers(csi_complex)

    amplitude = np.abs(csi_complex)
    phase = np.angle(csi_complex)

    return CSIFrame(
        timestamp=ts,
        mac=mac,
        rssi=rssi,
        amplitude=amplitude,
        phase=phase,
        raw_complex=csi_complex,
    )


def parse_csi_file(
    path: str | Path,
    target_mac: str | None = None,
    drop_null_subcarriers: bool = True,
) -> list[CSIFrame]:
    """Wczytuje i parsuje wszystkie poprawne ramki CSI z pliku tekstowego/CSV."""
    frames: list[CSIFrame] = []
    with Path(path).open("r", encoding="utf-8", errors="ignore") as f:
        for idx, line in enumerate(f):
            frame = parse_csi_line(
                line,
                target_mac=target_mac,
                drop_null_subcarriers=drop_null_subcarriers,
                fallback_timestamp=float(idx),
            )
            if frame is not None:
                frames.append(frame)
    return frames


def stream_csi_serial(
    port: str,
    baudrate: int = 115200,
    target_mac: str | None = None,
    drop_null_subcarriers: bool = True,
) -> Iterator[CSIFrame]:
    """Czyta i parsuje ramki CSI na żywo z portu szeregowego (UART/USB)."""
    import serial  # leniwy import, aby testy offline działały bez pyserial

    with serial.Serial(port, baudrate=baudrate, timeout=1.0) as ser:
        while True:
            raw_bytes = ser.readline()
            if not raw_bytes:
                continue
            line = raw_bytes.decode("utf-8", errors="ignore")
            frame = parse_csi_line(
                line,
                target_mac=target_mac,
                drop_null_subcarriers=drop_null_subcarriers,
            )
            if frame is not None:
                yield frame


def frames_to_amplitude_matrix(frames: list[CSIFrame]) -> np.ndarray:
    """Konwertuje listę ramek o tej samej liczbie podnośnych do macierzy (N, K)."""
    if not frames:
        return np.empty((0, 0), dtype=np.float32)
    expected_len = frames[0].amplitude.size
    valid = [f.amplitude for f in frames if f.amplitude.size == expected_len]
    return np.vstack(valid)


def save_amplitudes_csv(frames: list[CSIFrame], output_path: str | Path) -> None:
    """Zapisuje sparsowane amplitudy wraz z metadanymi (timestamp, mac, rssi) do CSV."""
    if not frames:
        return
    num_sc = frames[0].amplitude.size
    header = ["timestamp", "mac", "rssi"] + [f"sc_{i}" for i in range(num_sc)]
    with Path(output_path).open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for frame in frames:
            if frame.amplitude.size != num_sc:
                continue
            writer.writerow(
                [frame.timestamp, frame.mac, frame.rssi]
                + [f"{v:.4f}" for v in frame.amplitude]
            )


def main() -> int:
    parser = argparse.ArgumentParser(description="Parser danych CSI z ESP32")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, help="Ścieżka do pliku z logami CSI")
    source.add_argument("--port", type=str, help="Port szeregowy, np. /dev/ttyUSB0 lub COM3")
    parser.add_argument("--baud", type=int, default=115200, help="Prędkość UART (domyślnie 115200)")
    parser.add_argument("--mac", type=str, default=None, help="Filtruj tylko ramki z tego MAC nadajnika")
    parser.add_argument("--keep-nulls", action="store_true", help="Nie usuwaj pustych podnośnych")
    parser.add_argument("--output", type=Path, default=None, help="Zapisz sparsowane amplitudy do CSV")
    parser.add_argument("--limit", type=int, default=0, help="Limit ramek w trybie --port (0 = bez limitu)")
    args = parser.parse_args()

    drop_nulls = not args.keep_nulls

    if args.file:
        frames = parse_csi_file(args.file, target_mac=args.mac, drop_null_subcarriers=drop_nulls)
        matrix = frames_to_amplitude_matrix(frames)
        print(f"Sparsowano ramek: {len(frames)}, macierz amplitud: {matrix.shape}")
        if args.output and frames:
            save_amplitudes_csv(frames, args.output)
            print(f"Zapisano do: {args.output}")
        return 0

    collected: list[CSIFrame] = []
    try:
        for frame in stream_csi_serial(
            args.port,
            baudrate=args.baud,
            target_mac=args.mac,
            drop_null_subcarriers=drop_nulls,
        ):
            collected.append(frame)
            print(
                f"[{len(collected)}] mac={frame.mac} rssi={frame.rssi} "
                f"subcarriers={frame.amplitude.size} mean_amp={frame.amplitude.mean():.2f}"
            )
            if args.limit > 0 and len(collected) >= args.limit:
                break
    except KeyboardInterrupt:
        print("\nPrzerwano odczyt z portu.")

    if args.output and collected:
        save_amplitudes_csv(collected, args.output)
        print(f"Zapisano {len(collected)} ramek do: {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
