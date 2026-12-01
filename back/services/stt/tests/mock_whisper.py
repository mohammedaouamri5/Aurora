"""Tiny mock of the whisper-server HTTP endpoint for local smoke tests.

Serves POST /v1/audio/transcriptions and responds like the real
whisper server does.  Usage:
    python tests/mock_whisper.py  # listens on 127.0.0.1:8889
"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)

        body = {
            "task": "transcribe",
            "language": "en",
            "text": "Hello world from mock whisper",
            "segments": [
                {"id": 0, "start": 0.0, "end": 1.1, "text": "Hello"},
                {"id": 1, "start": 1.1, "end": 2.0, "text": "world from mock"},
            ],
        }
        payload = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print("mock whisper listening on :8889")
    HTTPServer(("127.0.0.1", 8889), Handler).serve_forever()