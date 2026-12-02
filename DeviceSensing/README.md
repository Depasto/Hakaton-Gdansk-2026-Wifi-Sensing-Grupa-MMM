# DeviceSensing — demo ruch CSI → grupy MAC

Matka i satelita ESP32 dostarczają CSI, trzeci ESP (łapacz) odczytuje MAC/RSSI.
Matka przekazuje wszystko przez jeden port USB. Python wykrywa ruch, analizuje
okno RSSI i proponuje grupę do 3 MAC. Wzorce zapisuje się po zatwierdzeniu.

## Uruchomienie

[Budowanie, wgrywanie i test trzech ESP](ESP-DEMO.md). Matkę podłącz przez USB do
komputera; satelicie i łapaczowi wystarczy zasilanie. Wszystkie ESP i AP urządzeń
testowych muszą używać tego samego kanału 2,4 GHz (domyślnie 6, obsługiwane 1–11).
Łapacz nie przełącza kanałów. Kanał ustawia firmware, nie konfiguracja Pythona.

Z głównego katalogu repozytorium (Linux, Python 3.10+):

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r host/requirements.txt
.venv/bin/python -m host.wifi_sensing --port /dev/ttyUSB0 --satellite 2 \
  --device-sensing DeviceSensing/demo_config.json --plot
