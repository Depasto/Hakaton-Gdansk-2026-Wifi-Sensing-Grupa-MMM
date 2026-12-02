"""CSI v2 wire protocol, with read/write support for legacy v1 captures."""
from collections import OrderedDict
from dataclasses import dataclass
import binascii
import struct

MAGIC = 0x5343
VERSION = 2
REQUEST, CSI, HELLO, REGISTER, ACK, ONLINE, OFFLINE, FULL = range(1, 9)
COLLECT_POLL, COLLECT_REPORT, COLLECT_ONLINE, COLLECT_OFFLINE = range(9, 13)
COLLECTOR_ID = 255
COLLECTOR_STATUS = {COLLECT_ONLINE: "collector_online", COLLECT_OFFLINE: "collector_offline"}
DEFAULT_SYSTEM = 0x4D4D4D01
MAX_CSI = 128
LEGACY_HEADER = struct.Struct("<HBBHIBBQbBBH")
HEADER = struct.Struct("<HBBHIBBQbBBHII")
OVERHEAD = HEADER.size + 2
MAX_FRAME = OVERHEAD + MAX_CSI
SYNC = struct.pack("<H", MAGIC)
STATUS_NAMES = {ONLINE: "satellite_online", OFFLINE: "satellite_offline", FULL: "registry_full"}


def satellite_id(value: int) -> bool:
    return 2 <= value <= 254


@dataclass(frozen=True)
class Frame:
    seq_id: int
    rx_id: int
    tx_id: int
    timestamp_us: int
    rssi: int
    channel: int
    first_word_invalid: bool
    csi_data: bytes
    frame_type: int = CSI
    version: int = VERSION
    system_id: int = DEFAULT_SYSTEM
    session_id: int = 1

    @property
    def direction(self) -> str:
        return f"{self.tx_id}->{self.rx_id}"

    @property
    def satellite_id(self) -> int:
        return max(self.rx_id, self.tx_id)

    @property
    def link_key(self) -> tuple[int, int, int]:
        return self.system_id, self.session_id, self.satellite_id

    def validate_header(self, n: int) -> None:
        if self.version not in (1, 2) or not 1 <= self.channel <= 11 or self.first_word_invalid not in (0, 1):
            raise ValueError("Invalid version, channel or first_word_invalid")
        if not 0 <= n <= MAX_CSI:
            raise ValueError("Invalid payload length")
        if self.version == 1:
            if self.system_id or self.session_id or (self.rx_id, self.tx_id) not in ((1, 2), (2, 1)):
                raise ValueError("Invalid legacy identifiers")
            if self.frame_type not in (REQUEST, CSI):
                raise ValueError("Invalid legacy frame type")
        elif not self.system_id or (self.frame_type != HELLO and not self.session_id):
            raise ValueError("Missing system/session identifier")
        if self.frame_type != CSI and self.first_word_invalid:
            raise ValueError("CSI flag on a control frame")
        kind, rx, tx = self.frame_type, self.rx_id, self.tx_id
        if kind == HELLO:
            valid = rx == 1 and tx == 0 and self.session_id == 0 and n == 1
        elif kind == COLLECT_POLL:
            valid = rx == COLLECTOR_ID and tx == 1 and n == 4
        elif kind == COLLECT_REPORT:
            valid = rx == 1 and tx == COLLECTOR_ID and n >= 8 and (n - 8) % 10 == 0
        elif kind in COLLECTOR_STATUS:
            valid = rx == 0 and tx == COLLECTOR_ID and n == 6
        elif kind == REQUEST:
            valid = satellite_id(rx) and tx == 1 and n == 0
        elif kind == REGISTER:
            valid = satellite_id(rx) and tx == 1 and n == 4
        elif kind == ACK:
            valid = rx == 1 and satellite_id(tx) and n == 0
        elif kind in (ONLINE, OFFLINE):
            valid = rx == 0 and satellite_id(tx) and n == 6
        elif kind == FULL:
            valid = rx == 0 and tx == 0 and n == 6
        else:
            valid = kind == CSI and 4 <= n <= MAX_CSI and n % 2 == 0 and (
                (rx == 1 and satellite_id(tx)) or (satellite_id(rx) and tx == 1))
        if not valid:
            raise ValueError("Invalid type, device IDs or payload length")

    def validate(self) -> None:
        self.validate_header(len(self.csi_data))
        if self.frame_type == HELLO and self.csi_data not in (bytes([2]), bytes([3])):
            raise ValueError("Unknown HELLO role")
        if self.frame_type in (COLLECT_POLL, COLLECT_REPORT) and not int.from_bytes(self.csi_data[:4], "little"):
            raise ValueError("Missing collector boot nonce")
        if self.frame_type == COLLECT_REPORT:
            collector_records(self)
        if self.frame_type == REGISTER and not 1000 <= int.from_bytes(self.csi_data, "little") <= 120000:
            raise ValueError("Invalid registration lease")

    def encode(self) -> bytes:
        self.validate()
        header = LEGACY_HEADER if self.version == 1 else HEADER
        fields = (MAGIC, self.version, self.frame_type, header.size + 2 + len(self.csi_data),
                  self.seq_id, self.rx_id, self.tx_id, self.timestamp_us,
                  self.rssi, self.channel, self.first_word_invalid, len(self.csi_data))
        if self.version == 2:
            fields += (self.system_id, self.session_id)
        data = header.pack(*fields) + self.csi_data
        return data + struct.pack("<H", binascii.crc_hqx(data, 0xFFFF))


