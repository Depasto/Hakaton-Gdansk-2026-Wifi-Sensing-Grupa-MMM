# Monitor Mode — szybki test bez ESP

Polecenia wykonuj pojedynczo. Jeśli wystąpi błąd, zatrzymaj się.
Używaj dedykowanej karty `wlan2`, która nie zapewnia połączenia z internetem.

## 1. Projekt i karta

```bash
cd ~/Work/Studia/Hakaton-Gdansk-2026-Wifi-Sensing-Grupa-MMM
iw dev
```

Jeśli karta ma inną nazwę, zastąp nią `wlan2` poniżej.

## 2. Włącz Monitor Mode

```bash
sudo ip link set dev wlan2 down
sudo iw dev wlan2 set type monitor
sudo ip link set dev wlan2 up
sudo iw dev wlan2 set channel 6 HT20
iw dev wlan2 info
```

Oczekiwane: `type monitor` i kanał 6.

## 3. Uruchom skaner

W `DeviceSensing/config.json` zostaw `"authorized_macs": []`.

```bash
sudo .venv/bin/python DeviceSensing/main.py --interface wlan2
```

Skaner pokazuje MAC, RSSI i kanały, przełączając się między kanałami 1–13.
Na swoim telefonie używającym Wi-Fi 2,4 GHz otwórz stronę i obserwuj wyniki.

## 4. Zakończ i wyjdź z Monitor Mode

Naciśnij **Ctrl+C**, poczekaj na zakończenie programu, następnie wykonaj:

```bash
sudo ip link set dev wlan2 down
sudo iw dev wlan2 set type managed
iw dev wlan2 info
```

Oczekiwane: `type managed`. Karta pozostaje wyłączona.
Jeśli chcesz ją ponownie włączyć:

```bash
sudo ip link set dev wlan2 up
```
