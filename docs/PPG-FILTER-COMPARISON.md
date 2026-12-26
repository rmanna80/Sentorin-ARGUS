# Pulse filter comparison

Produced by `python -m argus.tools.eval_ppg_filters`. **Synthetic data only**: a clean pulse wave plus a motion
artifact that is partly a filtered mix of the acceleration axes and partly uncorrelated. Three 60 s runs per
condition. Each candidate is compared on its own with the shipped estimator; none is combined.

| Condition | Method | Available | Rate MAE (bpm) | Rate p95 (bpm) | Beat timing median (ms) | Missed beats | Extra beats | CPU ms per signal-s |
|---|---|---|---|---|---|---|---|---|
| Still hand | Simple estimator (shipped) | 100% | 0.04 | 0.07 | 5.2 | 0% | 0% | 0.00 |
| Still hand | Simple, motion gate off | 100% | 0.04 | 0.07 | 5.2 | 0% | 0% | 0.00 |
| Still hand | Accelerometer NLMS, gate off | 100% | 0.57 | 1.46 | 30.0 | 0% | 0% | 1.16 |
| Still hand | Wavelet denoise, gate off | 100% | 0.06 | 0.09 | 4.7 | 0% | 0% | 0.27 |
| Still hand | Simple + Kalman rate smoothing | 100% | 0.71 | 1.30 | 5.2 | 0% | 0% | 0.00 |
| Intermittent motion | Simple estimator (shipped) | 28% | 0.05 | 0.07 | 10.7 | 0% | 8% | 0.00 |
| Intermittent motion | Simple, motion gate off | 71% | 0.94 | 3.52 | 10.7 | 0% | 8% | 0.00 |
| Intermittent motion | Accelerometer NLMS, gate off | 40% | 0.82 | 3.17 | 178.7 | 0% | 14% | 1.16 |
| Intermittent motion | Wavelet denoise, gate off | 73% | 0.96 | 3.28 | 10.2 | 0% | 8% | 0.01 |
| Intermittent motion | Simple + Kalman rate smoothing | 89% | 1.76 | 4.73 | 10.7 | 0% | 8% | 0.00 |
| Strong motion | Simple estimator (shipped) | 28% | 0.05 | 0.07 | 24.8 | 0% | 17% | 0.00 |
| Strong motion | Simple, motion gate off | 49% | 0.99 | 5.40 | 24.8 | 0% | 17% | 0.00 |
| Strong motion | Accelerometer NLMS, gate off | 34% | 0.47 | 1.56 | 178.0 | 0% | 16% | 1.14 |
| Strong motion | Wavelet denoise, gate off | 50% | 1.25 | 5.66 | 24.1 | 0% | 16% | 0.01 |
| Strong motion | Simple + Kalman rate smoothing | 89% | 1.76 | 4.73 | 24.8 | 0% | 17% | 0.00 |

Step response (72 -> 82 bpm), time to reach 90% of the step: simple 4.0 s, with Kalman smoothing 8.5 s.

**Reading it.** With the motion gate on, the shipped estimator stays within 0.05 bpm and simply declines to report
during movement (28 % available). Turning the gate off raises availability but lets errors of 3–5 bpm through.
The accelerometer-assisted filter lowered rate error under strong motion but shifted beat timing by about 180 ms
and added error on a still hand. Wavelet denoising changed little. Kalman smoothing fills gaps but doubles the
response time to a real change and reports through motion it has not seen. **Decision: none is enabled.** Revisit
with recorded sensor data; a real finger's motion artifact is not this model.
