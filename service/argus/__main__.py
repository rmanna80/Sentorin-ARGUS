"""Launch the ARGUS local service:  python -m argus [--port 8765] [--no-browser]

Prints one line of JSON on stdout when ready (the desktop shell reads it), then serves
until interrupted. The token is generated per launch and never written to disk or logs.
"""
from __future__ import annotations
import argparse
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="argus", description="ARGUS local service (loopback only)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="do not open the default browser")
    ap.add_argument("--data-dir", type=Path, default=None)
    ap.add_argument("--ui-dir", type=Path, default=None)
    ap.add_argument("--dev-origin", action="append", default=[], help="extra allowed origin, e.g. http://localhost:5173")
    ap.add_argument("--token-env", default="ARGUS_TOKEN", help="environment variable holding a launch token (desktop shell)")
    args = ap.parse_args(argv)

    import uvicorn
    from .api import create_app
    token = os.environ.get(args.token_env) or secrets.token_urlsafe(32)
    with socket.socket() as probe:                       # fail early and clearly when the port is taken
        if sys.platform != "win32":                      # a just-closed listener must not look like a running one
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", args.port))
        except OSError:
            print(f"Port {args.port} on 127.0.0.1 is already in use. Is ARGUS already running? Try --port {args.port + 1}.", file=sys.stderr)
            return 2
    app = create_app(port=args.port, token=token, data_dir=args.data_dir, ui_dir=args.ui_dir, extra_origins=tuple(args.dev_origin))
    url = f"http://127.0.0.1:{args.port}/#token={token}"
    logging.getLogger("uvicorn.error").setLevel(logging.WARNING)
    # access_log off: request lines would otherwise put session activity in a general log
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port, access_log=False, log_level="warning",
                                           ws_max_size=256 * 1024, timeout_graceful_shutdown=3))

    def announce():                                       # only once the socket is really accepting connections
        while not server.started:
            if server.should_exit:
                return
            time.sleep(0.05)
        print(json.dumps({"argus": "ready", "port": args.port, "url": url}), flush=True)
        if not args.no_browser:
            print("ARGUS is open in your browser. Keep this window open; press Ctrl+C here to quit.", file=sys.stderr)
            webbrowser.open(url)

    threading.Thread(target=announce, daemon=True).start()
    server.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
