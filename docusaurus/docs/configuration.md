---
title: Configuration
sidebar_position: 5
---

# Configuration

Snag is configured entirely through **environment variables** — there is no
config file. This page is the complete reference: every variable, the
authentication model, and the HTTP API.

## Environment variables

Copy `.env.example` to `.env` and fill in what you need; the `.env` file is
git-ignored.

| Variable | Default | Required | Purpose |
|----------|---------|----------|---------|
| `PORT` | `6909` (dev) / `8000` (Docker) | no | Port the app listens on |
| `DOWNLOAD_DIR` | `./downloads` / `/data` | no | Where finished files are saved; created on startup if missing |
| `SNAG_CONFIG_DIR` | `./data` / `/config` | no | Where the SQLite database (`snag.db`) lives: credentials, session secret, history |
| `GUNICORN_WORKERS` | `1` | no | Worker count — **must stay 1** (see below) |
| `SNAG_USER` | unset | no | Login username; set with `SNAG_PASSWORD` to enable env auth |
| `SNAG_PASSWORD` | unset | no | Login password |
| `SNAG_SECRET` | auto-generated | no | Session signing key; generated on first start and stored in the database if unset |

### Notes

- **`DOWNLOAD_DIR` vs `SNAG_CONFIG_DIR`** — in Docker these are separate
  volumes, so downloads and auth data never mix. On a bare host they are
  separate folders (`downloads/` and `data/`).
- **`SNAG_SECRET`** — wiping the config volume without it regenerates the key
  and logs everyone out. Set it explicitly if sessions must survive a wipe.
- **`GUNICORN_WORKERS`** — the one variable that is easy to get wrong. Job
  state is in process memory; more than one worker breaks status and cancel
  polling. Concurrency comes from threads.

## Authentication

Snag has built-in login, so it can be exposed to the internet without a
separate auth system. Which model is active is decided at runtime:

- Both `SNAG_USER` and `SNAG_PASSWORD` set → **env-based auth**; the
  first-visit setup page is skipped.
- Otherwise, a user exists in the database → **stored auth**.
- Otherwise → the app runs **open**, and the first browser visit is redirected
  to the **create account** page.

### First-visit setup

On a fresh install with no env credentials, the first visitor sees a
create-account form (username + password, minimum 8 characters). The password
is hashed with **PBKDF2-SHA256 (200,000 iterations, per-user salt)** and
stored in the database; every later visit requires sign-in. Auth attempts are
rate-limited per IP (10 per 5 minutes).

### Env-based auth

Setting both variables is the fixed-credentials path for deployments that
want known credentials without the first-visit flow. They **override** any
stored account.

### Session security

- Passwords are never stored in plaintext.
- Verification is constant-time, and unknown usernames burn the same work, so
  timing cannot reveal which users exist.
- Session cookies: `HttpOnly`, `SameSite=Lax`, `Secure` on HTTPS, 7-day
  lifetime.
- The signing key is auto-generated and persisted in the database.

### Resetting credentials

From the UI: **History** → **reset credentials** (deletes the stored account
and logs you out). Or from the command line:

```bash
rm data/snag.db                          # host
docker exec snag rm /config/snag.db      # container
```

Reopen the browser; the create-account page appears again.

## Download history

Every completed, failed, or cancelled download is recorded in the database.
The **History** page shows status, file names, sizes, and timestamps.
**Clear history** deletes the rows only — files on disk are untouched.

## AI / Summarize settings

The Summarize pipeline (YouTube → transcript → AI article) is configured from
the UI, not environment variables. Settings live in the database (`meta`
table) and are shared across all signed-in browsers. Edit them under
**Settings → AI / summarize**.

| Setting | Key | Default | Purpose |
|---------|-----|---------|---------|
| Endpoint | `ai_endpoint` | empty | OpenAI-compatible base URL, e.g. `http://localhost:8080/v1`. No default — required. |
| Model | `ai_model` | empty | Model id; blank lets you pick from the loaded model list |
| API key | `ai_api_key` | empty | Optional; sent as a Bearer token |
| Temperature | `ai_temperature` | `0.4` | Sampling temperature |
| Timeout | `ai_timeout` | `300` | Request timeout in seconds |
| Transcript languages | `ai_langs` | `en` | Priority-ordered language codes (comma- or space-separated) |
| Include timestamps | `ai_timestamps` | `1` | Default for the timestamped transcript section |
| System prompt | `ai_system_prompt` | seeded | Instructions for the model; seeded on first start, editable anywhere |
| Setup done | `ai_setup_done` | `0` | Whether the one-time setup prompt was handled; managed automatically |

