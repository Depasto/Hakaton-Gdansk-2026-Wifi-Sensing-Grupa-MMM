# Uruchomienie Wi-Fi Sensing

Firmware dla dwóch płytek **ESP32-WROOM-32 / MOD-08893** (target `esp32`).
Projekt skompilowano z **ESP-IDF 6.0.0**. Korzysta z API ESP-IDF 6.x;
starsze wersje 5.x wymagają dostosowania callbacka TX i nazwy szerokości kanału.

## Budowanie i wgrywanie

Aktywuj środowisko ESP-IDF 6.0, a następnie przejdź do `ESP-Firmware`.
Na komputerze, na którym powstał projekt, aktywacja jest dostępna poleceniem:

```bash
source /home/nemo/.espressif/tools/activate_idf_v6.0.sh
cd ESP-Firmware
```

W standardowej instalacji ESP-IDF użyj jej `export.sh`.
Zbuduj osobne obrazy i konfiguracje dla obu ról:

```bash
idf.py -B build-mother -D SDKCONFIG=sdkconfig.mother \
  -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.mother.defaults' \
  -D IDF_TARGET=esp32 build

idf.py -B build-satellite -D SDKCONFIG=sdkconfig.satellite \
  -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.satellite.defaults' \
  -D IDF_TARGET=esp32 build
```

Podłączaj płytki kolejno lub sprawdź ich porty w `/dev/serial/by-id/`.
Zastąp poniższe przykładowe porty rzeczywistymi:

```bash
idf.py -B build-mother -D SDKCONFIG=sdkconfig.mother -p /dev/ttyUSB0 flash
idf.py -B build-satellite -D SDKCONFIG=sdkconfig.satellite -p /dev/ttyUSB1 flash
```

Satelita po zaprogramowaniu potrzebuje tylko zasilania. Matka pozostaje podłączona
do komputera. Jeśli wgrywanie nie rozpoczyna się automatycznie, przytrzymaj BOOT
podczas nawiązywania połączenia przez esptool.

Konfiguracja projektu znajduje się w menu **Wi-Fi Sensing**:

```bash
idf.py -B build-mother -D SDKCONFIG=sdkconfig.mother menuconfig
idf.py -B build-satellite -D SDKCONFIG=sdkconfig.satellite menuconfig
```

Domyślnie: kanał 6, 20 wymian/s, timeout 40 ms, HT20 MCS0 long GI, power save
wyłączony, UART0 921600 8N1 na GPIO1/GPIO3 przez mostek USB płytki.
Ustawienia domyślne są stosowane przy tworzeniu konfiguracji; późniejsze zmiany
w plikach `*.defaults` nie nadpisują istniejących `sdkconfig.mother/satellite`.

Płytki używają ustawianych przez firmware lokalnych adresów unicast:

| Rola | MAC | ID |
|---|---|---|
| Matka | `02:4D:4D:4D:00:01` | 1 |
| Satelita | `02:4D:4D:4D:00:02` | 2 |

Nie trzeba odczytywać ich fabrycznych MAC. Przy kilku parach urządzeń w zasięgu
ustaw każdej parze inne adresy. Oba adresy i kanał muszą być jednakowe w konfiguracji
matki i satelity. ESP-NOW działa bez szyfrowania; CRC wykrywa błędy, nie uwierzytelnia
nadajnika. To prototyp pomiarowy do lokalnych eksperymentów.

## Program na komputerze

