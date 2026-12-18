"""Simple sync API client — waits for any API URL, then returns.

No Redis. No Celery. No domain allowlist.
The HTTP request stays open until the remote API responds.
"""

import os
from pathlib import Path
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

load_dotenv(Path(__file__).resolve().parent / ".env")

app = Flask(__name__)

DEFAULT_API_URL = os.getenv(
    "LOCAL_API_URL", "http://127.0.0.1:5000/api/delayed-success"
)
LOCAL_API_TOKEN = os.getenv("LOCAL_API_TOKEN", "")
TIMEOUT_BUFFER = int(os.getenv("TIMEOUT_BUFFER", "60"))
MAX_DELAY = int(os.getenv("MAX_DELAY", "800"))

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")
CLAUDE_MAX_TOKENS = int(os.getenv("CLAUDE_MAX_TOKENS", "1024"))
CLAUDE_TIMEOUT = int(os.getenv("CLAUDE_TIMEOUT", "120"))
ANTHROPIC_URL = os.getenv(
    "ANTHROPIC_URL", "https://api.anthropic.com/v1/messages"
)


def _headers(token: str | None = None):
    headers = {
        "Accept": "application/json",
        "ngrok-skip-browser-warning": "true",
    }
    auth = token if token is not None else LOCAL_API_TOKEN
    if auth:
        headers["Authorization"] = f"Bearer {auth}"
        headers["X-API-Token"] = auth
    return headers


def _normalize_url(url: str) -> tuple[bool, str]:
    """Accept any http/https URL — no host allowlist."""
    url = (url or "").strip()
    if not url:
        return False, "API URL is required."
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, "API URL must start with http:// or https://"
    if not parsed.netloc:
        return False, "API URL must include a host."
    return True, url


@app.route("/")
def index():
    return render_template(
        "index.html",
        api_url=DEFAULT_API_URL,
        max_delay=MAX_DELAY,
    )


def _read_inputs():
    """Read delay / api_url / token from JSON, form, or query string."""
    data = request.get_json(silent=True) or {}
    api_url = (
        data.get("api_url")
        or request.args.get("api_url")
        or request.form.get("api_url")
        or DEFAULT_API_URL
    )
    delay = (
        data.get("delay")
        if data.get("delay") is not None
        else request.args.get("delay", request.form.get("delay", 10))
    )
    token = (
        data.get("api_token")
        or request.args.get("api_token")
        or request.form.get("api_token")
        or request.headers.get("X-API-Token")
        or ""
    )
    auth = request.headers.get("Authorization", "")
    if not token and auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    return api_url, delay, token


def wait_and_call():
    """Call the other API, wait until it responds, then return that result."""
    api_url_raw, delay_raw, token = _read_inputs()

    ok_url, api_url_or_err = _normalize_url(api_url_raw)
    if not ok_url:
        return jsonify({"ok": False, "error": api_url_or_err}), 400
    api_url = api_url_or_err

    try:
        delay = int(float(delay_raw))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Delay must be a number."}), 400

    if delay < 1 or delay > MAX_DELAY:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": f"Delay must be between 1 and {MAX_DELAY} seconds.",
                }
            ),
            400,
        )

    timeout = (15, delay + TIMEOUT_BUFFER)

    try:
        response = requests.get(
            api_url,
            params={"delay": delay},
            headers=_headers(token or None),
            timeout=timeout,
        )
    except requests.exceptions.Timeout:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "Timed out waiting for the API.",
                    "api_url": api_url,
                }
            ),
            504,
        )
    except requests.exceptions.ConnectionError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "Could not connect to the API URL.",
                    "api_url": api_url,
                    "detail": str(exc),
                }
            ),
            502,
        )
    except requests.exceptions.RequestException as exc:
        return jsonify({"ok": False, "error": str(exc), "api_url": api_url}), 502

    try:
        body = response.json()
    except ValueError:
        body = {"raw": response.text}

    # Pass through the other API's result as soon as it arrives.
    # Wrap with metadata for /api/call (dashboard); /api/wait returns the body as-is.
    if request.path.rstrip("/").endswith("/wait"):
        return jsonify(body), response.status_code

    if response.status_code >= 400:
        return (
            jsonify(
                {
                    "ok": False,
                    "http_status": response.status_code,
                    "error": f"API returned HTTP {response.status_code}",
                    "api_url": api_url,
                    "response": body,
                }
            ),
            502,
        )

    return jsonify(
        {
            "ok": True,
            "http_status": response.status_code,
            "api_url": api_url,
            "response": body,
        }
    )


