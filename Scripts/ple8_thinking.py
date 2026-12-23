"""Local thinking endpoint sharing the Stable PLE8 worker."""
import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALIAS = "Qwen4-Thinking-Q8-PLE-128K"
NO_MTP = ALIAS + "-NoMTP"
VISION = ALIAS + "-Vision"
VISION_TUNED = VISION + "-Tuned"
VISION_PDB = VISION_TUNED + "-PDB"
VISION_CPU = VISION + "-CPU"
TARGETS = {
    ALIAS: "Qwen4-Agent-Stable-128K",
    NO_MTP: NO_MTP,
    VISION: VISION,
    VISION_TUNED: VISION_TUNED,
    VISION_CPU: VISION_CPU,
}
SAMPLING = dict(temperature=1.0, top_p=0.95, top_k=20, min_p=0.0, presence_penalty=0)


def prepare(body):
    # Existing DSH conversations may still reference the former PDB ID.
    if isinstance(body, dict) and body.get("model") == VISION_PDB:
        body = dict(body, model=VISION_TUNED)
    if not isinstance(body, dict) or body.get("model") not in tuple(TARGETS):
        raise ValueError("Expected " + " or ".join(TARGETS))
    body.update(SAMPLING, model=TARGETS[body["model"]], enable_thinking=True)
    for key in ("reasoning", "reasoning_budget", "reasoning_effort"):
        body.pop(key, None)
    kw = body.get("chat_template_kwargs") or {}
    if not isinstance(kw, dict):
        raise ValueError("Invalid chat_template_kwargs")
    kw.pop("reasoning_effort", None)
    kw.update(thinking=True, enable_thinking=True)
    body["chat_template_kwargs"] = kw
    return body


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/v1/models":
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(dict(object="list", data=[
            dict(id=name, object="model", owned_by="local") for name in TARGETS])).encode())

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 64 * 1024 * 1024:
                raise ValueError("Invalid request length")
            payload = json.dumps(prepare(json.loads(self.rfile.read(size)))).encode()
        except ValueError as exc:
            return self.send_error(400, str(exc))
        conn = http.client.HTTPConnection("127.0.0.1", 18746, timeout=1800)
        try:
            try:
                conn.request("POST", self.path, payload, {"Content-Type": "application/json"})
                response = conn.getresponse()
            except (OSError, http.client.HTTPException):
                return self.send_error(502, "PLE8 unavailable")
            self.send_response(response.status)
            self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
            self.end_headers()
            while chunk := response.read1(65536):
                self.wfile.write(chunk)
        except (ConnectionError, TimeoutError, http.client.HTTPException):
            pass
        finally:
            conn.close()


def start():
    server = ThreadingHTTPServer(("127.0.0.1", 18747), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 18747), Handler).serve_forever()
