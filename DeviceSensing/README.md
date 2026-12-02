# DeviceSensing — demo ruch CSI → grupy MAC

Demo współdziała z istniejącym programem `host/wifi_sensing`. Matka i satelita
dostarczają CSI, Python rozpoznaje ruch, a **trzecie ESP — łapacz** dostarcza MAC/RSSI
przez matkę i jej USB. Dostępny jest też dotychczasowy skaner z kartą Wi-Fi. Zdarzenie
ruchu uruchamia analizę okna RSSI, propozycję grupy do 3 MAC i porównanie z
zatwierdzonymi wzorcami. Zapisywanie wymaga jawnego polecenia operatora.

Zakres został rozszerzony za zgodą użytkownika o integrację z istniejącym
programem ESP/CSI, rolę łapacza i automatyczne wykrywanie MAC w kontrolowanym teście.
Łapacz wymaga nowego firmware matki oraz obrazu `COLLECTOR` na trzecim ESP.
Dotychczasowe satelity v2 pozostają zgodne. Samodzielny skaner etapów 1–2
również wykrywa MAC automatycznie; `authorized_macs` jest opcjonalnym filtrem.

## Demo z trzecim ESP (bez karty Wi-Fi)

**[Krótka instrukcja: budowanie, wgrywanie i uruchomienie](ESP-DEMO.md).**
Po wgraniu obrazów i instalacji `host/requirements.txt`, z katalogu repozytorium:

```bash
.venv/bin/python -m host.wifi_sensing --port /dev/ttyUSB0 --satellite 2 \
  --device-sensing DeviceSensing/demo_config.json --device-source esp --plot
```

`--plot` otwiera wspólne okno: wykres CSI, liczbowy wynik i próg obu kierunków,
status **RUCH / BRAK RUCHU**, stan łapacza i tabela MAC/RSSI/kanał/próbki/wiek.
Obserwacje są widoczne przez 10 s; po 1 s bez raportu pojawia się ostrzeżenie,
a po 2 s bez CSI wykres nie pokazuje już aktualnego stanu ruchu. Tabela wyklucza
znaną infrastrukturę, także satelity inne niż wskazany w `--satellite`.
W pamięci widoku mieści się 256 adresów, na ekranie 10 najświeższych z licznikiem
wszystkich. „Próbki” zlicza obserwacje od pojawienia się danego adresu w pamięci
widoku. Wynik sesji i proponowana grupa pojawiają się pod wykresem; zapis nadal
zatwierdza się komendą `save NUMER` w terminalu. Zmiana widoku wymaga tylko restartu
Pythona, bez ponownego wgrywania ESP.

Bez `sudo`, Scapy i Monitor Mode. Jeden port USB matki obsługuje CSI oraz raporty
łapacza. Wszystkie ESP i AP urządzeń testowych muszą używać **tego samego kanału
2,4 GHz** (domyślnie 6, obsługiwane 1–11). Łapacz nie przełącza kanałów.
W tym trybie pola `interface`, `channels` i `channel_dwell_seconds` konfiguracji
nie sterują sprzętem; kanał ustawia firmware. `infrastructure_macs`, analiza
i zapis grup działają jak wcześniej. Znajomość MAC urządzeń testowych nie jest wymagana.

## Uruchomienie demo z kartą Wi-Fi

Polecenia wykonuj **z głównego katalogu repozytorium**. Wymagania: Linux,
Python 3.10+, `iw`, `ip` (iproute2), karta obsługująca Monitor Mode, działający
zestaw ESP z firmware projektu. Zależności: istniejące NumPy, pyserial,
Matplotlib hosta oraz Scapy. Bez WWW, bazy danych, chmury i ML.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r host/requirements.txt -r DeviceSensing/requirements.txt
.venv/bin/python DeviceSensing/main.py --list-interfaces
sudo .venv/bin/python -m host.wifi_sensing \
  --port /dev/ttyUSB0 \
  --satellite 2 \
  --device-sensing DeviceSensing/demo_config.json
