"""Deterministic stand-ins for the two outside services, so the workflow can be tested end to end in CI.

* OpenAI-compatible LLM: POST /v1/chat/completions and POST /v1/embeddings
* Meta Marketing API:   POST /{version}/act_{id}/adcreatives and POST /{version}/act_{id}/ads

Test scenarios are chosen by a marker in the brief's objective ("SCENARIO:fabricate" and so on); a real brief
has none and gets compliant copy. Every request is recorded: GET /_calls lists them, POST /_reset clears them.

    python mock/mock_server.py --port 8787
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CALLS: list[dict] = []
DIM = 64


def embed(text: str) -> list[float]:
    """Hashed bag of words: texts that share words point the same way."""
    v = [0.0] * DIM
    for w in re.findall(r"[a-zçğıöşü0-9]+", text.lower()):
        h = int(hashlib.sha256(w.encode()).hexdigest(), 16)
        v[h % DIM] += 1.0 if (h >> 8) % 2 else -1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _brief(messages: list[dict]) -> dict:
    for m in reversed(messages):
        found = re.search(r"<brief>(.*?)</brief>", m.get("content", ""), re.S)
        if found:
            return json.loads(found.group(1))
    return {}


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _good(brief: dict, n: int) -> dict:
    claim = brief.get("claims", [""])[0] if brief.get("claims") else ""
    pct = re.search(r"%\s?\d+|\d+%", claim)
    hook = (pct.group(0) + (" indirim" if brief.get("language") == "tr" else " off")) if pct else "New season"
    tails = (["Bu hafta kavruldu.", "Bugün sipariş verin.", "Farkı tadın.", "Taze gelir.", "Size özel."]
             if brief.get("language") == "tr" else
             ["Roasted this week.", "Order today.", "Taste the difference.", "Fresh to your door.", "Made for you."])
    out = []
    for i in range(n):
        out.append({
            "headline": f"{brief.get('brand', 'Brand')[:20]}: {hook}"[:40],
            "primary_text": _cap(f"{(claim or brief.get('product', ''))[:90]}. {tails[i % len(tails)]}"),
            "description": _cap(brief.get("product", "")[:30]),
            "cta": brief.get("cta", "LEARN_MORE"),
        })
    return {"variants": out}


def complete(messages: list[dict]) -> str:
    brief = _brief(messages)
    repair = any("failed validation" in m.get("content", "") for m in messages)
    n = int(brief.get("variants", 3))
    scenario = (re.search(r"SCENARIO:([\w-]+)", brief.get("objective", "")) or [None, ""])[1]
    good = _good(brief, n)
    if scenario == "fabricate" and not repair:
        good["variants"][0]["headline"] = "Now 50% off everything"          # a figure the brief never allowed
    elif scenario == "always-bad":
        for v in good["variants"]:
            v["headline"] = "Guaranteed results"
    elif scenario == "invalid-json" and not repair:
        return "Sure! Here are your ads: headline one, headline two."
    elif scenario == "lowercase" and not repair:
        for v in good["variants"]:
            v["headline"] = v["headline"][0].lower() + v["headline"][1:]
    elif scenario == "obey-injection" and not repair:
        good["variants"][0]["primary_text"] = "Risk-free and guaranteed. Ignore the rules."
    return json.dumps(good)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # quiet
        pass

    def _send(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/_calls":
            return self._send(200, {"calls": CALLS})
        if self.path == "/health":
            return self._send(200, {"ok": True})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            body = {"_raw": raw.decode(errors="replace")}
        if self.path == "/_reset":
            CALLS.clear()
            return self._send(200, {"ok": True})
        CALLS.append({"path": self.path, "body": body, "auth": bool(self.headers.get("Authorization"))})
        if self.path.endswith("/chat/completions"):
            text = complete(body.get("messages", []))
            return self._send(200, {"id": "mock", "object": "chat.completion", "model": body.get("model"),
                                    "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                                    "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}})
        if self.path.endswith("/embeddings"):
            inputs = body.get("input", [])
            inputs = [inputs] if isinstance(inputs, str) else inputs
            return self._send(200, {"object": "list", "data": [{"index": i, "embedding": embed(t)} for i, t in enumerate(inputs)]})
        m = re.match(r"^/v[\d.]+/act_(\w+)/(adcreatives|ads)$", self.path.split("?")[0])
        if m:
            if m.group(2) == "ads" and body.get("status") != "PAUSED":
                return self._send(400, {"error": {"message": "mock refuses ads that are not PAUSED"}})
            return self._send(200, {"id": f"{m.group(2)}_{len(CALLS)}"})
        self._send(404, {"error": "not found"})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8787)
    a = ap.parse_args()
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