@app.route("/api/call", methods=["GET", "POST"])
def call_api():
    """Dashboard endpoint: wait for the other API, return wrapped result."""
    return wait_and_call()


@app.route("/api/wait", methods=["GET", "POST"])
def wait_api():
    """Public API: call this, it calls the other API and replies when done.

    Examples:
      GET  /api/wait?delay=10
      GET  /api/wait?delay=300&api_url=https://xxx.ngrok-free.app/api/delayed-success
      POST /api/wait  {"delay": 10, "api_url": "...", "api_token": "..."}
    """
    return wait_and_call()


def _claude_api_key() -> str:
    """Prefer server-side key; allow Postman header for testing."""
    return (
        (request.headers.get("x-api-key") or "").strip()
        or (request.headers.get("X-Anthropic-Key") or "").strip()
        or ANTHROPIC_API_KEY
    )


def _read_question() -> str:
    data = request.get_json(silent=True) or {}
    return (
        (data.get("question") or data.get("prompt") or data.get("message") or "")
        or request.args.get("question")
        or request.form.get("question")
        or ""
    ).strip()


def _extract_claude_text(payload: dict) -> str:
    parts = []
    for block in payload.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text") or "")
    return "".join(parts).strip()


@app.route("/api/claude", methods=["GET", "POST"])
def claude_api():
    """Ask Claude a question and return the answer.

    Postman:
      POST /api/claude
      Content-Type: application/json
      {"question": "What is Flask?"}

    Optional: set ANTHROPIC_API_KEY in .env, or send header x-api-key.
    """
    question = _read_question()
    if not question:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "Send a question. Example JSON: {\"question\": \"Hello Claude\"}",
                }
            ),
            400,
        )

    api_key = _claude_api_key()
    if not api_key:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": (
                        "Claude API key is missing. Set ANTHROPIC_API_KEY in .env "
                        "or send header x-api-key from Postman."
                    ),
                }
            ),
            503,
        )

    data = request.get_json(silent=True) or {}
    model = (data.get("model") or request.args.get("model") or CLAUDE_MODEL).strip()
    try:
        max_tokens = int(data.get("max_tokens") or CLAUDE_MAX_TOKENS)
    except (TypeError, ValueError):
        max_tokens = CLAUDE_MAX_TOKENS

    try:
        response = requests.post(
            ANTHROPIC_URL,
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": question}],
            },
            timeout=(15, CLAUDE_TIMEOUT),
        )
    except requests.exceptions.Timeout:
        return jsonify({"ok": False, "error": "Timed out waiting for Claude."}), 504
    except requests.exceptions.RequestException as exc:
        return jsonify({"ok": False, "error": f"Could not reach Claude API: {exc}"}), 502

    try:
        payload = response.json()
    except ValueError:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "Claude returned a non-JSON response.",
                    "http_status": response.status_code,
                    "raw": response.text[:500],
                }
            ),
            502,
        )

    if response.status_code >= 400:
        err = payload.get("error") if isinstance(payload, dict) else None
        message = err.get("message") if isinstance(err, dict) else str(payload)
        return (
            jsonify(
                {
                    "ok": False,
                    "error": message or f"Claude returned HTTP {response.status_code}",
                    "http_status": response.status_code,
                }
            ),
            502,
        )

    answer = _extract_claude_text(payload)
    return jsonify(
        {
            "ok": True,
            "question": question,
            "answer": answer,
            "model": payload.get("model", model),
            "usage": payload.get("usage"),
        }
    )


@app.route("/health")
def health():
    return jsonify(
        {
            "status": "ok",
            "default_api_url": DEFAULT_API_URL,
            "claude_configured": bool(ANTHROPIC_API_KEY),
            "claude_model": CLAUDE_MODEL,
        }
    )


if __name__ == "__main__":
    host = os.getenv("FLASK_HOST", "0.0.0.0")
    port = int(os.getenv("FLASK_PORT", "8000"))
    # threaded=True lets other requests (e.g. health) work while one call waits
    app.run(host=host, port=port, debug=True, threaded=True)
