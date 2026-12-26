# Measured performance

Measured 2026-12-24 with `python -m argus.tools.perf_check --minutes 10 --cycles 50`.

**Hardware and conditions:** 2-core x86_64 Linux container (Linux 6.18.44-fc-v5705), Python 3.12.3, CPU only.
Inputs were **simulated** at full rate (100 Hz bridge, 15 face observations/s, 20 audio blocks/s) with a deterministic
clock. This is the processing cost of the service, not an end-to-end latency on a laptop with a real camera.
Re-run the command on the target Windows laptop and replace this table before quoting numbers for it.

| Quantity | Measured | Budget (engineering target) | Within budget |
|---|---|---|---|
| Processing tick, mean | 0.396 ms | ≤ 5 ms | yes |
| Processing tick, 99th percentile | 1.845 ms | ≤ 20 ms | yes |
| Processing tick, worst | 13.888 ms | — | — |
| Share of one core used by processing | 0.8% of real time | ≤ 25 % | yes |
| Memory growth over a 580 s session | 11.2 MB | ≤ 30 MB per 10 min | yes |
| Samples kept for that session | 18560 (0.72 MB as JSON) | — | — |
| Building the review document | 183.5 ms | — | — |
| Data dropped by full buffers | 0 (deepest queue: 606 items) | 0 | yes |
| Memory growth over 50 start → withdraw cycles | 0.0 MB | ≤ 15 MB | yes |
| Threads before / after those cycles | 1 / 1 | equal | yes |
| Face model (attention variant, movement measures, two cross-check detectors), one 640x750 frame, median | 15.1 ms | ≤ 60 ms | yes |
| Face model, 95th percentile | 20.7 ms (≈ 48 frames/s sustainable) | — | — |

Re-measured after the covered-face and background-person detectors were added: the face step went from about 10 ms to about 15 ms per frame.
The container is shared, so runs vary: a second run the same day measured a 0.58 ms mean and 3.3 ms 99th-percentile tick.

In the simulated interview (`docs/VALIDATION-RECORDED-DATA.md`: real video through Chromium's test camera, all traces shown, pulse replayed at 100 Hz, same container)
camera delivery fell to about 7 frames/s part-way through three of the first eight runs: JPEG encoding with `canvas.toBlob` waits for the page's
main thread to be idle and took 60–100 ms per frame once the live view was busy. Encoding now happens in a worker thread; in the four runs since,
the page delivered 15.1–15.2 frames/s throughout with encoding at 7 ms or less.

Also observed in the browser tests (Chromium fake camera, same container): median frame-to-result latency under
500 ms is asserted; the page sends about 15 frames/s and drops frames rather than queueing when the socket backs up.

Not measured: real camera and microphone latency, WebView2, a slower laptop, sessions longer than 10 minutes, or
anything on Windows.
