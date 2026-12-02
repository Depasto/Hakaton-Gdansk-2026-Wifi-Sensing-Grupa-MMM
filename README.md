# Wi-Fi Sensing — wersja końcowa

Końcowa wersja demonstracyjna projektu hackathonowego, dostępna na gałęzi `main`.
Zakres funkcjonalny jest zamknięty i opisany poniżej.

Matka i satelita dostarczają CSI do detekcji ruchu, a trzeci ESP (łapacz)
zbiera MAC/RSSI. Python odbiera dane przez USB matki, pokazuje ruch
i adresy w jednym oknie oraz proponuje grupy maksymalnie trzech MAC.

## Wymagania

- Trzy płytki ESP32-WROOM-32: matka, satelita i łapacz, z firmware projektu.
- Linux, Python 3.10+ oraz środowisko graficzne do wyświetlenia wspólnego okna.
- NumPy, pyserial i Matplotlib z `host/requirements.txt`.
- Dostęp do portu USB matki oraz aktywne urządzenia testowe w Wi-Fi 2,4 GHz.

ESP-IDF 6.0 jest potrzebny do budowania i wgrywania firmware. Do uruchomienia
Pythona z już zaprogramowanymi płytkami wystarczy środowisko `.venv`.

![Neon Sensor Detection in Factory Hall](./Neon%20Sensor%20Detection%20in%20Factory%20Hall.png)

## Uruchomienie

Po wgraniu obrazów podłącz matkę do USB komputera. Satelita i łapacz potrzebują
zasilania. Wszystkie ESP i AP urządzeń testowych muszą pracować na wspólnym kanale
2,4 GHz (domyślnie 6). Telefon podłączony do Wi-Fi używa kanału routera/AP;
zapewnij aktywność sieciową, np. pobieranie pliku. Z głównego katalogu repozytorium:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r host/requirements.txt
.venv/bin/python -m host.wifi_sensing --port /dev/ttyUSB0 --satellite 2 \
  --device-sensing DeviceSensing/demo_config.json --plot
```

Użyj rzeczywistego portu i ID satelity. Podczas kalibracji stój nieruchomo.
Po `GOTOWY` odczekaj około 4 s i przejdź z aktywnymi urządzeniami. Wynik sesji
pojawi się po około 6 s. Zapis propozycji: `save NUMER` w terminalu; koniec: Ctrl+C,
`quit` albo zamknięcie okna wykresu. Listę zapisanych grup pokazuje `groups`,
a `discard NUMER` odrzuca propozycję.
Źródłem MAC jest łapacz ESP. Nie jest potrzebna karta Wi-Fi ani Scapy.

- [Budowanie, wgrywanie i test zestawu](DeviceSensing/ESP-DEMO.md).
- [Analiza, konfiguracja i ograniczenia](DeviceSensing/README.md).
- [Firmware, rejestracja i protokół](ESP-Firmware/README.md).

## Okno programu i rozpoznawanie telefonów

- Po lewej: wykres CSI obu kierunków, wynik i próg oraz **RUCH / BRAK RUCHU**.
- Po prawej: stan łapacza, liczba adresów i tabela MAC/RSSI/kanał/próbki/wiek.
- Na dole: wynik sesji i propozycja grupy; zatwierdzanie przez `save NUMER` w terminalu.

Konfiguracja `DeviceSensing/demo_config.json` zawiera `recognized_macs` z dwoma
adresami telefonów testowych. Jeśli oba były widoczne w ostatnich 10 s i ostatni
raport łapacza ma najwyżej 1 s, pod tabelą pojawia się **„Użytkownik rozpoznany”**.
Komunikat oznacza dopasowanie zapisanych adresów; działa niezależnie od detekcji
ruchu i nie zapisuje automatycznie wzorca grupy.

Wyniki sesji grupowania: `NEW_GROUP` — nowy zestaw, `OK` — zgodny wzorzec,
`WARNING` — zaobserwowana część wzorca, `ALERT` — zmieniony zestaw oraz
`INCONCLUSIVE` — niewystarczające lub niejednoznaczne dane. Zapis wymaga
zatwierdzenia operatora; wcześniejsze wzorce nie są automatycznie nadpisywane.

## Czułość i filtr medianowy

| Opcja | Domyślnie | Działanie |
|---|---:|---|
| `--multiplier` | `8` | Mnożnik marginesu progu ponad tłem; większa wartość zmniejsza czułość |
| `--median-window` | `3` | Mediana ostatnich wyników CSI; dodatnie, nieparzyste okno |
| `--window` | `20` | Liczba próbek CSI w oknie obliczania wariancji |
| `--calibration` | `100` | Liczba przefiltrowanych wyników użytych do kalibracji |

Filtr medianowy działa na wyniku wariancji CSI, przed kalibracją i decyzją o ruchu.
Wykres pokazuje ten sam przefiltrowany wynik. Każdy kierunek każdego satelity ma
osobną historię; przerwa, restart lub niepoprawne CSI czyści historię filtra.

Zwykłe polecenie uruchomienia korzysta już z okna 3. Dopisz `--median-window 5`,
aby mocniej wygładzać wynik, albo `--median-window 1`, aby wyłączyć filtr.
Większe okno zwiększa opóźnienie reakcji. Filtr ogranicza pojedyncze skoki wyniku;
zakłócenie surowego CSI może jednak wpływać na kilka kolejnych okien wariancji.
Po zmianie ustawień uruchom program ponownie i przejdź kalibrację bez ruchu.
Zmiany te nie wymagają ponownego wgrywania firmware.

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

Aktualny wynik: **44 testy DeviceSensing + 40 testów hosta/protokołu — zaliczone**.
Testy filtra obejmują pojedynczy skok, dłuższy ruch, kalibrację, niezależność
kierunków, reset historii oraz zmianę i wyłączenie okna przez CLI.

Trzy obrazy firmware zbudowano i wgrano z poprawną weryfikacją zapisu
2 grudnia 2026 r. Potwierdzono testy automatyczne, kompilację i zapis na płytkach.
Nie potwierdzono skuteczności grupowania w pełnym teście radiowym przejścia.

## Ograniczenia wersji końcowej

- Łapacz pracuje na jednym kanale (domyślnie 6), bez hoppingu; nie odbiera 5/6 GHz.
- Brak próbki MAC nie oznacza nieobecności urządzenia. Potrzebna jest jego aktywność radiowa.
- Odczytywane są nagłówki i metadane Wi-Fi, bez zapisywania treści komunikacji.
  Raporty ESP-NOW pomiędzy płytkami są aktywną transmisją i mogą wpływać na CSI.
- RSSI nie określa dokładnej odległości. Grupa MAC i komunikat rozpoznania oznaczają
  dopasowanie obserwowanych adresów, a nie potwierdzenie tożsamości osoby.
- Randomizacja MAC może zmienić adres telefonu; program jej nie obchodzi.
- Filtr medianowy ogranicza krótkie skoki wyniku kosztem opóźnienia reakcji.
  Detekcja zależy od kalibracji, ustawienia płytek i warunków radiowych.
