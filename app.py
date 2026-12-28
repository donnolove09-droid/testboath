# -*- coding: utf-8 -*-
"""Web server (chuẩn thư viện, không cần cài framework) cho LQ World Chat."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from engine import Engine

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")

engine = Engine()


def _read_json(handler):
    try:
        ln = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        ln = 0
    if ln <= 0:
        return {}
    raw = handler.rfile.read(ln)
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


class Handler(BaseHTTPRequestHandler):
    server_version = "LQChat/1.0"

    def log_message(self, fmt, *args):
        pass

    # ── helpers ─────────────────────────────────────────────────────────────
    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, ctype):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ── GET ─────────────────────────────────────────────────────────────────
    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            return self._file(os.path.join(STATIC_DIR, "index.html"), "text/html; charset=utf-8")
        if path == "/health":
            return self._json(200, {"ok": True})
        if path == "/api/status":
            return self._json(200, engine.status())
        if path == "/api/accounts":
            return self._json(200, {"accounts": engine.list_accounts()})
        if path == "/api/channel/find":
            try:
                rooms = engine.find_channels()
                return self._json(200, {"ok": True, "rooms": rooms})
            except Exception as e:
                return self._json(200, {"ok": False, "error": str(e), "rooms": []})
        return self.send_error(404)

    # ── POST ────────────────────────────────────────────────────────────────
    def do_POST(self):
        path = self.path.split("?")[0]
        data = _read_json(self)

        if path == "/api/accounts/add":
            n = engine.parse_and_add(data.get("text", ""))
            started = engine.login_all() if n else 0
            if not n:
                started = engine.login_all() or 0
            return self._json(200, {"ok": True, "added": n, "started": started,
                                    "accounts": engine.list_accounts()})

        if path == "/api/accounts/delete":
            engine.delete_account(str(data.get("id", "")))
            return self._json(200, {"ok": True, "accounts": engine.list_accounts()})

        if path == "/api/accounts/login":
            ids = data.get("ids") or None
            n = engine.login_all(ids)
            return self._json(200, {"ok": True, "started": n})

        if path == "/api/accounts/clear":
            ok = engine.clear_accounts()
            return self._json(200, {"ok": ok})

        if path == "/api/channel/scan":
            try:
                res = engine.scan_channels(data.get("extra") or [])
                return self._json(200, {"ok": True, "result": res})
            except Exception as e:
                return self._json(200, {"ok": False, "error": str(e)})

        if path == "/api/channel/probe":
            try:
                msgs = engine.probe_channel(data.get("channel", ""))
                return self._json(200, {"ok": True, "count": len(msgs), "messages": msgs[:20]})
            except Exception as e:
                return self._json(200, {"ok": False, "error": str(e)})

        if path == "/api/spam/start":
            ok, msg = engine.start_spam(
                channel=data.get("channel", ""),
                texts=data.get("texts") or [],
                interval_ms=data.get("interval_ms", 1500),
                count=data.get("count", 0),
                ids=data.get("ids") or None,
            )
            return self._json(200, {"ok": ok, "msg": msg})

        if path == "/api/spam/stop":
            return self._json(200, {"ok": engine.stop_spam()})

        return self.send_error(404)


def main():
    port = int(os.environ.get("PORT", "8000"))
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print("LQ World Chat server on :%d" % port, flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
