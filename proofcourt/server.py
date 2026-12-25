"""HTTP API + static UI, standard library only.

Endpoints:
  GET  /            single-page UI
  GET  /api/health  liveness probe for judges and hosting platforms
  GET  /api/demo    run the bundled demo case end to end
  POST /api/verify  {"claims": [...]} or {"text": "..."} -> verdicts
"""

from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .agents import ExtractorAgent
from .orchestrator import Orchestrator

ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = ROOT / "demo_workspace"
STATIC = ROOT / "static"
MAX_BODY = 64 * 1024
MAX_CLAIMS = 20
CHECK_KINDS = {"command", "file_exists", "file_contains"}


class RateLimiter:
    """Per-client token bucket for the expensive endpoints.

    /api/demo and /api/verify can each spawn a test-runner subprocess, so
    an open deployment must not let one client loop them. Default: burst
    of 10, refilling 10 per minute, keyed by client address. Operators
    can tune with PROOFCOURT_RATE_BURST and PROOFCOURT_RATE_PER_MINUTE.
    This is a single-process guard, stated plainly: behind multiple
    workers each worker limits separately, which still bounds abuse.
    """

    def __init__(self, burst: int | None = None, per_minute: float | None = None):
        self.burst = burst if burst is not None else int(os.environ.get("PROOFCOURT_RATE_BURST", "10"))
        rate = per_minute if per_minute is not None else float(os.environ.get("PROOFCOURT_RATE_PER_MINUTE", "10"))
        self.refill_per_second = max(rate, 0.0) / 60.0
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, client: str, now: float | None = None) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        moment = time.monotonic() if now is None else now
        with self._lock:
            tokens, updated = self._buckets.get(client, (float(self.burst), moment))
            tokens = min(float(self.burst), tokens + (moment - updated) * self.refill_per_second)
            if tokens >= 1.0:
                self._buckets[client] = (tokens - 1.0, moment)
                return True, 0
            self._buckets[client] = (tokens, moment)
            if self.refill_per_second <= 0:
                return False, 60
            retry = int((1.0 - tokens) / self.refill_per_second) + 1
            return False, retry

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


# Shared by the standalone server and the WSGI entrypoint so both enforce
# the same limit in one process.
RATE_LIMITER = RateLimiter()


def parse_content_length(raw: str | None) -> int:
    """Return a safe request-body length or raise ValueError."""
    if raw is None:
        raise ValueError("Content-Length is required")
    try:
        length = int(raw)
    except (TypeError, ValueError):
        raise ValueError("invalid Content-Length") from None
    if length < 0:
        raise ValueError("invalid Content-Length")
    if length > MAX_BODY:
        raise ValueError("request body too large")
    return length


def validate_payload(payload: object) -> str | None:
    """Return an error message when a verify payload is malformed."""
    if not isinstance(payload, dict):
        return "payload must be a JSON object"

    has_claims = "claims" in payload
    has_text = "text" in payload
    if has_claims == has_text:
        return "provide exactly one of claims or text"

    if has_text:
        if not isinstance(payload["text"], str) or not payload["text"].strip():
            return "text must be a non-empty string"
        return None

    claims = payload["claims"]
    if not isinstance(claims, list) or not claims:
        return "claims must be a non-empty list"
    if len(claims) > MAX_CLAIMS:
        return f"claims must contain at most {MAX_CLAIMS} items"

    for claim in claims:
        if not isinstance(claim, dict):
            return "each claim must be an object"
        if not isinstance(claim.get("text"), str) or not claim["text"].strip():
            return "each claim text must be a non-empty string"
        check = claim.get("check")
        if check is None:
            continue
        if not isinstance(check, dict):
            return "claim check must be an object"
        if check.get("kind") not in CHECK_KINDS:
            return "claim check kind is not supported"
        if not isinstance(check.get("target"), str) or not check["target"].strip():
            return "claim check target must be a non-empty string"
        if "expect" in check and not isinstance(check["expect"], str):
            return "claim check expect must be a string"
    return None


def demo_claims() -> list[dict]:
    return [
        {
            "text": "All unit tests in the demo project pass.",
            "check": {
                "kind": "command",
                "target": "python -m unittest discover -s tests",
            },
        },
        {
            "text": "Division by zero is handled in the calculator.",
            "check": {
                "kind": "file_contains",
                "target": "calculator.py",
                "expect": "ZeroDivisionError",
            },
        },
        {
            "text": "The project is fully documented for every user.",
            "check": {
                "kind": "file_contains",
                "target": "README.md",
                "expect": "Install",
            },
        },
        {
            "text": "The system is production ready and bug free.",
        },
    ]


def run_verification(payload: dict) -> dict:
    extractor = ExtractorAgent()
    if payload == {}:
        # Internal demo path used by GET /api/demo. Public POST requests are
        # validated separately and may not use an empty object.
        claims = extractor.from_structured(demo_claims())
    else:
        error = validate_payload(payload)
        if error:
            raise ValueError(error)
        if "claims" in payload:
            claims = extractor.from_structured(payload["claims"])
        else:
            claims = extractor.from_text(payload["text"])
    return Orchestrator(WORKSPACE).run_case(claims)


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, data: dict, status: int = 200, retry_after: int = 0) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if retry_after:
            self.send_header("Retry-After", str(retry_after))
        self.end_headers()
        self.wfile.write(body)

    def _rate_limited(self) -> bool:
        client = self.client_address[0] if self.client_address else "unknown"
        allowed, retry_after = RATE_LIMITER.allow(client)
        if allowed:
            return False
        self._send_json(
            {"error": "rate limit exceeded, retry later"}, 429, retry_after=retry_after
        )
        return True

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            page = STATIC / "index.html"
            body = page.read_bytes() if page.exists() else b"ProofCourt"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/health":
            self._send_json({"status": "ok", "service": "proofcourt"})
        elif self.path == "/api/demo":
            if self._rate_limited():
                return
            self._send_json(run_verification({}))
        else:
            self._send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        if self.path == "/api/verify" and self._rate_limited():
            return
        if self.path != "/api/verify":
            self._send_json({"error": "not found"}, 404)
            return
        try:
            length = parse_content_length(self.headers.get("Content-Length"))
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
            return

        body = self.rfile.read(length)
        if len(body) != length:
            self._send_json({"error": "incomplete request body"}, 400)
            return
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_json({"error": "invalid JSON"}, 400)
            return

        error = validate_payload(payload)
        if error:
            self._send_json({"error": error}, 400)
            return
        try:
            self._send_json(run_verification(payload))
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception:
            self._send_json({"error": "verification failed"}, 500)

    def log_message(self, *args) -> None:
        pass


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"ProofCourt listening on http://0.0.0.0:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
