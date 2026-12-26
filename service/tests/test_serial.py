"""Serial wire formats, host parser, loss/reset/overflow handling and the adapter over a real pseudo-terminal."""
import os
import sys
import time
import pytest
from argus.adapters.serial_bridge import SerialBridgeAdapter
from argus.conditioning.ppg import PulseProcessor
from argus.serial_protocol import (LineDecoder, SequenceTracker, crc16_ccitt, encode_v2, parse_info, parse_v01, parse_v2,
                                   FLAG_HAS_GYRO, FLAG_HAS_RED, FLAG_PPG_OVERFLOW)
from argus.timebase import Clock, ManualClock
from argus.tools.synthetic_bridge import INFO, generate

README_LINE = "12540,45329,0.01,0.03,0.99"          # the example in the v0.1 README


def test_v01_contract_five_fields_in_order_nothing_inferred():
    s = parse_v01(README_LINE)
    assert (s.dev_t, s.ir, s.ax, s.ay, s.az) == (12.54, 45329.0, 0.01, 0.03, 0.99)
    assert s.proto == 1 and s.red is None and s.gx is None and s.seq is None and s.flags == 0
    for bad in ["", "1,2,3,4", "1,2,3,4,5,6", "1,2,,4,5", "a,2,3,4,5", "1,2,3,4,inf", "1,2,3,4,nan", "12540,45329,0.01,0.03"]:
        assert parse_v01(bad) is None


def test_v2_roundtrip_scaling_optional_fields_and_integrity():
    line = encode_v2(65535, 4_294_967_295, 131072, -0.512, 0.004, 1.001, red=120000, gyro=(1.25, -30.5, 0.0), flags=0x01)
    assert len(line) <= 86 and crc16_ccitt(b"123456789") == 0x29B1
    s = parse_v2(line)
    assert (s.seq, s.ir, s.red, s.ax, s.ay, s.az) == (65535, 131072.0, 120000.0, -0.512, 0.004, 1.001)
    assert (s.gx, s.gy, s.gz) == (1.25, -30.5, 0.0) and s.flags == 0x01 | FLAG_HAS_GYRO | FLAG_HAS_RED
    bare = parse_v2(encode_v2(1, 1000, 50000, 0, 0, 1))
    assert bare.red is None and bare.gx is None and bare.flags == 0
    body, crc = line[1:].split("*")
    flipped = "$" + body.replace("131072", "131073") + "*" + crc
    for bad in [flipped, line[:-1], line[:30], line.replace("$A2", "$A3"), "$A2,1,2*0000", line + "00",
                "$" + body + "*ZZZZ", "$A2," + ",".join(["9" * 12] * 11) + "*0000"]:
        assert parse_v2(bad) is None
    assert parse_info(INFO)["proto"] == "2" and parse_info("#other") is None


def test_decoder_survives_partial_reads_junk_and_oversized_lines():
    d = LineDecoder()
    stream = (INFO + "\n" + README_LINE + "\n" + encode_v2(0, 0, 50000, 0, 0, 1) + "\ngarbage\n\xff\xfe\n".encode("latin-1").decode("latin-1")
              + "x" * 300 + "\n" + README_LINE[:11]).encode("latin-1")
    got = []
    for i in range(0, len(stream), 7):                              # arbitrary chunking
        got += d.feed(stream[i:i + 7])
    assert [s.proto for s in got] == [1, 2] and d.malformed == 3 and d.info["ppg_hz"] == "100" and d.proto_seen == {1, 2}
    assert d.feed(b",0.01,0.03,0.99\n")[0].ir == 45329.0            # the truncated tail completes later... as a short line
    d2 = LineDecoder()
    assert d2.feed(b"z" * 500) == [] and d2.feed(b"zz\n") == [] and d2.malformed == 1
    assert d2.feed(README_LINE.encode() + b"\n")[0].ir == 45329.0


def test_sequence_loss_wraparound_and_clock_overflow():
    tr = SequenceTracker()
    lines = [encode_v2(s, t, 50000, 0, 0, 1) for s, t in
             [(65533, 4_294_947_296), (65534, 4_294_957_296), (65535, 4_294_967_295), (0, 9_999), (1, 19_999), (5, 59_999)]]
    ts = [tr.update(parse_v2(x)) for x in lines]
    assert tr.lost == 3, "seq 2,3,4 were lost; the 65535 -> 0 wrap is not a loss"
    assert all(b > a for a, b in zip(ts, ts[1:])), "device time keeps increasing across the 32-bit rollover"
    assert ts[3] - ts[2] == pytest.approx(0.01, abs=1e-4)


