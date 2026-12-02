"""Optional integration used by host.wifi_sensing; USB has exactly one owner."""
from collections import OrderedDict
from contextlib import AbstractContextManager
from dataclasses import fields
import json
import math
from pathlib import Path
from queue import Empty, Full, Queue
import select
import signal
import sys
from threading import Event, Thread
import time

from .anomaly_engine import compare_group
from .configuration_engine import GroupStore
from .metadata import Observation, normalize_mac
from .scan_session import SessionEngine, SessionSettings


def load_config(path):
    path = Path(path).resolve()
    config = json.loads(path.read_text(encoding="utf-8"))
    required = {"interface", "channels", "channel_dwell_seconds", "infrastructure_macs", "groups_file", "analysis"}
    if not isinstance(config, dict) or set(config) != required:
        raise ValueError("Konfiguracja demo wymaga pól: " + ", ".join(sorted(required)))
    if config["interface"] is not None and (not isinstance(config["interface"], str) or not config["interface"] or config["interface"].startswith("-")):
        raise ValueError("interface musi być nazwą karty lub null.")
    channels = config["channels"]
    if channels is not None and (not isinstance(channels, list) or not channels or
                                 any(type(c) is not int or not 1 <= c <= 13 for c in channels)):
        raise ValueError("channels musi być null lub niepustą listą kanałów 1–13.")
    dwell = config["channel_dwell_seconds"]
    if type(dwell) not in (int, float) or not math.isfinite(dwell) or dwell < 0.1:
        raise ValueError("channel_dwell_seconds musi wynosić co najmniej 0.1 s.")
    if not isinstance(config["infrastructure_macs"], list):
        raise ValueError("infrastructure_macs musi być listą MAC.")
    config["infrastructure_macs"] = [normalize_mac(mac) for mac in config["infrastructure_macs"]]
    if not isinstance(config["groups_file"], str) or not config["groups_file"]:
        raise ValueError("groups_file musi być niepustą ścieżką.")
    config["groups_file"] = (path.parent / config["groups_file"]).resolve()
    if config["groups_file"] == path:
        raise ValueError("Plik grup musi być inny niż konfiguracja demo.")
    analysis = config["analysis"]
    if not isinstance(analysis, dict) or set(analysis) - {f.name for f in fields(SessionSettings)}:
        raise ValueError("Nieznane pola analysis; sprawdź README DeviceSensing.")
    config["analysis"] = SessionSettings(**analysis)
    return config


