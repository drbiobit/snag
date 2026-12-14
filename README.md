# Snag

**A self-hosted web interface for [yt-dlp](https://github.com/yt-dlp/yt-dlp).**
Paste a link, pick your options, and download with live progress — from YouTube
or any site yt-dlp supports. Includes an AI Summarize pipeline that turns a
video, playlist, or channel into a written Markdown article.

[![CI](https://github.com/drbiobit/snag/actions/workflows/pages.yml/badge.svg)](https://github.com/drbiobit/snag/actions/workflows/pages.yml)
[![Docker](https://img.shields.io/badge/docker-ghcr.io%2Fdrbiobit%2Fsnag-2496ed)](https://ghcr.io/drbiobit/snag)
[![License: MIT](https://img.shields.io/badge/License-MIT-7d8ce8)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-4f8cc9)](https://www.python.org/)
[![Self-hosted](https://img.shields.io/badge/self--hosted-yes-2ea44f)](#quick-start)

![Snag homepage](docs-assets/Snag-·-grab-videos-playlists-audio.png)

## Highlights

- **One command to launch.** A prebuilt Docker image is published on every
  push; `docker run` and you are downloading.
- **No CLI, no build step.** The backend is a single Python file; the frontend
  is plain HTML/CSS/JS. Read the whole codebase in ten minutes.
- **Private by design.** Downloads and credentials never leave your machine.
- **Any site yt-dlp supports.** YouTube, Vimeo, X/Twitter, TikTok, podcasts,
  direct media files — any http(s) link works.
- **Bulk-friendly.** Playlists, channels, and user profiles in one job —
  resumable, cancelable, up to two concurrent downloads.
- **AI Summarize.** Transcript → AI article → Markdown, using any
  OpenAI-compatible endpoint (OpenAI, Groq, Ollama, LM Studio, …).

## Quick start

### Docker

```bash
docker run -d --name snag \
  -p 8000:8000 \
  -v ./downloads:/data \
  ghcr.io/drbiobit/snag:latest
```

Open http://localhost:8000. On first visit, Snag asks you to create an
account — or set `SNAG_USER` / `SNAG_PASSWORD` to skip it (see
[Authentication](#authentication)).

### From source

Requires Python 3.10+, [yt-dlp](https://github.com/yt-dlp/yt-dlp), and
[ffmpeg](https://ffmpeg.org/) on your `PATH`.

```bash
pip install -r requirements.txt
python snag.py        # http://localhost:6909
```

## Features

| | |
|---|---|
| **Video** | Best / 1080p / 720p / 480p; output as mp4, webm, mkv, or mov |
| **Audio** | MP3, M4A, WAV, OGG, FLAC with selectable bitrate |
| **Bulk** | Whole playlists, channels, and user profiles in one job |
| **Metadata** | Opt-in tag, thumbnail, and chapter embedding |
| **Resume** | Interruptible downloads; files already on disk are skipped |
| **Fragments** | Multithreaded DASH/HLS downloads |
| **Templates** | Custom `%(title)s`-style naming for single downloads |
| **Clips** | Trim any video to a start/end time range |
| **Subtitles** | Download and embed captions in any language |
| **Progress** | Real-time per-file progress; cancel anytime |
| **AI Summarize** | Transcript → article for a video, playlist, or channel |

Every option maps to a documented yt-dlp flag — see the
[yt-dlp Flags Reference](https://drbiobit.github.io/snag/yt-dlp-flags).

## Installation methods

| Method | Prerequisites | Command | Best for |
|---|---|---|---|
| **Docker** | Docker | `docker run … ghcr.io/drbiobit/snag:latest` | Quick launch, servers |
| **Docker Compose** | Docker | `docker compose up -d` (see [`docker/`](docker/)) | Persistent setup with env vars |
| **systemd** | Python 3, ffmpeg, yt-dlp | `sudo ./deploy-with-systemd.sh` | A Linux VPS you own |
| **PM2** | Node.js, Python 3 | `./deploy-with-pm2.sh` | Servers without Docker/systemd |
| **Mac / Windows** | Python 3, ffmpeg, yt-dlp | `./deploy-for-win-mac.sh` | Local use |
| **From source** | Python 3, ffmpeg, yt-dlp | `python snag.py` | Development |

Step-by-step instructions for every method — including HTTPS and
troubleshooting — are in the [Deployment guide](https://drbiobit.github.io/snag/deployment).

## Usage

| Goal | Steps |
|---|---|
| Single video, 1080p MP4 | Paste URL → **1080** → **mp4** → Download |
| Playlist as MP3 @ 320k | Paste URL → **Bulk** → **MP3 @ 320k** → Download |
| Channel archive with metadata | Paste URL → **Bulk** → enable **Embed metadata** → Download |
| AI article from a video | Summarize tab → paste URL → Fetch transcript → Summarize |

The AI endpoint, model, and system prompt are configured once in **Settings**;
see the [AI Summarize guide](https://drbiobit.github.io/snag/ai-summarize).

## Authentication

Snag supports two credential models; pick whichever fits your deployment.

**Option A — in-browser account (no configuration).** Start the app, open it
in a browser, and the first visit shows a *create account* page. Credentials
are stored in `data/snag.db` (the `/config` volume in Docker) and survive
restarts and rebuilds.

**Option B — environment variables (fixed at deploy time).** Set both
`SNAG_USER` and `SNAG_PASSWORD`; they override any in-browser account and the
setup page is skipped entirely.

```bash
SNAG_USER=admin SNAG_PASSWORD=your-strong-password python snag.py
```

**Resetting credentials:** delete `data/snag.db` (or the `snag-config` volume)
and restart — the create-account page appears again.

### Security

- Passwords hashed with **PBKDF2-SHA256** (200,000 iterations, per-user salt).
- Signed session cookies: `HttpOnly`, `SameSite=Lax`, `Secure` on HTTPS,
  7-day lifetime. The signing key is auto-generated and persisted.
- Strict Content-Security-Policy on every response, plus `nosniff`,
  `DENY` framing, `no-referrer`, and a restrictive `Permissions-Policy`.
- All user- and source-controlled text is rendered through DOM APIs or
  sanitized — no raw `innerHTML` anywhere.
- `/health` is intentionally unauthenticated for container health checks.

Full details: [SECURITY.md](SECURITY.md) · [.env.example](.env.example) ·
[Configuration docs](https://drbiobit.github.io/snag/configuration).

## API

| Endpoint | Method | Description |
|---|---|---|
| `/api/auth-status` | GET | Tell the login page to show setup or sign-in |
| `/api/setup` | POST | First run: create the initial account |
| `/api/login` | POST | `{username, password}` → start session |
| `/api/logout` | POST | End the current session |
| `/api/auth/clear` | POST | Delete all credentials (reset to first run) |
| `/api/validate` | POST | `{url}` → validate URL, detect YouTube bulk |
| `/api/preview` | POST/GET | `{url}` → title, item count, resolutions, codecs |
| `/api/download` | POST | Start a download → `{job_id}` |
| `/api/status/<job_id>` | GET | Job progress and status |
| `/api/cancel/<job_id>` | POST | Cancel a running job |
| `/api/downloads` | GET | List downloaded files |
| `/api/delete/<name>` | POST | Delete a downloaded file |
| `/api/history` | GET | Download history, newest first |
| `/api/history/clear` | POST | Clear download history |
| `/api/ai/settings` | GET/POST | Read/update AI endpoint, model, key, prompt |
| `/api/ai/setup-done` | POST | Mark the one-time AI setup complete |
| `/api/ai/models` | GET | List models from the configured endpoint |
| `/api/ai/transcript` | POST | `{url}` → transcript Markdown |
| `/api/ai/summarize` | POST | `{transcript}` → AI article Markdown |
| `/health` | GET | Liveness probe (no auth) |

Download request body:

```json
{
  "url": "https://www.youtube.com/watch?v=...",
  "type": "video | bulk | mp3",
  "format": "best | 1080 | 720 | 480 | audio | video",
  "audio_only": false,
  "audio_format": "mp3",
  "audio_quality": 2,
  "output_format": "mp4",
  "output_template": "%(title)s.%(ext)s",
  "resume": true,
  "fragments": 4,
  "metadata": false
}
```

## Notes and caveats

- **Metadata embedding** only happens when the option is enabled.
- **Output templates** apply to single downloads only; bulk jobs always use
  per-file naming. Templates are confined to the downloads folder.
- **`type: "mp3"`** forces audio-only output regardless of the audio flag.
- **Multithreaded fragments** help DASH/HLS streams; leave off for
  progressive downloads.

> **Note — transcript IP bans.** YouTube restricts transcript scraping;
> fetching many transcripts in quick succession can trigger an IP ban. Occasional
> single-video use is unaffected. For heavy collection use, route traffic
> through a VPN, reverse proxy, or rotating proxies.

## How Snag compares

| | **Snag** | **yt-dlp (CLI)** | **cobalt** |
|---|---|---|---|
| Interface | Web UI | Terminal | Web UI |
| Setup | One `docker run` | `pip install yt-dlp` | Self-host or public instance |
| Bulk downloads | Yes | Yes | Limited |
| Audio extraction | 5 codecs | Yes | Yes |
| Full flag coverage | Yes, documented | All flags | Limited, opinionated |
| Self-hosted | Yes | Yes | Yes |

Use **yt-dlp directly** if you live in the terminal. Use **Snag** for the same
power in a browser. Use **cobalt** for a minimal, opinionated UI.

## Documentation

Published at **[drbiobit.github.io/snag](https://drbiobit.github.io/snag/)**:

- [Deployment](https://drbiobit.github.io/snag/deployment) — Docker, systemd, PM2, Mac/Windows, HTTPS
- [Docker deep-dive](https://drbiobit.github.io/snag/docker) — image internals, volumes, Compose, updates
- [Configuration](https://drbiobit.github.io/snag/configuration) — env vars, auth model, HTTP API
- [AI Summarize](https://drbiobit.github.io/snag/ai-summarize) — pipeline setup and configuration
- [Code reference](https://drbiobit.github.io/snag/code-reference) — file-by-file walkthrough
- [yt-dlp flags](https://drbiobit.github.io/snag/yt-dlp-flags) — every flag Snag exposes
- [Changelog](https://drbiobit.github.io/snag/changelog) — version history

## Project layout

```
snag.py                  # Flask app, yt-dlp job runner, AI Summarize API
frontend/                # UI: HTML/CSS/JS, no build step
yt_summarize/            # Transcript extraction and AI article scripts
docker/                  # Compose file and Docker notes
data/                    # SQLite: users, session key, AI settings (git-ignored)
downloads/               # Output files
```

## Contributing

Contributions are welcome:

1. Read [CONTRIBUTING.md](CONTRIBUTING.md) for dev setup and the PR process.
2. Keep the backend a single file and the frontend build-step-free.
3. Run the app locally and verify your change before opening a PR.

See also the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

[MIT](LICENSE)