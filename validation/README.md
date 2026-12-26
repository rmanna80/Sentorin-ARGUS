# Recorded-data checks

These scripts replay public recordings of real people through the processors ARGUS ships, and drive one simulated
interview through the real app. What was found is in [`docs/VALIDATION-RECORDED-DATA.md`](../docs/VALIDATION-RECORDED-DATA.md).

- `fetch_data.py` downloads the recordings into `validation/data/`. **Never commit that folder or `validation/work/`**
  (both are in `.gitignore`): the recordings belong to their publishers and two sets have no licence file.
- `ref_*.py` and `sim_assets.py` need a separate Python environment with `neurokit2`, `scipy`, `webrtcvad-wheels`,
  `numpy` and `opencv-python-headless`. They compute references and build test files; nothing in ARGUS imports them.
- `run_*.py`, `sim_interview.py` and `check_interview.py` run in the product environment.
- `nexus_link_e2e.py` runs the simulated interview for a case in a NEXUS test stack (NEXUS repository: `scripts/e2e_stack.sh start`), sends its interview record from the ARGUS page and checks what NEXUS holds. See `docs/NEXUS-LINK.md`.
- Treat downloaded files as untrusted: run Python that reads them with `-I`, from outside the data folders.
- `results/*.json` hold the latest numbers. They are tuned-and-scored on the same recordings: optimistic.

None of this is physical verification. No camera, microphone or sensor was attached.
