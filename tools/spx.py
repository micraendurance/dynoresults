"""Parser for SportDevices SportDyno V4.x run files (.spx).

File layout (reverse engineered, SportDyno 4.1.83 / SP6 firmware):
  * ASCII/Latin-1 header of CRLF terminated ``key=value`` lines.
    ``channel_info`` repeats once per channel; ``length=N`` is the last line.
  * 1 marker byte (observed: 0x23).
  * Repeated blocks of N little-endian float32 values until EOF:
    value[0] is the channel id, value[1:] are the N-1 samples.
    Some channel ids appear more than once; the first occurrence wins.
"""

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

MARKER_BYTE = 0x23

CH_HP1 = 0x20
CH_ROLLER = 0x30
CH_ENGINE_RPM = 0x31
CH_POWER_W = 0x32
CH_WHEEL_TQ = 0x33
CH_CALC_RPM = 0x35
CH_ROLLER_DIF = 0x36
CH_SAMPLES = 0x5F

_LENGTH_RE = re.compile(rb"^length=(\d+)\r\n", re.M)
_CHANNEL_RE = re.compile(r"^.\s*([0-9A-Fa-f]{2})\|([^|]*)\|([^|]*)\|")
_PEAK_RE = re.compile(r"([-\d.]+)\s*/\s*(\d+)")


@dataclass
class Channel:
    id: int
    name: str
    unit: str


@dataclass
class SpxFile:
    path: Path
    header: dict
    channel_info: dict
    data: dict
    length: int
    marker_byte: int
    block_count: int
    duplicate_ids: list = field(default_factory=list)
    trailing_bytes: int = 0

    def get(self, key, default=None):
        return self.header.get(key, default)

    def num(self, key, default=None):
        try:
            return float(str(self.header[key]).strip())
        except (KeyError, ValueError):
            return default

    def peak(self, key):
        m = _PEAK_RE.search(self.header.get(key, ""))
        return (float(m[1]), int(m[2])) if m else (None, None)

    def channel(self, cid):
        return self.data.get(cid)


def parse(path):
    path = Path(path)
    raw = path.read_bytes()
    m = _LENGTH_RE.search(raw)
    if not m:
        raise ValueError("no 'length=' line found; not a SportDyno file?")
    if not raw.startswith(b"SPORTDYNO-"):
        raise ValueError("missing SPORTDYNO signature")
    length = int(m[1])
    header_text = raw[: m.end()].decode("latin-1")

    header, channel_info = {}, {}
    lines = header_text.split("\r\n")
    header["signature"] = lines[0]
    for line in lines[1:]:
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key == "channel_info":
            cm = _CHANNEL_RE.match(value)
            if cm:
                cid = int(cm[1], 16)
                channel_info[cid] = Channel(cid, cm[2].strip(), cm[3].strip())
        else:
            header.setdefault(key, value)

    pos = m.end()
    marker = raw[pos]
    pos += 1
    block_size = length * 4
    data, dups, blocks = {}, [], 0
    while pos + block_size <= len(raw):
        values = struct.unpack_from(f"<{length}f", raw, pos)
        cid = values[0]
        if cid != int(cid) or not 0 <= cid < 256:
            break
        cid = int(cid)
        if cid in data:
            dups.append(cid)
        else:
            data[cid] = list(values[1:])
        pos += block_size
        blocks += 1

    return SpxFile(
        path=path,
        header=header,
        channel_info=channel_info,
        data=data,
        length=length,
        marker_byte=marker,
        block_count=blocks,
        duplicate_ids=dups,
        trailing_bytes=len(raw) - pos,
    )
