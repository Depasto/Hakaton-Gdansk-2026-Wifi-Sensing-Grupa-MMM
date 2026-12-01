"""Parser danych CSI (Channel State Information) z ESP32.

Obsługuje standardowe linie CSV z ESP-IDF (esp-csi: csi_send/csi_recv)
zarówno z plików offline, jak i ze strumienia na żywo z portu szeregowego (UART).

Docelowy format CSV:
    timestamp_us,seq,mac,rssi,noise_floor,sc_-26,...,sc_-1,sc_1,...,sc_26
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import numpy as np

# 52 użyteczne podnośne IEEE 802.11 (20 MHz OFDM / LLTF): -26..-1 oraz +1..+26
SUBCARRIER_INDICES: tuple[int, ...] = tuple(range(-26, 0)) + tuple(range(1, 27))
SUBCARRIER_COLUMNS: tuple[str, ...] = tuple(f"sc_{k}" for k in SUBCARRIER_INDICES)

# Mapowanie numeru podnośnej k na indeks w 64-elementowym buforze FFT ESP-IDF (0..31 -> 0..+31, 32..63 -> -32..-1)
# Dla k < 0: indeks = 64 + k (np. -26 -> 38, -1 -> 63)
# Dla k > 0: indeks = k (np. +1 -> 1, +26 -> 26)
LLTF_BUFFER_INDICES: tuple[int, ...] = tuple(64 + k if k < 0 else k for k in SUBCARRIER_INDICES)

UINT32_WRAP = 1 << 32  # 2^32 µs ≈ 71,6 min


@dataclass
class CSIFrame:
    """Pojedyncza sparsowana ramka CSI ze stałym zestawem 52 podnośnych (-26..-1, +1..+26)."""

    timestamp_us: int
    seq: int | None
    mac: str
    rssi: int
    noise_floor: int | None
    amplitude: np.ndarray  # kształt (52,), float32; brakująca/uszkodzona podnośna = NaN
    phase: np.ndarray  # kształt (52,), float32; brakująca/uszkodzona podnośna = NaN
    raw_complex: np.ndarray  # kształt (52,), complex64


class TimestampUnwrapper:
    """Koryguje przekręcenie 32-bitowego licznika local_timestamp (~co 71,6 min)."""

    def __init__(self) -> None:
        self._last_raw: int | None = None
        self._offset: int = 0

    def unwrap(self, raw_ts: int) -> int:
        if self._last_raw is not None and raw_ts < self._last_raw:
            self._offset += UINT32_WRAP
        self._last_raw = raw_ts
        return raw_ts + self._offset


def _parse_optional_int(fields: list[str], index: int) -> int | None:
    if index >= len(fields):
        return None
    try:
        return int(fields[index])
    except ValueError:
        return None


def extract_timestamp_us(fields: list[str], fallback_timestamp_us: int | None = None) -> int:
    """Odczytuje local_timestamp [µs] z nagłówka CSI_DATA.

    Klasyczny ESP-IDF (ESP32/S3): indeks 18.
    Krótszy nagłówek ESP32-C5/C6: indeks 9.
    """
    ts_index: int | None = None
    if len(fields) >= 19:
        ts_index = 18
    elif len(fields) >= 10:
        ts_index = 9

    if ts_index is not None:
        val = _parse_optional_int(fields, ts_index)
        if val is not None:
            return val

    if fallback_timestamp_us is not None:
        return fallback_timestamp_us
    return int(time.time() * 1_000_000)


def extract_noise_floor(fields: list[str]) -> int | None:
    """Odczytuje noise_floor z nagłówka ESP-IDF (indeks 14 w klasycznym formacie)."""
    if len(fields) >= 19:
        return _parse_optional_int(fields, 14)
    return None


def extract_first_word_invalid(fields: list[str]) -> bool:
    """Sprawdza flagę first_word_invalid z nagłówka ESP-IDF (indeks 23 w klasycznym formacie)."""
    if len(fields) >= 24:
        return fields[23] == "1"
    return False


def parse_csi_line(
    line: str,
    target_mac: str | None = None,
    unwrapper: TimestampUnwrapper | None = None,
    fallback_timestamp_us: int | None = None,
) -> CSIFrame | None:
    """Parsuje pojedynczą linię CSI_DATA do obiektu CSIFrame ze stałymi 52 podnośnymi.

    - Zwraca None dla linii niebędących poprawną ramką CSI lub spoza target_mac.
    - Zawsze zachowuje stałą kolejność kolumn: sc_-26..sc_-1, sc_1..sc_26.
    - Gdy first_word_invalid == 1 (uszkodzone indeksy bufora 0 i 1), wpisuje NaN
      w podnośnej sc_1 zamiast ją usuwać (bez przesuwania kolumn).
    - Brakujące podnośne (gdy ramka ma mniej niż 64 podnośne) również dostają NaN.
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

    seq = _parse_optional_int(fields, 1)
    mac = fields[2]
    if target_mac and mac.lower() != target_mac.lower():
        return None

    rssi = _parse_optional_int(fields, 3)
    if rssi is None:
        return None

    noise_floor = extract_noise_floor(fields)
    raw_ts = extract_timestamp_us(fields, fallback_timestamp_us=fallback_timestamp_us)
    timestamp_us = unwrapper.unwrap(raw_ts) if unwrapper is not None else raw_ts
    first_word_invalid = extract_first_word_invalid(fields)

    raw_str = line[bracket_start + 1 : bracket_end].strip()
    if not raw_str:
        return None

    sep = "," if "," in raw_str else " "
    raw = np.fromstring(raw_str, sep=sep, dtype=np.int8)
    if raw.size == 0 or raw.size % 2 != 0:
        return None

    # ESP-IDF zwraca pary [imag, real]
    imag = raw[0::2].astype(np.float32)
    real = raw[1::2].astype(np.float32)
    buf_complex = real + 1j * imag
    buf_len = buf_complex.size

    # Stały wektor 52 podnośnych: sc_-26..sc_-1, sc_1..sc_26 (brakująca = NaN)
    csi_complex = np.full(len(SUBCARRIER_INDICES), np.nan + 1j * np.nan, dtype=np.complex64)
    amplitude = np.full(len(SUBCARRIER_INDICES), np.nan, dtype=np.float32)
    phase = np.full(len(SUBCARRIER_INDICES), np.nan, dtype=np.float32)

    for out_idx, buf_idx in enumerate(LLTF_BUFFER_INDICES):
        if buf_idx >= buf_len:
            continue
        # first_word_invalid unieważnia pierwsze 4 bajty bufora (indeksy 0 i 1)
        if first_word_invalid and buf_idx in (0, 1):
            continue
        val = buf_complex[buf_idx]
        csi_complex[out_idx] = val
        amplitude[out_idx] = np.abs(val)
        phase[out_idx] = np.angle(val)

    return CSIFrame(
        timestamp_us=timestamp_us,
        seq=seq,
        mac=mac,
        rssi=rssi,
        noise_floor=noise_floor,
        amplitude=amplitude,
        phase=phase,
        raw_complex=csi_complex,
    )


