# Hakaton-Gdansk-2026-Wifi-Sensing-Grupa-MMM

# Wi-Fi Sensing – Detekcja ruchu

## Opis projektu

System wykrywania ruchu człowieka na podstawie analizy danych CSI (Channel State Information) pozyskiwanych za pomocą ESP32.

Projekt realizowany podczas hackathonu Wi-Fi Sensing.

## Architektura

```mermaid
flowchart TD
    A[Nadajnik Wi-Fi] --> B[ESP32]
    B --> C[Pozyskiwanie CSI - C]
    C --> D[Parsowanie danych - Python]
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
- [ ] Pozyskiwanie i parsowanie CSI
- [ ] Przetwarzanie sygnału
- [ ] Implementacja detektora ruchu
- [ ] Wizualizacja
- [ ] Testy i kalibracja
- [ ] Demonstracja systemu

## Aktualny status

Burza mózgów i wybór algorytmu detekcji ruchu.