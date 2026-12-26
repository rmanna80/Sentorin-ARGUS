# Models, data and third-party code

## What is included

| Component | Source | Licence | Notes |
|---|---|---|---|
| Face landmarks: MediaPipe FaceMesh, attention model (`face_landmark_with_attention.tflite`: refined eyes and lips, iris centres) | Python package `mediapipe==0.10.21`, model files bundled inside the package | Apache-2.0 | Runs on CPU. Nothing is downloaded at run time. Outputs landmark geometry only; no identity, no emotion. The facial movement measures are plain distances between these landmarks; no second model is involved |
| Face detectors: MediaPipe BlazeFace, short-range and full-range | same package, bundled | Apache-2.0 | Second opinion for the mesh: is the tracked face really a face (covered-face check), and is anyone else in view. Produce boxes and a score only; no identity, no attributes |
| OpenCV | `opencv-contrib-python==4.11.0.86` | Apache-2.0 | JPEG decode, colour conversion |

No other model is included. No learned, combined or predictive score exists in this build.

## What is not included, and why

| Item | Status |
|---|---|
| Speech-to-text (Whisper or equivalent) | Not installed and not wired in. The app shows the option as unavailable. Adding it needs a local engine, a model file whose source and licence you record here, a separate consent, and an audio-sample path to the service |
| Facial emotion or expression classification (any model that outputs “angry”, “afraid”, “happy” and the like) | **Excluded by design.** Facial movement is reported as movement. The evidence does not support reading a specific feeling from a facial configuration, and a label of that kind next to a prompt would work as a suspicion score |
| OpenFace action units, calibrated gaze (point of regard), CNN-LSTM facial-motion analysis | Not started. The landmark-distance measures in `ALGORITHMS.md` are not action-unit coding and not calibrated gaze. Each needs a licence check and timing/label validation first, and would stay experimental |
| MDPE, GAME, DDPM, MuDD, WESAD | **Not verified and not used.** Their identity, licences, modalities, labels and applicability have not been checked. WESAD-style stress labels are not evidence of concealed knowledge and must not be used as such |
| OwenYeatman0/Lie_Detection, AbhirajSrivastav/Lie-Detector, DheerajDinesh/Lie-Detector, any “DeceptionDetection” repository | **Not verified and not used.** Nothing was checked to exist, and no code was read or copied from them |

ARGUS has no target for truthfulness, deception, concealment, guilt, intent or emotion, and `fusion.define_target` rejects one.

## If a model is ever trained

The only target sketched so far is participant-reported task effort from explicitly collected ratings. Before any
such model ships: split by participant (GroupKFold or equivalent) so no person, session, overlapping window or
repeated stimulus crosses a split; tune and calibrate inside training folds only; report uncertainty by resampling
participants; for continuous ratings report error measures, for classification AUC, F1, EER, Brier score and
reliability plots; include rejection and coverage rates; compare raw vs personalised features, single modalities vs
combined, and equal vs quality-aware weighting; evaluate protocol changes separately from model changes; check
performance and missingness across lighting, movement, devices and voluntarily provided subgroups. Never infer
demographics from the camera. A weighted average is not a calibrated probability.
