# Bridge serial protocol

115200 baud, 8N1, ASCII lines ending in `\n`. Two line formats, distinguished per line. Lines starting with `#` are
information and are ignored by the sample parser. Host implementation: `service/argus/serial_protocol.py`.
Device implementation: `firmware/argus-bridge/include/argus_frame.h` (the two are cross-checked by a test).

## v0.1 line (preserved exactly)

```
<device_ms>,<ir_count>,<ax_g>,<ay_g>,<az_g>
12540,45329,0.01,0.03,0.99
```

Five comma-separated fields, in that order. No red, no gyro, no sequence number, no integrity check; none of those is
inferred. A line with any other field count, an empty field or a non-finite number is rejected.

## A2 line (protocol version 2)

```
$A2,<seq>,<t_us>,<red>,<ir>,<ax_mg>,<ay_mg>,<az_mg>,<gx_cdps>,<gy_cdps>,<gz_cdps>,<flags>*<crc>
$A2,1,10000,40983,49980,8,1,1000,29,29,29,19*D14C
```

| Field | Type and range | Scale / meaning |
|---|---|---|
| `seq` | 0–65535 | +1 per sample, wraps. Loss = gap modulo 65536 |
| `t_us` | 0–4294967295 | device microseconds since boot; wraps every ~71.6 min, unwrapped by the host |
| `red`, `ir` | 0–262143 | raw 18-bit counts. `red` may be empty |
| `ax_mg` … | integer | milli-g |
| `gx_cdps` … | integer | centi-degrees per second. All three empty when there is no gyro |
| `flags` | two hex digits | 01 contact hint · 02 sensor FIFO overflowed · 04 IMU read failed (acceleration repeats last good) · 08 gyro present · 10 red present |
| `crc` | four hex digits | CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) over the text between `$` and `*` |

- **Framing.** One sample per line. A line longer than 128 bytes, a bad CRC, a wrong field count or an out-of-range
  value is counted as malformed and dropped; parsing resumes at the next newline.
- **Bandwidth.** At most 88 bytes per line including the newline, typically about 55. At 100 Hz that is at most
  8.8 kB/s of the 11.5 kB/s available.
- **Reset.** If device time jumps back by > 0.5 s or forward by > 5 s the host treats it as a restart: the clock
  mapping re-anchors, a new timebase segment starts, and no analysis window may span the boundary.
- **Reconnect.** A read error closes the port and marks the channel lost. It is reopened only when the operator retries.
- **Info line.** `#ARGUS-BRIDGE,proto=2,fw=0.2.0,ppg_hz=100,imu_hz=100,board=esp32dev,ppg=1,imu=1`, sent at boot and every 10 s.

## Trying it without hardware

```powershell
python -m argus.tools.synthetic_bridge --proto a2 --seconds 30 > capture.txt     # a file of lines
python -m argus.tools.synthetic_bridge --proto a2 --port COM7                    # one end of a virtual COM pair
```

`samples/bridge-A2-SYNTHETIC-30s.txt` and `samples/bridge-v01-SYNTHETIC-30s.txt` are generated this way. They are
synthetic, not recordings of a sensor.
