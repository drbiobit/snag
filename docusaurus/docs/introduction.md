---
title: Introduction
sidebar_position: 0
---

# Introduction

Snag is a self-hosted web interface for [yt-dlp](https://github.com/yt-dlp/yt-dlp).
Paste a link, choose your options, and download with live progress — from
YouTube or any site yt-dlp supports. An optional AI Summarize pipeline turns a
video, playlist, or channel into a Markdown article.

The backend is a single Python file and the frontend is plain HTML/CSS/JS with
no build step, so the project is small enough to read end to end and simple
enough to deploy almost anywhere.

## Launch in 30 seconds

```bash
docker pull ghcr.io/drbiobit/snag:latest
docker run -d --name snag -p 8000:8000 -v ./downloads:/data ghcr.io/drbiobit/snag:latest
# open http://localhost:8000
```

## Where to start

- **Deploying?** Follow the [Deployment guide](/deployment) to pick the option
  that fits your environment.
- **Customizing?** The [Configuration reference](/configuration) covers every
  environment variable, the authentication model, and the HTTP API.
- **Understanding the code?** The [Code Reference](/code-reference) walks
  through `snag.py` and the frontend file by file.

## Documentation map

| Guide | Contents |
|-------|----------|
| [Deployment](/deployment) | Docker, systemd, PM2, and Mac/Windows setups, plus HTTPS and troubleshooting |
| [Docker](/docker) | Image internals, volumes, Compose, and update procedures |
| [Configuration](/configuration) | Environment variables, authentication, full HTTP API |
| [AI Summarize](/ai-summarize) | Transcript-to-article pipeline: setup, configuration, API |
| [Code Reference](/code-reference) | File-by-file walkthrough of the backend and frontend |
| [yt-dlp Flags](/yt-dlp-flags) | Every yt-dlp flag Snag exposes and what each does |
| [Changelog](/changelog) | Version history, newest first |

## Quick links

- **Repository:** [github.com/drbiobit/snag](https://github.com/drbiobit/snag)
- **Docker image:** `ghcr.io/drbiobit/snag:latest`
- **Releases:** [github.com/drbiobit/snag/releases](https://github.com/drbiobit/snag/releases)