"""Machine-readable reason codes with the plain-language text shown to users.

Every unavailable or limited measurement carries one or more of these codes
from capture through export, so the UI, CSV, JSON and PDF explain it identically.
"""
REASONS: dict[str, str] = {
    # selection / consent
    "not_selected": "This input was not selected for the session.",
    "not_consented": "Consent did not cover this input.",
    "feature_disabled": "This measurement is disabled in this build.",
    # device state
    "no_device": "No device is connected for this input.",
    "device_error": "The device reported an error.",
    "permission_denied": "Permission to use the device was denied or lost.",
    "channel_interrupted": "The device stopped sending data. Retry the channel to restart it.",
    "stale": "The most recent data is too old to use.",
    "capture_paused": "Capture was paused.",
    "operator_speaking": "The operator marked this stretch as their own voice.",
    "collecting": "Still collecting enough data for the first estimate.",
    "timing_gap": "Samples arrived with gaps or irregular timing.",
    "low_rate": "The effective sampling or frame rate was too low.",
    "timebase_reset": "The device clock restarted; the window spans the reset.",
    # pulse
    "poor_contact": "Sensor contact looks poor (signal level out of range).",
    "clipping": "The signal is clipping at the sensor's limit.",
    "flatline": "The signal is flat; no pulse waveform is visible.",
    "weak_signal": "The pulse waveform is too small relative to the signal level.",
    "unstable_signal": "The pulse signal changed size abruptly, as it does when the finger shifts on the sensor.",
    "motion": "Movement exceeded the limit for a usable reading.",
    "irregular": "No clear repeating pulse pattern was found.",
    # camera
    "no_face": "No face was tracked.",
    "multiple_faces": "More than one face was in view, including anyone in the background, so face readings were suppressed.",
    "low_light": "The image was too dark or too bright.",
    "pose_out_of_range": "The head was turned too far from the camera.",
    "head_angle_changed": "The head was at a different angle than during the baseline, which shifts face measurements on its own.",
    "occluded": "Part of the face looked covered, or the eye and mouth landmarks were not reliable.",
    "face_too_small": "The face was too small in the picture to measure reliably.",
    "face_service_unavailable": "The local face processor is unavailable.",
    # audio
    "audio_clipping": "The microphone signal was clipping.",
    "audio_silent": "The microphone delivered digital silence.",
    "transcription_disabled": "Transcription was not enabled for this session.",
    "model_missing": "The local speech model is not installed.",
    # baseline / comparison
    "baseline_unavailable": "No usable baseline exists for this measurement.",
    "baseline_insufficient_time": "The baseline did not run long enough.",
    "baseline_insufficient_samples": "Too few accepted samples in the baseline.",
    "baseline_low_coverage": "Too little of the baseline window was usable.",
    "baseline_unstable": "The baseline varied too much to serve as a reference.",
    "insufficient_coverage": "Too little of this window was usable.",
    "insufficient_samples": "Too few accepted samples in this window.",
    "event_shorter_than_window": "The prompt was shorter than this measurement's analysis window.",
    "scale_unstable": "Baseline variation was too small or too uncertain to standardize the change.",
    "skipped": "The prompt was skipped.",
    "unknown": "Not recorded in the source file.",
    # gated features
    "not_validated": "Not enabled: this measurement has not been validated against a reference.",
    "spo2_requirements": "Not available: needs red + infrared acquisition, a calibration curve and reference verification.",
}


def explain(code: str) -> str:
    return REASONS.get(code, code.replace("_", " ").capitalize() + ".")


# What the operator can do about it. Shown with "Insufficient signal" and in the baseline review.
RECOVERY: dict[str, str] = {
    "no_device": "Connect the device, then retry that input from the device list.",
    "device_error": "Reconnect the device, then retry that input.",
    "permission_denied": "Allow the device in the browser and in Windows privacy settings, then retry it.",
    "channel_interrupted": "Reconnect the device and choose Retry for that input.",
    "stale": "Check the device is still connected and the window is in front; retry the input if it does not recover.",
    "low_rate": "Close other apps using the camera or processor, or lower the camera load.",
    "timing_gap": "Check the USB cable and port; avoid hubs. Retry the pulse input.",
    "poor_contact": "Rest a fingertip flat on the sensor with light, steady pressure.",
    "clipping": "Ease the pressure on the sensor or shade it from bright light.",
    "flatline": "Reseat the finger on the sensor; check the sensor wiring.",
    "weak_signal": "Warm the hand and reseat the finger with light, steady pressure.",
    "unstable_signal": "Keep the finger still and resting on the sensor; re-seat it if this keeps happening.",
    "motion": "Rest the hand on the table and keep it still.",
    "irregular": "Keep still for a few seconds with steady pressure on the sensor.",
    "no_face": "Centre one face in the camera view, facing the camera.",
    "multiple_faces": "Only the participant should be in the camera view.",
    "low_light": "Light the face evenly from the front; avoid a bright window behind.",
    "pose_out_of_range": "Face the camera directly.",
    "head_angle_changed": "Read this change with care, or repeat the prompt with the head as it was during the baseline.",
    "occluded": "Uncover the eyes and mouth (hands, hair, mask).",
    "face_too_small": "Move closer to the camera or raise its resolution.",
    "face_service_unavailable": "Restart ARGUS; if it persists, run scripts\\Repair.ps1.",
    "audio_clipping": "Lower the microphone input level in Windows sound settings.",
    "audio_silent": "Unmute the microphone and choose the right input in Windows sound settings.",
    "baseline_unavailable": "Run the baseline again: Retry or Extend when prompted.",
    "baseline_insufficient_time": "Let the baseline run to the end instead of skipping it.",
    "baseline_insufficient_samples": "Fix the cause shown for that input, then retry or extend the baseline.",
    "baseline_low_coverage": "Fix the cause shown for that input, then retry or extend the baseline.",
    "baseline_unstable": "Repeat the baseline while sitting still and quiet.",
    "event_shorter_than_window": "Use longer prompts if you need this measurement (at least twice its analysis window).",
    "insufficient_coverage": "Fix the cause shown for that input and repeat the prompt.",
    "capture_paused": "Avoid pausing during prompts you want measured.",
    "operator_speaking": "Release the marker as soon as you stop speaking, so the participant's answer is measured.",
    "skipped": "Let the prompt run instead of skipping it.",
}


def recover(code: str) -> str | None:
    return RECOVERY.get(code)
