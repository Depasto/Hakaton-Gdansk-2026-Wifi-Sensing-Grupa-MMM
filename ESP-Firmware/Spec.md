# Specyfikacja techniczna – Wi-Fi Sensing

## 1. Cel projektu

Detekcja ruchu człowieka na podstawie dwukierunkowych pomiarów CSI pomiędzy dwoma urządzeniami ESP32.

Pozyskiwanie i transmisja danych realizowane są w C, natomiast parsowanie, analiza sygnału i detekcja ruchu w Pythonie.

## 2. Architektura systemu

```mermaid
flowchart TD
    A["ESP32 A - Matka"]
    B["ESP32 B - Satelita"]

    A -->|"ESP-NOW: REQUEST"| B
    B -->|"ESP-NOW: RESPONSE + CSI"| A

    A -->|"USB UART - Binary"| C["Python / PySerial"]
    C --> D["Parser binarny"]
    D --> E["NumPy - dane CSI"]
    E --> F["Przetwarzanie sygnalu"]
    F --> G["Detekcja ruchu"]
    G --> H["Wizualizacja"]

    E -.-> I["Opcjonalny zapis CSV"]
```

## 3. Urządzenia

| Urządzenie | Odpowiedzialność |
|---|---|
| ESP32 A – Matka | Nadawanie, odbieranie, pomiar CSI, agregacja i transmisja danych przez USB |
| ESP32 B – Satelita | Nadawanie, odbieranie, pomiar CSI i przesyłanie danych do matki |
| Komputer | Parsowanie, analiza, detekcja ruchu i wizualizacja |

Matka jest podłączona do komputera przez USB. Satelita wymaga wyłącznie zasilania.

Komunikacja między ESP32 odbywa się bezpośrednio przez ESP-NOW, bez konieczności korzystania z routera.

esp32 wifi module  mod-08893

## 4. Przepływ danych

```mermaid
sequenceDiagram
    participant A as ESP32 Matka
    participant B as ESP32 Satelita
    participant PC as Python

    A->>B: REQUEST (seq_id)
    Note over B: Pomiar CSI A-B
    B->>A: RESPONSE (seq_id + CSI A-B)
    Note over A: Pomiar CSI B-A
    A->>PC: Binary CSI A-B
    A->>PC: Binary CSI B-A
    Note over PC: Parsowanie i analiza
```

Każda poprawna wymiana dostarcza dwa pomiary CSI:

- A → B – pomiar wykonany przez satelitę.
- B → A – pomiar wykonany przez matkę.

Oba pomiary trafiają do komputera przez jeden port USB.

## 5. Format i transmisja danych

Cała transmisja odbywa się w formacie binarnym.

| Połączenie | Protokół | Format |
|---|---|---|
| Matka ↔ Satelita | ESP-NOW | Binary |
| Matka → Komputer | USB UART | Binary |
| Komputer → Dysk | Zapis lokalny | CSV / BIN (opcjonalnie) |

ESP32 nie generuje CSV. Konwersja do CSV odbywa się opcjonalnie po stronie Pythona i nie jest wymagana do detekcji ruchu.

### Struktura ramki USB v1

| Pole | Typ |
|---|---|
| magic | uint16_t |
| version | uint8_t |
| frame_type | uint8_t |
| frame_len | uint16_t |
| seq_id | uint32_t |
| rx_id | uint8_t |
| tx_id | uint8_t |
| timestamp_us | uint64_t |
| rssi | int8_t |
| channel | uint8_t |
| first_word_invalid | uint8_t |
| csi_len | uint16_t |
| csi_data | int8_t[] |
| crc16 | uint16_t |

- Kolejność bajtów: little-endian, bez paddingu.
- Kolejność CSI: imaginary, real.
- Zmienna długość danych CSI.
- Identyfikacja kierunku pomiaru przez rx_id i tx_id.
- Powiązanie pomiarów przez seq_id.
- Znaczniki czasu pochodzą z lokalnych zegarów urządzeń.

Implementacja C i parser Python używają wspólnego formatu v1:
magic = 0x5343, version = 1, frame_type = 1 (REQUEST) lub 2 (CSI/RESPONSE),
frame_len = 27 + csi_len (cała ramka z CRC), matka = 1, satelita = 2.
CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, refin/refout=false, xorout=0;
CRC obejmuje nagłówek i CSI, jest zapisane little-endian.
Zbierany jest LLTF do 128 bajtów CSI; maksimum ramki wynosi 155 bajtów.
Pełna tabela offsetów i instrukcja uruchomienia: [README.md](README.md).

## 6. Firmware – C

- Inicjalizacja Wi-Fi i ESP-NOW.
- Aktywacja CSI na obu urządzeniach.
- Komunikacja REQUEST–RESPONSE.
- Numerowanie wymian pomiarowych.
- Buforowanie pomiarów CSI.
- Powiązanie CSI z właściwym pakietem.
- Agregacja obu strumieni na matce.
- Eksport binarny przez USB.
- Obsługa timeoutów, utraconych i zduplikowanych pakietów.

Przetwarzanie i transmisja danych powinny odbywać się poza callbackami Wi-Fi.

Logi tekstowe nie powinny zakłócać binarnego strumienia USB.



## 9. Parametry początkowe

| Parametr | Proponowana wartość |
|---|---|
| Protokół | ESP-NOW Unicast |
| Pasmo | 2,4 GHz |
| Kanał | 6 |
| Szerokość kanału | 20 MHz |
| Częstotliwość wymian | 20 Hz |
| Power Save | Wyłączony |
| Aktywne wymiany | 1 |
| USB UART | 921600 baud |
| Format transmisji | Binary |

Parametry wymagają weryfikacji na rzeczywistym sprzęcie.

## 10. Technologie

- C / ESP-IDF
- ESP-NOW
- FreeRTOS


## 11. Roadmap

- [x] Określenie celu projektu
- [x] Utworzenie repozytorium
- [x] Ustalenie architektury dwukierunkowej
- [x] Wybór transmisji binarnej
- [x] Podział odpowiedzialności C / Python
- [x] Uzgodnienie dokładnego formatu ramki (wspólna implementacja C/Python v1)
- [x] Implementacja firmware matki (kompilacja ESP-IDF 6.0; test sprzętowy poniżej)
- [x] Implementacja firmware satelity (kompilacja ESP-IDF 6.0; test sprzętowy poniżej)
- [ ] Test komunikacji ESP-NOW
- [ ] Pozyskanie obu strumieni CSI
- [x] Implementacja parsera binarnego
- [ ] Zebranie danych pomiarowych
- [x] Implementacja detektora bazowego (wariancja amplitudy, kalibracja medianą/MAD)
- [ ] Porównanie algorytmów
- [ ] Testy jednostkowe i integracyjne
- [ ] Kalibracja i wizualizacja
- [ ] Demonstracja systemu

## 12. Dokumentacja

- [ESP-IDF](https://docs.espressif.com/projects/esp-idf/)
- [ESP-CSI](https://github.com/espressif/esp-csi)
- [ESP-NOW](https://docs.espressif.com/projects/esp-idf/en/stable/esp32/api-reference/network/esp_now.html)
