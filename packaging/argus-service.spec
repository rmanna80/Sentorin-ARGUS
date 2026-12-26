# PyInstaller spec for the bundled local service (one-folder build: a single process, so the
# desktop shell can stop it cleanly). Build with scripts\Build.ps1 or:
#   pyinstaller packaging/argus-service.spec --distpath build/service --workpath build/pyi --noconfirm
import os
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

# matplotlib must stay in: mediapipe imports it at load time.
datas = collect_data_files("mediapipe", includes=["modules/**/*", "**/*.binarypb", "**/*.tflite", "**/*.txt"])
binaries = collect_dynamic_libs("mediapipe")
hidden = ["uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto", "uvicorn.protocols.websockets.auto",
          "uvicorn.protocols.websockets.websockets_impl", "uvicorn.lifespan.on", "serial.tools.list_ports",
          "serial.tools.list_ports_windows", "reportlab.pdfbase._fontdata", "scipy.signal", "pywt"]

a = Analysis([os.path.join(SPECPATH, "argus_service_entry.py")], pathex=[os.path.join(ROOT, "service")], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["tkinter", "pytest", "playwright", "IPython", "jax", "tensorflow", "torch"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="argus-service", console=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="argus-service", upx=False)