def parse_csi_file(
    path: str | Path,
    target_mac: str | None = None,
) -> list[CSIFrame]:
    """Wczytuje i parsuje wszystkie poprawne ramki CSI z pliku tekstowego/CSV."""
    frames: list[CSIFrame] = []
    unwrapper = TimestampUnwrapper()
    with Path(path).open("r", encoding="utf-8", errors="ignore") as f:
        for idx, line in enumerate(f):
            frame = parse_csi_line(
                line,
                target_mac=target_mac,
                unwrapper=unwrapper,
                fallback_timestamp_us=idx,
            )
            if frame is not None:
                frames.append(frame)
    return frames


def stream_csi_serial(
    port: str,
    baudrate: int = 115200,
    target_mac: str | None = None,
) -> Iterator[CSIFrame]:
    """Czyta i parsuje ramki CSI na żywo z portu szeregowego (UART/USB)."""
    import serial  # leniwy import, aby testy offline działały bez pyserial

    unwrapper = TimestampUnwrapper()
    with serial.Serial(port, baudrate=baudrate, timeout=1.0) as ser:
        while True:
            raw_bytes = ser.readline()
            if not raw_bytes:
                continue
            line = raw_bytes.decode("utf-8", errors="ignore")
            frame = parse_csi_line(
                line,
                target_mac=target_mac,
                unwrapper=unwrapper,
            )
            if frame is not None:
                yield frame


def frames_to_amplitude_matrix(frames: list[CSIFrame]) -> np.ndarray:
    """Konwertuje listę ramek do macierzy amplitud o stałym kształcie (N, 52)."""
    if not frames:
        return np.empty((0, len(SUBCARRIER_INDICES)), dtype=np.float32)
    return np.vstack([f.amplitude for f in frames])


def _format_float(value: float) -> str:
    if math.isnan(value):
        return "nan"
    return f"{value:.4f}"


def save_amplitudes_csv(frames: list[CSIFrame], output_path: str | Path) -> None:
    """Zapisuje sparsowane amplitudy do CSV w docelowym formacie projektu."""
    header = ["timestamp_us", "seq", "mac", "rssi", "noise_floor", *SUBCARRIER_COLUMNS]
    with Path(output_path).open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for frame in frames:
            writer.writerow(
                [
                    frame.timestamp_us,
                    "" if frame.seq is None else frame.seq,
                    frame.mac,
                    frame.rssi,
                    "" if frame.noise_floor is None else frame.noise_floor,
                    *(_format_float(float(v)) for v in frame.amplitude),
                ]
            )


def main() -> int:
    parser = argparse.ArgumentParser(description="Parser danych CSI z ESP32")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, help="Ścieżka do pliku z logami CSI")
    source.add_argument("--port", type=str, help="Port szeregowy, np. /dev/ttyUSB0 lub COM3")
    parser.add_argument("--baud", type=int, default=115200, help="Prędkość UART (domyślnie 115200)")
    parser.add_argument(
        "--mac",
        type=str,
        default=None,
        help="Filtruj tylko ramki z tego MAC nadajnika (np. 1a:00:00:00:00:37)",
    )
    parser.add_argument("--output", type=Path, default=None, help="Zapisz sparsowane amplitudy do CSV")
    parser.add_argument("--limit", type=int, default=0, help="Limit ramek w trybie --port (0 = bez limitu)")
    args = parser.parse_args()

    if args.file:
        frames = parse_csi_file(args.file, target_mac=args.mac)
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
        ):
            collected.append(frame)
            mean_amp = float(np.nanmean(frame.amplitude))
            print(
                f"[{len(collected)}] seq={frame.seq} mac={frame.mac} rssi={frame.rssi} "
                f"noise={frame.noise_floor} mean_amp={mean_amp:.2f}"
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
