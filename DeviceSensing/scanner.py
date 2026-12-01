"""Linux monitor mode management and extraction of authorised Wi-Fi metadata."""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import socket
import struct
import subprocess
import time

from scapy.all import Dot11, RadioTap, sniff
from scapy.arch.linux import L2ListenSocket

from .channel_hopper import ChannelHopper, available_channels
from .metadata import Observation, normalize_mac


class ScannerError(RuntimeError):
    pass


class HeaderOnlySocket(L2ListenSocket):
    """Copy only RadioTap and the 24-byte MAC header from the kernel socket.

    Packet sockets discard the remaining datagram bytes on the consuming read.
    Peeking is safe here: the scanner is the socket's sole reader.
    """

    def recv(self, x=65535, **kwargs):
        prefix = self.ins.recv(4, socket.MSG_PEEK)
        if len(prefix) != 4 or prefix[0] != 0:
            self.ins.recv(4)
            return None
        header_length = int.from_bytes(prefix[2:4], "little")
        if not 8 <= header_length <= 4096:
            self.ins.recv(4)
            return None
        _, raw, timestamp = self.recv_raw(header_length + 24)
        if raw is None or len(raw) < header_length + 24:
            return None
        frame_control = raw[header_length:header_length + 2]
        frame_type = (frame_control[0] >> 2) & 3
        if frame_control[0] & 3 or frame_type not in (0, 2):
            return None
        if frame_type == 2 and frame_control[1] & 3 == 3:
            return None  # WDS requires addr4 and is outside this scanner's scope.
        try:
            # Parse separately: the original FCS trailer was deliberately not read.
            packet = RadioTap(raw[:header_length]) / Dot11(raw[header_length:header_length + 24])
            packet.time = timestamp if timestamp is not None else time.time()
            return packet
        except (ValueError, IndexError, TypeError, struct.error):
            return None


