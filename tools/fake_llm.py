"""Фейковый OpenAI-совместимый сервер для интеграционного теста ответа ИИ."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json

class H(BaseHTTPRequestHandler):
    def _send(self, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            self._send({"data": [{"id": "qwen2.5:7b"}]})
        else:
            self.send_response(404); self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        self.rfile.read(n)
        self._send({"choices": [{"message": {"role": "assistant",
            "content": "Ответ: уклон трубопровода не менее 0,002 (СП 124.13330.2012, п. 9.6)."}}]})

    def log_message(self, *a):
        pass

HTTPServer(("127.0.0.1", 18080), H).serve_forever()
