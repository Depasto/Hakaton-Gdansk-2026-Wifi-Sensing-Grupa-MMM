# DeviceSensing – MVP

> Dokument archiwalny sprzed specyfikacji v0.1. Aktualny zakres, checklista i
> instrukcja znajdują się w [README.md](README.md). Po uzgodnionym rozszerzeniu
> demo korzysta z detektora CSI w `host/`; poniższy opis zachowano jako wcześniejsze założenia.

## 1. Cel projektu

Prototyp aplikacji Python do grupowania maksymalnie 3 zgłoszonych urządzeń Wi-Fi podczas celowego skanowania obiektu w bramce ESP32 oraz wykrywania zmian zatwierdzonych konfiguracji.

System identyfikuje zestawy urządzeń, nie osoby. Skanowanie odbywa się za zgodą uczestników.

## 2. Sprzęt

- 2 × ESP32 z istniejącym kodem Wi-Fi Sensing (CSI).
- Karta Wi-Fi Atheros AR9271 (Monitor Mode, 2,4 GHz).
- Komputer z Linuxem.

## 3. Checklista implementacji

### Etap 1 – Wi-Fi Scanner

- [ ] Wykrycie interfejsu AR9271.
- [ ] Uruchomienie Monitor Mode.
- [ ] Odbiór ramek zgłoszonych urządzeń testowych przez Scapy.
- [ ] Odczyt MAC nadajnika, RSSI, kanału i czasu.
- [ ] Wyświetlanie pomiarów w konsoli.

### Etap 2 – Bufor pomiarów

- [ ] Przechowywanie pomiarów w RAM.
- [ ] Historia RSSI urządzeń testowych.
- [ ] Usuwanie starych pomiarów.
- [ ] Filtrowanie adresów infrastruktury ESP32.

### Etap 3 – Integracja ESP32

- [ ] Odbieranie zdarzeń ruchu z istniejącego kodu CSI.
- [ ] Synchronizacja czasowa pomiarów.
- [ ] Rozpoczęcie sesji skanowania.
- [ ] Zakończenie sesji skanowania.

### Etap 4 – Grupowanie urządzeń

- [ ] Analiza siły RSSI.
- [ ] Analiza zmian RSSI w czasie.
- [ ] Porównanie przebiegów RSSI.
- [ ] Odfiltrowanie urządzeń tła.
- [ ] Wybór maksymalnie 3 urządzeń testowych.
- [ ] Ocena wiarygodności grupy.
- [ ] Obsługa niejednoznacznych wyników.

### Etap 5 – Konfiguracje grup

- [ ] Generowanie Group ID.
- [ ] Ręczne zatwierdzanie konfiguracji.
- [ ] Zapis zatwierdzonych zestawów MAC do `groups.json`.
- [ ] Porównanie z wcześniejszymi konfiguracjami.
- [ ] Brak automatycznego nadpisywania wzorców.

### Etap 6 – Wykrywanie anomalii

- [ ] Wykrywanie zgodnej konfiguracji.
- [ ] Wykrywanie niepełnej konfiguracji.
- [ ] Wykrywanie zmienionej konfiguracji.
- [ ] Wykrywanie nowych grup.
- [ ] Wyświetlanie alarmów w konsoli.
- [ ] Obsługa niewystarczających danych.

| Wzorzec | Skan | Status |
|---|---|---|
| A+B+C | A+B+C | OK |
| A+B+C | A+B | WARNING |
| A+B+C | A+B+D | ALERT |
| A+B+C | A+D+E | ALERT |
| A+B+C | D+E+F | NEW_GROUP |
| A+B+C | Brak wiarygodnych danych | INCONCLUSIVE |

### Etap 7 – Testy i kalibracja

- [ ] Test jednego urządzenia.
- [ ] Test grupy dwóch urządzeń.
- [ ] Test grupy trzech urządzeń.
- [ ] Test obecności urządzeń tła.
- [ ] Test zmiany konfiguracji.
- [ ] Test braku ramek podczas skanowania.
- [ ] Test powtarzalności i fałszywych alarmów.
- [ ] Kalibracja parametrów na podstawie wyników.

## 4. Przepływ danych

```text
AR9271 → Bufor RAM
             ↓
ESP32 CSI → Trigger skanowania
             ↓
       Analiza RSSI
             ↓
       Grupowanie (max. 3)
             ↓
       Porównanie z groups.json
             ↓
       Wynik / Alarm w konsoli
```

## 5. Struktura projektu

```text
DeviceSensing/
├── main.py
├── scanner.py
├── esp_connector.py
├── group_engine.py
├── anomaly_engine.py
├── groups.json
├── config.json
└── requirements.txt
```

## 6. Biblioteki

| Biblioteka | Zastosowanie |
|---|---|
| scapy | Odbieranie ramek Wi-Fi |
| numpy | Analiza RSSI |
| collections | Bufor RAM |
| threading | Równoległy nasłuch |
| json | Zapis konfiguracji |
| time | Znaczniki czasu |
| uuid | Identyfikatory grup |

`requirements.txt`:

```text
scapy
numpy
```

Pozostałe biblioteki należą do standardowej biblioteki Pythona. Dodatkowe zależności integracji ESP32 zależą od istniejącego interfejsu komunikacyjnego.

## 7. Założenia i ograniczenia

- Aplikacja konsolowa, działająca lokalnie.
- Istniejący kod Wi-Fi Sensing pozostaje bez zmian, o ile udostępnia zdarzenia ruchu.
- Format komunikacji z ESP32 zostanie dostosowany do istniejącego kodu.
- Parametry analizy ustalane eksperymentalnie.
- Brak ramki nie oznacza braku urządzenia.
- RSSI nie jest dokładnym pomiarem odległości.
- Randomizacja MAC może powodować niezgodność konfiguracji.
- Alarm oznacza niezgodność obserwacji, a nie potwierdzoną wymianę sprzętu.
- Pomiary wyłącznie w ramach autoryzowanych sesji testowych; dane tła nie są utrwalane.
- Bez SQLite, Flask, WWW, AI, ML, SDR i chmury.

## 8. Kryterium ukończenia MVP

Program odbiera zdarzenia CSI, analizuje pomiary zgłoszonych urządzeń, zwraca grupę maksymalnie 3 urządzeń lub wynik niejednoznaczny, porównuje wynik z zatwierdzonymi konfiguracjami JSON i wyświetla status w konsoli.
