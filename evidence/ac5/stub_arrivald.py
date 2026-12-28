#!/usr/bin/env python3
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_GET(self):
        if self.path.startswith("/healthz"):
            return self._send(200, {"status": "ok", "service": "arrivald"})
        if self.path.startswith("/outbox"):
            return self._send(200, {"events": [], "count": 0})
        if self.path.startswith("/arrivals/"):
            return self._send(200, {"id": "X", "train_no": "KX", "arrive_seq": 0, "wagons": [], "plans": []})
        if self.path.startswith("/plans/"):
            return self._send(200, {"plan_id": "X", "status": "issued", "items": [], "compensations": [], "plan_hash": "0"})
        return self._send(404, {"error": "not_found"})
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        self._send(201, {"ok": True, "plan_id": "X", "arrival_id": "X", "id": "X", "items": [], "status": "issued", "plan_hash": "0", "version": 1})
    def do_PUT(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        self._send(200, {"ok": True, "plan_hash": "0"})

HTTPServer(("0.0.0.0", 8081), H).serve_forever()
