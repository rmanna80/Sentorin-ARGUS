// ARGUS bridge wire format. Pure C++ (no Arduino headers) so the same code is compiled into the
// firmware and into firmware/host_test, where its output is checked against the Python parser.
//
// A2 line:  $A2,<seq>,<t_us>,<red>,<ir>,<ax_mg>,<ay_mg>,<az_mg>,<gx_cdps>,<gy_cdps>,<gz_cdps>,<flags>*<crc>\n
// v0.1 line: <device_ms>,<ir>,<ax_g>,<ay_g>,<az_g>\n      (IR and acceleration only)
// See docs/SERIAL-PROTOCOL.md.
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string.h>

namespace argus {

const uint8_t FLAG_CONTACT = 0x01;
const uint8_t FLAG_PPG_OVERFLOW = 0x02;
const uint8_t FLAG_IMU_ERROR = 0x04;
const uint8_t FLAG_HAS_GYRO = 0x08;
const uint8_t FLAG_HAS_RED = 0x10;
const size_t MAX_LINE = 96;          // an A2 line with every field at its widest is 87 bytes + "\n"

struct Sample {
  uint16_t seq;
  uint32_t t_us;                     // micros() at acquisition; wraps every ~71.6 min (the host unwraps)
  uint32_t red, ir;                  // raw 18-bit counts
  int16_t ax_mg, ay_mg, az_mg;       // milli-g
  int32_t gx_cdps, gy_cdps, gz_cdps; // centi-degrees per second
  bool has_red, has_gyro;
  uint8_t flags;
};

inline uint16_t crc16_ccitt(const char *data, size_t len) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < len; i++) {
    crc ^= (uint16_t)((uint8_t)data[i]) << 8;
    for (int b = 0; b < 8; b++) crc = (crc & 0x8000) ? (uint16_t)((crc << 1) ^ 0x1021) : (uint16_t)(crc << 1);
  }
  return crc;
}

// Writes one A2 line including the trailing '\n'. Returns its length, or 0 if it would not fit.
inline size_t format_a2(const Sample &s, char *out, size_t cap) {
  uint8_t flags = s.flags | (s.has_gyro ? FLAG_HAS_GYRO : 0) | (s.has_red ? FLAG_HAS_RED : 0);
  char red[12] = "", gyro[40] = ",,";
  if (s.has_red) snprintf(red, sizeof red, "%lu", (unsigned long)(s.red & 0x3FFFF));
  if (s.has_gyro) snprintf(gyro, sizeof gyro, "%ld,%ld,%ld", (long)s.gx_cdps, (long)s.gy_cdps, (long)s.gz_cdps);
  int n = snprintf(out, cap, "$A2,%u,%lu,%s,%lu,%d,%d,%d,%s,%02X", (unsigned)s.seq, (unsigned long)s.t_us, red,
                   (unsigned long)(s.ir & 0x3FFFF), (int)s.ax_mg, (int)s.ay_mg, (int)s.az_mg, gyro, (unsigned)flags);
  if (n <= 0 || (size_t)n + 6 >= cap) return 0;
  uint16_t crc = crc16_ccitt(out + 1, (size_t)n - 1);           // everything between '$' and '*'
  int m = snprintf(out + n, cap - (size_t)n, "*%04X\n", (unsigned)crc);
  return (m == 6) ? (size_t)(n + m) : 0;
}

// Writes one v0.1 line (five fields). Acceleration in g with two decimals, exactly as v0.1 documented.
inline size_t format_v01(const Sample &s, char *out, size_t cap) {
  int n = snprintf(out, cap, "%lu,%lu,%.2f,%.2f,%.2f\n", (unsigned long)(s.t_us / 1000UL), (unsigned long)(s.ir & 0x3FFFF),
                   s.ax_mg / 1000.0, s.ay_mg / 1000.0, s.az_mg / 1000.0);
  return (n > 0 && (size_t)n < cap) ? (size_t)n : 0;
}

}  // namespace argus