def read_header(data: bytes | bytearray) -> tuple[Frame, int, int, int]:
    magic, version, kind, size, seq, rx, tx, timestamp, rssi, channel, invalid, n = LEGACY_HEADER.unpack_from(data)
    if magic != MAGIC or version not in (1, 2):
        raise ValueError("Invalid magic or version")
    header = LEGACY_HEADER if version == 1 else HEADER
    system, session = (0, 0) if version == 1 else struct.unpack_from("<II", data, 25)
    frame = Frame(seq, rx, tx, timestamp, rssi, channel, invalid, b"", kind, version, system, session)
    frame.validate_header(n)
    if size != header.size + 2 + n:
        raise ValueError("Inconsistent lengths")
    return frame, size, n, header.size


def decode(data: bytes) -> Frame:
    if not LEGACY_HEADER.size + 2 <= len(data) <= MAX_FRAME:
        raise ValueError("Invalid frame size")
    try:
        frame, size, _, offset = read_header(data)
    except struct.error as exc:
        raise ValueError("Incomplete header") from exc
    if size != len(data):
        raise ValueError("Invalid frame length")
    if struct.unpack_from("<H", data, len(data) - 2)[0] != binascii.crc_hqx(data[:-2], 0xFFFF):
        raise ValueError("CRC mismatch")
    from dataclasses import replace
    frame = replace(frame, csi_data=bytes(data[offset:-2]))
    frame.validate()
    return frame


class StreamParser:
    """Accept arbitrary serial chunks; recover from boot messages and damaged frames."""

    def __init__(self) -> None:
        self.buffer = bytearray()
        self.discarded_bytes = 0
        self.bad_frames = 0

    def _discard(self, count: int) -> None:
        del self.buffer[:count]
        self.discarded_bytes += count

    def feed(self, chunk: bytes) -> list[Frame]:
        self.buffer.extend(chunk)
        frames = []
        while len(self.buffer) >= 3:
            start = self.buffer.find(SYNC)
            if start < 0:
                self._discard(len(self.buffer) - int(self.buffer[-1:] == SYNC[:1]))
                break
            if start:
                self._discard(start)
            if len(self.buffer) < 3:
                break
            version = self.buffer[2]
            if version not in (1, 2):
                self.bad_frames += 1
                self._discard(1)
                continue
            header = LEGACY_HEADER if version == 1 else HEADER
            if len(self.buffer) < header.size:
                break
            try:
                _, size, _, _ = read_header(self.buffer)
            except ValueError:
                self.bad_frames += 1
                self._discard(1)
                continue
            if len(self.buffer) < size:
                break
            try:
                frame = decode(bytes(self.buffer[:size]))
            except ValueError:
                self.bad_frames += 1
                self._discard(1)
                continue
            frames.append(frame)
            del self.buffer[:size]
        return frames


class PairAssembler:
    """Pair by version/system/session/satellite/channel/seq; never by arrival order."""

    def __init__(self, capacity: int = 128) -> None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self.pending: OrderedDict[tuple, dict[int, Frame]] = OrderedDict()
        self.completed: OrderedDict[tuple, None] = OrderedDict()
        self.incomplete = 0

    def add(self, frame: Frame) -> tuple[Frame, Frame] | None:
        if frame.frame_type != CSI:
            return None
        key = (frame.version, *frame.link_key, frame.channel, frame.seq_id)
        if key in self.completed:
            return None
        directions = self.pending.setdefault(key, {})
        directions.setdefault(frame.rx_id, frame)
        if len(directions) == 2:
            del self.pending[key]
            self.completed[key] = None
            if len(self.completed) > self.capacity:
                self.completed.popitem(last=False)
            return directions[frame.satellite_id], directions[1]
        if len(self.pending) > self.capacity:
            self.pending.popitem(last=False)
            self.incomplete += 1
        return None


def collector_records(frame: Frame) -> list[dict]:
    """Decode metadata only; ages are measured at report creation (max 2 s)."""
    if frame.frame_type != COLLECT_REPORT or len(frame.csi_data) < 8 or (len(frame.csi_data) - 8) % 10:
        raise ValueError("Invalid collector report")
    records = []
    for mac, rssi, channel, age in struct.iter_unpack("<6sbBH", frame.csi_data[8:]):
        if not any(mac) or mac[0] & 1 or not -127 <= rssi < 0 or channel != frame.channel or age > 2000:
            raise ValueError("Invalid collector observation")
        records.append(dict(mac=mac.hex(":"), rssi=rssi, channel=channel, age_ms=age))
    return records
