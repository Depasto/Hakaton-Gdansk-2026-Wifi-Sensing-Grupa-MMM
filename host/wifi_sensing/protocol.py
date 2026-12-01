"""Wire format shared with ESP-Firmware/main/protocol.c (no native padding)."""
from collections import OrderedDict
from dataclasses import dataclass
import binascii
import struct

MAGIC = 0x5343
VERSION = 1
REQUEST, CSI = 1, 2
MAX_CSI = 128
HEADER = struct.Struct("<HBBHIBBQbBBH")
OVERHEAD = HEADER.size + 2
MAX_FRAME = OVERHEAD + MAX_CSI
SYNC = struct.pack("<H", MAGIC)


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

    @property
    def direction(self) -> str:
        return f"{self.tx_id}->{self.rx_id}"

    def validate(self) -> None:
        if (self.rx_id, self.tx_id) not in ((1, 2), (2, 1)):
            raise ValueError("Invalid device IDs")
        if not 1 <= self.channel <= 11 or self.first_word_invalid not in (0, 1):
            raise ValueError("Invalid channel or first_word_invalid")
        n = len(self.csi_data)
        if self.frame_type == REQUEST:
            if self.rx_id != 2 or n or self.first_word_invalid:
                raise ValueError("Invalid request")
        elif self.frame_type != CSI or not 4 <= n <= MAX_CSI or n % 2:
            raise ValueError("Invalid CSI length or type")

    def encode(self) -> bytes:
        self.validate()
        data = HEADER.pack(MAGIC, VERSION, self.frame_type, OVERHEAD + len(self.csi_data),
                           self.seq_id, self.rx_id, self.tx_id, self.timestamp_us,
                           self.rssi, self.channel, self.first_word_invalid, len(self.csi_data))
        data += self.csi_data
        return data + struct.pack("<H", binascii.crc_hqx(data, 0xFFFF))


def decode(data: bytes) -> Frame:
    if not OVERHEAD <= len(data) <= MAX_FRAME:
        raise ValueError("Invalid frame size")
    magic, version, kind, length, seq, rx, tx, timestamp, rssi, channel, invalid, n = HEADER.unpack_from(data)
    if magic != MAGIC or version != VERSION or length != len(data) or n + OVERHEAD != length:
        raise ValueError("Invalid header")
    if struct.unpack_from("<H", data, len(data) - 2)[0] != binascii.crc_hqx(data[:-2], 0xFFFF):
        raise ValueError("CRC mismatch")
    frame = Frame(seq, rx, tx, timestamp, rssi, channel, invalid, bytes(data[HEADER.size:-2]), kind)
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
        while len(self.buffer) >= 2:
            start = self.buffer.find(SYNC)
            if start < 0:
                self._discard(len(self.buffer) - int(self.buffer[-1:] == SYNC[:1]))
                break
            if start:
                self._discard(start)
            if len(self.buffer) < HEADER.size:
                break
            _, version, kind, size, _, rx, tx, _, _, channel, invalid, n = HEADER.unpack_from(self.buffer)
            valid = (version == VERSION and OVERHEAD <= size <= MAX_FRAME and
                     size == OVERHEAD + n and (rx, tx) in ((1, 2), (2, 1)) and
                     1 <= channel <= 11 and invalid in (0, 1) and
                     ((kind == CSI and 4 <= n <= MAX_CSI and n % 2 == 0) or
                      (kind == REQUEST and rx == 2 and n == 0 and invalid == 0)))
            if not valid:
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
    """Bounded pairing by seq_id, retaining completed IDs to suppress duplicates."""

    def __init__(self, capacity: int = 128) -> None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self.pending: OrderedDict[int, dict[int, Frame]] = OrderedDict()
        self.completed: OrderedDict[int, None] = OrderedDict()
        self.incomplete = 0

    def add(self, frame: Frame) -> tuple[Frame, Frame] | None:
        if frame.frame_type != CSI or frame.seq_id in self.completed:
            return None
        directions = self.pending.setdefault(frame.seq_id, {})
        directions.setdefault(frame.rx_id, frame)
        if len(directions) == 2:
            del self.pending[frame.seq_id]
            self.completed[frame.seq_id] = None
            if len(self.completed) > self.capacity:
                self.completed.popitem(last=False)
            return directions[2], directions[1]
        if len(self.pending) > self.capacity:
            self.pending.popitem(last=False)
            self.incomplete += 1
        return None
