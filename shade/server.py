"""Web UI for Shade. Binds to 127.0.0.1 unless SHADE_HOST says otherwise.

    python -m shade.server            # http://127.0.0.1:8765
"""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from .agent import DEFAULT_GOAL, run_claude, run_rules
from .tools import Workspace
from .weather import load_fixture

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")
SITE = os.path.join(ROOT, "data", "site_demo.json")
RECORDED = os.path.join(ROOT, "out", "report_claude.json")  # one real Claude run, recorded 2026-11-29
DAY = os.environ.get("SHADE_DAY", "2026-08-12")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}


def new_workspace():
    with open(SITE, encoding="utf-8") as f:
        site = json.load(f)
    return Workspace(site, load_fixture(), DAY)


def route(raw):
    """Request path. On Vercel every request is rewritten to /api/index?p=<original path> (see vercel.json)."""
    path, _, query = raw.partition("?")
    if path == "/api/index":
        return "/" + parse_qs(query).get("p", [""])[0].lstrip("/")
    return path


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = route(self.path)
        if path == "/api/status":
            return self._send(200, {"claude_available": bool(os.environ.get("ANTHROPIC_API_KEY")), "day": DAY,
                                    "default_goal": DEFAULT_GOAL, "recorded_claude": os.path.isfile(RECORDED)})
        if path == "/api/recorded":
            if not os.path.isfile(RECORDED):
                return self._send(404, {"error": "no recorded run"})
            with open(RECORDED, encoding="utf-8") as f:
                rep = json.load(f)
            rep["slots"] = new_workspace().slots  # the weather grid is not stored in the file; it is the same fixture
            rep["recorded"] = "2026-11-29"
            return self._send(200, rep)
        name = "index.html" if path == "/" else path.lstrip("/")
        full = os.path.normpath(os.path.join(WEB, name))
        if not full.startswith(WEB) or not os.path.isfile(full):
            return self._send(404, {"error": "not found"})
        with open(full, "rb") as f:
            self._send(200, f.read(), TYPES.get(os.path.splitext(full)[1], "application/octet-stream"))

    def do_POST(self):
        if route(self.path) != "/api/run":
            return self._send(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > 20000:
            return self._send(413, {"error": "request too large"})
        try:
            req = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        goal = str(req.get("goal") or DEFAULT_GOAL)[:1000]
        ws = new_workspace()
        try:
            if req.get("planner") == "claude":
                if not os.environ.get("ANTHROPIC_API_KEY"):
                    return self._send(400, {"error": "ANTHROPIC_API_KEY is not set; use the rule planner"})
                rep = run_claude(ws, goal)
            else:
                rep = run_rules(ws, goal)
        except Exception as e:  # surfaced in the UI, logged here
            print(f"run failed: {e!r}", file=sys.stderr)
            return self._send(500, {"error": str(e)})
        self._send(200, rep)

    def log_message(self, fmt, *args):
        sys.stderr.write("shade: " + fmt % args + "\n")


def main():
    port = int(os.environ.get("SHADE_PORT", "8765"))
    host = os.environ.get("SHADE_HOST", "127.0.0.1")
    srv = ThreadingHTTPServer((host, port), Handler)
    print(f"Shade UI on http://{host}:{port}  (planning day {DAY})")
    srv.serve_forever()


if __name__ == "__main__":
    main()
