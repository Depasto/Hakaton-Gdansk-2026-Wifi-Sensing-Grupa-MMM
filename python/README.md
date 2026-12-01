# Parser danych CSI (`csi_parser.py`)

Moduł w Pythonie służący do parsowania surowych ramek **CSI (Channel State Information)** z układu **ESP32 → ESP32** (`csi_send` / `csi_recv` w ESP-IDF). Obsługuje zarówno pliki tekstowe/CSV nagrane wcześniej, jak i strumień na żywo z portu szeregowego (UART/USB).

## Docelowy format CSV

Parser zawsze generuje **stały zestaw 57 kolumn** (5 kolumn metadanych + 52 użyteczne podnośne IEEE 802.11 20 MHz OFDM):

```csv
timestamp_us,seq,mac,rssi,noise_floor,sc_-26,...,sc_-1,sc_1,...,sc_26
5985444,55,1a:00:00:00:00:37,-52,-98,16.9706,...,15.5242,nan,30.4138,...,19.1050
```

- **`timestamp_us`** — `local_timestamp` w mikrosekundach z automatyczną korektą przekręcenia licznika 32-bitowego (`+ 2^32` co ~71,6 min).
- **`seq`** — numer kolejny pakietu z nagłówka `CSI_DATA` (pozwala wykrywać zgubione pakiety przy zakłóceniach).
- **`mac`** — adres MAC nadajnika ESP32 (np. `1a:00:00:00:00:37`).
- **`rssi`** — siła odebranego sygnału w dBm.
- **`noise_floor`** — poziom szumu radiowego w dBm (wskaźnik zakłóceń na kanale).
- **`sc_-26` … `sc_-1`, `sc_1` … `sc_26`** — amplitudy 52 użytecznych podnośnych nazwane ich prawdziwym indeksem częstotliwościowym (bez podnośnej DC `0` oraz pasma ochronnego `±27…±31, -32`, czyli pozycji bufora `0` i `27–37`).
- **Brakujące lub uszkodzone podnośne = `nan`** — kolumny nigdy się nie przesuwają. Gdy ramka ma flagę `first_word_invalid = 1` (uszkodzone pierwsze 4 bajty bufora, tj. indeksy `0` i `1`), w kolumnie `sc_1` wpisywane jest `nan`.

## Jak działa parsowanie krok po kroku

Każda linia wejściowa przechodzi przez `parse_csi_line()`:

1. **Odrzucenie śmieci** — pomijane są logi startowe/debugowe oraz uszkodzone linie; przetwarzane są wyłącznie linie zaczynające się od `CSI_DATA` z poprawną tablicą `[...]`.
2. **Odczyt nagłówka i filtr po MAC** — wyciągane są `seq`, `mac`, `rssi`, `noise_floor`, `local_timestamp` (indeks `18` dla ESP32/S3 lub `9` dla C5/C6) oraz `first_word_invalid` (indeks `23`). Przy podaniu `--mac` odrzucane są ramki spoza naszego nadajnika ESP32.
3. **Korekta przekręcenia czasu** — `TimestampUnwrapper` dodaje $2^{32}\,\mu\text{s}$ przy każdym cofnięciu licznika.
4. **Dekodowanie par `[imag, real]`** — zawartość `[...]` jest parsowana przez `np.fromstring(..., dtype=np.int8)` i zamieniana na liczby zespolone `real + 1j * imag`.
5. **Mapowanie na stałe 52 podnośne (kolejność FFT ESP-IDF)** — z bufora LLTF pobierane są dokładnie indeksy `38..63` (`sc_-26..sc_-1`) oraz `1..26` (`sc_1..sc_26`). Przy `first_word_invalid == 1` pozycja `sc_1` dostaje `nan`, a wszystkie pozostałe kolumny zostają na swoich miejscach.

Parser wyłącznie parsuje i odrzuca uszkodzone linie — nie wygładza ani nie modyfikuje danych (tym zajmuje się moduł filtracji).

## Użycie z linii poleceń (CLI)

### Instalacja zależności
```bash
pip install -r python/requirements.txt
```

### Parsowanie pliku z logami CSI
```bash
python3 python/csi_parser.py --file dane.csv --mac 1a:00:00:00:00:37 --output amplitudy.csv
```

### Odczyt na żywo z portu szeregowego (`csi_recv` po USB)
```bash
python3 python/csi_parser.py --port /dev/ttyUSB0 --baud 115200 --mac 1a:00:00:00:00:37 --output live_amplitudy.csv
```
Opcja `--limit N` zatrzymuje odczyt po zebraniu `N` ramek (domyślnie `0`, czyli do `Ctrl+C`).

## Użycie jako moduł w Pythonie

```python
from csi_parser import parse_csi_file, frames_to_amplitude_matrix, SUBCARRIER_COLUMNS

frames = parse_csi_file("dane.csv", target_mac="1a:00:00:00:00:37")
amp_matrix = frames_to_amplitude_matrix(frames)  # stały kształt: (N, 52), z ewentualnymi NaN
```

## Zależności i licencje

| Biblioteka | Zastosowanie | Licencja |
| --- | --- | --- |
| [NumPy](https://numpy.org/) | Szybkie parsowanie i obliczenia na wektorach zespolonych | BSD-3-Clause |
| [pySerial](https://github.com/pyserial/pyserial) | Odczyt strumienia CSI z portu UART/USB (importowany tylko w trybie `--port`) | BSD-3-Clause |
