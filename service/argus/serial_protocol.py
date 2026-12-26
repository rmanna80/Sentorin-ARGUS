"""Serial wire formats for the optional pulse/motion bridge.

Two formats share one 115200-baud ASCII line stream and are told apart per line.

v0.1 (preserved exactly):
    <device_ms>,<ir_count>,<ax_g>,<ay_g>,<az_g>\n
    Five comma-separated fields. No red, no gyro, no sequence, no integrity check.
    Nothing beyond these five values is ever inferred from this format.

v2 ("A2", separately versioned):
    $A2,<seq>,<t_us>,<red>,<ir>,<ax_mg>,<ay_mg>,<az_mg>,<gx_cdps>,<gy_cdps>,<gz_cdps>,<flags>*<crc>\n
      seq      uint16, +1 per sample, wraps at 65536 (loss = gap modulo 65536)
      t_us     uint32 device microseconds since boot, wraps every ~71.6 min (unwrapped on host)
      red, ir  raw ADC counts, 0..262143 (18 bit); red may be empty when not acquired
      a*_mg    int, milli-g (scale 0.001 g)
      g*_cdps  int, centi-degrees/second (scale 0.01 dps); all three empty when no gyro
      flags    hex bitfield, see FLAG_*
      crc      CRC-16/CCITT-FALSE of the ASCII between '$' and '*', 4 upper-case hex digits
    Info lines start with '#', e.g. "#ARGUS-BRIDGE,proto=2,fw=0.2.0,ppg_hz=100,imu_hz=100"
    A line is at most 88 bytes with its newline (typically ~55): 100 Hz -> at most 8.8 kB/s of the 11.5 kB/s at 115200 8N1.
"""
from __future__ import annotations
import math
from dataclasses import dataclass

PROTO_V2 = 2
MAX_LINE = 128
IR_MAX = 262143
FLAG_CONTACT = 0x01        # device-side contact heuristic passed
FLAG_PPG_OVERFLOW = 0x02   # sensor FIFO overflowed since the previous line
FLAG_IMU_ERROR = 0x04      # IMU read failed; acceleration fields repeat the last good value
FLAG_HAS_GYRO = 0x08
FLAG_HAS_RED = 0x10


@dataclass(frozen=True)
class WireSample:
    proto: int                 # 1 = v0.1 line, 2 = A2
    dev_t: float               # device seconds (v2: before unwrapping)
    ir: float
    ax: float
    ay: float
    az: float
    red: float | None = None
    gx: float | None = None
    gy: float | None = None
    gz: float | None = None
    seq: int | None = None
    flags: int = 0


def crc16_ccitt(data: bytes, crc: int = 0xFFFF) -> int:
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def parse_v01(line: str) -> WireSample | None:
    """Exactly v0.1's rule: five non-empty, finite numeric fields."""
    parts = line.strip().split(",")
    if len(parts) != 5 or any(not p.strip() for p in parts):
        return None
    try:
        v = [float(p) for p in parts]
    except ValueError:
        return None
    if not all(math.isfinite(x) for x in v):
        return None
    return WireSample(1, v[0] / 1000.0, v[1], v[2], v[3], v[4])


def parse_v2(line: str) -> WireSample | None:
    line = line.strip()
    if not line.startswith("$A2,") or line.count("*") != 1:
        return None
    body, _, crc_txt = line[1:].partition("*")
    if len(crc_txt) != 4:
        return None
    try:
        if int(crc_txt, 16) != crc16_ccitt(body.encode("ascii")):
            return None
        f = body.split(",")
        if len(f) != 12:
            return None
        seq, t_us = int(f[1]), int(f[2])
        red = int(f[3]) if f[3] else None
        ir = int(f[4])
        ax, ay, az = (int(x) / 1000.0 for x in f[5:8])
        gyro = [int(x) / 100.0 for x in f[8:11]] if all(f[8:11]) else None
        if gyro is None and any(f[8:11]):
            return None
        flags = int(f[11], 16)
    except (ValueError, UnicodeEncodeError):
        return None
    if not (0 <= seq <= 0xFFFF and 0 <= t_us <= 0xFFFFFFFF and 0 <= ir <= IR_MAX and 0 <= flags <= 0xFF):
        return None
    if red is not None and not 0 <= red <= IR_MAX:
        return None
    g = gyro or [None, None, None]
    return WireSample(2, t_us / 1e6, float(ir), ax, ay, az, None if red is None else float(red),
                      g[0], g[1], g[2], seq, flags)


