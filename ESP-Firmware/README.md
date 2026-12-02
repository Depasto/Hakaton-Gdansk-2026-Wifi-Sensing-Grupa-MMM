# Wi-Fi Sensing — wiele satelitów (protokół v2)

Jedna matka i automatycznie dołączające satelity ESP32-WROOM-32 / MOD-08893.
Target: `esp32`, środowisko: **ESP-IDF 6.0.0**. Wszystkie satelity używają tego
samego obrazu firmware i swoich fabrycznych MAC. Matka przydziela im stałe ID.

## Trzecie ESP jako łapacz MAC/RSSI

Dostępna jest rola **Collector**: nasłuch nagłówków na wspólnym kanale, raporty
ESP-NOW do matki i przekazywanie przez jej USB do Pythona. Łapacz ma ID 255,
nie jest satelitą CSI. Wymaga aktualizacji matki; satelity z protokołem v2 mogą
zachować dotychczasowy firmware. [Instrukcja demo](../DeviceSensing/ESP-DEMO.md).

## Jak to działa

```mermaid
sequenceDiagram
    participant PC as Komputer
    participant M as Matka (ID 1)
    participant A as Satelita (ID 2)
    participant B as Nowy ESP
    B->>M: HELLO (broadcast, system, rola, nonce)
    M->>B: REGISTER (ID 3, sesja matki, czas ważności)
    B->>M: ACK (ID 3, nonce, sesja)
    M->>PC: satellite_online (ID 3, MAC)
    loop Kolejno po aktywnych satelitach
        M->>A: REQUEST (seq 101)
        A->>M: RESPONSE + CSI 1→2
        M->>PC: CSI 1→2 i 2→1 (seq 101)
        M->>B: REQUEST (seq 102)
        B->>M: RESPONSE + CSI 1→3
        M->>PC: CSI 1→3 i 3→1 (seq 102)
    end
```

Satelita rozgłasza `HELLO` co 750–1250 ms do otrzymania rejestracji. Pierwsze
zgłoszenie ma losowe opóźnienie do 500 ms. Matka sprawdza magic, wersję, CRC,
identyfikator systemu, kanał i rolę `SATELLITE` lub `COLLECTOR`. Adres nadawcy bierze z metadanych
ESP-NOW. Zwykła płytka ESP bez zgodnego firmware nie zostanie zarejestrowana.

Matka rezerwuje ID, zapisuje mapowanie MAC → ID w NVS i wysyła `REGISTER`.
Po zgodnym `ACK` urządzenie jest online i trafia do kolejki odpytywania.
Niepotwierdzona rejestracja jest ponawiana co 500 ms, dopóki zgłoszenie HELLO
jest świeże (3 s). Kolejne HELLO ponownie uruchamia rejestrację.

Domyślnie matka pamięta **8 satelitów**, konfigurowalnie od 1 do **16**.
ID to numer miejsca w rejestrze + 2. Miejsca nie są automatycznie odzyskiwane
po wyłączeniu satelity, dzięki czemu ID pozostają stałe. Po zapełnieniu tabeli
nowe zgłoszenie daje zdarzenie USB `registry_full`; istniejące urządzenia nadal działają.
Można zwiększyć limit do 16. Ta wersja nie ma polecenia USB usuwającego stare wpisy NVS.

Matka odpytuje aktywnych satelitów kolejno, prowadząc jedną wymianę naraz.
**20 wymian/s to limit całego zestawu**: przy 2 satelitach około 10 par/s na satelitę,
przy 4 około 5. Rejestracje, timeouty i zakłócenia mogą obniżyć rzeczywistą częstotliwość.

Po domyślnie 5 kolejnych nieudanych wymianach satelita staje się offline i przestaje
być odpytywany. Satelita po wygaśnięciu czasu ważności połączenia wraca do HELLO.
Czas ważności przekazuje matka: minimum 5 s, wydłużane przy niskiej częstotliwości
lub dużym limicie urządzeń. Automatyczny powrót może więc trwać kilka–kilkadziesiąt
sekund zależnie od konfiguracji. Restart matki zmienia jej losowy identyfikator sesji;
satelity ponownie się rejestrują, zachowując ID dzięki mapie NVS matki.

