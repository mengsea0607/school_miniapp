"""Local preview WITHOUT Telegram/aiohttp (stdlib only). Signs you in as a dev user.

    python dev_server.py [--admin | --teacher "ណុប ដេត"] [--port 8000] [--db dev.db]
Never deploy this - it skips Telegram authentication.
"""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlparse

import api
from bootstrap import HERE, open_db

INDEX = os.path.join(HERE, "webapp", "index.html")


def make_server(db, user, port=0, admin=False):
    app = api.App(db, bot_token="", admin_ids=(user["id"],) if admin else (), dev_user=user)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, status, body, ctype, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _api(self, method):
            u = urlparse(self.path)
            if method == "GET" and u.path == "/":
                return self._send(200, open(INDEX, "rb").read(), "text/html; charset=utf-8")
            body = {}
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                body = json.loads(self.rfile.read(n))
            r = api.handle(app, method, u.path, dict(parse_qsl(u.query)), body,
                           self.headers.get("X-Init-Data", ""))
            if r.filename:
                return self._send(200, r.body, r.ctype,
                                  {"Content-Disposition": f'attachment; filename="{r.filename}"'})
            self._send(r.status, json.dumps(r.body, ensure_ascii=False).encode(), "application/json")

        def do_GET(self):
            self._api("GET")

        def do_POST(self):
            self._api("POST")

    return ThreadingHTTPServer(("127.0.0.1", port), H)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--db", default="dev.db")
    ap.add_argument("--teacher", help="sign in as this teacher (name from the Excel)")
    a = ap.parse_args()
    db = open_db(a.db)
    if a.teacher:
        t = next(t for t in db.all_teachers() if t["name"] == a.teacher)
        if not t["tg_id"]:
            db.link_teacher(t["link_code"], 900001)
        user = {"id": 900001, "first_name": a.teacher}
    else:
        user = {"id": 900000, "first_name": "Admin (dev)"}
    srv = make_server(db, user, a.port, admin=not a.teacher)
    print(f"http://127.0.0.1:{a.port}  ({'teacher ' + a.teacher if a.teacher else 'admin'})")
    srv.serve_forever()