def encode_v2(seq: int, t_us: int, ir: int, ax: float, ay: float, az: float, red: int | None = None,
              gyro: tuple[float, float, float] | None = None, flags: int = 0) -> str:
    flags |= (FLAG_HAS_GYRO if gyro else 0) | (FLAG_HAS_RED if red is not None else 0)
    g = [str(round(x * 100)) for x in gyro] if gyro else ["", "", ""]
    body = ",".join(["A2", str(seq & 0xFFFF), str(t_us & 0xFFFFFFFF), "" if red is None else str(red), str(ir),
                     str(round(ax * 1000)), str(round(ay * 1000)), str(round(az * 1000)), *g, f"{flags:02X}"])
    return f"${body}*{crc16_ccitt(body.encode('ascii')):04X}"


def encode_v01(dev_ms: int, ir: int, ax: float, ay: float, az: float) -> str:
    return f"{dev_ms},{ir},{ax:.2f},{ay:.2f},{az:.2f}"


def parse_info(line: str) -> dict | None:
    line = line.strip()
    if not line.startswith("#ARGUS-BRIDGE"):
        return None
    out = {}
    for part in line.split(",")[1:]:
        k, sep, v = part.partition("=")
        if sep and k.isidentifier() and len(v) <= 32:
            out[k] = v
    return out


class LineDecoder:
    """Bytes -> parsed samples. Tolerates partial reads, junk, oversized and truncated lines."""
    def __init__(self):
        self._pending = b""
        self._skip = False
        self.malformed = 0
        self.info: dict = {}
        self.proto_seen: set[int] = set()

    def feed(self, data: bytes) -> list[WireSample]:
        buf = self._pending + data
        *lines, self._pending = buf.split(b"\n")
        if self._skip and lines:                    # the tail of a runaway line: already counted
            lines, self._skip = lines[1:], False
        elif self._skip:
            self._pending = b""
        if len(self._pending) > MAX_LINE:          # runaway line with no terminator: count once, drop to next newline
            self._pending = b""
            self._skip = True
            self.malformed += 1
        out = []
        for raw in lines:
            if not raw.strip():
                continue
            if len(raw) > MAX_LINE:
                self.malformed += 1
                continue
            try:
                text = raw.decode("ascii")
            except UnicodeDecodeError:
                self.malformed += 1
                continue
            if text.startswith("#"):
                info = parse_info(text)
                if info is not None:
                    self.info.update(info)
                continue
            s = parse_v2(text) if text.startswith("$") else parse_v01(text)
            if s is None:
                self.malformed += 1
            else:
                self.proto_seen.add(s.proto)
                out.append(s)
        return out


class SequenceTracker:
    """Counts lost samples from the v2 sequence number and unwraps the 32-bit device clock."""
    def __init__(self):
        self.lost = 0
        self._seq: int | None = None
        self._last_raw: float | None = None
        self._wraps = 0

    def reset(self):
        self._seq = None
        self._last_raw = None
        self._wraps = 0

    def update(self, s: WireSample) -> float:
        """Returns unwrapped device seconds."""
        if s.proto != 2:
            return s.dev_t
        wrap_s = 2 ** 32 / 1e6
        if self._last_raw is not None and s.dev_t < self._last_raw - wrap_s / 2:
            self._wraps += 1                        # genuine 32-bit rollover, not a reboot
        self._last_raw = s.dev_t
        if self._seq is not None:
            gap = (s.seq - self._seq - 1) % 65536
            if gap < 30000:                         # larger "gaps" are a restart, handled by the clock mapper
                self.lost += gap
        self._seq = s.seq
        return s.dev_t + self._wraps * wrap_s
