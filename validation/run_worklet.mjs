// Runs the app's own microphone worklet (ui/public/level-worklet.js) over 48 kHz float recordings, outside a browser.
// The worklet file is loaded unmodified; only the three globals a browser provides are supplied here.
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
const [worklet, inDir, outDir] = process.argv.slice(2);
fs.mkdirSync(outDir, { recursive: true });
let Processor = null;
const ctx = { sampleRate: 48000, currentTime: 0, AudioWorkletProcessor: class { constructor() { this.port = { postMessage: () => {} }; } },
              registerProcessor: (_n, cls) => { Processor = cls; }, Math, Float32Array };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(worklet, "utf8"), ctx);
for (const f of fs.readdirSync(inDir).filter((x) => x.endsWith(".f32")).sort()) {
  const buf = fs.readFileSync(path.join(inDir, f));
  const x = new Float32Array(buf.buffer, buf.byteOffset, buf.byteLength / 4);
  const p = new Processor(), out = [];
  p.port.postMessage = (m) => out.push([m.t, m.d, m.rms, m.peak, m.clip, m.band, m.pitch]);
  for (let i = 0; i + 128 <= x.length; i += 128) { ctx.currentTime = i / 48000; p.process([[x.subarray(i, i + 128)]]); }
  fs.writeFileSync(path.join(outDir, f.replace(".f32", ".blocks.json")), JSON.stringify(out));
}
