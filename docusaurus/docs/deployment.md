---
title: Deployment
sidebar_position: 1
---

# Deployment

This guide covers the four supported deployment methods and the configuration
shared across all of them. Choose based on where Snag will run and how much
operational overhead you want.

## Choosing a method

| Method | Best for | Requirements | Script |
|--------|----------|--------------|--------|
| **Docker** | Public access, VPS, isolated and portable setup | Docker | `Dockerfile`, `docker/docker-compose.yml` |
| **systemd** | A Linux server you control (recommended) | Python 3, ffmpeg, yt-dlp | `deploy-with-systemd.sh` |
| **PM2** | Servers without Docker or systemd | Node.js, Python 3, ffmpeg, yt-dlp | `deploy-with-pm2.sh` |
| **Mac / Windows** | Local use on your own machine | Python 3, ffmpeg, yt-dlp | `deploy-for-win-mac.sh` |

Rules of thumb:

- **Internet-facing** → Docker, behind a reverse proxy for TLS.
- **A Linux box you want to forget about** → systemd.
- **No systemd or Docker available** → PM2.
- **Your laptop** → the Mac/Windows script.

All server methods run the app under **Gunicorn**. The Mac/Windows script uses
the Flask development server, which is fine for personal use but not for a
server.

## Prerequisites

The deployment scripts verify these and report exactly what is missing
(installing them automatically on macOS/Windows):

- **Python 3.10+** — the runtime.
- **ffmpeg** — required by yt-dlp to merge streams, convert audio, and embed
  metadata. Most downloads fail without it.
- **yt-dlp** — the downloader; must be on `PATH`.
- **Docker** — only for the Docker method; the image bundles yt-dlp and
  ffmpeg, so the host needs nothing else.

---

## 1. Docker

Docker is the most portable option: one image, isolated from the host, and
straightforward to put behind a reverse proxy. The image is Alpine-based with
Python in a virtualenv, and yt-dlp and ffmpeg installed at the system level.
See the [Docker deep-dive](/docker) for image internals.

### Pull the published image

The multi-arch image (amd64 + arm64) is published to GitHub Container
Registry:

```bash
docker pull ghcr.io/drbiobit/snag:latest
docker run -d --name snag -p 8000:8000 -v snag-data:/data ghcr.io/drbiobit/snag:latest
```

Open **http://localhost:8000**. The `snag-data` named volume preserves
downloads and credentials across restarts and updates.

### Build from source

From the project root (the folder containing `snag.py`):

```bash
docker build -t snag .
```

### Docker Compose

The compose file in `docker/` configures the port, volume, and health check:

```bash
docker compose -f docker/docker-compose.yml up -d
docker compose -f docker/docker-compose.yml logs -f
docker compose -f docker/docker-compose.yml down    # stop; data kept
```

:::note
Compose uses the `snag:latest` image you built or pulled. After rebuilding,
run `down` then `up -d` to pick up the new image.
:::

### Download location

Downloads go to `DOWNLOAD_DIR` (default `/data` in the image). The compose
file mounts the named volume `snag-data` there. To use a host folder instead,
edit `docker/docker-compose.yml`:

```yaml
volumes:
  - ./downloads:/data
```

Or mount any host directory with plain Docker:

```bash
docker run -d --name snag -p 8000:8000 -v /mnt/big-disk/snag:/data snag
```

The app creates the directory if it does not exist.

### HTTPS with Caddy

For a public URL, Caddy obtains and renews certificates automatically:

```
snag.example.com {
    reverse_proxy localhost:8000
}
```

Nginx works equally well: a `proxy_pass` to `localhost:8000` plus a TLS
certificate.

---

## 2. systemd

Recommended for a Linux server. The script detects your user, uid/gid, and
working directory, creates a virtualenv, writes `/etc/systemd/system/snag.service`,
and starts the service. systemd then restarts it on crash and at boot.

```bash
sudo ./deploy-with-systemd.sh
```

Run with `sudo` (it writes the unit file), but the service itself runs as your
non-root user.

