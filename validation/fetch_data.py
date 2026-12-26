"""Fetches the public recordings the recorded-data checks use, into validation/data/ (never committed).

Only the folders that are needed are downloaded (git sparse checkout). Nothing here is redistributed with ARGUS:
each source keeps its own licence, listed in docs/VALIDATION-RECORDED-DATA.md. Two of them (the TROIKA copy and the
MAX30102 finger recordings) carry no licence file; use them locally for checking only.

    python validation/fetch_data.py            # everything (about 0.5 GB)
    python validation/fetch_data.py pulse      # or: pulse | audio | face
"""
import shutil
import subprocess
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
SOURCES = {
    "pulse": [
        ("neurokit", "https://github.com/neuropsychology/NeuroKit.git", ["data/bio_resting_5min_100hz.csv"]),
        ("max30102-umayanga", "https://github.com/umayanga-i/Heart_pulse--MAX3010x.git", ["data/"]),
        ("heartpy", "https://github.com/paulvangentcom/heartrate_analysis_python.git", ["heartpy/data/"]),
        ("troika-udacity", "https://github.com/udacity/nd320-c4-wearable-data-project-starter.git", ["part_1/datasets/troika/training_data/"]),
        ("wfdb-python", "https://github.com/MIT-LCP/wfdb-python.git", ["sample-data/multi-segment/p000878/"]),
    ],
    "audio": [("ms-snsd", "https://github.com/microsoft/MS-SNSD.git", ["clean_test/", "noise_test/"])],
    "face": [
        ("intel-videos", "https://github.com/intel-iot-devkit/sample-videos.git",
         ["head-pose-face-detection-female.mp4", "head-pose-face-detection-male.mp4", "head-pose-face-detection-female-and-male.mp4",
          "face-demographics-walking-and-pause.mp4", "classroom.mp4"]),
        ("_opencv_extra", "https://github.com/opencv/opencv_extra.git",
         ["testdata/cv/tracking/faceocc2/data/faceocc2.webm", "testdata/cv/tracking/david/data/david.webm"]),
    ],
}


def git(*args, cwd=None):
    subprocess.run(["git", *args], cwd=cwd, check=True)


def fetch(name: str, url: str, paths: list[str]):
    dest = DATA / name
    if not dest.exists():
        git("clone", "--depth", "1", "--filter=blob:none", "--no-checkout", url, str(dest))
    git("sparse-checkout", "set", "--no-cone", *("/" + p for p in paths), cwd=dest)
    git("checkout", cwd=dest)


def main():
    wanted = sys.argv[1:] or list(SOURCES)
    DATA.mkdir(exist_ok=True)
    for group in wanted:
        for name, url, paths in SOURCES[group]:
            print(f"-- {name}: {url}")
            fetch(name, url, paths)
    extra = DATA / "_opencv_extra" / "testdata" / "cv" / "tracking"
    if extra.exists():                                    # the face script expects opencv-tracking/<clip>/data/<clip>.webm
        for clip in ("faceocc2", "david"):
            out = DATA / "opencv-tracking" / clip / "data"
            out.mkdir(parents=True, exist_ok=True)
            shutil.copy2(extra / clip / "data" / f"{clip}.webm", out / f"{clip}.webm")
    print("done:", DATA)


if __name__ == "__main__":
    main()