def command(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ScannerError(f"Nie można wykonać {args[0]}: {exc}") from exc
    if result.returncode:
        raise ScannerError(f"{' '.join(args)}: {result.stderr.strip() or 'błąd polecenia'}")
    return result.stdout


@dataclass(frozen=True)
class Interface:
    name: str
    phy: str
    mode: str
    driver: str


def detect_interfaces(run=command, sys_net=Path("/sys/class/net")):
    interfaces = []
    phy = None
    for block in re.split(r"(?=^phy#|^\s*Interface )", run("iw", "dev"), flags=re.MULTILINE):
        match = re.search(r"^phy#(\d+)", block)
        if match:
            phy = "phy" + match[1]
        name = re.search(r"^\s*Interface (\S+)", block)
        mode = re.search(r"^\s*type (\S+)", block, re.MULTILINE)
        if name and mode and phy:
            driver_path = sys_net / name[1] / "device/driver"
            driver = driver_path.resolve().name if driver_path.is_symlink() else "unknown"
            interfaces.append(Interface(name[1], phy, mode[1], driver))
    return interfaces


def select_interface(interfaces, requested=None):
    candidates = [i for i in interfaces if i.name == requested] if requested else [
        i for i in interfaces if i.driver == "ath9k_htc"
    ]
    if len(candidates) != 1:
        raise ScannerError("Nie znaleziono jednej właściwej karty. Użyj --list-interfaces i --interface.")
    return candidates[0]


@contextmanager
def monitor_mode(interface, interfaces, run=command):
    """Restore mode/link state even after failed setup. Never disconnect a station."""
    if interface.mode not in ("managed", "monitor"):
        raise ScannerError("Obsługiwane tryby początkowe: managed lub monitor.")
    if sum(i.phy == interface.phy for i in interfaces) != 1:
        raise ScannerError("Inne interfejsy używają tego samego PHY; channel hopping jest niedozwolony.")
    if interface.mode == "managed" and run("iw", "dev", interface.name, "link").strip() != "Not connected.":
        raise ScannerError("Karta jest połączona z siecią. Wybierz dedykowaną, niepołączoną kartę.")
    info = run("iw", "dev", interface.name, "info")
    frequency = re.search(r"channel \d+ \((\d+) MHz\), width: (\d+) MHz", info)
    if interface.mode == "monitor" and (not frequency or frequency[2] != "20"):
        raise ScannerError("Istniejący monitor musi mieć ustawiony kanał o szerokości 20 MHz.")
    link = json.loads(run("ip", "-j", "link", "show", "dev", interface.name))[0]
    was_up = "UP" in link["flags"]
    try:
        run("ip", "link", "set", "dev", interface.name, "down")
        if interface.mode != "monitor":
            run("iw", "dev", interface.name, "set", "type", "monitor")
        # Explicitly omit the active-monitor flag (which would ACK frames).
        run("iw", "dev", interface.name, "set", "monitor", "none")
        run("ip", "link", "set", "dev", interface.name, "up")
        yield
    finally:
        actions = []
        if interface.mode != "monitor":
            actions.extend([
                ("ip", "link", "set", "dev", interface.name, "down"),
                ("iw", "dev", interface.name, "set", "type", interface.mode),
            ])
        elif frequency:
            actions.append(("iw", "dev", interface.name, "set", "freq", frequency[1], "HT20"))
        actions.append(("ip", "link", "set", "dev", interface.name, "up" if was_up else "down"))
        errors = []
        for action in actions:
            try:
                run(*action)
            except ScannerError as exc:
                errors.append(str(exc))
        if errors:
            raise ScannerError("Nie udało się przywrócić karty: " + "; ".join(errors))


class MetadataExtractor:
    def __init__(self, authorized_macs, infrastructure_macs=(), discover=False):
        self.discover = discover
        self.authorized = {normalize_mac(m) for m in authorized_macs}
        self.infrastructure = {normalize_mac(m) for m in infrastructure_macs}
        if not self.authorized and not discover:
            raise ValueError("Uzupełnij authorized_macs adresami urządzeń testowych.")
        if self.authorized & self.infrastructure:
            raise ValueError("Adres nie może być jednocześnie testowy i infrastrukturalny.")

    def extract(self, packet):
        """Read only RadioTap/802.11 headers; never inspect a communication payload."""
        try:
            dot11 = packet.getlayer(Dot11)
            if dot11 is None or dot11.proto != 0 or dot11.type not in (0, 2):
                return None  # ACK/CTS and other control frames are deliberately omitted.
            mac = normalize_mac(dot11.addr2)  # actual transmitter, never receiver/addr3
            if (not self.discover and mac not in self.authorized) or mac in self.infrastructure:
                return None
            ds = int(dot11.FCfield) & 3
            # Action frames include ESP-NOW. Their contents are never inspected.
            if (dot11.type == 0 and (dot11.subtype in (5, 8, 13, 14) or dot11.addr2 == dot11.addr3)) or (
                dot11.type == 2 and (ds in (2, 3) or (ds == 0 and dot11.addr2 == dot11.addr3))
            ):
                return None  # AP beacon/probe response, AP-origin data, WDS
            radiotap = packet.getlayer(RadioTap)
            rssi = channel = None
            if radiotap is not None:
                if int(radiotap.Flags or 0) & 0x40:
                    return None  # bad FCS
                value = radiotap.dBm_AntSignal
                if value is not None and -127 <= int(value) <= 0:
                    rssi = int(value)
                frequency = radiotap.ChannelFrequency
                if frequency is not None and 2412 <= frequency <= 2472 and (frequency - 2407) % 5 == 0:
                    channel = (frequency - 2407) // 5
            timestamp = float(packet.time)
            if not math.isfinite(timestamp):
                return None
            return Observation(mac, rssi, channel, timestamp)
        except (AttributeError, TypeError, ValueError, OverflowError):
            return None


class WifiScanner:
    def __init__(self, interface, extractor, dwell_seconds=0.5, run=command, channels=None):
        self.interface = interface
        self.extractor = extractor
        self.dwell_seconds = dwell_seconds
        self.command = run
        self.channels = channels

    def scan(self, interfaces, stop, on_observation, tick=lambda: None):
        channels = available_channels(self.command("iw", "phy", self.interface.phy, "info"))
        if self.channels is not None:
            if not set(self.channels) <= set(channels):
                raise ScannerError("Wybrane kanały nie są dostępne na karcie.")
            channels = self.channels
        if not channels:
            raise ScannerError("Brak dostępnych kanałów 1–13 na wybranej karcie.")
        hopper = ChannelHopper(self.interface.name, channels, self.dwell_seconds, self.command)

        def receive(packet):
            observation = self.extractor.extract(packet)
            if observation is not None:
                on_observation(observation)

        def listen(channel, deadline):
            # A fresh socket after tuning avoids frames queued on the previous channel.
            # Channel metadata always comes from RadioTap, never from a hopping guess.
            with HeaderOnlySocket(iface=self.interface.name, promisc=False) as socket:
                while not stop.is_set():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    sniff(opened_socket=socket, store=False, prn=receive,
                          timeout=min(remaining, 0.2), stop_filter=lambda _: stop.is_set(),
                          chainCC=True)
                    if socket.closed:
                        raise ScannerError("Gniazdo nasłuchu zostało zamknięte; sprawdź kartę USB.")
                    tick()

        with monitor_mode(self.interface, interfaces, self.command):
            if len(channels) == 1:
                # On a fixed demo channel keep the receive socket open continuously.
                self.command("iw", "dev", self.interface.name, "set", "channel", str(channels[0]), "HT20")
                listen(channels[0], float("inf"))
            else:
                hopper.run(stop, listen, tick)
