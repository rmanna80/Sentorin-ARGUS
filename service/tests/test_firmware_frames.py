"""The firmware's C++ line encoder, compiled for the host, must produce exactly what the Python parser accepts."""
import shutil
import subprocess
from pathlib import Path
import pytest
from argus.serial_protocol import FLAG_CONTACT, FLAG_HAS_GYRO, FLAG_HAS_RED, LineDecoder, parse_v01, parse_v2

SRC = Path(__file__).resolve().parents[2] / "firmware" / "host_test" / "frame_test.cpp"


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs a host C++ compiler")
def test_firmware_encoder_matches_host_parser(tmp_path):
    exe = tmp_path / "frame_test"
    subprocess.run(["g++", "-std=c++11", "-Wall", "-Wextra", "-Werror", "-o", str(exe), str(SRC)], check=True)
    out = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout.splitlines()
    full, bare, legacy, widest, length, tiny = out
    s = parse_v2(full)
    assert (s.seq, s.dev_t, s.red, s.ir) == (65535, 4294.967295, 120000.0, 131072.0)
    assert (s.ax, s.ay, s.az, s.gx, s.gy, s.gz) == (-0.512, 0.004, 1.001, 1.25, -30.5, 0.0)
    assert s.flags == FLAG_CONTACT | FLAG_HAS_GYRO | FLAG_HAS_RED
    b = parse_v2(bare)
    assert b.red is None and b.gx is None and b.flags == 0 and (b.seq, b.ir, b.ax, b.az) == (0, 50000.0, 0.01, 0.99)
    v = parse_v01(legacy)
    assert (v.dev_t, v.ir, v.ax, v.ay, v.az) == (12.54, 45329.0, 0.01, 0.03, 0.99) and legacy == "12540,45329,0.01,0.03,0.99"
    assert parse_v2(widest) is not None and int(length.split()[1]) == len(widest) + 1 <= 96
    assert len(widest) <= 95 and tiny == "TINY 0", "an undersized buffer is refused, never truncated into a bad line"
    d = LineDecoder()
    assert len(d.feed(("\n".join([full, bare, legacy, widest]) + "\n").encode())) == 4 and d.malformed == 0
