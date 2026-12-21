"""Faux serveur compatible OpenAI (vLLM) pour les tests : aucun GPU, aucun réseau.

Un vrai serveur HTTP local, interrogé par le vrai SDK `openai` : on teste donc
la sérialisation des requêtes, les en-têtes et le flux SSE de bout en bout.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeOpenAIServer:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.mode = "ok"          # ok | slow | error500 | error400 | error429
        self.reply = "Réponse de test."
        self.delay = 2.0
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # silence
                pass

            def _json(self, obj):
                payload = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                server.requests.append({"path": self.path, "body": body,
                                        "headers": {k.lower(): v for k, v in self.headers.items()}})
                if server.mode == "slow":
                    time.sleep(server.delay)
                if server.mode in ("error500", "error400", "error429"):
                    code = int(server.mode[-3:])
                    payload = json.dumps({"error": {"message": "erreur simulée"}}).encode()
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                if self.path.endswith("/embeddings"):
                    # Vecteur déterministe, non normalisé (le client normalise).
                    data = [{"object": "embedding", "index": i,
                             "embedding": [float(len(t)), 1.0, 0.0]}
                            for i, t in enumerate(body["input"])]
                    return self._json({"object": "list", "model": body["model"], "data": data})
                if self.path.endswith("/rerank"):
                    words = set(body["query"].lower().split())
                    results = [{"index": i, "relevance_score":
                                min(1.0, len(words & set(d.lower().split())) / max(len(words), 1))}
                               for i, d in enumerate(body["documents"])]
                    results.sort(key=lambda r: -r["relevance_score"])
                    return self._json({"id": "r", "model": body["model"], "results": results,
                                       "usage": {"prompt_tokens": 1, "total_tokens": 1}})
                if body.get("stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    text = server.reply
                    for i in range(0, len(text), 3):
                        chunk = {"id": "c", "object": "chat.completion.chunk", "created": 0,
                                 "model": body["model"],
                                 "choices": [{"index": 0, "delta": {"content": text[i:i + 3]},
                                              "finish_reason": None}]}
                        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.write(b"data: [DONE]\n\n")
                    return
                payload = json.dumps({
                    "id": "c", "object": "chat.completion", "created": 0, "model": body["model"],
                    "choices": [{"index": 0, "finish_reason": "stop",
                                 "message": {"role": "assistant", "content": server.reply}}],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.base_url = f"http://127.0.0.1:{self._httpd.server_address[1]}/v1"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._httpd.shutdown()
        self._httpd.server_close()
