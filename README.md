# Hakaton-Gdansk-2026-Wifi-Sensing-Grupa-MMM

# Wi-Fi Sensing – Detekcja ruchu

## Opis projektu

System wykrywania ruchu człowieka na podstawie analizy danych CSI (Channel State Information) pozyskiwanych za pomocą ESP32.

Projekt realizowany podczas hackathonu Wi-Fi Sensing.

## Architektura

```mermaid
flowchart TD
    A[ESP32 Matka] <-->|ESP-NOW REQUEST / RESPONSE| B[ESP32 Satelita]
    A -->|USB UART binarnie - oba kierunki CSI| D[Parsowanie danych - Python]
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

Zaimplementowano firmware obu ról dla ESP32-WROOM-32 (MOD-08893), parser binarny,
zapis CSV/BIN oraz bazowy detektor ruchu z wizualizacją Matplotlib.
Obie role kompilują się z ESP-IDF 6.0. Testy C/Python przechodzą na komputerze.
Komunikacja radiowa, pozyskanie rzeczywistego CSI i kalibracja wymagają jeszcze testów na płytkach.

Instrukcja budowania, wgrywania i uruchomienia: **[ESP-Firmware/README.md](ESP-Firmware/README.md)**.
Wymagania projektu: [ESP-Firmware/Spec.md](ESP-Firmware/Spec.md).

Pliki: `ESP-Firmware/main/` — firmware C, `host/wifi_sensing/` — odbiór i analiza Python,
`tests/` — testy zgodności protokołu i przetwarzania danych.