Z katalogu głównego repozytorium:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r host/requirements.txt
cd host
python -m wifi_sensing --port /dev/ttyUSB0 --plot
```

Przez pierwsze około 6 sekund prawidłowych pomiarów przy 20 Hz utrzymuj brak ruchu.
Program wyświetla osobny wynik dla A → B i B → A. Stany: `warming_up`,
`calibrating`, `quiet`, `motion`, `invalid`. Wartość `null` oznacza brak gotowego wyniku.
Detektor porównuje wariancję znormalizowanych amplitud z progiem wyznaczonym
przez medianę i MAD podczas kalibracji. Jest punktem wyjścia do eksperymentów;
jego skuteczność nie została jeszcze zmierzona na rzeczywistym CSI.

Opcjonalny zapis i odtworzenie:

```bash
python -m wifi_sensing --port /dev/ttyUSB0 --bin sesja.bin --csv sesja.csv
python -m wifi_sensing --input sesja.bin --plot
python -m wifi_sensing --input sesja.bin --pairs 100
```

CSV zawiera surowe, podpisane wartości `imaginary, real` w ostatniej kolumnie JSON.
BIN zachowuje wszystkie odebrane bajty, również uszkodzone ramki i komunikaty ROM.
`--pairs` ogranicza analizę do wskazanej liczby par; zapis BIN może obejmować więcej
ramek z ostatniego odczytanego bloku. Odtwarzanie pliku odbywa się bez symulowania
czasu rzeczywistego. `Ctrl+C` kończy odczyt i zamyka pliki.

Monitor tekstowy `idf.py monitor` nie dekoduje tego protokołu. Nie otwieraj monitora
i parsera jednocześnie na tym samym porcie. Logi aplikacji i bootloadera są wyłączone;
ROM przy restarcie i awaryjny panic mogą nadal wysłać tekst. Parser odzyskuje synchronizację
po takich bajtach dzięki magic, długości i CRC.

## Format binarny v1

Wszystkie liczby wielobajtowe są little-endian. Nagłówek ma **25 bajtów**,
`frame_len` oznacza długość **całej ramki wraz z nagłówkiem i CRC**:
`27 + csi_len`. Nie ma paddingu ani terminatora linii.

| Offset | Pole | Typ / znaczenie |
|---|---|---|
| 0 | magic | uint16, `0x5343`, bajty `43 53` |
| 2 | version | uint8, `1` |
| 3 | frame_type | uint8, REQUEST=`1`, CSI/RESPONSE=`2` |
| 4 | frame_len | uint16, `27 + csi_len` |
| 6 | seq_id | uint32, wspólny dla obu kierunków |
| 10 | rx_id | uint8, odbiorca mierzący CSI |
| 11 | tx_id | uint8, nadajnik mierzonego pakietu |
| 12 | timestamp_us | uint64, lokalny `esp_timer_get_time()` przy wejściu do callbacka CSI |
| 20 | rssi | int8, dBm |
| 21 | channel | uint8, kanał 1–11 |
| 22 | first_word_invalid | uint8, 0 lub 1 |
| 23 | csi_len | uint16, liczba bajtów CSI |
| 25 | csi_data | int8[], kolejno imaginary, real |
| 25 + csi_len | crc16 | uint16, CRC-16/CCITT-FALSE |

CRC: polynomial `0x1021`, init `0xFFFF`, refin=false, refout=false, xorout=`0x0000`.
Liczone od magic do końca CSI, bez samego CRC. Wektor `123456789` daje `0x29B1`.

Ta sama serializacja obowiązuje w ESP-NOW i na UART:

- REQUEST: `type=1, rx_id=2, tx_id=1, csi_len=0`; timestamp, RSSI i invalid są zerowe.
- RESPONSE: `type=2, rx_id=2, tx_id=1`; zawiera CSI zmierzone przez satelitę.
- UART: dwie ramki `type=2` o tym samym `seq_id`, najpierw `rx=2, tx=1`, potem `rx=1, tx=2`.

Zbierany jest tylko LLTF (64 wartości zespolone / 128 bajtów przy HT20).
HT-LTF, STBC-HT-LTF, scalanie LTF i filtr są wyłączone. Maksymalna ramka
ma 155 bajtów i mieści się w limicie 250 bajtów ESP-NOW v1 bez fragmentacji.
Format dopuszcza parzyste długości CSI od 4 do 128; firmware odrzuca dłuższe dane,
zamiast obcinać je po cichu. Poszerzenie zbieranych LTF wymaga zmiany obu implementacji
protokołu i zaprojektowania transportu większego payloadu.

Przy `first_word_invalid=1` pierwsze cztery bajty są nieważne. Parser przechowuje je
w surowych danych, a funkcja `complex_csi` zamienia dwie pierwsze wartości na NaN.
Detektor stale pomija te dwie pozycje oraz DC i pasma ochronne dla LLTF 64-bin.
Zegar matki i zegar satelity **nie są zsynchronizowane**. Kierunki łączy `seq_id`;
nie odejmuj od siebie ich timestampów w celu pomiaru czasu propagacji.

## Powiązanie CSI i obsługa utraty danych

Callbacki kopiują metadane i bajty do kolejki z limitem 32 zdarzeń, bez oczekiwania.
Worker łączy callback CSI i callback ESP-NOW po **dokładnie tym samym**
`rx_ctrl.timestamp` lokalnego odbiornika, po wcześniejszym sprawdzeniu obu MAC.
Obsługuje dowolną kolejność callbacków. Nie przypisuje „ostatniego CSI” do następnego
pakietu. Cache ma 16 wpisów i czas ważności równy timeoutowi; przy przepełnieniu usuwa
najstarszy wpis. Zgodność timestampów w obu callbackach trzeba potwierdzić na płytkach
z użytym sterownikiem. Brak zgodności powoduje odrzucanie pomiarów, a nie błędne pary.

Matka prowadzi jedną aktywną wymianę. Po timeoutcie rozpoczyna nową z nowym `seq_id`.
Nie retransmituje na poziomie aplikacji. Spóźnione i powtórne odpowiedzi nie trafiają
na USB. Satelita tłumi powtórzenie ostatniego żądania przez sekundę. Początkowy numer
sekwencji matki jest losowy, kolejne numery zwiększają się modulo 2³².
Następne nadawanie jest możliwe dopiero po callbacku zakończenia poprzedniego TX.

UART ma osobny task i kolejkę 16 kompletnych par. Jeśli kolejka jest pełna,
odrzucana jest cała para. Niekompletne wymiany nie są eksportowane. Na PC są dodatkowo
odrzucane duplikaty ostatnich 128 kompletnych par; niekompletne pary mają osobny limit
128 wpisów. Liczniki wewnętrzne firmware są dostępne w debuggerze jako `stats`.

## Sprawdzenie

Z katalogu głównego, po instalacji zależności hosta:

```bash
python -m unittest discover -s tests -v
```

Testy wymagają kompilatora hostowego `cc`. Sprawdzają rzeczywisty kodek C i matcher,
zgodność bajtów C ↔ Python, CRC, fragmentację odczytów, uszkodzenia, timeouty cache,
duplikaty, zapis CSV, odtwarzanie BIN i detektor na danych syntetycznych.

Weryfikacja sprzętowa pozostaje do wykonania:

1. Wgraj obie role i uruchom parser. Powinno przybywać około 20 par/s w dobrych warunkach.
2. Sprawdź wspólne `seq_id`, oba kierunki, kanał 6 i typowo `csi_len=128`.
3. Odłącz zasilanie satelity: kompletne pary powinny przestać napływać. Podłącz ponownie:
   pomiary powinny wrócić bez restartu matki.
4. Zbierz osobne sesje bez ruchu i z ruchem. Dopiero na nich dobierz `--window`,
   `--calibration` i `--multiplier`, oceniaj fałszywe alarmy oraz porównuj algorytmy.

Brak par: sprawdź różne role, wspólny kanał i MAC, zasilanie oraz port USB.
Przy dalszym braku CSI sprawdź w debuggerze callbacki i ich `rx_ctrl.timestamp`.
Kod nie był wgrywany na urządzenia w ramach tej implementacji.

Źródła API: [ESP-NOW](https://docs.espressif.com/projects/esp-idf/en/v6.0/esp32/api-reference/network/esp_now.html),
[CSI i funkcje Wi-Fi](https://docs.espressif.com/projects/esp-idf/en/v6.0/esp32/api-guides/wifi-driver/wifi-vendor-features.html),
[MOD-08893](https://botland.com.pl/module/bl_gpsr/pdf?id_lang=2&id_product=8893).
