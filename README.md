# Hakaton-Gdansk-2026-Wifi-Sensing-Grupa-MMM

# Wi-Fi Sensing – Detekcja ruchu

## Opis projektu

System wykrywania ruchu człowieka na podstawie analizy danych CSI (Channel State Information)
pozyskiwanych przez matkę ESP32 i automatycznie dołączające satelity.

Projekt realizowany podczas hackathonu Wi-Fi Sensing.

**Demo bez karty Wi-Fi:** matka + satelita CSI + trzecie ESP jako łapacz MAC/RSSI.
[Budowanie, wgrywanie i uruchomienie](DeviceSensing/ESP-DEMO.md).

## Architektura

```mermaid
flowchart TD
    A[ESP32 Matka — ID 1] <-->|ESP-NOW| B[ESP32 Satelita — ID 2]
    A <-->|ESP-NOW| C[ESP32 Satelita — ID 3 i kolejne]
    L[ESP32 Łapacz — ID 255] -->|ESP-NOW: MAC i RSSI| A
    A -->|USB UART: CSI oraz MAC/RSSI| D[Parsowanie danych - Python]
    D --> E[Przetwarzanie sygnału]
    E --> F[Detekcja ruchu]
    F --> G[Wizualizacja wyników]
```

## Technologie

- **ESP32 / ESP-IDF** – pozyskiwanie danych CSI.
- **C** – obsługa warstwy sprzętowej.
- **Python** – parsowanie i analiza danych.
- **NumPy / SciPy** – przetwarzanie sygnałów.
- **Matplotlib** – wizualizacja wyników.

## Rozważane algorytmy

- Moving Variance / Standard Deviation
- Moving Average / EMA
- Adaptive Threshold
- Pearson Correlation
- FFT / STFT
- PCA

Ostateczny wybór algorytmu nastąpi na podstawie eksperymentów z rzeczywistymi danymi CSI.

## Roadmap

- [x] Określenie celu projektu
- [x] Utworzenie repozytorium
- [x] Ustalenie architektury
- [ ] Wybór algorytmu
- [x] Implementacja pozyskiwania i parsowania CSI
- [x] Bazowe przetwarzanie sygnału
- [x] Implementacja detektora ruchu
- [x] Wizualizacja
- [ ] Weryfikacja pozyskiwania CSI na dwóch płytkach
- [ ] Testy i kalibracja
- [ ] Demonstracja systemu

## Aktualny status

Gałąź `multiSatelite` zawiera firmware v2 dla ESP32-WROOM-32 (MOD-08893):
automatyczne HELLO/REGISTER/ACK, fabryczne MAC, stałe ID zapisane w NVS matki,
odpytywanie satelitów kolejno oraz statusy online/offline. Domyślnie 8 zapamiętanych
satelitów (limit konfigurowalny do 16), 20 wymian/s dzielone między aktywne urządzenia.

Program Python rozróżnia satelity i sesje, ma osobne kalibracje i panele wykresu,
obsługuje CSV/BIN oraz odczyt starych nagrań v1. Opcja `--satellite ID` wybiera jedno urządzenie.
Obie role kompilują się z ESP-IDF 6.0; testy C/Python sprawdzają rejestrację i przetwarzanie.
**Obsługa wielu satelitów wymaga ponownego wgrania firmware v2 na wszystkie płytki
i weryfikacji radiowej na sprzęcie.** Wcześniejszy test jednej pary dotyczył firmware v1.

Instrukcja budowania, wgrywania i uruchomienia: **[ESP-Firmware/README.md](ESP-Firmware/README.md)**.
Wymagania projektu: [ESP-Firmware/Spec.md](ESP-Firmware/Spec.md).

Same CSI bez detektora: **[surowy odczyt i osobny wykres](host/README-CSI.md)**.
Uruchom `.venv/bin/python host/raw_csi.py --port /dev/ttyUSB0` albo
`.venv/bin/python host/plot_csi.py --port /dev/ttyUSB0`.

Pliki: `ESP-Firmware/main/` — firmware C, `host/wifi_sensing/` — odbiór i analiza Python,
`tests/` — testy zgodności protokołu i przetwarzania danych.