class DemoRuntime(AbstractContextManager):
    def __init__(self, path, satellite, output=print, input_stream=None, clock=time.monotonic, source="wifi"):
        if source not in ("wifi", "esp"):
            raise ValueError("Nieznane źródło MAC/RSSI.")
        self.source = source
        self.collector_key = None
        self.collector_sequence = None
        self.collector_drops = None
        self.collector_last = None
        self.collector_timestamp = None
        self.collector_clock_offset = None
        self.config_path = Path(path).resolve()
        self.config = load_config(path)
        self.satellite, self.output, self.clock = satellite, output, clock
        self.input = sys.stdin if input_stream is None else input_stream
        self.store = GroupStore(self.config["groups_file"])
        self.store.load()  # Fail before touching hardware if an existing file is corrupt.
        self.stop = Event()
        self.observations = Queue(maxsize=4096)
        self.overflow = Event()
        self.failure = None
        self.thread = None
        self.handlers = {}
        self.pending = OrderedDict()
        self.last_state = None
        self.registration = None
        self.engine = SessionEngine(self.config["analysis"], self._event,
                                    self.config["infrastructure_macs"], clock)

    def _event(self, event, session, result):
        if event == "ready":
            self.output("GOTOWY: przejdź z urządzeniami przez obszar detekcji.")
        elif event == "unavailable":
            self.output("NIEGOTOWY: " + result.reason)
        elif event == "motion":
            self.output(f"RUCH: sesja {session}; zbieram próbki po przejściu.")
        elif event == "result":
            comparison = compare_group(result, self.store.load())
            self.output(f"SESJA {session}: {comparison.status} | wiarygodność: {result.confidence}")
            self.output(comparison.reason)
            if comparison.group_id:
                self.output(f"Wzorzec: {comparison.group_id}")
            if result.macs:
                self.output("Grupa: " + " + ".join(result.macs))
            for candidate in result.candidates:
                self.output(f"  {candidate['mac']} RSSI={candidate['median']} dBm, "
                            f"próbki={candidate['samples']}, zmiana={candidate['change_db']} dB: {candidate['reason']}")
            if result.macs and comparison.status not in ("OK", "INCONCLUSIVE"):
                self.pending[session] = result.macs
                while len(self.pending) > 10:
                    self.pending.popitem(last=False)
                self.output(f"Zapis wymaga komendy: save {session} | pominięcie: discard {session}")

    def command(self, line):
        parts = line.strip().split()
        if not parts:
            return
        try:
            if parts == ["quit"]:
                self.stop.set()
            elif parts == ["groups"]:
                groups = self.store.load()
                self.output("Zapisane grupy: " + str(len(groups)))
                for group in groups:
                    self.output(group["id"] + ": " + " + ".join(group["macs"]))
            elif len(parts) == 2 and parts[0] in ("save", "discard"):
                session = int(parts[1])
                if session not in self.pending:
                    raise ValueError("Nie ma takiej oczekującej propozycji.")
                if parts[0] == "save":
                    group = self.store.approve(self.pending[session])
                    self.output(f"ZAPISANO: {group['id']} | " + " + ".join(group["macs"]))
                else:
                    self.output(f"Pominięto sesję {session}.")
                del self.pending[session]
            else:
                raise ValueError("Komendy: save NUMER, discard NUMER, groups, quit.")
        except (ValueError, OSError) as exc:
            self.output(f"Błąd komendy: {exc}")

    def __enter__(self):
        if self.source == "esp":
            for sig in (signal.SIGINT, signal.SIGTERM):
                self.handlers[sig] = signal.signal(sig, lambda *_: self.stop.set())
            self.output(f"DEMO: łapacz ESP → matka → USB; satelita {self.satellite}.")
            self.output("Czekam na raporty łapacza i kalibrację CSI. Komendy: save NUMER, discard NUMER, groups, quit.")
            return self
        from .scanner import MetadataExtractor, WifiScanner, detect_interfaces, select_interface
        interfaces = detect_interfaces()
        interface = select_interface(interfaces, self.config["interface"])
        extractor = MetadataExtractor([], self.config["infrastructure_macs"], discover=True)
        scanner = WifiScanner(interface, extractor, self.config["channel_dwell_seconds"], channels=self.config["channels"])

        def receive(observation):
            try:
                self.observations.put_nowait((self.clock(), observation))
            except Full:
                self.overflow.set()

        def scan():
            try:
                scanner.scan(interfaces, self.stop, receive)
            except Exception as exc:
                self.failure = exc
                self.stop.set()

        try:
            for sig in (signal.SIGINT, signal.SIGTERM):
                self.handlers[sig] = signal.signal(sig, lambda *_: self.stop.set())
            self.thread = Thread(target=scan, name="wifi-metadata")
            self.thread.start()
        except BaseException:
            self.__exit__(*sys.exc_info())
            raise
        self.output(f"DEMO: {interface.name}; satelita {self.satellite}; automatyczne wykrywanie MAC.")
        self.output("Czekam na kalibrację i stabilną ciszę. Komendy: save NUMER, discard NUMER, groups, quit.")
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.stop.set()
        try:
            if self.thread is not None and self.thread.ident is not None:
                self.thread.join(timeout=30)
                if self.thread.is_alive():
                    raise RuntimeError("Wątek skanera nie zakończył pracy; sprawdź stan karty.")
            self.engine.invalidate("Program zakończono przed końcem sesji.")
            if self.failure is not None:
                raise RuntimeError(f"Skaner Wi-Fi: {self.failure}") from self.failure
        finally:
            for sig, previous in self.handlers.items():
                signal.signal(sig, previous)
            self.handlers.clear()
        return False

    def tick(self):
        if self.failure is not None:
            raise RuntimeError(f"Skaner Wi-Fi: {self.failure}") from self.failure
        if self.overflow.is_set():
            self.overflow.clear()
            self.engine.invalidate("Przepełnienie kolejki Wi-Fi; okno pomiarowe niekompletne.")
        for _ in range(4096):
            try:
                received_at, observation = self.observations.get_nowait()
            except Empty:
                break
            self.engine.observe(observation, received_at)
        if self.source == "esp" and (self.collector_last is None or self.clock() - self.collector_last > 1):
            self.engine.invalidate("Brak aktualnych raportów łapacza ESP.")
            self.collector_last = None
        self.engine.tick()
        # Terminal commands do not block CSI reception or the scanner thread.
        if self.input.isatty() and select.select([self.input], [], [], 0)[0]:
            self.command(self.input.readline())

    def detection(self, pair, results):
        frame = pair[0]
        if frame.satellite_id != self.satellite:
            return
        self.tick()
        states = tuple(result.state for result in results)
        if states != self.last_state:
            self.output("CSI: " + " / ".join(states))
            self.last_state = states
        if self.source == "esp":
            if self.collector_last is None:
                return
            if self.collector_key[:2] != frame.link_key[:2]:
                self.engine.invalidate("CSI i łapacz pochodzą z różnych sesji matki.")
                return
        self.engine.detection(frame.link_key, frame.timestamp_us, states)

    def status(self, frame):
        from host.wifi_sensing.protocol import OFFLINE
        # Status frames carry ESP MACs; use them only to exclude infrastructure.
        if len(frame.csi_data) == 6:
            try:
                mac = normalize_mac(frame.csi_data.hex(":"))
            except ValueError:
                self.output("Status ESP zawiera niepoprawny MAC; pomijam adres.")
            else:
                self.engine.buffer.exclude(mac)
                for session, macs in list(self.pending.items()):
                    if mac in macs:
                        del self.pending[session]
                        self.output(f"Anulowano propozycję {session}: adres rozpoznany jako infrastruktura ESP.")
        if frame.tx_id == self.satellite:
            registration = frame.link_key, frame.seq_id
            if frame.frame_type == OFFLINE or (self.registration is not None and registration != self.registration):
                self.engine.invalidate("Satelita offline lub zmieniła się jego rejestracja.")
            self.registration = registration

    def collector_status(self, frame):
        from host.wifi_sensing.protocol import COLLECT_OFFLINE
        self.status(frame)  # Exclude this ESP MAC from candidate groups.
        if self.source == "esp" and frame.frame_type == COLLECT_OFFLINE:
            self.engine.invalidate("Łapacz ESP offline lub uruchomiony ponownie.")
            self.collector_last = None

    def collector_report(self, frame):
        if self.source != "esp":
            return
        from host.wifi_sensing.protocol import collector_records
        records = collector_records(frame)
        now = self.clock()
        boot = int.from_bytes(frame.csi_data[:4], "little")
        dropped = int.from_bytes(frame.csi_data[4:8], "little")
        key = frame.system_id, frame.session_id, boot
        changed = key != self.collector_key
        if not changed and self.collector_sequence is not None and frame.seq_id <= self.collector_sequence:
            return  # Duplicate or reordered reports cannot prolong liveness.
        gap = (not changed and self.collector_sequence is not None and
               frame.seq_id != self.collector_sequence + 1)
        lost = self.collector_drops is not None and dropped != self.collector_drops
        paused = self.collector_last is None or now - self.collector_last > 1
        if changed or gap or lost or paused:
            self.engine.invalidate("Restart, przerwa lub utrata próbek łapacza; zbieram nowe okno.")
        if changed:
            self.collector_clock_offset = None
            self.collector_timestamp = None
            self.output("ŁAPACZ: odbieram MAC/RSSI przez USB matki.")
        self.collector_key, self.collector_sequence, self.collector_drops = key, frame.seq_id, dropped
        # Mother stamps reports with its monotonic clock. Minimum observed
        # host-minus-mother offset exposes a growing serial backlog, without
        # assuming that either board's boot clock equals the host's clock.
        stamp = frame.timestamp_us / 1e6
        offset = now - stamp
        if self.collector_clock_offset is None:
            self.collector_clock_offset = offset
        self.collector_clock_offset = min(self.collector_clock_offset, offset)
        delay = offset - self.collector_clock_offset
        stale = self.collector_timestamp is not None and frame.timestamp_us <= self.collector_timestamp
        self.collector_timestamp = frame.timestamp_us
        if stale or delay > 0.5:
            self.engine.invalidate("Opóźniony lub nieuporządkowany raport łapacza.")
            self.collector_last = None
            return
        self.collector_last = now
        # Samples from a damaged window must not seed the next one.
        if gap or lost:
            return
        for record in sorted(records, key=lambda r: -r["age_ms"]):
            measured_at = now - delay - record["age_ms"] / 1000
            observation = Observation(record["mac"], record["rssi"], record["channel"], measured_at)
            self.engine.observe(observation, measured_at)