Optional overrides:

```bash
sudo PORT=8080 ./deploy-with-systemd.sh
sudo DOWNLOAD_DIR=/var/lib/snag ./deploy-with-systemd.sh
```

:::warning
Keep `GUNICORN_WORKERS` at `1`. Job state lives in one process's memory;
multiple workers break status and cancel polling when a poll lands on a
different worker. Concurrency comes from threads, not workers.
:::

Managing the service:

```bash
systemctl status snag
journalctl -u snag -f
systemctl restart snag     # e.g. after a code update
systemctl stop snag
systemctl disable snag
```

To update: pull the new code, then `systemctl restart snag`.

---

## 3. PM2

PM2 supervises any process and provides auto-restart and boot start without
Docker or systemd.

```bash
./deploy-with-pm2.sh
```

The script checks prerequisites (node, npm, pm2, python3, ffmpeg, yt-dlp),
sets up a virtualenv, starts Gunicorn under PM2, saves the process list, and
can configure boot start.

```bash
PORT=8080 ./deploy-with-pm2.sh    # optional override
```

Managing the process:

```bash
pm2 logs snag
pm2 restart snag
pm2 stop snag
pm2 delete snag
pm2 save        # persist the process list
```

:::warning
Same as systemd: keep `GUNICORN_WORKERS` at `1`.
:::

---

## 4. macOS / Windows

For local use. The script detects the OS, offers to install missing
prerequisites (Homebrew on macOS, winget/choco on Windows, apt on WSL), sets
up a virtualenv, and starts the app on the Flask development server.

```bash
./deploy-for-win-mac.sh
```

On Windows, run from **Git Bash** or **WSL**, then open
**http://localhost:6909**. This method is intended for personal use, not
headless servers.

---

## Configuration (all methods)

Every method is configured through environment variables. The full reference
is in the [Configuration guide](/configuration); the essentials:

| Variable | Default | Meaning |
|----------|---------|---------|
| `PORT` | `6909` (dev) / `8000` (Docker) | Port to bind |
| `DOWNLOAD_DIR` | `./downloads` | Where finished files are saved |
| `GUNICORN_WORKERS` | `1` | Must stay `1` — job state is in process memory |
| `SNAG_USER` / `SNAG_PASSWORD` | unset | Set both to enable environment-based login |
| `SNAG_SECRET` | auto | Session signing key; auto-generated and stored in `data/snag.db` |

---

## Health check

Every deployment exposes `GET /health` (no authentication):

```bash
curl http://localhost:8000/health
# {"status":"ok","app":"snag","active_jobs":0,"uptime_seconds":...}
```

The Docker image includes a health check that calls this endpoint every 30
seconds, so `docker ps` shows the container as `healthy` while it is up. Use
this endpoint for reverse-proxy or load-balancer liveness checks.

---

## Updating

- **Docker:** `docker pull ghcr.io/drbiobit/snag:latest`, then
  `docker compose … down && up -d`. Volumes are untouched, so downloads and
  credentials persist.
- **systemd / PM2:** pull the new code, then `systemctl restart snag` or
  `pm2 restart snag`.
- **Mac/Windows:** re-run the script; it reuses the existing virtualenv.

---

## Troubleshooting

| Symptom | Cause and fix |
|---------|---------------|
| "yt-dlp not found" | yt-dlp is not on `PATH`. Install it (`pip install yt-dlp` or `brew install yt-dlp`) and restart. Not possible in Docker — it is baked into the image. |
| Downloads fail to merge or convert | ffmpeg is missing. Install it and restart. |
| Status polling returns 404 | More than one Gunicorn worker. Set `GUNICORN_WORKERS=1` and restart. |
| Logged out after restart | The signing key was regenerated because `data/snag.db` was lost. Set `SNAG_SECRET` explicitly to survive a data-volume wipe. |
| Port already in use | Change `PORT` and restart. |

:::note
Platforms with ephemeral filesystems lose downloads on restart. Point
`DOWNLOAD_DIR` at a persistent volume.
:::