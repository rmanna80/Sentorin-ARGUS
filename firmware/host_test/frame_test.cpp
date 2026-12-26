// Host-side check of the firmware's line encoder: prints A2 and v0.1 lines for fixed samples.
// tests/test_firmware_frames.py compiles this with g++ and feeds the output to the Python parser.
#include "../argus-bridge/include/argus_frame.h"

int main() {
  char line[argus::MAX_LINE];
  argus::Sample s{};
  s.seq = 65535; s.t_us = 4294967295UL; s.red = 120000; s.ir = 131072;
  s.ax_mg = -512; s.ay_mg = 4; s.az_mg = 1001; s.gx_cdps = 125; s.gy_cdps = -3050; s.gz_cdps = 0;
  s.has_red = true; s.has_gyro = true; s.flags = argus::FLAG_CONTACT;
  if (!argus::format_a2(s, line, sizeof line)) return 1;
  fputs(line, stdout);
  s.seq = 0; s.t_us = 10000; s.ir = 50000; s.has_red = false; s.has_gyro = false; s.flags = 0;
  s.ax_mg = 10; s.ay_mg = 30; s.az_mg = 990;
  if (!argus::format_a2(s, line, sizeof line)) return 1;
  fputs(line, stdout);
  s.t_us = 12540000; s.ir = 45329;
  if (!argus::format_v01(s, line, sizeof line)) return 1;
  fputs(line, stdout);
  // widest possible line must fit the buffer and the documented 86-byte bound
  s.seq = 65535; s.t_us = 4294967295UL; s.red = 262143; s.ir = 262143; s.ax_mg = -32768; s.ay_mg = -32768; s.az_mg = -32768;
  s.gx_cdps = -250000; s.gy_cdps = -250000; s.gz_cdps = -250000; s.has_red = true; s.has_gyro = true; s.flags = 0x07;
  size_t n = argus::format_a2(s, line, sizeof line);
  if (!n) return 1;
  fputs(line, stdout);
  printf("LEN %zu\n", n);
  char tiny[20];
  printf("TINY %zu\n", argus::format_a2(s, tiny, sizeof tiny));
  return 0;
}