:::tip
The feature is designed around a **local** endpoint (llama.cpp, vLLM,
Ollama). A cloud OpenAI-compatible URL works too, if you prefer.
:::

## HTTP API

The frontend is a thin client over this API. All endpoints except
`/api/auth-status` and `/health` require a valid session (otherwise `401`).
The in-app page at `/docs` lists them with copy-paste `curl` examples.

### Authentication

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/auth-status` | Auth enabled? Setup needed? Session valid? (no auth) |
| `POST` | `/api/setup` | First-run account creation; works only while no users exist. Body: `{username, password}` |
| `POST` | `/api/login` | Verify credentials, start a session. Body: `{username, password}` |
| `POST` | `/api/logout` | End the current session |
| `POST` | `/api/auth/clear` | Delete all stored credentials (reset to first run) |

### Downloads

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/api/validate` | Check a URL. Body: `{url}`. Returns `{valid, bulk, youtube}` |
| `POST` | `/api/download` | Validate options, enforce the concurrency limit, start a job → `{job_id}` |
| `GET` | `/api/status/<job_id>` | Poll progress → `{job: {progress, message, status, files, …}}` |
| `POST` | `/api/cancel/<job_id>` | Stop a running job immediately |

The `/api/download` body accepts every UI option: `url`, `type`
(`video` / `bulk` / `mp3` — `mp3` forces audio-only), `format`, `audio_only`,
`audio_format`, `audio_quality`, `output_format`, `output_template` (relative
paths resolve against the downloads folder; absolute paths must stay inside
it), `resume`, `fragments`, `metadata`, `playlist_index`, `subtitles`,
`sub_langs`, `sub_embed`, `trim_start`, `trim_end`, `playlist_items`,
`cookies`, and `thumbnails`. The [Code Reference](/code-reference) maps each
option to its yt-dlp flag.

### File management

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/downloads` | List all files with size and mtime |
| `GET` | `/downloads/<name>` | Serve a finished file as a download |
| `POST` | `/api/delete/<name>` | Delete a file (path-traversal checked) |

### History

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/history` | Download history, newest first |
| `POST` | `/api/history/clear` | Delete all history entries |

### AI / Summarize

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/ai/settings` | Read settings → `{settings, has_endpoint, setup_done}` |
| `POST` | `/api/ai/settings` | Save any of the `ai_*` keys plus `ai_system_prompt` |
| `POST` | `/api/ai/setup-done` | Mark the one-time setup prompt handled |
| `GET` | `/api/ai/models` | List models from the configured (or `?endpoint=`) endpoint |
| `POST` | `/api/ai/transcript` | `{url, count?, languages?, timestamps?}` → transcript Markdown; collections capped at 50 videos |
| `POST` | `/api/ai/summarize` | `{transcript, model?, temperature?, system_prompt?}` → article Markdown |

### Preview and health

| Method | Path | Purpose |
|--------|------|---------|
| `POST`/`GET` | `/api/preview` | Run `yt-dlp -J` (no download): title, item count, resolutions, codecs. Body `{url}` or `?url=` |
| `GET` | `/health` | Liveness probe (no auth): status, uptime, active jobs |

### Example: download and poll

```bash
curl -s -X POST http://localhost:8000/api/download \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://www.youtube.com/watch?v=…","format":"best"}'
# {"success":true,"job_id":"3f2c…"}

curl -s http://localhost:8000/api/status/3f2c…
# {"success":true,"job":{"progress":42,"message":"Downloading... 42%","status":"pending"}}
```

The real frontend does exactly this: POST the download, then poll
`/api/status/<id>` once per second until a terminal state.

## Where data lives

| Data | Location |
|------|----------|
| Finished downloads | `DOWNLOAD_DIR` (`./downloads` or `/data`) |
| SQLite database (credentials, history, secret) | `SNAG_CONFIG_DIR/snag.db` (`./data/snag.db` or `/config/snag.db`) |
| Running jobs | Process memory only — lost on restart by design |