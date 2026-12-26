"""Loopback-only face landmark processing. No image files or session storage."""
import asyncio
import math
from pathlib import Path
import threading
import webbrowser

import cv2
import mediapipe as mp
import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
import uvicorn

URL = "http://127.0.0.1:8765"
app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])


@app.get("/")
def home():
    return FileResponse(Path(__file__).with_name("Argus.html"), headers={
        "Cache-Control": "no-store", "X-Frame-Options": "DENY",
        "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src ws://127.0.0.1:8765; media-src 'self' blob:; frame-ancestors 'none'"
    })


def geometry(points, width, height):
    def distance(a, b):
        return math.hypot((points[a].x-points[b].x)*width,
                          (points[a].y-points[b].y)*height)

    def ratio(a, b, c, d):
        return distance(a, b) / max(1, distance(c, d))
    eye = (ratio(159, 145, 33, 133) + ratio(386, 374, 362, 263)) / 2
    return {"eye": round(eye, 4), "mouth": round(ratio(13, 14, 61, 291), 4)}


def process(mesh, jpeg):
    frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_REDUCED_COLOR_2)
    if frame is None or max(frame.shape) > 640:
        return {}
    result = mesh.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    faces = result.multi_face_landmarks or []
    if len(faces) != 1:
        return {"count": len(faces)}
    return {"count": 1, **geometry(faces[0].landmark, frame.shape[1], frame.shape[0])}


@app.websocket("/face")
async def analyze(ws: WebSocket):
    if ws.headers.get("origin") != URL:
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        with mp.solutions.face_mesh.FaceMesh(max_num_faces=2) as mesh:
            while True:
                frame = await ws.receive_bytes()
                await ws.send_json(await asyncio.to_thread(process, mesh, frame))
    except WebSocketDisconnect:
        pass


if __name__ == "__main__":
    print("Open", URL, "in Chrome or Edge. Press Ctrl+C here to quit.")
    threading.Timer(2.0, webbrowser.open, args=[URL]).start()
    uvicorn.run(app, host="127.0.0.1", port=8765, access_log=False, ws_max_size=200000)
