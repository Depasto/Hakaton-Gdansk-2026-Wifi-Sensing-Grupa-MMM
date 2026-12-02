# Demo: matka + satelita + łapacz ESP32

Trzecia płytka zastępuje kartę Wi-Fi. Do komputera podłączasz **USB matki**;
satelita i łapacz potrzebują zasilania. Obsługiwany sprzęt: ESP32-WROOM-32 (`esp32`).
Wszystkie ESP mają ten sam `SENSING_SYSTEM_ID` i kanał (domyślnie **6**).
Telefon/laptop testowy podłącz do AP **2,4 GHz na tym samym kanale** i zapewnij
zwykłą aktywność sieciową. Łapacz nie skacze po kanałach i nie widzi 5/6 GHz.

## 1. Zbuduj obrazy

Z katalogu repozytorium, z ESP-IDF 6.0:

```bash
source /home/nemo/.espressif/tools/activate_idf_v6.0.sh
cd ESP-Firmware

idf.py -B build-multi-mother -D SDKCONFIG=build-multi-mother/sdkconfig \
  -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.mother.defaults' -D IDF_TARGET=esp32 build

idf.py -B build-collector -D SDKCONFIG=build-collector/sdkconfig \
  -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.collector.defaults' -D IDF_TARGET=esp32 build
```

Na innym komputerze aktywuj własną instalację przez `source .../esp-idf/export.sh`.
Sprawdź `Wi-Fi Sensing` w `menuconfig`, jeśli katalogi build już istniały — defaults
nie nadpisują zapisanych ustawień. Kanał (1–11) i system muszą być jednakowe.
Przykład: `idf.py -B build-collector -D SDKCONFIG=build-collector/sdkconfig menuconfig`.

## 2. Wgraj na właściwe płytki

Zamień przykładowe porty na rzeczywiste. **Matka potrzebuje nowego obrazu.**

```bash
idf.py -B build-multi-mother -D SDKCONFIG=build-multi-mother/sdkconfig -p /dev/ttyUSB0 flash
idf.py -B build-collector -D SDKCONFIG=build-collector/sdkconfig -p /dev/ttyUSB1 flash
```

Dotychczasowy satelita z firmware v2 działa bez aktualizacji. Dla nowej płytki:

```bash
idf.py -B build-multi-satellite -D SDKCONFIG=build-multi-satellite/sdkconfig \
  -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.satellite.defaults' -D IDF_TARGET=esp32 build
idf.py -B build-multi-satellite -D SDKCONFIG=build-multi-satellite/sdkconfig -p /dev/ttyUSB2 flash
cd ..
```

Jeśli pomijasz satelitę, również wróć przez `cd ..`. Oznacz płytki przed wgrywaniem.
Przy problemach z flasherem: [wariant ROM i BOOT](../ESP-Firmware/README.md).

## 3. Sprawdź same MAC/RSSI

Z głównego katalogu repozytorium:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r host/requirements.txt
.venv/bin/python -m host.wifi_sensing --port /dev/ttyUSB0
```

Szukaj `collector_online` oraz `collector_report` z `mac`, `rssi`, `channel`.
Puste `devices` oznacza działające raportowanie bez odebranych próbek.
Ten test wymaga matki i łapacza; satelita jest potrzebny dopiero do detekcji ruchu.
Zakończ `Ctrl+C` przed następnym poleceniem. Jeden program może czytać port matki.

## 4. Uruchom grupowanie po ruchu

```bash
.venv/bin/python -m host.wifi_sensing --port /dev/ttyUSB0 --satellite 2 \
  --device-sensing DeviceSensing/demo_config.json --plot
```

W jednym oknie zobaczysz wykres CSI z progami i napisem **RUCH / BRAK RUCHU**
oraz tabelę **MAC, RSSI (dBm), kanał, liczba próbek, wiek ostatniej próbki**.
Panel odróżnia brak raportów łapacza od raportów bez wykrytych MAC. Adresy znikają
po 10 s bez próbki; tabela pokazuje do 10 najświeższych adresów i łączną liczbę.
Licznik próbek rośnie od pojawienia się danego adresu w tabeli pamięci.
Na dole okna pojawiają się komunikaty sesji i propozycja grupy. Komendę `save`
wpisuj w terminalu. Sam podgląd bez grupowania: dodaj `--plot`
do polecenia z kroku 3. Firmware nie wymaga ponownego wgrywania dla tego widoku.

W demo pod tabelą pojawi się **„Użytkownik rozpoznany”**, jeśli oba telefony
z listy `recognized_macs` w `demo_config.json` były widoczne w ostatnich 10 s
i raporty łapacza nadal dochodzą. Napis znika, gdy dane przestaną być aktualne.

Użyj ID faktycznego satelity z `satellite_online`. Bez `sudo`; źródłem MAC/RSSI jest domyślnie łapacz ESP.
Domyślny mnożnik progu ruchu wynosi **8** (wcześniej 6). Wyższy mnożnik zwiększa
margines ponad tłem z kalibracji. Można go ustawić przez `--multiplier 8`;
po zmianie uruchom program ponownie i podczas kalibracji stój nieruchomo.
Filtr medianowy wyniku CSI jest domyślnie włączony z oknem **3**. Dopisek
`--median-window 5` mocniej wygładza wynik, a `--median-window 1` wyłącza filtr.
Większe okno opóźnia reakcję. Kalibracja, wykres i decyzja o ruchu korzystają
z tego samego przefiltrowanego wyniku.
Stój nieruchomo podczas kalibracji, poczekaj na `GOTOWY`, przejdź z 1–3 aktywnymi
urządzeniami i poczekaj na wynik sesji. Zapis: `save 1` (numer z wyniku), podgląd:
`groups`, koniec: `quit` lub `Ctrl+C`. Wzorce nie są nadpisywane automatycznie.

Własny MAC łapacza, MAC matki i zarejestrowanych satelitów są pomijane.
Ruch ESP-NOW (ramki Action) również jest odrzucany. Analizowane są nagłówki,
RSSI i czas, bez treści komunikacji. Brak próbek nie oznacza nieobecności;
grupa jest hipotezą na podstawie RSSI, a nie potwierdzeniem właściciela urządzeń.

Po odłączeniu łapacza aktywna sesja powinna dać `INCONCLUSIVE`. Po ponownym
zasileniu poczekaj na raporty i kolejne `GOTOWY`; powrót może potrwać kilka sekund.
Przy pustych raportach sprawdź kanał AP i aktywność urządzeń. Przy częstych stratach
zbliż łapacz do matki i ogranicz liczbę aktywnych nadajników na stanowisku.

**Status:** testy automatyczne i kompilacja trzech ról wykonane. Obrazy wgrano
na wszystkie trzy płytki 2 grudnia 2026 r., z poprawną weryfikacją zapisu.
Test przejścia na fizycznym zestawie pozostaje do wykonania.
