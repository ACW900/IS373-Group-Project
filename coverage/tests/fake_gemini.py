"""A FAKE Gemini server for testing the plumbing without a key or internet.

It mimics the response *shapes* of the real API. The embeddings are random
hash-based numbers and the "answers" are canned. Never use it for the demo:
it proves the wiring works, not that RAG works.

    python3 tests/fake_gemini.py 8099
    GEMINI_API_KEY=fake GEMINI_BASE_URL=http://127.0.0.1:8099/v1beta/models/ python3 app.py
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIM_DEFAULT = 768
STATE = {"fail_next_429": 0, "require_nested": False, "calls": []}


def fake_vector(text: str, dim: int) -> list[float]:
    out, seed = [], text.encode()
    while len(out) < dim:
        seed = hashlib.sha256(seed).digest()
        out.extend((b - 127.5) / 127.5 for b in seed)
    return out[:dim]


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        STATE["calls"].append(self.path)
        if self.headers.get("x-goog-api-key") != "fake":
            return self._send(403, {"error": {"code": 403, "message": "API key not valid."}})
        if STATE["fail_next_429"] > 0:
            STATE["fail_next_429"] -= 1
            return self._send(429, {"error": {"code": 429, "message": "Resource exhausted (fake)",
                                              "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "1s"}]}})
        if self.path.endswith(":batchEmbedContents"):
            embeddings = []
            for req in body["requests"]:
                if STATE["require_nested"] and "embedContentConfig" not in req:
                    return self._send(400, {"error": {"code": 400, "message": 'Invalid JSON payload received. Unknown name "taskType"'}})
                cfg = req.get("embedContentConfig", req)
                dim = cfg.get("outputDimensionality", DIM_DEFAULT)
                embeddings.append({"values": fake_vector(req["content"]["parts"][0]["text"], dim)})
            return self._send(200, {"embeddings": embeddings})
        if self.path.endswith(":generateContent"):
            # graph extraction: one canned fact per passage, linked to the "Membership Committee"
            prompt = body["contents"][0]["parts"][0]["text"]
            ids = re.findall(r"^\[([\w.-]+#\d+)\]", prompt, re.M)
            triples = [{"subject": "Membership Committee", "relation": "reviews", "object": f"topic {cid}", "chunk": cid}
                       for cid in ids]
            triples.append({"subject": "x", "relation": "y", "object": "z", "chunk": "ghost#1"})  # must be dropped
            text = "```json\n" + json.dumps({"triples": triples}) + "\n```"
            return self._send(200, {"candidates": [{"content": {"parts": [{"text": text}], "role": "model"}}]})
        if ":streamGenerateContent" in self.path:
            prompt = body["contents"][0]["parts"][0]["text"]
            ids = re.findall(r"^\[([\w.-]+#\d+)\]", prompt, re.M)
            if not ids:
                words = "This is a fake answer with no sources to cite.".split(" ")
            elif "president" in prompt.lower() or "final exam" in prompt.lower():
                words = "I don't know based on these sources.".split(" ")
            else:
                words = (f"This fake answer cites a real retrieved chunk [{ids[0]}] and an invented one [nope#99].").split(" ")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for i, w in enumerate(words):
                chunk = {"candidates": [{"content": {"parts": [{"text": w + (" " if i < len(words) - 1 else "")}], "role": "model"}}]}
                if i == len(words) - 1:
                    chunk["candidates"][0]["finishReason"] = "STOP"
                    chunk["usageMetadata"] = {"promptTokenCount": len(prompt) // 4, "candidatesTokenCount": len(words)}
                self.wfile.write(f"data: {json.dumps(chunk)}\r\n\r\n".encode())
                self.wfile.flush()
                time.sleep(0.03)
            return
        self._send(404, {"error": {"code": 404, "message": "not found"}})


def start(port: int = 0) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    srv = start(int(sys.argv[1]) if len(sys.argv) > 1 else 8099)
    print(f"fake Gemini on http://127.0.0.1:{srv.server_address[1]}/v1beta/models/")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