```

Podmień port i ID satelity na faktyczne wartości. Jeden proces czyta USB matki.
Źródłem MAC jest zawsze łapacz ESP. Wcześniejszy dopisek `--device-source esp`
pozostaje akceptowany, ale nie jest potrzebny. Wariant karty Wi-Fi został usunięty.
Zależności: NumPy, pyserial i Matplotlib. Nie są wymagane Scapy, `iw` ani `sudo`.

`--plot` otwiera wspólne okno: wykres CSI, wartości i progi, **RUCH / BRAK RUCHU**,
stan łapacza oraz tabela MAC/RSSI/kanał/próbki/wiek. Widok przechowuje do 256
adresów i pokazuje 10 najświeższych wraz z liczbą wszystkich. Wiersz znika po
10 s bez próbki; licznik próbek rośnie od pojawienia się adresu w pamięci widoku.
Po 1 s bez raportu pojawia się ostrzeżenie, a po 2 s bez CSI wykres nie pokazuje
już aktualnego stanu ruchu. Pod wykresem widać wynik sesji i propozycję grupy.
Zapis zatwierdza się w terminalu. Sam podgląd bez grupowania:

```bash
.venv/bin/python -m host.wifi_sensing --port /dev/ttyUSB0 --plot
```

## Przebieg prezentacji

1. Zapewnij aktywność urządzeń testowych w Wi-Fi 2,4 GHz na kanale łapacza.
2. Podczas kalibracji stój nieruchomo (około 6 s × liczba aktywnych satelitów).
3. Po `GOTOWY` odczekaj około 4 s na historię RSSI i przejdź z urządzeniami.
4. Dwie kolejne pary CSI wskazujące ruch rozpoczynają jedną sesję. Analizowane
   są 4 s przed wyzwoleniem i 6 s po nim. Poczekaj na `SESJA 1: ...`.
5. Wpisz `save 1`, aby zatwierdzić propozycję, albo `discard 1`, aby ją pominąć.
   Plik `groups.json` powstaje dopiero po pierwszym zatwierdzeniu.
6. Po 3 s przerwy i ponownej ciszy system może się uzbroić. Kolejne przejście
   porównywane jest z zapisanymi wzorcami. `groups` wyświetla ich listę.
7. `quit`, Ctrl+C, SIGTERM lub zamknięcie wykresu kończy program.

Ciągły ruch nie tworzy wielu grup. Wyniki niejednoznaczne nie dają propozycji do
zapisania. Oczekuje najwyżej 10 propozycji oznaczonych numerem sesji. Komendy
wpisuje się w interaktywnym terminalu; nie blokują odbioru USB.

## Zasady analizy i konfiguracja

Detektor CSI hosta używa domyślnie `--multiplier 8` i `--median-window 3`.
Mediana ostatnich wyników wariancji jest używana w kalibracji, na wykresie
i w decyzji o ruchu. Okno musi być dodatnie i nieparzyste; `1` wyłącza filtr.
Większe okno zwiększa wygładzenie i opóźnienie. Filtr czeka na pełne okno,
a jego historia jest osobna dla każdego kierunku i satelity. Restart, brak
ciągłości CSI lub niepoprawna próbka czyści tę historię. Te parametry podaje się
w poleceniu hosta; poniższe ustawienia `analysis` dotyczą grupowania RSSI.

`demo_config.json` wymaga pól `infrastructure_macs`, `groups_file` i `analysis`.
Opcjonalne `recognized_macs` zawiera do trzech różnych adresów telefonów; obecnie
wpisane są dwa adresy podane przez użytkownika. Przy uruchomieniu demo z `--plot`
pod tabelą pojawia się zielony napis **„Użytkownik rozpoznany”**, gdy wszystkie
te adresy były widoczne w ostatnich 10 s i ostatni raport łapacza ma najwyżej 1 s.
Jeden z dwóch adresów nie wystarcza. Komunikat oznacza dopasowanie zapisanych MAC
i działa niezależnie od detekcji ruchu; wzorce grup nadal zatwierdza się przez `save`.
Brak pola lub pusta lista wyłącza komunikat.

Ścieżka `groups_file` jest
liczona względem katalogu konfiguracji. Nieznane pola i niepoprawne wartości
powodują błąd przed uruchomieniem nasłuchu. W `analysis` pominięte pola korzystają
z poniższych ustawień domyślnych.

| Pole `analysis` | Domyślnie | Znaczenie |
|---|---:|---|
| `pre_seconds` / `post_seconds` | 4 / 6 | Okno przed ruchem i po nim |
| `quiet_seconds` / `cooldown_seconds` | 2 / 3 | Cisza do uzbrojenia i przerwa po sesji |
| `csi_timeout_seconds` | 2 | Brak CSI unieważnia aktywne okno i gotowość |
| `motion_frames` | 2 | Kolejne kompletne pary CSI z ruchem |
| `min_samples` | 6 | Minimum próbek z RSSI i kanałem na urządzenie |
| `min_bins` / `bin_seconds` | 3 / 1 | Minimum przedziałów czasu i długość przedziału |
| `min_span_seconds` | 2 | Minimalny czas pomiędzy pierwszą i ostatnią próbką |
| `min_peak_rssi` | -65 | Minimum najsilniejszej mediany przedziału, w dBm |
| `min_change_db` | 4 | Minimalna różnica median przedziałów |
| `max_median_gap_db` | 18 | Maksymalna różnica median między kandydatami |
| `min_correlation` | 0.6 | Minimalna korelacja zmian RSSI par kandydatów |
| `rssi_offsets` | `{}` | Opcjonalne ręcznie skalibrowane korekty dB dla MAC |

Analiza wylicza medianę, minimum, maksimum, odchylenie standardowe i względną
kategorię siły sygnału (`close`, `near`, `weak`). Są to progi sygnału, nie metry.
Korekta RSSI jest dodawana przed obliczeniami, np.
`"rssi_offsets": {"02:11:22:33:44:01": 3}`. Wartość ustal na powtarzanych pomiarach
urządzeń w tym samym położeniu; nie ma automatycznej kalibracji odległości.

Kandydat musi mieć próbki przed i po ruchu oraz spełniać wymagania liczby,
rozpiętości czasu, siły i zmiany sygnału. Stabilny sygnał jest traktowany jako
prawdopodobne tło. Dla 2–3 kandydatów porównywane są mediany RSSI i korelacja
przebiegów w co najmniej trzech wspólnych przedziałach czasu. Ponad trzech
kandydatów, niezgodne przebiegi albo brak wspólnych próbek dają `INCONCLUSIVE`.
Nie wybieramy arbitralnie trzech najsilniejszych urządzeń.

`high` oznacza zgodne przebiegi kilku urządzeń z korelacją co najmniej 0,8;
`moderate` oznacza pozostałe zaakceptowane propozycje, w tym pojedynczy MAC.
**To ocena heurystyczna, nie prawdopodobieństwo ani dowód wspólnego właściciela.**

| Status | Interpretacja |
|---|---|
| `OK` | Dokładnie ten zestaw MAC jest już zapisany |
| `WARNING` | Obserwacja jest podzbiorem jednego zapisanego wzorca |
| `ALERT` | Zestaw ma wspólne MAC z najlepiej pasującym wzorcem, ale także inne adresy |
| `NEW_GROUP` | Brak wspólnych adresów z zapisanymi wzorcami albo brak wzorców |
| `INCONCLUSIVE` | Za mało danych, niezgodność przebiegów, awaria pomiaru lub kilka równie dobrych wzorców |

Zatwierdzenie dodaje nowy wzorzec z UUID i czasem UTC. Nie zastępuje wcześniejszego
wzorca, także po `ALERT` lub `WARNING`. Ponowne zatwierdzenie identycznego zestawu
nie tworzy duplikatu. Zapis JSON jest atomowy i chroniony blokadą pliku. Uszkodzony
plik jest zgłaszany jako błąd, nigdy automatycznie nadpisywany. Plik grup i blokada
są pomijane przez Git. Nie powstaje trwały rejestr urządzeń tła.

## Odbiór i ograniczenia

Matka odpytuje łapacz do 5 razy/s po zakończeniu bieżącej wymiany CSI. Raport
zawiera do 12 próbek; łapacz zachowuje najwyżej jedną próbkę na MAC co 200 ms,
kolejkę 64 próbek i pamięć ostatnich 64 nadawców. Przeciążenie zwiększa licznik
strat. Python unieważnia okno po utracie CSI, po 1 s bez raportów łapacza,
zmianie sesji/nonce, luce numeracji lub zmianie licznika strat. Matka usuwa
nieodpowiadającego łapacza po 5 s. Puste raporty potwierdzają tylko łączność.

Bufor analizy przechowuje do 256 urządzeń, po 1024 ostatnie próbki na urządzenie.
TTL wynosi długość całego okna plus 5 s. Przekroczenie limitu urządzeń unieważnia
sesję. Przy dużym ruchu limit historii może skrócić obserwowany przebieg.

Wiek próbki (maks. 2 s) jest odejmowany od czasu raportu. Znacznik matki pozwala
wykrywać narastający zaległy odbiór USB (>0,5 s względem najmniejszego dotychczas
opóźnienia). Opóźnienia początkowego nie da się ustalić bez synchronizacji;
czasy nadal są przybliżone. Dochodzi opóźnienie radiowe ograniczone timeoutem
odpytywania. `--input` z grupowaniem jest odrzucane — demo wymaga danych na żywo.

Łapacz odczytuje nagłówki i metadane sterownika, nie zapisuje ani nie przesyła
treści komunikacji. Pomija ramki Action (ESP-NOW), kontrolne, beacon/probe response,
dane od AP, WDS i retransmisje. Własny MAC, matka i znana infrastruktura są
wykluczane; Python wyklucza również zarejestrowane satelity i `infrastructure_macs`.
Raportowanie ESP-NOW jest aktywną transmisją między płytkami i może wpływać na CSI.

**Brak ramki nie oznacza nieobecności urządzenia.** Urządzenia uśpione, na innym
kanale albo w paśmie 5/6 GHz mogą pozostać niewidoczne. Program nie obchodzi
randomizacji MAC. Wynik dotyczy adresów, nie potwierdzonej tożsamości sprzętu lub
osoby. W tłumie wiarygodne przypisanie urządzeń może nie być możliwe.

## Testy i stan sprzętu

```bash
.venv/bin/python -m unittest discover -s DeviceSensing/tests -v
.venv/bin/python -m unittest discover -s tests -v
```

Testy działają bez ESP, roota i Scapy. Natywne testy C wymagają kompilatora `cc`.
Po dodaniu filtra medianowego: **44/44 testy DeviceSensing i 40/40 testów hosta — zaliczone.**
Obejmują bufor i grupowanie, zapis wzorców, parser C/Python, CSI → ruch → grupa,
utratę raportów, restarty, wykluczenie infrastruktury i wspólne okno wykresu/MAC.
Sprawdzają domyślne źródło ESP i zgodność wcześniejszego polecenia z `--device-source esp`.
Usunięto testy wycofanego skanera karty i osobnych narzędzi podglądu surowego CSI.

Obrazy trzech ról zbudowano w ESP-IDF 6.0 i wgrano 2 grudnia 2026 r.; każdy zapis
przeszedł weryfikację. Pełny test radiowy przejścia, wpływ raportowania na CSI
oraz kalibracja progów pozostają do wykonania. Testy syntetyczne nie potwierdzają
jeszcze skuteczności przypisywania urządzeń na rzeczywistym stanowisku.

## Checklista bieżącej wersji

- [x] Trzy role ESP: matka, satelita CSI i łapacz MAC/RSSI.
- [x] Metadane, ograniczony bufor RAM, TTL i wykluczanie infrastruktury.
- [x] Analiza RSSI, korekty kalibracyjne, ocena jakości i obsługa braków.
- [x] Sesje wyzwalane ruchem CSI i grupowanie maksymalnie 3 MAC.
- [x] Group ID, jawne zatwierdzanie wzorców i atomowy zapis JSON.
- [x] OK, WARNING, ALERT, NEW_GROUP i INCONCLUSIVE.
- [x] Wspólne okno ruchu i tabeli MAC, jeden proces odbierający USB.
- [x] Testy automatyczne oraz budowanie i wgranie trzech obrazów.
- [ ] Fizyczne demo z 1–3 urządzeniami, tłem, zmienionym zestawem i brakiem ramek.
- [ ] Kalibracja progów, pomiar wpływu łapacza na CSI i test powrotu po odłączeniu zasilania.

## Pliki

`demo.py` łączy hosta z analizą i komendami. `metadata.py` i `device_buffer.py`
przechowują metadane w RAM. `rssi_analysis.py` i `group_engine.py` analizują sygnał;
`scan_session.py` prowadzi okna ruchu; `configuration_engine.py` zapisuje wzorce,
a `anomaly_engine.py` porównuje grupy. `demo_config.json` zawiera ustawienia.
`groups.json` jest tworzony po zatwierdzeniu i pozostaje poza Git.
