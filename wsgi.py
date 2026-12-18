"""WSGI entrypoint for hosts that do not run a long-lived server process.

The standalone server (`python -m proofcourt.server`) stays the primary
way to run ProofCourt. This module exposes the same routes as a WSGI
application so serverless and shared hosts (Vercel, PythonAnywhere) can
serve the UI and API without code changes elsewhere.
"""

from __future__ import annotations

import json
from pathlib import Path

from proofcourt.server import (
    STATIC,
    parse_content_length,
    run_verification,
    validate_payload,
)

STATUS_TEXT = {
    200: "200 OK",
    400: "400 Bad Request",
    404: "404 Not Found",
    405: "405 Method Not Allowed",
    500: "500 Internal Server Error",
}


def _respond(start_response, status, body, content_type):
    start_response(
        STATUS_TEXT[status],
        [
            ("Content-Type", content_type),
            ("Content-Length", str(len(body))),
        ],
    )
    return [body]


def _json(start_response, status, data):
    return _respond(
        start_response, status, json.dumps(data).encode(), "application/json"
    )


def application(environ, start_response):
    method = environ.get("REQUEST_METHOD", "GET")
    path = environ.get("PATH_INFO", "/")

    if method == "GET" and path in ("/", "/index.html"):
        page = Path(STATIC) / "index.html"
        body = page.read_bytes() if page.exists() else b"ProofCourt"
        return _respond(start_response, 200, body, "text/html; charset=utf-8")

    if method == "GET" and path == "/api/health":
        return _json(start_response, 200, {"status": "ok", "service": "proofcourt"})

    if method == "GET" and path == "/api/demo":
        return _json(start_response, 200, run_verification({}))

    if path == "/api/verify":
        if method != "POST":
            return _json(start_response, 405, {"error": "method not allowed"})
        try:
            length = parse_content_length(environ.get("CONTENT_LENGTH"))
        except ValueError as exc:
            return _json(start_response, 400, {"error": str(exc)})
        body = environ["wsgi.input"].read(length)
        if len(body) != length:
            return _json(start_response, 400, {"error": "incomplete request body"})
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return _json(start_response, 400, {"error": "invalid JSON"})
        error = validate_payload(payload)
        if error:
            return _json(start_response, 400, {"error": error})
        try:
            return _json(start_response, 200, run_verification(payload))
        except ValueError as exc:
            return _json(start_response, 400, {"error": str(exc)})
        except Exception:
            return _json(start_response, 500, {"error": "verification failed"})

    return _json(start_response, 404, {"error": "not found"})


# Vercel looks for `app`; PythonAnywhere looks for `application`.
app = application
