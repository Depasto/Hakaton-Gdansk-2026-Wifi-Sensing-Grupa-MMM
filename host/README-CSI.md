# Same CSI: terminal i wykres

Skrypty korzystają z obecnego firmware v1/v2 i parsera ramek z kontrolą CRC.
Nie uruchamiają detektora ruchu ani kalibracji. Komendy poniżej wykonuj z głównego
katalogu projektu, korzystając z istniejącego środowiska `.venv`.

## Surowe dane w terminalu

```bash
.venv/bin/python host/raw_csi.py --port /dev/ttyUSB0
```

Na stdout trafia wyłącznie CSI: jedna ramka na linię JSON, z ID satelity,
kierunkiem (`tx_id` → `rx_id`), seq, czasem, RSSI i tablicą `csi_imag_real`.
Statusy urządzeń są pomijane. Podsumowanie po zakończeniu trafia na stderr.
Zapis do pliku: dopisz `> csi.jsonl` (nadpisuje wskazany plik).

Jeżeli chcesz dosłownie tylko liczby, wybierz satelitę i kierunek, żeby rozróżnienie
ramek nie wymagało metadanych:

```bash
.venv/bin/python host/raw_csi.py --port /dev/ttyUSB0 \
  --satellite 2 --direction to-mother --values-only
```

Tablica zawiera oryginalne wartości int8 w kolejności `imaginary, real`.
Przy typowych 128 bajtach CSI daje to 64 wartości zespolone. Jeśli
`first_word_invalid=true`, pierwsze cztery bajty są nieważne. Surowy eksport je
zachowuje; tryb `--values-only` usuwa metadane, w tym ten znacznik.

## Wykres CSI na żywo

Zamknij poprzedni odbiornik (`Ctrl+C`), a następnie uruchom:

```bash
.venv/bin/python host/plot_csi.py --port /dev/ttyUSB0
```

Osobny panel pokazuje każdego satelitę, a dwie linie kierunki matka → satelita
i satelita → matka. Domyślnie oś Y to **amplituda CSI**, obliczana jako
`sqrt(real² + imaginary²)`, w jednostkach surowych, bez normalizacji i wygładzania.
Oś X to indeks wartości zespolonej w buforze (zwykle 0–63), w kolejności firmware;
nie jest to oś czasu ani numer częstotliwości w MHz. Pokazywane są także pozycje
DC/pasm ochronnych; pierwsze dwie wartości nieważnego słowa są pomijane jako NaN.

Legenda podaje seq i wiek ostatniego odbioru dla każdego kierunku. Wiek dotyczy
odbioru na komputerze, nie zsynchronizowanych zegarów ESP. Zatrzymanie nowych
pomiarów nie zeruje krzywej: rośnie jej wiek. Restart sesji matki czyści stare
kierunki w panelu. Wyświetlanych jest maksymalnie 16 ostatnio aktywnych łączy.

Inne reprezentacje:

```bash
.venv/bin/python host/plot_csi.py --port /dev/ttyUSB0 --component real
.venv/bin/python host/plot_csi.py --port /dev/ttyUSB0 --component imag
.venv/bin/python host/plot_csi.py --port /dev/ttyUSB0 --component phase
```

Faza to surowe `atan2(imaginary, real)` w zakresie od −π do π; bez rozwijania fazy
i korekcji błędów zegarów. Nie stanowi skalibrowanego pomiaru odległości.
Opcje `--satellite ID` i `--direction both|to-satellite|to-mother` działają w obu
skryptach. Zamknięcie okna albo `Ctrl+C` kończy odbiór.

Odczyt portu działa w osobnym wątku. Wykres odświeża się najwyżej około 10 razy/s
i wybiera najnowszy pomiar każdego kierunku. Nie pokazuje każdej ramki ani historii
w czasie i nie służy do liczenia strat. Po zakończeniu pliku/limitu pozostaje ostatni
wykres z oznaczeniem „odbiór zakończony”. Do eksportu wszystkich odebranych CSI użyj
`raw_csi.py`. Na jednym porcie uruchamiaj tylko jeden odbiornik naraz.

## Istniejące nagrania BIN i obraz PNG

```bash
.venv/bin/python host/raw_csi.py --input host/sesja.bin --frames 4
.venv/bin/python host/plot_csi.py --input host/sesja.bin
.venv/bin/python host/plot_csi.py --input host/sesja.bin --save /tmp/csi.png
```

