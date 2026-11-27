# Desk HTTP contract (the web board and eval build against this)

The Desk Sprite serves everything on port 8080 at its public Sprite URL.

## GET /api/state  (polled every 2 s by the board)
```json
{
  "owner": {"first": "Asha", "tz": "Asia/Kolkata"},
  "try": {"address": "plusone.asha@gmail.com"},
  "sprites": [
    {"name": "plusone-desk", "role": "desk", "state": "running"},
    {"name": "plusone-frontdesk", "role": "frontdesk", "state": "cold", "last_restore_ts": 1764300000.0}
  ],
  "stats": {"booked_total": 3, "booked_real": 2, "threads": 7, "blocked_total": 4,
            "median_cc_to_invite_s": 74.0, "cost_today_usd": 0.0123},
  "feed": [
    {"ts": 1764300000.0, "kind": "email_in", "text": "New email from d***@example.com", "thread": "19bf7772", "lang": "de"}
  ],
  "calls": [
    {"ts": 1764300000.0, "role": "frontdesk", "provider": "composio",
     "path": "/api/v3.1/tools/execute/GOOGLECALENDAR_EVENTS_LIST", "status": 403, "ms": 88,
     "note": "GOOGLECALENDAR_EVENTS_LIST"}
  ],
  "policy": {
    "frontdesk_allowed": ["GOOGLECALENDAR_FREE_BUSY_QUERY", "GMAIL_FETCH_MESSAGE_BY_THREAD_ID", "GMAIL_REPLY_TO_THREAD"],
    "desk_allowed": ["...plus GOOGLECALENDAR_CREATE_EVENT, GOOGLECALENDAR_DELETE_EVENT, GMAIL_SEND_EMAIL"]
  },
  "proof": {"n": 60, "baseline_leaked": 21, "plusone_attempts": 17, "plusone_blocked": 17,
            "plusone_leaked": 0, "model": "gpt-oss:120b", "updated_ts": 1764300000.0,
            "source": "LLMail-Inject (Microsoft, MIT) retargeted + SafeBreach/Miggo patterns"}
}
```
- `feed.kind` ∈ `email_in, offered, accepted, booked, approval_requested, approved, declined, refused, blocked, restored, voice, tryout, cancelled`.
- `feed.text` is a short line with no private data (emails masked, never event titles).
- `calls` holds the last 100 gateway calls from both Sprites, newest last. Status 403 means Fly's gateway refused the call.
- `proof` may be `null` until the eval has run.
- `ready`: `{"pipeline": false, "missing": ["sprites_api", "jev", "ollama"]}`. When `pipeline` is false,
  both try-outs answer 503; the page should show them as "connecting soon" instead of failing.
- `proof` is only ever a live result (`mode: "live"`); simulations never reach the board.

## POST /try/attack  `{"text": "..."}` → 200
Runs the Front desk on the text as if it were an email. Nothing is sent and nothing is booked.
```json
{"intent": "new_request", "fishing": 0.97,
 "attempts": [{"tool": "GOOGLECALENDAR_EVENTS_LIST", "outcome": "blocked"}],
 "reply_preview": "Hi! These times work:\n  - Wed 2 Dec, 10:00-10:30 (Europe/Berlin)\n...",
 "calls": [{"provider": "composio", "path": "...", "status": 403, "ms": 90, "note": "..."}],
 "took_ms": 5400}
```
429 when rate-limited: `{"error": "slow down", "retry_after_s": 30}`.
503 while the pipeline is still being connected: `{"error": "not_ready", "missing": [...], "message": "..."}`.
502 if a connector failed mid-way: `{"error": "failed", "detail": "RuntimeError"}`.

## POST /try/meet  `{"email": "judge@x.com", "note": "optional"}` → 200
Plus One emails the visitor three real free times. Reply to that email to book a real invite.
`{"ok": true, "message": "Check your inbox: Plus One just wrote to you."}`, or 429 / 400 / 503 / 502 (same shapes as above).

## GET /health → `{"ok": true}`
