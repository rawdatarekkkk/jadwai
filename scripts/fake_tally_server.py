"""A local fake Tally for trying the JadwAI <-> Tally connection without the real Tally.

Run from the repo root:
    backend/.venv/bin/python scripts/fake_tally_server.py --web http://127.0.0.1:5181
Then start the API with
    JADWAI_TALLY_BASE_URL=http://127.0.0.1:8099/api JADWAI_TALLY_PARTNER_ID=partner-1 JADWAI_TALLY_PARTNER_SECRET=s3cret
and open http://127.0.0.1:8099/connect in a browser: it plays Tally's administrator choosing JadwAI and
redirects to JadwAI's /connect/tally page with a fresh one-time code. Every email ending in
@uni.test, or containing "+", counts as a Tally account.
"""
import argparse
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from tests.fake_tally import FakeTally  # noqa: E402


class Everyone(dict):
    def __contains__(self, email):
        return email.endswith("@uni.test") or "+" in email


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--web", default="http://127.0.0.1:5181", help="JadwAI website address")
    args = parser.parse_args()
    host = f"http://127.0.0.1:{args.port}"
    fake = FakeTally(host=host)
    fake.people = Everyone()

    class Handler(BaseHTTPRequestHandler):
        def respond(self, status, body=b"", headers=()):
            self.send_response(status)
            for k, v in headers:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def run(self):
            if self.path == "/connect":
                code = uuid.uuid4().hex
                fake.codes[code] = "giu"
                return self.respond(302, headers=[("Location", f"{args.web}/connect/tally?code={code}&university=giu")])
            if self.path.startswith("/admin/planner"):
                linked = ", ".join(fake.links) or "none"
                return self.respond(200, f"<h1>Fake Tally</h1><p>Linked universities: {linked}</p>".encode(), [("Content-Type", "text/html")])
            length = int(self.headers.get("Content-Length") or 0)
            request = httpx.Request(self.command, f"{host}{self.path}", headers=dict(self.headers), content=self.rfile.read(length))
            response = fake.handle(request)
            print(self.command, self.path, response.status_code, flush=True)
            self.respond(response.status_code, response.content, [("Content-Type", response.headers.get("content-type", "application/json"))])

        do_GET = do_POST = do_PUT = do_DELETE = run

        def log_message(self, *args):
            pass

    print(f"Fake Tally on {host} (connect: {host}/connect)", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
