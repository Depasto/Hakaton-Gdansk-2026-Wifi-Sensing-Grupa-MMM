# Specyfikacja techniczna – Wi-Fi Sensing

## 1. Cel projektu

Detekcja ruchu człowieka na podstawie dwukierunkowych pomiarów CSI pomiędzy matką
ESP32 i wieloma satelitami. Wersja v2 rozszerza pierwotny zestaw dwóch urządzeń.

Pozyskiwanie i transmisja danych realizowane są w C, natomiast parsowanie, analiza sygnału i detekcja ruchu w Pythonie.

## 2. Architektura systemu

```mermaid
flowchart TD
    A["ESP32 A - Matka"]
    B["ESP32 B - Satelita"]
    J["ESP32 C i kolejne - Satelity"]

    A -->|"ESP-NOW: REQUEST"| B
    B -->|"ESP-NOW: RESPONSE + CSI"| A
    A <-->|"ESP-NOW: rejestracja i pomiary"| J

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

### Struktura ramki USB v2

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
| system_id | uint32_t |
| session_id | uint32_t |
| csi_data | int8_t[] |
| crc16 | uint16_t |

- Kolejność bajtów: little-endian, bez paddingu.
- Kolejność CSI: imaginary, real.
- Zmienna długość danych CSI.
- Identyfikacja kierunku pomiaru przez rx_id i tx_id.
- Powiązanie pomiarów przez seq_id.
- Znaczniki czasu pochodzą z lokalnych zegarów urządzeń.

Implementacja C i parser Python używają wspólnego formatu v2:
magic = 0x5343, version = 2, frame_type = 1 (REQUEST), 2 (CSI/RESPONSE),
3 (HELLO), 4 (REGISTER), 5 (ACK), 6 (ONLINE), 7 (OFFLINE), 8 (FULL).
frame_len = 35 + csi_len (cała ramka z CRC), matka = 1, satelity od 2.
W ramkach sterujących csi_len/csi_data oznaczają payload opisany w README.
system_id identyfikuje zestaw, session_id jest losowany przez matkę po restarcie.
Parser Python nadal odczytuje stare pliki v1; firmware radiowe wymaga v2 na obu rolach.
CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, refin/refout=false, xorout=0;
CRC obejmuje nagłówek i CSI, jest zapisane little-endian.
Zbierany jest LLTF do 128 bajtów CSI; maksimum ramki v2 wynosi 163 bajty.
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

## 7. Automatyczna rejestracja i wiele satelitów

- Każda płytka używa fabrycznego MAC; wspólny obraz firmware satelity.
- HELLO zawiera identyfikator protokołu, wersję, system_id, rolę SATELLITE i nonce.
- Matka przydziela ID, zapisuje MAC → ID w NVS, wysyła REGISTER i czeka na ACK.
- REGISTER i ACK powtarzają nonce zgłoszenia; ACK potwierdza również sesję matki.
- Domyślnie 8 zapamiętanych urządzeń, konfigurowalnie do 16; bez automatycznego
  usuwania offline. Pełny rejestr powoduje status FULL przez USB.
- Jedna aktywna wymiana, round-robin po online, 20 wymian/s łącznie.
- Po 5 kolejnych błędach urządzenie offline. Po wygaśnięciu połączenia satelita
  wraca do zgłoszeń; matka zachowuje jego ID. Rejestracja nie uwierzytelnia sprzętu.
- CSI i pakiet są kojarzone po MAC źródła i lokalnym timestampie radia.

## 8. Odbiornik komputerowy

- Parowanie po wersji, system_id, session_id, ID satelity, kanale i seq_id.
- Niezależne detektory i kalibracja obu kierunków dla każdego satelity.
- Osobne panele wykresu, filtr `--satellite ID`, statusy urządzeń w JSON.
- CSV obejmuje CSI, BIN pełny strumień; kompatybilność odczytu z v1.


## 9. Parametry początkowe

| Parametr | Proponowana wartość |
|---|---|
| Protokół | ESP-NOW Unicast; broadcast dla HELLO |
| Pasmo | 2,4 GHz |
| Kanał | 6 |
| Szerokość kanału | 20 MHz |
| Częstotliwość wymian | 20 Hz łącznie, dzielone między aktywne satelity |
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
- [x] Uzgodnienie dokładnego formatu ramki (C/Python v2, odczyt v1 w Pythonie)
- [x] Implementacja firmware matki (kompilacja ESP-IDF 6.0; test sprzętowy poniżej)
- [x] Implementacja firmware satelity (kompilacja ESP-IDF 6.0; test sprzętowy poniżej)
- [x] Automatyczna rejestracja, trwałe ID i odpytywanie wielu satelitów
- [x] Rozdzielenie pomiarów, kalibracji i wykresów według satelity
- [ ] Test radiowy z co najmniej dwoma satelitami na firmware v2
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