Plik jest odczytywany bez odtwarzania oryginalnych odstępów czasowych; wykres pokazuje
ostatnie CSI. `--frames N` ogranicza liczbę wybranych ramek, nie par. `--save`
zapisuje ostatni wykres i kończy program; dla portu wymaga limitu `--frames N`.
Zapis PNG nadpisuje wskazany plik. Dostępne zależności są w `host/requirements.txt`.

## Raport ruchu z nagrania CSV

Nagranie zapisane przez `python -m wifi_sensing --port ... --csv nagranie.csv` można
obejrzeć offline jedną komendą:

```bash
.venv/bin/python host/plot_csv.py recordings/nagranie.csv
.venv/bin/python host/plot_csv.py recordings/nagranie.csv --save raport.png
```

CSV jest odtwarzany przez ten sam `PairAssembler` i `MultiDetector` co program na żywo,
więc werdykt „ruch / spokój” jest taki sam, jaki pokazałby `wifi_sensing`. Raport ma:
baner z werdyktem, pasek stanu w czasie (kalibracja, spokój, ruch), wynik detektora
z progiem dla obu kierunków, mapę cieplną amplitudy podnośnych oraz RSSI. Na stdout
trafia lista epizodów ruchu w sekundach. Opcje `--window`, `--calibration`,
`--multiplier` działają jak w CLI; `--satellite ID` wybiera jedno łącze.
Pierwsze ~6 s nagrania to kalibracja, więc w tym czasie trzeba stać nieruchomo.

### Automatycznie przy każdym nagraniu

Odbiór z portu sam zapisuje CSV i po zakończeniu (`Ctrl+C` albo zamknięcie okna `--plot`)
tworzy raport PNG obok niego:

```bash
cd host
python -m wifi_sensing --port COM7 --plot
# -> recordings/csi-2026-12-01-23h12.csv oraz recordings/csi-2026-12-01-23h12.png (data i godzina startu)
```

Okno `--plot` pokazuje na górze duży napis RUCH / BRAK RUCHU / KALIBRACJA, a tło panelu każdego
satelity ma ten sam kolor. Gdy dwa nagrania zaczną się w tej samej minucie, drugie dostaje końcówkę `-2`.
`--csv plik.csv` wybiera własną nazwę, `--no-csv` wyłącza zapis, `--no-report` pomija raport.
Przy odtwarzaniu `--input` CSV powstaje tylko po podaniu `--csv`.

### Filtr mediany kroczącej

Detektor po normalizacji amplitud (podział przez medianę podnośnych) przepuszcza każdą
podnośną przez przyczynowy filtr mediany kroczącej z ostatnich N pomiarów, osobno dla
każdego satelity i kierunku. Działa na żywo i w `plot_csv.py`, więc raporty zgadzają się
z odbiorem. Usuwa pojedyncze skoki pakietów, zanim liczona jest wariancja w oknie.
Domyślnie `--median 5` (ok. 0,25 s przy 20 wymianach/s); `--median 1` wyłącza filtr.

```bash
python -m wifi_sensing --port COM7 --plot --median 7
```

### Opóźnienie okna na żywo

Detektor reaguje w ok. 0–0,1 s na start ruchu i ok. 1 s na jego koniec (okno 20 pomiarów).
Okno `--plot` odświeża się najwyżej 5 razy/s, ale dane liczy dla każdej pary, więc odczyt
z portu nie zostaje w tyle. W prawym górnym rogu widać „zaległość odczytu”; czerwona
(> 1 s) oznacza, że komputer nie nadąża. Szybsze wyjście ze stanu ruchu: `--window 8`
(ok. 0,4 s, kosztem kilku krótkich fałszywych alarmów).

### Jeden wynik niezależnie od liczby satelitów

Okno `--plot` i raport `plot_csv.py` pokazują jeden stan i jeden „poziom ruchu” (wynik/próg,
powyżej 1 = ruch), bez podziału na satelity. Każdy kierunek każdego łącza ma własną kalibrację;
oba kierunki łącza są uśredniane (średnia geometryczna), a z łączy brane jest maksimum
(`host/wifi_sensing/fusion.py`). Drugi satelita zwiększa więc pokrycie pomieszczenia i nie
rozmywa ruchu widzianego przez pierwszy. Łącze, które nie odzywa się przez 1,5 s, wypada
z wyniku; nowe łącze dołącza po swojej kalibracji, nie przełączając stanu na KALIBRACJA.
