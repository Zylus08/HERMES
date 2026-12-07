"""Independent loopback public job board used by the integrated rehearsal."""

import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from hermes.opportunity_sources import Response


class PublicBoard:
    def __init__(self, records):
        self.records = records
        self.requests = []

    def __enter__(self):
        board = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                parts = urlsplit(self.path)
                assert parts.path == "/v1/boards/acme/jobs" and parse_qs(parts.query) == {"content": ["true"]}
                assert not self.headers.get("Authorization") and not self.headers.get("Cookie")
                board.requests.append(self.path)
                response = json.dumps({"jobs": board.records, "meta": {"total": len(board.records)}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)

    def fetch(self, url):
        parts = urlsplit(url)
        assert parts.scheme == "https" and parts.hostname == "boards-api.greenhouse.io"
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            connection.request("GET", parts.path + "?" + parts.query)
            result = connection.getresponse()
            return Response(result.status, result.headers.get_content_type(), result.read())
        finally:
            connection.close()
