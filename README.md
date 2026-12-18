# Simple Sync API Client

Minimal Flask app: call the local (or ngrok) delayed API and **wait** until it returns.

No Redis. No Celery. No polling.

## Run

**Terminal 1 — local API**
```bash
cd ../local_api
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

**Terminal 2 — this app**
```bash
cd simple
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # already present if you cloned this project
python app.py
```

Open http://localhost:8000 → set delay (e.g. 10) → **CALL API**.

The page spinner stays until the local API finishes, then shows:

```json
{
  "status": "success",
  "message": "success, working"
}
```

## Call the wait API directly

Your client talks to **this** app. This app calls the other API, waits, then responds.

```bash
# uses LOCAL_API_URL from .env
curl "http://127.0.0.1:8000/api/wait?delay=10"

# any domain
curl "http://127.0.0.1:8000/api/wait?delay=10&api_url=https://YOUR-NGROK-URL.ngrok-free.app/api/delayed-success"

# POST
curl -X POST http://127.0.0.1:8000/api/wait \
  -H "Content-Type: application/json" \
  -d '{"delay": 10, "api_url": "http://127.0.0.1:5001/api/delayed-success"}'
```

On success, `/api/wait` returns the other API body as-is:

```json
{
  "status": "success",
  "message": "success, working"
}
```

## Ask Claude from Postman

1. Put your Anthropic key in `simple/.env`:

```env
ANTHROPIC_API_KEY=sk-ant-...
```

2. Restart `python app.py`.

3. In Postman:

- Method: **POST**
- URL: `http://127.0.0.1:8000/api/claude`
- Headers: `Content-Type: application/json`
- Body → raw → JSON:

```json
{
  "question": "What is Flask in Python?"
}
```

Success response:

```json
{
  "ok": true,
  "question": "What is Flask in Python?",
  "answer": "...Claude reply...",
  "model": "claude-sonnet-4-20250514"
}
```

You can also pass the key only for a test (instead of `.env`):

- Header: `x-api-key` = your Anthropic key

curl:

```bash
curl -X POST http://127.0.0.1:8000/api/claude \
  -H "Content-Type: application/json" \
  -d '{"question": "Explain REST APIs in one sentence"}'
```

## Ngrok

```bash
ngrok http 5001
```

Set in `.env`:

```env
LOCAL_API_URL=https://YOUR-NGROK-URL.ngrok-free.app/api/delayed-success
LOCAL_API_TOKEN=your-token
```

## Note

On **Azure App Service**, HTTP requests often time out around ~230 seconds. For 5–10 minute waits in Azure, use the Celery-based `azure_api_client` instead.
