// Reduces microphone audio to ~50 ms level blocks inside the audio thread.
// Only these five numbers per block leave this file: rms, peak, clipped fraction, speech-band ratio, and how
// periodic the block is at voice pitch (0-1). Raw audio is never posted, stored or sent anywhere.
//
// The pitch-periodicity number was added after testing on real recordings: keyboard typing, chewing and a copy
// machine were being counted as the participant's voice. A voice repeats itself 75-400 times a second; those
// sounds do not. The number cannot be turned back into audio or words.
class LevelProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.target = Math.round(sampleRate * 0.05);
    this.n = 0; this.sum = 0; this.peak = 0; this.clip = 0; this.band = 0;
    // 300-3400 Hz band: one-pole high-pass then one-pole low-pass (cheap, adequate for an energy ratio)
    this.hpA = Math.exp(-2 * Math.PI * 300 / sampleRate);
    this.lpA = Math.exp(-2 * Math.PI * 3400 / sampleRate);
    this.hpPrevIn = 0; this.hpPrevOut = 0; this.lpPrev = 0;
    // pitch periodicity: the signal averaged down to about 8 kHz, last two blocks kept
    this.dec = Math.max(1, Math.round(sampleRate / 8000));
    this.fsd = sampleRate / this.dec;
    this.lagLo = Math.floor(this.fsd / 400); this.lagHi = Math.ceil(this.fsd / 75);
    this.blockD = Math.round(this.target / this.dec);
    this.ring = new Float32Array(this.blockD + this.lagHi + 8);
    this.decSum = 0; this.decN = 0;
  }
  // Largest normalised autocorrelation of the newest block over lags of 2.5-13 ms (75-400 Hz).
  periodicity() {
    const x = this.ring, n = this.blockD, off = x.length - n;
    let mean = 0;
    for (let i = 0; i < x.length; i++) mean += x[i];
    mean /= x.length;
    let e0 = 0;
    for (let i = 0; i < n; i++) { const a = x[off + i] - mean; e0 += a * a; }
    if (e0 <= 0) return 0;
    let best = 0;
    for (let lag = this.lagLo; lag <= this.lagHi; lag++) {
      let num = 0, e1 = 0;
      for (let i = 0; i < n; i++) { const a = x[off + i] - mean, b = x[off + i - lag] - mean; num += a * b; e1 += b * b; }
      if (e1 > 0) { const r = num / Math.sqrt(e0 * e1); if (r > best) best = r; }
    }
    return Math.min(1, best);
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      const x = ch[i];
      const hp = this.hpA * (this.hpPrevOut + x - this.hpPrevIn);
      this.hpPrevIn = x; this.hpPrevOut = hp;
      this.lpPrev = (1 - this.lpA) * hp + this.lpA * this.lpPrev;
      const a = Math.abs(x);
      this.sum += x * x; this.band += this.lpPrev * this.lpPrev;
      if (a > this.peak) this.peak = a;
      if (a >= 0.99) this.clip++;
      this.decSum += x;
      if (++this.decN >= this.dec) {
        this.ring.copyWithin(0, 1); this.ring[this.ring.length - 1] = this.decSum / this.decN;
        this.decSum = 0; this.decN = 0;
      }
      if (++this.n >= this.target) {
        this.port.postMessage({
          // block end on the AUDIO clock (ms): immune to main-thread stalls; the service maps it onto the session clock
          t: 1000 * (currentTime + (i + 1) / sampleRate),
          d: 1000 * this.n / sampleRate, rms: Math.sqrt(this.sum / this.n), peak: this.peak,
          clip: this.clip / this.n, band: this.sum > 0 ? Math.min(1, this.band / this.sum) : 0,
          pitch: this.periodicity(),
        });
        this.n = 0; this.sum = 0; this.peak = 0; this.clip = 0; this.band = 0;
      }
    }
    return true;
  }
}
registerProcessor("argus-level", LevelProcessor);
