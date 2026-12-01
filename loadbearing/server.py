"""Local web view: python -m loadbearing serve  ->  http://127.0.0.1:8765

Standard library only. Every request opens the Relate store read-only, so
the page always shows the graph as the last `loadbearing load` left it.
"""

from __future__ import annotations

import datetime as dt
import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import graph

PAGE = Path(__file__).resolve().parent / "web" / "index.html"


def _default(o):
    if isinstance(o, (dt.date, dt.datetime)):
        return o.isoformat()
    raise TypeError(type(o).__name__)


def make_handler(store):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the terminal quiet
            pass

        def _send(self, code, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, default=_default).encode(), "application/json")

        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path in ("/", "/index.html"):
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if not url.path.startswith("/api/"):
                return self._json({"error": "not found"}, 404)
            try:
                on = dt.date.fromisoformat(q.get("on") or dt.date.today().isoformat())
                conn = graph.connect(store, read_only=True)
                try:
                    name = url.path[5:]
                    if name == "graph":
                        return self._json(graph.overview(conn))
                    if name == "check":
                        return self._json(graph.check(conn, q["id"], q.get("action", "delete"), on))
                    if name == "lint":
                        return self._json(graph.lint(conn, on))
                    if name == "cleanup":
                        return self._json(graph.cleanup(conn, on))
                    if name == "agenda":
                        return self._json(graph.agenda(conn, on, int(q.get("days", 120))))
                    return self._json({"error": f"unknown endpoint {name}"}, 404)
                finally:
                    conn.close()
            except KeyError as exc:
                return self._json({"error": f"unknown or missing: {exc}"}, 400)
            except ValueError as exc:
                return self._json({"error": str(exc)}, 400)

    return Handler


class LocalServer(ThreadingHTTPServer):
    # Never share a port with another process: on Windows SO_REUSEADDR lets two
    # servers bind the same port and requests go to either one.
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def serve(store=graph.DEFAULT_STORE, port=8791):
    httpd = LocalServer(("127.0.0.1", port), make_handler(store))
    print(f"Loadbearing on http://127.0.0.1:{port}  (store: {store})  Ctrl+C to stop", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
