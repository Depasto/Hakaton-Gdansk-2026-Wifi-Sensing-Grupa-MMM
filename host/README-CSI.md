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
