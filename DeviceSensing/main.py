#!/usr/bin/env python3
"""CLI for DeviceSensing stages 1–2. Run until Ctrl+C or SIGTERM."""

import argparse
import json
import math
from pathlib import Path
import signal
import sys
from threading import Event
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def load_config(path):
    with path.open(encoding="utf-8") as source:
        config = json.load(source)
    if not isinstance(config, dict):
        raise ValueError("Konfiguracja musi być obiektem JSON.")
    expected = {"interface", "authorized_macs", "infrastructure_macs", "channel_dwell_seconds",
                "device_ttl_seconds", "rssi_history_size"}
    if set(config) != expected:
        raise ValueError("Wymagane klucze konfiguracji: " + ", ".join(sorted(expected)))
    interface = config["interface"]
    if interface is not None and (not isinstance(interface, str) or not interface or interface.startswith("-")):
        raise ValueError("interface musi być nazwą interfejsu lub null.")
    for key in ("authorized_macs", "infrastructure_macs"):
        if not isinstance(config[key], list):
            raise ValueError(f"{key} musi być listą adresów MAC.")
    for key in ("channel_dwell_seconds", "device_ttl_seconds"):
        value = config[key]
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{key} musi być dodatnią, skończoną liczbą.")
    if config["channel_dwell_seconds"] < 0.1:
        raise ValueError("channel_dwell_seconds musi wynosić co najmniej 0.1 s.")
    if type(config["rssi_history_size"]) is not int or config["rssi_history_size"] < 1:
        raise ValueError("rssi_history_size musi być dodatnią liczbą całkowitą.")
    return config


def show_buffer(buffer):
    rows = buffer.snapshot()
    print("\nMAC                RSSI dBm  Kanał  Ramki  Timestamp UNIX  Historia RSSI", flush=True)
    if not rows:
        print("Brak aktualnych próbek. Nie oznacza to nieobecności urządzeń.", flush=True)
    for row in rows:
        rssi = "?" if row.rssi is None else str(row.rssi)
        channel = "?" if row.channel is None else str(row.channel)
        history = ",".join("?" if sample.rssi is None else str(sample.rssi) for sample in row.history)
        print(f"{row.mac}  {rssi:>8}  {channel:>5}  {row.frame_count:>5}  "
              f"{row.timestamp:.3f}  [{history}]", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Pasywne wykrywanie MAC i RSSI przez kartę Wi-Fi, bez ESP.")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.json"))
    parser.add_argument("--interface", help="Nazwa dedykowanej karty; nadpisuje config.json")
    parser.add_argument("--list-interfaces", action="store_true", help="Odczytaj interfejsy i zakończ")
    args = parser.parse_args(argv)
    # Keep --help usable even before dependencies have been installed.
    try:
        from scapy.error import Scapy_Exception
        from DeviceSensing.device_buffer import DeviceBuffer
        from DeviceSensing.scanner import MetadataExtractor, ScannerError, WifiScanner, detect_interfaces, select_interface
    except ImportError:
        print("Błąd: zainstaluj zależności z DeviceSensing/requirements.txt.", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Błąd inicjalizacji Scapy: {exc}", file=sys.stderr)
        return 1

    stop = Event()
    handlers = {}
    try:
        if args.list_interfaces:
            for interface in detect_interfaces():
                print(f"{interface.name}\t{interface.phy}\t{interface.driver}\t{interface.mode}")
            return 0
        config = load_config(args.config)
        discover = not config["authorized_macs"]
        extractor = MetadataExtractor(config["authorized_macs"], config["infrastructure_macs"], discover=discover)
        buffer = DeviceBuffer(config["authorized_macs"], config["infrastructure_macs"],
                              config["device_ttl_seconds"], config["rssi_history_size"], discover=discover)
        interfaces = detect_interfaces()
        interface = select_interface(interfaces, args.interface or config["interface"])
        for sig in (signal.SIGINT, signal.SIGTERM):
            handlers[sig] = signal.signal(sig, lambda *_: stop.set())
        next_display = 0.0

        def tick():
            nonlocal next_display
            buffer.prune()
            now = time.monotonic()
            if now >= next_display:
                show_buffer(buffer)
                next_display = now + 1

        print(f"Nasłuch: {interface.name} ({interface.driver}). Ctrl+C kończy i przywraca stan karty.", flush=True)
        print("Automatyczne wykrywanie MAC." if discover else "Filtrowanie według authorized_macs.", flush=True)
        WifiScanner(interface, extractor, config["channel_dwell_seconds"]).scan(
            interfaces, stop, buffer.add, tick
        )
        show_buffer(buffer)
        print("Nasłuch zakończony. Stan karty przywrócony.")
        return 0
    except (OSError, ValueError, ScannerError, Scapy_Exception) as exc:
        print(f"Błąd: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    finally:
        for sig, previous in handlers.items():
            signal.signal(sig, previous)


if __name__ == "__main__":
    raise SystemExit(main())
