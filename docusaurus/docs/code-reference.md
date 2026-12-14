---
title: Code Reference
sidebar_position: 2
---

# Code Reference

A file-by-file tour of how Snag works: what each file is for, how the pieces
fit together, and the non-obvious decisions behind the code. If you read only
one section, read [The request lifecycle](#the-request-lifecycle) — it is the
mental model for the entire app.

## The big picture

Snag is deliberately small. The backend is **one Python file** (`snag.py`)
that wraps the `yt-dlp` CLI behind a Flask API. The frontend is **vanilla
HTML/CSS/JS** with no framework, bundler, or build step. Job state lives in
process memory; a single SQLite database (`snag.db`) stores credentials,
download history, AI settings, and the session signing key.

The simplicity is the point: the whole codebase is readable in an afternoon,
and every deployment option works because nothing needs configuring beyond a
port and a download folder.

```
Browser (frontend/)                snag.py (Flask)                yt-dlp (CLI)
   │                                   │                              │
   │  POST /api/download               │                              │
   │ ────────────────────────────────► │  spawns a thread            │
   │                                   │  ┌──────────────────────────►│
   │                                   │  │ reads yt-dlp stdout       │
   │  GET /api/status/<id> (1/s)      │  │ updates jobs[job_id]       │
   │ ◄──────────────────────────────── │  └──────────────────────────►│
   │  {progress: 42, message: ...}    │                              │
```

## The request lifecycle

1. **Paste a URL.** As you type, `app.js` calls `POST /api/validate` to check
   it is a usable link (any http(s) URL) and colours the input green or red.
2. **Hit Download.** `app.js` collects every form field into a JSON body and
   calls `POST /api/download`.
3. **The backend validates** the URL and all user-supplied values (clip times,
   playlist items, cookie browser), registers a job in the in-memory `jobs`
   dict, and spawns a **background thread** running `yt-dlp`. The request
   returns immediately with a `job_id`.
4. **The browser polls** `GET /api/status/<job_id>` once per second. The
   worker thread parses yt-dlp's stdout line by line and writes progress back
   into the job dict, so each poll returns fresh numbers.
5. **On completion**, the worker sets the status to `completed`, `error`, or
   `cancelled`. The next poll sees the terminal state, stops polling, and
   shows the result (files written) or the real yt-dlp error.

The key insight: **the download and the HTTP request are decoupled.** The
request only *starts* a job; the work happens in a thread, and the browser
learns about it by polling. Live progress without websockets.

## Repository layout

```
snag/
├── snag.py                 # the entire backend (Flask app)
├── gunicorn.conf.py        # production server config
├── requirements.txt        # Flask, gunicorn, requests, youtube-transcript-api
├── yt_summarize/           # the AI summarize pipeline (run as subprocesses)
│   ├── yt-transcribe.py    #   YouTube URL -> transcript.md
│   └── summarize.py        #   transcript + system prompt -> AI article
├── Dockerfile              # Alpine + venv + yt-dlp + ffmpeg
├── .dockerignore           # keeps local artifacts out of the image
├── .env.example            # template for environment variables
├── deploy-with-systemd.sh  # Linux server deployment
├── deploy-with-pm2.sh      # PM2-based deployment
├── deploy-for-win-mac.sh   # local run on macOS / Windows (WSL)
├── docker/
│   ├── docker-compose.yml  # compose deployment with data volumes
│   └── README.md           # Docker-specific guide
└── frontend/               # the whole UI (no build step)
    ├── index.html          # main download page
    ├── app.js              # main page logic (validate, download, poll)
    ├── login.html / .js    # first-run setup + sign-in
    ├── settings.html / .js # theme picker + saved defaults + AI settings
    ├── downloads.html / .js# file manager (list / download / delete)
    ├── summarize.html / .js# YouTube -> transcript -> AI article
    ├── docs.html / .js     # in-app API reference page
    ├── style.css           # all styling + theme variables
    └── theme.js            # applies the saved theme before first paint
```

---

## `snag.py` — the backend

The file is organized to match the runtime flow, so this walkthrough follows
the code top to bottom.

### Startup and configuration

Everything is explicit — no framework does this for us:

- **`BASE`** — the absolute path of the folder containing `snag.py`. All
  paths resolve relative to it, so the app works from any launch directory.
- **`DOWNLOADS_DIR`** — reads `DOWNLOAD_DIR` first (Docker sets `/data`),
  falls back to `downloads/` next to the script, and creates it on startup.
- **`app`** — the Flask instance; `static_folder` is `frontend/`, served
  under `/static`.
- **`MAX_CONCURRENT = 2`** — at most two *active* downloads at once. Finished
  jobs do not count against the limit. When the limit is reached, new jobs are
  **queued** (status `queued`, capped at `MAX_QUEUE = 8`) and a dispatcher
  thread starts them as slots free up; only a full queue returns `429`.
- **`jobs`** — the in-memory `job_id → info` dict and the *only* server-side
  state. Not persisted by design: a download is either on disk or lost.
- **`jobs_lock`** — a `threading.Lock` guarding `jobs`; download threads and
  request handlers both touch it, so every access is wrapped.
- **`MAX_PREVIEWS = 2`** / **`previews_active`** — the same cap for the
  preview endpoint, which also spawns a yt-dlp process.
- **`FINISHED_JOB_TTL = 120`** — finished jobs stay in the dict briefly so a
  poll arriving right at completion still reads the final status.

### Security headers

Every response carries strict headers via an `after_request` hook:
Content-Security-Policy (same-origin scripts and styles plus Google Fonts; no
inline scripts; no third-party APIs), `X-Content-Type-Options: nosniff`,
`X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and a
`Permissions-Policy` disabling camera, microphone, and geolocation. Session
cookies are marked `Secure` on HTTPS requests.

### Job bookkeeping

Finished jobs are pruned by a background reaper thread (every 60 seconds) in
addition to being pruned on status polls, so an idle server never grows the
dict. History records `created_at` from the job's actual start time.

### Authentication

Built-in login, minimal but correct:

- **`_load_secret()`** — prefers `SNAG_SECRET`; otherwise generates a key on
  first start and stores it in the database (`meta` table) so sessions survive
  restarts. Wiping the config volume without it logs everyone out — expected.
- **`hash_password` / `verify_password`** — PBKDF2-SHA256 at 200,000
  iterations with a per-user 16-byte salt; constant-time comparison via
  `hmac.compare_digest`.
- **`get_user` / `add_user` / `delete_user` / `clear_all_users`** — the user
  store, a SQLite `users` table.
- **`log_history` / `get_history` / `clear_history`** — the `history` table:
  URL, title, status, files, size, timestamps.
- **`auth_enabled()`** — true if env credentials are set *or* a stored user
  exists; decides between "open" (first-visit setup) and "locked" (sign-in).
- **`check_credentials()`** — env credentials first, then the stored user.
  Unknown usernames still run a dummy hash so timing cannot distinguish
  "wrong user" from "wrong password".
- **`login_required`** — the decorator on protected routes. API routes get a
  JSON `401`; page routes redirect to `/login`. With no credentials
  configured, visitors land on the create-account form instead of a raw 401.

:::note
Env-var auth exists for deployments that want fixed credentials baked in at
deploy time. Setting `SNAG_USER` + `SNAG_PASSWORD` skips the setup page.
:::

### The yt-dlp option tables

Lookup tables translating UI choices into yt-dlp flags:

- **`FORMATS`** — quality dropdown → format selector. Video options ask for
  `bestvideo+bestaudio` capped at a height and let yt-dlp merge; `audio` and
  `video` are the raw single-stream cases.
- **`AUDIO_QUALITY`** — bitrate dropdown → `--audio-quality` (keys `0–4` map
  from highest/VBR to `320k`).
- **`VIDEO_FORMATS` / `AUDIO_FORMATS`** — allowed containers for
  `--merge-output-format` (mp4/webm/mkv/mov) and `--audio-format`
  (mp3/m4a/wav/ogg/flac); anything else falls back to a default.
- **`YT_RE`** — recognizes common YouTube URL shapes (watch, playlist,
  shorts, channel, `@handle`, youtu.be). Used only for YouTube-specific UI
  hints; any http(s) URL is accepted for downloading.
- **`PLAYLIST_ITEMS_RE`** — validates the playlist-item picker (`1,3,5-10`).
- **`COOKIE_BROWSERS`** — browsers accepted by `--cookies-from-browser`, kept
  in sync with yt-dlp's list.

### Validation helpers

Pure functions keeping untrusted input out of the yt-dlp command line:

- **`is_valid_url`** — any http(s) URL, rejecting characters that could
  smuggle markup into pages that render URLs. `is_youtube_url` remains for UI
  hints.
- **`is_valid_time`** — empty or a valid clip timestamp (seconds, `MM:SS`,
  `H:MM:SS`, with seconds and minutes bounded).
- **`is_valid_playlist_items`** — empty or a valid `1,3,5-10` picker.
- **`is_valid_cookies`** — empty or a recognized browser name.
- **`is_inside_downloads(path)`** — the path-traversal guard: resolves the
  real path and requires it to be *strictly inside* `DOWNLOADS_DIR` via
  `os.path.commonpath`, so a sibling folder named `downloads-evil` cannot
  slip past.
- **`is_bulk(url)`** — true for YouTube collections (playlist/channel/user).
  Bulk jobs get `--yes-playlist` and the playlist options; single videos get
  the output-template option.

### `build_args` — the function that matters most

`build_args(...)` assembles the exact yt-dlp argument list from every user
choice. This is where a new UI option gets wired to a flag:

- **Thumbnail-only mode** returns early with `--write-thumbnail
  --skip-download` — the fast way to collect a channel's cover images.
- **Audio vs video** branches: audio uses `-x --audio-format …
  --audio-quality …`; video uses the `FORMATS` selector plus
  `--merge-output-format`.
- **Output path** — a custom template is honored only for single downloads
  *and* only if it passes `is_inside_downloads`; otherwise it falls back to
  the default. A crafted template cannot write outside the downloads folder.
- **`--restrict-filenames`** is always added so filenames are safe on every OS.
- Conditional flags: `--yes-playlist` (bulk), `--playlist-index` /
  `--playlist-items` (bulk), `--embed-metadata` (opt-in), subtitles
  (`--write-subs --sub-langs`, optionally `--embed-subs`), clip trimming
  (`--download-sections start-end --force-keyframes-at-cuts`), resume
  (`--continue --break-on-existing`), fragment threads (`-N`), and cookies
  (`--cookies-from-browser`). The URL is appended last.

:::note
There is no bare `--trim` flag — yt-dlp would parse it as the integer
`--trim-filenames`. Trimming therefore uses `--download-sections` with a
`start-end` string.
:::

### `run_job` — the worker thread

`run_job(job_id, …)` runs in the background thread:

1. Starts yt-dlp via `subprocess.Popen`, merging `stderr` into `stdout`, and
   stores the process on the job so `/api/cancel` can terminate it directly.
2. **Reads output line by line**, and per line:
   - checks the cancel flag (terminate with a kill fallback);
   - keeps a rolling tail of ~15 lines for error reporting;
   - for bulk jobs, counts `Extracting URL` lines to track the current file,
     captures its title, and records per-file progress;
   - captures `Destination:` lines so the UI knows the exact files produced;
   - parses `[download] 42.5% …` lines into `job['progress']` / `job['message']`.
3. On exit, decides success vs failure from the exit code — and lets a cancel
   flag win, so a terminated process is recorded as `cancelled`, not `error`.
   Failures store the last lines in `job['error']` so the UI shows the *real*
   reason.
4. In a `finally` block it stamps `finished_at` and writes a history row.
   Finished jobs linger for `FINISHED_JOB_TTL` seconds (so a late poll still
   reads the final status) before the reaper removes them.

The regexes `NEW_ITEM_RE`, `DEST_RE`, and `INFO_TITLE_RE` turn yt-dlp's
human-readable output into structured progress. `INFO_TITLE_RE` is the
trickiest: it matches a bare `[info] <title>` line while explicitly excluding
known status messages, so it fires only on the actual title.

### The routes

**Auth**
- `GET /api/auth-status` — setup or sign-in for the login page.
- `POST /api/setup` — first-run account creation; only while no users exist;
  minimum 8-character password.
- `POST /api/login` — verify credentials, start a session. Auth attempts are
  rate-limited per IP (10 per 5 minutes → `429`).
- `POST /api/logout` — clear the session.

**Pages** (all `@login_required`)
- `GET /`, `/docs`, `/settings`, `/downloads`, `/history`, `/summarize`,
  `/login` — serve the corresponding HTML pages.

**Downloads**
- `POST /api/validate` — is this a usable URL? Also reports bulk and YouTube.
- `POST /api/download` — validate everything, enforce the concurrency limit,
  register the job, spawn the thread, return `job_id`.
- `GET /api/status/<job_id>` — polled every second.
- `POST /api/cancel/<job_id>` — sets the flag *and* terminates the process
  immediately, so a stalled download cannot ignore the cancel.

**File management**
- `GET /api/downloads` — every file with size and mtime (deletions racing the
  scan are skipped, not fatal).
- `GET /downloads/<name>` — serve a finished file as a download.
- `POST /api/delete/<name>` — delete after the `is_inside_downloads` check.

**AI / Summarize**
- `GET|POST /api/ai/settings` — read/save endpoint, model, optional API key,
  temperature, timeout, transcript languages, timestamps default, and the
  editable system prompt (all in the `meta` table). GET also returns
  `has_endpoint` and `setup_done`.
- `POST /api/ai/setup-done` — mark the one-time setup prompt handled.
- `GET /api/ai/models` — list models from the configured (or `?endpoint=`)
  endpoint, retrying with a `/v1` prefix when the first request 404s.
- `POST /api/ai/transcript` — run `yt-transcribe.py` as a subprocess.
  Collections are enumerated with `yt-dlp -J --flat-playlist`, transcripts are
  fetched in **parallel (4 workers)**, and videos without captions (or that
  time out) are skipped and counted. Capped at 50 videos per collection.
- `POST /api/ai/summarize` — run `summarize.py` against the configured
  endpoint. The system prompt is passed as text from the database.

Both subprocess endpoints use a temp directory, the user's saved settings
(no hardcoded endpoint or key), and clean up in a `finally` block. The API key
is sent as a Bearer header only when set.

**Preview and health**
- `POST|GET /api/preview` — `yt-dlp -J` (no download): title, item count,
  resolutions, codecs. Collections use `--flat-playlist`. Capped at
  `MAX_PREVIEWS`.
- `GET /health` — liveness probe (no auth): status, uptime, active jobs.
  Docker's health check hits this.

### Entry point

The `__main__` block runs the Flask **dev server** on `PORT` (default 6909),
for local development only. Production runs Gunicorn
(`gunicorn -c gunicorn.conf.py snag:app`), which imports `app` directly and
skips the block.

---

## `gunicorn.conf.py` — production server

- **`workers = 1`** (from `GUNICORN_WORKERS`). Must stay 1: the `jobs` dict
  lives in one process's memory, and a status poll landing on a different
  worker returns 404. Concurrency comes from **threads** (`threads = 8`).
- **`bind = "0.0.0.0:8000"`** — all interfaces.
- **`timeout = 1800`** — the AI endpoints are synchronous and can block for
  minutes; the hard cap matches `AI_SUBPROCESS_TIMEOUT`.
- **Logging to stdout/stderr** for systemd/Docker capture.
- **`proc_name = "snag"`** — shows as `snag` in `ps`/`top`.

---

## `requirements.txt`

```
Flask==3.1.3
gunicorn==26.0.0
requests>=2.31.0
youtube-transcript-api>=0.6.0
```

`yt-dlp` is deliberately absent — it is a CLI the app shells out to, installed
separately by the deploy scripts and Dockerfile. `requests` and
`youtube-transcript-api` back the AI pipeline.

---

## The frontend

Everything in `frontend/` is plain HTML/CSS/JS, served by Flask from
`/static` and talking to the backend with `fetch`. No `package.json`, no
bundler.

### `index.html` + `app.js` — the main page

`index.html` is the download form: URL box, type selector, and a collapsible
set of options (quality, format, audio, trimming, subtitles, playlist picker,
cookies, thumbnails, resume, metadata, fragment threads, output template).

`app.js` holds the logic:

- **`validateUrl()`** — calls `/api/validate` as you type; colours the input,
  sets `aria-invalid`, and gates the Download button.
- **`toggleFormats()` / `toggleTemplate()` / `toggleSubs()` /
  `toggleThumbs()`** — show/hide option groups by state (audio-only reveals
  audio format and bitrate; bulk reveals the playlist picker; thumbnails-only
  hides media controls).
- **`loadDefaults()`** — pre-fills the form from `localStorage`
  (`snag-defaults`, set on the Settings page).
- **`startDownload()`** — collects the form, calls `/api/download`, stores the
  `job_id`, and starts a 1-second polling loop.
- **`poll()`** — updates progress and the per-file list; handles terminal
  states; stops cleanly when the job is gone (e.g. after a server restart).
- **`renderFileList(job)`** — one row per bulk file with title and percent;
  caches titles across polls.
- **`preview()`** — shows title, item count, resolutions, codecs before you
  commit.
- **`cancelDownload()`** — calls `/api/cancel/<id>`.
- **Keyboard shortcuts** — `/` focuses the URL box, `Enter` starts, `Esc`
  cancels.

`handle401(r)` on every page redirects to `/login` when a fetch returns 401.

### `login.html` + `login.js` — setup and sign-in

`login.js` calls `/api/auth-status` on load: no account yet → **create
account** form (posts to `/api/setup`); otherwise → **sign-in** form (posts to
`/api/login`). Both redirect to `/` on success. This is how a fresh install
gets its first credentials with zero configuration.

### `settings.html` + `settings.js` — themes, defaults, AI

- **Theme swatches** — `window.snagSetTheme(name)` applies and persists; the
  active swatch is highlighted on load.
- **Default download options** — saved to `localStorage` under `snag-defaults`
  and read by `loadDefaults()`; a clear button restores built-in defaults.
- **AI settings** — endpoint, model, optional API key, temperature, timeout,
  languages. Saved to the **backend** (`/api/ai/settings`, `meta` table) so
  they are shared across browsers. "Load models" verifies the endpoint is
  reachable and lists what is available.

### `downloads.html` + `downloads.js` — file manager

Lists the downloads folder from `/api/downloads`, sorted by size. Each row has
a download link and a delete button (confirm → `POST /api/delete/<name>` →
refresh). Delete handlers use event delegation because rows are recreated on
every refresh. All dynamic text is set via DOM properties, never `innerHTML`.

### `history.html` + `history.js` — download history

Renders `/api/history` (status, files, sizes, timestamps) with a clear button.
URLs and titles are attacker-controlled, so they are rendered via DOM
properties only.

### `summarize.html` + `summarize.js` — YouTube → AI article

A three-step pipeline driven by `summarize.js`:

- **First run** — `GET /api/ai/settings`; with no endpoint saved, an inline
  configure card appears (endpoint, model, optional API key).
- **Step 1 — transcript** — `getTranscript()` posts the URL and options to
  `/api/ai/transcript`; a button saves the raw Markdown.
- **Step 2 — models** — `loadModels()` fills the model dropdown from
  `/api/ai/models`.
- **Step 3 — summarize** — `summarize()` posts transcript + model to
  `/api/ai/summarize` and renders the article with `marked`, sanitized with
  DOMPurify. Copy and download buttons take the raw text.
- **Persistence** — URL, transcript, article, and options are saved to
  `localStorage` (`snag_summarize_state`) and restored on load.

Transcripts and articles stay in the app — never written to the downloads
folder.

### `ai-setup.js` — one-time AI setup popup

On the home page, if `setup_done` is false, a modal asks for endpoint, model,
and optional API key. It is skippable, and the choice is remembered via
`POST /api/ai/setup-done`. AI stays fully optional.

### `docs.html` + `docs.js` — in-app API reference

A static page listing endpoints with `curl` examples. `docs.js` fills the base
URL from `window.location.origin` and adds click-to-copy on every code block
(with an `execCommand` fallback).

### `theme.js` — theme management

Loaded in `<head>` so the theme applies **before first paint** (no flash). It
reads the saved theme from `localStorage`, sets `data-theme` on `<html>`, and
exposes `window.snagSetTheme(name)` / `window.snagGetTheme()`. `"black"`
(pure black, default) needs no attribute; `"light"` is the warm-paper variant.

### `style.css` — all styling

One stylesheet defining the CSS custom properties (`--accent`, `--bg`,
`--muted`, …) that themes override, plus all component styles. A new theme is
one `[data-theme="…"]` block.

---

## The deployment scripts

Self-contained bash scripts that check prerequisites, set up a virtualenv,
and start the app. See the [Deployment guide](/deployment) for when to use
each.

- **`deploy-with-systemd.sh`** — recommended for a Linux server. Creates a
  venv, writes a systemd unit running as your non-root user with
  `Restart=on-failure`, and enables boot start. Run with `sudo`.
- **`deploy-with-pm2.sh`** — auto-restart and boot start without Docker or
  systemd; PM2 supervises Gunicorn.
- **`deploy-for-win-mac.sh`** — lightweight local run on macOS or Windows
  (WSL / Git Bash): detects the OS, offers to install missing prerequisites,
  sets up the venv, starts the Flask dev server. Not for headless servers.

## Where to add a new feature

| You want to… | Edit |
|---|---|
| Add a download option | `frontend/index.html` (field), `frontend/app.js` (collect + send), `snag.py` → `build_args` (flag) |
| Add a quality/format choice | the `FORMATS` / `AUDIO_QUALITY` / `*_FORMATS` tables in `snag.py` + the `<select>` in `index.html` |
| Change the port | `gunicorn.conf.py` (`bind`) or the `PORT` env var |
| Add a theme | one `[data-theme="…"]` block in `frontend/style.css` + a swatch in `settings.html` |
| Change concurrency limits | `MAX_CONCURRENT` / `MAX_PREVIEWS` in `snag.py` |