def feed_lines(adapter, clock, lines, fs=100.0):
    for i, line in enumerate(lines):
        clock.advance(1 / fs)
        adapter.ingest_bytes((line + "\n").encode(), clock.now() + 0.003)


@pytest.mark.parametrize("proto", ["v01", "a2"])
def test_captured_format_fixture_gives_known_pulse(proto):
    clock = ManualClock()
    a = SerialBridgeAdapter(clock, opener=lambda port: None)
    a.state = "starting"
    feed_lines(a, clock, [l for _, l in generate(proto, seconds=8, bpm=75)])
    rows = a.poll(clock.now())
    assert len(rows) == 800 and a.state == "ok" and a.saw_red == (proto == "a2")
    p = PulseProcessor()
    p.feed(rows)
    value, sqi, why, *_ = p.compute(rows[-1][0])["pulse_rate"]
    assert value == pytest.approx(75, abs=0.5) and why == () and sqi > 0.9
    assert a.stats.rate_hz == pytest.approx(100, rel=0.02) and a.meta()["protocols_seen"] == ["v0.1" if proto == "v01" else "A2"]


def test_packet_loss_reset_overflow_and_malformed_are_counted_and_segmented():
    clock = ManualClock()
    a = SerialBridgeAdapter(clock, opener=lambda port: None)
    a.state = "starting"
    lines = [l for _, l in generate("a2", seconds=6, drop=lambda i: 200 <= i < 230)]
    lines[100] = lines[100][:25]                                       # truncated packet
    lines[101] = lines[101].replace("*", "*0")                         # corrupted check
    lines[300] = encode_v2(330, 3_300_000, 50000, 0, 0, 1, flags=FLAG_PPG_OVERFLOW)
    feed_lines(a, clock, lines)
    feed_lines(a, clock, [l for _, l in generate("a2", seconds=6)])    # device rebooted: seq and clock restart at 0
    rows = a.poll(clock.now())
    h = a.health(clock.now())
    assert h.stats["malformed"] == 2 and h.stats["fifo_overflows"] == 1 and h.stats["device_resets"] == 1
    assert 30 <= h.stats["lost_samples"] <= 34
    assert {r[5] for r in rows} == {0, 1} and a.meta()["segments"] == 2
    p = PulseProcessor()
    p.feed(rows)
    cut = next(r[0] for r in rows if r[5] == 1)
    assert p.compute(cut + 2.0)["pulse_rate"][2] == ("timebase_reset",)     # a window spanning the reset is refused
    assert p.compute(rows[-1][0])["pulse_rate"][0] == pytest.approx(75, abs=0.6)
    gap = [r[0] for r in rows if r[5] == 0]
    p2 = PulseProcessor()
    p2.feed([r for r in rows if r[5] == 0 and r[0] <= gap[0] + 5.5])
    assert p2.compute(gap[0] + 5.5)["pulse_rate"][2] == ("timing_gap",)     # the 0.3 s loss inside a window


def test_no_port_and_open_failure_are_reported_not_raised():
    a = SerialBridgeAdapter(ManualClock())
    a.start(0.0)
    assert (a.state, a.reason) == ("error", "no_device")
    def boom(port):
        raise PermissionError("Access is denied")
    b = SerialBridgeAdapter(ManualClock(), opener=boom)
    b.configure(port="COM9")
    b.start(0.0)
    assert (b.state, b.reason) == ("error", "permission_denied") and "COM9" in b.detail
    assert isinstance(b.discover(), list)


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo-terminals are POSIX; on Windows use a virtual COM pair")
def test_adapter_reads_a_real_port_and_never_reopens_after_unplug():
    master, slave = os.openpty()
    clock = Clock()
    a = SerialBridgeAdapter(clock)
    a.configure(port=os.ttyname(slave))
    a.start(clock.now())
    try:
        assert a.state == "starting"
        os.write(master, (INFO + "\n").encode())
        for _, line in generate("a2", seconds=1.0):
            os.write(master, (line + "\n").encode())
        deadline = time.time() + 3
        rows = []
        while time.time() < deadline and len(rows) < 100:
            rows += a.poll(clock.now())
            time.sleep(0.02)
        assert len(rows) == 100 and a.state == "ok" and a.meta()["bridge_info"]["fw"] == "synthetic"
        os.close(master)                                              # unplug
        os.close(slave)
        deadline = time.time() + 3
        while time.time() < deadline and a.state != "lost":
            time.sleep(0.05)
        assert a.state == "lost" and a.reason == "channel_interrupted"
        assert a._put(("late",)) is False, "a lost channel accepts nothing until it is explicitly restarted"
    finally:
        a.cleanup()
    assert a.closed and a._thread is None
