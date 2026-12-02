# Wi-Fi Sensing — demo z trzema ESP32

Projekt hackathonu: matka i satelita wykrywają ruch przez CSI, a trzeci ESP
(łapacz) zbiera MAC/RSSI. Python odbiera dane przez USB matki, pokazuje ruch
i adresy w jednym oknie oraz proponuje grupy maksymalnie trzech MAC.

## Uruchomienie

Po wgraniu obrazów podłącz matkę do USB komputera. Satelita i łapacz potrzebują
zasilania. Wszystkie ESP i urządzenia testowe muszą pracować na wspólnym kanale
2,4 GHz (domyślnie 6). Z głównego katalogu repozytorium:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r host/requirements.txt
.venv/bin/python -m host.wifi_sensing --port /dev/ttyUSB0 --satellite 2 \
  --device-sensing DeviceSensing/demo_config.json --plot
```

Użyj rzeczywistego portu i ID satelity. Podczas kalibracji stój nieruchomo.
Po `GOTOWY` odczekaj około 4 s i przejdź z aktywnymi urządzeniami. Wynik sesji
pojawi się po około 6 s. Zapis propozycji: `save NUMER` w terminalu; koniec: Ctrl+C.
Źródłem MAC jest łapacz ESP. Nie jest potrzebna karta Wi-Fi ani Scapy.

- [Budowanie, wgrywanie i test zestawu](DeviceSensing/ESP-DEMO.md).
- [Analiza, konfiguracja, ograniczenia i checklista](DeviceSensing/README.md).
- [Firmware, rejestracja i protokół](ESP-Firmware/README.md).

## Architektura

```mermaid
flowchart LR
    S[ESP32 Satelita] <-->|ESP-NOW / CSI| M[ESP32 Matka]
    L[ESP32 Łapacz] -->|ESP-NOW / MAC i RSSI| M
    M -->|USB| P[Python: ruch, MAC, grupowanie]
    P --> W[Jedno okno: wykres i tabela]
    P --> G[Zatwierdzone wzorce JSON]
```

Firmware obsługuje również kolejne satelity: stałe ID w NVS matki, osobne
kalibracje oraz odpytywanie po kolei. Domyślne 20 wymian/s jest dzielone między
aktywne satelity. Łapacz jest osobną rolą i pracuje na jednym kanale, bez hoppingu.

## Technologie i pliki

- `ESP-Firmware/` — C, ESP-IDF 6.0, ESP32-WROOM-32; źródła i konfiguracje trzech ról.
- `host/wifi_sensing/` — Python, pyserial, NumPy i Matplotlib; USB, CSI i wspólne okno.
- `DeviceSensing/` — analiza RSSI, sesje, grupy i zapis zatwierdzonych wzorców.
- `tests/`, `DeviceSensing/tests/` — testy C/Python bez podłączonego sprzętu.

CSV/BIN i odtwarzanie nagrań są dostępne w głównym programie hosta. Zapisane
nagrania oraz `DeviceSensing/groups.json` nie są wymagane do pierwszego uruchomienia.
Historia wcześniejszego skanera karty Wi-Fi i osobnych narzędzi CSI jest w Git.

## Weryfikacja

```bash
.venv/bin/python -m unittest discover -s DeviceSensing/tests -v
.venv/bin/python -m unittest discover -s tests -v
```

Trzy obrazy firmware zbudowano i wgrano z poprawną weryfikacją zapisu
2 grudnia 2026 r. Pełny test przejścia oraz kalibracja na fizycznym zestawie
pozostają do wykonania. RSSI nie jest dokładnym pomiarem odległości; grupowanie
jest hipotezą dotyczącą obserwowanych MAC, nie dowodem wspólnego właściciela.