W jednym systemie używaj jednej matki. Każdy zestaw powinien mieć osobny
`SENSING_SYSTEM_ID`. HELLO i identyfikator systemu służą rozpoznaniu zgodności,
nie uwierzytelniają sprzętu. ESP-NOW działa bez szyfrowania; CRC wykrywa błędy danych.

## Budowanie i aktualizacja urządzeń

**Ta zmiana wymaga wgrania v2 na matkę i wszystkie satelity.** Firmware radiowe v1
nie współpracuje z v2. Nowy program Python odczytuje zarówno v2, jak i stare nagrania v1.
Po aktualizacji zestawu następne satelity dołączają po wgraniu wspólnego obrazu satelity
oraz podłączeniu zasilania; nie trzeba ponownie zmieniać matki.

Aktywuj ESP-IDF 6.0 i przejdź do `ESP-Firmware`. W lokalnej instalacji projektu:

```bash
source /home/nemo/.espressif/tools/activate_idf_v6.0.sh
cd ESP-Firmware
```

W standardowej instalacji użyj jej `export.sh`. Zbuduj osobne obrazy:

```bash
idf.py -B build-multi-mother -D SDKCONFIG=build-multi-mother/sdkconfig \
  -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.mother.defaults' \
  -D IDF_TARGET=esp32 build

idf.py -B build-multi-satellite -D SDKCONFIG=build-multi-satellite/sdkconfig \
  -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.satellite.defaults' \
  -D IDF_TARGET=esp32 build
```

Wgrywaj właściwy obraz na każdą płytkę, podmieniając przykładowy port:

```bash
idf.py -B build-multi-mother -D SDKCONFIG=build-multi-mother/sdkconfig -p /dev/ttyUSB0 flash
idf.py -B build-multi-satellite -D SDKCONFIG=build-multi-satellite/sdkconfig -p /dev/ttyUSB0 flash
```

Jeżeli standardowy flasher nie uruchamia pomocniczego kodu w RAM, można użyć
bezpośrednio ROM przy 115200 baud. Dla matki (z aktywnym ESP-IDF):

```bash
cd build-multi-mother
python -m esptool --chip esp32 --port /dev/ttyUSB0 --baud 115200 --no-stub \
  --before default-reset --after hard-reset write-flash @flash_args
cd ..
```

Dla satelity użyj katalogu `build-multi-satellite`. W przypadku problemu na
`Connecting...` przytrzymaj BOOT do rozpoczęcia zapisu. Po wgraniu oznacz płytki.

Konfiguracja w menu **Wi-Fi Sensing**:

```bash
idf.py -B build-multi-mother -D SDKCONFIG=build-multi-mother/sdkconfig menuconfig
idf.py -B build-multi-satellite -D SDKCONFIG=build-multi-satellite/sdkconfig menuconfig
```

| Parametr | Domyślnie |
|---|---|
| Identyfikator systemu | `0x4D4D4D01` (ten sam na wszystkich płytkach zestawu) |
| Kanał | 6 (ten sam na wszystkich płytkach zestawu) |
| Limit zapamiętanych satelitów | 8, maksymalnie 16; ustawienie matki |
| Częstotliwość | 20 wymian/s łącznie; ustawienie matki |
| Timeout wymiany / cache CSI | 40 ms |
| Offline | po 5 kolejnych nieudanych wymianach |
| Radio | HT20 MCS0 long GI, power save wyłączony |
| USB UART | 921600, 8N1, bez kontroli przepływu |

Pliki `*.defaults` działają przy tworzeniu konfiguracji, nie nadpisują istniejącego
sdkconfig. Zmiana systemu sprawia, że mapa NVS poprzedniego systemu jest pomijana;
rejestracja pierwszego urządzenia nowego systemu zapisze nową mapę.

## Odbiór na komputerze

