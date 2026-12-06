"""`whisperlite gui`: a local web screen for the measure-and-recommend flow.

Standard library only. The server listens on 127.0.0.1 and the page polls
/api/state; a later step can show the same page in a pywebview window.
"""

import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources

from .app import Session


def page() -> bytes:
    return resources.files("whisperlite").joinpath("gui.html").read_bytes()


def make_handler(session: Session):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _host_ok(self):
            # only our own origin: blocks DNS rebinding from a web page
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost")

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, {"error": "forbidden"})
            if self.path in ("/", "/index.html"):
                return self._send(200, page(), "text/html; charset=utf-8")
            if self.path == "/api/state":
                return self._send(200, session.snapshot())
            self._send(404, {"error": "not found"})

        def do_POST(self):
            # JSON only: a plain HTML form on another site cannot send this type
            if not self._host_ok() or not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self._send(403, {"error": "forbidden"})
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            try:
                if self.path == "/api/check":
                    session.check()
                elif self.path == "/api/prepare":
                    session.prepare_sample()
                elif self.path == "/api/start":
                    session.start(body.get("accuracy", "balanced"), body.get("speed", "none"))
                elif self.path == "/api/cancel":
                    session.cancel()
                else:
                    return self._send(404, {"error": "not found"})
            except (RuntimeError, ValueError) as e:
                return self._send(409, {"error": str(e)})
            self._send(200, session.snapshot())

    return Handler


def serve(session=None, port=0, open_browser=True, host="127.0.0.1"):
    """Start the server; returns (server, url). port=0 picks a free port.

    host stays 127.0.0.1 except inside a container, where 0.0.0.0 lets the
    published port reach it; requests must still name localhost (_host_ok).
    """
    session = session or Session()
    server = ThreadingHTTPServer((host, port), make_handler(session))
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=session.check, daemon=True).start()
    if open_browser:
        webbrowser.open(url)
    return server, url


def main(args):
    session = Session(reference=args.reference, sample=args.sample, threads=args.threads)
    server, url = serve(session, args.port, not args.no_browser, args.host)
    print(f"WhisperLite 화면: {url}  (끝내려면 Ctrl+C)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        session.cancel()
    finally:
        server.server_close()
