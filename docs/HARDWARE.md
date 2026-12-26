# Optional pulse + motion bridge

> **Status: designed, not built.** This firmware has not been compiled for an ESP32 or flashed, and no board,
> wiring or sensor in this document has been checked on hardware. Its line encoder has been compiled on a PC and
> verified against the host parser. Treat everything below as a starting point to confirm on your own bench, and
> do not rely on any reading until you have compared it with a reference.

ARGUS works fully without this bridge; pulse and motion are then shown as not selected or unavailable.

## Parts

| Part | Notes |
|---|---|
| ESP32 dev board, ESP32-WROOM-32 class (“ESP32 DevKitC”, “DOIT ESP32 DEVKIT V1”) | PlatformIO board profile `esp32dev`. USB-serial chip is CP2102 or CH340; Windows may need its driver |
| MAX30102 breakout | I²C address 0x57. Red + infrared. Check the module's pull-up voltage: some low-cost boards pull I²C up to 1.8 V and need rework to talk to a 3.3 V MCU |
| MPU6050 breakout (GY-521) | I²C address 0x68 with AD0 low. Mount it on the same finger clip or hand as the pulse sensor so motion is co-located |
| 4 jumper wires per sensor, USB data cable | A charge-only cable will not enumerate a COM port |

## Connections (to verify)

| Signal | ESP32 pin | MAX30102 | MPU6050 |
|---|---|---|---|
| 3.3 V | 3V3 | VIN | VCC |
| Ground | GND | GND | GND |
| I²C data | GPIO 21 | SDA | SDA |
| I²C clock | GPIO 22 | SCL | SCL |
| Address select | GND | — | AD0 |

Interrupt pins are not used. Both sensors share one bus at 400 kHz. Power comes from USB; the MAX30102 LEDs are
configured for about 6 mA.

## Sensor configuration in the firmware

| Setting | Value | Effect |
|---|---|---|
| MAX30102 mode | red + IR | both channels acquired |
| Sample rate / averaging | 400 samples/s, 4-sample average | 100 samples/s delivered |
| Pulse width / range | 411 µs, 16384 nA | 18-bit counts (0–262143) |
| MPU6050 | ±2 g, ±250 °/s, 44 Hz low-pass, 100 Hz | milli-g and centi-°/s on the wire |

Library: SparkFun MAX3010x Pulse and Proximity Sensor Library 1.1.2 (PlatformIO fetches it). The MPU6050 is read
directly over I²C.

## Build and flash (manual; nothing in ARGUS flashes a board)

```powershell
py -m pip install platformio
cd firmware\argus-bridge
pio run -e a2                 # build only: this is the first thing to verify
pio run -e a2 -t upload       # flash, when you decide to
pio device monitor -b 115200  # you should see a #ARGUS-BRIDGE line, then $A2,... lines at 100 per second
```

`-e v01` builds the v0.1 five-field format instead. In ARGUS choose **Pulse + motion** at consent, then pick the
COM port in the device check.

## What to verify on the bench, in order

1. It builds. If the library API differs from what `main.cpp` assumes, fix that first.
2. The info line shows `ppg=1,imu=1`.
3. Lines arrive at 100 per second with consecutive `seq` (the device check shows rate, lost samples and malformed lines).
4. IR rises well above 10 000 with a finger on the sensor and the contact flag sets.
5. Acceleration reads about 1000 mg on the axis facing down.
6. Pulse rate against a reference (a second oximeter or a manual count) at rest, before trusting any change.

**Contec CMS50EA** is not supported. It is a candidate for a separate adapter once raw sample access, timestamps,
transport and permissions have been confirmed on a device.