Z katalogu głównego repozytorium:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r host/requirements.txt
cd host
python -m wifi_sensing --port /dev/ttyUSB0 --plot
```

Program wypisuje JSON z `satellite_id`, `system_id`, `session_id`, `seq_id` i wynikami
obu kierunków. Wykres ma osobny panel dla każdego satelity (maksymalnie 16 paneli).
Każdy kierunek każdego satelity ma niezależny detektor i próg kalibracji.
Przy domyślnych ustawieniach kalibracja trwa około **6 s × liczba aktywnych satelitów**.
Przez ten czas utrzymuj brak ruchu. Stan online potwierdza rejestrację; dopiero
kompletne pary CSI potwierdzają skuteczne pozyskanie pomiarów w obu kierunkach.

```bash
# Analiza i CSV tylko satelity 3; BIN nadal zawiera cały surowy strumień USB:
python -m wifi_sensing --port /dev/ttyUSB0 --satellite 3 --plot --csv sat3.csv --bin calosc.bin
# Zakończ po 100 parach wszystkich satelitów łącznie:
python -m wifi_sensing --port /dev/ttyUSB0 --pairs 100
# Odtworzenie BIN v1 lub v2:
python -m wifi_sensing --input calosc.bin --plot
```

Stany detektora: `warming_up`, `calibrating`, `quiet`, `motion`, `invalid`.

Opcjonalne demo łączące ruch CSI z grupowaniem MAC przez kartę Wi-Fi w Monitor
Mode uruchamia się z katalogu głównego repozytorium:

```bash
.venv/bin/python -m pip install -r host/requirements.txt -r DeviceSensing/requirements.txt
sudo .venv/bin/python -m host.wifi_sensing --port /dev/ttyUSB0 --satellite 2 --device-sensing DeviceSensing/demo_config.json
```

Ten sam proces odbiera USB i uruchamia detektor; wątek DeviceSensing zbiera tylko
nagłówki Wi-Fi. Demo wymaga jednego wybranego satelity i źródła na żywo. Po
`GOTOWY` przejście wyzwala sesję, a `save NUMER` zatwierdza zapis grupy. Szczegóły
kanałów, progów, komend i ograniczeń: [DeviceSensing/README.md](../DeviceSensing/README.md).
Bez `--device-sensing` dotychczasowe działanie programu pozostaje dostępne.

Zdarzenia urządzeń: `satellite_online`, `satellite_offline`, `registry_full`.
Matka wysyła status przy zmianie oraz snapshot wszystkich zapamiętanych urządzeń
co 5 s, żeby odbiornik podłączony później poznał MAC i stan satelitów.
Snapshot online nie zeruje kalibracji. Offline, nowy nonce rejestracji, restart sesji
matki lub cofnięcie czasu satelity powodują osobną, świeżą kalibrację jego łącza.

CSV zawiera wyłącznie CSI (łącznie z identyfikatorami wersji, systemu i sesji).
Ostatnia kolumna to JSON z surowymi podpisanymi bajtami imaginary/real. BIN zapisuje
wszystko, również statusy, uszkodzone bajty i komunikaty ROM. `--pairs` ogranicza
analizę; BIN może zawierać dalsze ramki z ostatniego odczytanego bloku.
Odtwarzanie pliku nie symuluje czasu rzeczywistego. Kolejny zapis nadpisuje plik
wyjściowy. `Ctrl+C` kończy odbiór i zamyka pliki.

Na jednym porcie uruchamiaj jeden odbiornik. Firmware nie czyta poleceń USB typu
ping/start. Pomiary i rejestracja zaczynają się automatycznie po uruchomieniu.
Logi aplikacji i bootloadera są wyłączone. ROM/panic mogą wysłać tekst; parser
odzyskuje synchronizację dzięki magic, długości i CRC.

## Format binarny v2

Little-endian, bez paddingu ani końca linii. Header ma **33 bajty**.
`frame_len = 35 + payload_len`, wraz z CRC. Maksimum: **163 bajty**,
poniżej limitu 250 bajtów ESP-NOW v1. W kodzie pole payloadu nadal nazywa się
`csi_len` / `csi_data`; w ramkach sterujących ma znaczenie opisane niżej.

| Offset | Pole | Typ / znaczenie |
|---|---|---|
| 0 | magic | uint16 `0x5343`, bajty `43 53` |
| 2 | version | uint8 `2` |
| 3 | frame_type | uint8, tabela typów poniżej |
| 4 | frame_len | uint16 `35 + payload_len` |
| 6 | seq_id | uint32, numer wymiany lub nonce rejestracji |
| 10 | rx_id | uint8, matka=1, satelity=2..254, łapacz=255, host/nieprzydzielone=0 |
| 11 | tx_id | uint8, identyfikator nadajnika pomiaru / źródła statusu |
| 12 | timestamp_us | uint64, lokalny czas callbacka CSI / statusu |
| 20 | rssi | int8, dBm (dla CSI) |
| 21 | channel | uint8, kanał 1–11 |
| 22 | first_word_invalid | uint8 0/1, tylko CSI |
| 23 | payload_len (`csi_len`) | uint16 |
| 25 | system_id | uint32, wspólny identyfikator zestawu, niezerowy |
| 29 | session_id | uint32, losowany przez matkę po starcie, niezerowy; HELLO=0 |
| 33 | payload | bajty o znaczeniu zależnym od typu |
| 33 + payload_len | crc16 | uint16, little-endian |

| Typ | Nazwa | rx / tx | Payload i seq_id |
|---|---|---|---|
| 1 | REQUEST | sat / 1 | pusty; seq wymiany |
| 2 | CSI / RESPONSE | sat / 1 albo 1 / sat | parzyste 4–128 bajtów CSI; seq wymiany |
| 3 | HELLO | 1 / 0 | jeden bajt roli `2` (SATELLITE) lub `3` (COLLECTOR); seq=losowy nonce urządzenia |
| 4 | REGISTER | sat / 1 | uint32 czasu ważności połączenia w ms (1000–120000); seq=echo nonce |
| 5 | ACK | 1 / sat | pusty; seq=echo nonce, sesja z REGISTER |
| 6 | ONLINE (USB) | 0 / sat | 6 bajtów fabrycznego MAC; seq=nonce rejestracji |
| 7 | OFFLINE (USB) | 0 / sat | 6 bajtów MAC; seq=ostatni nonce, 0 po odtworzeniu NVS |
| 8 | FULL (USB) | 0 / 0 | 6 bajtów MAC odrzuconego zgłoszenia; seq=0 |
| 9 | COLLECT_POLL | 255 / 1 | uint32 nonce łapacza; seq=kolejny numer odpytywania |
| 10 | COLLECT_REPORT | 1 / 255 | nonce uint32, licznik strat uint32, 0–12 rekordów; seq=echo odpytywania |
| 11 | COLLECT_ONLINE (USB) | 0 / 255 | 6 bajtów MAC łapacza; seq=nonce |
| 12 | COLLECT_OFFLINE (USB) | 0 / 255 | 6 bajtów MAC łapacza; seq=nonce |

Rekord łapacza ma 10 bajtów: MAC nadajnika (6), RSSI int8, kanał uint8,
wiek próbki uint16 w ms (0–2000). Licznik strat to kumulatywne uint32 od startu
łapacza. Pusty raport jest heartbeat. Matka nadpisuje `timestamp_us` czasem
odbioru raportu w swoim zegarze; wiek próbki liczony jest przy tworzeniu raportu
przez łapacz. Pole RSSI nagłówka raportu jest nieużywane (0).

HELLO łapacza nie przydziela miejsca w NVS. Matka obsługuje jednego łapacza;
kolejny MAC jest ignorowany do wygaśnięcia poprzedniego (5 s bez raportu/HELLO).
Pierwszy POLL z jego nonce wiąże łapacz z matką i jej sesją na 5 s; kolejne
odpytywania odnawiają ten czas. Restart matki może wymagać wygaśnięcia starego
wiązania. Po wygaśnięciu łapacz losuje nowy nonce i wraca do HELLO.
Raport musi odpowiadać bieżącemu POLL, sesji, nonce, MAC i kanałowi, w granicach
timeoutu CSI. Odpytywanie odbywa się najwyżej 5 razy/s i nie nakłada się
na oczekującą wymianę CSI. Może opóźnić następny pomiar o czas odpowiedzi/timeout.
Przeflashowany satelita przechodzący w rolę łapacza zostaje wyłączony z kolejki
CSI; jego stare, nieaktywne mapowanie w NVS pozostaje zachowane.

CRC-16/CCITT-FALSE: poly `0x1021`, init `0xFFFF`, refin=false, refout=false,
xorout=0. Obejmuje całą ramkę bez ostatnich 2 bajtów CRC. Wektor ASCII `123456789`
daje `0x29B1`. Zmiana system_id/session_id jest również chroniona przez CRC.

CSI: tylko LLTF, zwykle 128 bajtów = 64 wartości zespolone. Kolejność to
**int8 imaginary, int8 real**. Przy `first_word_invalid=1` pierwsze 4 bajty są nieważne.
Python zastępuje dwie pierwsze wartości zespolone NaN; detektor stale pomija te
pozycje i pasma ochronne LLTF. Dłuższy CSI jest odrzucany zamiast obcinania.

Matka emituje parę w kolejności `1→sat`, potem `sat→1`. Odbiornik łączy ją po
**wersji, systemie, sesji matki, ID satelity, kanale i seq_id**, a kierunek bierze
z identyfikatorów. Zegary urządzeń nie są zsynchronizowane. Luki w seq są normalne
przy utracie wymian; numer jest globalny dla matki i zawija się modulo 2³².

W v1 nagłówek miał 25 bajtów, wersję `1`, bez system_id/session_id, CSI zaczynało
się na offsecie 25, a frame_len wynosiło `27 + csi_len` (typowo 155).
Python odczytuje v1 z systemem i sesją równymi 0; firmware v2 odrzuca radio v1.

## Weryfikacja i ograniczenia

```bash
# Z katalogu głównego; wymagany hostowy kompilator cc:
.venv/bin/python -m unittest discover -s tests -v
```

Testy sprawdzają rzeczywisty kodek C, rejestrację dwóch satelitów, round-robin,
niezgodny nonce/system/sesję, timeouty, powrót z zachowaniem ID, trwałą mapę,
przepełnienie, dopasowanie CSI po MAC i timestampie, kompatybilność C/Python,
v1/v2, uszkodzenia strumienia, izolację par i kalibracji oraz odtwarzanie CLI.

Callbacki Wi-Fi tylko kopiują zdarzenia. Wysyłanie, CRC, rejestracja i NVS działają
w tasku roboczym. CSI i pakiet są dopasowywane po dokładnym `rx_ctrl.timestamp`
**oraz MAC źródła**. Dodatkowo odpowiedź musi odpowiadać aktywnej wymianie,
ID, MAC, seq i sesji. Zdarzenia z kolejki starsze niż timeout są odrzucane.
Cache CSI ma 16 wpisów, kolejka zdarzeń 32; USB ma osobny task i kolejkę 16
wiadomości (status albo kompletna para). Przepełnienie powoduje odrzucenie danych,
nie łączenie obcych pomiarów. Liczniki są dostępne w debuggerze jako `stats`.

Obie role v2 zostały skompilowane. **Wersja wielosatelitarna wymaga jeszcze testu
na sprzęcie**; wcześniejszy test jednej pary dotyczył v1. Po wgraniu v2:

1. Uruchom matkę i satelitę. Oczekuj online oraz kompletnych par CSI.
2. Włącz drugiego satelitę z tym samym obrazem. Oczekuj innego ID i MAC, obu kierunków
   dla każdego ID oraz przeplatania pomiarów.
3. Wyłącz jednego satelitę. Drugi powinien nadal dostarczać pomiary; wyłączony
   powinien zostać oznaczony offline. Włącz go ponownie i sprawdź zachowanie ID.
4. Zrestartuj matkę. Po ponownej rejestracji ID pozostają stałe, session_id się zmienia.
5. Płytka z innym system_id/kanałem nie powinna dołączyć. Sprawdź również limit tabeli.
6. Zbierz sesje bez ruchu i z ruchem i dostrój detektory do częstotliwości każdego łącza.

Brak danych przy pierwszym uruchomieniu: sprawdź wersję v2 na obu rolach,
system_id, kanał, zasilanie i port matki. ONLINE bez CSI oznacza, że rejestracja
zadziałała, ale tor pomiarowy wymaga diagnostyki. Błędy zapisu NVS blokują
rejestrację nowego urządzenia, żeby nie obiecywać nietrwałego ID.

Źródła API: [ESP-NOW](https://docs.espressif.com/projects/esp-idf/en/v6.0/esp32/api-reference/network/esp_now.html),
[CSI](https://docs.espressif.com/projects/esp-idf/en/v6.0/esp32/api-guides/wifi-driver/wifi-vendor-features.html).
