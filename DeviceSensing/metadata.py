"""Metadata shared by capture, analysis and hardware-free tests."""
from dataclasses import dataclass
import re


def normalize_mac(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", value):
        raise ValueError("MAC musi mieć format aa:bb:cc:dd:ee:ff.")
    mac = value.lower()
    if int(mac[:2], 16) & 1 or mac == "00:00:00:00:00:00":
        raise ValueError("Wymagany jest indywidualny, niezerowy adres MAC.")
    return mac


@dataclass(frozen=True)
class Observation:
    mac: str
    rssi: int | None
    channel: int | None
    timestamp: float