```

W lokalnym `.venv` zależności zostały już zainstalowane. Podmień port USB i ID
satelity na faktyczne wartości. Nie uruchamiaj równocześnie drugiego odbiornika
USB (`raw_csi.py`, `plot_csi.py` lub drugiej instancji hosta) na tym samym porcie.
`--plot` może dodatkowo pokazać istniejący wykres detektora, jeśli środowisko
uruchamiające ma dostęp do pulpitu. Główna prezentacja działa w CLI.

W `demo_config.json` ustaw `interface`, np. `"wlan2"`, jeżeli wykryto kilka kart.
Wartość `null` wybiera jedyną kartę ze sterownikiem `ath9k_htc`. Wcześniejszy
odczyt środowiska wskazał `wlan2` / `phy2` / `ath9k_htc`, niepołączoną kartę DOWN
z kanałami 1–13. Nazwa może zmienić się po ponownym podłączeniu USB.

**W trybie demo nie wpisujesz MAC uczestniczących urządzeń.** Skaner wykrywa je
automatycznie w kontrolowanym, autoryzowanym teście. To odrębna konfiguracja od
`config.json` samodzielnego skanera. Adresy znanej infrastruktury, zwłaszcza matki
ESP i punktów dostępowych, można wpisać w `infrastructure_macs`. MAC satelitów
pochodzące z komunikatów ONLINE/OFFLINE są automatycznie wykluczane z bufora.
Ramki Action, którymi posługuje się ESP-NOW, są pomijane bez odczytywania treści.

Na pierwsze demo użyj jednej osoby i 1–3 urządzeń aktywnie nadających w paśmie
2,4 GHz. Dla gęstszych pomiarów połącz je z tym samym AP 2,4 GHz i ustaw w
konfiguracji np. `"channels": [6]`, **jeżeli AP pracuje na kanale 6**. Jest to
kanał urządzeń testowych, nie musi odpowiadać kanałowi łącza CSI ESP.
`"channels": null` zachowuje hopping po wszystkich dostępnych kanałach 1–13.
Przy `channel_dwell_seconds: 0.1` pełny cykl to minimum 1,3 s plus narzut.
Na jednym wybranym kanale gniazdo pozostaje otwarte bez przełączania.

## Przebieg prezentacji

1. Uruchom ESP i demo. Podczas kalibracji stój nieruchomo. Domyślna kalibracja
   hosta trwa orientacyjnie 6 s × liczba aktywnych satelitów.
2. Poczekaj na `GOTOWY`. Wymagane są poprawne wyniki obu kierunków CSI i co
   najmniej 2 s ciszy. Przed przejściem pozostaw chwilę na historię Wi-Fi.
3. Przejdź z urządzeniami przez obszar detekcji. Dwie kolejne pary CSI wskazujące
   ruch rozpoczynają jedną sesję. Jej początek odpowiada pierwszej z tych par.
4. Domyślnie analizowane są 4 s przed wyzwoleniem i 6 s po nim. Poczekaj na
   `SESJA 1: NEW_GROUP` albo inny wynik; propozycja pokaże MAC i parametry RSSI.
5. Wpisz `save 1` i Enter, aby zatwierdzić dokładnie tę propozycję. Dopiero wtedy
   powstaje `DeviceSensing/groups.json`. `discard 1` pomija propozycję.
6. Po zakończeniu sesji, upływie 3 s przerwy i ponownej ciszy pojawi się
   `GOTOWY`. Kolejne przejście z tymi samymi MAC może dać `OK`; zmieniony zestaw
   może dać `ALERT`, a zaobserwowany podzbiór — `WARNING`.
7. `groups` pokazuje zapisane wzorce. `quit`, Ctrl+C albo SIGTERM kończy pracę.

Ciągły ruch nie tworzy wielu grup. Wynik niejednoznaczny nie daje propozycji do
zapisania. Oczekuje maksymalnie 10 ostatnich propozycji, identyfikowanych numerem
sesji; zapisana lub odrzucona propozycja znika. Komendy zatwierdzania wymagają
interaktywnego terminala. Nie blokują odbioru CSI ani nasłuchu Wi-Fi.

Przykład formatu wyjścia (dane przykładowe, nie wynik próby radiowej):

```text
GOTOWY: przejdź z urządzeniami przez obszar detekcji.
RUCH: sesja 1; zbieram próbki po przejściu.
SESJA 1: NEW_GROUP | wiarygodność: high
Grupa: 02:11:22:33:44:01 + 02:11:22:33:44:02
Zapis wymaga komendy: save 1 | pominięcie: discard 1
save 1
ZAPISANO: <Group ID> | 02:11:22:33:44:01 + 02:11:22:33:44:02
```

## Zasady analizy i konfiguracja

`demo_config.json` ma pola `interface`, `channels`, `channel_dwell_seconds`,
`infrastructure_macs`, `groups_file` i `analysis`. Ścieżka `groups_file` jest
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

## Odbiór, synchronizacja i ograniczenia

Jeden proces hosta czyta port USB, używa istniejącego parsera, parowania i
`MultiDetector`. W trybie karty wątek Wi-Fi przekazuje do niego metadane przez kolejkę. Analiza
używa monotonicznego czasu odbioru na komputerze, więc nie porównuje bezpośrednio
zegarów ESP z zegarem systemowym. Opóźnienia USB i systemu nadal wpływają na
położenie okna. `--input` z demem jest odrzucane: przyspieszony replay samego CSI
nie jest zsynchronizowany z bieżącym ruchem Wi-Fi.

Restart/rejestracja ESP, OFFLINE, brak CSI, kalibracja, niepoprawne pomiary lub
przepełnienie bufora unieważniają aktywne okno. Wznowienie wymaga ponownej ciszy.
Awaria wątku Wi-Fi kończy program z błędem i uruchamia sprzątanie. Niepełna sesja
przy zakończeniu pracy nie jest zapisywana.

W trybie ESP matka odpytuje łapacz do 5 razy/s, po zakończeniu bieżącej wymiany
CSI. Raport zawiera do 12 próbek; łapacz zachowuje najwyżej jedną próbkę na MAC
co 200 ms, kolejkę 64 próbek i pamięć ostatnich 64 nadawców. Przeciążenie jest
sygnalizowane licznikiem strat. Po 1 s bez aktualnego raportu Python unieważnia
sesję; matka usuwa nieodpowiadającego łapacza po 5 s. Zmiana sesji/nonce, luka
numeracji lub wzrost licznika strat również unieważniają okno. Puste raporty
potwierdzają łączność, ale nie obecność ani nieobecność urządzeń.

Wiek próbki (maks. 2 s) jest odejmowany od czasu raportu. Znacznik matki pozwala
wykrywać narastający zaległy odbiór USB (>0,5 s względem najmniejszego dotychczas
opóźnienia). Opóźnienia początkowego nie da się ustalić bez synchronizacji;
czasy nadal są przybliżone, z dodatkowym opóźnieniem radiowym ograniczonym timeoutem
odpytywania. Łapacz odczytuje tylko nagłówki i metadane sterownika, nie zapisuje
ani nie przesyła treści komunikacji. Jego raporty ESP-NOW są aktywną transmisją
między płytkami i mogą wpływać na CSI — trzeba sprawdzić to na stanowisku.

Poniższe szczegóły gniazda i przełączania interfejsu dotyczą **trybu karty Wi-Fi**.
Nasłuch jest pasywny. Z gniazda kopiowane są wyłącznie RadioTap i pierwsze 24 bajty
nagłówka MAC; reszta datagramu zostaje odrzucona. Bez treści komunikacji, SSID,
PCAP i nadawania ramek przez skaner. MAC pochodzi z adresu nadajnika `addr2`,
nie odbiorcy. Filtrowane są ramki kontrolne, Action, beacon/probe response,
AP-origin i WDS oraz znana infrastruktura. Nie jest to pełny klasyfikator ról.
RSSI i kanał pochodzą z RadioTap; brak pola pozostaje brakiem, nie zerem.

Demo przechowuje maksymalnie 256 urządzeń, po 1024 ostatnie próbki na urządzenie,
a kolejka ma limit 4096 wpisów. TTL wynosi długość całego okna plus 5 s.
Przekroczenie limitu urządzeń lub kolejki unieważnia aktywne przejście. Przy bardzo
dużym ruchu limit historii może skrócić obserwowany przebieg; wtedy wymagania
próbek sprzed zdarzenia i rozpiętości czasu mogą dać wynik niejednoznaczny.

Skaner odmawia przełączenia karty połączonej z siecią lub współdzielącej PHY
z innymi interfejsami. Nie zatrzymuje usług sieciowych ani nie zmienia domeny
regulacyjnej. Użyj dedykowanej karty niezarządzanej przez inne procesy w czasie
testu. Po zakończeniu próbuje przywrócić tryb i stan UP/DOWN. Dla istniejącego
monitora przywraca częstotliwość 20 MHz; flagi pozostają pasywne `none`.
SIGKILL, awaria systemu i odłączenie USB mogą uniemożliwić sprzątanie.

**Brak ramki nie oznacza nieobecności urządzenia.** Urządzenia uśpione, na innym
kanale lub w paśmie 5/6 GHz mogą pozostać niewidoczne. Krótkie przejście przy
hoppingu może dostarczyć zbyt mało próbek. Zapewnij zwykłą aktywność sieciową na
urządzeniach testowych; sam skaner nie generuje ruchu. Randomizacja MAC może
zmienić zestaw — program jej nie obchodzi. Wynik dotyczy obserwowanych adresów,
a nie potwierdzonej tożsamości sprzętu lub osoby. W tłumie i przy wielu podobnie
poruszających się urządzeniach wiarygodne przypisanie może nie być możliwe.

## Testy i wyniki etapów

```bash
.venv/bin/python -m unittest discover -s DeviceSensing/tests -v
.venv/bin/python -m unittest discover -s tests -v
```

Testy nie wymagają roota, ESP ani rzeczywistego nasłuchu. Sam import Scapy może
wymagać uruchomienia poza sandboxem blokującym odczyt netlink. Sprawdzono na
Pythonie 3.12.13 / Scapy 2.8.0. Testy hosta obejmują także natywny kod protokołu.

Wynik po dodaniu łapacza ESP: **78/78 testów DeviceSensing i integracji oraz
39/39 testów hosta i protokołu — wszystkie zaliczone.** Obrazy matki, satelity
i łapacza zbudowano w ESP-IDF 6.0 dla `esp32`.

| Zakres | Testy i wynik |
|---|---|
| Skaner, bufor, dotychczasowe CLI i automatyczne wykrywanie | 41 testów |
| RSSI i grupowanie, w tym tło, braki, korekty i >3 kandydatów | 7 testów |
| Sesje: jeden trigger, ponowne uzbrojenie, braki CSI, restart, limity | 6 testów |
| Konfiguracje: jawny zapis, duplikaty, uszkodzony plik | 3 testy |
| Alarmy: wszystkie statusy i niejednoznaczne wzorce | 2 testy |
| Integracja: rzeczywisty parser CSI i detektor, host CLI, USB, zapis, wyłączanie | 10 testów |
| Integracja łapacza: binarny raport → grupa, straty, restart, timeout, USB, brak Scapy | 9 testów |
| Dotychczasowy host, protokół C/Python, replay i wykresy | 30 testów |
| Łapacz C/Python: filtrowanie nagłówków, limity, zgodność bajtów, uszkodzone raporty | 4 testy |
| Wspólne okno: stan ruchu, tabela MAC, brak raportów, TTL, wykluczenia, routing CLI | 5 testów |

Test integracyjny używa binarnych ramek CSI i rzeczywistego `MultiDetector`;
syntetyczne są dane CSI oraz metadane Wi-Fi, bez transmisji radiowej. Sprawdza
wykrycie ruchu, grupę dwóch MAC, odrzucenie stabilnego tła, brak pliku przed
zatwierdzeniem, `save 1` i późniejsze `OK`. Osobny test sprawdza główną funkcję
hosta z zastępczym portem szeregowym i przekazywanie wyników do integracji.

Wykryte problemy rozwiązane w implementacji: powtarzane zdarzenia przy ciągłym
ruchu (ponowne uzbrojenie po ciszy), brak CSI udający gotowość (timeout), próba
łączenia replay CSI z bieżącym Wi-Fi (odrzucana), przepełnienie danych (wynik
niejednoznaczny), rozpoznanie ESP po wcześniejszej propozycji (anulowanie takiej
propozycji), awaria skanera w wątku (błąd dochodzi do hosta).

**Obrazy matki, satelity i łapacza wgrano 2 grudnia 2026 r.; każdy zapis przeszedł
weryfikację sumy kontrolnej.** Nie wykonano jeszcze pełnego testu radiowego zestawu.
Odbiór RSSI, wpływ raportowania na CSI, dobór progów,
ponowne dołączanie po wyłączeniu płytki i powtarzalność grupowania trzeba
sprawdzić na fizycznym stanowisku. Testy syntetyczne i kompilacja nie potwierdzają
jeszcze skuteczności radiowej. Dotychczasowy wariant AR9271 również nie został
zweryfikowany w pełnym teście przejścia.

## Checklista

Zaznaczenie oznacza implementację z testami automatycznymi; fizyczna walidacja
jest oddzielnym punktem. Sesje zostały dostosowane do zaakceptowanego triggera CSI.

### Rozszerzenie — łapacz ESP

- [x] Osobna rola `COLLECTOR`, ID 255, poza kolejką satelitów CSI.
- [x] Pasywne odczytywanie MAC/RSSI, filtr AP/Action/WDS/retransmisji, brak treści.
- [x] Raporty ESP-NOW na żądanie matki i przekazanie przez istniejący port USB.
- [x] Wspólny kanał, ograniczenie liczby próbek, licznik strat i heartbeat.
- [x] Wykluczanie własnego MAC, matki i zarejestrowanych satelitów z grup.
- [x] `--device-source esp`, bez importowania Scapy i sterowania kartą.
- [x] Wspólne okno `--plot`: ruch CSI, parametry, stan łapacza, MAC/RSSI i wynik sesji.
- [x] Testy C/Python, scenariusz ruch → grupa → zatwierdzenie, trzy kompilacje.
- [x] Wgranie obrazów na matkę, satelitę i łapacz oraz weryfikacja zapisu.
- [ ] Fizyczne demo z 1–3 aktywnymi urządzeniami.
- [ ] Pomiar wpływu łapacza na CSI i test powrotu po odłączeniu zasilania.

### Etap 1 — Wi-Fi Scanner

- [x] Wykrywanie karty i Monitor Mode, przywracanie stanu.
- [x] Hopping po dostępnych kanałach 1–13 i konfigurowalny czas pobytu.
- [x] Opcjonalny stały kanał do demo.
- [x] Scapy: MAC nadajnika, RSSI, kanał, timestamp; same nagłówki.
- [x] Automatyczne wykrywanie MAC w kontrolowanym demo.
- [x] Obsługa błędów i zakończenia pracy.

### Etap 2 — Device Buffer

- [x] Metadane w RAM, liczniki i ograniczona historia.
- [x] TTL urządzeń i próbek, także bez nowych ramek.
- [x] Filtrowanie infrastruktury i limity pamięci.

### Etap 3 — RSSI Analysis

- [x] Mediana, minimum, maksimum i zmienność.
- [x] Względna siła sygnału i ocena jakości próbek.
- [x] Konfigurowalne korekty kalibracyjne RSSI.
- [x] Obsługa braków, liczby próbek i rozpiętości czasu.
- [ ] Kalibracja progów i korekt na rzeczywistych urządzeniach.

### Etap 4 — Scan Session / integracja CSI

- [x] Współpraca z istniejącym Pythonem hosta, jeden czytnik USB.
- [x] Wyzwalanie przez ruch, okno przed i po zdarzeniu, konfigurowalne czasy.
- [x] Ponowne uzbrojenie dopiero po ciszy, obsługa restartów i utraty CSI.
- [x] Ręczne uruchomienie/zakończenie procesu oraz wyniki sesji w konsoli.

### Etap 5 — Device Group Engine

- [x] Kojarzenie i wykluczanie kandydatów.
- [x] Uwzględnianie siły sygnału i zgodności zmian w czasie.
- [x] Maksymalnie 3 MAC, ocena wiarygodności i niejednoznaczność.

### Etap 6 — Configuration Engine

- [x] Group ID, zapis i odczyt `groups.json`.
- [x] Jawne zatwierdzanie poleceniem `save NUMER`.
- [x] Porównanie konfiguracji bez automatycznego nadpisywania wzorców.
- [x] Atomowy zapis, blokada i ochrona uszkodzonego pliku.

### Etap 7 — Anomaly Engine

- [x] OK, WARNING, ALERT, NEW_GROUP, INCONCLUSIVE.
- [x] Wynik i przyczyna w konsoli.
- [x] Brak zapisu wyników niejednoznacznych.
- [ ] Próby na sprzęcie: jedno/dwa/trzy urządzenia, tło, zmieniony zestaw,
  brak ramek, powtarzalność oraz zakończenie/przywracanie trybu karty.

## Samodzielny skaner i pliki

Poprzedni tryb nadal można uruchomić poleceniem:

```bash
sudo .venv/bin/python DeviceSensing/main.py --interface wlan2
```

Ten tryb używa `config.json`. Domyślne `"authorized_macs": []` włącza automatyczne
wykrywanie — nie trzeba wpisywać adresów ani podłączać ESP. Konsola pokazuje MAC,
RSSI, kanał, licznik ramek i historię sygnału. Jeśli wpiszesz adresy do tej listy,
zostaną użyte jako opcjonalny filtr. Nadal pomijana jest infrastruktura, a bufor
ma limit 256 urządzeń i usuwa stare dane. `Ctrl+C` kończy nasłuch.

Prezentuje tylko bufor; nie otrzymuje zdarzeń CSI. Demo grupowania uruchamiaj
komendą hosta z początku tego README, z `demo_config.json`.

`scanner.py` i `channel_hopper.py` obsługują kartę; `metadata.py` i
`device_buffer.py` dane RAM; `rssi_analysis.py` i `group_engine.py` analizę;
`scan_session.py` okna ruchu; `configuration_engine.py` zapis wzorców;
`anomaly_engine.py` porównanie; `demo.py` połączenie z hostem i komendy operatora.
`groups.json` powstaje dopiero przy pierwszym zatwierdzeniu.

Techniczne podstawy odbioru: [Scapy](https://scapy.readthedocs.io/en/latest/usage.html)
i [iw](https://wireless.docs.kernel.org/en/latest/en/users/documentation/iw.html).
