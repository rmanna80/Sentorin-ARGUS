// ARGUS sensor bridge: MAX30102 (red + IR PPG) and MPU6050 (accel + gyro) on one I2C bus -> USB serial.
//
// STATUS: written against the SparkFun MAX3010x library API and the MPU-6050 register map.
// It has NOT been compiled or flashed by the author of this file. Treat the wiring and settings in
// docs/HARDWARE.md as a starting point to verify on your own board before relying on any reading.
//
// Output: 115200 baud, 100 samples/s. Build flag ARGUS_PROTO selects the line format:
//   2 (default)  A2 lines with sequence, device microseconds, red, IR, accel, gyro, flags and CRC
//   1            v0.1 lines: device_ms,ir,ax,ay,az   (for the v0.1 page and as a fallback)
#include <Arduino.h>
#include <Wire.h>
#include "MAX30105.h"          // SparkFun MAX3010x Pulse and Proximity Sensor Library (works with MAX30102)
#include "argus_frame.h"

#ifndef ARGUS_PROTO
#define ARGUS_PROTO 2
#endif
#ifndef ARGUS_SDA
#define ARGUS_SDA 21
#endif
#ifndef ARGUS_SCL
#define ARGUS_SCL 22
#endif

static const char *FW_VERSION = "0.2.0";
static const uint8_t MPU_ADDR = 0x68;
static const uint32_t SAMPLE_PERIOD_US = 10000;      // 100 Hz after on-chip averaging
static const uint32_t CONTACT_MIN_IR = 10000;        // device-side hint only; the host makes the real decision

static MAX30105 ppg;
static bool have_ppg = false, have_imu = false;
static uint16_t seq = 0;
static int16_t last_acc[3] = {0, 0, 1000};
static int32_t last_gyro[3] = {0, 0, 0};
static uint32_t last_info_ms = 0;

static bool imu_begin() {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x75);                                  // WHO_AM_I
  if (Wire.endTransmission(false) != 0 || Wire.requestFrom((int)MPU_ADDR, 1) != 1) return false;
  uint8_t who = Wire.read();
  if (who != 0x68 && who != 0x72 && who != 0x70) return false;   // genuine parts report 0x68; some clones differ
  const uint8_t cfg[][2] = {{0x6B, 0x01},            // wake, clock from gyro X
                            {0x1A, 0x03},            // DLPF 44 Hz
                            {0x19, 0x09},            // sample divider -> 100 Hz
                            {0x1B, 0x00},            // gyro +-250 dps (131 LSB per dps)
                            {0x1C, 0x00}};           // accel +-2 g (16384 LSB per g)
  for (auto &c : cfg) {
    Wire.beginTransmission(MPU_ADDR);
    Wire.write(c[0]);
    Wire.write(c[1]);
    if (Wire.endTransmission() != 0) return false;
  }
  return true;
}

static bool imu_read() {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x3B);
  if (Wire.endTransmission(false) != 0 || Wire.requestFrom((int)MPU_ADDR, 14) != 14) return false;
  int16_t raw[7];
  for (int i = 0; i < 7; i++) raw[i] = (int16_t)((Wire.read() << 8) | Wire.read());
  for (int i = 0; i < 3; i++) {
    last_acc[i] = (int16_t)(((int32_t)raw[i] * 1000) / 16384);          // milli-g
    last_gyro[i] = ((int32_t)raw[4 + i] * 10000) / 13100;               // centi-dps
  }
  return true;
}

static void print_info() {
  Serial.printf("#ARGUS-BRIDGE,proto=%d,fw=%s,ppg_hz=100,imu_hz=100,board=esp32dev,ppg=%d,imu=%d\n",
                ARGUS_PROTO, FW_VERSION, have_ppg ? 1 : 0, have_imu ? 1 : 0);
}

void setup() {
  Serial.begin(115200);
  Wire.begin(ARGUS_SDA, ARGUS_SCL);
  Wire.setClock(400000);
  have_ppg = ppg.begin(Wire, I2C_SPEED_FAST);
  if (have_ppg) {
    // LED current 0x1F (~6.4 mA), 4-sample averaging, mode 2 = red + IR, 400 samples/s -> 100 Hz out,
    // 411 us pulses (18-bit), 16384 nA full scale. Raise LED current only if the signal is weak.
    ppg.setup(0x1F, 4, 2, 400, 411, 16384);
    ppg.clearFIFO();
  }
  have_imu = imu_begin();
  print_info();
}

void loop() {
  if (millis() - last_info_ms > 10000) {              // repeated so a host that connects late still learns the format
    last_info_ms = millis();
    print_info();
  }
  if (!have_ppg) {                                    // keep trying: the sensor may be plugged in later
    delay(500);
    have_ppg = ppg.begin(Wire, I2C_SPEED_FAST);
    if (have_ppg) { ppg.setup(0x1F, 4, 2, 400, 411, 16384); ppg.clearFIFO(); }
    return;
  }
  uint16_t n = ppg.check();                           // pulls new samples from the sensor FIFO into the library buffer
  if (n == 0) { delay(1); return; }
  uint32_t t_last = micros();
  bool imu_ok = have_imu && imu_read();
  if (have_imu && !imu_ok) have_imu = imu_begin();
  uint8_t base_flags = (n >= 30 ? argus::FLAG_PPG_OVERFLOW : 0) | ((have_imu && !imu_ok) ? argus::FLAG_IMU_ERROR : 0);
  int pending = ppg.available();
  char line[argus::MAX_LINE];
  for (int i = 0; i < pending; i++) {
    argus::Sample s;
    s.seq = seq++;
    s.t_us = t_last - (uint32_t)(pending - 1 - i) * SAMPLE_PERIOD_US;   // samples in one FIFO read are 10 ms apart
    s.red = ppg.getFIFORed();
    s.ir = ppg.getFIFOIR();
    ppg.nextSample();
    s.ax_mg = last_acc[0]; s.ay_mg = last_acc[1]; s.az_mg = last_acc[2];
    s.gx_cdps = last_gyro[0]; s.gy_cdps = last_gyro[1]; s.gz_cdps = last_gyro[2];
    s.has_red = true;
    s.has_gyro = imu_ok;
    s.flags = base_flags | (s.ir >= CONTACT_MIN_IR ? argus::FLAG_CONTACT : 0);
#if ARGUS_PROTO == 1
    size_t len = argus::format_v01(s, line, sizeof line);
#else
    size_t len = argus::format_a2(s, line, sizeof line);
#endif
    if (len) Serial.write((const uint8_t *)line, len);
  }
}
