"""A small workload with a repeatable failure for SRE investigations."""

import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path in {"/", "/health"}:
            status, body = 200, {"status": "ok"}
        elif path == "/fail":
            logging.error("Sample workload: simulated upstream dependency failure")
            status, body = 500, {"error": "simulated upstream dependency failure"}
        else:
            status, body = 404, {"error": "not found"}
        payload = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
